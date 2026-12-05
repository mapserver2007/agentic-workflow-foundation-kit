#!/usr/bin/env python3
"""project.context_budget.min_context_window_tokens から budget_thresholds を算出する（Phase 1.55）。

ADR-0003 により、compact / proxy / thrashing の警告閾値（tier テーブル・headroom 式）は撤去した。
残るのは次の値で、いずれもウィンドウサイズに依存しない固定値である。
  - min_context_window_tokens（入力値の写し。検証のみ行う）
  - max_injection_bytes / max_snapshot_bytes（bootstrap / observer が参照）
  - checkpoint_interval_prompts（session-start-gate の G-SESSION-TRACKER-001 が参照）
  - tracker_nudge_stale_minutes / tracker_nudge_interval_minutes（session-tracker-nudge が参照する暫定値）

exit code:
  0 — 正常（budget_thresholds を root manifest に書き込み済み）
  1 — WARN: project.context_budget 未設定。seed default（200000）で fallback
  2 — 致命的エラー（manifest 破損等）
"""
from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(SKILL_DIR)))
GENLIB_DIR = os.path.join(ROOT, ".cursor", "skills", "agentic-workflow-engine", "scripts")
if GENLIB_DIR not in sys.path:
    sys.path.insert(0, GENLIB_DIR)

import genlib  # noqa: E402

DEFAULT_MANIFEST = os.path.join(ROOT, "manifest.yaml")

# 固定値（context サイズに非依存）。
# tracker_nudge_*: 暫定値。compact-reread-outcomes.jsonl の stale_minutes の実測で見直す（値の調整は ADR 不要）。
FIXED = {
    "max_injection_bytes": 8192,
    "max_snapshot_bytes": 8192,
    "checkpoint_interval_prompts": 15,
    "tracker_nudge_stale_minutes": 15,
    "tracker_nudge_interval_minutes": 15,
}


def _out(level: str, msg: str) -> None:
    print(f"[resolve_budget_thresholds] {level}: {msg}")


def resolve(min_window: int) -> dict:
    """min_context_window_tokens から全 budget_thresholds を算出する。"""
    return {
        "min_context_window_tokens": min_window,
        "max_injection_bytes": FIXED["max_injection_bytes"],
        "max_snapshot_bytes": FIXED["max_snapshot_bytes"],
        "checkpoint_interval_prompts": FIXED["checkpoint_interval_prompts"],
        "tracker_nudge_stale_minutes": FIXED["tracker_nudge_stale_minutes"],
        "tracker_nudge_interval_minutes": FIXED["tracker_nudge_interval_minutes"],
    }


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _find_nested_block(lines: list[str], parent: str, child: str):
    """parent > child ブロックの開始行・終了行・parent 終了行を返す。"""
    p_start = None
    for idx, line in enumerate(lines):
        if line.rstrip() == f"{parent}:" and _indent_of(line) == 0:
            p_start = idx
            break
    if p_start is None:
        return None, None, None
    p_last = p_start
    j = p_start + 1
    while j < len(lines):
        if lines[j].strip() == "":
            j += 1
            continue
        if _indent_of(lines[j]) > 0:
            p_last = j
            j += 1
            continue
        break

    parent_indent = 2
    c_start = None
    for idx in range(p_start + 1, p_last + 1):
        stripped = lines[idx].rstrip()
        if stripped == f"{'  ' * 1}{child}:" and _indent_of(lines[idx]) == parent_indent:
            c_start = idx
            break
    if c_start is None:
        return p_last + 1, p_last, p_last
    last = c_start
    j = c_start + 1
    while j < len(lines):
        if lines[j].strip() == "":
            j += 1
            continue
        if _indent_of(lines[j]) > parent_indent:
            last = j
            j += 1
            continue
        break
    return c_start, last, p_last


def _render_budget_block(resolved: dict) -> list[str]:
    """budget_thresholds ブロックの YAML 行を生成する。"""
    return [
        "  budget_thresholds:",
        "    # resolve_budget_thresholds.py が project.context_budget.min_context_window_tokens を検証して出力する。",
        "    # 警告閾値（compact / proxy / thrashing）は ADR-0003 で撤去した。以下は固定値。Phase 1.55 resolver が上書きする。",
        f"    min_context_window_tokens: {resolved['min_context_window_tokens']}",
        f"    max_injection_bytes: {resolved['max_injection_bytes']}",
        f"    max_snapshot_bytes: {resolved['max_snapshot_bytes']}",
        f"    checkpoint_interval_prompts: {resolved['checkpoint_interval_prompts']}",
        f"    tracker_nudge_stale_minutes: {resolved['tracker_nudge_stale_minutes']}",
        f"    tracker_nudge_interval_minutes: {resolved['tracker_nudge_interval_minutes']}",
    ]


def _render_manifest(content: str, resolved: dict) -> str:
    newline = "\r\n" if "\r\n" in content else "\n"
    lines = [ln.rstrip("\r") for ln in content.split("\n")]

    start, last, p_last = _find_nested_block(lines, "framework", "budget_thresholds")
    block = _render_budget_block(resolved)

    if start is None:
        _out("WARN", "framework.budget_thresholds ブロックが見つからない — 末尾に追加")
        lines = lines + [""] + ["framework:"] + block
    elif start > last:
        insert_at = p_last + 1
        lines = lines[:insert_at] + block + lines[insert_at:]
    else:
        lines = lines[:start] + block + lines[last + 1:]

    return newline.join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="min_context_window_tokens から budget_thresholds を算出する"
    )
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST)
    parser.add_argument("--check", action="store_true",
                        help="dry-run: 算出結果を表示するが書き込まない")
    args = parser.parse_args(argv)

    if not os.path.exists(args.manifest):
        _out("ERROR", f"manifest が見つからない: {args.manifest}")
        return 2
    try:
        manifest = genlib.load_manifest(args.manifest)
    except genlib.YamlError as e:
        _out("ERROR", f"manifest 解析失敗: {e}")
        return 2

    ctx = (manifest.get("project") or {}).get("context_budget") or {}
    raw = ctx.get("min_context_window_tokens")

    if raw is None:
        _out("WARN", "project.context_budget.min_context_window_tokens が未設定 → seed default（200000）で fallback")
        min_window = 200000
        exit_code = 1
    else:
        try:
            min_window = int(raw)
        except (ValueError, TypeError):
            _out("ERROR", f"min_context_window_tokens が数値でない: {raw}")
            return 2
        if min_window < 50000:
            _out("ERROR", f"min_context_window_tokens が小さすぎる（< 50K）: {min_window}")
            return 2
        exit_code = 0

    resolved = resolve(min_window)
    _out("INFO", f"min_window={min_window} → nudge_stale_min={resolved['tracker_nudge_stale_minutes']}, "
         f"nudge_interval_min={resolved['tracker_nudge_interval_minutes']}")

    if args.check:
        _out("INFO", f"--check モード。書き込みスキップ")
        return exit_code

    with open(args.manifest, "r", encoding="utf-8") as f:
        content = f.read()
    new_content = _render_manifest(content, resolved)
    changed = new_content != content

    if changed:
        with open(args.manifest, "w", encoding="utf-8", newline="") as f:
            f.write(new_content)
    _out("PASS", f"budget_thresholds を root manifest へ反映（{'更新あり' if changed else '更新なし=冪等'}）")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
