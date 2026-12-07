#!/usr/bin/env python3
"""compact 直後の状況注入（A1 改訂）の Hook 契約を検査する。

対象: session-compact-reread.sh（postToolUse / postToolUseFailure / stop）と
session-compact-observer.sh の pending-reread マーカー書き込み。

イベントの形（fixture）は kit-reference-app の PoC（2026-12-04、tmp/poc-a1/events.jsonl）で
実測したキー構成だけを抜き出して固定している。秘匿値・ユーザーの入力文・メールアドレス等は含めない。
"""
from __future__ import annotations

import calendar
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


def plan_required_sections() -> list[str]:
    """manifest の framework.plan_required_sections（骨格の見出しの SoT）を読む。"""
    text = MANIFEST.read_text(encoding="utf-8")
    block = text.split("  plan_required_sections:\n", 1)[1].split("  design_dimensions:", 1)[0]
    return re.findall(r'^    - "(.+)"$', block, flags=re.MULTILINE)


EACH_SECTIONS = re.compile(
    r"\{\{#each framework\.plan_required_sections\}\}\n(.*?)\{\{/each\}\}\n", flags=re.DOTALL
)


def render(template: Path) -> str:
    text = template.read_text(encoding="utf-8")
    sections = plan_required_sections()
    text = EACH_SECTIONS.sub(
        lambda m: "".join(m.group(1).replace("{{this}}", section) for section in sections), text
    )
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

    def write_tracker(self, text: str) -> None:
        self.tracker.write_text(text, encoding="utf-8")

    def write_progress(self, rows: list) -> None:
        """progress.jsonl を書く。str の行はそのまま（壊れた行の再現用）、dict は JSON にする。"""
        path = self.session_dir / f"{SID}.progress.jsonl"
        path.write_text(
            "".join((r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)) + "\n" for r in rows),
            encoding="utf-8",
        )

    def read_marker(self, path: Path) -> dict:
        return json.loads(path.read_text(encoding="utf-8"))

    def all_rows(self) -> list[dict]:
        path = self.session_dir / "compact-reread-outcomes.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]

    def outcomes(self) -> list[dict]:
        """読み直しの確認結果（verified / unverified）の行だけ。差し込みの記録は deliveries() で読む。"""
        return [row for row in self.all_rows() if not row["outcome"].startswith("delivered")]

    def deliveries(self) -> list[dict]:
        """差し込みの記録（delivered / delivered_fallback）の行だけ。"""
        return [row for row in self.all_rows() if row["outcome"].startswith("delivered")]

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


def test_failed_tracker_read_does_not_verify() -> None:
    """失敗した Read（postToolUseFailure）は内容を読めていないので verified にしない。stop で再差し込みを予約する。"""
    with tempfile.TemporaryDirectory(prefix="reread-failed-read-") as tmp:
        env = Env(tmp)
        env.write_marker(env.inflight)
        failed_read = tool_event(
            FIXTURE_POST_TOOL_USE_FAILURE_PARENT, tool_input={"file_path": str(env.tracker)}
        )
        assert_equal(env.hook(failed_read), {}, "failed tracker read")
        assert env.inflight.is_file(), "a failed Read must keep the inflight marker"
        assert_equal(env.outcomes(), [], "no outcome is recorded for a failed Read")
        # ターンの終わり: 1 回だけ再差し込みを予約する（unverified は記録しない）
        env.hook(FIXTURE_STOP)
        assert not env.inflight.exists()
        assert_equal(env.read_marker(env.pending)["retry"], True, "retry is reserved after a failed Read")
        assert_equal(env.outcomes(), [], "no outcome while a retry is reserved")
        # 次ターンで tracker の Read に成功すれば verified（retried: true）
        env.hook(FIXTURE_POST_TOOL_USE_PARENT)
        env.hook(read_event(str(env.tracker)))
        assert_equal(
            [(r["outcome"], r["retried"]) for r in env.outcomes()], [("verified", True)], "verified after retry"
        )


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
        # compact を警告の契機にしない: pending-handoff は書かない。観測ログは従来どおり記録する
        assert not (env.session_dir / f"{SID}.pending-handoff").exists(), "observer must not write pending-handoff"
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
        assert not (env.session_dir / f"{SID}.pending-handoff").exists(), "pending-handoff is never written"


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
        # 既存の観測は従来どおり記録される（pending-handoff は書かない）
        assert (env.session_dir / "compact-events.jsonl").is_file()
        assert not (env.session_dir / f"{SID}.pending-handoff").exists()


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
    # stop には compact-reread だけを登録する（evaluator は廃止）
    assert_equal([entry["command"] for entry in hooks["stop"]], [command], "stop registers only compact-reread")
    nudge = ".cursor/hooks/session-tracker-nudge.sh"
    assert_equal(
        [entry["command"] for entry in hooks["postToolUse"]],
        [command, nudge],
        "postToolUse registers compact-reread then tracker-nudge",
    )
    assert all(entry["timeout"] == 5 for entry in hooks["postToolUse"]), "postToolUse timeouts"
    assert "session-budget-evaluator" not in HOOKS_JSON_TEMPLATE.read_text(encoding="utf-8")
    assert not (TEMPLATE_DIR / "hooks" / "session-budget-evaluator.sh.template").exists(), "evaluator template is removed"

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


