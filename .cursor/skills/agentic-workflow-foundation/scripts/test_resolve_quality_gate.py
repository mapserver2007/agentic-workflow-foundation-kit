#!/usr/bin/env python3
"""resolve_quality_gate.py の最小 fixture テスト。

ADR-0001 後の契約:
- root manifest へ投影するのは profile と gate_command だけ。段ごとの argv（*_cmd）と
  生成物のパス（gen_artifact_paths）、quality_gate_contract は root に書かない。
- gen / build / lint / test の4段は一律必須（どれを省略しても schema 違反）。
- gen_artifact_paths は廃止され、契約に書くと schema 違反になる。
"""
from __future__ import annotations

import copy
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
RESOLVER = HERE / "resolve_quality_gate.py"
GENLIB_DIR = ROOT / ".cursor" / "skills" / "agentic-workflow-engine" / "scripts"
if str(GENLIB_DIR) not in sys.path:
    sys.path.insert(0, str(GENLIB_DIR))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import genlib  # noqa: E402
import tech_contract as tc  # noqa: E402
from test_contract_fixture import write_quality_gate_manifest  # noqa: E402

# root manifest へ書かない（旧 projection の残骸）
FORBIDDEN_IN_ROOT = (
    "gen_cmd:",
    "build_cmd:",
    "lint_cmd:",
    "test_cmd:",
    "gen_artifact_paths:",
    "quality_gate_contract:",
)


def _run_resolver(manifest: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(RESOLVER), "--manifest", str(manifest), *extra],
        check=False,
        capture_output=True,
        text=True,
        env=dict(os.environ),
    )


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        manifest, _ = write_quality_gate_manifest(root)
        result = _run_resolver(manifest)
        if result.returncode != 0:
            print(result.stdout)
            print(result.stderr, file=sys.stderr)
            return result.returncode
        out = manifest.read_text(encoding="utf-8")
        expected = [
            'profile: "application"',
            'gate_command: "bin/quality-gate verify"',
        ]
        missing = [needle for needle in expected if needle not in out]
        if missing:
            print(f"missing expected content: {missing}", file=sys.stderr)
            return 1
        leaked = [needle for needle in FORBIDDEN_IN_ROOT if needle in out.split("tech_contract:", 1)[0]]
        if leaked:
            print(f"root manifest に旧 projection が残っています: {leaked}", file=sys.stderr)
            return 1
        if 'gate_command: "pnpm run' in out:
            print("gate_command must use wrapper, not raw pnpm commands", file=sys.stderr)
            return 1

        parsed = genlib.load_manifest(str(manifest))
        contract = parsed["tech_contract"]["quality_gate"]
        if "gen_artifact_paths" in contract:
            print("tech_contract に gen_artifact_paths が残っています", file=sys.stderr)
            return 1
        if contract["test"]["argv"] != ["pnpm", "run", "test"]:
            print("unexpected test argv", file=sys.stderr)
            return 1
        # contract 行は人間向けの根拠メモとして契約に残るが、root へは投影されない
        if contract["gen"]["contract"][0] != "OpenAPI bundle を生成し、bundle 成功を検証する":
            print("unexpected gen contract content", file=sys.stderr)
            return 1

        check = _run_resolver(manifest, "--check")
        if check.returncode != 0:
            print(check.stdout)
            print(check.stderr, file=sys.stderr)
            return check.returncode

        design = root / "docs" / "TECH.md"
        loaded = tc.load_approved(manifest, design)

        # _bare_contract は浅いコピーのため、各ケースの変更が loaded や後続ケースへ波及しないよう
        # 変更前に deepcopy する（波及すると先に「廃止」で弾かれ、必須段の検査に到達しない）。
        # gen_artifact_paths は廃止された: 契約に書くと schema 違反になる
        bare = copy.deepcopy(tc._bare_contract(loaded))
        bare["quality_gate"]["gen_artifact_paths"] = []
        try:
            tc.validate(bare, design, require_approval=False)
        except tc.SchemaError as exc:
            if "廃止" not in str(exc):
                print(f"gen_artifact_paths の拒否理由が不明瞭です: {exc}", file=sys.stderr)
                return 1
        else:
            print("gen_artifact_paths must be rejected (ADR-0001)", file=sys.stderr)
            return 1

        # gen / build / lint / test の4段は一律必須。省略すると schema 違反になる
        for required in ("gen", "build", "lint", "test"):
            bare = copy.deepcopy(tc._bare_contract(loaded))
            del bare["quality_gate"][required]
            try:
                tc.validate(bare, design, require_approval=False)
            except tc.SchemaError as exc:
                # 別の違反で通ってしまわないよう、省略した段を名指しした拒否であることを確認する
                if f"quality_gate.{required}" not in str(exc):
                    print(f"quality_gate.{required} の拒否理由が不明瞭です: {exc}", file=sys.stderr)
                    return 1
            else:
                print(f"quality_gate.{required} は必須です", file=sys.stderr)
                return 1

        # gen を省略した契約は resolver が拒否する（4段は一律必須）
        manifest, design = write_quality_gate_manifest(root)
        bare = tc._bare_contract(tc.load_approved(manifest, design))
        del bare["quality_gate"]["gen"]
        tc.seal_contract(manifest, bare, tc.file_digest(manifest))
        no_gen = _run_resolver(manifest)
        if no_gen.returncode == 0:
            print("gen を省略した契約が受理されてしまいます（4段は一律必須）", no_gen.stdout, file=sys.stderr)
            return 1

        # foundation profile
        manifest, design = write_quality_gate_manifest(root)
        foundation_contract = tc.load_approved(manifest, design)
        bare = tc._bare_contract(foundation_contract)
        bare["classification"]["profile"] = "foundation"
        tc.seal_contract(manifest, bare, tc.file_digest(manifest))
        foundation_result = _run_resolver(manifest)
        if foundation_result.returncode != 0:
            print("foundation profile was rejected", foundation_result.stderr, file=sys.stderr)
            return 1
        if 'gate_command: "bin/foundation-gate self"' not in manifest.read_text(encoding="utf-8"):
            print("foundation profile did not select foundation gate", file=sys.stderr)
            return 1
    print("[test_resolve_quality_gate] PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
