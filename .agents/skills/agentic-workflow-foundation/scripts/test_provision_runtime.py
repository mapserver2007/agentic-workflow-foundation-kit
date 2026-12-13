#!/usr/bin/env python3
"""Provisioning plan/apply の read-only・承認・drift 回帰。"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import provision_runtime as runtime  # noqa: E402
import runtime_plan as rp  # noqa: E402
import tech_contract as tc  # noqa: E402
from test_contract_fixture import (  # noqa: E402
    base_contract,
    conformance_contract,
    write_conformance_manifest,
    write_sealed_manifest,
)


def invoke(args: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = runtime.main(args)
    return code, out.getvalue(), err.getvalue()


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        design_text = "# fixture\nGo\n"
        design = root / "docs" / "TECH.md"
        design.parent.mkdir(parents=True, exist_ok=True)
        design.write_text(design_text, encoding="utf-8")
        fp = tc.source_fingerprint(design)
        data = base_contract(fp)
        data["runtime_materialization"]["actions"][0] = {
            "kind": "create-if-missing",
            "target": "go.mod",
            "ownership": "project",
            "conflict_policy": "fail",
            "evidence_ref": "design §9",
            "content": "module example.com/provision\n",
        }
        manifest, design = write_sealed_manifest(root, data, design_text)
        code, plan_output, _ = invoke(["--plan", "--manifest", str(manifest), "--design-doc", str(design)])
        if code != 0:
            print("FAIL: --plan")
            return 1
        if (root / "go.mod").exists():
            print("FAIL: --plan wrote the target")
            return 1
        plan = json.loads(plan_output)
        artifact = root / "plan.json"
        artifact.write_text(json.dumps(plan), encoding="utf-8")
        code, _, err = invoke(["--apply", "--manifest", str(manifest), "--design-doc", str(design), "--plan-file", str(artifact)])
        if code != 2 or "approve-plan" not in err:
            print("FAIL: unapproved apply was accepted")
            return 1
        if (root / "go.mod").exists():
            print("FAIL: unapproved apply wrote the target")
            return 1
        code, out, _ = invoke([
            "--apply", "--manifest", str(manifest), "--design-doc", str(design),
            "--plan-file", str(artifact), "--approve-plan", plan["plan_digest"],
        ])
        report = json.loads(out)
        if code != 0 or report.get("completed") != ["go.mod"] or report.get("changed_targets") != ["go.mod"]:
            print("FAIL: approved apply report is incomplete", code, report)
            return 1
        tampered = json.loads(json.dumps(plan))
        for action in tampered["actions"]:
            if action.get("phase") == "file":
                action["preimage"] = "drift"
        artifact.write_text(json.dumps(tampered), encoding="utf-8")
        code, _, err = invoke([
            "--apply", "--manifest", str(manifest), "--design-doc", str(design),
            "--plan-file", str(artifact), "--approve-plan", plan["plan_digest"],
        ])
        if code != 1:
            print("FAIL: plan drift was accepted", err)
            return 1

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        design_text = "# fixture\nGo\n"
        design = root / "docs" / "TECH.md"
        design.parent.mkdir(parents=True, exist_ok=True)
        design.write_text(design_text, encoding="utf-8")
        fp = tc.source_fingerprint(design)
        data = base_contract(fp, with_file_action=False)
        data["provisioning"]["preflight_checks"] = []
        data["provisioning"]["command_actions"] = []
        manifest, design = write_sealed_manifest(root, data, design_text)
        code, _, err = invoke(["--preflight", "--manifest", str(manifest), "--design-doc", str(design)])
        if code != 0:
            print("FAIL: policy none empty workspace preflight did not exit 0", err)
            return 1

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        manifest, design = write_conformance_manifest(root)
        args = ["--preflight", "--manifest", str(manifest), "--design-doc", str(design)]
        code, _, err = invoke(args)
        if code != 2 or "package.json" not in err:
            print("FAIL: preflight accepted a missing package.json", code, err)
            return 1
        for action in conformance_contract(tc.source_fingerprint(design))["runtime_materialization"]["actions"]:
            rp.apply_file_action(action, root)
        code, _, err = invoke(args)
        if code != 0:
            print("FAIL: preflight rejected a provisioned workspace", err)
            return 1

    print("[test_provision_runtime] PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
