#!/usr/bin/env python3
"""旧配置（.cursor/{skills,docs,.tracking,.artifacts}）から .agents/ への移行契約を検査する。

- 共通層に移るのは skills / docs / .tracking / .artifacts のみ
- Cursor 固有層（hooks / rules / .session / plans / hooks.json / cli.json）は移さない
- ~/.cursor/skills（個人 updater の配置先）は移さない
- root manifest の旧値は、解決時（dict）と generate 時（ファイル）の両方で .agents/ へ寄る
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
GENLIB_DIR = ROOT / ".agents" / "skills" / "agentic-workflow-engine" / "scripts"
if str(GENLIB_DIR) not in sys.path:
    sys.path.insert(0, str(GENLIB_DIR))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import run_resolved_engine as rre  # noqa: E402


def test_shared_layer_paths_are_rewritten() -> None:
    for kind in ("skills", "docs", ".tracking", ".artifacts"):
        text = f"path: .cursor/{kind}/x"
        assert rre.normalize_legacy_paths_text(text) == f"path: .agents/{kind}/x", kind


def test_cursor_specific_paths_are_kept() -> None:
    for kept in (
        ".cursor/hooks/guard-git-write.sh",
        ".cursor/hooks.json",
        ".cursor/rules/00-init.mdc",
        ".cursor/.session/S1.json",
        ".cursor/plans/x.plan.md",
        ".cursor/cli.json",
    ):
        assert rre.normalize_legacy_paths_text(kept) == kept, kept


def test_personal_updater_home_is_kept() -> None:
    for kept in (
        "~/.cursor/skills/agentic-workflow-update/SKILL.md",
        "--update-skill-home ~/.cursor/skills",
    ):
        assert rre.normalize_legacy_paths_text(kept) == kept, kept


def test_rewrite_is_idempotent() -> None:
    once = rre.normalize_legacy_paths_text("a .cursor/skills/x b .cursor/.tracking/tracker-{campaign_id}.md")
    assert rre.normalize_legacy_paths_text(once) == once


def test_dict_normalization_recurses_into_nested_values() -> None:
    value = {
        "project": {"tracking_artifact": ".cursor/.tracking/tracker-{campaign_id}.md"},
        "agent_workflow": {"artifact": {"dir": ".cursor/.artifacts"}, "list": [".cursor/skills/x", 1, None]},
        "keep": {"session": ".cursor/.session/{session_id}.json"},
    }
    result = rre._normalize_legacy_paths(value)
    assert result["project"]["tracking_artifact"] == ".agents/.tracking/tracker-{campaign_id}.md"
    assert result["agent_workflow"]["artifact"]["dir"] == ".agents/.artifacts"
    assert result["agent_workflow"]["list"] == [".agents/skills/x", 1, None]
    assert result["keep"]["session"] == ".cursor/.session/{session_id}.json"
    assert value["project"]["tracking_artifact"].startswith(".cursor/"), "input must not be mutated"


def test_root_manifest_file_is_migrated_once() -> None:
    with tempfile.TemporaryDirectory(prefix="legacy-path-migration-") as tmp:
        path = Path(tmp) / "manifest.yaml"
        path.write_text(
            'project:\n  tracking_artifact: ".cursor/.tracking/tracker-{campaign_id}.md"\n'
            'agent_workflow:\n  artifact:\n    dir: ".cursor/.artifacts"\n'
            "# 個人 updater は ~/.cursor/skills のまま\n",
            encoding="utf-8",
        )
        assert rre._migrate_root_manifest_legacy_paths(str(path)) == 0
        text = path.read_text(encoding="utf-8")
        assert ".agents/.tracking/tracker-{campaign_id}.md" in text
        assert '".agents/.artifacts"' in text
        assert "~/.cursor/skills" in text
        before = text
        assert rre._migrate_root_manifest_legacy_paths(str(path)) == 0
        assert path.read_text(encoding="utf-8") == before, "second run must be a no-op"


def test_missing_root_manifest_is_a_no_op() -> None:
    with tempfile.TemporaryDirectory(prefix="legacy-path-migration-") as tmp:
        assert rre._migrate_root_manifest_legacy_paths(str(Path(tmp) / "manifest.yaml")) == 0


def main() -> int:
    tests = (
        test_shared_layer_paths_are_rewritten,
        test_cursor_specific_paths_are_kept,
        test_personal_updater_home_is_kept,
        test_rewrite_is_idempotent,
        test_dict_normalization_recurses_into_nested_values,
        test_root_manifest_file_is_migrated_once,
        test_missing_root_manifest_is_a_no_op,
    )
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            print(f"[test_legacy_path_migration] FAIL: {test.__name__}: {exc}")
            return 1
    print(f"[test_legacy_path_migration] PASS ({len(tests)}/{len(tests)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
