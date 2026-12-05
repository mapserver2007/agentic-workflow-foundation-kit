#!/usr/bin/env python3
"""resolve_budget_thresholds.py の単体テスト。

ADR-0003 により、compact / proxy / thrashing の警告閾値（tier テーブル・headroom 式）は撤去した。
残る固定値（max_injection_bytes / max_snapshot_bytes / checkpoint_interval_prompts / tracker_nudge_*）と、
min_context_window_tokens の検証を検査する。
"""
from __future__ import annotations

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from resolve_budget_thresholds import resolve, main  # noqa: E402

EXPECTED_KEYS = {
    "min_context_window_tokens",
    "max_injection_bytes",
    "max_snapshot_bytes",
    "checkpoint_interval_prompts",
    "tracker_nudge_stale_minutes",
    "tracker_nudge_interval_minutes",
}

REMOVED_KEYS = (
    "compact_yellow_percent",
    "compact_red_percent",
    "compact_freshness_sec",
    "compact_thrashing_count",
    "yellow",
    "red",
)

# 旧版の警告閾値ブロックを持つ manifest（更新前の repo を想定）
LEGACY_BLOCK = """\
framework:
  budget_thresholds:
    compact_yellow_percent: 60
    compact_red_percent: 80
    compact_freshness_sec: 300
    compact_thrashing_count: 3
    max_injection_bytes: 8192
    max_snapshot_bytes: 8192
    yellow:
      prompt_count: 45
      shell_bytes: 1048576
      shell_bytes_label: "1 MiB"
    red:
      prompt_count: 90
      shell_bytes: 5242880
      shell_bytes_label: "5 MiB"
    checkpoint_interval_prompts: 15
"""


def _assert_fixed_values(r: dict) -> None:
    assert set(r.keys()) == EXPECTED_KEYS, f"keys: {sorted(r.keys())}"
    for key in REMOVED_KEYS:
        assert key not in r, f"削除したキーが残っている: {key}"
    assert r["max_injection_bytes"] == 8192
    assert r["max_snapshot_bytes"] == 8192
    assert r["checkpoint_interval_prompts"] == 15
    assert r["tracker_nudge_stale_minutes"] == 15
    assert r["tracker_nudge_interval_minutes"] == 15


def test_fixed_values_do_not_depend_on_window():
    """ウィンドウサイズが変わっても固定値は変わらず、警告閾値のキーは出力に無い。"""
    for window in (100000, 150000, 200000, 300000, 1000000):
        r = resolve(window)
        _assert_fixed_values(r)
        assert r["min_context_window_tokens"] == window
    print("PASS: fixed values are window-independent; removed keys absent")


def _run_main(manifest_content: str):
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False, encoding="utf-8") as f:
        f.write(manifest_content)
        tmppath = f.name
    try:
        exit_code = main(["--manifest", tmppath])
        with open(tmppath, encoding="utf-8") as f:
            content = f.read()
        return exit_code, content
    finally:
        os.unlink(tmppath)


def test_null_fallback():
    """project.context_budget が未設定の manifest → exit 1 + 200000 で fallback。旧版の閾値キーは書き換えで消える。"""
    exit_code, content = _run_main("version: 1\nproject:\n  name: \"test\"\n" + LEGACY_BLOCK)
    assert exit_code == 1, f"exit_code: {exit_code}"
    assert "min_context_window_tokens: 200000" in content, "200000 fallback が適用されていない"
    assert "tracker_nudge_stale_minutes: 15" in content
    assert "tracker_nudge_interval_minutes: 15" in content
    for key in ("compact_yellow_percent", "compact_red_percent", "compact_freshness_sec",
                "compact_thrashing_count", "yellow:", "red:", "shell_bytes"):
        assert key not in content, f"旧版のキーが残っている: {key}"
    print("PASS: null fallback (exit 1, 200000, legacy keys removed)")


def test_idempotent():
    """同一入力で2回実行 → 出力が同一"""
    manifest_content = (
        "version: 1\nproject:\n  name: \"test\"\n  context_budget:\n    min_context_window_tokens: 300000\n"
        + LEGACY_BLOCK
    )
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False, encoding="utf-8") as f:
        f.write(manifest_content)
        tmppath = f.name
    try:
        main(["--manifest", tmppath])
        with open(tmppath, encoding="utf-8") as f:
            first = f.read()
        main(["--manifest", tmppath])
        with open(tmppath, encoding="utf-8") as f:
            second = f.read()
        assert first == second, "冪等性が破れている"
        assert "min_context_window_tokens: 300000" in first
        print("PASS: idempotent (2 runs produce identical output)")
    finally:
        os.unlink(tmppath)


