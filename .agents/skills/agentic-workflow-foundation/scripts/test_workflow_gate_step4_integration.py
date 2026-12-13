#!/usr/bin/env python3
"""workflow-gate.sh step4 の完了チェック統合テスト。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, Optional, Tuple


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent.parent.parent
sys.path.insert(0, str(ROOT / ".agents" / "skills" / "agentic-workflow-engine" / "scripts"))
from genlib import load_manifest, render  # noqa: E402


FOUNDATION = ROOT / ".agents" / "skills" / "agentic-workflow-foundation"
REAL_GATE_DIR = ROOT / ".agents" / "skills" / "session-handover" / "scripts"
FIXTURES = HERE.parent / "fixtures" / "artifacts"
DOMAIN_WRITE_SCOPE_SCRIPTS = ("gate-domain-write-scope.py", "domain_doc_scope.py")
IMPL_BASE_COMMIT = "a1b2c3d4e5f6"


def _git(repo: Path, *args: str) -> str:
    env = dict(os.environ)
    env.update(
        GIT_AUTHOR_NAME="test",
        GIT_AUTHOR_EMAIL="test@example.invalid",
        GIT_COMMITTER_NAME="test",
        GIT_COMMITTER_EMAIL="test@example.invalid",
    )
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    return result.stdout.strip()


def _write_quality_gate_config(tmp: Path, *, gen_defined: bool = True) -> Path:
    """quality-gate の実行時設定を置く。段の実行は stub が担うため、argv は実行されない。"""
    config = tmp / "quality-gate.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    lines = ["quality_gate:", '  work_tree: "."']
    stages = ("gen", "build", "lint", "test") if gen_defined else ("build", "lint", "test")
    for stage in stages:
        lines.extend([f"  {stage}:", '    - "true"'])
    config.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return config


def _stage_gate(tmp: Path, profile: str = "foundation", *, gen_defined: bool = True) -> Tuple[Path, Path]:
    gate_dir = tmp / ".agents" / "skills" / "session-handover" / "scripts"
    gate_dir.mkdir(parents=True)
    for name in ("workflow-gate.sh", "gate-artifact.py", "gate-test.py", "gate-domain-write-scope.py"):
        shutil.copy2(REAL_GATE_DIR / name, gate_dir / name)
    manifest = load_manifest(str(FOUNDATION / "manifest.yaml"))
    manifest["project"]["quality_gate"]["profile"] = profile
    domain_scope_template = FOUNDATION / "templates/skills/session-handover/scripts/domain_doc_scope.py.template"
    (gate_dir / "domain_doc_scope.py").write_text(
        render(domain_scope_template.read_text(encoding="utf-8"), manifest),
        encoding="utf-8",
    )
    if profile == "application":
        # G-GEN は bin/_quality-gate-run.py と設定を実行時に読む
        (tmp / "bin").mkdir(exist_ok=True)
        shutil.copy2(ROOT / "bin" / "_quality-gate-run.py", tmp / "bin" / "_quality-gate-run.py")
        _write_quality_gate_config(tmp, gen_defined=gen_defined)
        # stub の呼び出しログと、domain scope gate の import で出る __pycache__ は作業ツリーの中に出る。
        # G-GEN の前後比較に混ざらないよう無視する。
        (tmp / ".gitignore").write_text("*.log\n__pycache__/\n", encoding="utf-8")
        _git(tmp, "init")
        (tmp / "src").mkdir()
        (tmp / "src/main.py").write_text("base\n", encoding="utf-8")
        _git(tmp, "add", ".")
        _git(tmp, "commit", "-m", "base")
        (tmp / ".test-base-commit").write_text(_git(tmp, "rev-parse", "HEAD"), encoding="utf-8")

    gate = gate_dir / "workflow-gate.sh"
    text = gate.read_text(encoding="utf-8")
    text = text.replace('PROFILE="foundation"', f'PROFILE="{profile}"')
    text = text.replace('PROFILE="application"', f'PROFILE="{profile}"')
    gate.write_text(text, encoding="utf-8")
    gate.chmod(0o755)

    real_gate_test = gate_dir / "gate-test-real.py"
    shutil.copy2(gate_dir / "gate-test.py", real_gate_test)
    gate_test_log = tmp / "gate-test.log"
    gate_test_args_log = tmp / "gate-test-args.log"
    gate_test = gate_dir / "gate-test.py"
    gate_test.write_text(
        "#!/usr/bin/env python3\n"
        "import subprocess\n"
        "import sys\n"
        "from pathlib import Path\n"
        f'Path({str(gate_test_log)!r}).open("a", encoding="utf-8").write("invoked\\n")\n'
        f'Path({str(gate_test_args_log)!r}).write_text("\\n".join(sys.argv[1:]), encoding="utf-8")\n'
        'raise SystemExit(subprocess.call([sys.executable, str(Path(__file__).with_name("gate-test-real.py")), *sys.argv[1:]]))\n',
        encoding="utf-8",
    )
    gate_test.chmod(0o755)
    return gate, gate_test_log


def _write_stubs(tmp: Path) -> Tuple[Path, Path]:
    bin_dir = tmp / "bin"
    bin_dir.mkdir(exist_ok=True)
    foundation_log = tmp / "foundation-gate.log"
    quality_log = tmp / "quality-gate.log"
    (bin_dir / "foundation-gate").write_text(
        f"""#!/usr/bin/env bash
