#!/usr/bin/env python3
"""Meta 層の不変性テスト（ADR-0001）。

技術ブループリントが Go でも TypeScript でも、Meta 層の生成物が変わらないことを確認する。
Go 相当と TypeScript 相当の 2 種類の承認済み tech_contract で実エンジンを走らせ、
Meta 出力集合のバイト列が一致することを検査する。

Meta 出力集合は、シード manifest の outputs から、技術依存が設計上許される出力を除いたもの。
除外するもの:
- Domain docs（`docs/spec.md` など 6 種と `docs/spec/README.md`）: 対象別（Domain 層）
- `docs/tech-stack/` と `docs/tech-stack.md`: ブループリントの分割出力
- `.coderabbit.yaml`: レビュー設定は対象別
- `.gitignore` と `.cursorignore`: contract の ignore_dirs を取り込む marker ブロック
- `.cursor/skills/domain-docs/SKILL.md`: Domain docs 生成系。別プランで扱う（議論メモ U19）
- `.cursor/quality-gate/config.yaml`: 対象別のデータ（実行時に読む設定）

対照実験として、同じ contract を別ディレクトリで 2 回生成して一致することも確認する
（ハーネス自体が決定論的であることの確認）。
"""
from __future__ import annotations

import difflib
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / ".cursor" / "skills" / "agentic-workflow-engine" / "scripts"))
import genlib  # noqa: E402
import tech_contract as tc  # noqa: E402
from test_contract_fixture import MINIMAL_SEED, consumer_contract  # noqa: E402

ENGINE = HERE / "run_resolved_engine.py"
SKILL_MANIFEST = HERE.parent / "manifest.yaml"

NON_META_EXACT = frozenset({
    "docs/spec.md",
    "docs/spec/README.md",
    "docs/architecture.md",
    "docs/api.md",
    "docs/data-models.md",
    "docs/coding-standards.md",
    "docs/workflows.md",
    ".coderabbit.yaml",
    ".gitignore",
    ".cursorignore",
    ".cursor/skills/domain-docs/SKILL.md",
    ".cursor/quality-gate/config.yaml",
})
NON_META_PREFIXES = ("docs/tech-stack/", "docs/tech-stack.md")

DESIGN_FILENAME = "TECH.md"


def _go_contract(fingerprint: str) -> dict:
    contract = consumer_contract(fingerprint, "Go", "make")
    for gate, line in {
        "gen": "proto・Wire・Mock の生成物を生成元から再生成する",
        "build": "cmd 配下のサーバーバイナリを生成する",
        "lint": "goimports の差分なし、go vet、staticcheck が通る",
        "test": "go test ./... が実 DB に接続せずに通る",
    }.items():
        contract["quality_gate"][gate]["contract"] = [line]
    if "gen_artifact_paths" in tc.QUALITY_GATE_KEYS:
        contract["quality_gate"]["gen_artifact_paths"] = ["gen/grpc", "internal/di/wire_gen.go"]
    return contract


def _ts_contract(fingerprint: str) -> dict:
    contract = consumer_contract(fingerprint, "TypeScript", "pnpm")
    for gate, line in {
        "gen": "OpenAPI bundle を生成する",
        "build": "Next.js のビルドを実行する",
        "lint": "ESLint を実行する",
        "test": "Vitest を実行する",
    }.items():
        contract["quality_gate"][gate]["argv"] = ["pnpm", "run", gate]
        contract["quality_gate"][gate]["contract"] = [line]
    if "gen_artifact_paths" in tc.QUALITY_GATE_KEYS:
        contract["quality_gate"]["gen_artifact_paths"] = ["src/generated"]
    return contract


def _bootstrap_manifest_text(*, foundation_enabled: bool) -> str:
    text = (
        "version: 1\n"
        "project:\n"
        f"  tech_stack_design_filename: {DESIGN_FILENAME}\n"
        "  quality_gate:\n"
        "    profile: application\n"
    )
    if "gen_artifact_paths" in tc.QUALITY_GATE_KEYS:
        text += "    gen_artifact_paths: []\n"
    if not foundation_enabled:
        # 下流（基盤保守ゲートを持たない構成）。foundation.enabled が偽の分岐の出力も検査する。
        text += "foundation:\n  enabled: false\n"
    return text


def meta_output_paths() -> list[str]:
    seed = genlib.load_manifest(str(SKILL_MANIFEST))
    paths: list[str] = []
    for output in seed["outputs"]:
        path = output["path"]
        if path.endswith("/"):
            continue
        if path in NON_META_EXACT or path.startswith(NON_META_PREFIXES):
            continue
        paths.append(path)
    return paths


