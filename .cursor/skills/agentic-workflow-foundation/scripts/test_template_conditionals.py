#!/usr/bin/env python3
"""foundation / github_pr / AGENTS 任意ブロックの生成条件回帰。"""
from __future__ import annotations

import copy
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _contract_markers as cm  # noqa: E402
SKILL_DIR = HERE.parent
ROOT = SKILL_DIR.parents[2]
ENGINE_SCRIPTS = ROOT / ".cursor" / "skills" / "agentic-workflow-engine" / "scripts"
if str(ENGINE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(ENGINE_SCRIPTS))

import genlib  # noqa: E402
import run_resolved_engine  # noqa: E402


def _manifest() -> dict:
    return genlib.load_manifest(str(SKILL_DIR / "manifest.yaml"))


def _conditionals(template: Path, manifest: dict) -> str:
    return genlib._process_ifs(
        template.read_text(encoding="utf-8"),
        manifest,
    )


def test_foundation_false_removes_self_validation_references() -> None:
    manifest = _manifest()
    manifest["foundation"]["enabled"] = False
    quality_gate = _conditionals(
        SKILL_DIR / "templates" / "docs" / "QUALITY_GATE.md.template",
        manifest,
    )
    # foundation 無効時は、基盤固有の「対象外」注記ブロックごと消える（契約マーカーで検査）
    enabled_manifest = _manifest()
    enabled_manifest["foundation"]["enabled"] = True
    enabled_quality_gate = _conditionals(
        SKILL_DIR / "templates" / "docs" / "QUALITY_GATE.md.template",
        enabled_manifest,
    )
    cm.require(
        enabled_quality_gate,
        "quality-gate-foundation-out-of-scope-note",
        label="foundation 有効",
    )
    cm.require_absent(
        quality_gate,
        "quality-gate-foundation-out-of-scope-note",
        reference=enabled_quality_gate,
        label="foundation 無効",
    )
    assert "§4" not in quality_gate

    deep_thinking = _conditionals(
        SKILL_DIR / "templates" / "skills" / "deep-thinking" / "SKILL.md.template",
        manifest,
    )
    assert "QUALITY_GATE.md §4.1" not in deep_thinking


def test_github_pr_false_removes_wrapper_guidance() -> None:
    manifest = _manifest()
    manifest["github_pr"]["enabled"] = False
    guard = _conditionals(
        SKILL_DIR / "templates" / "hooks" / "guard-git-write.sh.template",
        manifest,
    )
    quality_gate = _conditionals(
        SKILL_DIR / "templates" / "docs" / "QUALITY_GATE.md.template",
        manifest,
    )
    for rendered in (guard, quality_gate):
        assert "github-pr-create-safe" not in rendered
        assert "gh pr create --base" not in rendered


def _github_pr_output(manifest: dict, path: str) -> dict:
    matches = [out for out in manifest["outputs"] if out.get("path") == path]
    assert len(matches) == 1, path
    return copy.deepcopy(matches[0])


def test_github_pr_wrapper_mode_switches_skill_branches() -> None:
    skill_template = SKILL_DIR / "templates" / "skills" / "agent-github-pr" / "SKILL.md.template"
    seed = _manifest()
    # seed 既定は wrapper（init.yaml で github_pr を書かない場合に使われる）
    assert seed["github_pr"]["wrapper_mode"] is True

    prompt_manifest = copy.deepcopy(seed)
    prompt_manifest["github_pr"]["wrapper_mode"] = False
    wrapper = _render(skill_template, seed)
    prompt = _render(skill_template, prompt_manifest)

    for label, rendered in (("wrapper", wrapper), ("prompt", prompt)):
        assert "{{" not in rendered and "}}" not in rendered, label
        assert rendered.startswith("---\nname: agent-github-pr\n"), label
        assert "## 前提条件" in rendered, label
        # 両モード共通の Step 1〜3
        for step in ("### Step 1:", "### Step 2:", "### Step 3:", "### Step 4:"):
            assert step in rendered, f"{label}: {step}"

    # wrapper モード: 従来どおり wrapper 経由（fail-closed 前提・mktemp・wrapper 実行を維持）
    assert 'test -x bin/github-pr-create-safe || { echo "GitHub wrapper not found" >&2; exit 1; }' in wrapper
    assert "bin/github-pr-create-safe {base}" in wrapper
    assert 'mktemp "${TMPDIR:-/tmp}/pr-title.XXXXXX"' in wrapper
    assert "references/pr-commands.md" in wrapper
    assert "pr-prompt.md" not in wrapper

    # prompt モード: wrapper / gh / push を使わず、pr-prompt.md を展開して出力する
    assert "pr-prompt.md" in prompt
    assert "test -f .cursor/skills/agent-github-pr/pr-prompt.md" in prompt
    assert "git push -u origin {head}" in prompt
    for forbidden in (
        "github-pr-create-safe",
        "GitHub wrapper not found",
        "mktemp",
        "TITLE_FILE",
        "references/pr-commands.md",
    ):
        assert forbidden not in prompt, forbidden
    assert "### Step 4: 依頼文の出力" in prompt
    assert "### Step 4: PR 作成" not in prompt


