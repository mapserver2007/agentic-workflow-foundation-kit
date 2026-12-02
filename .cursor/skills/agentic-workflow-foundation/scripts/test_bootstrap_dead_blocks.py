#!/usr/bin/env python3
"""bootstrap_root_manifest の死蔵ブロック除去テスト。

outputs / quality_gate_contract が root に持ち込まれない・既存から除去される
ことを検証する。
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
GENLIB_DIR = ROOT / ".cursor" / "skills" / "agentic-workflow-engine" / "scripts"
if str(GENLIB_DIR) not in sys.path:
    sys.path.insert(0, str(GENLIB_DIR))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import genlib  # noqa: E402
import run_resolved_engine as rre  # noqa: E402

SEED_FIXTURE = """\
version: 1
marker_id: test-marker
framework:
  naming:
    meta_pattern: "UPPER_SNAKE_CASE.md"
session:
  tracker_always_required: true
quality_gate_contract:
  gen:
  build:
  lint:
  test:
quality_gate_runtime:
  yaml:
# (2b) outputs
outputs:
  - path: AGENTS.md
    template: AGENTS.md.template
    mode: render
  - path: CLAUDE.md
    template: CLAUDE.md.template
    mode: render
project:
  name: "test"
  workflow_pattern: "開発型"
"""

ROOT_WITH_DEAD = """\
version: 1
marker_id: test-marker
framework:
  naming:
    meta_pattern: "OLD"
session:
  tracker_always_required: true
# old comment block
quality_gate_contract:
  gen:
    - "legacy"
  build:
    - "legacy"
# (2b) outputs
outputs:
  - path: AGENTS.md
    template: AGENTS.md.template
    mode: render
project:
  name: "test"
  workflow_pattern: "開発型"