def generate(
    contract_builder, design_text: str, *, foundation_enabled: bool = True,
) -> tuple[Path, tempfile.TemporaryDirectory] | None:
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    (root / ".cursor" / "skills").mkdir(parents=True, exist_ok=True)
    design = root / ".cursor" / "docs" / DESIGN_FILENAME
    design.parent.mkdir(parents=True, exist_ok=True)
    design.write_text(design_text, encoding="utf-8")
    manifest = root / "manifest.yaml"
    manifest.write_text(_bootstrap_manifest_text(foundation_enabled=foundation_enabled), encoding="utf-8")
    (root / "seed.yaml").write_text(MINIMAL_SEED, encoding="utf-8")
    contract = contract_builder(tc.source_fingerprint(design))
    tc.seal_contract(manifest, contract, tc.file_digest(manifest))
    result = subprocess.run(
        [
            sys.executable, str(ENGINE), "generate",
            "--seed-manifest", str(SKILL_MANIFEST),
            "--root-manifest", str(manifest),
            "--work-root", str(root),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print("FAIL: engine generate", result.stdout[-2000:], result.stderr[-2000:], file=sys.stderr)
        tmp.cleanup()
        return None
    return root, tmp


def _diff(path: str, left: str, right: str) -> str:
    lines = list(difflib.unified_diff(
        left.splitlines(), right.splitlines(), "go", "typescript", lineterm="", n=0,
    ))
    shown = lines[:12]
    suffix = f"\n    ... ({len(lines) - len(shown)} more lines)" if len(lines) > len(shown) else ""
    return "\n".join(f"    {line}" for line in shown) + suffix


def compare(left_root: Path, right_root: Path, left_label: str, right_label: str) -> list[str]:
    differing: list[str] = []
    for rel in meta_output_paths():
        left = left_root / rel
        right = right_root / rel
        if not left.exists() and not right.exists():
            continue
        if left.exists() != right.exists():
            differing.append(f"{rel}: {left_label}={left.exists()} {right_label}={right.exists()}")
            continue
        left_bytes = left.read_bytes()
        right_bytes = right.read_bytes()
        if left_bytes != right_bytes:
            differing.append(
                f"{rel}\n" + _diff(rel, left_bytes.decode("utf-8", "replace"), right_bytes.decode("utf-8", "replace"))
            )
    return differing


def harness_is_deterministic() -> bool:
    first = generate(_go_contract, "# Go fixture\nGo\n")
    second = generate(_go_contract, "# Go fixture\nGo\n")
    if first is None or second is None:
        return False
    try:
        differing = compare(first[0], second[0], "go-1", "go-2")
    finally:
        first[1].cleanup()
        second[1].cleanup()
    if differing:
        print("FAIL: 同じ contract の 2 回の生成で Meta 出力が一致しません（ハーネスが決定論的でない）", file=sys.stderr)
        for item in differing:
            print(f"  - {item}", file=sys.stderr)
        return False
    return True


def _invariant(*, foundation_enabled: bool) -> bool:
    go = generate(_go_contract, "# Go fixture\nGo\n", foundation_enabled=foundation_enabled)
    ts = generate(_ts_contract, "# TypeScript fixture\nTypeScript\n", foundation_enabled=foundation_enabled)
    if go is None or ts is None:
        return False
    try:
        differing = compare(go[0], ts[0], "go", "typescript")
    finally:
        go[1].cleanup()
        ts[1].cleanup()
    if differing:
        print(
            f"FAIL: ブループリントを Go から TypeScript に替えると Meta 出力が {len(differing)} 件変わります"
            f"（foundation.enabled={str(foundation_enabled).lower()}）",
            file=sys.stderr,
        )
        for item in differing:
            print(f"  - {item}", file=sys.stderr)
        return False
    return True


def meta_outputs_invariant_across_blueprints() -> bool:
    return _invariant(foundation_enabled=True)


def meta_outputs_invariant_across_blueprints_downstream() -> bool:
    return _invariant(foundation_enabled=False)


def main() -> int:
    checks = {
        "harness_is_deterministic": harness_is_deterministic,
        "meta_outputs_invariant_across_blueprints": meta_outputs_invariant_across_blueprints,
        "meta_outputs_invariant_across_blueprints_downstream": meta_outputs_invariant_across_blueprints_downstream,
    }
    failed = []
    for name, fn in checks.items():
        if not fn():
            print(f"FAIL: {name}", file=sys.stderr)
            failed.append(name)
            continue
        print(f"PASS: {name}")
    if failed:
        return 1
    print("[test_meta_invariance] PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
