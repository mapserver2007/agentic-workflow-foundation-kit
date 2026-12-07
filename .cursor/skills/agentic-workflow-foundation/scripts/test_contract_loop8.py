#!/usr/bin/env python3
"""Step④ loop8: fullmatch / malformed / docs."""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(HERE))
import provision_runtime as prov  # noqa: E402
import resolve_coderabbit as rc  # noqa: E402
import resolve_domain_docs as rd  # noqa: E402
import resolve_quality_gate as rq  # noqa: E402
import runtime_plan as rp  # noqa: E402
import tech_contract as tc  # noqa: E402
from test_contract_fixture import (  # noqa: E402
    base_contract,
    write_sealed_manifest,
)

TECH_SCRIPT = HERE / "tech_contract.py"
SKILL = HERE.parent / "SKILL.md"
SESSION_HANDOVER = ROOT / ".cursor" / "skills" / "session-handover" / "SKILL.md"
SOURCE_MAPPING = HERE.parent / "references" / "source-mapping.md"


def version_fullmatch() -> bool:
    # 形式 pattern は search ではなく fullmatch で評価される。pattern は数字クラスだけで、版の数値は持たない。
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
        marker.write_text('{"tool":{"version":"2.0.0-rc1"}}\n', encoding="utf-8")
        errors = rp.run_preflight(approved, root)
        if not any("2.0.0-rc1" in error for error in errors):
            print("FAIL: suffix value should fail fullmatch", errors, file=sys.stderr)
            return False
    with tempfile.TemporaryDirectory() as tmp:
        doc = Path(tmp) / "TECH.md"
        doc.write_text("# x\n", encoding="utf-8")
        fp = tc.source_fingerprint(doc)
        contract = base_contract(fp, with_file_action=False)
        contract["provisioning"]["preflight_checks"] = [{
            "kind": "json-value-pattern",
            "target": "values.json",
            "pointer": "version",
            "pattern": "^1\\.0\\.0$",
            "evidence_ref": "x",
            "guidance": "exact only",
        }]
        manifest, design = write_sealed_manifest(Path(tmp), contract, "# x\n")
        root = Path(tmp)
        (root / "values.json").write_text('{"version":"1.0.0-beta"}\n', encoding="utf-8")
        errors = rp.run_preflight(tc.load_approved(manifest, design), root)
        if not any("json-value-pattern" in e for e in errors):
            print("FAIL: partial match accepted", errors, file=sys.stderr)
            return False
    return True


def _run_cli(script: Path, args: list[str]) -> tuple[int, str]:
    result = subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True)
    return result.returncode, result.stdout + result.stderr


def malformed_state_runtime_no_traceback_all_clis() -> bool:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        bad = root / "manifest.yaml"
        bad.write_text("tech_contract: [bad]\n", encoding="utf-8")
        design = root / "TECH.md"
        design.write_text("# x\n", encoding="utf-8")
        cases = [
            (TECH_SCRIPT, ["validate", "--design-doc", str(design), "--draft", str(bad), "--check"]),
            (prov.__file__, ["--preflight", "--manifest", str(bad), "--design-doc", str(design)]),
            (prov.__file__, ["--plan", "--manifest", str(bad), "--design-doc", str(design)]),
            (rq.__file__, ["--manifest", str(bad), "--check"]),
            (rc.__file__, ["--manifest", str(bad), "--check"]),
            (rd.__file__, ["--manifest", str(bad), "--check"]),
        ]
        for script, args in cases:
            code, combined = _run_cli(Path(script), args)
            if "Traceback" in combined:
                print(f"FAIL: traceback in {script.name}", combined, file=sys.stderr)
                return False
            if code not in (1, 2):
                print(f"FAIL: unexpected exit {code} from {script.name}", combined, file=sys.stderr)
                return False
            # tech_contract validate は不正入力を exit 2 で返す契約（旧 loop6 malformed_inputs_no_traceback から移管）。
            if Path(script) == TECH_SCRIPT and code != 2:
                print(f"FAIL: tech_contract validate must exit 2, got {code}", combined, file=sys.stderr)
                return False
        marker_bad = root / "manifest-marker.yaml"
        marker_bad.write_text(
            "version: 1\nproject:\n  tech_stack_design_filename: TECH.md\n",
            encoding="utf-8",
        )
        fp = tc.source_fingerprint(design)
        contract = base_contract(fp, with_file_action=False)
        contract["provisioning"]["preflight_checks"] = [{
            "kind": "json-value-pattern",
            "target": ".state/provision-state.json",
            "pointer": "tool.version",
            "pattern": r"\d+\.\d+\.\d+",
            "evidence_ref": "x",
            "guidance": "x",
        }]
        tc.seal_contract(marker_bad, contract, tc.file_digest(marker_bad))
        state = root / ".state" / "provision-state.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text('"not-a-mapping"\n', encoding="utf-8")
        code, combined = _run_cli(
            Path(prov.__file__), ["--preflight", "--manifest", str(marker_bad), "--design-doc", str(design)]
        )
        if "Traceback" in combined or code != 2:
            print("FAIL: malformed state marker should exit 2 without traceback", combined, file=sys.stderr)
            return False
    return True


def docs_contract_only_precise() -> bool:
    handover_lines = SESSION_HANDOVER.read_text(encoding="utf-8").splitlines()
    if len(handover_lines) < 42:
        print("FAIL: session-handover too short", file=sys.stderr)
        return False
    projection_lines = [
        line for line in handover_lines if "resolve_quality_gate.py" in line
    ]
    if any(re.search(r"tech_stack\s*から", line) for line in projection_lines):
        print(
            "FAIL: session-handover still claims tech_stack origin",
            projection_lines,
            file=sys.stderr,
        )
        return False
    if not any(
        re.search(r"tech_contract|quality_gate\.profile", line)
        for line in projection_lines
    ):
        print(
            "FAIL: session-handover missing contract/profile projection",
            projection_lines,
            file=sys.stderr,
        )
        return False
    legacy_patterns = (
        (SKILL, r"workflow_pattern[`\s×]+tech_stack"),
        (SKILL, r"_tech_stack_hash"),
        (SKILL, r"registry compose"),
    )
    for path, pattern in legacy_patterns:
        text = path.read_text(encoding="utf-8")
        if re.search(pattern, text):
            print(f"FAIL: legacy claim matched in {path.name}: {pattern}", file=sys.stderr)
            return False
    for path, needles in (
        (SOURCE_MAPPING, ("executable-exists", "path-exists", "json-value-pattern", "json-key-present")),
    ):
        text = path.read_text(encoding="utf-8")
        for needle in needles:
            if needle not in text:
                print(f"FAIL: {path.name} missing {needle}", file=sys.stderr)
                return False
    return True


def main() -> int:
    checks = {
        "version_fullmatch": version_fullmatch,
        "malformed_state_runtime_no_traceback_all_clis": malformed_state_runtime_no_traceback_all_clis,
        "docs_contract_only_precise": docs_contract_only_precise,
    }
    for name, fn in checks.items():
        if not fn():
            print(f"FAIL: {name}", file=sys.stderr)
            return 1
        print(f"PASS: {name}")
    print("[test_contract_loop8] PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