# ---------------------------------------------------------------------------
# 本文注入（A1 改訂）
# ---------------------------------------------------------------------------
UPDATED_AT = "2026-12-05T03:00:00Z"
UPDATED_EPOCH = calendar.timegm(time.strptime(UPDATED_AT, "%Y-%m-%dT%H:%M:%SZ"))
WORK_MARKER = "STATUS_WORK_MARKER"
AFTER_MARKER = "AFTER_STATUS_SECTION_MARKER"


def status_tracker(*, updated_at: str | None = UPDATED_AT, extra: str = "") -> str:
    updated = f"updated_at: {updated_at}\n" if updated_at else ""
    return (
        "# 追跡ドキュメント\n\n"
        "## 現在の状況\n"
        f"{updated}"
        "### 現在地と次の一手\n"
        f"- 最中の作業: {WORK_MARKER}\n"
        "### 有効な判断\n"
        "- [D-1] 2026-12-05T02:50Z 採用: 注入方式（根拠: 実測）\n"
        f"{extra}"
        "\n## 目的と完了条件\n"
        f"{AFTER_MARKER}\n\n"
        "## 判断履歴\n"
        "- なし\n"
    )


def prog(kind: str, summary: str, at: str) -> dict:
    return {"at": at, "session_id": SID, "kind": kind, "bytes": len(summary.encode()), "summary": summary, "extra": {}}


def context_bytes(result: dict) -> int:
    return len(result["additional_context"].encode("utf-8"))


def test_restore_injects_status_block_and_stops_at_next_section() -> None:
    with tempfile.TemporaryDirectory(prefix="restore-block-") as tmp:
        env = Env(tmp)
        env.write_tracker(status_tracker())
        env.write_marker(env.pending, compacted_at=UPDATED_EPOCH + 60)
        result = env.hook(FIXTURE_POST_TOOL_USE_PARENT)
        assert injected(result), result
        context = result["additional_context"]
        assert "[CONTEXT_RESTORE]" in context and "[CONTEXT_REREAD]" not in context
        assert WORK_MARKER in context and "[D-1]" in context, "the status block must be injected"
        assert AFTER_MARKER not in context, "extraction must stop at the next '## ' heading"
        assert "鮮度: compact 直前の状況" in context
        assert str(env.tracker) in context, "the tracker path must be listed as a reference"
        # 本文を差し込んだ場合は Read の確認を待たない
        assert not env.pending.exists() and not env.inflight.exists()
        assert_equal(env.outcomes(), [], "no verification rows for a restore")
        rows = env.deliveries()
        assert_equal(len(rows), 1, "delivery rows")
        row = rows[0]
        assert_equal((row["outcome"], row["reason"], row["retried"]), ("delivered", "status_block", False), "row")
        assert row["block_bytes"] > 0 and row["exchanges"] == 0 and row["truncated"] is False
        assert_equal(row["stale_minutes"], 1, "stale_minutes")
        assert row["injected_at"].endswith("Z") and row["observed_at"].endswith("Z")
        assert_equal(row["campaign_id"], CAMPAIGN, "campaign_id")
        # 2 回目以降は差し込まない。tracker を Read しても記録は増えず、stop は何もしない
        assert_equal(env.hook(FIXTURE_POST_TOOL_USE_PARENT), {}, "second call")
        assert_equal(env.hook(read_event(str(env.tracker))), {}, "tracker read after a restore")
        assert_equal(env.hook(FIXTURE_STOP), {}, "stop output")
        assert not env.pending.exists() and not env.inflight.exists(), "stop must not reserve a retry"
        assert_equal(len(env.all_rows()), 1, "no rows beyond the delivery")


