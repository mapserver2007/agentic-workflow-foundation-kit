#!/usr/bin/env python3
"""Step④ loop7: version pattern fullmatch / 技術固有の推論コードが無いこと。"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import runtime_plan as rp  # noqa: E402
import tech_contract as tc  # noqa: E402
from test_contract_fixture import (  # noqa: E402
    base_contract,
    write_sealed_manifest,
)


def marker_version_mismatch_fails() -> bool:
    """形式 pattern への fullmatch は、suffix 付きの値を不一致として検出し、素の形式の値は受け入れる。

    pattern は数字クラスで書いた形式 pattern で、版の数値は持たない。値は入力にすぎない。
    """
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        design = root / "docs" / "TECH.md"
        design.parent.mkdir(parents=True, exist_ok=True)
        design.write_text("# x\n", encoding="utf-8")
        fp = tc.source_fingerprint(design)
        contract = base_contract(fp, with_file_action=True)
        contract["provisioning"]["command_actions"] = []
        contract["provisioning"]["preflight_checks"] = [{
            "kind": "json-value-pattern",
            "target": ".state/toolchain-state.json",
            "pointer": "tool.version",
            "pattern": r"\d+\.\d+\.\d+",
            "evidence_ref": "x",
            "guidance": "version marker",
        }]
        manifest, design = write_sealed_manifest(root, contract, "# x\n")
        approved = tc.load_approved(manifest, design)
        marker = root / ".state" / "toolchain-state.json"
        marker.parent.mkdir(parents=True, exist_ok=True)
        bad_version = "1.2.3-suffix"
        marker.write_text(
            json.dumps({"tool": {"version": bad_version}}, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        errors = rp.run_preflight(approved, root)
        if not any("json-value-pattern" in e and bad_version in e for e in errors):
            print("FAIL: version mismatch not detected", errors, file=sys.stderr)
            return False
        marker.write_text(
            json.dumps({"tool": {"version": "1.2.3"}}, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        errors = rp.run_preflight(approved, root)
        if any("json-value-pattern" in e for e in errors):
            print("FAIL: well-formed version rejected", errors, file=sys.stderr)
            return False
    return True


def no_tech_specific_active_python() -> bool:
    forbidden = (
        "rebuild_root_tech_contract",
        "dependency-marker",
        "node_modules/.bin/",
    )
    for name in ("tech_contract.py", "runtime_plan.py", "provision_runtime.py"):
        text = (HERE / name).read_text(encoding="utf-8")
        for token in forbidden:
            if token in text:
                print(f"FAIL: {name} contains {token}", file=sys.stderr)
                return False
    if (HERE / "rebuild_root_tech_contract.py").is_file():
        print("FAIL: rebuild_root_tech_contract.py exists", file=sys.stderr)
        return False
    return True


def main() -> int:
    checks = {
        "marker_version_mismatch_fails": marker_version_mismatch_fails,
        "no_tech_specific_active_python": no_tech_specific_active_python,
    }
    for name, fn in checks.items():
        if not fn():
            print(f"FAIL: {name}", file=sys.stderr)
            return 1
        print(f"PASS: {name}")
    print("[test_contract_loop7] PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
