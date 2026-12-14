#!/usr/bin/env python3
"""AC 本文の抽出・照合（acceptance_criteria.py / G-REPORT-RA-AC-002）の回帰テスト。

BACKLOG-2712 の再現: Step① で確定した AC の補足部分を Step② のレポートが言い換えても、
構造検査（G-REPORT-RA-AC-001）と転記 digest 検査（G-REPORT-RA-DIGEST-001）は PASS していた。
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
ROOT = SKILL.parent.parent.parent
sys.path.insert(0, str(ROOT / ".agents" / "skills" / "agentic-workflow-engine" / "scripts"))
from genlib import load_manifest, render  # noqa: E402

TEMPLATE_DIR = SKILL / "templates/skills/session-handover/scripts"
DIGEST = "a" * 64

MEMO_BODY = """\
## 正規化済み要求
要求

## 確定済み受入条件
- AC-001: 有効注文 0 件なら AddOrder を実行せず安全に終了する
- AC-002: nil スライスや空スライスでの
  不要な処理・通知を行わない

## 根本原因分析 / 実装方針候補
分析
"""

REPORT = """\
## 1. タスクの概要
概要

## 2. 問題・要件の詳細
- **対象**: API

### 受入条件

- AC-001: 有効注文 0 件なら AddOrder を実行せず安全に終了する
- AC-002: nil スライスや空スライスでの  不要な処理・通知を行わない

- **requirements_digest**: {digest}