def test_restore_truncates_oversized_block() -> None:
    with tempfile.TemporaryDirectory(prefix="restore-truncate-") as tmp:
        env = Env(tmp)
        big = "".join(f"- 発見 {i}: " + ("あ" * 60) + "\n" for i in range(80))
        env.write_tracker(status_tracker(extra=big))
        env.write_marker(env.pending, compacted_at=UPDATED_EPOCH)
        result = env.hook(FIXTURE_POST_TOOL_USE_PARENT)
        context = result["additional_context"]
        assert "切り詰めた" in context, "the truncation must be stated"
        assert AFTER_MARKER not in context
        row = env.deliveries()[0]
        assert_equal(row["truncated"], True, "truncated")
        assert 0 < row["block_bytes"] <= 4096, row["block_bytes"]
        assert context_bytes(result) <= 8192, "the whole injection must stay within 8 KB"


def test_restore_freshness_line_and_stale_minutes() -> None:
    cases = (
        # (tracker の updated_at, compacted_at, 期待する文言, 期待する stale_minutes)
        (None, UPDATED_EPOCH, "更新時刻（updated_at）が無い", None),
        (UPDATED_AT, UPDATED_EPOCH + 5 * 60, "compact 直前の状況", 5),
        (UPDATED_AT, UPDATED_EPOCH + 120 * 60, "compact の 120 分前の状況", 120),
        (UPDATED_AT, UPDATED_EPOCH - 30, "compact 直前の状況", 0),
        ("not-a-time", UPDATED_EPOCH, "更新時刻（updated_at）が無い", None),
    )
    for updated_at, compacted_at, expected, stale in cases:
        with tempfile.TemporaryDirectory(prefix="restore-fresh-") as tmp:
            env = Env(tmp)
            env.write_tracker(status_tracker(updated_at=updated_at))
            env.write_marker(env.pending, compacted_at=compacted_at)
            context = env.hook(FIXTURE_POST_TOOL_USE_PARENT)["additional_context"]
            assert expected in context, f"{updated_at!r}/{compacted_at}: {context}"
            if stale is not None and stale > 5:
                assert "それ以降の内容は要約を優先せよ" in context
            assert_equal(env.deliveries()[0]["stale_minutes"], stale, f"stale_minutes for {updated_at!r}")


def test_restore_freshness_caps_future_updated_at_at_write_time() -> None:
    """updated_at が tracker の書込み時刻より後なら、書込み時刻で鮮度を判定する。"""
    with tempfile.TemporaryDirectory(prefix="restore-fresh-future-") as tmp:
        env = Env(tmp)
        env.write_tracker(status_tracker())
        written = UPDATED_EPOCH - 40 * 60
        os.utime(env.tracker, (written, written))
        env.write_marker(env.pending, compacted_at=written + 30 * 60)
        context = env.hook(FIXTURE_POST_TOOL_USE_PARENT)["additional_context"]
        assert "compact の 30 分前の状況" in context, context
        assert "実際の書込み時刻より後のため、書込み時刻で判定" in context, context
        assert "compact 直前の状況" not in context, "a future updated_at must not look fresh"
        assert_equal(env.deliveries()[0]["stale_minutes"], 30, "stale_minutes from the write time")
        assert "date -u +%Y-%m-%dT%H:%M:%SZ" in context, "the restore context tells how to write updated_at"
    with tempfile.TemporaryDirectory(prefix="restore-fresh-past-") as tmp:
        env = Env(tmp)
        env.write_tracker(status_tracker())
        env.write_marker(env.pending, compacted_at=UPDATED_EPOCH + 5 * 60)
        context = env.hook(FIXTURE_POST_TOOL_USE_PARENT)["additional_context"]
        assert "compact 直前の状況" in context
        assert "書込み時刻で判定" not in context, "a past updated_at is used as written"