echo "$@" >> "{foundation_log}"
exit "${{STUB_FOUNDATION_EXIT:-0}}"
""",
        encoding="utf-8",
    )
    # STUB_GEN_MUTATE が非空なら、gen が実行のたびに生成物の内容を変える（非冪等な gen）
    (bin_dir / "quality-gate").write_text(
        f"""#!/usr/bin/env bash
echo "$@" >> "{quality_log}"
case "${{1:-}}" in
  verify) exit "${{STUB_VERIFY_EXIT:-0}}" ;;
  gen)
    if [[ -n "${{STUB_GEN_MUTATE:-}}" ]]; then
      stub_root="$(cd "$(dirname "$0")/.." && pwd)"
      mkdir -p "$stub_root/generated"
      echo "$RANDOM$RANDOM$RANDOM" > "$stub_root/generated/artifact.txt"
    fi
    exit "${{STUB_GEN_EXIT:-0}}" ;;
  *) exit 0 ;;
esac
""",
        encoding="utf-8",
    )
    for path in (bin_dir / "foundation-gate", bin_dir / "quality-gate"):
        path.chmod(0o755)
    return foundation_log, quality_log


def _setup_report(
    tmp: Path,
    slug: str,
    completion: str = (
        "- [x] 実装完了\n"
        "- [x] テスト完了\n"
        "- [x] コードゲート通過\n"
    ),
) -> Path:
    reports = tmp / "docs" / "agent-tasks" / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    report = reports / f"{slug}.md"
    base_commit = IMPL_BASE_COMMIT
    base_commit_file = tmp / ".test-base-commit"
    if base_commit_file.is_file():
        base_commit = base_commit_file.read_text(encoding="utf-8").strip()
    report.write_text(
        f"## 10. 完了チェック\n{completion}"
        f"- implementation-base-commit: {base_commit}\n",
        encoding="utf-8",
    )

    artifacts = tmp / ".agents" / ".artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    for step in ("step3", "step4"):
        fixture = (FIXTURES / f"{step}-complete.md").read_text(encoding="utf-8")
        fixture = fixture.replace(IMPL_BASE_COMMIT, base_commit)
        (artifacts / f"{slug}--{step}.md").write_text(fixture, encoding="utf-8")
    return report


def _run(
    gate: Path,
    args: Tuple[str, ...],
    env: Optional[Dict[str, str]] = None,
    cwd: Optional[Path] = None,
) -> subprocess.CompletedProcess:
    process_env = dict(os.environ)
    if env:
        process_env.update(env)
    return subprocess.run(
        ["bash", str(gate), "step4", *args],
        capture_output=True,
        text=True,
        cwd=str(cwd or gate.parents[4]),
        env=process_env,
    )


def _render_application_gen_gate(tmp: Path) -> Path:
    manifest = load_manifest(str(ROOT / "manifest.yaml"))
    manifest["project"]["quality_gate"]["profile"] = "application"
    template = (
        FOUNDATION
        / "templates"
        / "skills"
        / "session-handover"
        / "scripts"
        / "workflow-gate.sh.template"
    )
    rendered = render(template.read_text(encoding="utf-8"), manifest)
    syntax = subprocess.run(
        ["bash", "-n"],
        input=rendered,
        text=True,
        capture_output=True,
        check=False,
    )
    assert syntax.returncode == 0, syntax.stderr
    assert "ggen_tree_hash" in rendered
    assert "gen_artifact_paths" not in rendered
    assert "GEN_PATHS" not in rendered
    gate = tmp / ".agents" / "skills" / "session-handover" / "scripts" / "workflow-gate.sh"
    gate.write_text(rendered, encoding="utf-8")
    gate.chmod(0o755)
    return gate


def _outside_cwd(tmp: Path) -> Path:
    outside = tmp / "outside-cwd"
    outside.mkdir()
    return outside


def test_foundation_success_runs_gate_test_once() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        gate, gate_test_log = _stage_gate(tmp)
        foundation_log, quality_log = _write_stubs(tmp)
        report = _setup_report(tmp, "foundation-success")
        result = _run(gate, (str(report),))
        assert result.returncode == 0, result.stdout + result.stderr
        assert foundation_log.read_text(encoding="utf-8").splitlines() == ["self"]
        assert not quality_log.exists()
        assert gate_test_log.read_text(encoding="utf-8").splitlines() == ["invoked"]


def test_application_success_runs_gate_test_once() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        gate, gate_test_log = _stage_gate(tmp, "application")
        foundation_log, quality_log = _write_stubs(tmp)
        report = _setup_report(tmp, "application-success")
        result = _run(gate, (str(report),))
        assert result.returncode == 0, result.stdout + result.stderr
        assert quality_log.read_text(encoding="utf-8").splitlines() == ["gen", "verify"]
        assert not foundation_log.exists()
        assert gate_test_log.read_text(encoding="utf-8").splitlines() == ["invoked"]


def test_application_profile_propagates_to_domain_scope_fixture() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        _stage_gate(tmp, "application")
        domain_scope = tmp / ".agents" / "skills" / "session-handover" / "scripts" / "domain_doc_scope.py"
        assert '"application" == "application"' in domain_scope.read_text(encoding="utf-8")


def test_envelope_failure_skips_code_and_completion_gates() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        gate, gate_test_log = _stage_gate(tmp)
        foundation_log, quality_log = _write_stubs(tmp)
        report = _setup_report(tmp, "missing-step3")
        (tmp / ".agents" / ".artifacts" / "missing-step3--step3.md").unlink()
        result = _run(gate, (str(report),))
        assert result.returncode == 1
        assert not foundation_log.exists()
        assert not quality_log.exists()
        assert not gate_test_log.exists()


def test_invalid_gate_results_skips_code_and_completion_gates() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        gate, gate_test_log = _stage_gate(tmp)
        foundation_log, quality_log = _write_stubs(tmp)
        report = _setup_report(tmp, "invalid-gate-results")
        step4 = tmp / ".agents" / ".artifacts" / "invalid-gate-results--step4.md"
        step4.write_text(
            step4.read_text(encoding="utf-8").replace("  gen: 0", "  gen: PASS"),
            encoding="utf-8",
        )
        result = _run(gate, (str(report),))
        assert result.returncode == 1
        assert "G-ARTIFACT-STEP4-GATES-001" in result.stdout + result.stderr
        assert not foundation_log.exists()
        assert not quality_log.exists()
        assert not gate_test_log.exists()


def test_code_gate_failure_propagates_and_skips_completion_gate() -> None:
    for exit_code in ("1", "2"):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            gate, gate_test_log = _stage_gate(tmp, "application")
            _write_stubs(tmp)
            report = _setup_report(tmp, f"code-failure-{exit_code}")
            result = _run(
                gate,
                (str(report),),
                {"STUB_VERIFY_EXIT": exit_code},
            )
            assert result.returncode == int(exit_code)
            assert not gate_test_log.exists()


def test_completion_failure_propagates() -> None:
    for completion, expected in (("- [ ] 実装完了\n", 1), ("- [x] 実装完了\n", 1)):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            gate, gate_test_log = _stage_gate(tmp)
            _write_stubs(tmp)
            report = _setup_report(tmp, "completion-failure", completion)
            result = _run(gate, (str(report),))
            assert result.returncode == expected, result.stdout + result.stderr
            assert gate_test_log.read_text(encoding="utf-8").splitlines() == ["invoked"]


def test_equal_human_format_is_accepted_and_forwarded() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        gate, _ = _stage_gate(tmp)
        _write_stubs(tmp)
        report = _setup_report(tmp, "equal-human")
        result = _run(gate, (str(report), "--format=human"))
        assert result.returncode == 0, result.stdout + result.stderr
        assert (tmp / "gate-test-args.log").read_text(encoding="utf-8").splitlines() == [
            str(report.resolve()),
            "--format",
            "human",
        ]


def test_space_human_format_is_accepted_and_forwarded() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        gate, _ = _stage_gate(tmp)
        _write_stubs(tmp)
        report = _setup_report(tmp, "space-human")
        result = _run(gate, (str(report), "--format", "human"))
        assert result.returncode == 0, result.stdout + result.stderr
        assert (tmp / "gate-test-args.log").read_text(encoding="utf-8").splitlines() == [
            str(report.resolve()),
            "--format",
            "human",
        ]


def test_unknown_profile_is_fatal_without_completion_gate() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        gate, gate_test_log = _stage_gate(tmp, "unknown-profile")
        _write_stubs(tmp)
        report = _setup_report(tmp, "unknown-profile")
        result = _run(gate, (str(report),))
        assert result.returncode == 2
        assert not gate_test_log.exists()
        assert "unknown project.quality_gate.profile" in result.stderr


def test_invalid_format_is_rejected_before_code_gate() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        gate, gate_test_log = _stage_gate(tmp)
        foundation_log, quality_log = _write_stubs(tmp)
        report = _setup_report(tmp, "invalid-format")
        result = _run(gate, (str(report), "--format", "yaml"))
        assert result.returncode == 2
        assert not foundation_log.exists()
        assert not quality_log.exists()
        assert not gate_test_log.exists()
        assert "human または json" in result.stdout


def test_explicit_and_single_auto_report_resolution() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        gate, _ = _stage_gate(tmp)
        _write_stubs(tmp)
        report = _setup_report(tmp, "resolution")
        explicit = _run(gate, (str(report),))
        assert explicit.returncode == 0

        (tmp / "bin" / "foundation-gate").write_text(
            (tmp / "bin" / "foundation-gate").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        auto = _run(gate, tuple())
        assert auto.returncode == 0, auto.stdout + auto.stderr


def test_multiple_auto_reports_are_fatal() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        gate, _ = _stage_gate(tmp)
        _write_stubs(tmp)
        _setup_report(tmp, "report-a")
        _setup_report(tmp, "report-b")
        result = _run(gate, tuple())
        assert result.returncode == 2


def test_json_mode_keeps_gate_result_on_stdout() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        gate, _ = _stage_gate(tmp)
        _write_stubs(tmp)
        report = _setup_report(tmp, "json-result")
        result = _run(gate, (str(report), "--format=json"))
        assert result.returncode == 0, result.stdout + result.stderr
        payload = json.loads(result.stdout)
        assert payload["gate"] == "gate-test"
        assert payload["report_path"] == str(report.resolve())
        assert payload["exit_code"] == 0
        assert (tmp / "gate-test-args.log").read_text(encoding="utf-8").splitlines() == [
            str(report.resolve()),
            "--format",
            "json",
        ]
        assert "workflow gate" in result.stderr


def test_space_json_format_is_accepted_and_forwarded() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        gate, _ = _stage_gate(tmp)
        _write_stubs(tmp)
        report = _setup_report(tmp, "space-json")
        result = _run(gate, (str(report), "--format", "json"))
        assert result.returncode == 0, result.stdout + result.stderr
        payload = json.loads(result.stdout)
        assert payload["report_path"] == str(report.resolve())
        assert (tmp / "gate-test-args.log").read_text(encoding="utf-8").splitlines() == [
            str(report.resolve()),
            "--format",
            "json",
        ]
        assert "workflow gate" in result.stderr


def _repo_state(tmp: Path) -> Tuple[str, bytes, str]:
    """G-GEN の前後比較が、リポジトリの index・object・作業ツリーを変えないことの確認用。"""
    index = tmp / ".git" / "index"
    return (
        _git(tmp, "status", "--porcelain=v1", "--untracked-files=all"),
        index.read_bytes() if index.is_file() else b"",
        _git(tmp, "count-objects", "-v"),
    )


def test_g_gen_idempotence_from_outside_cwd() -> None:
    """G-GEN は gen の前後で作業ツリーが変わらないことを検査する。"""
    cases = (
        # name, expected exit, gen を変化させるか, gen を定義するか, git の add を失敗させるか
        ("idempotent", 0, False, True, False),
        ("mutating", 1, True, True, False),
        ("gen-undefined", 2, False, False, False),
        ("git-fail", 2, False, True, True),
    )
    for name, expected, mutate, gen_defined, fail_git in cases:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            gate, gate_test_log = _stage_gate(tmp, "application", gen_defined=gen_defined)
            _write_stubs(tmp)
            gate = _render_application_gen_gate(tmp)
            report = _setup_report(tmp, f"g-gen-{name}")
            env = {"STUB_GEN_MUTATE": "1"} if mutate else {}
            if fail_git:
                fake_bin = tmp / "fake-bin"
                fake_bin.mkdir()
                real_git = shutil.which("git")
                assert real_git
                (fake_bin / "git").write_text(
                    "#!/usr/bin/env bash\n"
                    'if [[ "$1" == "add" ]]; then\n'
                    "  exit 9\n"
                    "fi\n"
                    f"exec {real_git} \"$@\"\n",
                    encoding="utf-8",
                )
                (fake_bin / "git").chmod(0o755)
                env["PATH"] = f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"
            before = _repo_state(tmp)
            result = _run(gate, (str(report),), env or None, _outside_cwd(tmp))
            output = result.stdout + result.stderr
            assert result.returncode == expected, f"{name}: {output}"
            quality_calls = (tmp / "quality-gate.log").read_text(encoding="utf-8").splitlines() \
                if (tmp / "quality-gate.log").exists() else []
            if name == "idempotent":
                assert "PASS: G-GEN" in output, output
                assert quality_calls == ["gen", "verify"], quality_calls
                assert gate_test_log.read_text(encoding="utf-8").splitlines() == ["invoked"]
                # 前後比較はリポジトリの index・object・作業ツリーを変更しない
                assert _repo_state(tmp) == before, "G-GEN の比較がリポジトリの状態を変えました"
            elif name == "gen-undefined":
                # 4段は一律必須。gen が未定義なら SKIP せず設定不備（exit 2）で止まり、verify も gate-test も実行しない
                assert "gen の argv が未定義" in output, output
                assert "SKIP" not in output, output
                assert quality_calls == [], quality_calls
                assert not gate_test_log.exists()
            elif name == "mutating":
                assert "作業ツリーが変化しました" in output, output
                assert "generated/artifact.txt" in output, output
                assert quality_calls == ["gen"], quality_calls
                assert not gate_test_log.exists()
            else:
                assert "gen 前の作業ツリーを記録できません" in output, output
                assert quality_calls == [], quality_calls
                assert not gate_test_log.exists()


def test_g_gen_detects_change_of_tracked_ignored_artifact() -> None:
    """追跡済みの生成物が .gitignore に一致していても、gen による変化を検出する。

    空の一時 index に git add -A するだけだと、ignore に一致する追跡済みファイルは
    未追跡扱いで除外され、gen が内容を変えても前後の tree が一致して誤って PASS する。
    """
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        _, gate_test_log = _stage_gate(tmp, "application")
        _write_stubs(tmp)
        gate = _render_application_gen_gate(tmp)
        # gen の生成物（generated/artifact.txt）を、.gitignore に一致させたうえで追跡済みにする
        artifact = tmp / "generated" / "artifact.txt"
        artifact.parent.mkdir()
        artifact.write_text("committed\n", encoding="utf-8")
        with (tmp / ".gitignore").open("a", encoding="utf-8") as handle:
            handle.write("generated/\n")
        _git(tmp, "add", ".gitignore")
        _git(tmp, "add", "-f", "generated/artifact.txt")
        _git(tmp, "commit", "-m", "tracked but ignored artifact")
        report = _setup_report(tmp, "g-gen-tracked-ignored")
        result = _run(gate, (str(report),), {"STUB_GEN_MUTATE": "1"}, _outside_cwd(tmp))
        output = result.stdout + result.stderr
        assert result.returncode == 1, output
        assert "作業ツリーが変化しました" in output, output
        assert "generated/artifact.txt" in output, output
        assert not gate_test_log.exists()


def test_g_gen_fatal_when_quality_gate_config_missing() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        gate, gate_test_log = _stage_gate(tmp, "application")
        _write_stubs(tmp)
        (tmp / "quality-gate.yaml").unlink()
        report = _setup_report(tmp, "g-gen-no-config")
        result = _run(gate, (str(report),), None, _outside_cwd(tmp))
        output = result.stdout + result.stderr
        assert result.returncode == 2, output
        assert "quality-gate の設定を読めません" in output, output
        assert not gate_test_log.exists()


def test_json_argument_failure_keeps_stdout_empty() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        gate, gate_test_log = _stage_gate(tmp)
        foundation_log, quality_log = _write_stubs(tmp)
        report = _setup_report(tmp, "json-argument-failure")
        result = _run(gate, (str(report), "--format=json", "--format=yaml"))
        assert result.returncode == 2
        assert result.stdout == ""
        assert "FATAL:" in result.stderr
        assert not foundation_log.exists()
        assert not quality_log.exists()
        assert not gate_test_log.exists()


def main() -> int:
    if not (REAL_GATE_DIR / "workflow-gate.sh").exists():
        print("SKIP: generated workflow-gate.sh not found (pre-generate)")
        return 0

    tests = [
        test_foundation_success_runs_gate_test_once,
        test_application_success_runs_gate_test_once,
        test_application_profile_propagates_to_domain_scope_fixture,
        test_envelope_failure_skips_code_and_completion_gates,
        test_invalid_gate_results_skips_code_and_completion_gates,
        test_code_gate_failure_propagates_and_skips_completion_gate,
        test_completion_failure_propagates,
        test_equal_human_format_is_accepted_and_forwarded,
        test_space_human_format_is_accepted_and_forwarded,
        test_unknown_profile_is_fatal_without_completion_gate,
        test_invalid_format_is_rejected_before_code_gate,
        test_explicit_and_single_auto_report_resolution,
        test_multiple_auto_reports_are_fatal,
        test_json_mode_keeps_gate_result_on_stdout,
        test_space_json_format_is_accepted_and_forwarded,
        test_g_gen_idempotence_from_outside_cwd,
        test_g_gen_detects_change_of_tracked_ignored_artifact,
        test_g_gen_fatal_when_quality_gate_config_missing,
        test_json_argument_failure_keeps_stdout_empty,
    ]
    passed = failed = 0
    for test in tests:
        try:
            test()
            passed += 1
        except AssertionError as exc:
            print(f"  FAIL: {test.__name__}: {exc}", file=os.sys.stderr)
            failed += 1
    print(f"[test_workflow_gate_step4_integration] {passed}/{passed + failed} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
