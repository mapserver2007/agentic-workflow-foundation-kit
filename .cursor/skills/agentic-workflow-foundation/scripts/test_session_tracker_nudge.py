#!/usr/bin/env python3
"""tracker 書き込み催促 Hook（session-tracker-nudge.sh）の契約を検査する。

対象: postToolUse で、追跡ドキュメント（tracker）の「## 現在の状況」の updated_at が古いとき
additional_context で更新を促す。全ツール呼び出しで走るため、tracker-nudge マーカー
（「次に判定してよい時刻」）による速い経路（jq を起動しない）を持つ。

イベントの形（fixture）は test_session_compact_reread.py と同じ実測キー構成（匿名化したダミー値）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
TEMPLATE_DIR = SKILL_DIR / "templates"
NUDGE_TEMPLATE = TEMPLATE_DIR / "hooks" / "session-tracker-nudge.sh.template"
HOOKS_JSON_TEMPLATE = TEMPLATE_DIR / "hooks.json.template"
MANIFEST = SKILL_DIR / "manifest.yaml"
BASH = "/bin/bash"

SID = "c5b1eca2-65b5-407d-87b7-e078cb62e77b"
SUB_SID = "6e150028-98ba-4b85-95f3-8f9e0574b742"
CAMPAIGN = "C1"

STALE_MINUTES = 15
INTERVAL_MINUTES = 15
SHORT_RECHECK_SECONDS = 60

RENDER_VALUES = {
    "{{framework.budget_thresholds.tracker_nudge_stale_minutes}}": str(STALE_MINUTES),
    "{{framework.budget_thresholds.tracker_nudge_interval_minutes}}": str(INTERVAL_MINUTES),
    "{{project.tracking_artifact}}": ".cursor/.tracking/tracker-{campaign_id}.md",
}

FIXTURE_POST_TOOL_USE_PARENT = {
    "hook_event_name": "postToolUse",
    "conversation_id": SID,
    "generation_id": "gen-0001",
    "model": "model-x",
    "tool_name": "Shell",
    "tool_input": {"command": "true"},
    "tool_output": "{}",
    "duration": 12,
    "tool_use_id": "toolu_0001",
    "session_id": SID,
    "transcript_path": None,
}
FIXTURE_POST_TOOL_USE_SUBAGENT = {
    **FIXTURE_POST_TOOL_USE_PARENT,
    "conversation_id": SUB_SID,
    "session_id": SUB_SID,
    "parent_tool_call_id": "0_tool_5c042da4",
    "parent_agent_id": SID,
}


def assert_equal(actual, expected, message: str) -> None:
    if actual != expected:
        raise AssertionError(f"{message}: expected {expected!r}, got {actual!r}")


def render(template: Path) -> str:
    text = template.read_text(encoding="utf-8")
    for source, value in RENDER_VALUES.items():
        text = text.replace(source, value)
    if re.search(r"\{\{.*?\}\}", text, flags=re.DOTALL):
        raise AssertionError(f"unresolved template marker in {template}")
    return text


def iso(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def tracker_text(updated_at: str | None, *, heading: bool = True) -> str:
    if not heading:
        return "# 追跡ドキュメント\n\n## 目的と完了条件\n旧形式（「現在の状況」が無い）\n"
    updated = f"updated_at: {updated_at}\n" if updated_at is not None else ""
    return (
        "# 追跡ドキュメント\n\n"
        "## 現在の状況\n"
        f"{updated}"
        "### 現在地と次の一手\n- 最中の作業: x\n\n"
        "## 目的と完了条件\nupdated_at: 1999-01-01T00:00:00Z\n"  # 次の節の updated_at は読まれない
    )


class Env:
    """1 ケース分の一時プロジェクト。"""

    def __init__(self, tmp: str, *, campaign_id: str | None = CAMPAIGN, with_tracker: bool = True) -> None:
        self.root = Path(tmp)
        self.session_dir = self.root / ".cursor" / ".session"
        self.session_dir.mkdir(parents=True)
        state: dict = {"session_id": SID}
        if campaign_id is not None:
            state["campaign_id"] = campaign_id
        (self.session_dir / f"{SID}.json").write_text(json.dumps(state), encoding="utf-8")
        self.tracking_dir = self.root / ".cursor" / ".tracking"
        self.tracking_dir.mkdir(parents=True)
        self.tracker = self.tracking_dir / f"tracker-{CAMPAIGN}.md"
        if with_tracker:
            self.tracker.write_text("# tracker\n", encoding="utf-8")
        self.script = self.root / "session-tracker-nudge.sh"
        self.script.write_text(render(NUDGE_TEMPLATE), encoding="utf-8")
        self.script.chmod(0o700)

    @property
    def marker(self) -> Path:
        return self.session_dir / f"{SID}.tracker-nudge"

    def write_tracker(self, text: str, *, mtime: float | None = None) -> None:
        self.tracker.write_text(text, encoding="utf-8")
        if mtime is not None:
            os.utime(self.tracker, (mtime, mtime))

    def write_marker(self, next_at: int) -> None:
        self.marker.write_text(f"{next_at}\n", encoding="utf-8")

    def read_marker(self) -> int:
        return int(self.marker.read_text(encoding="utf-8").strip())

    def env(self, *, sid: str | None = SID, path: str | None = None) -> dict[str, str]:
        env = dict(os.environ)
        env["CURSOR_PROJECT_DIR"] = str(self.root)
        if sid is None:
            env.pop("CTX_BUDGET_SESSION_ID", None)
        else:
            env["CTX_BUDGET_SESSION_ID"] = sid
        if path is not None:
            env["PATH"] = path
        return env

    def run(self, payload: dict, *, sid: str | None = SID, path: str | None = None) -> dict:
        result = subprocess.run(  # noqa: S603 - 制御された一時 fixture
            [BASH, str(self.script)],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            env=self.env(sid=sid, path=path),
            check=False,
        )
        assert_equal(result.returncode, 0, f"nudge exit code ({result.stderr!r})")
        return json.loads(result.stdout)


def nudged(result: dict) -> bool:
    return "additional_context" in result and "[CONTEXT_TRACKER_NUDGE]" in result["additional_context"]


# ---------------------------------------------------------------------------
# 発火条件
# ---------------------------------------------------------------------------
def test_fresh_tracker_does_not_nudge_and_defers_next_check() -> None:
    with tempfile.TemporaryDirectory(prefix="nudge-fresh-") as tmp:
        env = Env(tmp)
        updated = int(time.time()) - 5 * 60
        env.write_tracker(tracker_text(iso(updated)))
        assert_equal(env.run(FIXTURE_POST_TOOL_USE_PARENT), {}, "fresh tracker")
        # 更新時刻 + 催促までの分数 まで判定しない
        assert_equal(env.read_marker(), updated + STALE_MINUTES * 60, "next check time for a fresh tracker")


def test_stale_tracker_nudges_then_interval_suppresses() -> None:
    with tempfile.TemporaryDirectory(prefix="nudge-stale-") as tmp:
        env = Env(tmp)
        env.write_tracker(tracker_text(iso(time.time() - 20 * 60)))
        before = int(time.time())
        result = env.run(FIXTURE_POST_TOOL_USE_PARENT)
        assert nudged(result), result
        context = result["additional_context"]
        assert str(env.tracker) in context
        assert "「## 現在の状況」" in context and "updated_at" in context and "判断履歴" in context
        assert "ユーザーへの言及は不要" in context
        # 催促したので、再催促の間隔（現在 + 15 分）まで判定しない
        next_at = env.read_marker()
        assert before + INTERVAL_MINUTES * 60 <= next_at <= int(time.time()) + INTERVAL_MINUTES * 60 + 1, next_at
        # 直後の呼び出しは、tracker が古いままでも出ない
        assert_equal(env.run(FIXTURE_POST_TOOL_USE_PARENT), {}, "inside the re-nudge interval")
        # 間隔を過ぎれば、まだ古い限り再び出る
        env.write_marker(int(time.time()) - 1)
        assert nudged(env.run(FIXTURE_POST_TOOL_USE_PARENT)), "re-nudge after the interval"
        # tracker が更新されれば、間隔を過ぎても出ず、次回判定時刻は更新時刻 + 15 分になる
        updated = int(time.time()) - 60
        env.write_tracker(tracker_text(iso(updated)))
        env.write_marker(int(time.time()) - 1)
        assert_equal(env.run(FIXTURE_POST_TOOL_USE_PARENT), {}, "updated tracker")
        assert_equal(env.read_marker(), updated + STALE_MINUTES * 60, "next check after an update")


def test_updated_at_is_read_only_from_the_status_section() -> None:
    with tempfile.TemporaryDirectory(prefix="nudge-section-") as tmp:
        env = Env(tmp)
        # 「現在の状況」の updated_at が古い。後ろの節には古い値、ファイルの mtime は新しい。
        env.write_tracker(tracker_text(iso(time.time() - 60 * 60)), mtime=time.time())
        assert nudged(env.run(FIXTURE_POST_TOOL_USE_PARENT)), "updated_at wins over mtime when present"


def test_updated_at_later_than_the_write_time_is_capped_at_mtime() -> None:
    with tempfile.TemporaryDirectory(prefix="nudge-future-") as tmp:
        env = Env(tmp)
        # 書込みは 20 分前なのに、updated_at は 33 分先（丸めた時刻を手で書いた）。書込み時刻で判定して催促する
        future = time.time() + 33 * 60
        env.write_tracker(tracker_text(iso(future)), mtime=time.time() - 20 * 60)
        result = env.run(FIXTURE_POST_TOOL_USE_PARENT)
        assert nudged(result), "a future updated_at must not suppress the nudge"
        context = result["additional_context"]
        assert iso(future) in context and "実際の書込み時刻より後" in context, context
        assert "date -u +%Y-%m-%dT%H:%M:%SZ" in context, context
        # 書込み時刻より後でも、書込みが新しければ出ない。次回判定は書込み時刻 + 15 分
        env.marker.unlink()
        written = int(time.time()) - 60
        env.write_tracker(tracker_text(iso(written + 3 * 3600)), mtime=written)
        assert_equal(env.run(FIXTURE_POST_TOOL_USE_PARENT), {}, "recent write with a future updated_at")
        assert_equal(env.read_marker(), written + STALE_MINUTES * 60, "next check from the write time")
        # 書込み時刻より前の updated_at には、未来の注記を付けない
        env.marker.unlink()
        env.write_tracker(tracker_text(iso(time.time() - 60 * 60)))
        result = env.run(FIXTURE_POST_TOOL_USE_PARENT)
        assert nudged(result) and "実際の書込み時刻より後" not in result["additional_context"]


def test_missing_or_placeholder_updated_at_falls_back_to_mtime() -> None:
    with tempfile.TemporaryDirectory(prefix="nudge-mtime-") as tmp:
        env = Env(tmp)
        for label, text in (
            ("no updated_at line", tracker_text(None)),
            ("placeholder updated_at", tracker_text("<!-- TODO: AI が記入（UTC。例: 2026-12-05T03:00:00Z） -->")),
            ("old format without the status section", tracker_text(None, heading=False)),
        ):
            if env.marker.exists():
                env.marker.unlink()
            env.write_tracker(text, mtime=time.time() - 30 * 60)
            assert nudged(env.run(FIXTURE_POST_TOOL_USE_PARENT)), f"stale mtime must nudge ({label})"
            env.marker.unlink()
            env.write_tracker(text, mtime=time.time() - 60)
            assert_equal(env.run(FIXTURE_POST_TOOL_USE_PARENT), {}, f"fresh mtime must not nudge ({label})")


def test_without_campaign_or_tracker_returns_empty_and_rechecks_shortly() -> None:
    with tempfile.TemporaryDirectory(prefix="nudge-nocampaign-") as tmp:
        env = Env(tmp, campaign_id=None)
        before = int(time.time())
        assert_equal(env.run(FIXTURE_POST_TOOL_USE_PARENT), {}, "no campaign_id")
        assert before + SHORT_RECHECK_SECONDS <= env.read_marker() <= int(time.time()) + SHORT_RECHECK_SECONDS + 1
    with tempfile.TemporaryDirectory(prefix="nudge-notracker-") as tmp:
        env = Env(tmp, with_tracker=False)
        before = int(time.time())
        assert_equal(env.run(FIXTURE_POST_TOOL_USE_PARENT), {}, "no tracker file")
        assert before + SHORT_RECHECK_SECONDS <= env.read_marker() <= int(time.time()) + SHORT_RECHECK_SECONDS + 1
    with tempfile.TemporaryDirectory(prefix="nudge-badcampaign-") as tmp:
        env = Env(tmp, campaign_id="../evil")
        assert_equal(env.run(FIXTURE_POST_TOOL_USE_PARENT), {}, "invalid campaign_id is never turned into a path")


def test_subagent_foreign_session_and_other_events_are_ignored() -> None:
    with tempfile.TemporaryDirectory(prefix="nudge-subagent-") as tmp:
        env = Env(tmp)
        env.write_tracker(tracker_text(iso(time.time() - 60 * 60)))
        assert_equal(env.run(FIXTURE_POST_TOOL_USE_SUBAGENT), {}, "subagent input")
        only_tool = {k: v for k, v in FIXTURE_POST_TOOL_USE_SUBAGENT.items() if k != "parent_agent_id"}
        only_tool["session_id"] = SID
        assert_equal(env.run(only_tool), {}, "parent_tool_call_id only")
        only_agent = {k: v for k, v in FIXTURE_POST_TOOL_USE_SUBAGENT.items() if k != "parent_tool_call_id"}
        only_agent["session_id"] = SID
        assert_equal(env.run(only_agent), {}, "parent_agent_id only")
        foreign = {**FIXTURE_POST_TOOL_USE_PARENT, "session_id": SUB_SID, "conversation_id": SUB_SID}
        assert_equal(env.run(foreign), {}, "session mismatch")
        for event in ("postToolUseFailure", "stop", "afterShellExecution"):
            assert_equal(env.run({**FIXTURE_POST_TOOL_USE_PARENT, "hook_event_name": event}), {}, f"event {event}")
        assert not env.marker.exists(), "ignored events must not touch the marker"
        # 親の Task 自身（parent_* なし）は親として扱う。ID が取れないイベントは照合できないので通す
        event = {k: v for k, v in FIXTURE_POST_TOOL_USE_PARENT.items() if k not in ("session_id", "conversation_id")}
        assert nudged(env.run(event)), "events without IDs cannot be compared and must pass"


def test_does_not_overlap_with_compact_restore_in_flight() -> None:
    with tempfile.TemporaryDirectory(prefix="nudge-pending-") as tmp:
        env = Env(tmp)
        env.write_tracker(tracker_text(iso(time.time() - 60 * 60)))
        for name in (f"{SID}.pending-reread", f"{SID}.reread-inflight"):
            path = env.session_dir / name
            path.write_text("{}\n", encoding="utf-8")
            before = int(time.time())
            assert_equal(env.run(FIXTURE_POST_TOOL_USE_PARENT), {}, f"{name} present")
            assert before + SHORT_RECHECK_SECONDS <= env.read_marker() <= int(time.time()) + SHORT_RECHECK_SECONDS + 1
            path.unlink()
            env.marker.unlink()
        assert nudged(env.run(FIXTURE_POST_TOOL_USE_PARENT)), "nudges once the compact restore is done"


# ---------------------------------------------------------------------------
# 速い経路・fail_open
# ---------------------------------------------------------------------------
def _fake_jq_path(tmp: str, log: Path) -> str:
    """jq の起動を記録するラッパーを先頭に置いた PATH を作る。"""
    real_jq = shutil.which("jq")
    assert real_jq, "jq is required for the test"
    bin_dir = Path(tmp) / "bin-fake-jq"
    bin_dir.mkdir()
    wrapper = bin_dir / "jq"
    wrapper.write_text(f'#!/bin/bash\necho x >> "{log}"\nexec "{real_jq}" "$@"\n', encoding="utf-8")
    wrapper.chmod(0o700)
    return f"{bin_dir}{os.pathsep}{os.environ['PATH']}"


def test_fast_path_does_not_start_jq() -> None:
    with tempfile.TemporaryDirectory(prefix="nudge-fast-") as tmp:
        env = Env(tmp)
        log = Path(tmp) / "jq-calls.log"
        path = _fake_jq_path(tmp, log)
        env.write_tracker(tracker_text(iso(time.time() - 60 * 60)))
        # 次回判定時刻の前: jq を起動しない（tracker が古くても出ない）
        env.write_marker(int(time.time()) + 600)
        assert_equal(env.run(FIXTURE_POST_TOOL_USE_PARENT, path=path), {}, "before the next check time")
        assert not log.exists(), "the fast path must not start jq"
        # 次回判定時刻を過ぎた: 通常の判定（jq を使う）
        env.write_marker(int(time.time()) - 1)
        assert nudged(env.run(FIXTURE_POST_TOOL_USE_PARENT, path=path)), "after the next check time"
        assert log.exists(), "the slow path starts jq"
        # マーカーが壊れていても判定に進む（fail_open）
        log.unlink()
        env.marker.write_text("not-a-number\n", encoding="utf-8")
        assert nudged(env.run(FIXTURE_POST_TOOL_USE_PARENT, path=path)), "a corrupted marker must not block the check"


def test_fail_open_without_jq_or_session_id() -> None:
    with tempfile.TemporaryDirectory(prefix="nudge-failopen-") as tmp:
        env = Env(tmp)
        env.write_tracker(tracker_text(iso(time.time() - 60 * 60)))
        bin_dir = Path(tmp) / "bin-without-jq"
        bin_dir.mkdir()
        for name in ("cat", "date"):
            found = shutil.which(name)
            assert found, f"{name} is required for the test"
            (bin_dir / name).symlink_to(found)
        assert_equal(env.run(FIXTURE_POST_TOOL_USE_PARENT, path=str(bin_dir)), {}, "jq missing")
        for bad in (None, "", "../evil", "a b"):
            assert_equal(env.run(FIXTURE_POST_TOOL_USE_PARENT, sid=bad), {}, f"bad sid {bad!r}")
        result = subprocess.run(  # noqa: S603
            [BASH, str(env.script)], input="", text=True, capture_output=True, env=env.env(), check=False
        )
        assert_equal(json.loads(result.stdout), {}, "empty payload")
        assert not env.marker.exists(), "fail_open paths must not write the marker"


# ---------------------------------------------------------------------------
# 静的な登録契約
# ---------------------------------------------------------------------------
def test_static_registration_contract() -> None:
    hooks = json.loads(HOOKS_JSON_TEMPLATE.read_text(encoding="utf-8"))["hooks"]
    command = ".cursor/hooks/session-tracker-nudge.sh"
    commands = [entry["command"] for entry in hooks["postToolUse"]]
    assert command in commands, "postToolUse must register the tracker nudge"
    assert all(entry["timeout"] == 5 for entry in hooks["postToolUse"] if entry["command"] == command)
    for event in ("postToolUseFailure", "stop", "beforeSubmitPrompt", "preCompact"):
        assert command not in [entry["command"] for entry in hooks[event]], f"{event} must not register the nudge"

    manifest = MANIFEST.read_text(encoding="utf-8")
    output_block = manifest.split(f"  - path: {command}", 1)[1].split("\n  - path:", 1)[0]
    assert "template: hooks/session-tracker-nudge.sh.template" in output_block
    assert "mode: render" in output_block and "executable: true" in output_block
    for section in ("postToolUse", "additional_context", "parent_agent_id", "tracker-nudge"):
        assert f'"{section}"' in output_block, f"outputs[] required_sections must include {section}"
    assert '".cursor/.session/{session_id}.tracker-nudge"' in manifest, "state_files must list the marker"

    # 催促の既定値: seed manifest（framework.budget_thresholds が単一 SoT）とこのテストの固定値が一致する
    sys.path.insert(0, str(SKILL_DIR.parent / "agentic-workflow-engine" / "scripts"))
    import genlib  # noqa: E402

    thresholds = genlib.load_manifest(str(MANIFEST))["framework"]["budget_thresholds"]
    assert_equal(thresholds["tracker_nudge_stale_minutes"], STALE_MINUTES, "seed stale minutes")
    assert_equal(thresholds["tracker_nudge_interval_minutes"], INTERVAL_MINUTES, "seed interval minutes")
    assert f"    tracker_nudge_stale_minutes: {STALE_MINUTES}\n" in manifest
    assert f"    tracker_nudge_interval_minutes: {INTERVAL_MINUTES}\n" in manifest

    readme = (TEMPLATE_DIR / "hooks" / "README.md.template").read_text(encoding="utf-8")
    for needle in ("session-tracker-nudge.sh", "tracker-nudge", "test_session_tracker_nudge.py"):
        assert needle in readme, f"hooks README must mention {needle}"
    cleanup = (TEMPLATE_DIR / "skills" / "campaign-cleanup" / "scripts" / "campaign-cleanup.sh.template").read_text(
        encoding="utf-8"
    )
    assert cleanup.count("tracker-nudge") >= 2, "cleanup must allow and protect the marker"


def test_template_renders_and_is_valid_bash() -> None:
    with tempfile.TemporaryDirectory(prefix="nudge-syntax-") as tmp:
        script = Path(tmp) / "session-tracker-nudge.sh"
        script.write_text(render(NUDGE_TEMPLATE), encoding="utf-8")
        result = subprocess.run(  # noqa: S603
            [BASH, "-n", str(script)], capture_output=True, text=True, check=False
        )
        assert_equal(result.returncode, 0, f"bash -n: {result.stderr}")
    source = NUDGE_TEMPLATE.read_text(encoding="utf-8")
    # 全ツール呼び出しで発火するため、速い経路（マーカーの時刻判定）は jq の利用より前にある
    assert source.index("速い経路") < source.index("command -v jq"), "fast path must precede the jq check"
    assert source.index("速い経路") < source.index("input_field()"), "fast path must precede jq parsing"
    assert "flock" not in source, "the nudge must not rely on flock"
    assert "followup_message:" not in source, "the nudge never returns a followup "
    assert "additional_context: $c" in source, "the nudge returns additional_context only"


def main() -> int:
    tests = (
        test_fresh_tracker_does_not_nudge_and_defers_next_check,
        test_stale_tracker_nudges_then_interval_suppresses,
        test_updated_at_is_read_only_from_the_status_section,
        test_updated_at_later_than_the_write_time_is_capped_at_mtime,
        test_missing_or_placeholder_updated_at_falls_back_to_mtime,
        test_without_campaign_or_tracker_returns_empty_and_rechecks_shortly,
        test_subagent_foreign_session_and_other_events_are_ignored,
        test_does_not_overlap_with_compact_restore_in_flight,
        test_fast_path_does_not_start_jq,
        test_fail_open_without_jq_or_session_id,
        test_static_registration_contract,
        test_template_renders_and_is_valid_bash,
    )
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            print(f"[test_session_tracker_nudge] FAIL: {test.__name__}: {exc}")
            return 1
    print(f"[test_session_tracker_nudge] PASS ({len(tests)}/{len(tests)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