def test_restore_exchanges_from_progress_log() -> None:
    with tempfile.TemporaryDirectory(prefix="restore-exchanges-") as tmp:
        env = Env(tmp)
        env.write_tracker(status_tracker())
        rows: list = []
        for i in range(1, 8):
            rows.append(prog("prompt", f"PROMPT_{i}", f"2026-12-05T02:{i:02d}:00Z"))
            rows.append(prog("thought", f"THOUGHT_{i}", f"2026-12-05T02:{i:02d}:10Z"))
            rows.append(prog("shell", f"SHELL_{i}", f"2026-12-05T02:{i:02d}:20Z"))
            if i <= 5:
                rows.append(prog("response", f"RESPONSE_{i}", f"2026-12-05T02:{i:02d}:30Z"))
        # 思考の二重記録（同じ at・kind・本文）と、並行追記で壊れた行（途中に置く）
        rows.insert(4, prog("prompt", "PROMPT_2", "2026-12-05T02:02:00Z"))
        rows.insert(10, '{"at":"2026-12-05T02:99:00Z","kind":"thought","summary":"途中で切れた行')
        env.write_progress(rows)
        env.write_marker(env.pending, compacted_at=UPDATED_EPOCH)
        context = env.hook(FIXTURE_POST_TOOL_USE_PARENT)["additional_context"]
        assert "直近のやり取り" in context and "進行中のターンの応答は含まない" in context
        for kept in ("PROMPT_3", "PROMPT_4", "PROMPT_5", "PROMPT_6", "PROMPT_7", "RESPONSE_3", "RESPONSE_4", "RESPONSE_5"):
            assert kept in context, f"{kept} must be injected"
        for dropped in ("PROMPT_1", "PROMPT_2", "RESPONSE_1", "RESPONSE_2", "THOUGHT_", "SHELL_", "途中で切れた"):
            assert dropped not in context, f"{dropped} must not be injected"
        # 壊れた行より後ろの行も読める（PROMPT_7 は壊れた行の後ろにある）
        order = [context.index(name) for name in ("PROMPT_3", "RESPONSE_3", "PROMPT_4", "PROMPT_7")]
        assert order == sorted(order), "entries must be chronological"
        assert_equal(env.deliveries()[0]["exchanges"], 8, "exchanges count")


def test_restore_exchanges_respect_byte_limits() -> None:
    with tempfile.TemporaryDirectory(prefix="restore-limits-") as tmp:
        env = Env(tmp)
        env.write_tracker(status_tracker())
        rows: list = []
        for i in range(1, 6):
            rows.append(prog("prompt", f"P{i}_" + ("い" * 300), f"2026-12-05T02:{i:02d}:00Z"))
        for i in range(1, 4):
            rows.append(prog("response", f"R{i}_" + ("う" * 300), f"2026-12-05T02:{i:02d}:30Z"))
        env.write_progress(rows)
        env.write_marker(env.pending, compacted_at=UPDATED_EPOCH)
        result = env.hook(FIXTURE_POST_TOOL_USE_PARENT)
        context = result["additional_context"]
        section = context.split("## 直近のやり取り", 1)[1].split("\n\n参照", 1)[0]
        entries = [line for line in section.splitlines() if line.startswith("- ")]
        assert entries, "exchanges must be injected"
        assert all(len(line.encode()) <= 400 + 80 for line in entries), "each entry is capped at 400 bytes of summary"
        assert all(line.endswith("…") for line in entries), "truncated entries must be marked"
        assert sum(len(line.encode()) + 1 for line in entries) <= 3072, "exchanges are capped at 3 KB"
        assert len(entries) < 8, "older entries are dropped when the budget is exceeded"
        assert context_bytes(result) <= 8192
        # 新しい件を優先して残す
        assert "P5_" in context and "R3_" in context and "P1_" not in context