def test_github_pr_required_sections_follow_wrapper_mode() -> None:
    skill_template = SKILL_DIR / "templates" / "skills" / "agent-github-pr" / "SKILL.md.template"
    seed = _manifest()
    for wrapper_mode in (True, False):
        manifest = copy.deepcopy(seed)
        manifest["github_pr"]["wrapper_mode"] = wrapper_mode
        out = _github_pr_output(manifest, ".cursor/skills/agent-github-pr/SKILL.md")
        run_resolved_engine._resolve_required_sections(manifest, out)
        resolved = out["required_sections"]
        assert ("github-pr-create-safe" in resolved) is wrapper_mode
        # audit は部分文字列で検査する。どちらのモードでも、解決後の必須文字列は生成物に含まれる
        rendered = _render(skill_template, manifest)
        for section in resolved:
            assert section in rendered, f"wrapper_mode={wrapper_mode}: {section}"


def test_github_pr_prompt_seed_is_freely_editable_and_renders() -> None:
    manifest = _manifest()
    out = _github_pr_output(manifest, ".cursor/skills/agent-github-pr/pr-prompt.md")
    assert out["mode"] == "seed"
    assert out["feature"] == "github_pr"
    # ユーザーが自由に編集する前提のため、audit に必須文字列を持たせない
    assert not out.get("required_sections")

    template = SKILL_DIR / "templates" / "skills" / "agent-github-pr" / "pr-prompt.md.template"
    rendered = _render(template, manifest)
    assert "{{" not in rendered and "}}" not in rendered
    for placeholder in ("{base}", "{head}", "{title}", "{body}"):
        assert placeholder in rendered
    assert rendered.count("<!-- prompt:begin -->") == 1
    assert rendered.count("<!-- prompt:end -->") == 1

    # wrapper_mode に関わらず、github_pr が有効な間は生成対象（モード切替後も雛形が存在する）
    for wrapper_mode in (True, False):
        variant = copy.deepcopy(manifest)
        variant["github_pr"]["wrapper_mode"] = wrapper_mode
        paths = {o["path"] for o in run_resolved_engine._filter_outputs_by_features(variant)["outputs"]}
        assert ".cursor/skills/agent-github-pr/pr-prompt.md" in paths
    disabled = copy.deepcopy(manifest)
    disabled["github_pr"]["enabled"] = False
    paths = {o["path"] for o in run_resolved_engine._filter_outputs_by_features(disabled)["outputs"]}
    assert ".cursor/skills/agent-github-pr/pr-prompt.md" not in paths


