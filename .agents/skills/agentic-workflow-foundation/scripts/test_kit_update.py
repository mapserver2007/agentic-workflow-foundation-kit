#!/usr/bin/env python3
"""agentic-workflow-update の consumer / lock / preimage 契約を検査する。"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
UPDATER_DIR = ROOT / ".agents/skills/agentic-workflow-foundation/personal-skills/agentic-workflow-update"
UPDATE_SCRIPT = UPDATER_DIR / "scripts/kit_update.py"
RUNNER_SCRIPT = HERE / "run_resolved_engine.py"
FETCH_SCRIPT = UPDATER_DIR / "bin/kit-source-fetch-safe"
SKILL_FILE = UPDATER_DIR / "SKILL.md"
SKILL_README = UPDATER_DIR / "README.md"
README_FILE = ROOT / "README.md"


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"module を読み込めません: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


UPDATE = _load_module(UPDATE_SCRIPT, "test_kit_update_impl")
RUNNER = _load_module(RUNNER_SCRIPT, "test_kit_update_runner")


GATE_STUB = "#!/usr/bin/env bash\nexit 0\n"


def _write(root: Path, relative: str, content: str, mode: int | None = None) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    if mode is not None:
        path.chmod(mode)


def _manifest(outputs: list[tuple[str, str, str | None]]) -> str:
    lines = [
        "version: 1",
        "code_review:",
        "  enabled: true",
        "outputs:",
    ]
    for path, mode, feature in outputs:
        lines.extend(
            [
                f'  - path: "{path}"',
                f'    template: "{path}.template"',
                f"    mode: {mode}",
            ]
        )
        if feature:
            lines.append(f"    feature: {feature}")
    return "\n".join(lines) + "\n"


def _root_manifest(*, code_review: bool = False) -> str:
    return (
        "version: 1\n"
        "project:\n"
        "  quality_gate:\n"
        "    profile: application\n"
        "code_review:\n"
        f"  enabled: {'true' if code_review else 'false'}\n"
    )


def _seed_kit_clone(clone: Path) -> None:
    """clone に実物の foundation scripts / engine scripts / updater を複製する。"""
    for source in (FOUNDATION_SKILL / "scripts", ENGINE_SCRIPTS, UPDATER_SKILL):
        _copy_tree(ROOT / source, clone / source)


def _text(root: Path, relative: str | Path) -> str:
    return (root / relative).read_text(encoding="utf-8")


@contextmanager
def _fails(kind: type[Exception], message: str, *needles: str, exit_code: int | None = None):
    """body が kind を送出し、needles を含み、exit_code が一致することを検査する。"""
    try:
        yield
    except kind as exc:
        for needle in needles:
            assert needle in str(exc), f"{message}: {needle!r} not in {exc}"
        if exit_code is not None:
            assert exc.exit_code == exit_code, f"{message}: exit_code={exc.exit_code}"
    else:
        raise AssertionError(message)


def _contains(label: str, content: str, present: tuple[str, ...] = (), absent: tuple[str, ...] = ()) -> None:
    for needle in present:
        assert needle in content, f"{label}: {needle!r} がない"
    for needle in absent:
        assert needle not in content, f"{label}: {needle!r} が残っている"


def _fixture(
    *,
    outputs: list[tuple[str, str, str | None]] | None = None,
    candidate_updates: dict[str, str] | None = None,
    app_manifest: str | None = None,
) -> tuple[Path, Path, Path, tempfile.TemporaryDirectory[str]]:
    temp = tempfile.TemporaryDirectory(prefix="kit-update-test-")
    base = Path(temp.name)
    app = base / "app"
    clone = base / "clone"
    work = base / "work"
    outputs = outputs or [
        ("AGENTS.md", "render", None),
        ("docs/spec.md", "seed", None),
        (".gitignore", "marker", None),
    ]
    candidate_updates = candidate_updates or {
        "AGENTS.md": "generated-v2\n",
        ".gitignore": "# marker-v2\n",
        "docs/spec.md": "domain-owned\n",
    }

    (app / ".git").mkdir(parents=True)
    _write(app, "manifest.yaml", app_manifest or _root_manifest())
    _write(app, "AGENTS.md", "generated-v1\n")
    _write(app, ".gitignore", "# marker-v1\n")
    _write(app, "docs/spec.md", "domain-owned\n")
    _write(app, "docs/DECISIONS.md", "decision-owned\n")
    _write(app, "docs/GOTCHAS.md", "gotcha-owned\n")
    _write(app, "bin/quality-gate", GATE_STUB, 0o755)

    _write(clone, ".agents/skills/agentic-workflow-foundation/manifest.yaml", _manifest(outputs))
    _write(clone, ".agents/skills/agentic-workflow-foundation/scripts/run_resolved_engine.py", "")
    _seed_kit_clone(clone)
    subprocess.run(["git", "init", "-q"], cwd=clone, check=True)
    subprocess.run(["git", "config", "user.email", "kit-update-test@example.invalid"], cwd=clone, check=True)
    subprocess.run(["git", "config", "user.name", "kit-update-test"], cwd=clone, check=True)
    subprocess.run(["git", "add", "."], cwd=clone, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "fixture"], cwd=clone, check=True)

    _write(work, "manifest.yaml", app_manifest or _root_manifest())
    for relative, content in candidate_updates.items():
        _write(work, relative, content)
    return app, clone, work, temp


AGENTS_ONLY = {
    "outputs": [("AGENTS.md", "render", None)],
    "candidate_updates": {"AGENTS.md": "generated-v2\n"},
}


@contextmanager
def _sandbox(**kwargs):
    """`_fixture` を作り、(app, clone, work, base) を渡して必ず片付ける。"""
    app, clone, work, temp = _fixture(**kwargs)
    try:
        yield app, clone, work, Path(temp.name)
    finally:
        temp.cleanup()


@contextmanager
def _tmp(prefix: str):
    with tempfile.TemporaryDirectory(prefix=prefix) as name:
        yield Path(name)


def _revision(clone: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(clone), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def _worker_contract_fixture(base: Path) -> tuple[Path, Path]:
    """clone 側に worker test/fixture、work 側に生成済み gate を用意する。"""
    clone_skill = base / "clone" / FOUNDATION_SKILL
    clone_scripts = clone_skill / "scripts"
    clone_scripts.mkdir(parents=True)
    _copy_tree(ROOT / FOUNDATION_SKILL / "scripts", clone_scripts)
    shutil.copytree(ROOT / FOUNDATION_SKILL / "fixtures", clone_skill / "fixtures")

    work_root = base / "work"
    work_root.mkdir()
    step_templates = ROOT / FOUNDATION_SKILL / "templates/docs/agent-tasks/agent-workflow"
    step_docs = work_root / "docs/agent-tasks/agent-workflow"
    step_docs.mkdir(parents=True)
    for index, name in enumerate(
        ("investigation", "report-creation", "implementation", "testing"),
        start=1,
    ):
        source = step_templates / f"{index:02d}-{name}.md.template"
        (step_docs / f"{index:02d}-{name}.md").write_text(
            source.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    return clone_scripts, work_root


def _install_worker_gate(work_root: Path) -> Path:
    gate = work_root / ".agents/skills/session-handover/scripts/gate-artifact.py"
    gate.parent.mkdir(parents=True)
    template = ROOT / FOUNDATION_SKILL / "templates/skills/session-handover/scripts/gate-artifact.py.template"
    gate.write_text(
        template.read_text(encoding="utf-8").replace(
            "{{agent_workflow.artifact.envelope.parser_missing_exit}}",
            "2",
        ),
        encoding="utf-8",
    )
    return gate


def _plan(
    app: Path,
    clone: Path,
    work: Path,
    *,
    overlay: Path | None = None,
    retirement: str | None = None,
    kit_body_roots: tuple[Path, ...] = (),
) -> dict:
    """既定は kit 本体の同期を無効（空のルート）にする。

    fixture の clone は実物の foundation scripts / engine scripts / updater を持つだけで、
    kit 本体の全ルートを備えない。kit 本体を検査するテストだけが、ルートを明示する。
    """
    return UPDATE._build_plan(
        app,
        clone,
        work,
        overlay or app / "manifest.yaml",
        validate=False,
        kit_revision=_revision(clone),
        retirement=retirement,
        kit_body_roots=kit_body_roots,
    )


ENGINE_SCRIPTS = Path(".agents/skills/agentic-workflow-engine/scripts")
FOUNDATION_SKILL = Path(".agents/skills/agentic-workflow-foundation")
# host 個人スキルの正本。foundation の内側にあるが、対象アプリへはミラーしない。
PERSONAL_SKILLS = FOUNDATION_SKILL / "personal-skills"
UPDATER_SKILL = PERSONAL_SKILLS / "agentic-workflow-update"
LEGACY_UPDATER_SKILL = Path(".agents/skills/agentic-workflow-update")


def _copy_tree(source: Path, destination: Path) -> None:
    shutil.copytree(
        source,
        destination,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )


def _read_tree(root: Path) -> dict[str, bytes]:
    # personal-skills/ は対象アプリへミラーしない（kit 本体の比較に含めない）。
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
        and "__pycache__" not in path.parts
        and path.suffix != ".pyc"
        and path.relative_to(root).parts[:1] != (PERSONAL_SKILLS.name,)
    }


def test_public_fetch_contract() -> None:
    content = FETCH_SCRIPT.read_text(encoding="utf-8")
    assert 'https://github.com/mapserver2007/agentic-workflow-foundation-kit.git' in content
    assert "--kit-root" not in content
    assert "--app-root" not in content
    assert "init.yaml" not in content
    assert "_github-auth" not in content
    assert "credential.helper=" in content


def test_consumer_plan_and_apply_sync_kit_body_except_updater() -> None:
    with _sandbox() as (app, clone, work, _):
        roots = (FOUNDATION_SKILL, Path(".agents/skills/agentic-workflow-engine"))
        plan = _plan(app, clone, work, kit_body_roots=roots)
        paths = {item["path"] for item in plan["changes"]}
        assert "AGENTS.md" in paths
        assert ".gitignore" in paths
        assert "kit-update.lock.yaml" in paths
        kit_paths = {item["path"] for item in plan["changes"] if item["kind"] == "kit_body"}
        assert f"{FOUNDATION_SKILL}/scripts/run_resolved_engine.py" in kit_paths
        assert f"{ENGINE_SCRIPTS}/genlib.py" in kit_paths
        assert not any(path.startswith(str(UPDATER_SKILL)) for path in paths)
        assert plan["baseline"] == "adopt"
        assert plan["scope"] == "full"
        assert plan["post_apply_check"] is True
        assert plan["schema_version"] == 3
        assert not plan["blocking_issues"], plan
        UPDATE._validate_plan(plan, app, plan["plan_digest"])
        UPDATE._apply_plan(plan)
        assert _text(app, "AGENTS.md") == "generated-v2\n"
        assert (app / "kit-update.lock.yaml").is_file()
        assert _read_tree(app / FOUNDATION_SKILL) == _read_tree(clone / FOUNDATION_SKILL)
        assert _read_tree(app / ".agents/skills/agentic-workflow-engine") == _read_tree(
            clone / ".agents/skills/agentic-workflow-engine"
        )
        assert not (app / UPDATER_SKILL).exists()
        UPDATE._run_application_validation(app, clone, app / "manifest.yaml")


def test_empty_kit_body_roots_leave_kit_body_untouched() -> None:
    with _sandbox() as (app, clone, work, _):
        plan = _plan(app, clone, work)
        assert plan["kit_body_roots"] == []
        assert plan["post_apply_check"] is False
        assert not any(item["kind"] == "kit_body" for item in plan["changes"])
        UPDATE._apply_plan(plan)
        assert not (app / FOUNDATION_SKILL).exists()


def test_plan_creates_root_lock_when_agents_directory_is_absent() -> None:
    with _sandbox() as (app, clone, work, _):
        agents = work / ".agents"
        if agents.exists():
            shutil.rmtree(agents)
        assert not agents.exists()
        plan = _plan(app, clone, work)
        lock = "kit-update.lock.yaml"
        assert (work / lock).is_file()
        assert lock in {item["path"] for item in plan["changes"]}
        assert not plan["blocking_issues"], plan


def test_resolved_catalog_applies_overlay_features() -> None:
    outputs = [
        ("AGENTS.md", "render", None),
        ("optional.md", "render", "code_review"),
    ]
    with _sandbox(
        outputs=outputs,
        candidate_updates={"AGENTS.md": "generated-v2\n"},
        app_manifest=_root_manifest(code_review=False),
    ) as (app, clone, work, _):
        plan = _plan(app, clone, work)
        catalog_paths = {item["path"] for item in plan["catalog"]}
        assert "AGENTS.md" in catalog_paths
        assert "optional.md" not in catalog_paths


def test_split_mode_is_not_in_catalog_and_blueprint_is_denied() -> None:
    """mode: split は updater の catalog に含めない（seed と同じく読み飛ばす）。"""
    manifest = {
        "outputs": [
            {"path": "AGENTS.md", "mode": "render"},
            {"path": "docs/tech-stack/", "mode": "split"},
            {"path": "docs/architecture.md", "mode": "seed"},
            {"path": ".gitignore", "mode": "marker"},
        ]
    }
    catalog = UPDATE._catalog_from_manifest(manifest)
    assert {str(path) for path in catalog} == {"AGENTS.md", ".gitignore"}, catalog
    assert Path(".agents/docs/APP_DESIGN_BESTPRACTICE.md") in UPDATE.DENY_EXACT
    assert Path(".agents/docs/TECHNOLOGY_STACK_UNIFIED_DESIGN.md") not in UPDATE.DENY_EXACT


def test_initial_adopt_does_not_infer_orphans() -> None:
    with _sandbox() as (app, clone, work, _):
        _write(app, "legacy-project-owned.md", "keep\n")
        plan = _plan(app, clone, work)
        assert plan["baseline"] == "adopt"
        assert plan["orphan"] == []
        assert "KU-ORPHAN-001" not in plan["blocking_issues"]


def test_lock_catalog_detects_removed_managed_output() -> None:
    with _sandbox(**AGENTS_ONLY) as (app, clone, work, _):
        _write(app, "removed-managed.md", "old\n")
        _write(
            app,
            "kit-update.lock.yaml",
            "version: 1\n"
            f'kit_revision: "{_revision(clone)}"\n'
            "catalog:\n"
            '  - path: "removed-managed.md"\n'
            '    mode: "render"\n'
            f'    sha256: "{UPDATE._sha256(app / "removed-managed.md")}"\n',
        )
        plan = _plan(app, clone, work)
        assert plan["orphan"] == ["removed-managed.md"]
        assert plan["retirement"] is None
        assert "KU-ORPHAN-001" in plan["blocking_issues"]
        with _fails(UPDATE.UpdateError, "未指定の orphan が apply 検証を通過した", "KU-ORPHAN-001"):
            UPDATE._validate_plan(plan, app, plan["plan_digest"])
        assert (app / "removed-managed.md").is_file()
        assert _text(app, "docs/spec.md") == "domain-owned\n"


def _write_removed_lock(app: Path, clone: Path, relative: str = "removed-managed.md") -> None:
    _write(
        app,
        "kit-update.lock.yaml",
        "version: 1\n"
        f'kit_revision: "{_revision(clone)}"\n'
        "catalog:\n"
        f'  - path: "{relative}"\n'
        '    mode: "render"\n'
        f'    sha256: "{UPDATE._sha256(app / relative)}"\n',
    )


def _retire_check(retirement: str) -> None:
    """keep / delete 共通。差分は削除 change の有無・catalog 除外・旧ファイルの残存のみ。"""
    keep = retirement == "keep"
    with _sandbox(**AGENTS_ONLY) as (app, clone, work, _):
        _write(app, "removed-managed.md", "local-edit\n")
        _write(app, "app-owned.md", "owned\n")
        _write_removed_lock(app, clone)
        plan = _plan(app, clone, work, retirement=retirement)
        assert plan["retirement"] == retirement
        assert "KU-ORPHAN-001" not in plan["blocking_issues"]
        deleted = any(
            item["path"] == "removed-managed.md" and item.get("action") == "delete"
            for item in plan["changes"]
        )
        assert deleted is not keep, f"{retirement}: 削除 change の有無が不正 ({deleted})"
        if keep:
            assert not any(item["path"] == "removed-managed.md" for item in plan["catalog"])
        UPDATE._validate_plan(plan, app, plan["plan_digest"])
        UPDATE._apply_plan(plan)
        assert (app / "removed-managed.md").exists() is keep, retirement
        if keep:
            assert _text(app, "removed-managed.md") == "local-edit\n"
        assert _text(app, "app-owned.md") == "owned\n"
        assert _text(app, "docs/spec.md") == "domain-owned\n"


def test_retire_keep_leaves_file_and_drops_lock() -> None:
    _retire_check("keep")


def test_retire_delete_removes_only_former_managed_file() -> None:
    _retire_check("delete")


def test_retire_delete_renames_by_removing_old_path_only() -> None:
    with _sandbox(
        outputs=[("docs/new-guide.md", "render", None)],
        candidate_updates={"docs/new-guide.md": "same-bytes\n"},
    ) as (app, clone, work, _):
        _write(app, "docs/old-guide.md", "same-bytes\n")
        _write_removed_lock(app, clone, "docs/old-guide.md")
        plan = _plan(app, clone, work, retirement="delete")
        assert plan["rename_candidates"] == [
            {"old": "docs/old-guide.md", "new": "docs/new-guide.md"}
        ]
        UPDATE._apply_plan(plan)
        assert not (app / "docs/old-guide.md").exists()
        assert _text(app, "docs/new-guide.md") == "same-bytes\n"
        assert _text(app, "docs/spec.md") == "domain-owned\n"


def test_retire_without_targets_is_fatal() -> None:
    with _sandbox(**AGENTS_ONLY) as (app, clone, work, _):
        with _fails(UPDATE.FatalUpdateError, "解消対象がない retirement が受理された", "KU-ORPHAN-001"):
            _plan(app, clone, work, retirement="keep")


def test_split_index_paths_come_only_from_split_outputs() -> None:
    manifest = {
        "outputs": [
            {"path": "docs/tech-stack/", "mode": "split", "index_path": "docs/tech-stack.md"},
            {"path": "AGENTS.md", "mode": "render", "index_path": "ignored.md"},
            {"path": "docs/other/", "mode": "split"},
            "not-a-mapping",
        ]
    }
    assert UPDATE._split_index_paths(manifest) == {Path("docs/tech-stack.md")}
    assert UPDATE._split_index_paths({}) == set()


def test_render_to_split_transfer_is_not_orphan() -> None:
    """以前の kit では docs/tech-stack.md が render だった。split の索引へ所有が移っただけなので orphan にしない。"""
    # 対照: split の出力が無ければ、旧 lock にだけあるパスは従来どおり orphan（検知の経路が生きている）。
    with _sandbox(**AGENTS_ONLY) as (app, clone, work, base):
        _write(app, "docs/tech-stack.md", "old-render\n")
        _write_removed_lock(app, clone, "docs/tech-stack.md")
        plan = _plan(app, clone, work)
        assert plan["orphan"] == ["docs/tech-stack.md"], plan["orphan"]
        assert "KU-ORPHAN-001" in plan["blocking_issues"]
    # split の索引になったパスは、orphan にも削除にもしない。
    with _sandbox(**AGENTS_ONLY) as (app, clone, work, base):
        _write(app, "docs/tech-stack.md", "old-render\n")
        _write_removed_lock(app, clone, "docs/tech-stack.md")
        _write(clone, f"{FOUNDATION_SKILL}/manifest.yaml", _split_manifest(AGENTS_ONLY["outputs"]))
        plan = _plan(app, clone, work)
        assert plan["orphan"] == [], plan["orphan"]
        assert plan["rename_candidates"] == [], plan["rename_candidates"]
        assert "KU-ORPHAN-001" not in plan["blocking_issues"], plan["blocking_issues"]
        assert not any(item["path"] == "docs/tech-stack.md" for item in plan["changes"])
        assert not any(item["path"] == "docs/tech-stack.md" for item in plan["catalog"])
        UPDATE._validate_plan(plan, app, plan["plan_digest"])
        UPDATE._apply_plan(plan)
        assert _text(app, "docs/tech-stack.md") == "old-render\n"
        assert _text(app, "AGENTS.md") == "generated-v2\n"
        # 解消対象が無いので、retirement の指定は致命的エラー（delete でも新索引を消す変更は作らない）。
        with _fails(UPDATE.FatalUpdateError, "所有移管のパスに retirement=delete が受理された", "KU-ORPHAN-001"):
            _plan(app, clone, work, retirement="delete")


def _app_repo(base: Path) -> Path:
    app = base / "app"
    (app / ".git").mkdir(parents=True)
    return app


def _assert_stops_before_fetch(app: Path, message: str, *extra: str) -> None:
    """plan が fetch に到達せず exit 2 で止まることを検査する（呼び出し有無も確認）。"""
    called = False

    def fail_fetch(_clone: Path) -> dict:
        nonlocal called
        called = True
        raise AssertionError(message)

    with patch.object(UPDATE, "_fetch_kit", side_effect=fail_fetch):
        assert UPDATE.main(["plan", "--app-root", str(app), *extra]) == 2, message
    assert not called, message


def test_missing_manifest_reaches_fetch_as_kit_body_only() -> None:
    """アプリに manifest.yaml が無く --root-manifest 未指定なら、plan は fetch へ進む。"""
    with _tmp("kit-update-no-manifest-") as base:
        app = _app_repo(base)
        called = False

        def stop_at_fetch(_clone: Path) -> dict:
            nonlocal called
            called = True
            raise UPDATE.UpdateError("stop at fetch")

        with patch.object(UPDATE, "_fetch_kit", side_effect=stop_at_fetch):
            assert UPDATE.main(["plan", "--app-root", str(app)]) == 1
        assert called, "manifest 不在の plan が fetch に到達しなかった"
        assert UPDATE._resolve_overlay_path(app, None) is None


def test_explicit_or_unusable_overlay_still_stops_before_fetch() -> None:
    """kit 本体のみになるのは「--root-manifest 未指定かつ manifest.yaml が存在しない」ときだけ。"""
    with _tmp("kit-update-overlay-explicit-") as base:
        _assert_stops_before_fetch(
            _app_repo(base),
            "存在しない --root-manifest の後に fetch が呼ばれた",
            "--root-manifest",
            str(base / "nope.yaml"),
        )
    with _tmp("kit-update-overlay-explicit-valid-") as base:
        app = _app_repo(base)
        _write(base, "overlay.yaml", _root_manifest())
        _assert_stops_before_fetch(
            app,
            "アプリに manifest が無いのに有効な --root-manifest が受理された",
            "--root-manifest",
            str(base / "overlay.yaml"),
        )
    with _tmp("kit-update-overlay-dangling-") as base:
        app = _app_repo(base)
        (app / "manifest.yaml").symlink_to(base / "missing-target.yaml")
        _assert_stops_before_fetch(app, "壊れた symlink の manifest.yaml の後に fetch が呼ばれた")
    with _tmp("kit-update-overlay-symlink-") as base:
        app = _app_repo(base)
        _write(base, "real.yaml", _root_manifest())
        (app / "manifest.yaml").symlink_to(base / "real.yaml")
        _assert_stops_before_fetch(app, "有効な symlink の manifest.yaml の後に fetch が呼ばれた")
    with _tmp("kit-update-overlay-dir-") as base:
        app = _app_repo(base)
        (app / "manifest.yaml").mkdir()
        _assert_stops_before_fetch(app, "ディレクトリの manifest.yaml の後に fetch が呼ばれた")


def test_malformed_overlay_stops_before_fetch() -> None:
    with _tmp("kit-update-preflight-yaml-") as base:
        app = _app_repo(base)
        _write(app, "manifest.yaml", "project:\n  malformed: [\n")
        _assert_stops_before_fetch(app, "malformed overlay の後に fetch が呼ばれた")


def test_preflight_allows_tab_only_inside_block_scalar() -> None:
    """Makefile レシピ等のブロックスカラー本体のタブは通し、それ以外のタブは fetch 前に止める。"""
    block = (
        "version: 1\n"
        "tech_contract:\n"
        "  entries:\n"
        "    - name: gen\n"
        "      content: |\n"
        "        gen:\n"
        "        \t@exit 1\n"
        "  after: ok\n"
    )
    with _tmp("kit-update-preflight-tab-block-") as base:
        overlay = base / "manifest.yaml"
        _write(base, "manifest.yaml", block)
        UPDATE._preflight_overlay(overlay)
    with _tmp("kit-update-preflight-tab-indent-") as base:
        app = _app_repo(base)
        _write(app, "manifest.yaml", "project:\n\tname: x\n")
        _assert_stops_before_fetch(app, "インデントのタブの後に fetch が呼ばれた")
    with _tmp("kit-update-preflight-tab-outside-") as base:
        app = _app_repo(base)
        _write(app, "manifest.yaml", block + "  other: a\tb\n")
        _assert_stops_before_fetch(app, "ブロック外のタブの後に fetch が呼ばれた")


def test_preflight_comment_pipe_is_not_block_header() -> None:
    """コメント行・コメント内の `|` をブロックヘッダーと誤認せず、通常スカラーのタブを fetch 前に止める。"""
    with _tmp("kit-update-preflight-comment-header-") as base:
        app = _app_repo(base)
        _write(app, "manifest.yaml", "project:\n  # example: |\n    name: a\tb\n")
        _assert_stops_before_fetch(app, "コメント内の | をヘッダーと誤認し、通常スカラーのタブを通した")
    with _tmp("kit-update-preflight-real-header-") as base:
        overlay = base / "manifest.yaml"
        _write(base, "manifest.yaml", "project:\n  key: |  # note\n    a\n    \tb\n")
        UPDATE._preflight_overlay(overlay)


def test_preflight_block_scalar_body_indent_and_tab_only_lines() -> None:
    """本体幅より浅い行・空白のみ行のタブは fetch 前に止め、通常の空行は通す。"""
    with _tmp("kit-update-preflight-shallow-body-") as base:
        app = _app_repo(base)
        _write(app, "manifest.yaml", "project:\n  content: |\n      ok\n    \tname: x\n")
        _assert_stops_before_fetch(app, "本体幅より浅いタブ付き行の後に fetch が呼ばれた")
    with _tmp("kit-update-preflight-tab-only-") as base:
        app = _app_repo(base)
        _write(app, "manifest.yaml", "project:\n  content: |\n    a\n    \t\n    b\n")
        _assert_stops_before_fetch(app, "空白のみ本文行のタブが黙って失われる状態で fetch が呼ばれた")
    with _tmp("kit-update-preflight-plain-blank-") as base:
        overlay = base / "manifest.yaml"
        _write(base, "manifest.yaml", "project:\n  content: |\n    a\n\n    b\n")
        UPDATE._preflight_overlay(overlay)


def test_divergent_external_overlay_stops_before_fetch() -> None:
    with _tmp("kit-update-overlay-") as base:
        app = _app_repo(base)
        _write(app, "manifest.yaml", _root_manifest())
        _write(base, "overlay.yaml", _root_manifest(code_review=True))
        before = (app / "manifest.yaml").read_bytes()
        _assert_stops_before_fetch(app, "不一致 overlay の後に fetch が呼ばれた", "--root-manifest", str(base / "overlay.yaml"))
        assert (app / "manifest.yaml").read_bytes() == before


def test_same_digest_overlay_copies_work_tree_only() -> None:
    with _tmp("kit-update-overlay-same-") as base:
        app = _app_repo(base)
        work = base / "work"
        overlay = base / "overlay.yaml"
        _write(app, "manifest.yaml", _root_manifest())
        _write(app, "AGENTS.md", "owned\n")
        _write(base, "overlay.yaml", _root_manifest())
        before = (app / "manifest.yaml").read_bytes()
        UPDATE._assert_overlay_matches_app_manifest(app, overlay)
        UPDATE._prepare_work_tree(app, overlay, work)
        assert (work / "manifest.yaml").read_bytes() == before
        assert (app / "manifest.yaml").read_bytes() == before


def test_plan_digest_and_preimage_reject_unapproved_apply() -> None:
    with _sandbox() as (app, clone, work, _):
        plan = _plan(app, clone, work)
        with _fails(UPDATE.UpdateError, "未承認 plan が受理された", "KU-PREIMAGE-001"):
            UPDATE._validate_plan(plan, app, "unapproved")
        _write(app, "AGENTS.md", "changed-after-plan\n")
        with _fails(UPDATE.UpdateError, "preimage drift が受理された", "KU-PREIMAGE-001"):
            UPDATE._apply_plan(plan)


def test_dirty_clone_updater_is_rejected_after_plan() -> None:
    with _sandbox() as (app, clone, work, _):
        plan = _plan(app, clone, work)
        updater = clone / UPDATER_SKILL / "SKILL.md"
        updater.write_text("tampered\n", encoding="utf-8")
        with _fails(UPDATE.UpdateError, "plan 後に変更された host updater が受理された", "KU-PREIMAGE-001"):
            UPDATE._validate_plan(plan, app, plan["plan_digest"])


def test_root_separation_rejects_app_overlap() -> None:
    with _tmp("kit-update-root-scope-") as temp_dir:
        app = temp_dir / "app"
        clone = temp_dir / "clone"
        work = temp_dir / "work"
        app.mkdir()
        UPDATE._validate_root_separation(app, clone, work, None)
        for bad_clone, bad_work, bad_plan in (
            (app, work, None),
            (clone, app / "candidate", None),
            (clone, work, app / "plan.json"),
        ):
            with _fails(UPDATE.FatalUpdateError, "対象アプリと重なる updater path が受理された", "KU-SCOPE-001"):
                UPDATE._validate_root_separation(app, bad_clone, bad_work, bad_plan)


def test_domain_path_mode_change_is_blocked() -> None:
    with _sandbox(
        outputs=[("docs/spec.md", "render", None)],
        candidate_updates={"docs/spec.md": "upstream-overwrite\n"},
    ) as (app, clone, work, _):
        plan = _plan(app, clone, work)
        assert "docs/spec.md" in {item["path"] for item in plan["changes"]}
        assert "KU-DENY-001" in plan["blocking_issues"]


def test_malformed_plan_root_is_exit_2() -> None:
    with _tmp("kit-update-plan-schema-") as temp_dir:
        plan = temp_dir / "plan.json"
        plan.write_text("[]\n", encoding="utf-8")
        assert (
            UPDATE.main(
                [
                    "apply",
                    "--plan-file",
                    str(plan),
                    "--approve-plan",
                    "invalid",
                ]
            )
            == 2
        )


def test_apply_lock_does_not_follow_symlink() -> None:
    with _sandbox() as (app, _clone, _work, base):
        lock_path = (
            Path(tempfile.gettempdir())
            / f"agentic-workflow-update-{hashlib.sha256(str(app.resolve()).encode()).hexdigest()[:24]}.lock"
        )
        victim = base / "victim"
        victim.write_text("safe\n", encoding="utf-8")
        try:
            if lock_path.is_symlink() or lock_path.exists():
                lock_path.unlink()
            lock_path.symlink_to(victim)
            with _fails(UPDATE.FatalUpdateError, "symlink の apply lock が受理された", "apply lock"):
                with UPDATE._app_apply_lock(app):
                    pass
            assert victim.read_text(encoding="utf-8") == "safe\n"
        finally:
            if lock_path.is_symlink() or lock_path.exists():
                lock_path.unlink()


def test_unchanged_catalog_is_rechecked_at_apply() -> None:
    with _sandbox(
        outputs=[("AGENTS.md", "render", None), ("README.md", "render", None)],
        candidate_updates={"AGENTS.md": "generated-v2\n", "README.md": "stable\n"},
    ) as (app, clone, work, _):
        _write(app, "README.md", "stable\n")
        plan = _plan(app, clone, work)
        assert "README.md" not in {item["path"] for item in plan["changes"]}
        _write(app, "README.md", "tampered\n")
        with _fails(UPDATE.UpdateError, "計画後の未変更ファイル改変が適用された", "KU-PREIMAGE-001", "README.md"):
            UPDATE._apply_plan(plan)
        assert _text(app, "AGENTS.md") == "generated-v1\n"


def test_tampered_plan_cannot_apply_denied_path() -> None:
    with _sandbox(
        outputs=[("docs/spec.md", "render", None)],
        candidate_updates={"docs/spec.md": "upstream-overwrite\n"},
    ) as (app, clone, work, _):
        plan = _plan(app, clone, work)
        plan["blocking_issues"] = []
        protected = plan.get("protected")
        if isinstance(protected, dict):
            protected.pop("docs/spec.md", None)
        with _fails(UPDATE.UpdateError, "保護対象の改ざん plan が適用された", "KU-DENY-001"):
            UPDATE._apply_plan(plan)
        assert _text(app, "docs/spec.md") == "domain-owned\n"


def test_schema_mismatch_and_bad_relative_path_are_fatal() -> None:
    with _sandbox() as (app, clone, work, _):
        plan = _plan(app, clone, work)
        plan["schema_version"] = 99
        plan["plan_digest"] = UPDATE._plan_digest(plan)
        with _fails(UPDATE.FatalUpdateError, "schema 不一致が致命的エラーにならなかった", "schema", exit_code=2):
            UPDATE._validate_plan(plan, app, plan["plan_digest"])
    with _fails(UPDATE.FatalUpdateError, "不正な相対パスが致命的エラーにならなかった", "KU-SCOPE-001", exit_code=2):
        UPDATE._safe_rel("../outside")


def test_ephemeral_cleanup_rejects_symlink_root() -> None:
    with _tmp("kit-update-ephemeral-link-") as base:
        victim = base / "victim"
        victim.mkdir()
        _write(victim, "keep.txt", "keep\n")
        (victim / UPDATE.OWNED_ROOT_MARKER).write_text("owned\n", encoding="utf-8")
        link = base / "link"
        link.symlink_to(victim, target_is_directory=True)
        with _fails(UPDATE.UpdateError, "symlink temp が削除された", "symlink"):
            UPDATE._cleanup_ephemeral_root({"ephemeral_root": str(link)})
        assert (victim / "keep.txt").is_file()


def test_host_source_symlink_is_rejected() -> None:
    with _tmp("kit-update-host-link-") as base:
        source = base / "source"
        source.mkdir()
        _write(source, "SKILL.md", "skill\n")
        link = base / "link"
        link.symlink_to(source)
        host = base / "host"
        with _fails(UPDATE.HostInstallError, "symlink 正本が受理された", "symlink"):
            UPDATE.stage_host_updater(link, host)
        assert not (host / "agentic-workflow-update").exists()


def test_host_lock_rejects_symlink_and_serializes() -> None:
    with _tmp("kit-update-host-lock-") as temp_dir:
        base = temp_dir / "host"
        base.mkdir()
        victim = temp_dir / "victim"
        victim.write_text("safe\n", encoding="utf-8")
        lock = base / ".agentic-workflow-update.lock"
        lock.symlink_to(victim)
        try:
            with UPDATE.host_install_lock(base):
                raise AssertionError("symlink host lock が受理された")
        except UPDATE.HostInstallError as exc:
            assert "symlink" in str(exc)
        assert victim.read_text(encoding="utf-8") == "safe\n"
        lock.unlink()

        held = threading.Event()
        release = threading.Event()
        acquired = threading.Event()

        def holder() -> None:
            with UPDATE.host_install_lock(base):
                held.set()
                assert release.wait(5)

        def waiter() -> None:
            with UPDATE.host_install_lock(base):
                acquired.set()

        first = threading.Thread(target=holder)
        second = threading.Thread(target=waiter)
        first.start()
        assert held.wait(2)
        second.start()
        assert acquired.wait(0.3) is False
        release.set()
        second.join(2)
        first.join(2)
        assert acquired.is_set()


def test_worker_contract_missing_step_docs_is_exit_2() -> None:
    with _tmp("kit-update-missing-steps-") as temp_dir:
        work_root = temp_dir
        _install_worker_gate(work_root)
        env = dict(os.environ)
        env["AGENTIC_WORKFLOW_WORK_ROOT"] = str(work_root)
        result = subprocess.run(
            [sys.executable, str(HERE / "test_worker_contract.py")],
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 2, result.stderr
        assert "FATAL" in result.stderr


def test_owned_temp_cleanup_requires_marker() -> None:
    with _tmp("kit-update-cleanup-") as temp_dir:
        root = temp_dir / "owned"
        root.mkdir()
        plan = {"ephemeral_root": str(root)}
        with _fails(UPDATE.UpdateError, "marker なし temp が削除された", "KU-SCOPE-001"):
            UPDATE._cleanup_ephemeral_root(plan)
        (root / UPDATE.OWNED_ROOT_MARKER).write_text("owned\n", encoding="utf-8")
        UPDATE._cleanup_ephemeral_root(plan)
        assert not root.exists()


def test_subprocess_error_keeps_exit_and_stderr() -> None:
    with _fails(UPDATE.CommandUpdateError, "subprocess failure が受理された", "exit 2", exit_code=2):
        UPDATE._run(
            [sys.executable, "-c", "import sys; print('diagnostic', file=sys.stderr); sys.exit(2)"],
            Path.cwd(),
        )


def test_candidate_validation_scopes_seed_audit() -> None:
    with _tmp("kit-update-audit-scope-") as base:
        clone = base / "clone"
        work = base / "work"
        _write(clone, f"{FOUNDATION_SKILL}/scripts/run_resolved_engine.py", "")
        _write(clone, f"{FOUNDATION_SKILL}/manifest.yaml", "version: 1\n")
        (clone / ENGINE_SCRIPTS.parent).mkdir(parents=True)
        _write(work, "manifest.yaml", "version: 1\n")
        _write(work, "bin/quality-gate", GATE_STUB)

        calls: list[list[str]] = []

        def record(command: list[str], cwd: Path) -> None:
            calls.append(command)

        with (
            patch.object(UPDATE, "_run", side_effect=record),
            patch.object(
                UPDATE,
                "_load_resolved_manifest",
                return_value={"project": {"quality_gate": {"profile": "application"}}},
            ),
        ):
            result = UPDATE._run_candidate_validation(clone, work)
        assert result["project"]["quality_gate"]["profile"] == "application"
        assert [command[2] for command in calls[:3]] == ["generate", "check", "audit"]
        assert "--skip-seed-required-sections" in calls[2]
        assert all(
            "--skip-seed-required-sections" not in command
            for command in (calls[0], calls[1], calls[3])
        )

        calls.clear()

        def fail_on_audit(command: list[str], cwd: Path) -> None:
            calls.append(command)
            if command[2] == "audit":
                raise UPDATE.CommandUpdateError("audit failed", 1)

        with patch.object(UPDATE, "_run", side_effect=fail_on_audit):
            with _fails(UPDATE.CommandUpdateError, "audit failure が quality gate へ進行した", exit_code=1):
                UPDATE._run_candidate_validation(clone, work)
        assert len(calls) == 3


def test_candidate_validation_rehearses_existing_seed() -> None:
    with _tmp("kit-update-rehearsal-") as base:
        clone = base / "clone"
        work = base / "work"
        seed_dir = clone / ".agents/skills/agentic-workflow-foundation"
        seed_dir.mkdir(parents=True)
        _write(
            seed_dir,
            "manifest.yaml",
            """\