## 3. 原因・背景
背景
""".replace("{digest}", DIGEST)


def _load_gate():
    """生成物と同じ render 結果を一時ディレクトリへ置き、gate_report を読む（共通モジュールも同時に import される）。"""
    manifest = load_manifest(str(SKILL / "manifest.yaml"))
    with tempfile.TemporaryDirectory() as td:
        target = Path(td)
        for output, source in (
            ("domain_doc_scope.py", "domain_doc_scope.py.template"),
            ("acceptance_criteria.py", "acceptance_criteria.py.template"),
            ("gate_report.py", "gate-report.py.template"),
        ):
            (target / output).write_text(
                render((TEMPLATE_DIR / source).read_text(encoding="utf-8"), manifest), encoding="utf-8"
            )
        sys.path.insert(0, str(target))
        spec = importlib.util.spec_from_file_location("gate_report_ac", target / "gate_report.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


GATE = _load_gate()
AC = GATE.acceptance_criteria


def _check(report: str, memo_body: str = MEMO_BODY, *, memo_ref: str | None = "self") -> dict:
    """step1 envelope（調査メモ）を作り、G-REPORT-RA-AC-002 の結果を返す。"""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        envelope = root / "T--step1.md"
        if memo_ref == "self":
            reference = "investigation_memo_path: .agents/.artifacts/T--step1.md\n"
            memo_file = None
        elif memo_ref is None:
            reference = ""
            memo_file = None
        else:
            reference = f"investigation_memo_path: {memo_ref}\n"
            memo_file = root / Path(memo_ref).name
        front = (
            "---\nstatus: complete\nstep: step1\ncampaign_slug: T\n"
            f"requirements_digest: {DIGEST}\n{reference}---\n\n"
        )
        # 別ファイル参照のときは、envelope 本文に調査メモを置かず、参照先から読めることを確かめる。
        envelope.write_text(front + (memo_body if memo_ref == "self" else ""), encoding="utf-8")
        if memo_file is not None:
            memo_file.write_text(memo_body, encoding="utf-8")
        return GATE._check_ac_text(report, str(envelope))


def _fail_message(report: str, **kwargs) -> str:
    check = _check(report, **kwargs)
    assert check["status"] == "FAIL", check
    assert check["id"] == "G-REPORT-RA-AC-002"
    return check["message"]


def test_matching_ac_passes_including_whitespace_only_differences():
    assert _check(REPORT)["status"] == "PASS"
    # 継続行の改行と空白は、正規化後に同一ならば PASS（memo は改行、report は空白 2 個）。
    assert _check(REPORT.replace("通知を行わない", "通知を行わない  "))["status"] == "PASS"
    # 番号なし見出し、AC の記載順の違いも PASS。
    reordered = REPORT.replace("## 2. 問題", "## 問題").replace(
        "- AC-001: 有効注文 0 件なら AddOrder を実行せず安全に終了する\n"
        "- AC-002: nil スライスや空スライスでの  不要な処理・通知を行わない\n",
        "- AC-002: nil スライスや空スライスでの  不要な処理・通知を行わない\n"
        "- AC-001: 有効注文 0 件なら AddOrder を実行せず安全に終了する\n",
    )
    assert reordered != REPORT
    assert _check(reordered)["status"] == "PASS"


def test_backlog_2712_paraphrase_fails_even_with_valid_digest_and_structure():
    paraphrased = REPORT.replace(
        "不要な処理・通知を行わない", "不要なキャンセル・成功/失敗通知を行わない"
    )
    assert "AC-002" in _fail_message(paraphrased)
    # 構造検査・digest 検査は PASS のまま（改変を検出できるのは AC-002 だけ）。
    with tempfile.TemporaryDirectory() as td:
        step1 = Path(td) / "T--step1.md"
        step1.write_text(
            "---\ncampaign_slug: T\ninvestigation_memo_path: .agents/.artifacts/T--step1.md\n"
            f"requirements_digest: {DIGEST}\n---\n" + MEMO_BODY,
            encoding="utf-8",
        )
        report = Path(td) / "T.md"
        report.write_text(paraphrased, encoding="utf-8")
        result = GATE.check_report(str(report), str(step1))
    statuses = {check["id"]: check["status"] for check in result["checks"]}
    assert statuses["G-REPORT-RA-AC-001"] == "PASS"
    assert statuses["G-REPORT-RA-DIGEST-001"] == "PASS"
    assert statuses["G-REPORT-RA-AC-002"] == "FAIL"
    assert result["fail"] is True


def test_continuation_and_whitespace_semantics():
    # 継続行だけの変更は検出する。
    assert "AC-002" in _fail_message(REPORT.replace("不要な処理", "不要な通知"))
    # 空白を全削除した形は同一とみなさない（言い換え・除去をしない）。
    assert "AC-002" in _fail_message(REPORT.replace("での  不要な", "での不要な"))
    # 継続行の字下げで書いた同一本文は PASS。
    indented = REPORT.replace(
        "- AC-002: nil スライスや空スライスでの  不要な処理・通知を行わない",
        "- AC-002: nil スライスや空スライスでの\n    不要な処理・通知を行わない",
    )
    assert _check(indented)["status"] == "PASS"


def test_missing_extra_and_changed_ids_are_reported_separately():
    assert "確定 AC がレポートにありません: AC-002" in _fail_message(
        REPORT.replace("- AC-002: nil スライスや空スライスでの  不要な処理・通知を行わない\n", "")
    )
    assert "確定 AC にない AC がレポートにあります: AC-003" in _fail_message(
        REPORT.replace("\n- **requirements_digest**", "- AC-003: 追加\n\n- **requirements_digest**")
    )
    message = _fail_message(REPORT.replace("安全に終了する", "終了する"))
    assert "本文が確定 AC と一致しません: AC-001" in message


def test_unparseable_report_acceptance_criteria_fail_closed():
    cases = {
        "重複": REPORT.replace("AC-002:", "AC-001:"),
        "AC-ID": REPORT.replace("- AC-001:", "- AC-1:"),
        "AC-NNN: 定義が 0 件": REPORT.replace(
            "- AC-001: 有効注文 0 件なら AddOrder を実行せず安全に終了する\n", ""
        ).replace("- AC-002: nil スライスや空スライスでの  不要な処理・通知を行わない\n", ""),
        "本文が定義行": REPORT.replace(
            "AC-001: 有効注文 0 件なら AddOrder を実行せず安全に終了する", "AC-001:"
        ),
        "プレースホルダ": REPORT.replace("有効注文 0 件なら AddOrder を実行せず安全に終了する", "{テスト可能な受入条件}"),
        "見出しが存在しません": REPORT.replace("### 受入条件", "### 条件"),
        "見出しが 2 件": REPORT.replace("## 3. 原因・背景", "### 受入条件\n- AC-001: x\n\n## 3. 原因・背景"),
        "規則外の行": REPORT.replace("\n- AC-001:", "\n補足の説明\n- AC-001:", 1),
        "requirements_digest 行の後": REPORT.replace("\n## 3.", "- AC-003: 後続\n\n## 3."),
    }
    for reason, report in cases.items():
        message = _fail_message(report)
        assert "レポートの受入条件を解析できません" in message, (reason, message)
        assert reason in message, (reason, message)


def test_other_sections_do_not_supplement_acceptance_criteria():
    # 「受入条件」見出しが問題・要件の詳細の外にあるときは補わず拒否する。
    outside = REPORT.replace("### 受入条件", "### 条件").replace(
        "## 3. 原因・背景\n背景\n", "## 3. 原因・背景\n### 受入条件\n- AC-001: x\n- AC-002: y\n"
    )
    assert "見出しが存在しません" in _fail_message(outside)
    # 他節に AC-NNN: があっても、受入条件節の外は読まない（本文は受入条件節の内容だけで判定）。
    elsewhere = REPORT.replace("\n背景\n", "\n- AC-009: 別の節\n")
    assert elsewhere != REPORT
    assert _check(elsewhere)["status"] == "PASS"


def test_memo_resolution_and_parse_failures_fail_closed():
    # 自己参照・同ディレクトリの別ファイルは解決できる。
    assert _check(REPORT, memo_ref="self")["status"] == "PASS"
    assert _check(REPORT, memo_ref=".agents/.artifacts/T--step1-memo.md")["status"] == "PASS"

    unresolved = _fail_message(REPORT, memo_ref=None)
    assert "investigation_memo_path がありません" in unresolved
    with tempfile.TemporaryDirectory() as td:
        envelope = Path(td) / "T--step1.md"
        envelope.write_text(
            "---\ncampaign_slug: T\ninvestigation_memo_path: .agents/.artifacts/missing.md\n---\n",
            encoding="utf-8",
        )
        assert "参照先を解決できません" in GATE._check_ac_text(REPORT, str(envelope))["message"]
        assert "Step1 envelope がありません" in GATE._check_ac_text(REPORT, str(Path(td) / "none.md"))["message"]
    assert "Step1 envelope がありません" in GATE._check_ac_text(REPORT, None)["message"]

    bad_memo = MEMO_BODY.replace("## 確定済み受入条件", "## 別の見出し")
    assert "調査メモの確定済み受入条件を解析できません" in _fail_message(REPORT, memo_body=bad_memo)
    duplicated = MEMO_BODY + "\n## 確定済み受入条件\n- AC-003: x\n"
    assert "2 件" in _fail_message(REPORT, memo_body=duplicated)


def test_gate_report_fails_when_ac_text_differs_and_exposes_id_in_json():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        step1 = root / "T--step1.md"
        step1.write_text(
            "---\ncampaign_slug: T\ninvestigation_memo_path: .agents/.artifacts/T--step1.md\n"
            f"requirements_digest: {DIGEST}\n---\n" + MEMO_BODY,
            encoding="utf-8",
        )
        report = root / "T.md"
        report.write_text(REPORT.replace("安全に", ""), encoding="utf-8")
        result = GATE.check_report(str(report), str(step1))
    assert result["fail"] is True
    check = next(item for item in result["checks"] if item["id"] == "G-REPORT-RA-AC-002")
    assert check["diff"] == {"missing": [], "extra": [], "changed": ["AC-001"]}


def test_acceptance_criteria_module_contract():
    criteria = AC.extract_from_memo(MEMO_BODY)
    assert list(criteria) == ["AC-001", "AC-002"]
    assert criteria["AC-002"] == "nil スライスや空スライスでの 不要な処理・通知を行わない"
    payload = AC.to_payload({"AC-002": "b", "AC-001": "a"})
    assert payload == [{"id": "AC-001", "text": "a"}, {"id": "AC-002", "text": "b"}]
    assert AC.validate_payload(payload) is None
    for invalid in (
        [],
        None,
        [{"id": "AC-001"}],
        [{"id": "AC-1", "text": "a"}],
        [{"id": "AC-001", "text": "a"}, {"id": "AC-001", "text": "b"}],
        [{"id": "AC-002", "text": "b"}, {"id": "AC-001", "text": "a"}],
        [{"id": "AC-001", "text": " a "}],
        [{"id": "AC-001", "text": ""}],
    ):
        assert AC.validate_payload(invalid), invalid
    assert AC.compare({"AC-001": "a"}, {"AC-001": "b", "AC-002": "c"}) == {
        "missing": [], "extra": ["AC-002"], "changed": ["AC-001"],
    }


def test_nested_shorter_fence_does_not_close_outer_fence():
    """外側が4バッククォートのフェンスでは、内側の3バッククォートで閉じず、本物の確定節を読む。"""
    memo = (
        "## 正規化済み要求\n要求\n\n"
        "````markdown\n```\n## 確定済み受入条件\n- AC-001: fake\n## 例\n````\n\n"
        + MEMO_BODY
    )
    criteria = AC.extract_from_memo(memo)
    assert criteria["AC-001"] == "有効注文 0 件なら AddOrder を実行せず安全に終了する", criteria
    assert "fake" not in " ".join(criteria.values())


def test_closing_hash_heading_is_recognized_in_report():
    """閉じ # 付きの見出しは抽出でき、重複があれば fail-closed で拒否する。"""
    closed = REPORT.replace("## 2. 問題・要件の詳細", "## 2. 問題・要件の詳細 ##").replace(
        "### 受入条件", "### 受入条件 ###"
    )
    assert _check(closed)["status"] == "PASS"
    duplicated = closed.replace("## 3. 原因・背景", "### 受入条件 ###\n- AC-003: x\n\n## 3. 原因・背景")
    assert "2 件" in _fail_message(duplicated)