def test_restore_exchanges_scale_with_long_progress_log() -> None:
    """数千件の progress.jsonl でもフックの timeout（5 秒）に収まる（重複排除が O(n²) にならない）。"""
    with tempfile.TemporaryDirectory(prefix="restore-scale-") as tmp:
        env = Env(tmp)
        env.write_tracker(status_tracker())
        rows: list = []
        for i in range(1, 2501):
            at = f"2026-12-05T{i // 3600:02d}:{(i // 60) % 60:02d}:{i % 60:02d}Z"
            rows.append(prog("prompt", f"PROMPT_{i}", at))
            rows.append(prog("response", f"RESPONSE_{i}", at))
        rows.append(prog("prompt", "PROMPT_2500", "2026-12-05T00:41:40Z"))  # 二重記録
        env.write_progress(rows)
        env.write_marker(env.pending, compacted_at=UPDATED_EPOCH)
        started = time.monotonic()
        context = env.hook(FIXTURE_POST_TOOL_USE_PARENT)["additional_context"]
        elapsed = time.monotonic() - started
        assert elapsed < 4.0, f"5001 件の progress.jsonl の処理に {elapsed:.1f} 秒かかった（hook の timeout は 5 秒）"
        assert context.count("PROMPT_2500") == 1, "二重記録は 1 件にまとめる"
        for kept in ("PROMPT_2496", "PROMPT_2500", "RESPONSE_2498", "RESPONSE_2500"):
            assert kept in context, f"{kept} must be injected"
        for dropped in ("PROMPT_2495", "RESPONSE_2497"):
            assert dropped not in context, f"{dropped} must not be injected"


def test_restore_without_progress_log_still_injects() -> None:
    with tempfile.TemporaryDirectory(prefix="restore-no-progress-") as tmp:
        env = Env(tmp)
        env.write_tracker(status_tracker())
        env.write_marker(env.pending, compacted_at=UPDATED_EPOCH)
        context = env.hook(FIXTURE_POST_TOOL_USE_PARENT)["additional_context"]
        assert WORK_MARKER in context and "## 直近のやり取り" not in context
        assert_equal(env.deliveries()[0]["exchanges"], 0, "exchanges")
        # 壊れた行だけのログでも失敗しない
        env.write_progress(["{broken", "also broken}"])
        env.write_marker(env.pending, compacted_at=UPDATED_EPOCH)
        assert injected(env.hook(FIXTURE_POST_TOOL_USE_PARENT)), "broken log must not break the injection"


def test_old_format_and_placeholder_trackers_fall_back_to_read() -> None:
    placeholder = (
        "# 追跡ドキュメント（自動生成骨格）\n\n"
        "## 現在の状況\n"
        "updated_at: <!-- TODO: AI が記入（UTC。例: 2026-12-05T03:00:00Z） -->\n"
        "### 現在地と次の一手\n<!-- TODO: AI が記入 -->\n"
        "### 有効な判断\n<!-- TODO: AI が記入 -->\n\n"
        "## 目的と完了条件\n<!-- TODO: AI が記入 -->\n"
    )
    for label, text in (("old format", "# tracker\n\n## 目的と完了条件\nx\n"), ("placeholder", placeholder)):
        with tempfile.TemporaryDirectory(prefix="restore-fallback-") as tmp:
            env = Env(tmp)
            env.write_tracker(text)
            env.write_progress([prog("prompt", "PROMPT_FALLBACK", "2026-12-05T02:01:00Z")])
            env.write_marker(env.pending, compacted_at=UPDATED_EPOCH)
            context = env.hook(FIXTURE_POST_TOOL_USE_PARENT)["additional_context"]
            assert "[CONTEXT_REREAD]" in context and str(env.tracker) in context, label
            assert "[CONTEXT_RESTORE]" not in context, label
            assert "PROMPT_FALLBACK" in context, f"{label}: exchanges are attached to the fallback"
            assert env.inflight.is_file(), f"{label}: the fallback keeps the inflight marker"
            row = env.deliveries()[0]
            assert_equal((row["outcome"], row["block_bytes"]), ("delivered_fallback", 0), label)
            assert_equal(row["reason"], "no_status_block", label)
            # 後退時だけ Read の照合が動く
            env.hook(read_event(str(env.tracker)))
            assert not env.inflight.exists(), f"{label}: Read must verify"
            assert_equal([r["outcome"] for r in env.outcomes()], ["verified"], label)


