#!/usr/bin/env python3
"""plan-gate.sh review の G-PLAN-REVIEW-001 回帰テスト。

tracker fixture を使い、レビュー承認判定が「## レビュー完了承認」節のみを
対象にしていることを検証する。

テストケース:
  - compact 生成骨格: report=PASS（必須 9 節存在）/ review=FAIL（承認未取得）
  - review-approved: review=PASS（承認取得済み、未対応0件）
  - review-pending: review=FAIL（未対応マーカー残存）
  - review-false-positive-exception: review=FAIL（例外承認節の「承認取得済み」で誤通過しない）
  - review-approved-with-hold-elsewhere: review=PASS（他節の「保留」で誤失敗しない）
  - G-PLAN-STATUS-001: 「現在の状況」の updated_at 欠落・3KB 超過は WARN（exit 0 のまま）
"""
from __future__ import annotations

import os
import subprocess
import sys
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent.parent.parent
FIXTURES_DIR = HERE.parent / "fixtures" / "trackers"
PLAN_GATE = ROOT / ".cursor" / "skills" / "session-handover" / "scripts" / "plan-gate.sh"
TMPDIR = ROOT / ".cursor" / ".test-tmp-plan-gate"


def run_plan_gate_text(tracker_text: str, phase: str) -> subprocess.CompletedProcess:
    """Run plan-gate.sh against tracker text in a workspace-internal temp directory."""
    if TMPDIR.exists():
        shutil.rmtree(TMPDIR)
    tracking_dir = TMPDIR / ".cursor" / ".tracking"
    tracking_dir.mkdir(parents=True)
    (tracking_dir / "tracker-test-session.md").write_text(tracker_text, encoding="utf-8")

    env = os.environ.copy()
    env["CURSOR_PROJECT_DIR"] = str(TMPDIR)

    try:
        return subprocess.run(
            ["bash", str(PLAN_GATE), phase],
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
        )
    finally:
        shutil.rmtree(TMPDIR, ignore_errors=True)


def run_plan_gate(tracker_fixture: str, phase: str) -> int:
    """Run plan-gate.sh against a fixture in a workspace-internal temp directory."""
    fixture_path = FIXTURES_DIR / tracker_fixture
    if not fixture_path.exists():
        raise FileNotFoundError(f"fixture not found: {fixture_path}")

    if TMPDIR.exists():
        shutil.rmtree(TMPDIR)
    tracking_dir = TMPDIR / ".cursor" / ".tracking"
    tracking_dir.mkdir(parents=True)
    dest = tracking_dir / "tracker-test-session.md"
    shutil.copy2(fixture_path, dest)

    env = os.environ.copy()
    env["CURSOR_PROJECT_DIR"] = str(TMPDIR)

    try:
        result = subprocess.run(
            ["bash", str(PLAN_GATE), phase],
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
        )
        return result.returncode
    finally:
        shutil.rmtree(TMPDIR, ignore_errors=True)


def test_compact_generated_report_pass():
    """compact 生成骨格は必須 9 節を含むため report=PASS。"""
    rc = run_plan_gate("compact-generated.md", "report")
    assert rc == 0, f"compact-generated.md report should PASS, got exit {rc}"


def test_compact_generated_review_fail():
    """compact 生成骨格は承認未取得のため review=FAIL。"""
    rc = run_plan_gate("compact-generated.md", "review")
    assert rc == 1, f"compact-generated.md review should FAIL, got exit {rc}"


def test_review_approved_pass():
    """承認取得済み + 未対応0件 → review=PASS。"""
    rc = run_plan_gate("review-approved.md", "review")
    assert rc == 0, f"review-approved.md review should PASS, got exit {rc}"


def test_review_pending_fail():
    """未対応マーカー残存 → review=FAIL。"""
    rc = run_plan_gate("review-pending.md", "review")
    assert rc == 1, f"review-pending.md review should FAIL, got exit {rc}"


def test_false_positive_exception_section():
    """例外承認節に「承認取得済み」があってもレビュー承認節が未承認なら review=FAIL。"""
    rc = run_plan_gate("review-false-positive-exception.md", "review")
    assert rc == 1, (
        f"review-false-positive-exception.md review should FAIL "
        f"(例外承認節の「承認取得済み」で誤通過してはならない), got exit {rc}"
    )


def test_hold_elsewhere_no_false_failure():
    """他節に「保留」があってもレビュー承認節が承認取得済みなら review=PASS。"""
    rc = run_plan_gate("review-approved-with-hold-elsewhere.md", "review")
    assert rc == 0, (
        f"review-approved-with-hold-elsewhere.md review should PASS "
        f"(他節の「保留」で誤失敗してはならない), got exit {rc}"
    )