def test_min_window_validation():
    """50K 未満は exit 2（致命的エラー）。数値でない値も exit 2。"""
    exit_code, _ = _run_main(
        "version: 1\nproject:\n  name: \"test\"\n  context_budget:\n    min_context_window_tokens: 49999\n" + LEGACY_BLOCK
    )
    assert exit_code == 2, f"49999 should be fatal: {exit_code}"
    exit_code, _ = _run_main(
        "version: 1\nproject:\n  name: \"test\"\n  context_budget:\n    min_context_window_tokens: \"abc\"\n" + LEGACY_BLOCK
    )
    assert exit_code == 2, f"non-numeric should be fatal: {exit_code}"
    exit_code, _ = _run_main(
        "version: 1\nproject:\n  name: \"test\"\n  context_budget:\n    min_context_window_tokens: 50000\n" + LEGACY_BLOCK
    )
    assert exit_code == 0, f"50000 should pass: {exit_code}"
    print("PASS: min_context_window_tokens validation")


def _write_pair(root: str, seed_text: str, overlay_text: str) -> tuple[str, str]:
    seed_path = os.path.join(root, "seed.yaml")
    overlay_path = os.path.join(root, "overlay.yaml")
    with open(seed_path, "w", encoding="utf-8") as f:
        f.write(seed_text)
    with open(overlay_path, "w", encoding="utf-8") as f:
        f.write(overlay_text)
    return seed_path, overlay_path


def test_resolved_manifest_ignores_threshold_overlay():
    """root の閾値ブロック（旧版の警告閾値を含む）は生成に使わず、root のファイルも変えない。"""
    import run_resolved_engine as rre

    seed = """\
version: 1
project:
  name: seed
  context_budget:
    min_context_window_tokens: 200000
framework:
  budget_thresholds:
    max_injection_bytes: 1
"""
    overlay = """\
version: 1
project:
  name: app
  context_budget:
    min_context_window_tokens: 300000
framework:
  budget_thresholds:
    yellow:
      prompt_count: 1
    red:
      prompt_count: 1
    tracker_nudge_stale_minutes: 999
"""
    with tempfile.TemporaryDirectory() as tmp:
        seed_path, overlay_path = _write_pair(tmp, seed, overlay)
        before = open(overlay_path, encoding="utf-8").read()
        resolved = rre.resolved_manifest(seed_path, overlay_path)
        after = open(overlay_path, encoding="utf-8").read()
        thresholds = resolved["framework"]["budget_thresholds"]
        assert after == before, "consumer root manifest が書き換わった"
        _assert_fixed_values({**thresholds, "min_context_window_tokens": thresholds["min_context_window_tokens"]})
        assert thresholds["min_context_window_tokens"] == 300000
        assert thresholds["tracker_nudge_stale_minutes"] == 15, "root の値を生成に使ってはならない"
        print("PASS: resolved manifest rederives fixed values and does not write root")


def test_resolved_manifest_unset_window_uses_200k():
    """ウィンドウ未設定なら、root に残った閾値を無視して 200000 にする。"""
    import run_resolved_engine as rre

    seed = """\
version: 1
project:
  name: seed
framework:
  accd_axes: []
"""
    overlay = """\
version: 1
project:
  name: app
framework:
  budget_thresholds:
    yellow:
      prompt_count: 45
    red:
      prompt_count: 90
"""
    with tempfile.TemporaryDirectory() as tmp:
        seed_path, overlay_path = _write_pair(tmp, seed, overlay)
        resolved = rre.resolved_manifest(seed_path, overlay_path)
        thresholds = resolved["framework"]["budget_thresholds"]
        _assert_fixed_values(thresholds)
        assert thresholds["min_context_window_tokens"] == 200000
        print("PASS: unset window falls back to 200000")


if __name__ == "__main__":
    test_fixed_values_do_not_depend_on_window()
    test_null_fallback()
    test_idempotent()
    test_min_window_validation()
    test_resolved_manifest_ignores_threshold_overlay()
    test_resolved_manifest_unset_window_uses_200k()
    print("\nAll tests passed.")