def test_retry_only_applies_to_fallback() -> None:
    with tempfile.TemporaryDirectory(prefix="restore-retry-") as tmp:
        env = Env(tmp)
        env.write_tracker("# tracker\n")
        env.write_marker(env.pending, compacted_at=UPDATED_EPOCH)
        assert injected(env.hook(FIXTURE_POST_TOOL_USE_PARENT))
        assert_equal(env.hook(FIXTURE_STOP), {}, "stop output")
        assert env.pending.is_file(), "the fallback reserves a retry"
        # 再差し込みの時点で tracker が新形式になっていれば、本文を差し込み、後退経路は終わる
        env.write_tracker(status_tracker())
        result = env.hook(FIXTURE_POST_TOOL_USE_PARENT)
        assert "[CONTEXT_RESTORE]" in result["additional_context"]
        assert "前回の指示では tracker が読まれていない" in result["additional_context"]
        assert not env.inflight.exists() and not env.pending.exists()
        assert_equal([(r["outcome"], r["retried"]) for r in env.deliveries()], [("delivered_fallback", False), ("delivered", True)], "rows")


def test_restore_replaces_inflight_from_earlier_fallback() -> None:
    with tempfile.TemporaryDirectory(prefix="restore-supersede-") as tmp:
        env = Env(tmp)
        env.write_tracker(status_tracker())
        env.write_marker(env.inflight, retry=False, compacted_at=UPDATED_EPOCH - 600)
        env.write_marker(env.pending, retry=False, compacted_at=UPDATED_EPOCH)
        assert injected(env.hook(FIXTURE_POST_TOOL_USE_PARENT))
        assert not env.inflight.exists(), "a restore must not leave an inflight marker"
        assert_equal(
            [(r["outcome"], r["reason"]) for r in env.outcomes()], [("unverified", "superseded")], "replaced inflight"
        )


def test_tracker_unreadable_injects_exchanges_only() -> None:
    with tempfile.TemporaryDirectory(prefix="restore-no-tracker-") as tmp:
        env = Env(tmp)
        missing = str(env.tracking_dir / "tracker-missing.md")
        # 直近のやり取りがあれば、それだけを渡す（Read の指示はしない）
        env.write_progress([prog("prompt", "PROMPT_ONLY", "2026-12-05T02:01:00Z")])
        env.write_marker(env.pending, compacted_at=UPDATED_EPOCH, tracker=missing)
        context = env.hook(FIXTURE_POST_TOOL_USE_PARENT)["additional_context"]
        assert "PROMPT_ONLY" in context and "読めない" in context and "[CONTEXT_REREAD]" not in context
        assert not env.inflight.exists() and not env.pending.exists()
        row = env.deliveries()[0]
        assert_equal((row["outcome"], row["reason"], row["exchanges"]), ("delivered_fallback", "tracker_unreadable", 1), "row")
        # 渡すものが無ければ何も差し込まない（マーカーは消費する）
        env.write_progress([])
        env.write_marker(env.pending, compacted_at=UPDATED_EPOCH, tracker=missing)
        assert_equal(env.hook(FIXTURE_POST_TOOL_USE_PARENT), {}, "nothing to inject")
        assert not env.pending.exists() and not env.inflight.exists()
        assert_equal(len(env.deliveries()), 1, "no delivery row when nothing was injected")


def test_parallel_restore_injects_once() -> None:
    for _ in range(3):
        with tempfile.TemporaryDirectory(prefix="restore-parallel-") as tmp:
            env = Env(tmp)
            env.write_tracker(status_tracker())
            env.write_progress([prog("prompt", "PROMPT_PARALLEL", "2026-12-05T02:01:00Z")])
            env.write_marker(env.pending, compacted_at=UPDATED_EPOCH)
            results = env.run_parallel([FIXTURE_POST_TOOL_USE_PARENT] * 6)
            assert_equal(sum(1 for r in results if injected(r)), 1, "parallel restore count")
            assert_equal(len(env.deliveries()), 1, "parallel restore rows")
            assert not env.pending.exists() and not env.inflight.exists()