def _fixture_text(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


def test_status_section_ok_has_no_status_warning():
    """updated_at があり 3KB 以内なら G-PLAN-STATUS-001 の WARN は出ない。"""
    result = run_plan_gate_text(_fixture_text("review-approved.md"), "review")
    assert result.returncode == 0, result.stdout
    assert "G-PLAN-STATUS-001" not in result.stdout, result.stdout


def test_status_missing_updated_at_warns_without_failing():
    """updated_at が無い（プレースホルダのみ）→ WARN。必須節は揃っているので exit 0。"""
    result = run_plan_gate_text(_fixture_text("compact-generated.md"), "report")
    assert result.returncode == 0, result.stdout
    assert "[WARN]" in result.stdout and "G-PLAN-STATUS-001" in result.stdout, result.stdout
    assert "updated_at" in result.stdout, result.stdout


def test_status_oversize_warns_without_failing():
    """「現在の状況」が 3KB を超えると WARN。exit 0 のまま。"""
    text = _fixture_text("review-approved.md")
    padding = "- 作業中の発見: " + ("あ" * 200) + "\n"
    text = text.replace("### 作業中の発見\n- なし\n", "### 作業中の発見\n" + padding * 8)
    result = run_plan_gate_text(text, "report")
    assert result.returncode == 0, result.stdout
    assert "G-PLAN-STATUS-001" in result.stdout and "3KB" in result.stdout, result.stdout
    assert "updated_at が無い" not in result.stdout, result.stdout


def test_status_section_is_not_the_review_section():
    """「現在の状況」に「承認取得済み」があっても、レビュー承認節が未承認なら review=FAIL。"""
    text = _fixture_text("review-false-positive-exception.md").replace(
        "- 2026-12-05T02:40Z 方針を確認済み", "- 2026-12-05T02:40Z 承認取得済み（方針）"
    )
    result = run_plan_gate_text(text, "review")
    assert result.returncode == 1, result.stdout


def test_missing_new_sections_fail():
    """「現在の状況」「判断履歴」が無い旧形式の tracker は G-PLAN-SECTION-001 で FAIL。"""
    text = _fixture_text("review-approved.md")
    start = text.index("## 現在の状況")
    end = text.index("## 目的と完了条件")
    text = text[:start] + text[end:]
    text = text[: text.index("## 判断履歴")]
    result = run_plan_gate_text(text, "report")
    assert result.returncode == 1, result.stdout
    assert "G-PLAN-SECTION-001" in result.stdout and "現在の状況" in result.stdout and "判断履歴" in result.stdout, result.stdout


def _section_fail_line(result: subprocess.CompletedProcess) -> str:
    return next((ln for ln in result.stdout.splitlines() if "G-PLAN-SECTION-001" in ln and "[FAIL]" in ln), "")


def test_section_mention_in_prose_does_not_satisfy():
    """見出しが無く、本文で節名に言及しているだけでは必須節を満たさない（部分一致による誤通過の防止）。"""
    text = _fixture_text("review-approved.md")
    assert "## 現在の状況\n" in text and "## 判断履歴\n" in text
    text = text.replace("## 現在の状況\n", "現在の状況は後で書く\n").replace("## 判断履歴\n", "判断履歴は後で書く\n")
    result = run_plan_gate_text(text, "report")
    assert result.returncode == 1, result.stdout
    line = _section_fail_line(result)
    assert "現在の状況" in line and "判断履歴" in line, result.stdout


def test_prefixed_heading_does_not_satisfy_section():
    """「## スコープ外」は「スコープ」節の代わりにならない。"""
    text = _fixture_text("review-approved.md")
    assert "## スコープ\n" in text
    result = run_plan_gate_text(text.replace("## スコープ\n", "## スコープ外\n"), "report")
    assert result.returncode == 1, result.stdout
    assert "スコープ" in _section_fail_line(result), result.stdout


def test_heading_with_trailing_whitespace_and_crlf_still_satisfies():
    """見出し行の末尾の空白と CRLF は許容する（誤 FAIL の防止）。"""
    text = _fixture_text("review-approved.md")
    assert "## 判断履歴\n" in text
    spaced = text.replace("## 判断履歴\n", "## 判断履歴  \n")
    assert run_plan_gate_text(spaced, "report").returncode == 0
    crlf = text.replace("\n", "\r\n")
    result = run_plan_gate_text(crlf, "report")
    assert _section_fail_line(result) == "", result.stdout


def main() -> int:
    tests = [
        test_compact_generated_report_pass,
        test_compact_generated_review_fail,
        test_review_approved_pass,
        test_review_pending_fail,
        test_false_positive_exception_section,
        test_hold_elsewhere_no_false_failure,
        test_status_section_ok_has_no_status_warning,
        test_status_missing_updated_at_warns_without_failing,
        test_status_oversize_warns_without_failing,
        test_status_section_is_not_the_review_section,
        test_missing_new_sections_fail,
        test_section_mention_in_prose_does_not_satisfy,
        test_prefixed_heading_does_not_satisfy_section,
        test_heading_with_trailing_whitespace_and_crlf_still_satisfies,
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

    print(f"[test_plan_gate_review] {passed}/{passed + failed} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
