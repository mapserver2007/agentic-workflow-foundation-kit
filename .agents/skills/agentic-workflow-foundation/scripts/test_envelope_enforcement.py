#!/usr/bin/env python3
"""Envelope 必須検査の回帰テスト。

orchestrator_envelope_force 計画に基づき、以下を検証する:

gate-artifact.py:
  - --expect-step / --expect-status 一致で PASS (exit 0)
  - --expect-step 不一致で FAIL (exit 1)
  - --expect-status 不一致で FAIL (exit 1)
  - オプションなしの既存検査は維持（complete / incomplete / blocked / fatal 全対応）

workflow-gate.sh step1:
  - tracker 未作成で G-STEP1-TRACKER-001（exit 1）、作成済みなら gate-artifact.py の結果

workflow-gate.sh step2-report:
  - step1/step2 envelope 欠落で exit 1
  - 有効な step1/step2 + report_path 一致で gate-report.py へ進む

workflow-gate.sh step4:
  - step3/step4 envelope 欠落で verify 未実行・exit 1
  - report-file 省略時の単一解決と 0件/複数件の exit 2
"""
from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent.parent.parent

_gate_artifact_path = (
    ROOT / ".agents" / "skills" / "session-handover" / "scripts" / "gate-artifact.py"
)
_gate_report_path = (
    ROOT / ".agents" / "skills" / "session-handover" / "scripts" / "gate-report.py"
)
GATE_SCRIPTS_DIR = _gate_artifact_path.parent
DOMAIN_WRITE_SCOPE_SCRIPTS = ("domain_doc_scope.py", "gate-domain-write-scope.py")

FIXTURES_DIR = HERE.parent / "fixtures" / "artifacts"
REPORT_FIXTURES_DIR = HERE.parent / "fixtures" / "reports"
WORKFLOW_GATE_TEMPLATE = (
    HERE.parent / "templates" / "skills" / "session-handover" / "scripts" / "workflow-gate.sh.template"
)


