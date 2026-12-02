#!/usr/bin/env python3
"""bin/quality-gate の実行時設定読込（ADR-0001）の回帰テスト。

実エンジンで下流構成（foundation.enabled: false）を生成し、生成された bin/quality-gate と
bin/_quality-gate-run.py を、設定ファイルを差し替えて実行する。
段の規則（gen は任意で SKIP、build / lint / test は必須で未定義なら exit 2）、
終了コードの対応（0 / 1 / 2）、work_tree、設定の指定方法（--config と環境変数）を検査する。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_meta_invariance as inv  # noqa: E402

PY = sys.executable

SCRIPTS = {
    # 引数 1 つ目の名前でマーカーファイルを作る（どの段が実行されたかを見分けるため）
    "scripts/mark.py": "import pathlib, sys\npathlib.Path('ran-' + sys.argv[1]).write_text('x')\n",
    "scripts/fail1.py": "raise SystemExit(1)\n",
    "scripts/fail2.py": "raise SystemExit(2)\n",
    "scripts/where.py": "import os, pathlib\npathlib.Path('cwd.txt').write_text(os.getcwd())\n",
}


def _mark(stage: str) -> list:
    return [PY, "scripts/mark.py", stage]


def _write_script(root: Path, rel: str, body: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def _config(path: Path, stages: dict, work_tree: str | None = None) -> Path:
    lines = ["quality_gate:"]
    if work_tree is not None:
        lines.append(f'  work_tree: "{work_tree}"')
    for stage, argv in stages.items():
        lines.append(f"  {stage}:")
        lines.extend(f'    - "{arg}"' for arg in argv)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _run(root: Path, args: list, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("QUALITY_GATE_CONFIG", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [str(root / "bin" / "quality-gate"), *args],
        capture_output=True,
        text=True,
        cwd=str(root),
        env=env,
    )


def _fail(message: str, result: subprocess.CompletedProcess | None = None) -> bool:
    print(f"FAIL: {message}", file=sys.stderr)
    if result is not None:
        print(f"  exit={result.returncode}\n  stdout={result.stdout!r}\n  stderr={result.stderr!r}", file=sys.stderr)
    return False


def _clear_markers(root: Path) -> None:
    for marker in root.glob("ran-*"):
        marker.unlink()


def check_all_stages_pass(root: Path, tmp: Path) -> bool:
    cfg = _config(tmp / "all.yaml", {s: _mark(s) for s in ("gen", "build", "lint", "test")})
    for stage in ("gen", "build", "lint", "test"):
        result = _run(root, ["--config", str(cfg), stage])
        if result.returncode != 0:
            return _fail(f"{stage} が exit 0 になりません", result)
    _clear_markers(root)
    result = _run(root, ["--config", str(cfg), "verify"])
    if result.returncode != 0:
        return _fail("verify が exit 0 になりません", result)
    ran = {p.name for p in root.glob("ran-*")}
    if ran != {"ran-build", "ran-lint", "ran-test"}:
        return _fail(f"verify は build・lint・test だけを実行するべきです（gen を含めない）: {sorted(ran)}")
    return True


def check_gen_optional_skips(root: Path, tmp: Path) -> bool:
    cfg = _config(tmp / "nogen.yaml", {s: _mark(s) for s in ("build", "lint", "test")})
    result = _run(root, ["--config", str(cfg), "gen"])
    if result.returncode != 0 or "SKIP" not in result.stdout:
        return _fail("gen の argv が未定義でも SKIP の exit 0 になるべきです", result)
    return True


def check_required_stage_missing_is_fatal(root: Path, tmp: Path) -> bool:
    for missing in ("build", "lint", "test"):
        stages = {s: _mark(s) for s in ("build", "lint", "test") if s != missing}
        cfg = _config(tmp / f"missing-{missing}.yaml", stages)
        result = _run(root, ["--config", str(cfg), missing])
        if result.returncode != 2:
            return _fail(f"必須段 {missing} が未定義のとき exit 2 になるべきです", result)
    return True


def check_exit_code_mapping(root: Path, tmp: Path) -> bool:
    cases = (
        ("コマンドの失敗は exit 1", [PY, "scripts/fail1.py"], 1),
        ("コマンド自身の exit 2 は exit 2", [PY, "scripts/fail2.py"], 2),
        ("実行ファイルが見つからなければ exit 2", ["no-such-executable-for-quality-gate"], 2),
    )
    for label, argv, expected in cases:
        cfg = _config(tmp / "map.yaml", {"build": argv, "lint": _mark("lint"), "test": _mark("test")})
        result = _run(root, ["--config", str(cfg), "build"])
        if result.returncode != expected:
            return _fail(label, result)
    return True


def check_verify_stops_at_first_failure(root: Path, tmp: Path) -> bool:
    _clear_markers(root)
    cfg = _config(tmp / "stop.yaml", {
        "build": _mark("build"),
        "lint": [PY, "scripts/fail1.py"],
        "test": _mark("test"),
    })
    result = _run(root, ["--config", str(cfg), "verify"])
    if result.returncode != 1:
        return _fail("verify は lint の失敗で exit 1 になるべきです", result)
    if not (root / "ran-build").exists():
        return _fail("verify は lint より前の build を実行するべきです")
    if (root / "ran-test").exists():
        return _fail("verify は失敗した段より後の test を実行してはいけません")
    return True


def check_work_tree(root: Path, tmp: Path) -> bool:
    sub = root / "sub"
    sub.mkdir(exist_ok=True)
    for rel, body in SCRIPTS.items():
        _write_script(sub, rel, body)
    cfg = _config(
        tmp / "wt.yaml",
        {"build": [PY, "scripts/where.py"], "lint": _mark("lint"), "test": _mark("test")},
        work_tree="sub",
    )
    result = _run(root, ["--config", str(cfg), "build"])
    if result.returncode != 0:
        return _fail("work_tree 指定の build が失敗しました", result)
    actual = (sub / "cwd.txt").read_text(encoding="utf-8")
    if Path(actual).resolve() != sub.resolve():
        return _fail(f"argv が work_tree で実行されていません: {actual}")
    bad = _config(tmp / "wt-bad.yaml", {"build": _mark("build")}, work_tree="does-not-exist")
    result = _run(root, ["--config", str(bad), "build"])
    if result.returncode != 2:
        return _fail("存在しない work_tree は exit 2 になるべきです", result)
    return True


def check_config_selection(root: Path, tmp: Path) -> bool:
    cfg = _config(tmp / "env.yaml", {s: _mark(s) for s in ("build", "lint", "test")})
    result = _run(root, ["build"], env_extra={"QUALITY_GATE_CONFIG": str(cfg)})
    if result.returncode != 0:
        return _fail("環境変数 QUALITY_GATE_CONFIG の設定が使われません", result)
    result = _run(root, ["--config", str(tmp / "absent.yaml"), "build"])
    if result.returncode != 2:
        return _fail("設定ファイルが無ければ exit 2 になるべきです", result)
    result = _run(root, ["--config"])
    if result.returncode != 2:
        return _fail("--config の値が無ければ exit 2 になるべきです", result)
    return True


def check_generated_default_config(root: Path, tmp: Path) -> bool:
    """生成された既定の設定（.cursor/quality-gate/config.yaml）を、そのまま読んで段を解決できる。"""
    default = root / ".cursor" / "quality-gate" / "config.yaml"
    if not default.is_file():
        return _fail("既定の設定が生成されていません: .cursor/quality-gate/config.yaml")
    import yaml

    section = yaml.safe_load(default.read_text(encoding="utf-8"))["quality_gate"]
    if section.get("work_tree") != ".":
        return _fail(f"既定の work_tree は '.' であるべきです: {section.get('work_tree')!r}")
    for stage in ("build", "lint", "test"):
        if not isinstance(section.get(stage), list) or not section[stage]:
            return _fail(f"既定の設定に必須段 {stage} の argv がありません")
    return True


def check_unknown_subcommand(root: Path, tmp: Path) -> bool:
    result = _run(root, ["nonsense"])
    if result.returncode != 2:
        return _fail("未知のサブコマンドは exit 2 になるべきです", result)
    result = _run(root, [])
    if result.returncode != 2:
        return _fail("引数なしは exit 2 になるべきです", result)
    return True


def main() -> int:
    checks = (
        check_all_stages_pass,
        check_gen_optional_skips,
        check_required_stage_missing_is_fatal,
        check_exit_code_mapping,
        check_verify_stops_at_first_failure,
        check_work_tree,
        check_config_selection,
        check_generated_default_config,
        check_unknown_subcommand,
    )
    generated = inv.generate(inv._go_contract, "# Go fixture\nGo\n", foundation_enabled=False)
    if generated is None:
        print("FAIL: engine generate", file=sys.stderr)
        return 1
    root, holder = generated
    try:
        for rel, body in SCRIPTS.items():
            _write_script(root, rel, body)
        with tempfile.TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            for check in checks:
                if not check(root, tmp):
                    print(f"FAIL: {check.__name__}", file=sys.stderr)
                    return 1
                print(f"PASS: {check.__name__}")
    finally:
        holder.cleanup()
    print("[test_quality_gate_runtime] PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