def test_agents_optional_sections_are_empty_or_rendered_as_configured() -> None:
    manifest = _manifest()
    empty = _conditionals(
        SKILL_DIR / "templates" / "AGENTS.md.template",
        manifest,
    )
    for heading in (
        "## Architecture",
        "### 主要ディレクトリ",
        "## Domain Knowledge",
        "## Working with This Codebase",
        "### ユーザーとの協働",
        "### Code Patterns",
        "### Critical Files",
    ):
        assert heading not in empty

    configured = copy.deepcopy(manifest)
    configured["project"]["agents_optional"] = {
        "architecture": "構成本文",
        "architecture_dirs": "主要ディレクトリ本文",
        "domain_knowledge": "ドメイン知識本文",
        "working_with_codebase": "作業規約本文",
        "collaboration": "協働本文",
        "code_patterns": "パターン本文",
        "critical_files": "重要ファイル本文",
    }
    rendered = genlib.render(
        (SKILL_DIR / "templates" / "AGENTS.md.template").read_text(encoding="utf-8"),
        configured,
    )
    for text in configured["project"]["agents_optional"].values():
        assert text in rendered
    assert "## Architecture" in rendered
    assert "### 主要ディレクトリ" in rendered
    assert "## Domain Knowledge" in rendered
    assert "## Working with This Codebase" in rendered
    assert "### ユーザーとの協働" in rendered
    assert "### Code Patterns" in rendered
    assert "### Critical Files" in rendered
    assert "NECPF" not in rendered

    partial_cases = (
        ("architecture_dirs", "主要ディレクトリ本文", "## Architecture", "### 主要ディレクトリ"),
        ("collaboration", "協働本文", "## Working with This Codebase", "### ユーザーとの協働"),
        ("code_patterns", "パターン本文", "## Working with This Codebase", "### Code Patterns"),
        ("critical_files", "重要ファイル本文", "## Working with This Codebase", "### Critical Files"),
    )
    for field, text, parent_heading, child_heading in partial_cases:
        partial = copy.deepcopy(manifest)
        partial["project"]["agents_optional"] = {
            key: "" for key in configured["project"]["agents_optional"]
        }
        partial["project"]["agents_optional"][field] = text
        partial_rendered = genlib.render(
            (SKILL_DIR / "templates" / "AGENTS.md.template").read_text(encoding="utf-8"),
            partial,
        )
        assert text in partial_rendered, field
        assert partial_rendered.count(parent_heading) == 1, field
        assert partial_rendered.count(child_heading) == 1, field


def test_agents_and_claude_fixed_boundaries_render_from_seed_and_resolved_manifest() -> None:
    seed = _manifest()
    resolved = run_resolved_engine.resolved_manifest(
        str(SKILL_DIR / "manifest.yaml"),
        str(ROOT / "manifest.yaml"),
    )
    agents_template = SKILL_DIR / "templates" / "AGENTS.md.template"
    claude_template = SKILL_DIR / "templates" / "CLAUDE.md.template"
    official_fixed_line = (
        "**公式固定ファイル名**（大文字維持）: "
        "`AGENTS.md` `CLAUDE.md` `CLAUDE.local.md` `MEMORY.md`"
    )
    speculation = "仕様の推測（ドキュメント不明時は質問）"
    fixed_never_line = f"- **Never**: {speculation}"

    for label, manifest in (("seed", seed), ("resolved", resolved)):
        assert speculation not in manifest["project"]["boundaries"]["never_extra"], label
        agents = _render(agents_template, manifest)
        claude = _render(claude_template, manifest)
        official_lines = [
            line for line in agents.splitlines()
            if line.startswith("**公式固定ファイル名**")
        ]
        assert official_lines == [official_fixed_line], label
        assert not official_lines[0].endswith(" "), label
        assert agents.count(speculation) == 1, label
        assert claude.count(fixed_never_line) == 1, label

        first_extra_line = (
            f"- **Never**: {manifest['project']['boundaries']['never_extra'][0]}"
        )
        assert claude.index(fixed_never_line) < claude.index(first_extra_line), label


def _render(template: Path, manifest: dict) -> str:
    return genlib.render(template.read_text(encoding="utf-8"), manifest)


def _completion_items(manifest: dict) -> list[str]:
    return [
        "実装完了",
        "テスト完了",
        "コードゲート通過",
        "PRレビュー検証完了",
        (
            "maintenance-docs/ 起票判定"
            if manifest["agent_workflow"]["maintenance_docs"]["enabled"]
            else "docs への仕様反映"
        ),
        "ADR 起票判定",
    ]


def _report(manifest: dict, completed: int = 6, *, outside: bool = False, duplicate: bool = False) -> str:
    lines = [f"- [x] {item}" for item in _completion_items(manifest)[:completed]]
    if outside:
        return "\n".join(lines + ["", "## 10. 完了チェック", ""]) + "\n"
    body = "\n".join(["## 10. 完了チェック", *lines, ""])
    return body + ("\n## 完了チェック\n" if duplicate else "")


