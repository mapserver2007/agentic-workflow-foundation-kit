#!/usr/bin/env python3
"""quality_gate の器（vessel）機構の回帰。

kit は技術スタックを知らない。ビルド方式（Makefile / Rakefile / パッケージ宣言 など）は
契約の runtime action が宣言し、kit は「器の kind」だけを提供する。
ここでは 3 種類の異なる方式を同じ kit コードで扱えることと、
- 実装済みの入口をスタブが上書きしないこと
- 再実行しても結果が変わらないこと（冪等）
- foundation の実行自体はスタブで失敗しないこと（失敗は実装品質検証時のみ）
を確認する。
"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import provision_runtime as provision  # noqa: E402
import runtime_plan as rp  # noqa: E402
import tech_contract as tc  # noqa: E402
from test_contract_fixture import base_contract, write_sealed_manifest  # noqa: E402

STAGES = ("gen", "build", "lint", "test")
STUB_FAIL = "未実装"


def fail(message: str) -> int:
    print(f"[test_gate_vessel] FAIL: {message}")
    return 1


def make_entry(stage: str) -> dict:
    return {
        "name": stage,
        "defined_pattern": f"^{stage}[ \\t]*:",
        "content": f".PHONY: {stage}\n{stage}:\n\t@echo '{stage}: {STUB_FAIL}' >&2; exit 1\n",
    }


def make_action(target: str = "Makefile") -> dict:
    return {
        "kind": "owned-text-block",
        "target": target,
        "ownership": "project",
        "conflict_policy": "merge_owned",
        "evidence_ref": "design §9",
        "comment_prefix": "#",
        "block_id": "quality-gate-entry",
        "entries": [make_entry(stage) for stage in STAGES],
    }


def rake_action() -> dict:
    return {
        "kind": "owned-text-block",
        "target": "Rakefile",
        "ownership": "project",
        "conflict_policy": "merge_owned",
        "evidence_ref": "design §9",
        "comment_prefix": "#",
        "block_id": "quality-gate-entry",
        "entries": [
            {
                "name": stage,
                "defined_pattern": f"^[ \\t]*task[ \\t]+:{stage}\\b",
                "content": f"task :{stage} do\n  abort '{stage}: {STUB_FAIL}'\nend\n",
            }
            for stage in STAGES
        ],
    }


def package_action() -> dict:
    values = {"scripts": {stage: f"echo '{stage}: {STUB_FAIL}' >&2; exit 1" for stage in STAGES}}
    return {
        "kind": "json-key-default",
        "target": "package.json",
        "ownership": "project",
        "conflict_policy": "merge_owned",
        "evidence_ref": "design §9",
        "values": {f"scripts.{stage}": values["scripts"][stage] for stage in STAGES},
        "owned_keys": [f"scripts.{stage}" for stage in STAGES],
    }


def run_make(root: Path, stage: str) -> subprocess.CompletedProcess:
    return subprocess.run(["make", "-s", stage], cwd=root, capture_output=True, text=True)


def check_text_block() -> int:
    action = make_action()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        makefile = root / "Makefile"

        # 1. 不在 → 作成。内容は決定的で、再適用しても変化しない
        rp.apply_file_action(action, root)
        first = makefile.read_bytes()
        rp.apply_file_action(action, root)
        if makefile.read_bytes() != first:
            return fail("owned-text-block が冪等ではありません")
        text = first.decode("utf-8")
        if text.count(">>> quality-gate-entry managed >>>") != 1:
            return fail("管理ブロックが 1 つではありません")

        # 2. 実在する make で、未実装段が失敗（fail-closed）する
        if shutil.which("make"):
            for stage in STAGES:
                result = run_make(root, stage)
                if result.returncode == 0 or STUB_FAIL not in result.stderr:
                    return fail(f"スタブ {stage} が fail-closed ではありません: {result}")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        makefile = root / "Makefile"
        user_part = "install:\n\t@echo installed\n\nbuild:\n\t@echo real-build\n"
        makefile.write_text(user_part, encoding="utf-8")

        # 3. 既存ファイル: 利用者の記述は不変。実装済み build はスタブ化しない
        rp.apply_file_action(action, root)
        text = makefile.read_text(encoding="utf-8")
        if not text.startswith(user_part):
            return fail("既存ファイルの先頭（利用者の記述）が変化しました")
        block = text[len(user_part):]
        if "build:\n\t@echo '" in block or ".PHONY: build" in block:
            return fail("実装済みの build がスタブとして追記されました")
        for stage in ("gen", "lint", "test"):
            if f"\n{stage}:\n" not in "\n" + block:
                return fail(f"{stage} のスタブが追記されていません")
        if shutil.which("make"):
            built = run_make(root, "build")
            if built.returncode != 0 or "real-build" not in built.stdout:
                return fail(f"実装済み build が実行されませんでした: {built}")
            if run_make(root, "lint").returncode == 0:
                return fail("未実装 lint が成功しました（fail-closed でない）")

        # 4. 後から利用者が lint を実装 → 再実行でスタブが消え、実装が勝つ
        with makefile.open("a", encoding="utf-8") as handle:
            handle.write("\nlint:\n\t@echo real-lint\n")
        rp.apply_file_action(action, root)
        after = makefile.read_text(encoding="utf-8")
        if after.count("lint:") != 1:
            return fail("実装済み lint の後にスタブが残っています（上書きの恐れ）")
        if shutil.which("make"):
            linted = run_make(root, "lint")
            if linted.returncode != 0 or "real-lint" not in linted.stdout:
                return fail(f"実装済み lint がスタブに上書きされました: {linted}")
        again = after
        rp.apply_file_action(action, root)
        if makefile.read_text(encoding="utf-8") != again:
            return fail("再適用で内容が変化しました（冪等でない）")

        # 5. 全部実装 → ブロックごと除去。利用者の記述は残る
        with makefile.open("a", encoding="utf-8") as handle:
            handle.write("\ngen:\n\t@echo g\n\ntest:\n\t@echo t\n")
        rp.apply_file_action(action, root)
        final = makefile.read_text(encoding="utf-8")
        if "managed" in final or ".PHONY" in final:
            return fail("全て実装済みなのに管理ブロックが残っています")
        if "real-build" not in final or "real-lint" not in final:
            return fail("利用者の記述が失われました")

    # 6. 全て実装済みで未管理 → ファイル不在のままなら作らない / plan も absent
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        only_defined = copy.deepcopy(action)
        only_defined["entries"] = [make_entry("build")]
        (root / "Makefile").write_text("build:\n\t@true\n", encoding="utf-8")
        before = (root / "Makefile").read_bytes()
        rp.apply_file_action(only_defined, root)
        if (root / "Makefile").read_bytes() != before:
            return fail("実装済みのみの Makefile が変更されました")
        if rp.render_text_block(only_defined, None) is None:
            return fail("不在ファイルに entry があるのに None になりました")
        fresh = Path(tmp) / "empty"
        fresh.mkdir()
        all_defined_absent = rp.render_text_block({**only_defined, "entries": []}, None)
        if all_defined_absent is not None:
            return fail("entry が無い不在ファイルを作ろうとしました")

    # 7. 破損した管理ブロック（終端欠落）は fail-closed
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "Makefile").write_text("# >>> quality-gate-entry managed >>>\nfoo:\n", encoding="utf-8")
        try:
            rp.apply_file_action(action, root)
        except ValueError:
            pass
        else:
            return fail("終端が無い管理ブロックを受理しました")

    # 8. 別のコメント構文（kit は # に依存しない）
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        slash = copy.deepcopy(action)
        slash["comment_prefix"] = "//"
        rp.apply_file_action(slash, root)
        if "// >>> quality-gate-entry managed >>>" not in (root / "Makefile").read_text(encoding="utf-8"):
            return fail("comment_prefix が反映されません")
    return 0


def check_other_stacks() -> int:
    # Rakefile 方式（kit は Rakefile を知らない。action が宣言するだけ）
    action = rake_action()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "Rakefile").write_text("task :build do\n  puts 'real'\nend\n", encoding="utf-8")
        rp.apply_file_action(action, root)
        text = (root / "Rakefile").read_text(encoding="utf-8")
        if "abort 'build:" in text:
            return fail("Rakefile: 実装済み build をスタブ化しました")
        if "task :lint do" not in text or "task :test do" not in text:
            return fail("Rakefile: 未実装段のスタブがありません")

    # パッケージ宣言（JSON）方式
    action = package_action()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        target = root / "package.json"
        rp.apply_file_action(action, root)
        created = json.loads(target.read_text(encoding="utf-8"))
        if set(created["scripts"]) != set(STAGES):
            return fail("package.json: scripts が作成されませんでした")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        target = root / "package.json"
        original = '{\n    "name": "x",\n    "scripts": {\n        "build": "real"\n    }\n}\n'
        target.write_text(original, encoding="utf-8")
        rp.apply_file_action(action, root)
        merged = json.loads(target.read_text(encoding="utf-8"))
        if merged["scripts"]["build"] != "real" or merged["name"] != "x":
            return fail("package.json: 既存値が変更されました")
        if merged["scripts"]["lint"].find(STUB_FAIL) < 0:
            return fail("package.json: 不足キーが追加されていません")
        snapshot = target.read_bytes()
        rp.apply_file_action(action, root)
        if target.read_bytes() != snapshot:
            return fail("package.json: 再適用で変化しました")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        target = root / "package.json"
        full = {stage: "real" for stage in STAGES}
        original = '{\n    "scripts": ' + json.dumps(full) + '\n}\n'
        target.write_text(original, encoding="utf-8")
        rp.apply_file_action(action, root)
        if target.read_text(encoding="utf-8") != original:
            return fail("package.json: 追加が無いのに整形が変わりました")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "package.json").write_text('{"scripts": "oops"}\n', encoding="utf-8")
        try:
            rp.apply_file_action(action, root)
        except ValueError:
            pass
        else:
            return fail("scripts が mapping でないのに上書きしました")
    return 0


def contract_with(actions: list[dict], vessels: dict[str, str | None], profile: str = "application") -> dict:
    data = base_contract("0" * 64, profile=profile)
    data["runtime_materialization"]["actions"] = actions
    for stage in STAGES:
        data["quality_gate"][stage].pop("vessel", None)
        if vessels.get(stage):
            data["quality_gate"][stage]["vessel"] = vessels[stage]
    return data


def expect_schema_error(label: str, data: dict) -> int:
    try:
        tc._validate_runtime_materialization(data)
        tc._validate_gate_vessels(data)
    except tc.SchemaError:
        return 0
    return fail(f"{label} が受理されました")


def check_validation() -> int:
    good = contract_with([make_action()], {s: "Makefile" for s in STAGES})
    tc._validate_runtime_materialization(good)
    tc._validate_gate_vessels(good)
    if tc.lint_missing_vessels(good):
        return fail("vessel 宣言済みなのに WARN 対象になりました")
    if tc.lint_missing_vessels(contract_with([], {})) != list(STAGES):
        return fail("vessel 未宣言が検出されません")
    if tc.lint_missing_vessels(contract_with([], {}, profile="foundation")):
        return fail("foundation プロファイルで vessel を要求しました")

    bad_cases: list[tuple[str, dict]] = []
    bad_cases.append(("対応 action の無い vessel", contract_with([], {"build": "Makefile"})))
    retired_kind = {
        "kind": "owned-text-render", "target": "Makefile", "ownership": "tool",
        "conflict_policy": "fail", "evidence_ref": "e", "content": "x\n",
    }
    bad_cases.append(("廃止した kind（owned-text-render）の vessel", contract_with([retired_kind], {"build": "Makefile"})))
    fail_policy = make_action()
    fail_policy["conflict_policy"] = "fail"
    bad_cases.append(("owned-text-block の conflict_policy: fail", contract_with([fail_policy], {})))
    bad_pattern = make_action()
    bad_pattern["entries"][0]["defined_pattern"] = "("
    bad_cases.append(("不正な正規表現", contract_with([bad_pattern], {})))
    empty_match = make_action()
    empty_match["entries"][0]["defined_pattern"] = "^"
    bad_cases.append(("空にも一致する defined_pattern", contract_with([empty_match], {})))
    dup = make_action()
    dup["entries"][1]["name"] = dup["entries"][0]["name"]
    bad_cases.append(("entries.name 重複", contract_with([dup], {})))
    marker_leak = make_action()
    marker_leak["entries"][0]["content"] += "# <<< quality-gate-entry managed <<<\n"
    bad_cases.append(("境界行を含む content", contract_with([marker_leak], {})))
    no_entries = make_action()
    no_entries["entries"] = []
    bad_cases.append(("entries 空", contract_with([no_entries], {})))
    spaced = make_action()
    spaced["comment_prefix"] = "# "
    bad_cases.append(("空白を含む comment_prefix", contract_with([spaced], {})))
    block_key_elsewhere = package_action()
    block_key_elsewhere["block_id"] = "x"
    bad_cases.append(("他 kind での block_id", contract_with([block_key_elsewhere], {})))
    default_fail = package_action()
    default_fail["conflict_policy"] = "fail"
    bad_cases.append(("json-key-default の conflict_policy: fail", contract_with([default_fail], {})))
    for label, data in bad_cases:
        if expect_schema_error(label, data):
            return 1

    # version 数値は報告対象（entries.content も走査）
    versioned = make_action()
    versioned["entries"][0]["content"] = "build:\n\t@tool --min 1.22.3\n"
    if not any("entries[0].content" in hit for hit in tc.lint_version_numbers(contract_with([versioned], {}))):
        return fail("entries.content の版の数値が検出されません")
    return 0


def invoke(args: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = provision.main(args)
    return code, out.getvalue(), err.getvalue()


def check_lifecycle() -> int:
    """seal → plan → apply → 再 plan が差分なし。YAML round-trip（TAB・\\t 正規表現）も通る。"""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        design_text = "# fixture\nGo\n"
        design = root / "docs" / "TECH.md"
        design.parent.mkdir(parents=True, exist_ok=True)
        design.write_text(design_text, encoding="utf-8")
        data = base_contract(tc.source_fingerprint(design))
        data["runtime_materialization"]["actions"] = [make_action()]
        for stage in STAGES:
            data["quality_gate"][stage]["vessel"] = "Makefile"
        (root / "Makefile").write_text("build:\n\t@true\n", encoding="utf-8")
        manifest, design = write_sealed_manifest(root, data, design_text)
        sealed = tc.load_approved(manifest, design)
        loaded_action = rp.collect_file_actions(sealed)[0]
        if "\t@echo" not in loaded_action["entries"][1]["content"] or "[ \\t]" not in loaded_action["entries"][0]["defined_pattern"]:
            return fail("TAB / 正規表現が seal の round-trip で失われました")

        base_args = ["--manifest", str(manifest), "--design-doc", str(design)]
        code, out, err = invoke(["--plan", *base_args])
        if code != 0:
            return fail(f"--plan 失敗: {err}")
        plan = json.loads(out)
        artifact = root / "plan.json"
        artifact.write_text(out, encoding="utf-8")
        code, out, err = invoke(["--apply", *base_args, "--plan-file", str(artifact), "--approve-plan", plan["plan_digest"]])
        if code != 0:
            return fail(f"--apply 失敗: {out} {err}")
        applied = (root / "Makefile").read_bytes()
        code, out, err = invoke(["--plan", *base_args])
        replan = json.loads(out)
        file_actions = [a for a in replan["actions"] if a["phase"] == "file"]
        if any(a["preimage"] != a["postimage"] for a in file_actions):
            return fail("適用後の再 plan に差分があります（冪等でない）")
        if (root / "Makefile").read_bytes() != applied:
            return fail("plan が Makefile を変更しました（read-only でない）")
    return 0


def check_entry_separator() -> int:
    """entry 間は空行 1 行で区切る。content 末尾の空行の有無・個数に依存せず、再描画は冪等。"""
    action = make_action()
    action["entries"][0]["content"] = action["entries"][0]["content"].rstrip("\n") + "\n\n\n"
    action["entries"][2]["content"] = action["entries"][2]["content"].rstrip("\n")
    text = rp.render_text_block(action, None)
    if text is None:
        return fail("entry 分離: 描画結果が None です")
    if "\n\n\n" in text:
        return fail("entry 分離: 空行が 2 行以上入りました")
    stages = ("gen", "build", "lint", "test")
    for prev, nxt in zip(stages, stages[1:]):
        if f"exit 1\n\n.PHONY: {nxt}\n" not in text:
            return fail(f"entry 分離: {prev} と {nxt} の間に空行 1 行がありません")
    if text.count(".PHONY: ") != len(stages):
        return fail("entry 分離: .PHONY 行の数が entry 数と一致しません")
    if rp.render_text_block(action, text) != text:
        return fail("entry 分離: 再描画が冪等ではありません")
    return 0


def check_crlf_preserved() -> int:
    """既存ファイルが CRLF でも、管理範囲外（利用者の記述）の改行を LF に変換しない。"""
    action = make_action()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        makefile = root / "Makefile"

        # 全 entry が実装済み: 管理ブロックが不要なら、ファイルは 1 バイトも変えない
        all_defined = "".join(f"{stage}:\r\n\t@echo {stage}\r\n" for stage in STAGES).encode("utf-8")
        makefile.write_bytes(all_defined)
        rp.apply_file_action(action, root)
        if makefile.read_bytes() != all_defined:
            return fail("CRLF: 全て実装済みなのに既存ファイルの改行が変換されました")

        # defined_pattern が `$` で終わっても、CRLF の実装済み入口を検出できる
        anchored = copy.deepcopy(action)
        for entry in anchored["entries"]:
            entry["defined_pattern"] = f"^{entry['name']}:$"
        rp.apply_file_action(anchored, root)
        if makefile.read_bytes() != all_defined:
            return fail("CRLF: `$` で終わる defined_pattern が実装済みの入口を検出できません")

        # 一部未実装: 利用者の記述（先頭部分）は CRLF のまま保たれる
        user_part = b"install:\r\n\t@echo installed\r\n\r\nbuild:\r\n\t@echo real-build\r\n"
        makefile.write_bytes(user_part)
        rp.apply_file_action(action, root)
        if not makefile.read_bytes().startswith(user_part):
            return fail("CRLF: 利用者の記述の改行が変換されました")
    return 0


def main() -> int:
    for check in (
        check_text_block,
        check_other_stacks,
        check_validation,
        check_lifecycle,
        check_entry_separator,
        check_crlf_preserved,
    ):
        if check():
            return 1
    print("[test_gate_vessel] PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