# ---------------------------------------------------------------------------
# observer: 骨格と snapshot
# ---------------------------------------------------------------------------
def test_observer_skeleton_is_generated_from_manifest_sections() -> None:
    with tempfile.TemporaryDirectory(prefix="observer-skeleton-") as tmp:
        env = Env(tmp)
        env.tracker.unlink()
        run_observer(env, FIXTURE_PRE_COMPACT_PARENT)
        text = env.tracker.read_text(encoding="utf-8")
        headings = [line[3:] for line in text.splitlines() if line.startswith("## ")]
        assert_equal(headings, plan_required_sections(), "skeleton headings follow manifest order")
        assert headings[0] == "現在の状況" and headings[-1] == "判断履歴"
        assert "updated_at: <!-- TODO" in text, "the skeleton leaves updated_at for the AI"
        for sub in ("現在地と次の一手", "有効な判断", "ユーザーの回答と承認", "追加の制約", "作業中の発見"):
            assert f"### {sub}" in text, f"status sub-section {sub} is missing"
        # 生成直後の骨格は、プレースホルダだけの状況として後退経路に入る
        env.write_marker(env.pending, compacted_at=UPDATED_EPOCH)
        assert "[CONTEXT_REREAD]" in env.hook(FIXTURE_POST_TOOL_USE_PARENT)["additional_context"]


def test_observer_snapshot_carries_status_block_and_exchanges() -> None:
    with tempfile.TemporaryDirectory(prefix="observer-snapshot-") as tmp:
        env = Env(tmp)
        env.write_tracker(status_tracker())
        env.write_progress(
            [
                prog("prompt", "PROMPT_SNAPSHOT", "2026-12-05T02:01:00Z"),
                prog("thought", "THOUGHT_SNAPSHOT", "2026-12-05T02:01:10Z"),
                prog("response", "RESPONSE_SNAPSHOT", "2026-12-05T02:01:30Z"),
            ]
        )
        run_observer(env, FIXTURE_PRE_COMPACT_PARENT)
        snapshot = (env.session_dir / f"pre-compact-{SID}.md").read_text(encoding="utf-8")
        assert "## compact 情報" in snapshot and f"campaign_id: {CAMPAIGN}" in snapshot, "bind lines must stay"
        assert "## 現在の状況" in snapshot and WORK_MARKER in snapshot
        assert AFTER_MARKER not in snapshot, "only the status block is saved, not the whole tracker"
        assert "## 直近のやり取り" in snapshot
        assert "PROMPT_SNAPSHOT" in snapshot and "RESPONSE_SNAPSHOT" in snapshot
        assert "THOUGHT_SNAPSHOT" not in snapshot and "直近のターンログ" not in snapshot
        # 旧形式の tracker は、従来どおり先頭を入れる
        env.write_tracker("# tracker\n\n## 目的と完了条件\nOLD_FORMAT_BODY\n")
        run_observer(env, FIXTURE_PRE_COMPACT_PARENT)
        snapshot = (env.session_dir / f"pre-compact-{SID}.md").read_text(encoding="utf-8")
        assert "## 追跡ドキュメント" in snapshot and "OLD_FORMAT_BODY" in snapshot


def test_restore_lib_is_identical_in_reread_and_observer() -> None:
    pattern = re.compile(r"# >>> restore-lib.*?# <<< restore-lib <<<", flags=re.DOTALL)
    reread = pattern.search(REREAD_TEMPLATE.read_text(encoding="utf-8"))
    observer = pattern.search(OBSERVER_TEMPLATE.read_text(encoding="utf-8"))
    assert reread and observer, "both templates must carry the restore-lib block"
    assert_equal(reread.group(0), observer.group(0), "restore-lib must be identical in both templates")