"""


def _has_dead_blocks(text: str) -> list[str]:
    found = []
    for line in text.splitlines():
        stripped = line.rstrip()
        if stripped == "outputs:" and not line.startswith(" "):
            found.append("outputs")
        if stripped == "quality_gate_contract:" and not line.startswith(" "):
            found.append("quality_gate_contract")
        if stripped == "quality_gate_runtime:" and not line.startswith(" "):
            found.append("quality_gate_runtime")
    return found


def test_01_new_root_strips_dead():
    """seed から新規生成時に outputs / quality_gate_contract が除去される。"""
    with tempfile.TemporaryDirectory() as tmp:
        seed = Path(tmp) / "seed.yaml"
        root = Path(tmp) / "root.yaml"
        seed.write_text(SEED_FIXTURE, encoding="utf-8")
        rc = rre.bootstrap_root_manifest(str(seed), str(root))
        if rc != 0:
            print(f"bootstrap returned {rc}", file=sys.stderr)
            return 1
        text = root.read_text(encoding="utf-8")
        dead = _has_dead_blocks(text)
        if dead:
            print(f"new root still contains dead blocks: {dead}", file=sys.stderr)
            return 1
        if "session:" not in text or "project:" not in text:
            print("overlay keys were incorrectly removed", file=sys.stderr)
            return 1
    return 0


def test_02_existing_root_strips_dead():
    """既存 root から outputs / quality_gate_contract とコメントが除去される。"""
    with tempfile.TemporaryDirectory() as tmp:
        seed = Path(tmp) / "seed.yaml"
        root = Path(tmp) / "root.yaml"
        seed.write_text(SEED_FIXTURE, encoding="utf-8")
        root.write_text(ROOT_WITH_DEAD, encoding="utf-8")
        rc = rre.bootstrap_root_manifest(str(seed), str(root))
        if rc != 0:
            print(f"bootstrap returned {rc}", file=sys.stderr)
            return 1
        text = root.read_text(encoding="utf-8")
        dead = _has_dead_blocks(text)
        if dead:
            print(f"existing root still contains dead blocks: {dead}", file=sys.stderr)
            return 1
        if "session:" not in text or "project:" not in text:
            print("overlay keys were incorrectly removed", file=sys.stderr)
            return 1
        if "# old comment block" in text:
            print("orphan comment not removed", file=sys.stderr)
            return 1
    return 0


def test_03_framework_synced():
    """framework が seed から正しく同期され、dead block 除去と共存する。"""
    with tempfile.TemporaryDirectory() as tmp:
        seed = Path(tmp) / "seed.yaml"
        root = Path(tmp) / "root.yaml"
        seed.write_text(SEED_FIXTURE, encoding="utf-8")
        root.write_text(ROOT_WITH_DEAD, encoding="utf-8")
        rre.bootstrap_root_manifest(str(seed), str(root))
        text = root.read_text(encoding="utf-8")
        if 'meta_pattern: "OLD"' in text:
            print("framework not synced from seed", file=sys.stderr)
            return 1
        if 'meta_pattern: "UPPER_SNAKE_CASE.md"' not in text:
            print("seed framework not applied", file=sys.stderr)
            return 1
    return 0


def test_04_idempotent():
    """2回実行で内容が変わらない。"""
    with tempfile.TemporaryDirectory() as tmp:
        seed = Path(tmp) / "seed.yaml"
        root = Path(tmp) / "root.yaml"
        seed.write_text(SEED_FIXTURE, encoding="utf-8")
        root.write_text(ROOT_WITH_DEAD, encoding="utf-8")
        rre.bootstrap_root_manifest(str(seed), str(root))
        first = root.read_text(encoding="utf-8")
        rre.bootstrap_root_manifest(str(seed), str(root))
        second = root.read_text(encoding="utf-8")
        if first != second:
            print("bootstrap not idempotent", file=sys.stderr)
            return 1
    return 0


def test_05_crlf_no_crash():
    """CRLF 入力でクラッシュせず dead block が除去される（CRLF 維持は pre-existing 未対応）。"""
    with tempfile.TemporaryDirectory() as tmp:
        seed = Path(tmp) / "seed.yaml"
        root = Path(tmp) / "root.yaml"
        seed.write_text(SEED_FIXTURE, encoding="utf-8")
        crlf = ROOT_WITH_DEAD.replace("\n", "\r\n")
        with root.open("w", encoding="utf-8", newline="") as f:
            f.write(crlf)
        rc = rre.bootstrap_root_manifest(str(seed), str(root))
        if rc != 0:
            print(f"bootstrap crashed with CRLF input: exit {rc}", file=sys.stderr)
            return 1
        text = root.read_text(encoding="utf-8")
        dead = _has_dead_blocks(text)
        if dead:
            print(f"dead blocks remain with CRLF: {dead}", file=sys.stderr)
            return 1
    return 0


def test_06_resolved_equivalent():
    """正規 seed + root overlay の本番 resolver で dead block 除去前後が等価。"""
    seed_path = ROOT / ".cursor" / "skills" / "agentic-workflow-foundation" / "manifest.yaml"
    root_overlay_path = ROOT / "manifest.yaml"
    seed_manifest = genlib.load_manifest(str(seed_path))
    root_overlay = genlib.load_manifest(str(root_overlay_path))
    design_name = (root_overlay.get("project") or {}).get("tech_stack_design_filename")
    design_src = ROOT / ".cursor" / "docs" / str(design_name)
    if not design_src.is_file():
        design_src = ROOT / "docs" / str(design_name)
    if not design_src.is_file():
        print(f"design doc not found for {design_name}, skip", file=sys.stderr)
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        root_with = tmp_root / "root_with.yaml"
        root_without = tmp_root / "root_without.yaml"
        overlay_text = root_overlay_path.read_text(encoding="utf-8")
        stripped = rre._strip_dead_blocks(overlay_text.splitlines())
        clean_overlay = "\n".join(stripped).rstrip("\n") + "\n"
        dead_blocks = (
            "# test-only dead blocks\n"
            "quality_gate_contract:\n"
            "  gen:\n"
            "    - legacy\n"
            "outputs:\n"
            "  - path: legacy.txt\n"
            "    template: legacy.template\n"
            "    mode: render\n"
        )
        root_with.write_text(clean_overlay + dead_blocks, encoding="utf-8")
        root_without.write_text(clean_overlay, encoding="utf-8")
        design_dst = tmp_root / ".cursor" / "docs" / str(design_name)
        design_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(design_src, design_dst)
        # root manifest が design_doc を pin 済みなら、入力の Design Doc も複製する。
        # 複製しないと「固定済み入力が消失」で resolver が exit 2 になり、等価性の検証に届かない。
        pinned_design_doc = (root_overlay.get("design_doc") or {}).get("source_path")
        if isinstance(pinned_design_doc, str) and pinned_design_doc:
            pinned_dst = tmp_root / pinned_design_doc
            pinned_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / pinned_design_doc, pinned_dst)

        m1 = rre.resolved_manifest(str(seed_path), str(root_with))
        m2 = rre.resolved_manifest(str(seed_path), str(root_without))

        if m1 != m2:
            print("resolved manifest differs after dead block removal", file=sys.stderr)
            return 1
        if not m1.get("outputs") or m1.get("marker_id") != seed_manifest.get("marker_id"):
            print("canonical seed defaults were not included by resolver", file=sys.stderr)
            return 1
    return 0


ALL = [
    test_01_new_root_strips_dead,
    test_02_existing_root_strips_dead,
    test_03_framework_synced,
    test_04_idempotent,
    test_05_crlf_no_crash,
    test_06_resolved_equivalent,
]


def main() -> int:
    passed = 0
    for fn in ALL:
        rc = fn()
        if rc != 0:
            print(f"FAIL: {fn.__name__}")
            return 1
        passed += 1
    print(f"[test_bootstrap_dead_blocks] PASS ({passed}/{len(ALL)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