version: 1
outputs:
  - path: rendered.md
    template: rendered.template
    mode: render
    required_sections:
      - RENDERED-V2
  - path: managed.txt
    template: managed.template
    mode: marker
    required_sections:
      - MANAGED-V2
  - path: seed.md
    template: seed.template
    mode: seed
    required_sections:
      - KIT-SEED-SECTION
""",
        )
        shutil.copytree(
            ROOT / FOUNDATION_SKILL / "scripts",
            seed_dir / "scripts",
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("test_worker_contract.py", "__pycache__", "*.pyc"),
        )
        _copy_tree(ROOT / ENGINE_SCRIPTS, clone / ENGINE_SCRIPTS)
        _copy_tree(ROOT / FOUNDATION_SKILL / "templates", seed_dir / "templates")
        for name, body in (
            ("rendered.template", "RENDERED-V2\n"),
            ("managed.template", "MANAGED-V2\n"),
            ("seed.template", "KIT-SEED-SECTION\n"),
        ):
            _write(seed_dir / "templates", name, body)

        _write(
            work,
            "manifest.yaml",
            """\
version: 1
project:
  quality_gate:
    profile: application
""",
        )
        _write(work, "rendered.md", "RENDERED-V1\n")
        _write(
            work,
            "managed.txt",
            "project-owned\n"
            "# >>> managed managed >>>\n"
            "MANAGED-V1\n"
            "# <<< managed managed <<<\n",
        )
        _write(work, "seed.md", "consumer-owned seed\n")
        _write(work, "bin/quality-gate", GATE_STUB, 0o755)

        manifest = UPDATE._run_candidate_validation(clone, work)
        assert manifest["project"]["quality_gate"]["profile"] == "application"
        assert _text(work, "seed.md") == "consumer-owned seed\n"
        assert _text(work, "rendered.md") == "RENDERED-V2\n"
        assert "MANAGED-V2" in _text(work, "managed.txt")


def test_worker_contract_uses_work_root_and_exit_boundaries() -> None:
    with _tmp("kit-update-worker-contract-") as base:
        clone_scripts, work_root = _worker_contract_fixture(base)
        enabled = {"agent_workflow": {"enabled": True}}
        disabled = {"agent_workflow": {"enabled": False}}

        def validate(config: dict) -> int:
            return RUNNER._run_worker_contract_validator(config, str(work_root))

        with patch.object(RUNNER, "HERE", str(clone_scripts)):
            assert validate(disabled) == 0
            assert validate(enabled) == 2

            gate = _install_worker_gate(work_root)
            assert validate(enabled) == 0

            sample = clone_scripts.parent / "fixtures/artifacts/sample-report--step1.md"
            sample.write_text(
                "\n".join(
                    line
                    for line in sample.read_text(encoding="utf-8").splitlines()
                    if not line.startswith("requirements_digest:")
                )
                + "\n",
                encoding="utf-8",
            )
            assert validate(enabled) == 1
            assert gate.is_file()


def _host_home(host: Path):
    return patch.dict(os.environ, {"AGENTIC_WORKFLOW_UPDATE_HOME": str(host)})


def _old_host(base: Path) -> Path:
    host = base / "host"
    _write(host, "agentic-workflow-update/SKILL.md", "old-host\n")
    return host


def test_transaction_gate_failure_restores_app_and_leaves_host() -> None:
    with _sandbox() as (app, clone, work, base):
        host = _old_host(base)
        plan = _plan(app, clone, work)
        with (
            _host_home(host),
            patch.object(
                UPDATE,
                "_run_application_validation",
                side_effect=UPDATE.UpdateError("gate failed"),
            ),
        ):
            with _fails(UPDATE.UpdateError, "quality gate 失敗が適用成功になった", "gate failed"):
                UPDATE._apply_transaction(plan)
        assert _text(app, "AGENTS.md") == "generated-v1\n"
        assert _text(app, "docs/spec.md") == "domain-owned\n"
        assert _text(host, "agentic-workflow-update/SKILL.md") == "old-host\n"


def test_transaction_host_lock_failure_is_update_error() -> None:
    with _sandbox() as (app, clone, work, base):
        host = base / "host"
        plan = _plan(app, clone, work)
        with (
            _host_home(host),
            patch.object(
                UPDATE,
                "host_install_lock",
                side_effect=UPDATE.HostInstallError("個人スキル配置先がsymlinkです"),
            ),
        ):
            with _fails(UPDATE.UpdateError, "host lock 失敗が適用成功になった", "KU-HOST-001", "symlink"):
                UPDATE._apply_transaction(plan)
        assert _text(app, "AGENTS.md") == "generated-v1\n"


def test_budget_thresholds_come_from_seed_only() -> None:
    """framework.budget_thresholds は seed が単一 SoT。root の旧キー・旧 project.context_budget は生成に影響しない。"""
    seed_path = str(HERE.parent / "manifest.yaml")
    seed = RUNNER.genlib.load_manifest(seed_path)
    expected = seed["framework"]["budget_thresholds"]
    assert "min_context_window_tokens" not in expected, expected

    # root manifest が無いとき
    assert RUNNER.resolved_manifest(seed_path, "/nonexistent/manifest.yaml")["framework"]["budget_thresholds"] == expected

    # root に旧版の project.context_budget と古い framework.budget_thresholds が残っていても、seed の値が使われる
    with tempfile.TemporaryDirectory(prefix="kit-update-budget-") as tmp:
        root_manifest = Path(tmp) / "manifest.yaml"
        root_manifest.write_text(
            "version: 1\n"
            "project:\n"
            "  name: \"legacy\"\n"
            "  context_budget:\n"
            "    min_context_window_tokens: 250000\n"
            "framework:\n"
            "  budget_thresholds:\n"
            "    min_context_window_tokens: 1\n"
            "    checkpoint_interval_prompts: 99\n",
            encoding="utf-8",
        )
        with patch.object(RUNNER, "_inject_approved_tech_contract", side_effect=lambda manifest, _path: manifest):
            resolved = RUNNER.resolved_manifest(seed_path, str(root_manifest))
    assert resolved["framework"]["budget_thresholds"] == expected, resolved["framework"]["budget_thresholds"]


def test_transaction_host_stage_failure_restores_app_and_host() -> None:
    with _sandbox() as (app, clone, work, base):
        host = _old_host(base)
        plan = _plan(app, clone, work)
        real_stage = UPDATE._stage_host_updater

        def stage_then_drop_skill(clone_root: Path):
            result = real_stage(clone_root)
            (result.destination / "SKILL.md").unlink()
            return result

        with (
            _host_home(host),
            patch.object(UPDATE, "_stage_host_updater", side_effect=stage_then_drop_skill),
        ):
            with _fails(UPDATE.UpdateError, "host 配置失敗が適用成功になった", "KU-HOST-001"):
                UPDATE._apply_transaction(plan)
        assert _text(app, "AGENTS.md") == "generated-v1\n"
        assert _text(host, "agentic-workflow-update/SKILL.md") == "old-host\n"
        assert not list(host.glob(".agentic-workflow-update.previous.*"))


def test_transaction_success_commits_app_and_host() -> None:
    with _sandbox() as (app, clone, work, base):
        host = _old_host(base)
        plan = _plan(app, clone, work)
        with _host_home(host):
            UPDATE._apply_transaction(plan)
        assert _text(app, "AGENTS.md") == "generated-v2\n"
        installed = _text(host, "agentic-workflow-update/SKILL.md")
        assert installed == (clone / UPDATER_SKILL / "SKILL.md").read_text(
            encoding="utf-8"
        )
        assert "old-host" not in installed
        assert not list(host.glob(".agentic-workflow-update.previous.*"))
        assert _text(app, "docs/spec.md") == "domain-owned\n"


def test_skill_contract_mirrors_kit_body_except_updater() -> None:
    _contains(
        "SKILL.md",
        SKILL_FILE.read_text(encoding="utf-8"),
        present=(
            "固定public URL",
            "foundation / engine",
            "KIT_BODY_ROOTS",
            "cloneとの直接比較",
            "KU-KITBODY-001",
            "retirement=delete",
            "run_resolved_engine.py check",
            "agentic-workflow-update",
            "kit-update.lock.yaml",
            "--root-manifest",
            "--retire",
            "AskQuestion",
            "--update-skill-home",
            "README.md",
            "kit_body_only",
        ),
        absent=("並置 kit の `origin`", "foundation/engineをvendorしない", "bin/foundation-gate generate"),
    )
    _contains(
        "skill README",
        SKILL_README.read_text(encoding="utf-8"),
        present=("seed", "保護", "render", "marker", "kit_body_only"),
    )
    readme = README_FILE.read_text(encoding="utf-8")
    update_section = readme.split("## 適用済みアプリへの kit 更新", 1)[1]
    update_section = update_section.split("## 手動実行", 1)[0]
    _contains(
        "README 更新節",
        update_section,
        present=(
            "KU-KITBODY-001",
            "kit 本体",
            "run_resolved_engine.py check",
            "--update-skill-home",
            "kit_body_only",
        ),
        absent=(
            "並置された",
            "--kit-root",
            "bin/foundation-gate generate",
            "対象アプリへ配置",
            "対象アプリへ vendor しません",
        ),
    )


SEED_MANIFEST = ROOT / FOUNDATION_SKILL / "manifest.yaml"


def _runner_args(command: str, work_root: Path, *tail: str, root_manifest: Path = ROOT / "manifest.yaml") -> list[str]:
    return [
        command,
        "--seed-manifest",
        str(SEED_MANIFEST),
        "--root-manifest",
        str(root_manifest),
        "--work-root",
        str(work_root),
        *tail,
    ]


def test_host_install_and_check_do_not_update_host() -> None:
    with _tmp("kit-update-host-") as temp_dir:
        host = temp_dir
        assert RUNNER._install_update_skill(str(host)) == 0
        destination = host / "agentic-workflow-update"
        assert (destination / "SKILL.md").is_file()

        def snapshot() -> dict[Path, bytes]:
            return {p.relative_to(destination): p.read_bytes() for p in destination.rglob("*") if p.is_file()}

        before = snapshot()
        with patch.object(RUNNER, "run_engine", return_value=0):
            assert RUNNER.main(_runner_args("check", host / "candidate", "--skip-host-update")) == 0
        assert before == snapshot()


def test_generate_host_flags() -> None:
    with _tmp("kit-update-generate-") as base:
        host = base / "host"
        with patch.object(RUNNER, "run_engine", return_value=0):
            assert RUNNER.main(_runner_args("generate", base / "candidate", "--update-skill-home", str(host))) == 0
        assert (host / "agentic-workflow-update/SKILL.md").is_file()

        skipped_host = base / "skipped-host"
        skip_arguments = _runner_args("generate", base / "candidate-skipped", "--skip-host-update")
        with (
            patch.object(RUNNER, "run_engine", return_value=0),
            patch.object(
                RUNNER,
                "_install_update_skill",
                side_effect=AssertionError("skip-host-update が配置を呼び出した"),
            ),
        ):
            assert RUNNER.main(skip_arguments) == 0
        assert not skipped_host.exists()


def test_fresh_clone_bootstrap_installs_host_updater() -> None:
    with _tmp("kit-update-bootstrap-") as base:
        candidate = base / "candidate"
        host = base / "host"
        arguments = _runner_args(
            "generate",
            candidate,
            "--update-skill-home",
            str(host),
            root_manifest=base / "fresh-clone" / "manifest.yaml",
        )
        assert RUNNER.main(arguments) == 0
        assert not candidate.exists()
        assert (host / "agentic-workflow-update/SKILL.md").is_file()


def _kit_body_change(path: Path, action: str, **fields) -> dict:
    return {
        "path": str(path),
        "kind": "kit_body",
        "mode": "kit_body",
        "action": action,
        "candidate_path": "",
        "candidate_sha256": "",
        "candidate_mode": None,
        "preimage_sha256": None,
        "preimage_mode": None,
        **fields,
    }


def _tamper_plan(plan: dict) -> dict:
    plan["plan_digest"] = UPDATE._plan_digest(plan)
    return plan


def _prepare_engine_app(app: Path, clone: Path) -> Path:
    """app の engine scripts を clone と同じにしたうえで、add / update / delete / mode の差を作る。"""
    _copy_tree(clone / ENGINE_SCRIPTS, app / ENGINE_SCRIPTS)
    scripts = app / ENGINE_SCRIPTS
    _write(scripts, "genlib.py", "local-edit\n")
    (scripts / "audit.py").unlink()
    _write(scripts, "extra.py", "app-only\n")
    clone_mode = UPDATE._mode(clone / ENGINE_SCRIPTS / "generate.py")
    (scripts / "generate.py").chmod(0o600 if clone_mode != 0o600 else 0o644)
    return scripts


def test_kit_body_add_update_delete_and_mode() -> None:
    with _sandbox() as (app, clone, work, _):
        scripts = _prepare_engine_app(app, clone)
        roots = (ENGINE_SCRIPTS,)
        plan = _plan(app, clone, work, kit_body_roots=roots)
        kit_changes = {item["path"]: item for item in plan["changes"] if item["kind"] == "kit_body"}
        assert kit_changes[f"{ENGINE_SCRIPTS}/genlib.py"]["action"] == "update"
        assert kit_changes[f"{ENGINE_SCRIPTS}/audit.py"]["action"] == "add"
        assert kit_changes[f"{ENGINE_SCRIPTS}/generate.py"]["action"] == "update"
        assert f"{ENGINE_SCRIPTS}/extra.py" not in kit_changes
        assert plan["baseline"] == "adopt"
        assert plan["kit_body_removed"] == [f"{ENGINE_SCRIPTS}/extra.py"]
        assert plan["post_apply_check"] is False
        # 初回 adopt でも、kit 本体の余剰ファイルは計画に出る。未承認では停止する。
        assert "KU-ORPHAN-001" in plan["blocking_issues"]
        for retirement in (None, "keep"):
            blocked = _plan(app, clone, work, retirement=retirement, kit_body_roots=roots)
            assert "KU-ORPHAN-001" in blocked["blocking_issues"], retirement
            assert not any(item["action"] == "delete" for item in blocked["changes"])
        assert (scripts / "extra.py").is_file()

        deleting = _plan(app, clone, work, retirement="delete", kit_body_roots=roots)
        assert "KU-ORPHAN-001" not in deleting["blocking_issues"], deleting["blocking_issues"]
        assert any(
            item["path"] == f"{ENGINE_SCRIPTS}/extra.py"
            and item["kind"] == "kit_body"
            and item["action"] == "delete"
            for item in deleting["changes"]
        )
        UPDATE._validate_plan(deleting, app, deleting["plan_digest"])
        UPDATE._apply_plan(deleting)
        assert not (scripts / "extra.py").exists()
        assert _read_tree(scripts) == _read_tree(clone / ENGINE_SCRIPTS)
        assert UPDATE._mode(scripts / "generate.py") == UPDATE._mode(
            clone / ENGINE_SCRIPTS / "generate.py"
        )
        assert not (app / UPDATER_SKILL).exists()


def test_kit_body_deletion_without_delete_approval_cannot_apply() -> None:
    with _sandbox() as (app, clone, work, _):
        scripts = _prepare_engine_app(app, clone)
        plan = _plan(app, clone, work, retirement="keep", kit_body_roots=(ENGINE_SCRIPTS,))
        plan["blocking_issues"] = []
        _tamper_plan(plan)
        with _fails(UPDATE.UpdateError, "keep のまま kit 本体の削除が受理された", "KU-ORPHAN-001", "retirement=delete"):
            UPDATE._validate_plan(plan, app, plan["plan_digest"])
        assert (scripts / "extra.py").is_file()


def test_kit_body_never_includes_updater_or_outside_roots() -> None:
    with _sandbox() as (app, clone, work, _):
        for bad in (UPDATER_SKILL, Path("docs"), Path(".agents/docs/APP_DESIGN_BESTPRACTICE.md")):
            with _fails(UPDATE.FatalUpdateError, f"同期できない範囲が受理された: {bad}", "KU-KITBODY-001"):
                _plan(app, clone, work, kit_body_roots=(bad,))
        _write(app, f"{UPDATER_SKILL}/SKILL.md", "app-copy\n")
        plan = _plan(app, clone, work)
        assert any("KU-HOST-001" in item for item in plan["warnings"]), plan["warnings"]
        assert not any(item["path"].startswith(str(UPDATER_SKILL)) for item in plan["changes"])
        UPDATE._apply_plan(plan)
        assert _text(app, UPDATER_SKILL / "SKILL.md") == "app-copy\n"
        # 改ざんされた plan でも、updater の change は適用できない。
        tampered = _plan(app, clone, work)
        tampered["changes"].append(
            _kit_body_change(
                UPDATER_SKILL / "SKILL.md",
                "delete",
                preimage_sha256=UPDATE._sha256(app / UPDATER_SKILL / "SKILL.md"),
                preimage_mode=UPDATE._mode(app / UPDATER_SKILL / "SKILL.md"),
            )
        )
        with _fails(UPDATE.UpdateError, "updater を含む plan が適用された", "KU-KITBODY-001"):
            UPDATE._apply_plan(tampered)
        assert (app / UPDATER_SKILL / "SKILL.md").is_file()


def test_personal_skills_are_excluded_from_foundation_mirror() -> None:
    """foundation をミラーしても、内側の personal-skills/ は clone からも app からも走査しない。"""
    with _sandbox() as (app, clone, work, _):
        assert (clone / UPDATER_SKILL / "SKILL.md").is_file(), "clone に updater 正本がない"
        _write(app, f"{PERSONAL_SKILLS}/stale.md", "app-copy\n")
        plan = _plan(app, clone, work, kit_body_roots=(FOUNDATION_SKILL,))
        prefix = str(PERSONAL_SKILLS)
        assert not any(item["path"].startswith(prefix) for item in plan["changes"]), plan["changes"]
        assert not any(path.startswith(prefix) for path in plan["kit_body_removed"]), plan["kit_body_removed"]
        assert any("KU-HOST-001" in item and prefix in item for item in plan["warnings"]), plan["warnings"]
        UPDATE._validate_plan(plan, app, plan["plan_digest"])
        UPDATE._apply_plan(plan)
        assert _text(app, PERSONAL_SKILLS / "stale.md") == "app-copy\n"
        assert not (app / UPDATER_SKILL).exists()
        assert (app / FOUNDATION_SKILL / "scripts/run_resolved_engine.py").is_file()


def test_personal_skills_regular_file_is_excluded_from_foundation_mirror() -> None:
    """対象アプリに personal-skills が通常ファイルとして存在しても比較・削除候補から除外し、警告のみで維持する。"""
    with _sandbox() as (app, clone, work, _):
        _write(app, str(PERSONAL_SKILLS), "regular-file\n")
        plan = _plan(app, clone, work, kit_body_roots=(FOUNDATION_SKILL,))
        prefix = str(PERSONAL_SKILLS)
        assert not any(item["path"].startswith(prefix) for item in plan["changes"]), plan["changes"]
        assert not any(path.startswith(prefix) for path in plan["kit_body_removed"]), plan["kit_body_removed"]
        assert not plan["blocking_issues"], plan["blocking_issues"]
        assert any("KU-HOST-001" in item and prefix in item for item in plan["warnings"]), plan["warnings"]
        UPDATE._validate_plan(plan, app, plan["plan_digest"])
        UPDATE._apply_plan(plan)
        assert _text(app, PERSONAL_SKILLS) == "regular-file\n"
        assert (app / FOUNDATION_SKILL / "scripts/run_resolved_engine.py").is_file()


def test_legacy_updater_in_app_still_warns_and_is_untouched() -> None:
    with _sandbox() as (app, clone, work, _):
        _write(app, f"{LEGACY_UPDATER_SKILL}/SKILL.md", "legacy-copy\n")
        plan = _plan(app, clone, work)
        legacy = str(LEGACY_UPDATER_SKILL)
        assert any("KU-HOST-001" in item and legacy in item for item in plan["warnings"]), plan["warnings"]
        assert not any(item["path"].startswith(legacy) for item in plan["changes"])
        UPDATE._apply_plan(plan)
        assert _text(app, LEGACY_UPDATER_SKILL / "SKILL.md") == "legacy-copy\n"


def test_kit_body_catalog_rejects_kit_roots() -> None:
    for root in (FOUNDATION_SKILL / "x.md", UPDATER_SKILL / "x.md"):
        with _fails(UPDATE.FatalUpdateError, f"kit 本体の範囲の出力が catalog に入った: {root}", "KU-KITBODY-001"):
            UPDATE._catalog_from_manifest({"outputs": [{"path": str(root), "mode": "render"}]})


def test_kit_body_clone_root_missing_is_fatal() -> None:
    with _sandbox() as (app, clone, work, _):
        missing_root = Path(".agents/docs/AI_BUSINESS_AGENT_SUITE.md")
        assert missing_root in UPDATE.KIT_BODY_ROOTS
        assert not (clone / missing_root).exists()
        with _fails(
            UPDATE.FatalUpdateError,
            "clone に無い kit 本体のルートが受理された",
            "KU-KITBODY-001",
            "clone に kit 本体のルートがありません",
        ):
            _plan(app, clone, work, kit_body_roots=(missing_root,))
        assert not (app / missing_root).exists()


def test_kit_body_ignores_bytecode_and_rejects_symlinks() -> None:
    with _sandbox() as (app, clone, work, _):
        scripts = app / ENGINE_SCRIPTS
        _copy_tree(clone / ENGINE_SCRIPTS, scripts)
        (scripts / "__pycache__").mkdir()
        (scripts / "__pycache__" / "genlib.cpython-311.pyc").write_bytes(b"\x00")
        (scripts / "stale.pyc").write_bytes(b"\x00")
        (clone / ENGINE_SCRIPTS / "__pycache__").mkdir()
        (clone / ENGINE_SCRIPTS / "__pycache__" / "only-clone.pyc").write_bytes(b"\x01")
        plan = _plan(app, clone, work, kit_body_roots=(ENGINE_SCRIPTS,))
        assert plan["kit_body_removed"] == []
        assert not any(item["kind"] == "kit_body" for item in plan["changes"]), plan["changes"]
        assert not plan["blocking_issues"], plan["blocking_issues"]

        (scripts / "link.py").symlink_to(scripts / "genlib.py")
        with _fails(UPDATE.UpdateError, "kit 本体の symlink が受理された", "KU-KITBODY-001"):
            _plan(app, clone, work, kit_body_roots=(ENGINE_SCRIPTS,))


def test_plan_kit_body_changes_must_stay_inside_plan_roots() -> None:
    with _sandbox() as (app, clone, work, _):
        _prepare_engine_app(app, clone)
        plan = _plan(app, clone, work, retirement="delete", kit_body_roots=(ENGINE_SCRIPTS,))
        outside = Path(f"{FOUNDATION_SKILL}/scripts/run_resolved_engine.py")
        plan["changes"].append(
            _kit_body_change(
                outside,
                "add",
                candidate_path=str(clone / outside),
                candidate_sha256=UPDATE._sha256(clone / outside),
                candidate_mode=UPDATE._mode(clone / outside),
            )
        )
        _tamper_plan(plan)
        with _fails(UPDATE.UpdateError, "plan のルート外の kit_body change が受理された", "KU-KITBODY-001"):
            UPDATE._validate_plan(plan, app, plan["plan_digest"])


def test_mirror_kit_body_makes_work_equal_to_clone() -> None:
    with _sandbox() as (app, clone, work, _):
        _copy_tree(clone / ENGINE_SCRIPTS, work / ENGINE_SCRIPTS)
        _write(work / ENGINE_SCRIPTS, "extra.py", "work-only\n")
        _write(work / ENGINE_SCRIPTS, "genlib.py", "stale\n")
        UPDATE._mirror_kit_body(clone, work, (ENGINE_SCRIPTS,))
        assert _read_tree(work / ENGINE_SCRIPTS) == _read_tree(clone / ENGINE_SCRIPTS)
        with _fails(
            UPDATE.FatalUpdateError,
            "clone に無いルートのミラーが受理された",
            "KU-KITBODY-001",
            "clone に kit 本体のルートがありません",
        ):
            UPDATE._mirror_kit_body(
                clone, work, (Path(".agents/docs/AI_BUSINESS_AGENT_SUITE.md"),)
            )


def _split_manifest(outputs: list[tuple[str, str, str | None]]) -> str:
    return _manifest(outputs) + (
        '  - path: "docs/tech-stack/"\n'
        '    template: "docs/tech-stack.md.template"\n'
        "    mode: split\n"
        '    index_path: "docs/tech-stack.md"\n'
    )


@contextmanager
def _split_fixture():
    with _sandbox(**AGENTS_ONLY) as paths:
        app, clone, work, _ = paths
        _write(clone, f"{FOUNDATION_SKILL}/manifest.yaml", _split_manifest(AGENTS_ONLY["outputs"]))
        # kit 自身のブループリントから生成された split 出力。対象アプリの比較には使わない。
        _write(clone, "docs/tech-stack/from-kit.md", "kit-doc\n")
        _write(clone, "docs/tech-stack.md", "kit-index\n")
        _write(work, "docs/tech-stack/01-a.md", "A\n")
        _write(work, "docs/tech-stack/02-b.md", "B\n")
        _write(work, "docs/tech-stack.md", "app-index-new\n")
        _write(app, ".agents/docs/APP_DESIGN_BESTPRACTICE.md", "blueprint\n")
        _write(app, "docs/tech-stack/02-b.md", "B-old\n")
        _write(app, "docs/tech-stack/stale.md", "stale\n")
        _write(app, "docs/tech-stack.md", "app-index-old\n")
        yield paths


def test_split_output_follows_work_result_not_clone() -> None:
    with _split_fixture() as (app, clone, work, _):
        plan = _plan(app, clone, work)
        split = {item["path"]: item for item in plan["changes"] if item["kind"] == "split"}
        assert split["docs/tech-stack/01-a.md"]["action"] == "add"
        assert split["docs/tech-stack/02-b.md"]["action"] == "update"
        assert split["docs/tech-stack.md"]["action"] == "update"
        assert "docs/tech-stack/from-kit.md" not in split
        assert plan["split_removed"] == ["docs/tech-stack/stale.md"]
        assert "KU-ORPHAN-001" in plan["blocking_issues"]
        assert not any(item["path"].startswith("docs/tech-stack") for item in plan["catalog"])
        assert plan["orphan"] == []

        keep = _plan(app, clone, work, retirement="keep")
        assert "KU-ORPHAN-001" in keep["blocking_issues"]

        approved = _plan(app, clone, work, retirement="delete")
        assert not approved["blocking_issues"], approved["blocking_issues"]
        UPDATE._validate_plan(approved, app, approved["plan_digest"])
        UPDATE._apply_plan(approved)
        assert _read_tree(app / "docs/tech-stack") == {
            "01-a.md": b"A\n",
            "02-b.md": b"B\n",
        }
        assert _text(app, "docs/tech-stack.md") == "app-index-new\n"
        assert _text(app, ".agents/docs/APP_DESIGN_BESTPRACTICE.md") == "blueprint\n"


def test_split_output_directory_with_subdirectory_is_a_plan_failure() -> None:
    with _split_fixture() as (app, clone, work, _):
        _write(app, "docs/tech-stack/sub/x.md", "nested\n")
        with _fails(UPDATE.UpdateError, "split 出力ディレクトリの下位ディレクトリが受理された", "KU-KITBODY-001"):
            _plan(app, clone, work)
        assert (app / "docs/tech-stack/sub/x.md").is_file()


def test_split_without_work_output_is_not_compared() -> None:
    with _sandbox(**AGENTS_ONLY) as (app, clone, work, _):
        _write(clone, f"{FOUNDATION_SKILL}/manifest.yaml", _split_manifest(AGENTS_ONLY["outputs"]))
        _write(app, "docs/tech-stack/keep.md", "app\n")
        plan = _plan(app, clone, work)
        assert plan["split_removed"] == []
        assert not any(item["kind"] == "split" for item in plan["changes"])


def test_plan_schema_v3_and_lock_stays_v1() -> None:
    assert UPDATE.SCHEMA_VERSION == 3
    assert UPDATE.LOCK_SCHEMA_VERSION == 1
    with _sandbox() as (app, clone, work, _):
        plan = _plan(app, clone, work)
        assert plan["schema_version"] == 3
        assert plan["legacy_moves"] == [] and plan["legacy_removed"] == []
        lock = _text(work, "kit-update.lock.yaml")
        assert lock.startswith("version: 1\n")
        assert "kit_body" not in lock
        assert not any(
            item["path"].startswith(str(FOUNDATION_SKILL)) for item in plan["catalog"]
        )
        UPDATE._validate_plan(plan, app, plan["plan_digest"])
        UPDATE._apply_plan(plan)
        loaded = UPDATE._load_lock(app, clone)
        assert loaded is not None and loaded["kit_revision"] == _revision(clone)


def _write_stub_runner(app: Path) -> None:
    _write(
        app,
        UPDATE.POST_APPLY_RUNNER,
        "import json, os, sys\n"
        "with open('seen.json', 'w', encoding='utf-8') as stream:\n"
        "    json.dump({'argv': sys.argv[1:], 'bytecode': os.environ.get('PYTHONDONTWRITEBYTECODE'),"
        " 'cwd': os.getcwd()}, stream)\n"
        "sys.exit(int(os.environ.get('STUB_EXIT', '0')))\n",
    )


def test_post_apply_check_runs_check_only_in_app() -> None:
    with _tmp("kit-update-post-check-") as temp_dir:
        app = temp_dir / "app"
        app.mkdir()
        with _fails(UPDATE.UpdateError, "runner が無いのに post-apply check が成功した", "KU-KITBODY-001"):
            UPDATE._run_post_apply_check(app)
        _write_stub_runner(app)
        UPDATE._run_post_apply_check(app)
        seen = json.loads(_text(app, "seen.json"))
        assert seen["argv"] == ["check"], seen
        assert seen["bytecode"] == "1", seen
        assert Path(seen["cwd"]).resolve() == app.resolve(), seen
        for exit_code, expected in (("1", 1), ("2", 2)):
            with patch.dict(os.environ, {"STUB_EXIT": exit_code}):
                with _fails(
                    UPDATE.CommandUpdateError,
                    f"check の exit {exit_code} が成功になった",
                    exit_code=expected,
                ):
                    UPDATE._run_post_apply_check(app)


def test_post_apply_check_failure_restores_app_and_leaves_host() -> None:
    with _sandbox() as (app, clone, work, base):
        host = _old_host(base)
        plan = _plan(app, clone, work)
        plan["post_apply_check"] = True
        with (
            _host_home(host),
            patch.object(
                UPDATE, "_run_post_apply_check", side_effect=UPDATE.UpdateError("drift detected")
            ),
            patch.object(
                UPDATE, "_stage_host_updater", side_effect=AssertionError("host に触れた")
            ),
            patch.object(
                UPDATE, "_run_application_validation", side_effect=AssertionError("gate に進んだ")
            ),
        ):
            with _fails(UPDATE.UpdateError, "check 失敗が適用成功になった", "drift detected"):
                UPDATE._apply_transaction(plan)
        assert _text(app, "AGENTS.md") == "generated-v1\n"
        assert _text(host, "agentic-workflow-update/SKILL.md") == "old-host\n"
        assert not list(host.glob(".agentic-workflow-update.previous.*"))


def test_post_apply_check_runs_before_gate_and_host() -> None:
    with _sandbox() as (app, clone, work, base):
        host = base / "host"
        plan = _plan(app, clone, work)
        plan["post_apply_check"] = True
        calls: list[str] = []
        real_gate = UPDATE._run_application_validation

        def gate(*args, **kwargs):
            calls.append("gate")
            return real_gate(*args, **kwargs)

        with (
            _host_home(host),
            patch.object(
                UPDATE, "_run_post_apply_check", side_effect=lambda root: calls.append(f"check:{root}")
            ),
            patch.object(UPDATE, "_run_application_validation", side_effect=gate),
        ):
            UPDATE._apply_transaction(plan)
        assert calls == [f"check:{app.resolve()}", "gate"], calls
        assert _text(app, "AGENTS.md") == "generated-v2\n"
        assert (host / "agentic-workflow-update/SKILL.md").is_file()


def test_install_update_skill_skips_only_when_source_absent_and_implicit() -> None:
    with _tmp("kit-update-no-updater-") as base:
        skill_dir = base / ".agents/skills/agentic-workflow-foundation"
        skill_dir.mkdir(parents=True)
        host = base / "host"
        with patch.object(RUNNER, "SKILL_DIR", str(skill_dir)):
            assert RUNNER._install_update_skill(str(host), skip_if_source_absent=True) == 0
            assert not host.exists()
            assert RUNNER._install_update_skill(str(host)) == 2
            assert not (host / "agentic-workflow-update").exists()


def test_generate_passes_skip_flag_only_without_explicit_host() -> None:
    def run(extra: list[str]) -> object:
        install = patch.object(RUNNER, "_install_update_skill", return_value=0)
        with (
            patch.object(RUNNER, "_migrate_root_manifest_file", return_value=0),
            patch.object(RUNNER, "_cleanup_legacy_workflow_docs", return_value=0),
            patch.object(RUNNER, "_cleanup_legacy_skill_dir", return_value=0),
            patch.object(RUNNER, "_cleanup_legacy_decisions_record", return_value=0),
            patch.object(RUNNER, "_cleanup_legacy_workflow_triage", return_value=0),
            patch.object(RUNNER, "run_engine", return_value=0),
            patch.object(RUNNER, "resolved_manifest", return_value={}),
            patch.object(RUNNER, "prepare_skill_dir", side_effect=lambda path, manifest: path),
            install as mocked,
        ):
            # root manifest は存在するファイルを指す（bootstrap 専用経路に入らないため）。
            # generate は root manifest の旧パスを書き換えるので、テストのソース自身ではなく一時ファイルを渡す。
            with _tmp("kit-update-generate-flag-") as base:
                manifest = base / "manifest.yaml"
                manifest.write_text(_root_manifest(), encoding="utf-8")
                assert RUNNER.main(["generate", "--root-manifest", str(manifest), *extra]) == 0
        return mocked

    implicit = run([])
    implicit.assert_called_once_with(None, skip_if_source_absent=True)
    explicit = run(["--update-skill-home", "/tmp/host-home-for-test"])
    explicit.assert_called_once_with("/tmp/host-home-for-test", skip_if_source_absent=False)


KIT_ONLY_ROOTS = (FOUNDATION_SKILL, Path(".agents/skills/agentic-workflow-engine"))


def _kit_only_plan(app: Path, clone: Path, work: Path, **kwargs) -> dict:
    """manifest.yaml の無いアプリに対する kit 本体のみの plan（overlay=None）。"""
    manifest = app / "manifest.yaml"
    if manifest.exists():
        manifest.unlink()
    return UPDATE._build_plan(
        app,
        clone,
        work,
        None,
        kit_revision=_revision(clone),
        kit_body_roots=kwargs.pop("kit_body_roots", KIT_ONLY_ROOTS),
        **kwargs,
    )


def test_kit_body_only_plan_syncs_kit_body_without_manifest() -> None:
    with _sandbox() as (app, clone, work, _):
        shutil.rmtree(work)  # manifest が無いので work は使わない
        plan = _kit_only_plan(app, clone, work)
        assert plan["scope"] == "kit_body_only"
        assert plan["baseline"] == "kit_body_only"
        assert plan["overlay_manifest_path"] is None and plan["overlay_manifest_sha256"] is None
        assert plan["catalog"] == [] and plan["split_roots"] == [] and plan["split_removed"] == []
        assert plan["orphan"] == [] and plan["rename_candidates"] == []
        assert plan["post_apply_check"] is False
        assert plan["changes"] and all(item["kind"] == "kit_body" for item in plan["changes"])
        assert not plan["blocking_issues"], plan["blocking_issues"]
        assert not work.exists(), "kit 本体のみの plan が work を作った"
        UPDATE._validate_plan(plan, app, plan["plan_digest"])
        UPDATE._apply_plan(plan)
        for root in KIT_ONLY_ROOTS:
            assert _read_tree(app / root) == _read_tree(clone / root)
        # 生成成果物・lock・manifest・Domain・updater は触らない。
        assert _text(app, "AGENTS.md") == "generated-v1\n"
        assert _text(app, "docs/spec.md") == "domain-owned\n"
        assert not (app / UPDATE.LOCK_PATH).exists()
        assert not (app / "manifest.yaml").exists()
        assert not (app / UPDATER_SKILL).exists()


def test_kit_body_only_warnings_do_not_block_and_flag_leftover_lock() -> None:
    with _sandbox() as (app, clone, work, _):
        plan = _kit_only_plan(app, clone, work)
        assert any("[kit_body_only]" in item for item in plan["warnings"]), plan["warnings"]
        assert not any("lock が残っています" in item for item in plan["warnings"]), plan["warnings"]
        assert not any("KU-SCOPE-001" in item for item in plan["warnings"]), plan["warnings"]
        assert plan["blocking_issues"] == []
    with _sandbox() as (app, clone, work, _):
        _write(app, UPDATE.LOCK_PATH, "version: 1\n")
        plan = _kit_only_plan(app, clone, work)
        assert any("lock が残っています" in item for item in plan["warnings"]), plan["warnings"]
        assert plan["blocking_issues"] == []
        assert (app / UPDATE.LOCK_PATH).read_text(encoding="utf-8") == "version: 1\n"


def test_kit_body_only_deletion_needs_delete_approval() -> None:
    with _sandbox() as (app, clone, work, _):
        scripts = _prepare_engine_app(app, clone)
        roots = (ENGINE_SCRIPTS,)
        blocked = _kit_only_plan(app, clone, work, kit_body_roots=roots)
        assert blocked["kit_body_removed"] == [f"{ENGINE_SCRIPTS}/extra.py"]
        assert "KU-ORPHAN-001" in blocked["blocking_issues"]
        keep = _kit_only_plan(app, clone, work, retirement="keep", kit_body_roots=roots)
        assert "KU-ORPHAN-001" in keep["blocking_issues"]
        assert (scripts / "extra.py").is_file()
        approved = _kit_only_plan(app, clone, work, retirement="delete", kit_body_roots=roots)
        assert not approved["blocking_issues"], approved["blocking_issues"]
        UPDATE._validate_plan(approved, app, approved["plan_digest"])
        UPDATE._apply_plan(approved)
        assert _read_tree(scripts) == _read_tree(clone / ENGINE_SCRIPTS)


def test_kit_body_only_apply_rejects_manifest_added_after_plan() -> None:
    with _sandbox() as (app, clone, work, _):
        plan = _kit_only_plan(app, clone, work)
        UPDATE._validate_plan(plan, app, plan["plan_digest"])
        _write(app, "manifest.yaml", _root_manifest())
        with _fails(UPDATE.UpdateError, "計画後に追加された manifest が受理された", "KU-PREIMAGE-001", exit_code=1):
            UPDATE._validate_plan(plan, app, plan["plan_digest"])


def test_kit_body_only_apply_rejects_non_kit_body_change_and_bad_scope() -> None:
    with _sandbox() as (app, clone, work, _):
        plan = _kit_only_plan(app, clone, work)
        injected = json.loads(json.dumps(plan))
        injected["changes"].append(
            {**_kit_body_change(Path("AGENTS.md"), "update"), "kind": "generated", "mode": "render"}
        )
        _tamper_plan(injected)
        with _fails(UPDATE.FatalUpdateError, "kit 本体のみの plan に生成成果物が混入した", "KU-SCOPE-001", exit_code=2):
            UPDATE._validate_plan(injected, app, injected["plan_digest"])
        forged = json.loads(json.dumps(plan))
        forged["scope"] = "other"
        _tamper_plan(forged)
        with _fails(UPDATE.FatalUpdateError, "不正な scope が受理された", "KU-SCOPE-001", exit_code=2):
            UPDATE._validate_plan(forged, app, forged["plan_digest"])


def test_kit_body_only_transaction_skips_check_and_gate_but_updates_host() -> None:
    with _sandbox() as (app, clone, work, base):
        (app / "bin/quality-gate").unlink()  # quality gate が無くても適用できる
        host = _old_host(base)
        plan = _kit_only_plan(app, clone, work)
        with (
            _host_home(host),
            patch.object(UPDATE, "_run_post_apply_check", side_effect=AssertionError("check に進んだ")),
            patch.object(UPDATE, "_run_application_validation", side_effect=AssertionError("gate に進んだ")),
        ):
            UPDATE._apply_transaction(plan)
        assert _read_tree(app / FOUNDATION_SKILL) == _read_tree(clone / FOUNDATION_SKILL)
        assert _text(host, "agentic-workflow-update/SKILL.md") == _text(clone, UPDATER_SKILL / "SKILL.md")
        assert not (app / "manifest.yaml").exists()
        assert not (app / UPDATE.LOCK_PATH).exists()


def test_kit_body_only_cli_plan_and_apply_without_manifest() -> None:
    with _sandbox() as (app, clone, _work, base):
        (app / "manifest.yaml").unlink()
        host = base / "host"
        plan_file = base / "plan.json"
        cli_work = base / "cli-work"
        fetched = {"clone_root": str(clone), "sha": _revision(clone)}
        with (
            patch.object(UPDATE, "KIT_BODY_ROOTS", (ENGINE_SCRIPTS,)),
            patch.object(UPDATE, "_fetch_kit", return_value=fetched),
            _host_home(host),
        ):
            plan_args = [
                "plan",
                "--app-root", str(app),
                "--clone-root", str(clone),
                "--work-root", str(cli_work),
                "--plan-file", str(plan_file),
            ]
            assert UPDATE.main(plan_args) == 0
            plan = json.loads(plan_file.read_text(encoding="utf-8"))
            assert plan["scope"] == "kit_body_only"
            apply_args = [
                "apply",
                "--app-root", str(app),
                "--plan-file", str(plan_file),
                "--approve-plan", plan["plan_digest"],
            ]
            assert UPDATE.main(apply_args) == 0
        assert _read_tree(app / ENGINE_SCRIPTS) == _read_tree(clone / ENGINE_SCRIPTS)
        assert (host / "agentic-workflow-update/SKILL.md").is_file()
        assert not (app / "manifest.yaml").exists()
        assert not cli_work.exists()


LEGACY_SEED = ".agents/skills/foo/config.yaml"
LEGACY_SEED_OLD = ".cursor/skills/foo/config.yaml"
LEGACY_BLUEPRINT = "APP_DESIGN_BESTPRACTICE.md"


def _legacy_sandbox():
    """seed の出力（.agents/skills/foo/config.yaml）を持つ manifest と、旧配置の利用者ファイルを用意する。"""
    return _sandbox(
        outputs=[("AGENTS.md", "render", None), (LEGACY_SEED, "seed", None)],
        candidate_updates={"AGENTS.md": "generated-v2\n", LEGACY_SEED: "default\n"},
    )


def _write_legacy_app(app: Path) -> None:
    _write(app, LEGACY_SEED_OLD, "user-edit\n")
    _write(app, f".cursor/docs/{LEGACY_BLUEPRINT}", "blueprint\n")
    _write(app, ".cursor/docs/AI_AGENT_UNIFIED_DESIGN.md", "upstream-old\n")
    _write(app, ".cursor/skills/agentic-workflow-foundation/old.py", "old\n")
    _write(app, ".cursor/skills/agentic-workflow-engine/scripts/old.py", "old\n")


def test_legacy_user_files_move_and_old_kit_body_is_removed() -> None:
    with _legacy_sandbox() as (app, clone, work, _):
        _write_legacy_app(app)
        plan = _plan(app, clone, work)
        assert {(item["old"], item["new"]) for item in plan["legacy_moves"]} == {
            (LEGACY_SEED_OLD, LEGACY_SEED),
            (f".cursor/docs/{LEGACY_BLUEPRINT}", f".agents/docs/{LEGACY_BLUEPRINT}"),
        }, plan["legacy_moves"]
        assert sorted(plan["legacy_removed"]) == [
            ".cursor/docs/AI_AGENT_UNIFIED_DESIGN.md",
            ".cursor/skills/agentic-workflow-engine/scripts/old.py",
            ".cursor/skills/agentic-workflow-foundation/old.py",
        ]
        # 旧配置の kit 本体は二重読み込みになるため、keep では収束しない。
        assert "KU-ORPHAN-001" in plan["blocking_issues"]
        keep = _plan(app, clone, work, retirement="keep")
        assert "KU-ORPHAN-001" in keep["blocking_issues"]
        assert not any(
            item["action"] == "delete" and item["path"] in plan["legacy_removed"]
            for item in keep["changes"]
        )

        approved = _plan(app, clone, work, retirement="delete")
        assert not approved["blocking_issues"], approved["blocking_issues"]
        UPDATE._validate_plan(approved, app, approved["plan_digest"])
        UPDATE._apply_plan(approved)
        assert _text(app, LEGACY_SEED) == "user-edit\n"
        assert _text(app, f".agents/docs/{LEGACY_BLUEPRINT}") == "blueprint\n"
        for gone in (
            LEGACY_SEED_OLD,
            f".cursor/docs/{LEGACY_BLUEPRINT}",
            ".cursor/docs/AI_AGENT_UNIFIED_DESIGN.md",
            ".cursor/skills/agentic-workflow-foundation/old.py",
            ".cursor/skills/agentic-workflow-engine/scripts/old.py",
        ):
            assert not (app / gone).exists(), gone
        # 上流設計書の新配置は kit 本体の同期の責務で、移行は作らない。
        assert not (app / ".agents/docs/AI_AGENT_UNIFIED_DESIGN.md").exists()
        assert _text(app, "AGENTS.md") == "generated-v2\n"


def test_legacy_conflict_keeps_old_file_and_warns() -> None:
    with _legacy_sandbox() as (app, clone, work, _):
        _write(app, LEGACY_SEED_OLD, "old-edit\n")
        _write(app, LEGACY_SEED, "new-edit\n")
        plan = _plan(app, clone, work)
        assert plan["legacy_moves"] == []
        assert any(
            "KU-LEGACY-001" in item and LEGACY_SEED_OLD in item and "両方" in item
            for item in plan["warnings"]
        ), plan["warnings"]
        assert not plan["blocking_issues"], plan["blocking_issues"]
        UPDATE._validate_plan(plan, app, plan["plan_digest"])
        UPDATE._apply_plan(plan)
        assert _text(app, LEGACY_SEED) == "new-edit\n"
        assert _text(app, LEGACY_SEED_OLD) == "old-edit\n"


def test_legacy_residue_and_runtime_warnings() -> None:
    with _legacy_sandbox() as (app, clone, work, _):
        _write(app, ".cursor/skills/custom/SKILL.md", "user skill\n")
        _write(app, ".cursor/.tracking/tracker-C1.md", "tracker\n")
        plan = _plan(app, clone, work)
        warnings = "\n".join(plan["warnings"])
        assert ".cursor/skills/ に" in warnings and ".cursor/skills/custom/SKILL.md" in warnings, warnings
        assert ".cursor/.tracking/" in warnings and ".agents/.tracking/" in warnings, warnings
        assert not plan["blocking_issues"], plan["blocking_issues"]
        UPDATE._apply_plan(plan)
        # 警告だけで、利用者のスキルと runtime には触れない。
        assert _text(app, ".cursor/skills/custom/SKILL.md") == "user skill\n"
        assert _text(app, ".cursor/.tracking/tracker-C1.md") == "tracker\n"
    with _legacy_sandbox() as (app, clone, work, _):
        plan = _plan(app, clone, work)
        assert not any("KU-LEGACY-001" in item for item in plan["warnings"]), plan["warnings"]


def test_legacy_changes_must_match_recorded_plan() -> None:
    with _legacy_sandbox() as (app, clone, work, _):
        _write_legacy_app(app)
        _write(app, ".cursor/skills/custom/SKILL.md", "user skill\n")
        plan = _plan(app, clone, work, retirement="delete")

        def forged(path: str, action: str, **fields) -> dict:
            clone_plan = json.loads(json.dumps(plan))
            clone_plan["changes"].append(
                {**_kit_body_change(Path(path), action), "kind": "legacy", "mode": "legacy", **fields}
            )
            return _tamper_plan(clone_plan)

        unrecorded = forged(".cursor/skills/custom/SKILL.md", "delete")
        with _fails(UPDATE.UpdateError, "記録のない旧配置の削除が受理された", "KU-LEGACY-001"):
            UPDATE._validate_plan(unrecorded, app, unrecorded["plan_digest"])
        outside = forged("docs/spec.md", "delete")
        with _fails(UPDATE.UpdateError, "旧配置の外の legacy 変更が受理された", "KU-SCOPE-001"):
            UPDATE._validate_plan(outside, app, outside["plan_digest"])
        into_kit = forged(f"{FOUNDATION_SKILL}/scripts/x.py", "add")
        with _fails(UPDATE.UpdateError, "kit 本体の新配置への legacy 変更が受理された", "KU-KITBODY-001"):
            UPDATE._validate_plan(into_kit, app, into_kit["plan_digest"])
        wrong_pair = json.loads(json.dumps(plan))
        wrong_pair["legacy_moves"].append({"old": ".cursor/skills/custom/SKILL.md", "new": "docs/spec.md"})
        _tamper_plan(wrong_pair)
        with _fails(UPDATE.UpdateError, "対応の合わない移動が受理された", "KU-LEGACY-001"):
            UPDATE._validate_plan(wrong_pair, app, wrong_pair["plan_digest"])
        UPDATE._validate_plan(plan, app, plan["plan_digest"])


def test_legacy_kit_body_only_plan_removes_old_mirror_only() -> None:
    with _sandbox() as (app, clone, work, _):
        shutil.rmtree(work)
        _write(app, ".cursor/skills/agentic-workflow-foundation/old.py", "old\n")
        _write(app, LEGACY_SEED_OLD, "user-edit\n")
        blocked = _kit_only_plan(app, clone, work)
        assert blocked["legacy_moves"] == []
        assert blocked["legacy_removed"] == [".cursor/skills/agentic-workflow-foundation/old.py"]
        assert "KU-ORPHAN-001" in blocked["blocking_issues"]
        plan = _kit_only_plan(app, clone, work, retirement="delete")
        assert not plan["blocking_issues"], plan["blocking_issues"]
        UPDATE._validate_plan(plan, app, plan["plan_digest"])
        UPDATE._apply_plan(plan)
        assert not (app / ".cursor/skills/agentic-workflow-foundation/old.py").exists()
        # manifest が無いと seed の所有が分からないため、利用者ファイルは動かさず警告だけにする。
        assert _text(app, LEGACY_SEED_OLD) == "user-edit\n"


def main() -> int:
    tests = (
        ("kit body only plan", test_kit_body_only_plan_syncs_kit_body_without_manifest),
        ("kit body only warnings", test_kit_body_only_warnings_do_not_block_and_flag_leftover_lock),
        ("kit body only retirement", test_kit_body_only_deletion_needs_delete_approval),
        ("kit body only manifest appears", test_kit_body_only_apply_rejects_manifest_added_after_plan),
        ("kit body only scope tampering", test_kit_body_only_apply_rejects_non_kit_body_change_and_bad_scope),
        ("kit body only transaction", test_kit_body_only_transaction_skips_check_and_gate_but_updates_host),
        ("kit body only cli", test_kit_body_only_cli_plan_and_apply_without_manifest),
        ("public fetch contract", test_public_fetch_contract),
        ("consumer plan and apply", test_consumer_plan_and_apply_sync_kit_body_except_updater),
        ("empty kit body roots", test_empty_kit_body_roots_leave_kit_body_untouched),
        ("kit body add update delete", test_kit_body_add_update_delete_and_mode),
        ("kit body deletion needs delete", test_kit_body_deletion_without_delete_approval_cannot_apply),
        ("kit body excludes updater", test_kit_body_never_includes_updater_or_outside_roots),
        ("personal-skills excluded from mirror", test_personal_skills_are_excluded_from_foundation_mirror),
        ("personal-skills regular file excluded", test_personal_skills_regular_file_is_excluded_from_foundation_mirror),
        ("legacy updater warns", test_legacy_updater_in_app_still_warns_and_is_untouched),
        ("kit body catalog roots", test_kit_body_catalog_rejects_kit_roots),
        ("kit body clone root missing", test_kit_body_clone_root_missing_is_fatal),
        ("kit body bytecode and symlink", test_kit_body_ignores_bytecode_and_rejects_symlinks),
        ("kit body plan roots", test_plan_kit_body_changes_must_stay_inside_plan_roots),
        ("kit body mirror work", test_mirror_kit_body_makes_work_equal_to_clone),
        ("split follows work", test_split_output_follows_work_result_not_clone),
        ("split subdirectory", test_split_output_directory_with_subdirectory_is_a_plan_failure),
        ("split without work output", test_split_without_work_output_is_not_compared),
        ("plan schema v3 lock v1", test_plan_schema_v3_and_lock_stays_v1),
        ("legacy move and kit body removal", test_legacy_user_files_move_and_old_kit_body_is_removed),
        ("legacy conflict keeps both", test_legacy_conflict_keeps_old_file_and_warns),
        ("legacy residue warnings", test_legacy_residue_and_runtime_warnings),
        ("legacy plan tampering", test_legacy_changes_must_match_recorded_plan),
        ("legacy kit body only", test_legacy_kit_body_only_plan_removes_old_mirror_only),
        ("post apply check", test_post_apply_check_runs_check_only_in_app),
        ("post apply check failure", test_post_apply_check_failure_restores_app_and_leaves_host),
        ("post apply check order", test_post_apply_check_runs_before_gate_and_host),
        ("install update skill skip", test_install_update_skill_skips_only_when_source_absent_and_implicit),
        ("generate skip flag", test_generate_passes_skip_flag_only_without_explicit_host),
        ("lock without agents dir", test_plan_creates_root_lock_when_agents_directory_is_absent),
        ("resolved catalog", test_resolved_catalog_applies_overlay_features),
        ("split mode catalog", test_split_mode_is_not_in_catalog_and_blueprint_is_denied),
        ("initial adopt", test_initial_adopt_does_not_infer_orphans),
        ("lock orphan", test_lock_catalog_detects_removed_managed_output),
        ("retire keep", test_retire_keep_leaves_file_and_drops_lock),
        ("retire delete", test_retire_delete_removes_only_former_managed_file),
        ("retire rename", test_retire_delete_renames_by_removing_old_path_only),
        ("retire without targets", test_retire_without_targets_is_fatal),
        ("split index paths", test_split_index_paths_come_only_from_split_outputs),
        ("render to split transfer", test_render_to_split_transfer_is_not_orphan),
        ("transaction gate failure", test_transaction_gate_failure_restores_app_and_leaves_host),
        ("transaction host failure", test_transaction_host_stage_failure_restores_app_and_host),
        ("transaction host lock failure", test_transaction_host_lock_failure_is_update_error),
        ("budget thresholds from seed", test_budget_thresholds_come_from_seed_only),
        ("transaction success", test_transaction_success_commits_app_and_host),
        ("missing manifest reaches fetch", test_missing_manifest_reaches_fetch_as_kit_body_only),
        ("explicit or unusable overlay", test_explicit_or_unusable_overlay_still_stops_before_fetch),
        ("malformed overlay preflight", test_malformed_overlay_stops_before_fetch),
        ("preflight tab only in block scalar", test_preflight_allows_tab_only_inside_block_scalar),
        ("preflight comment with pipe is not a header", test_preflight_comment_pipe_is_not_block_header),
        ("preflight block body indent and tab-only lines", test_preflight_block_scalar_body_indent_and_tab_only_lines),
        ("divergent external overlay", test_divergent_external_overlay_stops_before_fetch),
        ("same digest overlay", test_same_digest_overlay_copies_work_tree_only),
        ("plan digest and preimage", test_plan_digest_and_preimage_reject_unapproved_apply),
        ("dirty clone updater", test_dirty_clone_updater_is_rejected_after_plan),
        ("root separation", test_root_separation_rejects_app_overlap),
        ("domain mode change", test_domain_path_mode_change_is_blocked),
        ("apply lock symlink", test_apply_lock_does_not_follow_symlink),
        ("unchanged catalog recheck", test_unchanged_catalog_is_rechecked_at_apply),
        ("tampered deny path", test_tampered_plan_cannot_apply_denied_path),
        ("fatal input contract", test_schema_mismatch_and_bad_relative_path_are_fatal),
        ("ephemeral symlink", test_ephemeral_cleanup_rejects_symlink_root),
        ("host source symlink", test_host_source_symlink_is_rejected),
        ("host lock", test_host_lock_rejects_symlink_and_serializes),
        ("missing step docs", test_worker_contract_missing_step_docs_is_exit_2),
        ("malformed plan schema", test_malformed_plan_root_is_exit_2),
        ("owned temp cleanup", test_owned_temp_cleanup_requires_marker),
        ("subprocess diagnostics", test_subprocess_error_keeps_exit_and_stderr),
        ("candidate validation audit scope", test_candidate_validation_scopes_seed_audit),
        ("candidate validation rehearsal", test_candidate_validation_rehearses_existing_seed),
        ("worker contract work root", test_worker_contract_uses_work_root_and_exit_boundaries),
        ("skill contract", test_skill_contract_mirrors_kit_body_except_updater),
        ("host install and check", test_host_install_and_check_do_not_update_host),
        ("generate host flags", test_generate_host_flags),
        ("fresh clone bootstrap", test_fresh_clone_bootstrap_installs_host_updater),
    )
    for label, test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            print(f"[test_kit_update] FAIL: {label}: {exc}", file=sys.stderr)
            return 1
        print(f"[test_kit_update] PASS: {label}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