def _load_gate_artifact():
    spec = importlib.util.spec_from_file_location("gate_artifact", str(_gate_artifact_path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_gate_report():
    scripts_dir = str(GATE_SCRIPTS_DIR)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    spec = importlib.util.spec_from_file_location("gate_report", str(_gate_report_path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_gate_artifact_cli(args: list[str]) -> int:
    """gate-artifact.py を CLI として実行し exit code を返す。"""
    result = subprocess.run(
        [sys.executable, str(_gate_artifact_path)] + args,
        capture_output=True, text=True,
    )
    return result.returncode


# === gate-artifact.py の --expect-step / --expect-status テスト ===

# label: (fixture, CLI 追加引数, 期待 exit code)。失敗メッセージに label を含める。
_EXPECT_CASES = {
    "step_match": ("sample-report--step1.md", ("--expect-step", "step1"), 0),
    "step_mismatch": ("sample-report--step1.md", ("--expect-step", "step2"), 1),
    "status_match": ("step2-complete--step2.md", ("--expect-status", "complete"), 0),
    "status_mismatch": ("step2-complete--step2.md", ("--expect-status", "incomplete"), 1),
    "both_match": ("step3-complete.md", ("--expect-step", "step3", "--expect-status", "complete"), 0),
    # status は一致し step のみ不一致
    "both_step_mismatch": ("step3-complete.md", ("--expect-step", "step4", "--expect-status", "complete"), 1),
    "no_options_complete": ("step4-complete.md", (), 0),
    "no_options_blocked_with_reason": ("blocked-with-reason.md", (), 0),
}


def _check_expect_case(label: str) -> None:
    fixture, opts, expect_rc = _EXPECT_CASES[label]
    rc = _run_gate_artifact_cli([str(FIXTURES_DIR / fixture), *opts, "--format=json"])
    assert rc == expect_rc, f"[{label}] {fixture} {' '.join(opts)} should exit {expect_rc} (got {rc})"


def test_expect_step_match():
    """--expect-step step1 が step1 envelope に対して PASS。"""
    _check_expect_case("step_match")


def test_expect_step_mismatch():
    """--expect-step step2 が step1 envelope に対して FAIL。"""
    _check_expect_case("step_mismatch")


def test_expect_status_match():
    """--expect-status complete が complete envelope に対して PASS。"""
    _check_expect_case("status_match")


def test_expect_status_mismatch():
    """--expect-status incomplete が complete envelope に対して FAIL。"""
    _check_expect_case("status_mismatch")


def test_expect_both_match():
    """--expect-step step3 --expect-status complete が step3/complete に対して PASS。"""
    _check_expect_case("both_match")


def test_expect_both_step_mismatch():
    """--expect-step step4 が step3 envelope に対して FAIL（status は一致）。"""
    _check_expect_case("both_step_mismatch")


def test_no_expect_options_backward_compatible():
    """オプションなしの既存動作が維持される（complete → PASS）。"""
    _check_expect_case("no_options_complete")


def test_no_expect_options_blocked_with_reason():
    """オプションなしで blocked+reason が引き続き PASS。"""
    _check_expect_case("no_options_blocked_with_reason")


def test_expect_function_api():
    """check_artifact() の関数 API で expect_step/expect_status を渡せること。"""
    mod = _load_gate_artifact()
    fixture = str(FIXTURES_DIR / "sample-report--step1.md")
    rc = mod.check_artifact(fixture, json_mode=True, expect_step="step1", expect_status="complete")
    assert rc == 0, f"function API with matching expect should PASS (got {rc})"

    rc = mod.check_artifact(fixture, json_mode=True, expect_step="step2")
    assert rc == 1, f"function API with mismatching step should FAIL (got {rc})"


def test_file_not_found_still_exit_2():
    """ファイル不在は引き続き exit 2。"""
    rc = _run_gate_artifact_cli(["/nonexistent/path.md", "--format=json"])
    assert rc == 2, f"file not found should exit 2 (got {rc})"


def test_step2_report_slug_binding_template_contract():
    """step2-report は basename ではなく --stepN 前の prefix を束縛する。"""
    content = WORKFLOW_GATE_TEMPLATE.read_text(encoding="utf-8")
    # 旧: 説明コメント（日本語の文章）の有無を検査していた。コメントは契約ではないため削除し、
    # 束縛そのものを表す下の 2 つのコード断片（report_slug / report_path stem の比較）で検査する。
    assert '"step2 report_slug": step2["report_slug"]' in content
    assert '"step2 report_path stem"' in content


# === workflow-gate.sh テスト（step2-report / step4）===

def _find_workflow_gate() -> Path:
    p = ROOT / ".agents" / "skills" / "session-handover" / "scripts" / "workflow-gate.sh"
    return p


def _stage_gate(tmp: Path) -> Path:
    """workflow-gate.sh と依存スクリプトを tmp 配下の同一相対位置へ複製する。

    workflow-gate.sh は SCRIPT_DIR 基準で ROOT_DIR を解決するため、
    cwd を変えても ARTIFACT_DIR / REPORTS_DIR は実リポジトリを指す。
    tmp 配下にコピーすることで ROOT_DIR が tmp を指すようになる。
    """
    src_dir = _find_workflow_gate().parent
    dst = tmp / ".agents" / "skills" / "session-handover" / "scripts"
    dst.mkdir(parents=True, exist_ok=True)
    for name in (
        "workflow-gate.sh",
        "gate-artifact.py",
        "gate-report.py",
        "acceptance_criteria.py",
        *DOMAIN_WRITE_SCOPE_SCRIPTS,
    ):
        src = src_dir / name
        if src.exists():
            shutil.copy2(str(src), str(dst / name))
    return dst / "workflow-gate.sh"


def _setup_envelope_dir(tmp: Path, slug: str, steps: dict[str, str]):
    """steps: {step_name: fixture_file_name or None} の envelope 構成を作る。"""
    artifact_dir = tmp / ".agents" / ".artifacts"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    for step_name, fixture_name in steps.items():
        target = artifact_dir / f"{slug}--{step_name}.md"
        if fixture_name is not None:
            src = FIXTURES_DIR / fixture_name
            shutil.copy2(str(src), str(target))
    return artifact_dir


def _setup_report(tmp: Path, slug: str, content: str = "# Test Report\n"):
    reports_dir = tmp / "docs" / "agent-tasks" / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    report = reports_dir / f"{slug}.md"
    report.write_text(content, encoding="utf-8")
    return report


def _run_workflow_gate(step: str, args: list[str] = None, env_override: dict = None) -> subprocess.CompletedProcess:
    gate = _find_workflow_gate()
    if not gate.exists():
        return None
    cmd = ["bash", str(gate), step] + (args or [])
    env = dict(os.environ)
    if env_override:
        env.update(env_override)
    return subprocess.run(cmd, capture_output=True, text=True, env=env)


_STEP2_PENDING_ENVELOPE = (
    "---\nstatus: complete\nstep: step2\nreport_path: {report_path}\n"
    "implementation_approval:\n"
    "  status: pending\n"
    "  approved_plan_digest: abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789\n"
    "  decider: PO\n"
    "---\n\n# Step 2\n"
)


def _assert_missing_envelope_exit1(
    label: str,
    gate_step: str,
    n: int,
    present: dict[str, str],
    *,
    step2_envelope: str = "",
    stdout_has: tuple[str, ...] = (),
    stdout_lacks: tuple[str, ...] = (),
):
    """present の envelope だけを置いた tmp 配下で workflow-gate.sh <gate_step> を実行し、exit 1 と stdout 条件を検査する。"""
    if not _find_workflow_gate().exists():
        print("  SKIP: workflow-gate.sh not found (pre-generate)", file=sys.stderr)
        return

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        staged = _stage_gate(tmp)
        slug = f"TEST-00{n}-envelope-test"
        _setup_report(tmp, slug)
        _setup_envelope_dir(tmp, slug, present)

        report_path = tmp / "docs" / "agent-tasks" / "reports" / f"{slug}.md"
        if step2_envelope:
            (tmp / ".agents" / ".artifacts" / f"{slug}--step2.md").write_text(
                step2_envelope.format(report_path=report_path), encoding="utf-8"
            )

        result = subprocess.run(
            ["bash", str(staged), gate_step, str(report_path)],
            capture_output=True, text=True,
        )
        out = f"\nstdout: {result.stdout}\nstderr: {result.stderr}"
        assert result.returncode == 1, f"[{label}] should exit 1 (got {result.returncode}){out}"
        for token in stdout_has:
            assert token in result.stdout, f"[{label}] stdout must contain {token!r}{out}"
        for token in stdout_lacks:
            assert token not in result.stdout, f"[{label}] stdout must not contain {token!r}{out}"


def test_step1_requires_tracker():
    """step1: 現 campaign の tracker だけを見る。別 campaign や ID なしでは exit 1。"""
    if not _find_workflow_gate().exists():
        print("  SKIP: workflow-gate.sh not found (pre-generate)", file=sys.stderr)
        return
    envelope = FIXTURES_DIR / "sample-report--step1.md"
    expected_rc = _run_gate_artifact_cli([str(envelope)])

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        staged = _stage_gate(tmp)
        match = re.search(r'^\s*TRACKER_REL="([^"]+)"', staged.read_text(encoding="utf-8"), re.MULTILINE)
        assert match, "workflow-gate.sh に TRACKER_REL がありません"
        pattern = match.group(1)
        current = tmp / pattern.replace("{campaign_id}", "C1")
        other = tmp / pattern.replace("{campaign_id}", "C2")

        missing_id = subprocess.run(
            ["bash", str(staged), "step1", str(envelope)], capture_output=True, text=True,
        )
        out = f"\nstdout: {missing_id.stdout}\nstderr: {missing_id.stderr}"
        assert missing_id.returncode == 1, f"campaign_id なしで exit 1 になるべき (got {missing_id.returncode}){out}"
        assert "G-STEP1-TRACKER-001" in missing_id.stdout, out

        other.parent.mkdir(parents=True, exist_ok=True)
        other.write_text("# other\n", encoding="utf-8")
        wrong = subprocess.run(
            ["bash", str(staged), "step1", "--campaign-id", "C1", str(envelope)],
            capture_output=True, text=True,
        )
        out = f"\nstdout: {wrong.stdout}\nstderr: {wrong.stderr}"
        assert wrong.returncode == 1, f"別 campaign の tracker だけでは exit 1 になるべき (got {wrong.returncode}){out}"
        assert "G-STEP1-TRACKER-001" in wrong.stdout, out
        assert "envelope 検査通過" not in wrong.stdout, f"現 campaign の tracker が無いのに gate-artifact.py へ進んだ{out}"

        current.write_text("# tracker\n", encoding="utf-8")
        present = subprocess.run(
            ["bash", str(staged), "step1", "--campaign-id", "C1", str(envelope)],
            capture_output=True, text=True,
        )
        out = f"\nstdout: {present.stdout}\nstderr: {present.stderr}"
        assert "G-STEP1-TRACKER-001" not in present.stdout, out
        assert present.returncode == expected_rc, f"gate-artifact.py と同じ結果になるべき (expected {expected_rc}){out}"


def test_step2_report_envelope_missing_step1():
    """step2-report: step1 envelope 欠落で exit 1。"""
    _assert_missing_envelope_exit1(
        "step2-report missing step1", "step2-report", 1,
        {"step2": "step2-complete--step2.md"}, step2_envelope=_STEP2_PENDING_ENVELOPE,
    )


def test_step2_report_envelope_missing_step2():
    """step2-report: step2 envelope 欠落で exit 1。"""
    _assert_missing_envelope_exit1(
        "step2-report missing step2", "step2-report", 2, {"step1": "sample-report--step1.md"},
    )


def test_step4_envelope_missing_step3():
    """step4: step3 envelope 欠落で code gate 未実行・exit 1。"""
    _assert_missing_envelope_exit1(
        "step4 missing step3", "step4", 3, {"step4": "step4-complete.md"},
        stdout_has=("envelope 検査失敗",),
        # application / foundation いずれの code gate にも到達しない
        stdout_lacks=("--- verify ---", "foundation-gate self"),
    )


def test_step4_envelope_missing_step4():
    """step4: step4 envelope 欠落で code gate 未実行・exit 1。"""
    _assert_missing_envelope_exit1(
        "step4 missing step4", "step4", 4, {"step3": "step3-complete.md"},
    )


def test_step4_no_reports_exit_2():
    """step4: report-file 省略・0件で exit 2。"""
    gate = _find_workflow_gate()
    if not gate.exists():
        print("  SKIP: workflow-gate.sh not found (pre-generate)", file=sys.stderr)
        return

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        staged = _stage_gate(tmp)
        (tmp / "docs" / "agent-tasks" / "reports").mkdir(parents=True)
        (tmp / ".agents" / ".artifacts").mkdir(parents=True, exist_ok=True)

        result = subprocess.run(
            ["bash", str(staged), "step4"],
            capture_output=True, text=True,
        )
        assert result.returncode == 2, (
            f"step4 with 0 reports and no explicit file should exit 2 (got {result.returncode})\n"
            f"stdout: {result.stdout}\nstderr: {result.stderr}"
        )


def test_step4_multiple_reports_exit_2():
    """step4: report-file 省略・複数件で exit 2。"""
    gate = _find_workflow_gate()
    if not gate.exists():
        print("  SKIP: workflow-gate.sh not found (pre-generate)", file=sys.stderr)
        return

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        staged = _stage_gate(tmp)
        reports_dir = tmp / "docs" / "agent-tasks" / "reports"
        reports_dir.mkdir(parents=True)
        (reports_dir / "report-a.md").write_text("# A\n")
        (reports_dir / "report-b.md").write_text("# B\n")
        (tmp / ".agents" / ".artifacts").mkdir(parents=True, exist_ok=True)

        result = subprocess.run(
            ["bash", str(staged), "step4"],
            capture_output=True, text=True,
        )
        assert result.returncode == 2, (
            f"step4 with 2 reports and no explicit file should exit 2 (got {result.returncode})\n"
            f"stdout: {result.stdout}\nstderr: {result.stderr}"
        )


def test_report_digest_matches_step1():
    """PASS: report の digest が Step1 envelope と完全一致する。"""
    mod = _load_gate_report()
    result = mod.check_report(
        str(REPORT_FIXTURES_DIR / "sample-report.md"),
        str(FIXTURES_DIR / "sample-report--step1.md"),
    )
    assert not result["fail"], f"matching report digest should PASS: {result}"


def test_report_digest_case_difference_passes():
    """PASS: report と Step1 の digest の大文字小文字差は許容する。"""
    mod = _load_gate_report()
    with tempfile.TemporaryDirectory() as td:
        step1 = Path(td) / "sample-report--step1.md"
        content = (FIXTURES_DIR / "sample-report--step1.md").read_text(encoding="utf-8")
        step1.write_text(
            content.replace(
                "a1b2c3d4e5f67890a1b2c3d4e5f67890"
                "a1b2c3d4e5f67890a1b2c3d4e5f67890",
                "A1B2C3D4E5F67890A1B2C3D4E5F67890"
                "A1B2C3D4E5F67890A1B2C3D4E5F67890",
            ),
            encoding="utf-8",
        )
        result = mod.check_report(
            str(REPORT_FIXTURES_DIR / "sample-report.md"),
            str(step1),
        )
        assert not result["fail"], f"case-only digest difference should PASS: {result}"


def test_report_digest_mismatch_fails():
    """FAIL: report の digest が Step1 envelope と不一致。"""
    mod = _load_gate_report()
    with tempfile.TemporaryDirectory() as td:
        report = Path(td) / "sample-report.md"
        content = (REPORT_FIXTURES_DIR / "sample-report.md").read_text(
            encoding="utf-8"
        )
        report.write_text(
            content.replace(
                "a1b2c3d4e5f67890a1b2c3d4e5f67890"
                "a1b2c3d4e5f67890a1b2c3d4e5f67890",
                "00000000000000000000000000000000"
                "00000000000000000000000000000000",
            ),
            encoding="utf-8",
        )
        result = mod.check_report(
            str(report),
            str(FIXTURES_DIR / "sample-report--step1.md"),
        )
        assert result["fail"], "digest mismatch should FAIL"
        assert any(
            check["id"] == "G-REPORT-RA-DIGEST-001"
            and check["status"] == "FAIL"
            for check in result["checks"]
        ), f"digest mismatch gate result missing: {result}"


def test_gate_report_artifact_dir_cli():
    """PASS: --artifact-dir から report slug 対応の Step1 を解決する。"""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        artifact_dir = tmp / "artifacts"
        artifact_dir.mkdir()
        report = tmp / "sample-report.md"
        shutil.copy2(REPORT_FIXTURES_DIR / "sample-report.md", report)
        shutil.copy2(
            FIXTURES_DIR / "sample-report--step1.md",
            artifact_dir / "sample-report--step1.md",
        )
        result = subprocess.run(
            [
                sys.executable,
                str(_gate_report_path),
                "--artifact-dir",
                str(artifact_dir),
                str(report),
            ],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONPATH": str(GATE_SCRIPTS_DIR)},
        )
        assert result.returncode == 0, (
            f"gate-report --artifact-dir should PASS (got {result.returncode})\n"
            f"stdout: {result.stdout}\nstderr: {result.stderr}"
        )


def test_gate_report_cli_rejects_ac_only_rewrite_with_digest_kept():
    """FAIL: digest と構造が正しくても、AC 本文だけの言い換えは G-REPORT-RA-AC-002 で exit 1。"""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        artifact_dir = tmp / "artifacts"
        artifact_dir.mkdir()
        report = tmp / "sample-report.md"
        original = (REPORT_FIXTURES_DIR / "sample-report.md").read_text(encoding="utf-8")
        assert "artifact gate が正常系 fixture を受理する" in original
        report.write_text(
            original.replace("artifact gate が正常系 fixture を受理する", "artifact gate が fixture を受理しない"),
            encoding="utf-8",
        )
        shutil.copy2(
            FIXTURES_DIR / "sample-report--step1.md",
            artifact_dir / "sample-report--step1.md",
        )
        result = subprocess.run(
            [sys.executable, str(_gate_report_path), "--artifact-dir", str(artifact_dir), str(report)],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONPATH": str(GATE_SCRIPTS_DIR)},
        )
        out = f"\nstdout: {result.stdout}\nstderr: {result.stderr}"
        assert result.returncode == 1, f"AC 本文の改変は exit 1 になるべき (got {result.returncode}){out}"
        assert "G-REPORT-RA-AC-002" in result.stdout, out
        assert "AC-001" in result.stdout, out


def main() -> int:
    tests = [
        # gate-artifact.py expect options
        test_expect_step_match,
        test_expect_step_mismatch,
        test_expect_status_match,
        test_expect_status_mismatch,
        test_expect_both_match,
        test_expect_both_step_mismatch,
        test_no_expect_options_backward_compatible,
        test_no_expect_options_blocked_with_reason,
        test_expect_function_api,
        test_file_not_found_still_exit_2,
        test_step2_report_slug_binding_template_contract,
        # workflow-gate.sh envelope enforcement
        test_step1_requires_tracker,
        test_step2_report_envelope_missing_step1,
        test_step2_report_envelope_missing_step2,
        test_step4_envelope_missing_step3,
        test_step4_envelope_missing_step4,
        test_step4_no_reports_exit_2,
        test_step4_multiple_reports_exit_2,
        # gate-report.py requirements_digest binding
        test_report_digest_matches_step1,
        test_report_digest_case_difference_passes,
        test_report_digest_mismatch_fails,
        test_gate_report_artifact_dir_cli,
        test_gate_report_cli_rejects_ac_only_rewrite_with_digest_kept,
    ]
    passed = 0
    failed = 0
    for t in tests:
        try:
            t()
            passed += 1
        except AssertionError as e:
            print(f"  FAIL: {t.__name__}: {e}", file=sys.stderr)
            failed += 1
        except Exception as e:
            print(f"  ERROR: {t.__name__}: {e}", file=sys.stderr)
            failed += 1

    print(f"[test_envelope_enforcement] {passed}/{passed + failed} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
