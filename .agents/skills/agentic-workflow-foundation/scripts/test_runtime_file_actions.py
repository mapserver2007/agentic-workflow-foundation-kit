#!/usr/bin/env python3
"""runtime_plan の file action（plan 時の競合検出・dry-run・drift 拒否・原子的な書込み）の回帰。"""
from __future__ import annotations

import stat
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import runtime_plan as rp  # noqa: E402
import tech_contract as tc  # noqa: E402
from test_contract_fixture import base_contract, write_sealed_manifest  # noqa: E402


def _action(target: str, content: str, conflict_policy: str = "merge_owned") -> dict:
    return {
        "kind": "create-if-missing",
        "target": target,
        "ownership": "tool",
        "conflict_policy": conflict_policy,
        "evidence_ref": "fixture",
        "content": content,
    }


def _block_action(target: str, stub: str) -> dict:
    return {
        "kind": "owned-text-block",
        "target": target,
        "ownership": "project",
        "conflict_policy": "merge_owned",
        "evidence_ref": "fixture",
        "comment_prefix": "#",
        "block_id": "fixture-entry",
        "entries": [{"name": stub, "defined_pattern": f"^{stub}:", "content": f"{stub}:\n"}],
    }


def _failing_named_temporary_file(real_factory):
    def factory(*args, **kwargs):
        actual = real_factory(*args, **kwargs)

        class FailingWrite:
            name = actual.name

            def __enter__(self):
                return self

            def write(self, payload):
                raise OSError("injected write failure")

            def __exit__(self, exc_type, exc, traceback):
                actual.close()
                return False

        return FailingWrite()

    return factory


def test_atomic_write_modes_and_cleanup(root: Path) -> None:
    existing = root / "mode-existing.txt"
    existing.write_text("before\n", encoding="utf-8")
    existing.chmod(0o640)
    rp.apply_file_action(_block_action(existing.name, "after"), root)
    assert existing.read_text(encoding="utf-8").startswith("before\n")
    assert "after:\n" in existing.read_text(encoding="utf-8")
    assert stat.S_IMODE(existing.stat().st_mode) == 0o640

    created = root / "mode-created.txt"
    rp.apply_file_action(_action(created.name, "created\n"), root)
    assert stat.S_IMODE(created.stat().st_mode) == 0o644

    marker = root / "state.txt"
    marker.write_text("ready\n", encoding="utf-8")
    marker.chmod(0o600)
    rp.apply_file_action(_block_action(marker.name, "first"), root)
    assert stat.S_IMODE(marker.stat().st_mode) == 0o600

    new_block = root / "new-block.txt"
    rp.apply_file_action(_block_action(new_block.name, "fresh"), root)
    assert stat.S_IMODE(new_block.stat().st_mode) == 0o644

    write_failure = root / "write-failure.txt"
    real_factory = tempfile.NamedTemporaryFile
    before_entries = set(root.iterdir())
    with patch(
        "runtime_plan.tempfile.NamedTemporaryFile",
        side_effect=_failing_named_temporary_file(real_factory),
    ):
        try:
            rp.apply_file_action(_action(write_failure.name, "content\n"), root)
        except OSError:
            pass
        else:
            raise AssertionError("write failure must propagate")
    assert not write_failure.exists()
    assert set(root.iterdir()) == before_entries

    before = marker.read_bytes()
    before_entries = set(root.iterdir())
    with patch("runtime_plan.os.replace", side_effect=OSError("injected replace failure")):
        try:
            rp.apply_file_action(_block_action(marker.name, "second"), root)
        except OSError:
            pass
        else:
            raise AssertionError("replace failure must propagate")
    assert marker.read_bytes() == before
    assert set(root.iterdir()) == before_entries


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        design = root / "docs" / "TECH.md"
        design.parent.mkdir(parents=True, exist_ok=True)
        design_text = "# fixture\n"
        design.write_text(design_text, encoding="utf-8")
        fp = tc.source_fingerprint(design)
        contract = base_contract(fp)
        owned = _action("generated/config.txt", "contract-owned\n", conflict_policy="fail")
        contract["runtime_materialization"]["actions"] = [owned]
        manifest, design = write_sealed_manifest(root, contract, design_text)
        approved = tc.load_approved(manifest, design)

        rp.build_plan(approved, root)
        rp.apply_file_action(owned, root, dry_run=True)
        target = root / "generated/config.txt"
        if target.exists():
            print("FAIL: dry-run wrote target")
            return 1
        rp.apply_file_action(owned, root, dry_run=False)
        if target.read_text(encoding="utf-8") != "contract-owned\n":
            print("FAIL: apply via runtime_plan")
            return 1

        # 所有権の競合は plan の時点で止め、apply の途中まで書き換えることを防ぐ
        target.write_text("drift\n", encoding="utf-8")
        try:
            rp.build_plan(approved, root)
        except ValueError as exc:
            if "generated/config.txt" not in str(exc):
                print("FAIL: unexpected plan conflict message", exc)
                return 1
        else:
            print("FAIL: plan accepted an ownership conflict")
            return 1
        if target.read_text(encoding="utf-8") != "drift\n":
            print("FAIL: plan wrote the conflicting target")
            return 1
        try:
            rp.apply_file_action(owned, root, dry_run=False)
        except ValueError:
            pass
        else:
            print("FAIL: drift was accepted")
            return 1
        try:
            test_atomic_write_modes_and_cleanup(root)
        except AssertionError as exc:
            print(f"FAIL: atomic write regression: {exc}", file=sys.stderr)
            return 1
    print("[test_runtime_file_actions] PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
