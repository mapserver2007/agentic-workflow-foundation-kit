"""承認済み tech_contract から resolved manifest への決定論投影。"""
from __future__ import annotations

import json
from pathlib import Path

import tech_contract as tc  # noqa: E402


def gate_command_for_profile(profile: str) -> str:
    if profile == "foundation":
        return "bin/foundation-gate self"
    if profile == "application":
        return "bin/quality-gate verify"
    raise tc.SchemaError(
        "classification.profile は foundation または application が必要です"
    )


def project_quality_gate(contract: dict) -> dict:
    """`project.quality_gate` への投影。selector である profile だけを書く。

    段ごとの argv は、`bin/quality-gate` が実行時に読む設定（`quality_gate_runtime_from_contract`）へ
    投影する。生成物のパス（旧 gen_artifact_paths）は廃止した（ADR-0001）。
    """
    classification = contract.get("classification") or {}
    profile = classification.get("profile")
    if profile not in {"foundation", "application"}:
        raise tc.SchemaError(
            "classification.profile は foundation または application が必要です"
        )
    return {"profile": profile}


def coderabbit_from_contract(contract: dict) -> dict:
    review = (contract.get("review") or {}).get("coderabbit")
    if not isinstance(review, dict):
        raise tc.SchemaError("tech_contract.review.coderabbit が不正です")
    required = {"enabled", "language", "tools_enabled", "tools_disabled", "path_filters", "path_instructions"}
    if not required.issubset(review):
        raise tc.SchemaError("tech_contract.review.coderabbit が完全ではありません")
    return dict(review)


def domain_docs_from_contract(contract: dict) -> dict:
    resolved = (contract.get("domain_docs") or {}).get("resolved")
    if not isinstance(resolved, dict):
        raise tc.SchemaError("tech_contract.domain_docs.resolved が不正です")
    return dict(resolved)


# bin/quality-gate が実行時に読む設定（ADR-0001）。段ごとの argv を承認済み contract から写す。
# gen だけが任意で、contract に無ければ設定にも書かない（実行時は SKIP になる）。
QUALITY_GATE_RUNTIME_STAGES = ("gen", "build", "lint", "test")
QUALITY_GATE_RUNTIME_OPTIONAL = frozenset({"gen"})
QUALITY_GATE_RUNTIME_DEFAULT_WORK_TREE = "."


def render_quality_gate_runtime_yaml(stages: dict, work_tree: str = QUALITY_GATE_RUNTIME_DEFAULT_WORK_TREE) -> str:
    """設定ファイル本体（YAML）を描画する。スカラは JSON 文字列として書き、quote の逃しを避ける。"""
    lines = ["quality_gate:", f"  work_tree: {json.dumps(work_tree, ensure_ascii=False)}"]
    for stage in QUALITY_GATE_RUNTIME_STAGES:
        argv = stages.get(stage)
        if argv is None:
            continue
        lines.append(f"  {stage}:")
        lines.extend(f"    - {json.dumps(arg, ensure_ascii=False)}" for arg in argv)
    return "\n".join(lines)


def quality_gate_runtime_from_contract(contract: dict) -> dict:
    quality = contract.get("quality_gate")
    if not isinstance(quality, dict):
        raise tc.SchemaError("tech_contract.quality_gate が不正です")
    stages: dict = {}
    for stage in QUALITY_GATE_RUNTIME_STAGES:
        item = quality.get(stage)
        if item is None and stage in QUALITY_GATE_RUNTIME_OPTIONAL:
            continue
        argv = (item or {}).get("argv") if isinstance(item, dict) else None
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a for a in argv):
            raise tc.SchemaError(f"tech_contract.quality_gate.{stage}.argv が不正です")
        stages[stage] = list(argv)
    return {"yaml": render_quality_gate_runtime_yaml(stages)}


def _dot_dir_from_rel(rel: str) -> str | None:
    """writes/marker 相対 path から ignore 対象ドットディレクトリを導出する。

    ルート直下ファイル（スラッシュ無し）は除外する。先頭セグメントが `.` で
    始まるときだけ `{name}/` を返す。技術名推論は行わない。
    """
    if not isinstance(rel, str) or not rel.strip():
        return None
    normalized = rel.replace("\\", "/").strip()
    if normalized.startswith("/") or ".." in Path(normalized).parts:
        return None
    parts = [p for p in normalized.split("/") if p]
    if not parts:
        return None
    # ルート直下ファイル（例: pnpm-lock.yaml / .env）は除外
    if len(parts) == 1 and not normalized.endswith("/"):
        return None
    first = parts[0]
    if first.startswith(".") and first not in {".", ".."}:
        return f"{first}/"
    return None


def project_ignore_dirs(contract: dict) -> list[str]:
    """tech_contract.provisioning writes + postcondition marker から ignore_dirs を導出。"""
    collected: list[str] = []
    provisioning = contract.get("provisioning") or {}
    actions = provisioning.get("command_actions") or []
    if not isinstance(actions, list):
        return []
    for action in actions:
        if not isinstance(action, dict):
            continue
        writes = action.get("writes") or []
        if isinstance(writes, list):
            for item in writes:
                if isinstance(item, str):
                    collected.append(item)
        posts = action.get("postconditions") or []
        if isinstance(posts, list):
            for post in posts:
                if not isinstance(post, dict):
                    continue
                marker = post.get("marker")
                if isinstance(marker, str):
                    collected.append(marker)
    dirs: set[str] = set()
    for rel in collected:
        derived = _dot_dir_from_rel(rel)
        if derived is not None:
            dirs.add(derived)
    return sorted(dirs)


def apply_contract_projection(manifest: dict, root_manifest_path: str) -> dict:
    """overlay 後の manifest に contract 投影を上書き適用する。"""
    path = Path(root_manifest_path)
    design_doc = tc.resolve_design_doc(path)
    contract = tc.load_approved(path, design_doc)
    merged = dict(manifest)
    project = dict(merged.get("project") or {})
    project["quality_gate"] = project_quality_gate(contract)
    project["ignore_dirs"] = project_ignore_dirs(contract)
    merged["project"] = project
    merged["coderabbit"] = coderabbit_from_contract(contract)
    merged["domain_docs"] = domain_docs_from_contract(contract)
    merged["quality_gate_runtime"] = quality_gate_runtime_from_contract(contract)
    session = dict(merged.get("session") or {})
    verification = dict(session.get("verification") or {})
    verification["gate_command"] = gate_command_for_profile(project["quality_gate"]["profile"])
    session["verification"] = verification
    merged["session"] = session
    return merged