def test_update_instruction_is_appended_and_survives_truncation() -> None:
    """注入文の末尾に更新指示が付く。合計上限での切り詰めの後に付けるため、消えない。"""
    instruction = "「## 現在の状況」が実際の作業内容と食い違っていれば更新し、updated_at を書き換えよ"
    with tempfile.TemporaryDirectory(prefix="restore-update-instruction-") as tmp:
        env = Env(tmp)
        env.write_tracker(status_tracker())
        env.write_marker(env.pending, compacted_at=UPDATED_EPOCH)
        context = env.hook(FIXTURE_POST_TOOL_USE_PARENT)["additional_context"]
        assert context.rstrip().endswith("updated_at を書き換えよ。"), "the update instruction must end the restore context"
        assert "確認したら、追跡ドキュメントの" in context
        assert_equal(context.count("updated_at を書き換えよ"), 1, "the update instruction appears once")
        del instruction
    # 上限いっぱいの本文（状況ブロック 4096 bytes + 直近のやり取り 3072 bytes + 参照）でも、指示は残り、合計は 8192 bytes 以内
    with tempfile.TemporaryDirectory(prefix="restore-update-instruction-big-") as tmp:
        env = Env(tmp)
        big = "".join(f"- 発見 {i}: " + ("あ" * 60) + "\n" for i in range(80))
        env.write_tracker(status_tracker(extra=big))
        env.artifacts_dir.mkdir(parents=True, exist_ok=True)
        for i in range(3):
            # 長い名前で参照部分を膨らませ、合計 8192 bytes を超えさせる（本文の切り詰めを起こす）
            (env.artifacts_dir / f"{'c' * 120}-{i}--step{i}.md").write_text("x\n", encoding="utf-8")
        rows = []
        for i in range(5):
            rows.append(prog("prompt", f"入力{i} " + ("い" * 140), f"2026-12-05T03:0{i}:00Z"))
        for i in range(3):
            rows.append(prog("response", f"応答{i} " + ("う" * 140), f"2026-12-05T03:1{i}:00Z"))
        env.write_progress(rows)
        env.write_marker(env.pending, compacted_at=UPDATED_EPOCH)
        result = env.hook(FIXTURE_POST_TOOL_USE_PARENT)
        context = result["additional_context"]
        assert 8000 < context_bytes(result) <= 8192, f"the body must have been clamped to the limit: {context_bytes(result)}"
        assert context.rstrip().endswith("updated_at を書き換えよ。"), "the update instruction must survive truncation"
        assert "要約と食い違う場合は、時刻が新しい方を正とする" in context, "the priority rule must survive truncation"
    # 後退（旧形式の tracker）にも、「現在の状況」の節を追加する指示が付く
    with tempfile.TemporaryDirectory(prefix="restore-update-instruction-fallback-") as tmp:
        env = Env(tmp)
        env.write_tracker("# tracker\n## 目的と完了条件\n旧形式\n")
        env.write_marker(env.pending, compacted_at=UPDATED_EPOCH)
        context = env.hook(FIXTURE_POST_TOOL_USE_PARENT)["additional_context"]
        assert "[CONTEXT_REREAD]" in context
        assert "「## 現在の状況」の節が無ければ追加し" in context and "updated_at を書き換えよ" in context
    # tracker が読めない経路（直近のやり取りだけ）には付けない
    with tempfile.TemporaryDirectory(prefix="restore-update-instruction-unreadable-") as tmp:
        env = Env(tmp)
        env.write_progress([prog("prompt", "入力", "2026-12-05T03:00:00Z")])
        env.write_marker(env.pending, compacted_at=UPDATED_EPOCH, tracker=str(Path(tmp) / "missing-tracker.md"))
        context = env.hook(FIXTURE_POST_TOOL_USE_PARENT)["additional_context"]
        assert "updated_at を書き換えよ" not in context, "the exchanges-only path carries no update instruction"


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
        test_failed_tracker_read_does_not_verify,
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
        test_restore_injects_status_block_and_stops_at_next_section,
        test_restore_truncates_oversized_block,
        test_restore_freshness_line_and_stale_minutes,
        test_restore_freshness_caps_future_updated_at_at_write_time,
        test_restore_exchanges_from_progress_log,
        test_restore_exchanges_respect_byte_limits,
        test_restore_exchanges_scale_with_long_progress_log,
        test_restore_without_progress_log_still_injects,
        test_old_format_and_placeholder_trackers_fall_back_to_read,
        test_retry_only_applies_to_fallback,
        test_restore_replaces_inflight_from_earlier_fallback,
        test_tracker_unreadable_injects_exchanges_only,
        test_parallel_restore_injects_once,
        test_observer_skeleton_is_generated_from_manifest_sections,
        test_observer_snapshot_carries_status_block_and_exchanges,
        test_update_instruction_is_appended_and_survives_truncation,
        test_restore_lib_is_identical_in_reread_and_observer,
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