def _run_session_start(
    manifest: dict,
    reports: dict[str, str] | None = None,
    *,
    archive_exit: int = 0,
    ages: dict[str, int] | None = None,
    tracker_age: int | None = None,
) -> subprocess.CompletedProcess[str]:
    script_text = _render(
        SKILL_DIR / "templates" / "skills" / "session-handover" / "scripts" / "session-start-gate.sh.template",
        manifest,
    )
    with tempfile.TemporaryDirectory(prefix="session-start-template-") as td:
        tmp = Path(td)
        project = tmp / "project"
        scripts = tmp / "scripts"
        cwd = tmp / "different-cwd"
        project.mkdir()
        scripts.mkdir()
        cwd.mkdir()
        script = scripts / "session-start-gate.sh"
        script.write_text(script_text, encoding="utf-8")
        script.chmod(0o700)
        record = tmp / "archive-argument.txt"
        stub_name = (
            "workflow-gate.sh"
            if manifest["agent_workflow"]["gate_scripts"]
            else "archive-gate.sh"
        )
        (scripts / stub_name).write_text(
            "#!/usr/bin/env bash\n"
            "set -u\n"
            "if [[ $# -gt 0 && \"$1\" == \"archive\" ]]; then shift; fi\n"
            "printf '%s' \"${1:-}\" > \"$ARCHIVE_RECORD\"\n"
            "exit \"$ARCHIVE_EXIT\"\n",
            encoding="utf-8",
        )
        (scripts / stub_name).chmod(0o700)

        if reports is not None:
            reports_dir = project / "docs" / "agent-tasks" / "reports"
            reports_dir.mkdir(parents=True)
            for name, content in reports.items():
                report = reports_dir / name
                report.parent.mkdir(parents=True, exist_ok=True)
                report.write_text(content, encoding="utf-8")
                if ages and name in ages:
                    old = time.time() - ages[name] * 3600
                    os.utime(report, (old, old))
        if tracker_age is not None:
            tracker = project / ".cursor" / ".tracking" / "tracker-campaign.md"
            tracker.parent.mkdir(parents=True)
            tracker.write_text("# tracker\n", encoding="utf-8")
            old = time.time() - tracker_age * 3600
            os.utime(tracker, (old, old))

        env = dict(os.environ)
        env.update(
            {
                "CURSOR_PROJECT_DIR": str(project),
                "ARCHIVE_EXIT": str(archive_exit),
                "ARCHIVE_RECORD": str(record),
            }
        )
        result = subprocess.run(
            ["/bin/bash", str(script)],
            cwd=cwd,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        result.archive_argument = record.read_text(encoding="utf-8") if record.exists() else ""  # type: ignore[attr-defined]
        return result


def test_session_start_report_conditionals_and_runtime_contract() -> None:
    manifest = _manifest()
    enabled = copy.deepcopy(manifest)
    disabled = copy.deepcopy(manifest)
    disabled["agent_workflow"]["enabled"] = False

    start_template = SKILL_DIR / "templates" / "skills" / "session-handover" / "scripts" / "session-start-gate.sh.template"
    quality_template = SKILL_DIR / "templates" / "docs" / "QUALITY_GATE.md.template"
    agents_template = SKILL_DIR / "templates" / "AGENTS.md.template"
    index_template = SKILL_DIR / "templates" / "docs" / "agent-tasks" / "agent-workflow.md.template"
    archive_template = SKILL_DIR / "templates" / "skills" / "session-handover" / "scripts" / "archive-gate.sh.template"
    report_template = SKILL_DIR / "templates" / "docs" / "agent-tasks" / "agent-workflow" / "02-report-creation.md.template"

    enabled_start = _render(start_template, enabled)
    disabled_start = _render(start_template, disabled)
    assert "G-SESSION-STALE-001" in enabled_start and "G-SESSION-STALE-001" in disabled_start
    for code in ("G-SESSION-ARCH-001", "G-SESSION-ARCH-002", "G-SESSION-REPORT-001"):
        assert code in enabled_start
        assert code not in disabled_start
    assert "git log -1" not in enabled_start
    assert 'find "$REPORTS_DIR" -maxdepth 1 -type f -name \'*.md\' ! -name \'*-review.md\'' in enabled_start
    assert '"$SCRIPT_DIR/workflow-gate.sh" archive "$report"' in enabled_start

    for maintenance_enabled in (True, False):
        for gate_scripts in (True, False):
            variant = copy.deepcopy(enabled)
            variant["agent_workflow"]["maintenance_docs"]["enabled"] = maintenance_enabled
            variant["agent_workflow"]["gate_scripts"] = gate_scripts
            rendered_start = _render(start_template, variant)
            rendered_archive = _render(archive_template, variant)
            rendered_report = _render(report_template, variant)
            for item in _completion_items(variant):
                assert item in rendered_start
                assert item in rendered_archive
                assert item in rendered_report
            command = "workflow-gate.sh" if gate_scripts else "archive-gate.sh"
            assert command in rendered_start

    enabled_quality = _render(quality_template, enabled)
    disabled_quality = _render(quality_template, disabled)
    enabled_agents = _render(agents_template, enabled)
    disabled_agents = _render(agents_template, disabled)
    enabled_index = _render(index_template, enabled)
    assert "G-SESSION-ARCH-001" in enabled_quality
    assert "workflow-gate.sh archive <report>" in enabled_quality
    assert "G-SESSION-ARCH-001" not in disabled_quality
    archivable = "session-start-checks-archivable-reports"
    cm.require(enabled_agents, archivable, label="AGENTS.md (agent_workflow 有効)")
    cm.require_absent(
        disabled_agents, archivable, reference=enabled_agents, label="AGENTS.md (agent_workflow 無効)"
    )
    cm.require(enabled_index, archivable, label="agent-workflow.md (agent_workflow 有効)")

    missing = _run_session_start(enabled, None)
    assert missing.returncode == 2 and "reports ディレクトリ" in missing.stdout
    empty = _run_session_start(enabled, {})
    assert empty.returncode == 0 and "G-SESSION-ARCH-001" in empty.stdout
    disabled_runtime = _run_session_start(disabled, None)
    assert disabled_runtime.returncode == 0
    assert "G-SESSION-ARCH-" not in disabled_runtime.stdout

    complete = _report(enabled)
    arch_fail = _run_session_start(enabled, {"TICKET-1-complete.md": complete})
    assert arch_fail.returncode == 1
    assert "G-SESSION-ARCH-001" in arch_fail.stdout
    assert "git -C" in arch_fail.stdout
    assert " mv -- " in arch_fail.stdout
    assert "docs/agent-tasks/reports/TICKET-1-complete.md" in arch_fail.stdout
    assert "docs/agent-tasks/reports/archives/" in arch_fail.stdout
    assert "git mv " not in arch_fail.stdout
    assert arch_fail.archive_argument.endswith("TICKET-1-complete.md")  # type: ignore[attr-defined]

    five_of_six = _run_session_start(enabled, {"TICKET-1-incomplete.md": _report(enabled, 5)})
    assert five_of_six.returncode == 0 and "G-SESSION-ARCH-" not in five_of_six.stdout
    outside = _run_session_start(enabled, {"TICKET-1-outside.md": _report(enabled, outside=True)})
    assert outside.returncode == 0 and "G-SESSION-ARCH-" not in outside.stdout
    wrong_number = "\n".join(
        ["## 9. 完了チェック", *[f"- [x] {item}" for item in _completion_items(enabled)], ""]
    )
    wrong_number_result = _run_session_start(
        enabled, {"TICKET-1-wrong-number.md": wrong_number}
    )
    assert wrong_number_result.returncode == 0
    assert "G-SESSION-ARCH-" not in wrong_number_result.stdout
    uppercase = _run_session_start(
        enabled,
        {"TICKET-1-uppercase.md": complete.replace("- [x]", "- [X]")},
    )
    assert uppercase.returncode == 0 and "G-SESSION-ARCH-" not in uppercase.stdout
    for name, marker in (("star", "*"), ("plus", "+")):
        alternate = _run_session_start(
            enabled,
            {f"TICKET-1-{name}.md": complete.replace("- [x]", f"{marker} [x]")},
        )
        assert alternate.returncode == 0
        assert "G-SESSION-ARCH-" not in alternate.stdout
        assert alternate.archive_argument == ""  # type: ignore[attr-defined]
    excluded = _run_session_start(
        enabled,
        {
            "TICKET-1-review.md": complete,
            "archives/TICKET-1-archived.md": complete,
        },
    )
    assert excluded.returncode == 0
    assert excluded.archive_argument == ""  # type: ignore[attr-defined]
    assert "[FAIL]" not in excluded.stdout and "[WARN]" not in excluded.stdout
    duplicate = _run_session_start(enabled, {"TICKET-1-duplicate.md": _report(enabled, duplicate=True)})
    assert duplicate.returncode == 2 and "複数" in duplicate.stdout

    arch_warn = _run_session_start(enabled, {"TICKET-1-warn.md": complete}, archive_exit=1)
    assert arch_warn.returncode == 0 and "G-SESSION-ARCH-002" in arch_warn.stdout
    arch_fatal = _run_session_start(enabled, {"TICKET-1-fatal.md": complete}, archive_exit=2)
    assert arch_fatal.returncode == 2 and "G-SESSION-ARCH-002" in arch_fatal.stdout

    stale_report = _run_session_start(
        enabled,
        {"TICKET-1-stale.md": _report(enabled, 0)},
        ages={"TICKET-1-stale.md": 24},
    )
    assert stale_report.returncode == 0 and "G-SESSION-REPORT-001" in stale_report.stdout
    fresh_report = _run_session_start(
        enabled,
        {"TICKET-1-fresh.md": _report(enabled, 0)},
        ages={"TICKET-1-fresh.md": 23},
    )
    assert fresh_report.returncode == 0 and "G-SESSION-REPORT-001" not in fresh_report.stdout
    stale_tracker = _run_session_start(enabled, {}, tracker_age=24)
    assert stale_tracker.returncode == 0 and "G-SESSION-STALE-001" in stale_tracker.stdout

    direct_archive = copy.deepcopy(enabled)
    direct_archive["agent_workflow"]["gate_scripts"] = False
    direct_result = _run_session_start(direct_archive, {"TICKET-1-direct.md": _report(direct_archive)})
    assert direct_result.returncode == 1
    assert direct_result.archive_argument.endswith("TICKET-1-direct.md")  # type: ignore[attr-defined]


def test_session_start_warns_when_cursorignore_excludes_kit_entries() -> None:
    script_text = _render(
        SKILL_DIR / "templates" / "skills" / "session-handover" / "scripts" / "session-start-gate.sh.template",
        _manifest(),
    )
    with tempfile.TemporaryDirectory(prefix="session-start-cursorignore-") as td:
        tmp = Path(td)
        project = tmp / "project"
        (project / "docs" / "agent-tasks" / "reports").mkdir(parents=True)
        (project / "bin").mkdir()
        (project / "bin" / "quality-gate").write_text("", encoding="utf-8")
        script = tmp / "session-start-gate.sh"
        script.write_text(script_text, encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        env = {**os.environ, "CURSOR_PROJECT_DIR": str(project)}

        def run() -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["/bin/bash", str(script)], cwd=tmp, env=env, text=True, capture_output=True, check=False
            )

        (project / ".cursorignore").write_text("bin/\n", encoding="utf-8")
        warned = run()
        assert warned.returncode == 0, warned.stdout + warned.stderr
        assert "[WARN]" in warned.stdout and "G-SESSION-CURSORIGNORE-001" in warned.stdout
        assert "bin/quality-gate" in warned.stdout

        (project / ".cursorignore").write_text("/bin/app\n", encoding="utf-8")
        passed = run()
        assert passed.returncode == 0
        assert "[PASS] kit の入口は .cursorignore で除外されていない (G-SESSION-CURSORIGNORE-001)" in passed.stdout

        assert "gate-artifact.py" in script_text
        nogit = tmp / "nogit"
        (nogit / "docs" / "agent-tasks" / "reports").mkdir(parents=True)
        (nogit / ".cursorignore").write_text("bin/\n", encoding="utf-8")
        failed = subprocess.run(
            ["/bin/bash", str(script)],
            cwd=tmp,
            env={**os.environ, "CURSOR_PROJECT_DIR": str(nogit)},
            text=True,
            capture_output=True,
            check=False,
        )
        assert failed.returncode == 0, failed.stdout + failed.stderr
        assert "評価できません" in failed.stdout
        assert "[PASS] kit の入口は .cursorignore で除外されていない" not in failed.stdout


def main() -> int:
    tests = (
        test_foundation_false_removes_self_validation_references,
        test_github_pr_false_removes_wrapper_guidance,
        test_github_pr_wrapper_mode_switches_skill_branches,
        test_github_pr_required_sections_follow_wrapper_mode,
        test_github_pr_prompt_seed_is_freely_editable_and_renders,
        test_agents_optional_sections_are_empty_or_rendered_as_configured,
        test_agents_and_claude_fixed_boundaries_render_from_seed_and_resolved_manifest,
        test_session_start_report_conditionals_and_runtime_contract,
        test_session_start_warns_when_cursorignore_excludes_kit_entries,
    )
    for test in tests:
        test()
    print("[test_template_conditionals] PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
