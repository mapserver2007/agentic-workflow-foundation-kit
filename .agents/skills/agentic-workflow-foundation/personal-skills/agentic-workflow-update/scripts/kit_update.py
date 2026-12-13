#!/usr/bin/env python3
"""適用済みアプリへ agentic-workflow-foundation-kit を安全に更新する。"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import re
from pathlib import Path
from typing import Any, Iterable

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
from host_install import (  # noqa: E402
    HostInstallError,
    HostInstallResult,
    commit_host_updater,
    host_install_lock,
    restore_host_updater,
    stage_host_updater,
)


# plan の schema（v2 で kit_body / split の change kind と warnings を追加、v3 で legacy の change kind と
# legacy_moves / legacy_removed を追加）。
# plan は同一版の updater が生成して消費する一時ファイルなので、版は plan だけを上げる。
# lock は旧版 host updater が v2 を読めないため v1 のまま据え置く。
SCHEMA_VERSION = 3
LOCK_SCHEMA_VERSION = 1
# plan の適用範囲。full は kit 本体 + 生成成果物 + split + lock（root manifest.yaml が必要）。
# kit_body_only は root manifest.yaml が無いアプリ向けで、kit 本体のミラー同期だけを行う。
# 読み取り側は scope が無い plan を full として扱う（plan へは書き戻さない）。
SCOPE_FULL = "full"
SCOPE_KIT_BODY_ONLY = "kit_body_only"
LOCK_PATH = Path("kit-update.lock.yaml")
DEFAULT_CLONE_ROOT = Path("/tmp/agentic-workflow-foundation-kit")
DEFAULT_WORK_ROOT = Path("/tmp/work")
OWNED_ROOT_MARKER = ".agentic-workflow-update-owned"
DENY_EXACT = {
    Path("init.yaml"),
    Path("manifest.yaml"),
    # プロジェクトが選ぶ技術ブループリント（init.yaml の tech_stack_design.filename）。
    # 更新で自動上書きすると、全プロジェクトの tech_contract の fingerprint が stale になるため、
    # プロジェクト管理のファイルとして扱う。
    Path(".agents/docs/APP_DESIGN_BESTPRACTICE.md"),
    Path("docs/DECISIONS.md"),
    Path("docs/GOTCHAS.md"),
    Path("docs/spec.md"),
    Path("docs/architecture.md"),
    Path("docs/api.md"),
    Path("docs/data-models.md"),
    Path("docs/coding-standards.md"),
    Path("docs/workflows.md"),
    Path(".agents/skills/campaign-cleanup/config.yaml"),
    Path(".agents/skills/workflow-orchestrator/config.yaml"),
    Path(".agents/skills/deep-thinking/config.yaml"),
    Path(".agents/skills/requirement-analysis/config.yaml"),
    Path(".agents/skills/cross-repository-knowledge-link/config.json"),
}
DENY_PREFIXES = (
    Path("docs/spec"),
    Path("docs/agent-tasks/reports"),
    Path("docs/agent-tasks/reviews"),
)
# kit 本体: clone との直接比較でミラー同期する（上書きと、clone に無いファイルの削除）。
# 生成物（render / marker / split）はここに置けない。
KIT_BODY_ROOTS = (
    Path(".agents/skills/agentic-workflow-foundation"),
    Path(".agents/skills/agentic-workflow-engine"),
    Path(".agents/docs/AI_AGENT_UNIFIED_DESIGN.md"),
    Path(".agents/docs/AI_BUSINESS_AGENT_SUITE.md"),
)
# host 個人スキルの配布元（kit の clone 内の正本）。foundation の内側にあるが、対象アプリへはミラーしない。
PERSONAL_SKILLS_ROOT = Path(".agents/skills/agentic-workflow-foundation/personal-skills")
UPDATER_SOURCE = PERSONAL_SKILLS_ROOT / "agentic-workflow-update"
# 旧配置（kit リポジトリ直下のスキル）。対象アプリに残っている場合の警告用に残す。
LEGACY_UPDATER = Path(".agents/skills/agentic-workflow-update")
# 共通層が .cursor/ から .agents/ へ移る前の配置。対象アプリに残っている場合の警告用に残す。
LEGACY_CURSOR_UPDATER = Path(".cursor/skills/agentic-workflow-update")
# 同期も削除もしない（host 個人スキルとして配置する前提。対象アプリには置かない）。
EXCLUDED = (
    LEGACY_UPDATER,
    LEGACY_CURSOR_UPDATER,
    PERSONAL_SKILLS_ROOT,
)
# 共通層の移行（.cursor/{skills,docs} -> .agents/{skills,docs}）。
# .cursor/.tracking と .cursor/.artifacts は進行中 campaign の runtime のため、移さず警告だけにする。
LEGACY_LAYER_RENAMES = (
    (Path(".cursor/skills"), Path(".agents/skills")),
    (Path(".cursor/docs"), Path(".agents/docs")),
)
LEGACY_RUNTIME_DIRS = (Path(".cursor/.tracking"), Path(".cursor/.artifacts"))
# 旧配置に残る kit 本体のミラー。新配置のミラーと二重にスキルが読み込まれるため、削除対象にする。
LEGACY_KIT_BODY_ROOTS = (
    Path(".cursor/skills/agentic-workflow-foundation"),
    Path(".cursor/skills/agentic-workflow-engine"),
    Path(".cursor/docs/AI_AGENT_UNIFIED_DESIGN.md"),
    Path(".cursor/docs/AI_BUSINESS_AGENT_SUITE.md"),
)
# 旧 .cursor/docs/ 直下のうち、kit 本体の上流設計書（利用者のブループリントではない）。
UPSTREAM_DOC_NAMES = frozenset({"AI_AGENT_UNIFIED_DESIGN.md", "AI_BUSINESS_AGENT_SUITE.md"})
FOUNDATION_ROOT = Path(".agents/skills/agentic-workflow-foundation")
POST_APPLY_RUNNER = FOUNDATION_ROOT / "scripts/run_resolved_engine.py"
IGNORED_DIR_NAMES = {"__pycache__"}
IGNORED_SUFFIXES = (".pyc",)


class UpdateError(RuntimeError):
    """ユーザーが修正可能な updater エラー。"""

    exit_code = 1


class FatalUpdateError(UpdateError):
    """入力不備または契約違反による致命的な updater エラー。"""

    exit_code = 2


class CommandUpdateError(UpdateError):
    """子プロセスの終了コードと診断情報を保持する updater エラー。"""

    def __init__(self, message: str, exit_code: int) -> None:
        super().__init__(message)
        self.exit_code = 2 if exit_code == 2 else 1


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _safe_rel(value: str | Path) -> Path:
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or str(path) in ("", "."):
        raise FatalUpdateError(f"KU-SCOPE-001: 不正な相対パスです: {value}")
    return path


def _safe_target(root: Path, rel: str | Path) -> Path:
    relative = _safe_rel(rel)
    target = (root / relative).resolve(strict=False)
    root_real = root.resolve()
    if os.path.commonpath((str(root_real), str(target))) != str(root_real):
        raise UpdateError(f"KU-SCOPE-001: root 外のパスです: {relative}")
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise UpdateError(f"KU-SCOPE-001: symlink 経由の同期を拒否しました: {relative}")
    return root / relative


def _contains(parent: Path, child: Path) -> bool:
    parent_real = parent.resolve(strict=False)
    child_real = child.resolve(strict=False)
    return os.path.commonpath((str(parent_real), str(child_real))) == str(parent_real)


def _validate_root_separation(
    app_root: Path,
    clone_root: Path,
    work_root: Path,
    plan_file: Path | None,
) -> None:
    pairs = (
        ("app_root", app_root, "clone_root", clone_root),
        ("app_root", app_root, "work_root", work_root),
        ("clone_root", clone_root, "work_root", work_root),
    )
    for left_name, left, right_name, right in pairs:
        if _contains(left, right) or _contains(right, left):
            raise FatalUpdateError(
                f"KU-SCOPE-001: {left_name} と {right_name} は相互に包含できません: "
                f"{left.resolve(strict=False)} / {right.resolve(strict=False)}"
            )
    if plan_file is not None and _contains(app_root, plan_file):
        raise FatalUpdateError(
            f"KU-SCOPE-001: plan file は対象アプリ外に置いてください: {plan_file}"
        )


def _tree_digest(root: Path) -> str:
    if not root.is_dir() or root.is_symlink():
        raise UpdateError(f"KU-HOST-001: updater 正本が通常ディレクトリではありません: {root}")
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if "__pycache__" in relative.parts or path.name.endswith(".pyc"):
            continue
        if path.is_symlink():
            raise UpdateError(f"KU-SCOPE-001: updater 正本に symlink が含まれています: {relative}")
        if not path.is_file():
            continue
        digest.update(str(relative).encode("utf-8"))
        digest.update(b"\0")
        digest.update(f"{_mode(path):04o}".encode("ascii"))
        digest.update(b"\0")
        digest.update(bytes.fromhex(_sha256(path)))
    return digest.hexdigest()


@contextlib.contextmanager
def _app_apply_lock(app_root: Path):
    lock_id = hashlib.sha256(str(app_root.resolve()).encode("utf-8")).hexdigest()[:24]
    lock_path = Path(tempfile.gettempdir()) / f"agentic-workflow-update-{lock_id}.lock"
    flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        raise FatalUpdateError(
            f"KU-PREIMAGE-001: apply lock を安全に開けません: {lock_path}"
        ) from exc
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise UpdateError(
                f"KU-PREIMAGE-001: 対象アプリに別の apply が進行中です: {app_root}"
            ) from exc
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()} {app_root.resolve()}\n".encode("utf-8"))
        os.fsync(fd)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _resolve_overlay_path(app_root: Path, explicit: str | None) -> Path | None:
    """overlay のパスを返す。None は kit 本体のみの plan（アプリに manifest.yaml が無い）。

    None になるのは、`--root-manifest` 未指定で、アプリ直下に manifest.yaml が存在しない
    （壊れた symlink も存在とみなす）ときだけ。明示指定したパスの欠落は従来どおり致命的エラー。
    """
    raw = Path(explicit).expanduser() if explicit else app_root / "manifest.yaml"
    if not explicit and not os.path.lexists(raw):
        return None
    if raw.is_symlink():
        raise FatalUpdateError("KU-OVERLAY-001: root manifest が symlink です")
    path = raw.resolve(strict=False)
    if not path.is_file():
        raise FatalUpdateError(f"KU-OVERLAY-001: root manifest がありません: {path}")
    return path


def _assert_overlay_matches_app_manifest(app_root: Path, overlay_path: Path) -> None:
    """overlay SoT はアプリ直下の manifest.yaml だけとする。

    同一パス、または sha256 が一致するコピーだけを許可する。
    アプリの manifest へは書き戻さない。
    """
    app_manifest = app_root / "manifest.yaml"
    if app_manifest.is_symlink() or not app_manifest.is_file():
        raise FatalUpdateError("KU-OVERLAY-001: アプリの manifest.yaml がありません")
    if overlay_path.resolve() == app_manifest.resolve():
        return
    if _sha256(overlay_path) == _sha256(app_manifest):
        return
    raise FatalUpdateError(
        "KU-OVERLAY-001: 外部 overlay はアプリの manifest.yaml と"
        "同一パスまたは同一内容のときだけ使えます"
    )


def _strip_yaml_comment(line: str) -> str:
    """引用符の外にある `#` 以降を除去する（genlib の _strip_inline_comment と同じ規則）。"""
    out: list[str] = []
    quote: str | None = None
    prev = ""
    for ch in line:
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
            out.append(ch)
        elif ch == "#" and (prev == "" or prev.isspace()):
            break
        else:
            out.append(ch)
        prev = ch
    return "".join(out).rstrip()


def _is_block_scalar_header(raw: str) -> bool:
    """コメントを除いた行がブロックスカラーのヘッダー（`|` `|-` `|+`）で終わるかを返す。

    コメント行（`# example: |`）や、コメント内の `|` はヘッダーとみなさない。
    """
    code = _strip_yaml_comment(raw.lstrip(" "))
    return re.search(r"(?:^|[:\-]\s+)\|[+-]?$", code) is not None


def _preflight_overlay(path: Path) -> None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise FatalUpdateError(f"KU-OVERLAY-001: root manifest を読めません: {path}") from exc
    if not text.strip():
        raise FatalUpdateError(f"KU-OVERLAY-001: root manifest が空です: {path}")
    top_level = []
    # ブロックスカラー（`|` `|-` `|+`）本体の生タブは内容（Makefile レシピ等）として正規。
    # ローダ（genlib）と emitter も保持するため、タブ検査だけを本体行で免除する。
    block_header_indent: int | None = None
    # 本体幅は最初の非空本文行で確定する（ローダ genlib と同じ規則）。
    block_body_indent: int | None = None
    for raw in text.splitlines():
        indent = len(raw) - len(raw.lstrip(" "))
        in_block_body = False
        if block_header_indent is not None:
            if not raw.strip():
                # 空白のみの本文行はローダが空行として扱い、タブが失われるため拒否する。
                if "\t" in raw:
                    raise FatalUpdateError(
                        f"KU-OVERLAY-001: ブロックスカラーの空白のみの行にタブは使用できません: {path}"
                    )
                in_block_body = True
            elif indent > block_header_indent:
                if block_body_indent is None:
                    block_body_indent = indent
                # 本体幅より浅い行は、ローダがブロックを終えて不正な構文として後で拒否する。
                # fetch 前に止めるため、ここで拒否する。
                if indent < block_body_indent:
                    raise FatalUpdateError(
                        f"KU-OVERLAY-001: ブロックスカラー本文の幅より浅い行があります: {path}"
                    )
                in_block_body = True
            else:
                block_header_indent = None
                block_body_indent = None
        if "\t" in raw and not in_block_body:
            raise FatalUpdateError(
                f"KU-OVERLAY-001: ブロックスカラー外のタブは使用できません: {path}"
            )
        if not in_block_body and _is_block_scalar_header(raw):
            block_header_indent = indent
            block_body_indent = None
        if indent % 2 != 0:
            raise FatalUpdateError(
                f"KU-OVERLAY-001: indentation は半角スペース2単位です: {path}"
            )
        line = raw.strip()
        if not line or line.startswith("#") or line == "---":
            continue
        if re.search(r":\s*[\[{](?![\]}]\s*(?:#.*)?$)", line):
            raise FatalUpdateError(
                f"KU-OVERLAY-001: 未完了または非対応のflow styleです: {path}"
            )
        if len(raw) == len(raw.lstrip(" ")) and re.match(r"^[^:#]+:", line):
            top_level.append(line)
    if not top_level:
        raise FatalUpdateError(f"KU-OVERLAY-001: root manifest が mapping ではありません: {path}")


def _load_manifest(path: Path, kit_root: Path) -> dict[str, Any]:
    engine_path = kit_root / ".agents/skills/agentic-workflow-engine/scripts/genlib.py"
    if not engine_path.is_file():
        raise UpdateError(f"KU-SCOPE-001: engine genlib.py がありません: {engine_path}")
    module_name = f"kit_update_genlib_{hash(engine_path)}"
    spec = importlib.util.spec_from_file_location(module_name, engine_path)
    if spec is None or spec.loader is None:
        raise UpdateError("KU-SCOPE-001: manifest loader を読み込めません")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        value = module.load_manifest(str(path))
    except Exception as exc:  # noqa: BLE001
        raise UpdateError(f"KU-OVERLAY-001: manifest を読み込めません: {path}") from exc
    if not isinstance(value, dict):
        raise UpdateError(f"KU-OVERLAY-001: manifest が mapping ではありません: {path}")
    return value


def _catalog_from_manifest(manifest: dict[str, Any]) -> dict[Path, dict[str, Any]]:
    """updater が管理する出力（render と marker）だけを返す。

    seed と split は含めない（読み飛ばす）。`mode: split` の出力ディレクトリ（`docs/tech-stack/`）と
    索引は、consumer 側の `run_resolved_engine.py generate` が生成する。consumer ごとにブループリントが
    異なり、updater 側で期待ファイル集合を事前に出せないため、updater の対象外とする。
    """
    result: dict[Path, dict[str, Any]] = {}
    for output in manifest.get("outputs") or []:
        if not isinstance(output, dict) or not isinstance(output.get("path"), str):
            raise FatalUpdateError("KU-SCOPE-001: outputs[] の path が不正です")
        mode = output.get("mode", "render")
        if mode not in {"render", "marker"}:
            continue
        rel = _safe_rel(output["path"])
        if _in_roots(rel, KIT_BODY_ROOTS + EXCLUDED):
            raise FatalUpdateError(
                f"KU-KITBODY-001: kit 本体の範囲を output catalog に含められません: {rel}"
            )
        if rel == LOCK_PATH:
            raise FatalUpdateError(f"KU-SCOPE-001: lock path を output catalog に含められません: {rel}")
        result[rel] = {"path": str(rel), "mode": mode}
    return result


def _split_index_paths(manifest: dict[str, Any]) -> set[Path]:
    """`mode: split` の索引のパス。

    split の出力は updater の対象外（consumer 側の generate が生成する）。ただし、以前の kit では
    同じパスが `render` で、旧 lock の catalog に残っていることがある。所有が render から split へ
    移っただけなので、orphan（削除・rename の候補）にしない。
    """
    result: set[Path] = set()
    for output in manifest.get("outputs") or []:
        if (
            isinstance(output, dict)
            and output.get("mode") == "split"
            and isinstance(output.get("index_path"), str)
        ):
            result.add(_safe_rel(output["index_path"]))
    return result


def _seed_paths_from_manifest(manifest: dict[str, Any]) -> set[Path]:
    result: set[Path] = set()
    for output in manifest.get("outputs") or []:
        if (
            isinstance(output, dict)
            and isinstance(output.get("path"), str)
            and output.get("mode", "render") == "seed"
        ):
            result.add(_safe_rel(output["path"]))
    return result


def _copy_app(app_root: Path, work_root: Path) -> None:
    if work_root.exists() or work_root.is_symlink():
        raise UpdateError(f"KU-SCOPE-001: work root が既に存在します: {work_root}")

    def ignore(path: str, names: list[str]) -> set[str]:
        ignored = {".git", "__pycache__"}
        return {name for name in names if name in ignored or name.endswith(".pyc")}

    shutil.copytree(app_root, work_root, symlinks=True, ignore=ignore)


def _prepare_work_tree(
    app_root: Path,
    overlay_path: Path,
    work_root: Path,
) -> None:
    _copy_app(app_root, work_root)
    target = work_root / "manifest.yaml"
    if target.is_symlink():
        raise UpdateError("KU-SCOPE-001: 一時作業ツリーの manifest.yaml が symlink です")
    target.parent.mkdir(parents=True, exist_ok=True)
    if overlay_path.resolve() != (app_root / "manifest.yaml").resolve():
        shutil.copy2(overlay_path, target)


def _run(command: list[str], cwd: Path, env: dict[str, str] | None = None) -> None:
    result = subprocess.run(
        command, cwd=str(cwd), capture_output=True, text=True, env=env
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        summary = detail[-1] if detail else "出力なし"
        raise CommandUpdateError(
            f"生成または検証に失敗しました (exit {result.returncode}): {summary}",
            result.returncode,
        )


def _load_resolved_manifest(
    seed_manifest: Path,
    root_manifest: Path,
    kit_root: Path,
) -> dict[str, Any]:
    runner_path = kit_root / ".agents/skills/agentic-workflow-foundation/scripts/run_resolved_engine.py"
    engine_dir = kit_root / ".agents/skills/agentic-workflow-engine/scripts"
    foundation_dir = kit_root / ".agents/skills/agentic-workflow-foundation/scripts"
    if not runner_path.is_file() or not engine_dir.is_dir() or not foundation_dir.is_dir():
        raise FatalUpdateError("KU-OVERLAY-001: resolved manifest の実行基盤がありません")
    old_sys_path = list(sys.path)
    sys.path[:0] = [str(foundation_dir), str(engine_dir)]
    try:
        module_name = f"kit_update_resolver_{abs(hash(runner_path))}"
        spec = importlib.util.spec_from_file_location(module_name, runner_path)
        if spec is None or spec.loader is None:
            raise FatalUpdateError("KU-OVERLAY-001: resolved manifest loader を読み込めません")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        value = module.resolved_manifest(str(seed_manifest), str(root_manifest))
    except SystemExit as exc:
        raise FatalUpdateError(
            f"KU-OVERLAY-001: resolved manifest の検証に失敗しました (exit {exc.code})"
        ) from exc
    except Exception as exc:  # noqa: BLE001
        raise FatalUpdateError("KU-OVERLAY-001: resolved manifest を解決できません") from exc
    finally:
        sys.path[:] = old_sys_path
    if not isinstance(value, dict):
        raise FatalUpdateError("KU-OVERLAY-001: resolved manifest が mapping ではありません")
    return value


def _run_candidate_validation(kit_root: Path, work_root: Path) -> dict[str, Any]:
    runner = kit_root / ".agents/skills/agentic-workflow-foundation/scripts/run_resolved_engine.py"
    seed = kit_root / ".agents/skills/agentic-workflow-foundation/manifest.yaml"
    root_manifest = work_root / "manifest.yaml"
    if not runner.is_file() or not seed.is_file() or not root_manifest.is_file():
        raise UpdateError("KU-OVERLAY-001: overlay 生成に必要な入力が不足しています")
    common = [
        sys.executable,
        str(runner),
        "--seed-manifest",
        str(seed),
        "--root-manifest",
        str(root_manifest),
        "--work-root",
        str(work_root),
    ]
    # work_root が kit clone の ROOT ではないため、runner は host updater を配置しない。
    _run([*common[:1], common[1], "generate", *common[2:]], work_root)
    _run([*common[:1], common[1], "check", *common[2:]], work_root)
    _run(
        [
            *common[:1],
            common[1],
            "audit",
            "--skip-seed-required-sections",
            *common[2:],
        ],
        work_root,
    )

    manifest = _load_resolved_manifest(seed, root_manifest, kit_root)
    profile = (
        manifest.get("project", {})
        .get("quality_gate", {})
        .get("profile", "foundation")
    )
    if profile != "application":
        raise FatalUpdateError("KU-OVERLAY-001: consumer updater は application profile が必要です")
    gate = work_root / "bin/quality-gate"
    if gate.is_file():
        _run([str(gate), "verify"], work_root)
    else:
        raise FatalUpdateError(f"KU-OVERLAY-001: quality gate がありません: {gate}")
    return manifest


def _digest_or_none(path: Path) -> str | None:
    return _sha256(path) if path.is_file() else None


def _snapshot_protected(app_root: Path, paths: Iterable[Path]) -> dict[str, str]:
    snapshot: dict[str, str] = {}
    expanded: set[Path] = set()
    for relative in paths:
        target = _safe_target(app_root, relative)
        if target.is_symlink():
            raise UpdateError(f"KU-DENY-001: 保護対象が symlink です: {relative}")
        if target.is_dir():
            expanded.update(
                path.relative_to(app_root)
                for path in target.rglob("*")
                if path.is_file()
            )
        else:
            expanded.add(relative)
    for relative in sorted(expanded):
        target = _safe_target(app_root, relative)
        if target.exists():
            if not target.is_file() or target.is_symlink():
                raise UpdateError(f"KU-DENY-001: 保護対象が通常ファイルではありません: {relative}")
            snapshot[str(relative)] = _sha256(target)
    return snapshot


def _is_protected_path(relative: Path, protected: Iterable[Path]) -> bool:
    return any(relative == prefix or prefix in relative.parents for prefix in protected)


def _in_roots(relative: Path, roots: Iterable[Path]) -> bool:
    return any(relative == root or root in relative.parents for root in roots)


def _is_ignored_name(name: str) -> bool:
    return name in IGNORED_DIR_NAMES or name.endswith(IGNORED_SUFFIXES)


def _collect_files(base: Path, root: Path) -> dict[Path, Path]:
    """base 配下の root（ファイルまたはディレクトリ）に含まれる通常ファイルを集める。

    戻り値は base からの相対パス → 絶対パス。`__pycache__` と `*.pyc` は無視する。
    `EXCLUDED`（`personal-skills/` など host 個人スキルの正本）配下は走査しない。
    clone 側と app 側の両方がここを通るので、ミラーの比較・削除候補から一括して外れる。
    symlink と通常ファイルでないものは KU-KITBODY-001 で拒否する。
    """
    start = base / root
    if not os.path.lexists(start):
        return {}
    if start.is_symlink():
        raise UpdateError(f"KU-KITBODY-001: symlink は同期できません: {root}")
    if start.is_file():
        return {root: start}
    if not start.is_dir():
        raise UpdateError(f"KU-KITBODY-001: 通常ファイルでもディレクトリでもありません: {root}")
    result: dict[Path, Path] = {}
    for current, dir_names, file_names in os.walk(start, followlinks=False):
        current_path = Path(current)
        dir_names[:] = sorted(
            name
            for name in dir_names
            if not _is_ignored_name(name)
            and not _in_roots((current_path / name).relative_to(base), EXCLUDED)
        )
        for name in list(dir_names):
            if (current_path / name).is_symlink():
                raise UpdateError(
                    "KU-KITBODY-001: symlink は同期できません: "
                    f"{(current_path / name).relative_to(base)}"
                )
        for name in sorted(file_names):
            if _is_ignored_name(name):
                continue
            path = current_path / name
            if _in_roots(path.relative_to(base), EXCLUDED):
                continue
            if path.is_symlink() or not path.is_file():
                raise UpdateError(
                    "KU-KITBODY-001: symlink または通常ファイルでないものは同期できません: "
                    f"{path.relative_to(base)}"
                )
            result[path.relative_to(base)] = path
    return result


def _mirror_kit_body(clone_root: Path, work_root: Path, roots: Iterable[Path]) -> None:
    """work の kit 本体ルートを clone と同じ内容に置き換える（生成入力を apply 後と揃える）。"""
    for root in roots:
        source = clone_root / root
        if not os.path.lexists(source):
            raise FatalUpdateError(f"KU-KITBODY-001: clone に kit 本体のルートがありません: {root}")
        destination = _safe_target(work_root, root)
        if destination.is_symlink():
            raise UpdateError(f"KU-KITBODY-001: work の kit 本体が symlink です: {root}")
        if destination.is_dir():
            shutil.rmtree(destination)
        elif destination.exists():
            destination.unlink()
        files = _collect_files(clone_root, root)
        for relative, path in files.items():
            target = work_root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


def _legacy_counterpart(new: Path) -> Path | None:
    """新配置（.agents/{skills,docs}）のパスに対応する旧配置のパスを返す。対象外なら None。"""
    for old_root, new_root in LEGACY_LAYER_RENAMES:
        if new_root in new.parents:
            return old_root / new.relative_to(new_root)
    return None


def _is_legacy_domain(relative: Path) -> bool:
    """旧配置または新配置の、移行が扱う木（skills / docs）の内側か。"""
    return any(
        _in_roots(relative, (old_root, new_root)) for old_root, new_root in LEGACY_LAYER_RENAMES
    )


def _legacy_moves(app_root: Path, owned: Iterable[Path]) -> tuple[list[tuple[Path, Path]], list[Path]]:
    """利用者が管理する旧配置のファイルを、新配置へ移す組（旧, 新）にして返す。

    owned は、利用者の編集を保持するパス（seed の出力、DENY_EXACT）。更新で上書きしないため、
    旧配置に残したままだと新配置で既定値が作り直され、編集内容が失われる。
    加えて、旧 `.cursor/docs/` 直下の利用者のブループリントも移す（上流設計書は kit 本体なので除く）。
    戻り値の 2 つ目は、旧配置と新配置の両方に存在し、移せなかった旧パス。
    """
    candidates: set[Path] = set()
    for new in owned:
        old = _legacy_counterpart(new)
        if old is not None and not _in_roots(old, LEGACY_KIT_BODY_ROOTS):
            candidates.add(old)
    docs_root, _ = LEGACY_LAYER_RENAMES[1]
    docs_dir = app_root / docs_root
    if docs_dir.is_dir() and not docs_dir.is_symlink():
        for entry in sorted(docs_dir.iterdir()):
            if entry.name not in UPSTREAM_DOC_NAMES:
                candidates.add(docs_root / entry.name)
    moves: list[tuple[Path, Path]] = []
    conflicts: list[Path] = []
    for old in sorted(candidates):
        new = None
        for old_root, new_root in LEGACY_LAYER_RENAMES:
            if old_root in old.parents:
                new = new_root / old.relative_to(old_root)
        if new is None:
            continue
        try:
            source = _safe_target(app_root, old)
            destination = _safe_target(app_root, new)
        except UpdateError:
            continue
        if not source.is_file() or source.is_symlink():
            continue
        if os.path.lexists(destination):
            conflicts.append(old)
            continue
        moves.append((old, new))
    return moves, conflicts


def _legacy_kit_body_files(app_root: Path) -> list[Path]:
    """旧配置に残る kit 本体のミラー（新配置のミラーと二重に読み込まれる）の実在ファイル。"""
    found: set[Path] = set()
    for root in LEGACY_KIT_BODY_ROOTS:
        found.update(_collect_files(app_root, root))
    return sorted(found)


def _stage_legacy_in_work(
    app_root: Path,
    work_root: Path,
    moves: Iterable[tuple[Path, Path]],
    removed: Iterable[Path],
) -> None:
    """work を、移行適用後の状態にする（生成と検証が新配置の利用者ファイルを見られるようにする）。"""
    for old, new in moves:
        source = _safe_target(app_root, old)
        destination = _safe_target(work_root, new)
        # 移動先が app に無いことは _legacy_moves が保証している。work に既定値の seed があれば、
        # 利用者の内容で置き換える（seed は既存ファイルを上書きしないため、移行後もこの内容が残る）。
        if destination.is_symlink() or destination.is_dir():
            raise UpdateError(f"KU-LEGACY-001: work の移行先が通常ファイルではありません: {new}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        stale = _safe_target(work_root, old)
        if stale.is_file() and not stale.is_symlink():
            stale.unlink()
    for relative in removed:
        stale = _safe_target(work_root, relative)
        if stale.is_file() and not stale.is_symlink():
            stale.unlink()


def _legacy_changes(
    app_root: Path,
    work_root: Path,
    moves: Iterable[tuple[Path, Path]],
    removed: Iterable[Path],
    *,
    include_removed: bool,
) -> list[dict[str, Any]]:
    """移行の change。移動は「新へ add」と「旧を delete」の対で、削除は retirement=delete のときだけ。"""
    changes: list[dict[str, Any]] = []
    for old, new in moves:
        candidate = _safe_target(work_root, new)
        if not candidate.is_file() or candidate.is_symlink():
            raise UpdateError(f"KU-LEGACY-001: 移行の候補がありません: {new}")
        record = _file_change(app_root, new, candidate, kind="legacy")
        if record is not None:
            changes.append(record)
        if os.path.lexists(app_root / old):
            changes.append(_delete_change(app_root, old, kind="legacy"))
    if include_removed:
        for relative in removed:
            changes.append(_delete_change(app_root, relative, kind="legacy"))
    return changes


def _legacy_warnings(
    app_root: Path,
    handled: set[Path],
    conflicts: Iterable[Path],
) -> list[str]:
    """移行で扱わない旧配置の残りを警告にする。handled は、この plan が移動または削除するパス。"""
    warnings = [
        f"KU-LEGACY-001: 旧配置と新配置の両方にあります。旧配置は変更しません: {path}"
        for path in sorted(set(conflicts))
    ]
    for old_root, new_root in LEGACY_LAYER_RENAMES:
        start = app_root / old_root
        if not start.is_dir() or start.is_symlink():
            continue
        left = sorted(
            path.relative_to(app_root)
            for path in start.rglob("*")
            if (path.is_file() or path.is_symlink())
            and path.relative_to(app_root) not in handled
            and not _in_roots(path.relative_to(app_root), EXCLUDED)
            and not _is_ignored_name(path.name)
        )
        if left:
            warnings.append(
                f"KU-LEGACY-001: 旧配置 {old_root}/ に {len(left)} 件が残っています"
                f"（例: {left[0]}）。生成物は lock の orphan として retire で解消されます。"
                f"それ以外は内容を確認し、不要なら {new_root}/ へ移すか削除してください"
            )
    for runtime in LEGACY_RUNTIME_DIRS:
        start = app_root / runtime
        if start.is_dir() and not start.is_symlink() and any(start.iterdir()):
            new_runtime = Path(".agents") / runtime.name
            warnings.append(
                f"KU-LEGACY-001: 旧配置 {runtime}/ に runtime が残っています。"
                f"進行中の campaign があれば {new_runtime}/ へ手動で移してください"
            )
    return warnings


def _file_change(
    app_root: Path,
    relative: Path,
    candidate: Path,
    *,
    kind: str,
) -> dict[str, Any] | None:
    """candidate と app の現在の状態が同じなら None、違えば add / update の change を返す。"""
    target = _safe_target(app_root, relative)
    current = _current_file_state(app_root, relative)
    candidate_state = {"sha256": _sha256(candidate), "mode": _mode(candidate)}
    if current == candidate_state:
        return None
    return {
        "path": str(relative),
        "kind": kind,
        "mode": kind,
        "candidate_path": str(candidate),
        "candidate_sha256": candidate_state["sha256"],
        "candidate_mode": candidate_state["mode"],
        "preimage_sha256": current["sha256"],
        "preimage_mode": current["mode"],
        "action": "add" if not target.exists() else "update",
    }


def _delete_change(app_root: Path, relative: Path, *, kind: str) -> dict[str, Any]:
    current = _current_file_state(app_root, relative)
    return {
        "path": str(relative),
        "kind": kind,
        "mode": kind,
        "action": "delete",
        "candidate_path": "",
        "candidate_sha256": "",
        "candidate_mode": None,
        "preimage_sha256": current["sha256"],
        "preimage_mode": current["mode"],
    }


def _kit_body_changes(
    app_root: Path,
    clone_root: Path,
    roots: Iterable[Path],
) -> tuple[list[dict[str, Any]], list[Path]]:
    """kit 本体を clone と app で直接比較する。戻り値は (add / update の change, 削除候補)。

    work は比較に使わない。clone に無い app 側のファイルは削除候補になる（ミラー）。
    """
    changes: list[dict[str, Any]] = []
    removed: list[Path] = []
    for root in roots:
        if _in_roots(root, EXCLUDED):
            raise FatalUpdateError(f"KU-KITBODY-001: updater は kit 本体として同期できません: {root}")
        if not os.path.lexists(clone_root / root):
            raise FatalUpdateError(f"KU-KITBODY-001: clone に kit 本体のルートがありません: {root}")
        source_files = _collect_files(clone_root, root)
        if not source_files:
            raise FatalUpdateError(f"KU-KITBODY-001: clone の kit 本体が空です: {root}")
        for relative, path in source_files.items():
            record = _file_change(app_root, relative, path, kind="kit_body")
            if record is not None:
                changes.append(record)
        for relative in _collect_files(app_root, root):
            if relative not in source_files:
                removed.append(relative)
    return changes, sorted(set(removed))


def _split_specs(manifest: dict[str, Any]) -> list[tuple[Path, Path]]:
    """resolved manifest の `mode: split` 出力（出力ディレクトリ, 索引）を返す。"""
    specs: list[tuple[Path, Path]] = []
    for output in manifest.get("outputs") or []:
        if (
            isinstance(output, dict)
            and output.get("mode") == "split"
            and isinstance(output.get("path"), str)
            and isinstance(output.get("index_path"), str)
        ):
            directory = _safe_rel(output["path"].rstrip("/"))
            specs.append((directory, _safe_rel(output["index_path"])))
    return specs


def _split_changes(
    app_root: Path,
    work_root: Path,
    specs: Iterable[tuple[Path, Path]],
) -> tuple[list[dict[str, Any]], list[Path], list[str]]:
    """split 出力を、work で生成した結果と app で比較する。

    split の正本は対象アプリ自身のブループリントであり、kit の clone とは比較しない。
    work に出力ディレクトリが無いとき（生成していないとき）は、その split を比較しない。
    戻り値は (add / update の change, 削除候補, split のルート一覧)。
    """
    changes: list[dict[str, Any]] = []
    removed: list[Path] = []
    roots: list[str] = []
    for directory, index in specs:
        roots.extend([str(directory), str(index)])
        work_dir = _safe_target(work_root, directory)
        if work_dir.is_dir() and not work_dir.is_symlink():
            produced: set[str] = set()
            for entry in sorted(work_dir.iterdir()):
                if entry.is_symlink() or not entry.is_file():
                    raise UpdateError(
                        f"KU-KITBODY-001: split 出力に通常ファイルでないものがあります: {directory / entry.name}"
                    )
                produced.add(entry.name)
                record = _file_change(app_root, directory / entry.name, entry, kind="split")
                if record is not None:
                    changes.append(record)
            app_dir = _safe_target(app_root, directory)
            if app_dir.is_dir():
                for entry in sorted(app_dir.iterdir()):
                    if entry.is_symlink() or not entry.is_file():
                        raise UpdateError(
                            "KU-KITBODY-001: split 出力ディレクトリに通常ファイルでないものがあります: "
                            f"{directory / entry.name}"
                        )
                    if entry.name not in produced:
                        removed.append(directory / entry.name)
        work_index = _safe_target(work_root, index)
        if work_index.is_file() and not work_index.is_symlink():
            record = _file_change(app_root, index, work_index, kind="split")
            if record is not None:
                changes.append(record)
    return changes, sorted(set(removed)), roots


def _protected_paths(old_outputs: dict[Path, dict[str, Any]],
                     new_outputs: dict[Path, dict[str, Any]],
                     seed_paths: Iterable[Path] = ()) -> set[Path]:
    paths = set(DENY_EXACT)
    paths.update(EXCLUDED)
    paths.update(seed_paths)
    for prefix in DENY_PREFIXES:
        paths.add(prefix)
    return paths


def _current_file_state(root: Path, relative: Path) -> dict[str, Any]:
    target = _safe_target(root, relative)
    return {
        "sha256": _digest_or_none(target),
        "mode": _mode(target) if target.is_file() else None,
    }


def _load_lock(app_root: Path, kit_root: Path) -> dict[str, Any] | None:
    path = app_root / LOCK_PATH
    if not path.is_file():
        return None
    if path.is_symlink():
        raise FatalUpdateError(f"KU-LOCK-001: lock が symlink です: {path}")
    try:
        value = _load_manifest(path, kit_root)
    except UpdateError as exc:
        raise FatalUpdateError(f"KU-LOCK-001: lock を読み込めません: {path}") from exc
    if value.get("version") != LOCK_SCHEMA_VERSION:
        raise FatalUpdateError(f"KU-LOCK-001: lock version が不正です: {path}")
    raw_catalog = value.get("catalog")
    if not isinstance(raw_catalog, list):
        raise FatalUpdateError(f"KU-LOCK-001: lock catalog が不正です: {path}")
    catalog: dict[Path, dict[str, Any]] = {}
    for item in raw_catalog:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise FatalUpdateError(f"KU-LOCK-001: lock catalog item が不正です: {path}")
        rel = _safe_rel(item["path"])
        mode = item.get("mode", "render")
        digest = item.get("sha256")
        if mode not in {"render", "marker"} or not isinstance(digest, str):
            raise FatalUpdateError(f"KU-LOCK-001: lock catalog item が不正です: {rel}")
        if _in_roots(rel, KIT_BODY_ROOTS + EXCLUDED):
            raise FatalUpdateError(f"KU-LOCK-001: kit 本体の範囲を lock に記録できません: {rel}")
        if rel in catalog:
            raise FatalUpdateError(f"KU-LOCK-001: lock catalog に重複があります: {rel}")
        catalog[rel] = {"path": str(rel), "mode": mode, "sha256": digest}
    revision = value.get("kit_revision")
    if not isinstance(revision, str) or not revision:
        raise FatalUpdateError(f"KU-LOCK-001: kit_revision がありません: {path}")
    return {"kit_revision": revision, "catalog": catalog}


def _lock_catalog_as_list(catalog: dict[Path, dict[str, Any]]) -> list[dict[str, str]]:
    return [
        {
            "path": str(relative),
            "mode": str(catalog[relative]["mode"]),
            "sha256": str(catalog[relative]["sha256"]),
        }
        for relative in sorted(catalog)
    ]


def _write_lock_candidate(
    work_root: Path,
    kit_revision: str,
    catalog: dict[Path, dict[str, Any]],
) -> None:
    entries: list[dict[str, str]] = []
    for relative in sorted(catalog):
        candidate = _safe_target(work_root, relative)
        if not candidate.is_file() or candidate.is_symlink():
            raise FatalUpdateError(f"KU-OVERLAY-001: 生成候補がありません: {relative}")
        entries.append({
            "path": str(relative),
            "mode": str(catalog[relative]["mode"]),
            "sha256": _sha256(candidate),
        })
    lines = [
        f"version: {LOCK_SCHEMA_VERSION}",
        f'kit_revision: "{kit_revision}"',
        "catalog:",
    ]
    for item in entries:
        lines.extend([
            f'  - path: "{item["path"]}"',
            f'    mode: "{item["mode"]}"',
            f'    sha256: "{item["sha256"]}"',
        ])
    target = _safe_target(work_root, LOCK_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _lock_change_record(app_root: Path, work_root: Path) -> dict[str, Any] | None:
    relative = LOCK_PATH
    candidate = _safe_target(work_root, relative)
    target = _safe_target(app_root, relative)
    if not candidate.is_file() or candidate.is_symlink():
        raise FatalUpdateError(f"KU-OVERLAY-001: lock 候補がありません: {candidate}")
    candidate_state = {"sha256": _sha256(candidate), "mode": _mode(candidate)}
    current = _current_file_state(app_root, relative)
    if current == candidate_state:
        return None
    return {
        "path": str(relative),
        "kind": "lock",
        "mode": "lock",
        "candidate_path": str(candidate),
        "candidate_sha256": candidate_state["sha256"],
        "candidate_mode": candidate_state["mode"],
        "preimage_sha256": current["sha256"],
        "preimage_mode": current["mode"],
        "action": "add" if not target.exists() else "update",
    }


def _output_change_records(
    app_root: Path,
    work_root: Path,
    old_outputs: dict[Path, dict[str, Any]],
    new_outputs: dict[Path, dict[str, Any]],
    transferred: Iterable[Path] = (),
) -> tuple[list[dict[str, Any]], list[Path], list[tuple[Path, Path]]]:
    """`transferred` は、所有が別のモードへ移っただけのパス（orphan にしない）。"""
    changes: list[dict[str, Any]] = []
    for relative, output in sorted(new_outputs.items()):
        candidate = _safe_target(work_root, relative)
        if not candidate.is_file() or candidate.is_symlink():
            raise UpdateError(f"KU-OVERLAY-001: 生成候補がありません: {relative}")
        target = _safe_target(app_root, relative)
        current = _current_file_state(app_root, relative)
        candidate_state = {"sha256": _sha256(candidate), "mode": _mode(candidate)}
        if current == candidate_state:
            continue
        mode = output.get("mode", "render")
        changes.append({
            "path": str(relative),
            "kind": "generated",
            "mode": mode,
            "candidate_path": str(candidate),
            "candidate_sha256": candidate_state["sha256"],
            "candidate_mode": candidate_state["mode"],
            "preimage_sha256": current["sha256"],
            "preimage_mode": current["mode"],
            "action": "add" if not target.exists() else "update",
        })

    removed = sorted(set(old_outputs) - set(new_outputs) - set(transferred))
    new_by_digest = {
        record["candidate_sha256"]: Path(record["path"])
        for record in changes
        if record["kind"] == "generated"
    }
    rename_candidates = [
        (relative, new_by_digest[_sha256(_safe_target(app_root, relative))])
        for relative in removed
        if _safe_target(app_root, relative).is_file()
        and _sha256(_safe_target(app_root, relative)) in new_by_digest
    ]
    return changes, removed, rename_candidates


def _plan_digest(plan: dict[str, Any]) -> str:
    payload = dict(plan)
    payload.pop("plan_digest", None)
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _write_plan(path: Path, plan: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = (json.dumps(plan, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _orphan_delete_changes(
    app_root: Path,
    orphans: list[Path],
    old_catalog: dict[Path, dict[str, Any]],
    protected: Iterable[Path],
) -> tuple[list[dict[str, Any]], list[Path]]:
    """保護対象以外の実在 orphan を削除 change にする。保護対象は削除しない。"""
    changes: list[dict[str, Any]] = []
    denied: list[Path] = []
    for relative in orphans:
        if _is_protected_path(relative, protected):
            denied.append(relative)
            continue
        target = _safe_target(app_root, relative)
        if not target.exists():
            continue
        if target.is_symlink() or not target.is_file():
            raise UpdateError(f"KU-SCOPE-001: 削除対象が通常ファイルではありません: {relative}")
        current = _current_file_state(app_root, relative)
        changes.append({
            "path": str(relative),
            "kind": "generated",
            "mode": old_catalog[relative]["mode"],
            "action": "delete",
            "candidate_path": "",
            "candidate_sha256": "",
            "candidate_mode": None,
            "preimage_sha256": current["sha256"],
            "preimage_mode": current["mode"],
        })
    return changes, denied


def _build_plan(
    app_root: Path,
    clone_root: Path,
    work_root: Path,
    overlay_path: Path | None,
    *,
    validate: bool = True,
    kit_revision: str = "",
    ephemeral_root: Path | None = None,
    retirement: str | None = None,
    kit_body_roots: Iterable[Path] | None = None,
) -> dict[str, Any]:
    """plan を組み立てる。overlay_path が None のときは kit 本体のみの plan（scope=kit_body_only）。

    kit 本体のミラー同期は root manifest.yaml を必要としない。生成成果物・split・lock・適用後の
    check と quality gate は manifest を前提とするため、kit_body_only では対象外にする。
    """
    app_root = app_root.resolve()
    clone_root = clone_root.resolve()
    work_root = work_root.resolve()
    kit_only = overlay_path is None
    if overlay_path is not None:
        overlay_path = overlay_path.resolve()
    roots = tuple(_safe_rel(root) for root in (KIT_BODY_ROOTS if kit_body_roots is None else kit_body_roots))
    for root in roots:
        if not _in_roots(root, KIT_BODY_ROOTS) or _in_roots(root, EXCLUDED):
            raise FatalUpdateError(f"KU-KITBODY-001: 同期できる kit 本体の範囲ではありません: {root}")
    if overlay_path is not None:
        _preflight_overlay(overlay_path)
        _assert_overlay_matches_app_manifest(app_root, overlay_path)
        if overlay_path == (clone_root / "manifest.yaml").resolve():
            raise FatalUpdateError("KU-OVERLAY-001: kit clone の manifest.yaml は overlay に使えません")
    if retirement not in (None, "delete", "keep"):
        raise FatalUpdateError("KU-ORPHAN-001: retirement は delete または keep です")
    if not kit_revision:
        raise FatalUpdateError("KU-SCOPE-001: kit revision がありません")
    # 旧配置（.cursor/{skills,docs}）に残る kit 本体のミラー。新配置のミラーと二重に読み込まれる。
    legacy_removed = _legacy_kit_body_files(app_root)
    legacy_moves: list[tuple[Path, Path]] = []
    legacy_conflicts: list[Path] = []
    seed_manifest_path = clone_root / ".agents/skills/agentic-workflow-foundation/manifest.yaml"
    if kit_only:
        # manifest が無いので生成・検証は行わない。work は使わず、catalog / split / lock は空になる。
        resolved_manifest: dict[str, Any] = {}
    elif validate:
        _prepare_work_tree(app_root, overlay_path, work_root)
        # 利用者が管理する旧配置のファイルは、生成と検証が新配置で見えるよう、先に work へ移す。
        pre_manifest = _load_resolved_manifest(seed_manifest_path, overlay_path, clone_root)
        legacy_moves, legacy_conflicts = _legacy_moves(
            app_root, _seed_paths_from_manifest(pre_manifest) | set(DENY_EXACT)
        )
        _stage_legacy_in_work(app_root, work_root, legacy_moves, legacy_removed)
        _mirror_kit_body(clone_root, work_root, roots)
        resolved_manifest = _run_candidate_validation(clone_root, work_root)
    else:
        if not work_root.is_dir():
            raise FatalUpdateError(f"KU-OVERLAY-001: work root がありません: {work_root}")
        resolved_manifest = _load_resolved_manifest(
            seed_manifest_path,
            work_root / "manifest.yaml",
            clone_root,
        )
        legacy_moves, legacy_conflicts = _legacy_moves(
            app_root, _seed_paths_from_manifest(resolved_manifest) | set(DENY_EXACT)
        )
        _stage_legacy_in_work(app_root, work_root, legacy_moves, legacy_removed)

    new_catalog = _catalog_from_manifest(resolved_manifest)
    seed_paths = _seed_paths_from_manifest(resolved_manifest)
    # kit_body_only は lock を読まず、書かない（lock は生成成果物の管理状態で、manifest が前提）。
    lock = None if kit_only else _load_lock(app_root, clone_root)
    old_catalog = lock["catalog"] if lock is not None else {}
    updater_source = clone_root / UPDATER_SOURCE
    host_updater_digest = _tree_digest(updater_source)
    if not kit_only:
        _write_lock_candidate(work_root, kit_revision, new_catalog)
    output_changes, output_orphans, rename_candidates = _output_change_records(
        app_root, work_root, old_catalog, new_catalog,
        transferred=_split_index_paths(resolved_manifest),
    )
    kit_body_changes, kit_body_removed = _kit_body_changes(app_root, clone_root, roots)
    split_specs = _split_specs(resolved_manifest)
    split_changes, split_removed, split_roots = _split_changes(app_root, work_root, split_specs)
    for relative in [Path(change["path"]) for change in split_changes] + split_removed:
        if _in_roots(relative, KIT_BODY_ROOTS + EXCLUDED):
            raise FatalUpdateError(
                f"KU-KITBODY-001: split 出力が kit 本体の範囲にあります: {relative}"
            )
    has_retirement_targets = bool(
        output_orphans or rename_candidates or kit_body_removed or split_removed or legacy_removed
    )
    if retirement and not has_retirement_targets:
        raise FatalUpdateError("KU-ORPHAN-001: 解消対象がないのに retirement が指定されています")
    protected = _protected_paths(old_catalog, new_catalog, seed_paths)
    retirement_denied: list[Path] = []
    extra_deletes: list[dict[str, Any]] = []
    if retirement == "delete" and (output_orphans or rename_candidates):
        extra_deletes, retirement_denied = _orphan_delete_changes(
            app_root, output_orphans, old_catalog, protected
        )
    mirror_deletes: list[dict[str, Any]] = []
    if retirement == "delete":
        mirror_deletes.extend(
            _delete_change(app_root, relative, kind="kit_body") for relative in kit_body_removed
        )
        mirror_deletes.extend(
            _delete_change(app_root, relative, kind="split") for relative in split_removed
        )
    lock_change = None if kit_only else _lock_change_record(app_root, work_root)
    changes = list(output_changes)
    changes.extend(extra_deletes)
    changes.extend(kit_body_changes)
    changes.extend(split_changes)
    changes.extend(mirror_deletes)
    changes.extend(
        _legacy_changes(
            app_root,
            work_root,
            legacy_moves,
            legacy_removed,
            include_removed=retirement == "delete",
        )
    )
    if lock_change is not None:
        changes.append(lock_change)
    warnings = [
        f"KU-HOST-001: 対象アプリに updater があります。同期も削除もしません: {path}"
        for path in EXCLUDED
        if os.path.lexists(app_root / path)
    ]
    legacy_handled = {old for old, _ in legacy_moves} | {
        Path(change["path"]) for change in changes if change.get("action") == "delete"
    }
    warnings.extend(_legacy_warnings(app_root, legacy_handled, legacy_conflicts))
    if kit_only:
        warnings.append(
            "[kit_body_only] アプリに manifest.yaml が無いため kit 本体のみ同期します。"
            "生成成果物・split・lock・適用後の check と quality gate は対象外です"
        )
        if os.path.lexists(app_root / LOCK_PATH):
            warnings.append(
                "[kit_body_only] 過去に manifest で生成した形跡があります（lock が残っています）。"
                "manifest の置き忘れであれば、manifest.yaml を置いて plan をやり直してください"
            )
    plan: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "scope": SCOPE_KIT_BODY_ONLY if kit_only else SCOPE_FULL,
        "app_root": str(app_root),
        "clone_root": str(clone_root),
        "work_root": str(work_root),
        "overlay_manifest_path": None if overlay_path is None else str(overlay_path),
        "overlay_manifest_sha256": None if overlay_path is None else _sha256(overlay_path),
        "kit_revision": kit_revision,
        "host_updater_digest": host_updater_digest,
        "ephemeral_root": str(ephemeral_root.resolve()) if ephemeral_root else None,
        "catalog": _lock_catalog_as_list({
            relative: {
                **new_catalog[relative],
                "sha256": _sha256(_safe_target(work_root, relative)),
            }
            for relative in new_catalog
        }),
        "baseline": "kit_body_only" if kit_only else ("lock" if lock is not None else "adopt"),
        "previous_kit_revision": lock["kit_revision"] if lock is not None else None,
        "changes": sorted(changes, key=lambda item: item["path"]),
        "orphan": [str(path) for path in sorted(set(output_orphans))],
        "rename_candidates": [
            {"old": str(old), "new": str(new)}
            for old, new in rename_candidates
        ],
        "kit_body_roots": [str(root) for root in roots],
        "kit_body_removed": [str(path) for path in kit_body_removed],
        "split_roots": split_roots,
        "split_removed": [str(path) for path in split_removed],
        "legacy_moves": [{"old": str(old), "new": str(new)} for old, new in legacy_moves],
        "legacy_removed": [str(path) for path in legacy_removed],
        "post_apply_check": (not kit_only) and FOUNDATION_ROOT in roots,
        "warnings": warnings,
        "protected": _snapshot_protected(app_root, protected),
        "retirement": retirement,
        "blocking_issues": [],
    }
    if (plan["orphan"] or plan["rename_candidates"]) and retirement is None:
        plan["blocking_issues"].append("KU-ORPHAN-001")
    # kit 本体と split の削除はミラーで決まるため、keep（lock から外す）では収束しない。
    # 旧配置の kit 本体も同じ理由で、keep では二重読み込みが収束しない。
    if (
        plan["kit_body_removed"] or plan["split_removed"] or plan["legacy_removed"]
    ) and retirement != "delete":
        plan["blocking_issues"].append("KU-ORPHAN-001")
    if retirement_denied:
        plan["blocking_issues"].append("KU-DENY-001")
    # legacy の change は、保護対象（利用者管理ファイル）の旧配置から新配置への移動を含む。
    # 対象は _validate_plan_roots が plan の legacy_moves / legacy_removed と突き合わせる。
    if any(
        _is_protected_path(_safe_rel(change["path"]), protected)
        for change in plan["changes"]
        if change.get("kind") != "legacy"
    ):
        plan["blocking_issues"].append("KU-DENY-001")
    plan["blocking_issues"] = sorted(set(plan["blocking_issues"]))
    plan["plan_digest"] = _plan_digest(plan)
    return plan


def _write_atomic(target: Path, content: bytes, mode: int) -> None:
    if target.is_symlink() or target.exists() and target.is_dir():
        raise UpdateError(f"KU-SCOPE-001: 同期先が通常ファイルではありません: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _validate_kit_body_only_plan(plan: dict[str, Any], app_root: Path) -> None:
    """scope=kit_body_only の plan が、kit 本体のミラー同期だけであることを検査する。

    manifest が無い前提で作られた plan なので、適用時点でも manifest が無いことを要求する
    （計画後に追加されたら、生成成果物を含む plan で作り直す）。change が kit 本体に限られていれば、
    catalog などの他フィールドが書き換えられても、実害のある書き込みは発生しない。
    """
    if os.path.lexists(app_root / "manifest.yaml"):
        raise UpdateError(
            "KU-PREIMAGE-001: 計画後にアプリへ manifest.yaml が追加されました。plan から再実行してください"
        )
    changes = plan.get("changes")
    if not isinstance(changes, list):
        raise FatalUpdateError("KU-PREIMAGE-001: plan changes が配列ではありません")
    for change in changes:
        # legacy は旧配置に残る kit 本体のミラーの削除だけ（移動は manifest が前提のため full の plan のみ）。
        if not isinstance(change, dict) or change.get("kind") not in {"kit_body", "legacy"}:
            raise FatalUpdateError("KU-SCOPE-001: kit 本体のみの plan に kit 本体以外の変更があります")
    if plan.get("legacy_moves"):
        raise FatalUpdateError("KU-SCOPE-001: kit 本体のみの plan に旧配置の移動は含められません")


def _validate_plan(plan: dict[str, Any], app_root: Path, approved: str) -> None:
    if not isinstance(plan, dict):
        raise FatalUpdateError("KU-PREIMAGE-001: plan は mapping である必要があります")
    if plan.get("schema_version") != SCHEMA_VERSION:
        raise FatalUpdateError("KU-PREIMAGE-001: plan schema が不一致です")
    expected = plan.get("plan_digest")
    if not isinstance(expected, str) or expected != approved or _plan_digest(plan) != expected:
        raise UpdateError("KU-PREIMAGE-001: plan digest が不一致です")
    if Path(plan.get("app_root", "")).resolve() != app_root.resolve():
        raise UpdateError("KU-PREIMAGE-001: 対象アプリ root が不一致です")
    scope = plan.get("scope", SCOPE_FULL)
    if scope not in (SCOPE_FULL, SCOPE_KIT_BODY_ONLY):
        raise FatalUpdateError("KU-SCOPE-001: plan の scope が不正です")
    if scope == SCOPE_KIT_BODY_ONLY:
        _validate_kit_body_only_plan(plan, app_root)
    else:
        overlay_path = Path(plan.get("overlay_manifest_path") or "").resolve()
        if not overlay_path.is_file() or _sha256(overlay_path) != plan.get("overlay_manifest_sha256"):
            raise UpdateError("KU-PREIMAGE-001: overlay manifest が変更されています")
        app_manifest = app_root / "manifest.yaml"
        if (
            app_manifest.is_symlink()
            or not app_manifest.is_file()
            or _sha256(app_manifest) != plan.get("overlay_manifest_sha256")
        ):
            raise UpdateError("KU-PREIMAGE-001: アプリの manifest が計画と不一致です")
    kit_revision = plan.get("kit_revision")
    clone_root = Path(plan.get("clone_root", "")).resolve()
    if not isinstance(kit_revision, str) or not kit_revision:
        raise UpdateError("KU-PREIMAGE-001: kit revision がありません")
    try:
        result = subprocess.run(
            ["git", "-C", str(clone_root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        )
        actual_revision = result.stdout.strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise UpdateError("KU-PREIMAGE-001: kit clone の revision を検証できません") from exc
    if actual_revision != kit_revision:
        raise UpdateError("KU-PREIMAGE-001: kit clone の revision が計画と不一致です")
    updater_source = clone_root / UPDATER_SOURCE
    if _tree_digest(updater_source) != plan.get("host_updater_digest"):
        raise UpdateError("KU-PREIMAGE-001: host updater の内容が計画後に変更されています")
    changes = plan.get("changes")
    if not isinstance(changes, list):
        raise FatalUpdateError("KU-PREIMAGE-001: plan changes が配列ではありません")
    for change in changes:
        if not isinstance(change, dict):
            raise FatalUpdateError("KU-PREIMAGE-001: plan change が mapping ではありません")
        _validate_change_scope(change)
    _validate_plan_roots(plan, changes)
    retirement = plan.get("retirement", None)
    if retirement not in (None, "delete", "keep"):
        raise FatalUpdateError("KU-ORPHAN-001: retirement は delete または keep です")
    mirror_removed = bool(
        plan.get("kit_body_removed") or plan.get("split_removed") or plan.get("legacy_removed")
    )
    needs_retirement = bool(
        plan.get("orphan") or plan.get("rename_candidates") or mirror_removed
    )
    if needs_retirement and retirement not in ("delete", "keep"):
        raise UpdateError("KU-ORPHAN-001: retirement が未指定です")
    if mirror_removed and retirement != "delete":
        raise UpdateError(
            "KU-ORPHAN-001: kit 本体と split の削除は retirement=delete のときだけ適用できます"
        )
    if retirement and not needs_retirement:
        raise FatalUpdateError("KU-ORPHAN-001: 解消対象がないのに retirement が指定されています")
    if plan.get("blocking_issues"):
        raise UpdateError(
            "KU-ORPHAN-001: 停止要因があります: "
            + ", ".join(plan["blocking_issues"])
        )


def _validate_change_scope(change: dict[str, Any]) -> None:
    relative = _safe_rel(change.get("path", ""))
    kind = change.get("kind")
    if kind == "lock":
        if relative != LOCK_PATH:
            raise UpdateError(f"KU-SCOPE-001: 不正な lock 適用先です: {relative}")
        return
    if kind == "legacy":
        # 旧配置から新配置への移行。移動先は保護対象（利用者管理ファイル）に含まれるため、保護の検査より先に、
        # skills / docs の木の内側だけを許可する。個々のパスは _validate_plan_roots が plan の記録と照合する。
        if not _is_legacy_domain(relative):
            raise UpdateError(f"KU-SCOPE-001: 旧配置の移行の範囲外です: {relative}")
        if _in_roots(relative, KIT_BODY_ROOTS + EXCLUDED):
            raise UpdateError(f"KU-KITBODY-001: 移行は kit 本体の新配置へ適用できません: {relative}")
        return
    if kind not in {"generated", "kit_body", "split"}:
        raise UpdateError(f"KU-SCOPE-001: 不正な変更種別です: {kind}")
    if _in_roots(relative, tuple(DENY_EXACT) + DENY_PREFIXES):
        raise UpdateError(f"KU-DENY-001: 保護対象は適用できません: {relative}")
    if _in_roots(relative, EXCLUDED):
        raise UpdateError(f"KU-KITBODY-001: updater は対象アプリへ適用できません: {relative}")
    if kind == "kit_body":
        if not _in_roots(relative, KIT_BODY_ROOTS):
            raise UpdateError(f"KU-KITBODY-001: kit 本体の範囲外は適用できません: {relative}")
    elif _in_roots(relative, KIT_BODY_ROOTS):
        raise UpdateError(
            f"KU-KITBODY-001: 生成物は kit 本体の範囲へ適用できません: {relative}"
        )


def _validate_plan_roots(plan: dict[str, Any], changes: list[Any]) -> None:
    """kit_body / split の change が、plan に記録されたルートの内側にあることを検査する。"""
    raw_roots = plan.get("kit_body_roots")
    raw_split = plan.get("split_roots")
    if not isinstance(raw_roots, list) or not isinstance(raw_split, list):
        raise FatalUpdateError("KU-KITBODY-001: plan の kit_body_roots / split_roots が配列ではありません")
    kit_roots = tuple(_safe_rel(root) for root in raw_roots)
    for root in kit_roots:
        if not _in_roots(root, KIT_BODY_ROOTS) or _in_roots(root, EXCLUDED):
            raise UpdateError(f"KU-KITBODY-001: 同期できる kit 本体の範囲ではありません: {root}")
    split_roots = tuple(_safe_rel(root) for root in raw_split)
    for change in changes:
        relative = _safe_rel(change["path"])
        kind = change.get("kind")
        if kind == "kit_body" and not _in_roots(relative, kit_roots):
            raise UpdateError(f"KU-KITBODY-001: plan の kit 本体ルート外です: {relative}")
        if kind == "split" and not _in_roots(relative, split_roots):
            raise UpdateError(f"KU-KITBODY-001: plan の split ルート外です: {relative}")
    for key in ("kit_body_removed", "split_removed"):
        removed = plan.get(key)
        if not isinstance(removed, list):
            raise FatalUpdateError(f"KU-KITBODY-001: plan の {key} が配列ではありません")
        roots = kit_roots if key == "kit_body_removed" else split_roots
        for item in removed:
            if not _in_roots(_safe_rel(item), roots):
                raise UpdateError(f"KU-KITBODY-001: plan のルート外の削除です: {item}")
    _validate_legacy_plan(plan, changes)


def _validate_legacy_plan(plan: dict[str, Any], changes: list[Any]) -> None:
    """legacy の change が、plan に記録された移動と旧 kit 本体の削除だけであることを検査する。"""
    raw_moves = plan.get("legacy_moves", [])
    raw_removed = plan.get("legacy_removed", [])
    if not isinstance(raw_moves, list) or not isinstance(raw_removed, list):
        raise FatalUpdateError("KU-LEGACY-001: plan の legacy_moves / legacy_removed が配列ではありません")
    adds: set[Path] = set()
    deletes: set[Path] = set()
    for item in raw_moves:
        if not isinstance(item, dict) or not isinstance(item.get("old"), str) or not isinstance(item.get("new"), str):
            raise FatalUpdateError("KU-LEGACY-001: plan の legacy_moves の要素が不正です")
        old, new = _safe_rel(item["old"]), _safe_rel(item["new"])
        if _legacy_counterpart(new) != old or _in_roots(old, LEGACY_KIT_BODY_ROOTS):
            raise UpdateError(f"KU-LEGACY-001: 移行の対応が不正です: {old} -> {new}")
        adds.add(new)
        deletes.add(old)
    for item in raw_removed:
        if not isinstance(item, str):
            raise FatalUpdateError("KU-LEGACY-001: plan の legacy_removed の要素が不正です")
        relative = _safe_rel(item)
        if not _in_roots(relative, LEGACY_KIT_BODY_ROOTS):
            raise UpdateError(f"KU-LEGACY-001: 旧 kit 本体の範囲外の削除です: {relative}")
        deletes.add(relative)
    for change in changes:
        if change.get("kind") != "legacy":
            continue
        relative = _safe_rel(change["path"])
        if change.get("action") == "delete":
            if relative not in deletes:
                raise UpdateError(f"KU-LEGACY-001: plan に記録のない削除です: {relative}")
        elif relative not in adds:
            raise UpdateError(f"KU-LEGACY-001: plan に記録のない追加です: {relative}")


def _rollback_applied(
    applied: list[tuple[Path, bytes | None, int | None]],
) -> list[str]:
    failures: list[str] = []
    for target, content, mode in reversed(applied):
        try:
            if content is None:
                if target.is_file() or target.is_symlink():
                    target.unlink()
            else:
                _write_atomic(target, content, int(mode or 0o644))
        except Exception as exc:  # noqa: BLE001
            failures.append(f"{target}: {exc}")
    return failures


def _assert_unchanged_catalog(plan: dict[str, Any], app_root: Path) -> None:
    """changes に無い catalog パスは、現在の内容が catalog sha256 と一致することを要求する。"""
    catalog = plan.get("catalog")
    if not isinstance(catalog, list):
        raise FatalUpdateError("KU-PREIMAGE-001: plan catalog が配列ではありません")
    changed = {
        str(_safe_rel(change["path"]))
        for change in plan.get("changes", [])
        if isinstance(change, dict) and isinstance(change.get("path"), str)
    }
    for item in catalog:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise FatalUpdateError("KU-PREIMAGE-001: plan catalog item が不正です")
        relative = _safe_rel(item["path"])
        if str(relative) in changed:
            continue
        digest = item.get("sha256")
        if not isinstance(digest, str) or not digest:
            raise FatalUpdateError(f"KU-PREIMAGE-001: catalog sha256 がありません: {relative}")
        current = _current_file_state(app_root, relative)
        if current["sha256"] != digest:
            raise UpdateError(
                f"KU-PREIMAGE-001: 未変更の管理ファイルが計画後に変わっています: {relative}"
            )


def _apply_plan(plan: dict[str, Any]) -> list[tuple[Path, bytes | None, int | None]]:
    app_root = Path(plan["app_root"]).resolve()
    applied: list[tuple[Path, bytes | None, int | None]] = []
    _assert_unchanged_catalog(plan, app_root)
    protected = plan.get("protected")
    if not isinstance(protected, dict):
        raise FatalUpdateError("KU-PREIMAGE-001: protected snapshot が mapping ではありません")
    for relative, digest in protected.items():
        current = _safe_target(app_root, relative)
        if not current.is_file() or _sha256(current) != digest:
            raise UpdateError(f"KU-DENY-001: 保護対象が変更されています: {relative}")

    try:
        for change in plan.get("changes", []):
            _validate_change_scope(change)
            relative = _safe_rel(change["path"])
            target = _safe_target(app_root, relative)
            current = _current_file_state(app_root, relative)
            if current["sha256"] != change.get("preimage_sha256") or (
                current["mode"] != change.get("preimage_mode")
            ):
                raise UpdateError(f"KU-PREIMAGE-001: 適用前の内容が変わっています: {relative}")
            if change.get("action") == "delete":
                if target.is_symlink() or (target.exists() and not target.is_file()):
                    raise UpdateError(
                        f"KU-SCOPE-001: 削除対象が通常ファイルではありません: {relative}"
                    )
                old_content = target.read_bytes() if target.is_file() else None
                old_mode = _mode(target) if target.is_file() else None
                applied.append((target, old_content, old_mode))
                if target.is_file():
                    target.unlink()
                continue
            candidate = Path(change["candidate_path"])
            # kit 本体の candidate は clone から直接読む（revision は plan と一致を検証済み）。
            # それ以外（生成物・split・lock）は plan 固有の work から読む。
            if change.get("kind") == "kit_body":
                candidate_roots = (Path(plan["clone_root"]).resolve(),)
            else:
                candidate_roots = (Path(plan["work_root"]).resolve(),)
            candidate_root = None
            candidate_relative = None
            for root in candidate_roots:
                try:
                    candidate_relative = candidate.resolve(strict=False).relative_to(root)
                    _safe_target(root, candidate_relative)
                    candidate_root = root
                    break
                except (OSError, ValueError):
                    continue
            if candidate_root is None:
                raise UpdateError(
                    f"KU-SCOPE-001: 候補が plan の work/clone root 外です: {candidate}"
                )
            if not candidate.is_file() or candidate.is_symlink():
                raise UpdateError(f"KU-PREIMAGE-001: 候補内容が変わっています: {relative}")
            candidate_content = candidate.read_bytes()
            candidate_digest = hashlib.sha256(candidate_content).hexdigest()
            if candidate_digest != change["candidate_sha256"]:
                raise UpdateError(f"KU-PREIMAGE-001: 候補内容が変わっています: {relative}")
            old_content = target.read_bytes() if target.is_file() else None
            old_mode = _mode(target) if target.is_file() else None
            applied.append((target, old_content, old_mode))
            _write_atomic(target, candidate_content, int(change["candidate_mode"]))
    except Exception as exc:
        rollback_failures = _rollback_applied(applied)
        if rollback_failures:
            raise UpdateError(
                "KU-PREIMAGE-001: apply rollback に失敗しました: "
                + "; ".join(rollback_failures)
            ) from exc
        raise
    return applied


def _fetch_kit(clone_root: Path) -> dict[str, Any]:
    wrapper = Path(__file__).resolve().parents[1] / "bin/kit-source-fetch-safe"
    if not wrapper.is_file():
        raise UpdateError("KU-SCOPE-001: kit fetch wrapper がありません")
    result = subprocess.run(
        [
            "bash",
            str(wrapper),
            "--clone-root",
            str(clone_root),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        summary = detail[-1] if detail else "出力なし"
        raise CommandUpdateError(
            f"kit の取得に失敗しました (exit {result.returncode}): {summary}",
            result.returncode,
        )
    try:
        value = json.loads(result.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError) as exc:
        raise FatalUpdateError("KU-SCOPE-001: fetch wrapper の結果が不正です") from exc
    if not isinstance(value, dict) or not value.get("clone_root") or not value.get("sha"):
        raise FatalUpdateError("KU-SCOPE-001: fetch wrapper の revision がありません")
    return value


def _run_application_validation(
    app_root: Path,
    kit_root: Path,
    overlay_path: Path,
) -> None:
    _assert_overlay_matches_app_manifest(app_root, overlay_path)
    manifest_path = app_root / "manifest.yaml"
    manifest = _load_manifest(manifest_path, kit_root)
    profile = (
        manifest.get("project", {})
        .get("quality_gate", {})
        .get("profile", "foundation")
    )
    if profile != "application":
        raise FatalUpdateError("KU-OVERLAY-001: consumer updater は application profile が必要です")
    gate = app_root / "bin/quality-gate"
    command = [str(gate), "verify"]
    if not gate.is_file():
        raise FatalUpdateError(f"KU-OVERLAY-001: 適用後の quality gate がありません: {gate}")
    _run(command, app_root)


def _host_skill_base() -> Path:
    return Path(
        os.path.expanduser(
            os.environ.get("AGENTIC_WORKFLOW_UPDATE_HOME", "~/.cursor/skills")
        )
    )


def _stage_host_updater(clone_root: Path) -> HostInstallResult:
    """clone の updater を host へ配置し、旧ツリーの退避は成功まで残す。"""
    source = clone_root / UPDATER_SOURCE
    _tree_digest(source)
    base = _host_skill_base()
    try:
        result = stage_host_updater(source, base)
    except HostInstallError as exc:
        raise UpdateError(f"KU-HOST-001: 個人 updater 更新に失敗しました: {exc}") from exc
    return result


def _restore_host_after_failure(host_result: HostInstallResult | None) -> str | None:
    if host_result is None:
        return None
    try:
        restore_host_updater(host_result)
    except HostInstallError as exc:
        return str(exc)
    return None


def _run_post_apply_check(app_root: Path) -> None:
    """適用後の対象アプリ内の foundation で `check` を実行し、再生成差分ゼロを確認する。

    `generate` は実行しない（manifest 移行・legacy cleanup・host 配置は承認計画の対象外）。
    kit 本体に `__pycache__` を残さないため、バイトコードを書かない。
    """
    runner = _safe_target(app_root, POST_APPLY_RUNNER)
    if not runner.is_file():
        raise UpdateError(
            f"KU-KITBODY-001: 適用後の foundation の runner がありません: {POST_APPLY_RUNNER}"
        )
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    _run([sys.executable, str(runner), "check"], app_root, env=env)


def _apply_transaction(plan: dict[str, Any]) -> None:
    """アプリ適用、適用後 check、quality gate、host 配置を一つのトランザクションとして実行する。"""
    app_root = Path(plan["app_root"]).resolve()
    applied = _apply_plan(plan)
    host_result: HostInstallResult | None = None
    commit_preserved = False
    try:
        # check は host 配置より前に走る。失敗時は app を戻し、host は未変更のまま。
        if plan.get("post_apply_check"):
            _run_post_apply_check(app_root)
        # kit_body_only は manifest が無いため、manifest 読込と profile 判定を要する検証は実行しない。
        if plan.get("scope", SCOPE_FULL) == SCOPE_FULL:
            _run_application_validation(
                app_root,
                Path(plan["clone_root"]).resolve(),
                Path(plan["overlay_manifest_path"]).resolve(),
            )
        try:
            with host_install_lock(_host_skill_base()):
                host_result = _stage_host_updater(Path(plan["clone_root"]).resolve())
                skill = host_result.destination / "SKILL.md"
                if not skill.is_file() or skill.is_symlink():
                    raise UpdateError("KU-HOST-001: 配置後の SKILL.md がありません")
                try:
                    commit_host_updater(host_result)
                except OSError as exc:
                    host_result.committed = True
                    commit_preserved = True
                    raise UpdateError(
                        "KU-HOST-001: 更新は適用済みですが updater 退避の削除に失敗しました: "
                        f"{exc}"
                    ) from exc
        except HostInstallError as exc:
            raise UpdateError(
                f"KU-HOST-001: 個人 updater の lock を取得できません: {exc}"
            ) from exc
    except Exception as exc:
        if commit_preserved:
            raise
        rollback_failures = _rollback_applied(applied)
        host_error = _restore_host_after_failure(host_result)
        details = list(rollback_failures)
        if host_error:
            details.append(host_error)
        if details:
            raise UpdateError(
                "KU-PREIMAGE-001: apply rollback に失敗しました: " + "; ".join(details)
            ) from exc
        raise
    print(f"[KU-HOST-001] PASS: 個人 updater を更新しました: {host_result.destination}")


def _cleanup_ephemeral_root(plan: dict[str, Any]) -> None:
    raw = plan.get("ephemeral_root")
    if not raw:
        return
    root = Path(raw)
    if root.is_symlink():
        raise UpdateError(f"KU-SCOPE-001: updater 管理tempがsymlinkです: {root}")
    marker = root / OWNED_ROOT_MARKER
    if not marker.is_file() or marker.is_symlink():
        raise UpdateError(f"KU-SCOPE-001: updater 管理tempのmarkerがありません: {root}")
    shutil.rmtree(root)


def command_plan(args: argparse.Namespace) -> int:
    app_root = Path(args.app_root).resolve()
    plan_file = Path(args.plan_file).resolve() if args.plan_file else None
    ephemeral_root: Path | None = None
    if args.clone_root is None or args.work_root is None:
        ephemeral_root = Path(
            tempfile.mkdtemp(prefix="agentic-workflow-update-")
        ).resolve()
        (ephemeral_root / OWNED_ROOT_MARKER).write_text(
            "agentic-workflow-update\n",
            encoding="utf-8",
        )
    clone_root = (
        Path(args.clone_root).resolve()
        if args.clone_root
        else ephemeral_root / "kit"
    )
    work_root = (
        Path(args.work_root).resolve()
        if args.work_root
        else ephemeral_root / "work"
    )
    try:
        # None は kit 本体のみの plan（アプリに manifest.yaml が無い）。overlay の検証は存在するときだけ。
        overlay_path = _resolve_overlay_path(app_root, args.root_manifest)
        if overlay_path is not None:
            _preflight_overlay(overlay_path)
            _assert_overlay_matches_app_manifest(app_root, overlay_path)
        if not (app_root / ".git").exists():
            raise UpdateError("KU-SCOPE-001: 対象アプリは Git repository ではありません")
        _validate_root_separation(app_root, clone_root, work_root, plan_file)
        fetched = _fetch_kit(clone_root)
        plan = _build_plan(
            app_root,
            Path(fetched["clone_root"]),
            work_root,
            overlay_path,
            kit_revision=str(fetched["sha"]),
            ephemeral_root=ephemeral_root,
            retirement=args.retire,
        )
        if plan_file:
            _write_plan(plan_file, plan)
    except Exception:
        if ephemeral_root and ephemeral_root.is_dir():
            shutil.rmtree(ephemeral_root)
        raise
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    if plan["blocking_issues"]:
        _cleanup_ephemeral_root(plan)
        return 1
    return 0


def command_apply(args: argparse.Namespace) -> int:
    plan_path = Path(args.plan_file).resolve()
    if not plan_path.is_file():
        raise UpdateError("KU-PREIMAGE-001: plan file がありません")
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    if not isinstance(plan, dict):
        raise FatalUpdateError("KU-PREIMAGE-001: plan は mapping である必要があります")
    app_root = Path(args.app_root).resolve()
    with _app_apply_lock(app_root):
        _validate_plan(plan, app_root, args.approve_plan)
        try:
            _apply_transaction(plan)
        except Exception:
            _cleanup_ephemeral_root(plan)
            raise
        _cleanup_ephemeral_root(plan)
    print(json.dumps({
        "status": "applied",
        "plan_digest": plan["plan_digest"],
        "changed_paths": [item["path"] for item in plan.get("changes", [])],
    }, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="agentic-workflow-update")
    subparsers = parser.add_subparsers(dest="command", required=True)
    plan = subparsers.add_parser("plan")
    plan.add_argument("--app-root", default=".")
    plan.add_argument("--root-manifest")
    plan.add_argument("--clone-root")
    plan.add_argument("--work-root")
    plan.add_argument("--plan-file")
    plan.add_argument("--retire", choices=["delete", "keep"])
    plan.set_defaults(handler=command_plan)
    apply = subparsers.add_parser("apply")
    apply.add_argument("--app-root", default=".")
    apply.add_argument("--plan-file", required=True)
    apply.add_argument("--approve-plan", required=True)
    apply.set_defaults(handler=command_apply)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except UpdateError as exc:
        print(str(exc), file=sys.stderr)
        return exc.exit_code
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        json.JSONDecodeError,
    ) as exc:
        print(f"FATAL: updater 実行失敗: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

