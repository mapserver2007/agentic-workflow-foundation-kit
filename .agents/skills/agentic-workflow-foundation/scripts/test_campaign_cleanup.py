#!/usr/bin/env python3
"""campaign-cleanup.sh の current campaign 保護と削除境界を検査する。"""
from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
from pathlib import Path


HERE = Path(__file__).resolve().parent
TEMPLATE = HERE.parent / "templates" / "skills" / "campaign-cleanup" / "scripts" / "campaign-cleanup.sh.template"
PROJECT_ROOT = HERE.parents[3]
GENERATED_SCRIPT = PROJECT_ROOT / ".agents" / "skills" / "campaign-cleanup" / "scripts" / "campaign-cleanup.sh"
LEGACY_GENERATED_SCRIPT = PROJECT_ROOT / ".agents" / "skills" / "session-handover" / "scripts" / "campaign-cleanup.sh"


def write_script(root: Path) -> Path:
    script = root / "campaign-cleanup.sh"
    script.write_text(TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def run(script: Path, root: Path, *args: str, extra_env: dict[str, str] | None = None):
    env = dict(os.environ)
    env["CURSOR_PROJECT_DIR"] = str(root)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        ["/bin/bash", str(script), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def state(root: Path, session_id: str, campaign_id: str) -> None:
    path = root / ".cursor" / ".session" / f"{session_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"session_id": session_id, "campaign_id": campaign_id}),
        encoding="utf-8",
    )


def touch(root: Path, relative: str, content: str = "runtime\n") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def touch_bytes(root: Path, relative: str, content: bytes) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def test_inventory_and_apply_protect_current_campaign() -> None:
    with tempfile.TemporaryDirectory(prefix="campaign-cleanup-") as tmp:
        root = Path(tmp)
        session_dir = root / ".cursor" / ".session"
        session_dir.mkdir(parents=True)
        state(root, "S1", "C1")
        state(root, "S2", "C1")
        state(root, "S3", "C2")

        touch(
            root,
            ".agents/.tracking/tracker-C1.md",
            "campaign_slug: TICKET-current\n"
            "report_path: docs/agent-tasks/reports/TICKET-report.md\n"
            ".agents/.artifacts/TICKET-current--step1.md\n",
        )
        touch(root, ".agents/.tracking/tracker-C2.md")
        touch(root, ".agents/.artifacts/TICKET-current--step1.md", "campaign_slug: TICKET-current\n")
        touch(root, ".agents/.artifacts/TICKET-current-extra--step1.md")
        touch(root, ".agents/.artifacts/TICKET-other--step1.md")
        touch(
            root,
            ".agents/.artifacts/TICKET-report--step1.md",
            "report_slug: TICKET-current\nreport_path: docs/agent-tasks/reports/TICKET-report.md\n",
        )
        touch(root, ".agents/.artifacts/C1--step1.md", "campaign_slug: C1\n")
        touch(root, "docs/agent-tasks/reports/TICKET-report.md", "campaign_id: C1\n")
        touch(root, "docs/agent-tasks/reports/archives/TICKET-archive.md", "campaign_id: C1\n")
        touch(root, ".cursor/.session/S1.turns.jsonl")
        touch(root, ".cursor/.session/S1.progress.jsonl")
        touch(root, ".cursor/.session/S1.lock")
        touch(root, ".cursor/.session/S2.turns.jsonl")
        touch(root, ".cursor/.session/S2.lock")
        touch(root, ".cursor/.session/S3.turns.jsonl")
        touch(root, ".cursor/.session/S3.lock")
        touch(root, ".cursor/.session/handoff-S2.md")
        touch(root, ".cursor/.session/handoff-S3.md")
        touch(root, ".cursor/.session/handoff-consumed-S1-100.md")
        touch(root, ".cursor/.session/handoff-consumed-S3-200.md")
        touch(root, ".cursor/.session/compact-events.jsonl")

        script = write_script(root)
        inventory = run(script, root, "inventory", "--current-session-id", "S1")
        assert inventory.returncode == 0, inventory.stderr
        assert "current-campaign-id: C1" in inventory.stdout
        assert ".agents/.tracking/tracker-C1.md" in inventory.stdout.split("--- delete candidates ---")[0]
        assert ".cursor/.session/S2.lock" in inventory.stdout.split("--- delete candidates ---")[0]
        assert ".cursor/.session/handoff-consumed-S1-100.md" in inventory.stdout.split(
            "--- delete candidates ---"
        )[0]
        delete_section = inventory.stdout.split("--- delete candidates ---", 1)[1]
        assert ".agents/.tracking/tracker-C2.md" in delete_section
        assert ".cursor/.session/S3.turns.jsonl" in delete_section
        assert ".cursor/.session/handoff-S3.md" in delete_section
        assert ".cursor/.session/compact-events.jsonl" in delete_section
        assert ".agents/.artifacts/TICKET-current-extra--step1.md" in delete_section
        assert ".agents/.artifacts/TICKET-other--step1.md" in delete_section
        assert ".agents/.artifacts/TICKET-report--step1.md" in delete_section
        assert ".agents/.artifacts/C1--step1.md" in delete_section

        applied = run(script, root, "apply", "--current-session-id", "S1")
        assert applied.returncode == 0, applied.stderr
        assert "deleted: 11" in applied.stdout, applied.stdout
        for relative in (
            ".agents/.tracking/tracker-C1.md",
            ".agents/.artifacts/TICKET-current--step1.md",
            ".cursor/.session/S1.json",
            ".cursor/.session/S2.json",
            ".cursor/.session/S1.turns.jsonl",
            ".cursor/.session/S2.lock",
            ".cursor/.session/handoff-S2.md",
            ".cursor/.session/handoff-consumed-S1-100.md",
        ):
            assert (root / relative).is_file(), f"current campaign runtime was deleted: {relative}"
        for relative in (
            ".agents/.tracking/tracker-C2.md",
            ".agents/.artifacts/TICKET-current-extra--step1.md",
            ".agents/.artifacts/TICKET-other--step1.md",
            ".agents/.artifacts/TICKET-report--step1.md",
            ".agents/.artifacts/C1--step1.md",
            ".cursor/.session/S3.json",
            ".cursor/.session/S3.turns.jsonl",
            ".cursor/.session/handoff-S3.md",
            ".cursor/.session/handoff-consumed-S3-200.md",
            ".cursor/.session/compact-events.jsonl",
        ):
            assert not (root / relative).exists(), f"other runtime remains: {relative}"
        assert (root / "docs/agent-tasks/reports/TICKET-report.md").is_file()
        assert (root / "docs/agent-tasks/reports/archives/TICKET-archive.md").is_file()


def test_current_state_and_path_safety_fail_closed() -> None:
    with tempfile.TemporaryDirectory(prefix="campaign-cleanup-safety-") as tmp:
        root = Path(tmp)
        script = write_script(root)
        touch(root, ".agents/.tracking/tracker-OLD.md")

        missing = run(script, root, "inventory", "--current-session-id", "MISSING")
        assert missing.returncode == 1
        assert (root / ".agents/.tracking/tracker-OLD.md").is_file()

        state(root, "S1", "C1")
        outside = touch(root, "outside.txt", "keep\n")
        link = root / ".agents" / ".tracking" / "tracker-C2.md"
        link.symlink_to(outside)
        symlink_result = run(script, root, "apply", "--current-session-id", "S1")
        assert symlink_result.returncode == 2
        assert outside.is_file()
        assert link.is_symlink()


def test_undetermined_artifact_is_retained_without_blocking_when_current_has_no_keys() -> None:
    with tempfile.TemporaryDirectory(prefix="campaign-cleanup-ownership-") as tmp:
        root = Path(tmp)
        script = write_script(root)
        state(root, "S1", "C1")
        artifact = touch(root, ".agents/.artifacts/OTHER--step1.md")

        # current tracker 欠落: 全体停止せず、所属不明の artifact だけ保持する
        missing_tracker = run(script, root, "apply", "--current-session-id", "S1")
        assert missing_tracker.returncode == 0, missing_tracker.stderr
        assert artifact.is_file()
        assert "--- undetermined (retained) ---" in missing_tracker.stdout
        assert ".agents/.artifacts/OTHER--step1.md" in missing_tracker.stdout.split(
            "--- undetermined (retained) ---", 1
        )[1]
        assert ".agents/.artifacts/OTHER--step1.md" not in missing_tracker.stdout.split(
            "--- delete candidates ---", 1
        )[1].split("--- undetermined (retained) ---", 1)[0]

        # current tracker はあるが所有キーが 0 件: 同様に保持する
        touch(root, ".agents/.tracking/tracker-C1.md", "report_path: docs/report.md\n")
        empty_keys = run(script, root, "inventory", "--current-session-id", "S1")
        assert empty_keys.returncode == 0, empty_keys.stderr
        assert "--- undetermined (retained) ---" in empty_keys.stdout
        assert artifact.is_file()


def test_other_tracker_claim_breaks_tracker_artifact_cycle() -> None:
    with tempfile.TemporaryDirectory(prefix="campaign-cleanup-cycle-") as tmp:
        root = Path(tmp)
        script = write_script(root)
        state(root, "S1", "C1")
        state(root, "S2", "C2")
        # current tracker には所有キーが無い（循環が起きていた状態）
        current_tracker = touch(root, ".agents/.tracking/tracker-C1.md", "report_path: docs/report.md\n")
        other_tracker = touch(
            root,
            ".agents/.tracking/tracker-C2.md",
            "campaign_slug: DONE-slug\n` .agents/.artifacts/DONE-ref--step1.md `\n",
        )
        claimed_by_slug = touch(root, ".agents/.artifacts/DONE-slug--step1.md")
        claimed_by_path = touch(root, ".agents/.artifacts/DONE-ref--step2.md")
        orphan = touch(root, ".agents/.artifacts/ORPHAN--step1.md")
        # slug は substring 照合しない
        near_miss = touch(root, ".agents/.artifacts/DONE-slug-extra--step1.md")

        result = run(script, root, "apply", "--current-session-id", "S1")
        assert result.returncode == 0, result.stderr
        assert current_tracker.is_file()
        assert (root / ".cursor/.session/S1.json").is_file()
        assert not other_tracker.exists()
        assert not (root / ".cursor/.session/S2.json").exists()
        assert not claimed_by_slug.exists()
        assert not claimed_by_path.exists()
        assert orphan.is_file()
        assert near_miss.is_file()
        assert "deleted: 4" in result.stdout, result.stdout


def test_current_claim_wins_over_other_tracker_claim() -> None:
    with tempfile.TemporaryDirectory(prefix="campaign-cleanup-collision-") as tmp:
        root = Path(tmp)
        script = write_script(root)
        state(root, "S1", "C1")
        touch(root, ".agents/.tracking/tracker-C1.md", "campaign_slug: SHARED\n")
        other_tracker = touch(root, ".agents/.tracking/tracker-C2.md", "campaign_slug: SHARED\n")
        shared = touch(root, ".agents/.artifacts/SHARED--step1.md")

        result = run(script, root, "apply", "--current-session-id", "S1")
        assert result.returncode == 0, result.stderr
        assert shared.is_file()
        assert not other_tracker.exists()


def test_unreadable_other_tracker_does_not_block_cleanup() -> None:
    with tempfile.TemporaryDirectory(prefix="campaign-cleanup-other-unreadable-") as tmp:
        root = Path(tmp)
        script = write_script(root)
        state(root, "S1", "C1")
        touch(root, ".agents/.tracking/tracker-C1.md", "report_path: docs/report.md\n")
        other_tracker = touch_bytes(root, ".agents/.tracking/tracker-C2.md", b"campaign_slug: \xff\n")
        artifact = touch(root, ".agents/.artifacts/OTHER--step1.md")

        result = run(script, root, "apply", "--current-session-id", "S1")
        assert result.returncode == 0, result.stderr
        assert not other_tracker.exists()
        assert artifact.is_file()
        assert "--- undetermined (retained) ---" in result.stdout


def test_tracker_read_failure_and_broken_other_state_abort_without_deletion() -> None:
    with tempfile.TemporaryDirectory(prefix="campaign-cleanup-read-failure-") as tmp:
        root = Path(tmp)
        script = write_script(root)
        state(root, "S1", "C1")
        tracker = touch_bytes(root, ".agents/.tracking/tracker-C1.md", b"campaign_slug: \xff\n")
        artifact = touch(root, ".agents/.artifacts/OTHER--step1.md")

        unreadable = run(script, root, "apply", "--current-session-id", "S1")
        assert unreadable.returncode == 2
        assert tracker.is_file()
        assert artifact.is_file()

        tracker.write_text("campaign_slug: TICKET-current\n", encoding="utf-8")
        broken_state = touch_bytes(root, ".cursor/.session/S2.json", b"{\xff")
        blocked = run(script, root, "apply", "--current-session-id", "S1")
        assert blocked.returncode == 2
        assert broken_state.is_file()
        assert artifact.is_file()


def test_explicit_tracker_artifact_path_is_authoritative() -> None:
    with tempfile.TemporaryDirectory(prefix="campaign-cleanup-explicit-path-") as tmp:
        root = Path(tmp)
        script = write_script(root)
        state(root, "S1", "C1")
        touch(
            root,
            ".agents/.tracking/tracker-C1.md",
            "` .agents/.artifacts/EXPLICIT--step1.md `\n",
        )
        protected = touch(root, ".agents/.artifacts/EXPLICIT--step1.md")
        extra = touch(root, ".agents/.artifacts/EXPLICIT-extra--step1.md")

        result = run(script, root, "apply", "--current-session-id", "S1")
        assert result.returncode == 0, result.stderr
        assert protected.is_file()
        assert not extra.exists()


def test_tracked_file_is_rejected_before_delete() -> None:
    with tempfile.TemporaryDirectory(prefix="campaign-cleanup-tracked-") as tmp:
        root = Path(tmp)
        script = write_script(root)
        state(root, "S1", "C1")
        candidate = touch(root, ".agents/.tracking/tracker-C2.md")
        fake_bin = root / "fake-bin"
        fake_bin.mkdir()
        fake_git = fake_bin / "git"
        fake_git.write_text(
            "#!/usr/bin/env bash\n"
            'case "$*" in\n'
            '  *"rev-parse --show-toplevel"*) exit 0 ;;\n'
            '  *"ls-files"*) exit 0 ;;\n'
            "esac\n"
            "exit 1\n",
            encoding="utf-8",
        )
        fake_git.chmod(fake_git.stat().st_mode | stat.S_IXUSR)
        result = run(
            script,
            root,
            "apply",
            "--current-session-id",
            "S1",
            extra_env={"PATH": f"{fake_bin}:{os.environ.get('PATH', '')}"},
        )
        assert result.returncode == 2
        assert candidate.is_file()


def test_empty_runtime_directories_do_not_abort_under_set_u() -> None:
    with tempfile.TemporaryDirectory(prefix="campaign-cleanup-empty-dirs-") as tmp:
        root = Path(tmp)
        state(root, "S1", "C1")
        (root / ".agents" / ".artifacts").mkdir(parents=True)
        (root / ".agents" / ".tracking").mkdir(parents=True)
        script = write_script(root)
        inventory = run(script, root, "inventory", "--current-session-id", "S1")
        assert inventory.returncode == 0, inventory.stderr
        assert "current-campaign-id: C1" in inventory.stdout
        applied = run(script, root, "apply", "--current-session-id", "S1")
        assert applied.returncode == 0, applied.stderr
        assert "deleted: 0" in applied.stdout
        assert (root / ".cursor" / ".session" / "S1.json").is_file()


def test_invalid_arguments_and_allowlist_are_rejected() -> None:
    with tempfile.TemporaryDirectory(prefix="campaign-cleanup-arguments-") as tmp:
        root = Path(tmp)
        script = write_script(root)
        invalid_sid = run(script, root, "inventory", "--current-session-id", "../S1")
        assert invalid_sid.returncode == 2

        state(root, "S1", "C1")
        unknown = touch(root, ".cursor/.session/not-allowlisted.tmp")
        result = run(script, root, "inventory", "--current-session-id", "S1")
        assert result.returncode == 2
        assert unknown.is_file()


def test_reread_markers_are_protected_for_current_and_deleted_for_others() -> None:
    with tempfile.TemporaryDirectory(prefix="campaign-cleanup-reread-") as tmp:
        root = Path(tmp)
        state(root, "S1", "C1")
        state(root, "S3", "C2")
        touch(root, ".agents/.tracking/tracker-C1.md")
        touch(root, ".agents/.tracking/tracker-C2.md")
        touch(root, ".cursor/.session/S1.pending-reread", '{"retry":false}\n')
        touch(root, ".cursor/.session/S1.reread-inflight", '{"retry":false}\n')
        touch(root, ".cursor/.session/S3.pending-reread", '{"retry":false}\n')
        touch(root, ".cursor/.session/S3.reread-inflight", '{"retry":true}\n')
        # 共有ログ（compact-events.jsonl と同じく常に削除対象で、allowlist 外として exit 2 にならない）
        touch(root, ".cursor/.session/compact-reread-outcomes.jsonl", '{"outcome":"verified"}\n')

        script = write_script(root)
        inventory = run(script, root, "inventory", "--current-session-id", "S1")
        assert inventory.returncode == 0, inventory.stderr
        protected, delete_section = inventory.stdout.split("--- delete candidates ---", 1)
        assert ".cursor/.session/S1.pending-reread" in protected
        assert ".cursor/.session/S1.reread-inflight" in protected
        for relative in (
            ".cursor/.session/S3.pending-reread",
            ".cursor/.session/S3.reread-inflight",
            ".cursor/.session/compact-reread-outcomes.jsonl",
        ):
            assert relative in delete_section, f"not a delete candidate: {relative}"
            assert relative not in protected, f"unexpectedly protected: {relative}"

        applied = run(script, root, "apply", "--current-session-id", "S1")
        assert applied.returncode == 0, applied.stderr
        assert (root / ".cursor/.session/S1.pending-reread").is_file()
        assert (root / ".cursor/.session/S1.reread-inflight").is_file()
        for relative in (
            ".cursor/.session/S3.pending-reread",
            ".cursor/.session/S3.reread-inflight",
            ".cursor/.session/compact-reread-outcomes.jsonl",
        ):
            assert not (root / relative).exists(), f"other runtime remains: {relative}"


def test_tracker_nudge_marker() -> None:
    """tracker-nudge マーカーは current campaign では保護し、他では削除する。"""
    with tempfile.TemporaryDirectory(prefix="campaign-cleanup-nudge-") as tmp:
        root = Path(tmp)
        state(root, "S1", "C1")
        state(root, "S3", "C2")
        touch(root, ".agents/.tracking/tracker-C1.md")
        touch(root, ".agents/.tracking/tracker-C2.md")
        touch(root, ".cursor/.session/S1.tracker-nudge", "1796476890\n")
        touch(root, ".cursor/.session/S3.tracker-nudge", "1796476890\n")

        script = write_script(root)
        inventory = run(script, root, "inventory", "--current-session-id", "S1")
        assert inventory.returncode == 0, inventory.stderr
        protected, delete_section = inventory.stdout.split("--- delete candidates ---", 1)
        assert ".cursor/.session/S1.tracker-nudge" in protected, "current marker is not protected"
        assert ".cursor/.session/S3.tracker-nudge" in delete_section, "not a delete candidate"

        applied = run(script, root, "apply", "--current-session-id", "S1")
        assert applied.returncode == 0, applied.stderr
        assert (root / ".cursor/.session/S1.tracker-nudge").is_file()
        assert not (root / ".cursor/.session/S3.tracker-nudge").exists(), "other runtime remains"


def test_legacy_markers_stop_with_guidance() -> None:
    """旧版の checkpoint / pending-handoff マーカーは allowlist に含めない。残っていれば何も削除せず停止し、手動削除を案内する。"""
    for legacy in ("S3.checkpoint", "S3.pending-handoff", "S1.checkpoint", "S1.pending-handoff"):
        with tempfile.TemporaryDirectory(prefix="campaign-cleanup-legacy-") as tmp:
            root = Path(tmp)
            state(root, "S1", "C1")
            state(root, "S3", "C2")
            touch(root, ".agents/.tracking/tracker-C1.md")
            touch(root, ".agents/.tracking/tracker-C2.md")
            touch(root, ".cursor/.session/S3.tracker-nudge", "1796476890\n")
            touch(root, f".cursor/.session/{legacy}", "15\n")

            script = write_script(root)
            for command in ("inventory", "apply"):
                result = run(script, root, command, "--current-session-id", "S1")
                assert result.returncode != 0, f"{command} must stop for {legacy}: {result.stdout}"
                message = result.stdout + result.stderr
                assert f".cursor/.session/{legacy}" in message, (legacy, message)
                assert "手動で削除" in message, (legacy, message)
            assert (root / ".cursor/.session/S3.tracker-nudge").exists(), "apply must not delete anything when stopping"
            assert (root / f".cursor/.session/{legacy}").exists(), "legacy marker must stay for manual removal"


def test_agents_and_cursor_siblings_are_never_touched() -> None:
    """`.agents/` の runtime 以外（skills / docs）と `.cursor/` の Cursor 固有物は削除対象に含めない。"""
    with tempfile.TemporaryDirectory(prefix="campaign-cleanup-siblings-") as tmp:
        root = Path(tmp)
        state(root, "S1", "C1")
        touch(root, ".agents/.tracking/tracker-C1.md")
        touch(root, ".agents/.tracking/tracker-C2.md")
        untouched = (
            ".agents/skills/example/SKILL.md",
            ".agents/skills/example/scripts/run.sh",
            ".agents/docs/APP_DESIGN_BESTPRACTICE.md",
            ".cursor/hooks/guard-git-write.sh",
            ".cursor/hooks.json",
            ".cursor/rules/00-init.mdc",
            ".cursor/plans/example.plan.md",
        )
        for relative in untouched:
            touch(root, relative)

        script = write_script(root)
        inventory = run(script, root, "inventory", "--current-session-id", "S1")
        assert inventory.returncode == 0, inventory.stderr
        for relative in untouched:
            assert relative not in inventory.stdout, f"sibling listed in plan: {relative}"

        applied = run(script, root, "apply", "--current-session-id", "S1")
        assert applied.returncode == 0, applied.stderr
        assert not (root / ".agents/.tracking/tracker-C2.md").exists()
        for relative in untouched:
            assert (root / relative).is_file(), f"sibling was deleted: {relative}"


def test_generated_script_uses_skill_owned_path() -> None:
    assert GENERATED_SCRIPT.is_file(), f"generated script is missing: {GENERATED_SCRIPT}"
    assert not LEGACY_GENERATED_SCRIPT.exists(), f"legacy script remains: {LEGACY_GENERATED_SCRIPT}"


def main() -> int:
    tests = (
        test_inventory_and_apply_protect_current_campaign,
        test_current_state_and_path_safety_fail_closed,
        test_undetermined_artifact_is_retained_without_blocking_when_current_has_no_keys,
        test_other_tracker_claim_breaks_tracker_artifact_cycle,
        test_current_claim_wins_over_other_tracker_claim,
        test_unreadable_other_tracker_does_not_block_cleanup,
        test_tracker_read_failure_and_broken_other_state_abort_without_deletion,
        test_explicit_tracker_artifact_path_is_authoritative,
        test_tracked_file_is_rejected_before_delete,
        test_empty_runtime_directories_do_not_abort_under_set_u,
        test_invalid_arguments_and_allowlist_are_rejected,
        test_reread_markers_are_protected_for_current_and_deleted_for_others,
        test_tracker_nudge_marker,
        test_legacy_markers_stop_with_guidance,
        test_agents_and_cursor_siblings_are_never_touched,
        test_generated_script_uses_skill_owned_path,
    )
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            print(f"[test_campaign_cleanup] FAIL: {test.__name__}: {exc}")
            return 1
    print(f"[test_campaign_cleanup] PASS ({len(tests)}/{len(tests)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