def test_memo_path_with_trailing_yaml_comment_resolves():
    """front matter の行末コメント（引用符の内外）を除き、正しい参照先を解決する。"""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "T--step1-memo.md").write_text(MEMO_BODY, encoding="utf-8")
        for reference in (
            'investigation_memo_path: ".agents/.artifacts/T--step1-memo.md" # memo',
            "investigation_memo_path: .agents/.artifacts/T--step1-memo.md # memo",
            "investigation_memo_path: .agents/.artifacts/T--step1-memo.md",
        ):
            envelope = root / "T--step1.md"
            envelope.write_text(
                f"---\ncampaign_slug: T\n{reference}\nrequirements_digest: {DIGEST}\n---\n",
                encoding="utf-8",
            )
            text, error = GATE._load_step1_memo_text(str(envelope))
            assert error is None and text == MEMO_BODY, (reference, error)


def test_unreadable_memo_becomes_fail_reason_not_exception():
    """不正な UTF-8 の調査メモは例外で止めず、G-REPORT-RA-AC-002 の FAIL 理由として返す。"""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "T--step1-memo.md").write_bytes(b"\xff\xfe\x00bad")
        envelope = root / "T--step1.md"
        envelope.write_text(
            "---\ncampaign_slug: T\ninvestigation_memo_path: .agents/.artifacts/T--step1-memo.md\n"
            f"requirements_digest: {DIGEST}\n---\n",
            encoding="utf-8",
        )
        check = GATE._check_ac_text(REPORT, str(envelope))
    assert check["status"] == "FAIL" and check["id"] == "G-REPORT-RA-AC-002", check
    assert "調査メモを読み込めません" in check["message"], check


def main() -> int:
    tests = [
        test_matching_ac_passes_including_whitespace_only_differences,
        test_backlog_2712_paraphrase_fails_even_with_valid_digest_and_structure,
        test_continuation_and_whitespace_semantics,
        test_missing_extra_and_changed_ids_are_reported_separately,
        test_unparseable_report_acceptance_criteria_fail_closed,
        test_other_sections_do_not_supplement_acceptance_criteria,
        test_memo_resolution_and_parse_failures_fail_closed,
        test_gate_report_fails_when_ac_text_differs_and_exposes_id_in_json,
        test_acceptance_criteria_module_contract,
        test_nested_shorter_fence_does_not_close_outer_fence,
        test_closing_hash_heading_is_recognized_in_report,
        test_memo_path_with_trailing_yaml_comment_resolves,
        test_unreadable_memo_becomes_fail_reason_not_exception,
    ]
    for test in tests:
        test()
    print(f"[test_gate_report_ac] {len(tests)}/{len(tests)} passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
