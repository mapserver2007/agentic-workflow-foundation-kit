#!/usr/bin/env python3
"""Step④ loop9: malformed preflight fatal / 廃止した雛形モードの拒否。"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(HERE))
import provision_runtime as prov  # noqa: E402
import runtime_plan as rp  # noqa: E402
import tech_contract as tc  # noqa: E402
from test_contract_fixture import (  # noqa: E402
    base_contract,
    bootstrap_root,
    write_sealed_manifest,
)

TECH_SCRIPT = HERE / "tech_contract.py"
RETIRED_MESSAGE = "雛形モードは廃止"


def _run_cli(script: str, args: list[str]) -> tuple[int, str]:
    result = subprocess.run([sys.executable, script, *args], capture_output=True, text=True)
    return result.returncode, result.stdout + result.stderr


def _preflight_contract(root: Path, checks: list[dict], *, with_file: bool = True) -> tuple[Path, Path]:
    design = root / "docs" / "TECH.md"
    design.parent.mkdir(parents=True, exist_ok=True)
    design.write_text("# x\n", encoding="utf-8")
    fp = tc.source_fingerprint(design)
    contract = base_contract(fp, with_file_action=with_file)
    contract["provisioning"]["preflight_checks"] = checks
    contract["provisioning"]["command_actions"] = []
    return write_sealed_manifest(root, contract, "# x\n")


def _assert_fatal_cli(script: str, args: list[str]) -> bool:
    code, combined = _run_cli(script, args)
    if "Traceback" in combined:
        print(f"FAIL: traceback in {Path(script).name}", combined, file=sys.stderr)
        return False
    if code != 2:
        print(f"FAIL: expected exit 2 from {Path(script).name}, got {code}", combined, file=sys.stderr)
        return False
    return True


def _assert_fatal_preflight_clis(root: Path, design: Path) -> bool:
    manifest = root / "manifest.yaml"
    return _assert_fatal_cli(
        prov.__file__,
        ["--preflight", "--manifest", str(manifest), "--design-doc", str(design)],
    )


def _assert_fatal_plan_cli(root: Path, design: Path) -> bool:
    manifest = root / "manifest.yaml"
    return _assert_fatal_cli(
        prov.__file__,
        ["--plan", "--manifest", str(manifest), "--design-doc", str(design)],
    )


def json_key_present_scalar_fatal() -> bool:
    payloads = ('"scalar"', "[1, 2, 3]", "42")
    for payload in payloads:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest, design = _preflight_contract(root, [{
                "kind": "json-key-present",
                "target": "data.json",
                "key": "name",
                "evidence_ref": "x",
                "guidance": "mapping required",
            }])
            (root / "data.json").write_text(f"{payload}\n", encoding="utf-8")
            try:
                rp.run_preflight(tc.load_approved(manifest, design), root)
            except rp.PreflightFatal:
                pass
            else:
                print(f"FAIL: scalar/list root accepted in run_preflight: {payload}", file=sys.stderr)
                return False
            if not _assert_fatal_preflight_clis(root, design):
                print(f"FAIL: CLIs did not fatal on scalar/list: {payload}", file=sys.stderr)
                return False
    return True


def invalid_utf8_state_fatal_all_clis() -> bool:
    preflight_scenarios = [
        ("json-key-present-utf8", lambda root: (root / "data.json").write_bytes(b"\xff\xfe"), [{
            "kind": "json-key-present",
            "target": "data.json",
            "key": "name",
            "evidence_ref": "x",
            "guidance": "utf8",
        }]),
        ("json-value-pattern-utf8", lambda root: (
            (root / "markers").mkdir(parents=True, exist_ok=True),
            (root / "markers" / "state.json").write_bytes(b"\xff\xfe"),
        ), [{
            "kind": "json-value-pattern",
            "target": "markers/state.json",
            "pointer": "tool.version",
            "pattern": r"\d+\.\d+\.\d+",
            "evidence_ref": "x",
            "guidance": "utf8",
        }]),
    ]
    for label, setup, checks in preflight_scenarios:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest, design = _preflight_contract(root, checks)
            setup(root)
            if not _assert_fatal_preflight_clis(root, design):
                print(f"FAIL: preflight CLIs for {label}", file=sys.stderr)
                return False

    plan_setups = [
        ("plan-utf8", lambda root: (root / "package.json").write_bytes(b"\xff\xfe")),
        ("plan-scalar", lambda root: (root / "package.json").write_text("[]\n", encoding="utf-8")),
    ]
    for label, setup in plan_setups:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            design = root / "docs" / "TECH.md"
            design.parent.mkdir(parents=True, exist_ok=True)
            design.write_text("# x\n", encoding="utf-8")
            fp = tc.source_fingerprint(design)
            contract = base_contract(fp, with_file_action=False)
            contract["provisioning"]["policy"] = "explicit"
            contract["runtime_materialization"]["actions"] = [{
                "kind": "json-key-default",
                "target": "package.json",
                "ownership": "project",
                "conflict_policy": "merge_owned",
                "evidence_ref": "x",
                "owned_keys": ["name"],
                "values": {"name": "fixture"},
            }]
            contract["provisioning"]["preflight_checks"] = []
            contract["provisioning"]["command_actions"] = []
            write_sealed_manifest(root, contract, "# x\n")
            setup(root)
            if not _assert_fatal_plan_cli(root, design):
                print(f"FAIL: plan scenario {label}", file=sys.stderr)
                return False
    return True


def _retired_variants(fp: str) -> list[tuple[str, dict]]:
    variants: list[tuple[str, dict]] = []
    command = base_contract(fp)
    command["provisioning"]["command_actions"] = [{
        "argv": ["tool", "install"],
        "cwd": ".",
        "effects": ["project_write"],
        "writes": ["tool.lock"],
        "postconditions": [{
            "kind": "record-state-digest",
            "marker": ".state/provision-state.json",
            "paths": ["tool.lock"],
            "evidence_ref": "x",
        }],
        "evidence_ref": "x",
    }]
    variants.append(("command_actions", command))
    reality = base_contract(fp)
    reality["runtime_materialization"]["reality"] = {"required_packages": [], "forbidden_packages": []}
    variants.append(("reality", reality))
    for kind, extra in (
        ("owned-text-render", {"content": "x\n"}),
        ("json-key-merge", {"owned_keys": ["name"], "values": {"name": "x"}}),
    ):
        retired_file = base_contract(fp)
        retired_file["runtime_materialization"]["actions"][0] = {
            "kind": kind,
            "target": "go.mod",
            "ownership": "project",
            "conflict_policy": "merge_owned",
            "evidence_ref": "x",
            **extra,
        }
        variants.append((kind, retired_file))
    for kind in sorted(tc.RETIRED_PREFLIGHT_KINDS):
        retired_check = base_contract(fp)
        retired_check["provisioning"]["preflight_checks"] = [{
            "kind": kind,
            "target": "markers/x",
            "evidence_ref": "x",
            "guidance": "x",
        }]
        variants.append((kind, retired_check))
    return variants


def retired_scaffold_rejected() -> bool:
    """雛形モードの要素は、draft の validate でも封印済み契約の読込でも、廃止の案内つきで exit 2 になる。"""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        manifest, design = bootstrap_root(root, "# x\n")
        fp = tc.source_fingerprint(design)
        for label, contract in _retired_variants(fp):
            try:
                tc.validate(copy.deepcopy(contract), design, require_approval=False)
            except tc.SchemaError as exc:
                if RETIRED_MESSAGE not in str(exc):
                    print(f"FAIL: {label} rejected without retirement guidance: {exc}", file=sys.stderr)
                    return False
            else:
                print(f"FAIL: retired {label} accepted by validate", file=sys.stderr)
                return False
            draft = root / f"draft-{label}.yaml"
            draft.write_text("\n".join(tc._dump_yaml({"tech_contract": contract})) + "\n", encoding="utf-8")
            code, combined = _run_cli(str(TECH_SCRIPT), [
                "validate", "--design-doc", str(design), "--draft", str(draft), "--check",
            ])
            if code != 2 or RETIRED_MESSAGE not in combined or "Traceback" in combined:
                print(f"FAIL: CLI validate of retired {label}: exit {code}", combined, file=sys.stderr)
                return False

        # 封印済みの雛形契約（pin は validate を通さない）は consumer が BROKEN として拒否する
        sealed_manifest = root / "sealed" / "manifest.yaml"
        sealed_manifest.parent.mkdir()
        sealed_manifest.write_text("version: 1\nproject:\n  tech_stack_design_filename: TECH.md\n", encoding="utf-8")
        command = dict(_retired_variants(fp))["command_actions"]
        tc.pin_contract(sealed_manifest, command, tc.file_digest(sealed_manifest))
        try:
            tc.load_approved(sealed_manifest, design)
        except tc.SchemaError as exc:
            if RETIRED_MESSAGE not in str(exc):
                print("FAIL: sealed scaffold rejected without retirement guidance", exc, file=sys.stderr)
                return False
        else:
            print("FAIL: sealed scaffold contract was loaded", file=sys.stderr)
            return False
        status = subprocess.run(
            [sys.executable, str(TECH_SCRIPT), "status", "--json",
             "--manifest", str(sealed_manifest), "--design-doc", str(design)],
            capture_output=True, text=True,
        )
        state = json.loads(status.stdout)
        if status.returncode != 2 or state.get("state") != tc.STATE_BROKEN or RETIRED_MESSAGE not in state.get("reason", ""):
            print("FAIL: sealed scaffold status is not BROKEN", status.returncode, status.stdout, file=sys.stderr)
            return False

        skeleton = tc.build_draft_skeleton(design)
        if skeleton["provisioning"].get("command_actions") != []:
            print("FAIL: draft-skeleton must keep command_actions: []", skeleton["provisioning"], file=sys.stderr)
            return False
    return True


def main() -> int:
    checks = {
        "json_key_present_scalar_fatal": json_key_present_scalar_fatal,
        "invalid_utf8_state_fatal_all_clis": invalid_utf8_state_fatal_all_clis,
        "retired_scaffold_rejected": retired_scaffold_rejected,
    }
    for name, fn in checks.items():
        if not fn():
            print(f"FAIL: {name}", file=sys.stderr)
            return 1
        print(f"PASS: {name}")
    print("[test_contract_loop9] PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
