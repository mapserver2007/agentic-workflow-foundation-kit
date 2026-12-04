#!/usr/bin/env python3
"""compact 直後の読み直し差し込み（A1）の Hook 契約を検査する。

対象: session-compact-reread.sh（postToolUse / postToolUseFailure / stop）と
session-compact-observer.sh の pending-reread マーカー書き込み。

イベントの形（fixture）は kit-reference-app の PoC（2026-12-04、tmp/poc-a1/events.jsonl）で
実測したキー構成だけを抜き出して固定している。秘匿値・ユーザーの入力文・メールアドレス等は含めない。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
TEMPLATE_DIR = SKILL_DIR / "templates"
REREAD_TEMPLATE = TEMPLATE_DIR / "hooks" / "session-compact-reread.sh.template"
OBSERVER_TEMPLATE = TEMPLATE_DIR / "hooks" / "session-compact-observer.sh.template"
BYTE_HELPER_TEMPLATE = TEMPLATE_DIR / "hooks" / "session-byte-count.sh.template"
HOOKS_JSON_TEMPLATE = TEMPLATE_DIR / "hooks.json.template"
README_TEMPLATE = TEMPLATE_DIR / "hooks" / "README.md.template"
CLEANUP_TEMPLATE = (
    TEMPLATE_DIR / "skills" / "campaign-cleanup" / "scripts" / "campaign-cleanup.sh.template"
)
MANIFEST = SKILL_DIR / "manifest.yaml"
BASH = "/bin/bash"

SID = "c5b1eca2-65b5-407d-87b7-e078cb62e77b"
SUB_SID = "6e150028-98ba-4b85-95f3-8f9e0574b742"
CAMPAIGN = "C1"

# ---------------------------------------------------------------------------
# PoC 実測の fixture（キー構成のみ。値は匿名化したダミー）
# ---------------------------------------------------------------------------
# 親の preCompact: parent_* キーは無い。context_usage_percent は 100 を超える小数になりうる（実測 127.888）。
FIXTURE_PRE_COMPACT_PARENT = {
    "hook_event_name": "preCompact",
    "conversation_id": SID,
    "generation_id": "gen-0001",
    "model": "model-x",
    "trigger": "auto",
    "context_usage_percent": 127.888,
    "context_tokens": 383664,
    "context_window_size": 300000,
    "message_count": 133,
    "messages_to_compact": 100,
    "is_first_compaction": True,
    "session_id": SID,
    "transcript_path": None,
}
# 親の postToolUse: parent_* キーは存在しない。transcript_path は 1 ターン目では null。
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
# 親の postToolUseFailure: error_message / failure_type / is_interrupt を持つ。
FIXTURE_POST_TOOL_USE_FAILURE_PARENT = {
    "hook_event_name": "postToolUseFailure",
    "conversation_id": SID,
    "generation_id": "gen-0001",
    "model": "model-x",
    "tool_name": "Read",
    "tool_input": {"file_path": "/nonexistent/does_not_exist.txt"},
    "error_message": "File not found",
    "failure_type": "error",
    "duration": 3,
    "tool_use_id": "toolu_0002",
    "is_interrupt": False,
    "session_id": SID,
    "transcript_path": None,
}
# subagent 内のツール: parent_tool_call_id / parent_agent_id が付き、session_id / conversation_id は親と異なる。
FIXTURE_POST_TOOL_USE_SUBAGENT = {
    "hook_event_name": "postToolUse",
    "conversation_id": SUB_SID,
    "generation_id": "gen-0002",
    "model": "model-sub",
    "parent_tool_call_id": "0_tool_5c042da4",
    "tool_name": "Read",
    "tool_input": {"file_path": "/work/README.md"},
    "tool_output": "{}",
    "duration": 5,
    "tool_use_id": "call-0003",
    "session_id": SUB_SID,
    "parent_agent_id": SID,
    "transcript_path": None,
}
# 親の Task（subagent を起動したツール自身）の postToolUse は parent_* を持たない。
FIXTURE_POST_TOOL_USE_PARENT_TASK = {
    **FIXTURE_POST_TOOL_USE_PARENT,
    "tool_name": "Task",
    "tool_input": {"description": "dummy", "prompt": "dummy"},
}
# stop: PoC ではキー構成を記録していないため、必要最小限（イベント名と ID）だけを使う。
FIXTURE_STOP = {
    "hook_event_name": "stop",
    "conversation_id": SID,
    "session_id": SID,
    "transcript_path": None,
}

RENDER_VALUES = {
    "{{framework.budget_thresholds.max_snapshot_bytes}}": "8192",
    "{{project.tracking_artifact}}": ".cursor/.tracking/tracker-{campaign_id}.md",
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


class Env:
    """1 ケース分の一時プロジェクト。"""

    def __init__(self, tmp: str, *, campaign_id: str | None = CAMPAIGN) -> None:
        self.root = Path(tmp)
        self.session_dir = self.root / ".cursor" / ".session"
        self.session_dir.mkdir(parents=True)
        state: dict = {"session_id": SID}
        if campaign_id is not None:
            state["campaign_id"] = campaign_id
        (self.session_dir / f"{SID}.json").write_text(json.dumps(state), encoding="utf-8")
        helper = self.root / "session-byte-count.sh"
        helper.write_text(render(BYTE_HELPER_TEMPLATE), encoding="utf-8")
        helper.chmod(0o700)
        self.reread = self._write("session-compact-reread.sh", REREAD_TEMPLATE)
        self.observer = self._write("session-compact-observer.sh", OBSERVER_TEMPLATE)
        self.tracking_dir = self.root / ".cursor" / ".tracking"
        self.tracking_dir.mkdir(parents=True)
        self.tracker = self.tracking_dir / f"tracker-{CAMPAIGN}.md"
        self.tracker.write_text("# tracker\n", encoding="utf-8")
        self.artifacts_dir = self.root / ".cursor" / ".artifacts"

    def _write(self, name: str, template: Path) -> Path:
        script = self.root / name
        script.write_text(render(template), encoding="utf-8")
        script.chmod(0o700)
        return script

    # --- マーカー ---
    @property
    def pending(self) -> Path:
        return self.session_dir / f"{SID}.pending-reread"

    @property
    def inflight(self) -> Path:
        return self.session_dir / f"{SID}.reread-inflight"

    def write_marker(
        self,
        path: Path,
        *,
        retry: bool = False,
        compacted_at: int = 1700000000,
        tracker: str | None = None,
    ) -> None:
        path.write_text(
            json.dumps(
                {
                    "compacted_at": compacted_at,
                    "tracker": tracker if tracker is not None else str(self.tracker),
                    "retry": retry,
                }
            )
            + "\n",
            encoding="utf-8",
        )

    def read_marker(self, path: Path) -> dict:
        return json.loads(path.read_text(encoding="utf-8"))

    def outcomes(self) -> list[dict]:
        path = self.session_dir / "compact-reread-outcomes.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]

    # --- 実行 ---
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

    def run(
        self,
        script: Path,
        payload: dict,
        *,
        sid: str | None = SID,
        path: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - 制御された一時 fixture
            [BASH, str(script)],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            env=self.env(sid=sid, path=path),
            check=False,
        )

    def hook(self, payload: dict, **kwargs) -> dict:
        result = self.run(self.reread, payload, **kwargs)
        assert_equal(result.returncode, 0, f"reread exit code ({result.stderr!r})")
        return json.loads(result.stdout)

    def run_parallel(self, payloads: list[dict]) -> list[dict]:
        procs = [
            subprocess.Popen(  # noqa: S603
                [BASH, str(self.reread)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=self.env(),
            )
            for _ in payloads
        ]
        results = []
        for proc, payload in zip(procs, payloads):
            stdout, stderr = proc.communicate(json.dumps(payload))
            assert_equal(proc.returncode, 0, f"parallel reread exit code ({stderr!r})")
            results.append(json.loads(stdout))
        return results


def tool_event(base: dict, **overrides) -> dict:
    event = json.loads(json.dumps(base))
    event.update(overrides)
    return event


def read_event(file_path: str, **overrides) -> dict:
    return tool_event(
        FIXTURE_POST_TOOL_USE_PARENT,
        tool_name="Read",
        tool_input={"file_path": file_path},
        **overrides,
    )


def injected(result: dict) -> bool:
    return "additional_context" in result


# ---------------------------------------------------------------------------
# 速い経路・除外条件
# ---------------------------------------------------------------------------
def test_fast_path_and_fail_open() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-fast-") as tmp:
        env = Env(tmp)
        # マーカーが無い
        assert_equal(env.hook(FIXTURE_POST_TOOL_USE_PARENT), {}, "no marker")
        # jq が無い（マーカーがあっても素通し）
        env.write_marker(env.pending)
        bin_dir = Path(tmp) / "bin-without-jq"
        bin_dir.mkdir()
        for name in ("cat",):
            found = shutil.which(name)
            assert found, f"{name} is required for the test"
            (bin_dir / name).symlink_to(found)
        assert_equal(
            env.hook(FIXTURE_POST_TOOL_USE_PARENT, path=str(bin_dir)), {}, "jq missing"
        )
        assert env.pending.is_file(), "marker must remain when jq is missing"
        # CTX_BUDGET_SESSION_ID が空・不正
        for bad in (None, "", "../evil", "a b"):
            assert_equal(env.hook(FIXTURE_POST_TOOL_USE_PARENT, sid=bad), {}, f"bad sid {bad!r}")
        assert env.pending.is_file(), "marker must remain for invalid session IDs"
        # 不正な JSON / 対象外のイベント
        result = env.run(env.reread, {}, sid=SID)
        assert_equal(json.loads(result.stdout), {}, "empty payload")
        assert_equal(
            env.hook(tool_event(FIXTURE_POST_TOOL_USE_PARENT, hook_event_name="afterShellExecution")),
            {},
            "unrelated event",
        )
        assert env.pending.is_file(), "marker must remain for unrelated events"


def test_subagent_and_foreign_session_are_ignored() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-subagent-") as tmp:
        env = Env(tmp)
        env.write_marker(env.pending)
        assert_equal(env.hook(FIXTURE_POST_TOOL_USE_SUBAGENT), {}, "subagent input")
        assert env.pending.is_file(), "marker must remain after a subagent call"
        assert not env.inflight.exists()
        # parent_tool_call_id だけでも subagent とみなす
        only_tool = {k: v for k, v in FIXTURE_POST_TOOL_USE_SUBAGENT.items() if k != "parent_agent_id"}
        only_tool["session_id"] = SID
        assert_equal(env.hook(only_tool), {}, "parent_tool_call_id only")
        # session_id が一致しない
        foreign = tool_event(FIXTURE_POST_TOOL_USE_PARENT, session_id=SUB_SID, conversation_id=SUB_SID)
        assert_equal(env.hook(foreign), {}, "session mismatch")
        assert env.pending.is_file(), "marker must remain after a foreign session call"
        # 親の Task 自身（parent_* なし）は親として扱い、差し込む
        assert injected(env.hook(FIXTURE_POST_TOOL_USE_PARENT_TASK)), "parent Task must inject"


def test_event_without_session_id_is_not_blocked() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-empty-id-") as tmp:
        env = Env(tmp)
        env.write_marker(env.pending)
        event = tool_event(FIXTURE_POST_TOOL_USE_PARENT)
        event.pop("session_id")
        event.pop("conversation_id")
        assert injected(env.hook(event)), "events without IDs cannot be compared and must pass"


def test_corrupted_marker_is_discarded() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-corrupt-") as tmp:
        env = Env(tmp)
        env.pending.write_text("not json\n", encoding="utf-8")
        assert_equal(env.hook(FIXTURE_POST_TOOL_USE_PARENT), {}, "corrupted marker")
        assert not env.pending.exists(), "corrupted marker must be discarded"
        assert not env.inflight.exists()


# ---------------------------------------------------------------------------
# 差し込み
# ---------------------------------------------------------------------------
def test_injects_once() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-inject-") as tmp:
        env = Env(tmp)
        env.write_marker(env.pending)
        first = env.hook(FIXTURE_POST_TOOL_USE_PARENT)
        assert injected(first), first
        context = first["additional_context"]
        assert "[CONTEXT_REREAD]" in context
        assert str(env.tracker) in context, "tracker path must be in the instruction"
        assert "前回の指示では tracker が読まれていない" not in context
        assert not env.pending.exists(), "pending must be consumed"
        assert env.inflight.is_file(), "inflight must exist after injection"
        assert_equal(env.read_marker(env.inflight)["retry"], False, "inflight retry flag")
        # 2 回目以降は差し込まない
        assert_equal(env.hook(FIXTURE_POST_TOOL_USE_PARENT), {}, "second call")


def test_injects_on_failure_event() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-failure-") as tmp:
        env = Env(tmp)
        env.write_marker(env.pending)
        result = env.hook(FIXTURE_POST_TOOL_USE_FAILURE_PARENT)
        assert injected(result), "postToolUseFailure must inject"
        assert env.inflight.is_file()


def test_parallel_processes_inject_once() -> None:
    for _ in range(3):
        with tempfile.TemporaryDirectory(prefix="reread-parallel-inject-") as tmp:
            env = Env(tmp)
            env.write_marker(env.pending)
            results = env.run_parallel([FIXTURE_POST_TOOL_USE_PARENT] * 8)
            assert_equal(sum(1 for r in results if injected(r)), 1, "parallel injection count")
            assert env.inflight.is_file() and not env.pending.exists()
            assert_equal(env.outcomes(), [], "no outcomes before verification")


def test_transcript_line_is_conditional() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-transcript-") as tmp:
        env = Env(tmp)
        transcript = Path(tmp) / "transcript.jsonl"
        transcript.write_text("{}\n", encoding="utf-8")
        cases = (
            (None, False),
            ("", False),
            ("null", False),
            (str(Path(tmp) / "missing.jsonl"), False),
            (str(transcript), True),
        )
        for value, expected in cases:
            env.write_marker(env.pending)
            env.inflight.unlink(missing_ok=True)
            result = env.hook(tool_event(FIXTURE_POST_TOOL_USE_PARENT, transcript_path=value))
            assert injected(result), f"must inject for transcript_path={value!r}"
            assert_equal(
                "会話履歴" in result["additional_context"], expected, f"transcript line for {value!r}"
            )


def test_envelope_candidates() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-envelope-") as tmp:
        env = Env(tmp)
        # 候補が無い: 行を省く
        env.write_marker(env.pending)
        result = env.hook(FIXTURE_POST_TOOL_USE_PARENT)
        assert "step envelope" not in result["additional_context"], "no candidates must omit the line"

        # 4 件 + allowlist 外の名前: mtime の新しい 3 件だけ
        env.inflight.unlink()
        env.artifacts_dir.mkdir(parents=True)
        names = ["T-1--step1.md", "T-1--step2.md", "T-1--step3.md", "T-1--step4.md"]
        for index, name in enumerate(names):
            path = env.artifacts_dir / name
            path.write_text("campaign_slug: T-1\n", encoding="utf-8")
            os.utime(path, (1_700_000_000 + index * 100, 1_700_000_000 + index * 100))
        newest_invalid = env.artifacts_dir / "not-an-artifact.txt"
        newest_invalid.write_text("x", encoding="utf-8")
        os.utime(newest_invalid, (1_800_000_000, 1_800_000_000))
        env.write_marker(env.pending)
        context = env.hook(FIXTURE_POST_TOOL_USE_PARENT)["additional_context"]
        assert "T-1--step4.md" in context and "T-1--step3.md" in context and "T-1--step2.md" in context
        assert "T-1--step1.md" not in context, "only the 3 newest candidates"
        assert "not-an-artifact.txt" not in context
        assert "campaign_slug" in context, "instruction must name campaign_slug as the matching key"
        assert "docs/agent-tasks/reports/" in context, "instruction must name the report as a matching source"
        assert context.index("T-1--step4.md") < context.index("T-1--step3.md") < context.index("T-1--step2.md")


# ---------------------------------------------------------------------------
# 確認（verified）
# ---------------------------------------------------------------------------
def test_tracker_read_verifies() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-verify-") as tmp:
        env = Env(tmp)
        env.write_marker(env.pending)
        assert injected(env.hook(FIXTURE_POST_TOOL_USE_PARENT))
        # tracker 以外のツールが何回続いても、ターン中は unverified にならない
        for _ in range(10):
            assert_equal(env.hook(FIXTURE_POST_TOOL_USE_PARENT), {}, "unrelated tool")
        assert env.inflight.is_file() and env.outcomes() == []
        # 別ファイルの Read は一致しない
        assert_equal(env.hook(read_event(str(env.root / "README.md"))), {}, "other file read")
        assert env.inflight.is_file()
        # tracker の Read
        assert_equal(env.hook(read_event(str(env.tracker))), {}, "tracker read")
        assert not env.inflight.exists(), "inflight must be deleted after verification"
        rows = env.outcomes()
        assert_equal(len(rows), 1, "outcome rows")
        row = rows[0]
        assert_equal(row["outcome"], "verified", "outcome")
        assert_equal(row["reason"], "tracker_read", "reason")
        assert_equal(row["retried"], False, "retried")
        assert_equal(row["session_id"], SID, "session_id")
        assert_equal(row["campaign_id"], CAMPAIGN, "campaign_id")
        assert_equal(row["compacted_at"], 1700000000, "compacted_at")
        assert row["observed_at"].endswith("Z")


def test_path_normalization_for_verification() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-normalize-") as tmp:
        env = Env(tmp)
        link = env.root / "link-to-tracking"
        link.symlink_to(env.tracking_dir)
        candidates = {
            "relative": ".cursor/.tracking/tracker-C1.md",
            "dot-segments": str(env.root / ".cursor" / "x" / ".." / ".tracking" / "tracker-C1.md"),
            "symlinked directory": str(link / "tracker-C1.md"),
            "realpath": str(env.tracker.resolve()),
        }
        (env.root / ".cursor" / "x").mkdir()
        for label, file_path in candidates.items():
            env.write_marker(env.inflight, tracker=str(env.tracker))
            env.hook(read_event(file_path))
            assert not env.inflight.exists(), f"{label}: Read must verify"
        assert_equal(len(env.outcomes()), len(candidates), "one outcome per verification")
        # マーカー側が非正規形（symlink 経由）でも照合できる
        env.write_marker(env.inflight, tracker=str(link / "tracker-C1.md"))
        env.hook(read_event(str(env.tracker.resolve())))
        assert not env.inflight.exists(), "non-normalized marker path must verify"


def test_parallel_tracker_reads_record_once() -> None:
    for _ in range(3):
        with tempfile.TemporaryDirectory(prefix="reread-parallel-verify-") as tmp:
            env = Env(tmp)
            env.write_marker(env.inflight)
            env.run_parallel([read_event(str(env.tracker))] * 6)
            rows = env.outcomes()
            assert_equal(len(rows), 1, "parallel verification rows")
            assert_equal(rows[0]["outcome"], "verified", "parallel verification outcome")
            assert not env.inflight.exists()


def test_injecting_call_that_reads_tracker_injects_and_verifies() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-self-verify-") as tmp:
        env = Env(tmp)
        env.write_marker(env.pending)
        result = env.hook(read_event(str(env.tracker)))
        assert injected(result), "the triggering call must still inject (for envelopes)"
        assert not env.inflight.exists(), "the triggering Read already verifies"
        rows = env.outcomes()
        assert_equal([r["outcome"] for r in rows], ["verified"], "outcome rows")


# ---------------------------------------------------------------------------
# stop（確定・再差し込み・持ち越し）
# ---------------------------------------------------------------------------
def test_stop_reserves_one_retry_then_gives_up() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-stop-retry-") as tmp:
        env = Env(tmp)
        env.write_marker(env.inflight, retry=False)
        assert_equal(env.hook(FIXTURE_STOP), {}, "stop output")
        assert not env.inflight.exists()
        assert env.pending.is_file(), "retry must be reserved as a pending marker"
        assert_equal(env.read_marker(env.pending)["retry"], True, "retry flag")
        assert_equal(env.read_marker(env.pending)["compacted_at"], 1700000000, "compacted_at kept")
        assert_equal(env.outcomes(), [], "no outcome is recorded when a retry is reserved")

        # 次ターン: 最初の親ツールで、前回読まれなかった旨を付けて 1 回だけ差し込む
        context = env.hook(FIXTURE_POST_TOOL_USE_PARENT)["additional_context"]
        assert "前回の指示では tracker が読まれていない" in context
        assert_equal(env.read_marker(env.inflight)["retry"], True, "retried inflight")
        assert_equal(env.hook(FIXTURE_POST_TOOL_USE_PARENT), {}, "no third injection")

        # 再差し込み後に tracker が読まれれば verified（retried: true）
        env.hook(read_event(str(env.tracker)))
        rows = env.outcomes()
        assert_equal([(r["outcome"], r["retried"]) for r in rows], [("verified", True)], "retry verified")


def test_stop_after_retry_is_unverified() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-stop-unverified-") as tmp:
        env = Env(tmp)
        env.write_marker(env.inflight, retry=True)
        assert_equal(env.hook(FIXTURE_STOP), {}, "stop output")
        assert not env.inflight.exists() and not env.pending.exists(), "no further injection"
        rows = env.outcomes()
        assert_equal(len(rows), 1, "outcome rows")
        assert_equal(
            (rows[0]["outcome"], rows[0]["reason"], rows[0]["retried"]),
            ("unverified", "turn_ended", True),
            "unverified row",
        )


def test_stop_with_new_compact_records_superseded() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-stop-superseded-") as tmp:
        env = Env(tmp)
        env.write_marker(env.inflight, retry=False, compacted_at=1700000000)
        env.write_marker(env.pending, retry=False, compacted_at=1700000999)
        assert_equal(env.hook(FIXTURE_STOP), {}, "stop output")
        assert not env.inflight.exists()
        assert_equal(env.read_marker(env.pending)["compacted_at"], 1700000999, "new pending kept as is")
        assert_equal(env.read_marker(env.pending)["retry"], False, "no retry reserved")
        rows = env.outcomes()
        assert_equal(len(rows), 1, "outcome rows")
        assert_equal(
            (rows[0]["outcome"], rows[0]["reason"], rows[0]["compacted_at"]),
            ("unverified", "superseded", 1700000000),
            "superseded row",
        )


def test_stop_keeps_pending_for_next_turn() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-stop-pending-") as tmp:
        env = Env(tmp)
        env.write_marker(env.pending)
        assert_equal(env.hook(FIXTURE_STOP), {}, "stop output")
        assert env.pending.is_file(), "stop must not delete pending-reread"
        assert injected(env.hook(FIXTURE_POST_TOOL_USE_PARENT)), "next turn's first parent tool injects"


def test_stop_never_returns_followup() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-stop-silent-") as tmp:
        env = Env(tmp)
        for retry in (False, True):
            env.write_marker(env.inflight, retry=retry)
            assert_equal(env.hook(FIXTURE_STOP), {}, f"stop output (retry={retry})")
            env.pending.unlink(missing_ok=True)


def test_new_compact_while_inflight_records_superseded_and_injects() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-inflight-superseded-") as tmp:
        env = Env(tmp)
        env.write_marker(env.inflight, retry=False, compacted_at=1700000000)
        env.write_marker(env.pending, retry=False, compacted_at=1700000500)
        result = env.hook(FIXTURE_POST_TOOL_USE_PARENT)
        assert injected(result), "the new compact must be injected"
        rows = env.outcomes()
        assert_equal(len(rows), 1, "outcome rows")
        assert_equal(
            (rows[0]["outcome"], rows[0]["reason"], rows[0]["compacted_at"]),
            ("unverified", "superseded", 1700000000),
            "superseded row for the replaced inflight",
        )
        assert_equal(env.read_marker(env.inflight)["compacted_at"], 1700000500, "new inflight")


# ---------------------------------------------------------------------------
# observer
# ---------------------------------------------------------------------------
def run_observer(env: Env, payload: dict, **kwargs) -> dict:
    result = env.run(env.observer, payload, **kwargs)
    assert_equal(result.returncode, 0, f"observer exit code ({result.stderr!r})")
    return json.loads(result.stdout)


def test_observer_writes_pending_reread() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-observer-") as tmp:
        env = Env(tmp)
        run_observer(env, FIXTURE_PRE_COMPACT_PARENT)  # context_usage_percent = 127.888
        marker = env.read_marker(env.pending)
        assert_equal(marker["retry"], False, "retry flag")
        assert isinstance(marker["compacted_at"], int) and marker["compacted_at"] > 1_600_000_000
        assert_equal(
            os.path.realpath(marker["tracker"]),
            os.path.realpath(str(env.tracker)),
            "tracker path",
        )
        assert marker["tracker"].startswith("/"), "tracker must be an absolute path"
        # 既存の挙動は変わらない
        assert (env.session_dir / f"{SID}.pending-handoff").is_file()
        assert (env.session_dir / "compact-events.jsonl").is_file()
        # observer が書いたマーカーを reread Hook がそのまま消費して差し込む
        assert injected(env.hook(FIXTURE_POST_TOOL_USE_PARENT))


def test_observer_marker_uses_normalized_tracker_when_dir_exists() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-observer-norm-") as tmp:
        env = Env(tmp)
        # tracker ディレクトリが実在し、PROJECT_DIR が symlink 経由でも実体パスで書く
        link_root = Path(tmp).parent / (Path(tmp).name + "-link")
        link_root.symlink_to(Path(tmp))
        try:
            result = subprocess.run(  # noqa: S603
                [BASH, str(env.observer)],
                input=json.dumps(FIXTURE_PRE_COMPACT_PARENT),
                text=True,
                capture_output=True,
                env={**env.env(), "CURSOR_PROJECT_DIR": str(link_root)},
                check=False,
            )
            assert_equal(result.returncode, 0, f"observer exit code ({result.stderr!r})")
            marker = env.read_marker(env.pending)
            assert_equal(marker["tracker"], os.path.realpath(str(env.tracker)), "normalized tracker")
        finally:
            link_root.unlink()


def test_observer_writes_marker_without_usage_percent() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-observer-nousage-") as tmp:
        env = Env(tmp)
        payload = {k: v for k, v in FIXTURE_PRE_COMPACT_PARENT.items() if k != "context_usage_percent"}
        run_observer(env, payload)
        assert env.pending.is_file(), "reread does not use the usage percent; the marker must be written"
        assert not (env.session_dir / f"{SID}.pending-handoff").exists(), "pending-handoff keeps its behavior"


def test_observer_skips_without_campaign_id() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-observer-nocampaign-") as tmp:
        env = Env(tmp, campaign_id=None)
        run_observer(env, FIXTURE_PRE_COMPACT_PARENT)
        assert not env.pending.exists(), "no tracker path can be resolved without campaign_id"


def test_observer_skips_subagent_and_foreign_session() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-observer-subagent-") as tmp:
        env = Env(tmp)
        subagent = tool_event(
            FIXTURE_PRE_COMPACT_PARENT,
            parent_agent_id=SID,
            session_id=SUB_SID,
            conversation_id=SUB_SID,
        )
        run_observer(env, subagent)
        assert not env.pending.exists(), "subagent compact must not arm the parent"
        only_parent = tool_event(FIXTURE_PRE_COMPACT_PARENT, parent_agent_id=SID)
        run_observer(env, only_parent)
        assert not env.pending.exists(), "parent_agent_id alone must skip"
        foreign = tool_event(FIXTURE_PRE_COMPACT_PARENT, session_id=SUB_SID, conversation_id=SUB_SID)
        run_observer(env, foreign)
        assert not env.pending.exists(), "foreign session must skip"
        # 既存の観測は従来どおり記録される
        assert (env.session_dir / "compact-events.jsonl").is_file()
        assert (env.session_dir / f"{SID}.pending-handoff").is_file()


def test_observer_records_superseded_for_reserved_retry() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-observer-retry-") as tmp:
        env = Env(tmp)
        env.write_marker(env.pending, retry=True, compacted_at=1700000000)
        run_observer(env, FIXTURE_PRE_COMPACT_PARENT)
        rows = env.outcomes()
        assert_equal(len(rows), 1, "outcome rows")
        assert_equal(
            (rows[0]["outcome"], rows[0]["reason"], rows[0]["retried"], rows[0]["compacted_at"]),
            ("unverified", "superseded", True, 1700000000),
            "superseded row for the reserved retry",
        )
        marker = env.read_marker(env.pending)
        assert_equal(marker["retry"], False, "new marker is a first-time injection")
        assert marker["compacted_at"] != 1700000000, "new marker must carry the new compact time"

        # retry: false の予約中マーカーを上書きしても記録しない（差し込み前の取り消し）
        env.write_marker(env.pending, retry=False, compacted_at=1700000001)
        run_observer(env, FIXTURE_PRE_COMPACT_PARENT)
        assert_equal(len(env.outcomes()), 1, "no row for a never-injected pending marker")


# ---------------------------------------------------------------------------
# 静的な登録契約
# ---------------------------------------------------------------------------
def test_static_registration_contract() -> None:
    hooks = json.loads(HOOKS_JSON_TEMPLATE.read_text(encoding="utf-8"))["hooks"]
    command = ".cursor/hooks/session-compact-reread.sh"
    for event in ("postToolUse", "postToolUseFailure", "stop"):
        commands = [entry["command"] for entry in hooks[event]]
        assert command in commands, f"{event} must register {command}"
        assert all(entry["timeout"] == 5 for entry in hooks[event] if entry["command"] == command)
    assert_equal(
        [entry["command"] for entry in hooks["stop"]],
        [".cursor/hooks/session-budget-evaluator.sh", command],
        "stop order (evaluator first)",
    )

    manifest = MANIFEST.read_text(encoding="utf-8")
    hook_events = manifest.split("hook_events:", 1)[1].split("exit_codes:", 1)[0]
    for event in ("postToolUse", "postToolUseFailure"):
        assert f"- {event}" in hook_events, f"framework.hook_events must list {event}"
    output_block = manifest.split(f"  - path: {command}", 1)[1].split("\n  - path:", 1)[0]
    assert "template: hooks/session-compact-reread.sh.template" in output_block
    assert "mode: render" in output_block and "executable: true" in output_block
    for section in (
        "postToolUse",
        "postToolUseFailure",
        "pending-reread",
        "reread-inflight",
        "additional_context",
        "parent_agent_id",
        "compact-reread-outcomes.jsonl",
    ):
        assert f'"{section}"' in output_block, f"outputs[] required_sections must include {section}"
    hooks_json_block = manifest.split("  - path: .cursor/hooks.json", 1)[1].split("\n  - path:", 1)[0]
    for section in ("postToolUse", "postToolUseFailure"):
        assert f'"{section}"' in hooks_json_block, f"hooks.json required_sections must include {section}"
    for state_file in (
        "{session_id}.pending-reread",
        "{session_id}.reread-inflight",
        "compact-reread-outcomes.jsonl",
    ):
        assert f'".cursor/.session/{state_file}"' in manifest, f"state_files must list {state_file}"

    readme = README_TEMPLATE.read_text(encoding="utf-8")
    for needle in (
        "session-compact-reread.sh",
        "pending-reread",
        "reread-inflight",
        "compact-reread-outcomes.jsonl",
        "test_session_compact_reread.py",
    ):
        assert needle in readme, f"hooks README must mention {needle}"

    cleanup = CLEANUP_TEMPLATE.read_text(encoding="utf-8")
    assert "pending-reread" in cleanup and "reread-inflight" in cleanup
    assert "compact-reread-outcomes.jsonl" in cleanup


def test_templates_render_and_are_valid_bash() -> None:
    with tempfile.TemporaryDirectory(prefix="reread-syntax-") as tmp:
        for template in (REREAD_TEMPLATE, OBSERVER_TEMPLATE):
            script = Path(tmp) / template.name.replace(".template", "")
            script.write_text(render(template), encoding="utf-8")
            result = subprocess.run(  # noqa: S603
                [BASH, "-n", str(script)], capture_output=True, text=True, check=False
            )
            assert_equal(result.returncode, 0, f"bash -n {template.name}: {result.stderr}")
        # 全ツール呼び出しで発火するため、速い経路は jq より前にある
        source = REREAD_TEMPLATE.read_text(encoding="utf-8")
        assert source.index("速い経路") < source.index("input_field()"), "fast path must precede jq parsing"
        assert "flock" not in source.replace("flock の無い", ""), "reread must not rely on flock"


def main() -> int:
    tests = (
        test_fast_path_and_fail_open,
        test_subagent_and_foreign_session_are_ignored,
        test_event_without_session_id_is_not_blocked,
        test_corrupted_marker_is_discarded,
        test_injects_once,
        test_injects_on_failure_event,
        test_parallel_processes_inject_once,
        test_transcript_line_is_conditional,
        test_envelope_candidates,
        test_tracker_read_verifies,
        test_path_normalization_for_verification,
        test_parallel_tracker_reads_record_once,
        test_injecting_call_that_reads_tracker_injects_and_verifies,
        test_stop_reserves_one_retry_then_gives_up,
        test_stop_after_retry_is_unverified,
        test_stop_with_new_compact_records_superseded,
        test_stop_keeps_pending_for_next_turn,
        test_stop_never_returns_followup,
        test_new_compact_while_inflight_records_superseded_and_injects,
        test_observer_writes_pending_reread,
        test_observer_marker_uses_normalized_tracker_when_dir_exists,
        test_observer_writes_marker_without_usage_percent,
        test_observer_skips_without_campaign_id,
        test_observer_skips_subagent_and_foreign_session,
        test_observer_records_superseded_for_reserved_retry,
        test_static_registration_contract,
        test_templates_render_and_are_valid_bash,
    )
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            print(f"[test_session_compact_reread] FAIL: {test.__name__}: {exc}")
            return 1
    print(f"[test_session_compact_reread] PASS ({len(tests)}/{len(tests)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
