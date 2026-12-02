#!/usr/bin/env python3
"""immutable design docs と root manifest を解決して engine を実行する foundation 専用ラッパー。"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(SKILL_DIR)))
ENGINE_DIR = os.path.join(ROOT, ".cursor", "skills", "agentic-workflow-engine", "scripts")
if ENGINE_DIR not in sys.path:
    sys.path.insert(0, ENGINE_DIR)

import genlib  # noqa: E402

if HERE not in sys.path:
    sys.path.insert(0, HERE)
from yaml_emitter import dump_yaml_text  # noqa: E402
from resolve_budget_thresholds import resolve as resolve_budget_thresholds  # noqa: E402

ROOT_OVERLAY_KEYS = (
    "project",
    "tech_contract",
    "session",
    "domain_docs",
    "code_review",
    "github_pr",
    "github_issue",
    "coderabbit",
    "agent_workflow",
    "cross_repo_knowledge",
    "deep_thinking",
    "requirement_analysis",
    "agent_kaizen",
    "foundation",
    "github_access",
)
FRAMEWORK_OVERLAY_KEYS = ("accd_axes",)
UPSTREAM_DESIGN_INPUTS = (
    (
        ".cursor/docs/AI_AGENT_UNIFIED_DESIGN.md",
        "session-management-and-layered-architecture",
    ),
    (
        ".cursor/docs/AI_BUSINESS_AGENT_SUITE.md",
        "agent-conduct-and-accd",
    ),
)


def dump_manifest(manifest: dict) -> str:
    """engine の最小 YAML ローダが読める block style YAML を返す。"""
    return dump_yaml_text(manifest)


def _normalize_accd_axis(axis: dict, base: dict | None = None) -> dict:
    normalized = dict(base or {})
    normalized.update(axis)
    if "adopted" not in axis and axis.get("impl"):
        normalized["adopted"] = axis["impl"]
    if "adopted" not in normalized:
        normalized["adopted"] = "軽量実装（開発型 / パイプライン型 / ドキュメント型では自動採用）"
    if "not_adopted" not in normalized:
        normalized["not_adopted"] = "BAS 固有の重い機構（経営型で必要時のみ検討）"
    return normalized


def _merge_accd_axes(seed_axes, overlay_axes):
    if not isinstance(overlay_axes, list):
        return seed_axes

    seed_by_id = {
        axis.get("id"): axis
        for axis in seed_axes or []
        if isinstance(axis, dict) and axis.get("id")
    }
    overlay_by_id = {
        axis.get("id"): axis
        for axis in overlay_axes
        if isinstance(axis, dict) and axis.get("id")
    }

    merged = []
    seen = set()
    for axis in seed_axes or []:
        if not isinstance(axis, dict):
            merged.append(axis)
            continue
        axis_id = axis.get("id")
        override = overlay_by_id.get(axis_id)
        merged.append(_normalize_accd_axis(override or {}, axis))
        seen.add(axis_id)

    for axis in overlay_axes:
        if not isinstance(axis, dict):
            continue
        axis_id = axis.get("id")
        if axis_id in seen:
            continue
        merged.append(_normalize_accd_axis(axis, seed_by_id.get(axis_id)))
    return merged


def _apply_framework_overlay(merged: dict, overlay: dict) -> dict:
    overlay_framework = overlay.get("framework")
    if not isinstance(overlay_framework, dict):
        return merged

    framework = dict(merged.get("framework") or {})
    for key in FRAMEWORK_OVERLAY_KEYS:
        if key == "accd_axes" and key in overlay_framework:
            framework[key] = _merge_accd_axes(
                framework.get("accd_axes") or [],
                overlay_framework.get("accd_axes"),
            )
    merged["framework"] = framework
    return merged


def _upstream_design_metadata() -> list[dict]:
    """immutable upstream docs の存在と fingerprint を resolved manifest に記録する。"""
    items = []
    for rel_path, role in UPSTREAM_DESIGN_INPUTS:
        abs_path = os.path.join(ROOT, rel_path)
        item = {
            "path": rel_path,
            "role": role,
            "status": "missing",
            "sha256": "",
        }
        if os.path.isfile(abs_path):
            item["status"] = "present"
            item["sha256"] = genlib.sha256_file(abs_path)
        items.append(item)
    return items


def _apply_upstream_design_inputs(merged: dict) -> dict:
    """統一設計書を stateless input として resolved manifest にだけ反映する。"""
    framework = dict(merged.get("framework") or {})
    framework["upstream_design_inputs"] = _upstream_design_metadata()

    handoff = dict(framework.get("handoff") or {})
    handoff["resolved_policy"] = (
        "immutable upstream docs + seed defaults + root manifest から、"
        "毎回一時 resolved manifest/templates を生成して engine に渡す"
    )
    framework["handoff"] = handoff
    merged["framework"] = framework
    return merged


def _is_feature_enabled(manifest: dict, feature: str) -> bool:
    """feature トグルを評価する。

    トップレベル（code_review / agent_workflow）と dot パス
    （agent_workflow.orchestrator_skill / agent_workflow.maintenance_docs）に対応する。
    requirement_analysis は agent_workflow.enabled が真のときだけ有効になる。
    末端が dict で enabled キーを持つ場合はその値を、それ以外は truthiness を返す。
    """
    if not feature:
        return False
    if feature == "requirement_analysis" or feature.startswith("requirement_analysis."):
        parent = manifest.get("agent_workflow")
        if not isinstance(parent, dict) or not bool(parent.get("enabled")):
            return False
    node: object = manifest
    parts = feature.split(".")
    for i, part in enumerate(parts):
        if not isinstance(node, dict):
            return False
        if i > 0 and "enabled" in node and not bool(node["enabled"]):
            return False
        node = node.get(part)
        if node is None:
            return False
        if i == len(parts) - 1:
            if isinstance(node, dict) and "enabled" in node:
                return bool(node.get("enabled"))
            return bool(node)
    return False


_LEGACY_WORKFLOW_KEY = "execute_skill"
_CANONICAL_WORKFLOW_KEY = "orchestrator_skill"


def _migrate_agent_workflow_keys(manifest: dict) -> dict:
    """agent_workflow.execute_skill → orchestrator_skill の正規化（fail-closed）。

    - 旧キーのみ → 新キーへ移行
    - 新旧が同値で併存 → 旧キーを除去
    - 新旧が異なる値で併存 → exit 2（暗黙の選択をしない）
    """
    aw = manifest.get("agent_workflow")
    if not isinstance(aw, dict):
        return manifest

    has_old = _LEGACY_WORKFLOW_KEY in aw
    has_new = _CANONICAL_WORKFLOW_KEY in aw

    if has_old and has_new:
        if aw[_LEGACY_WORKFLOW_KEY] != aw[_CANONICAL_WORKFLOW_KEY]:
            print(
                f"FATAL: agent_workflow に旧キー '{_LEGACY_WORKFLOW_KEY}: {aw[_LEGACY_WORKFLOW_KEY]}' と "
                f"新キー '{_CANONICAL_WORKFLOW_KEY}: {aw[_CANONICAL_WORKFLOW_KEY]}' が異なる値で併存。"
                f"手動で解決してください。",
                file=sys.stderr,
            )
            sys.exit(2)
        del aw[_LEGACY_WORKFLOW_KEY]
        print(f"[migrate] agent_workflow.{_LEGACY_WORKFLOW_KEY} を除去（同値の {_CANONICAL_WORKFLOW_KEY} が存在）")
    elif has_old and not has_new:
        aw[_CANONICAL_WORKFLOW_KEY] = aw.pop(_LEGACY_WORKFLOW_KEY)
        print(f"[migrate] agent_workflow.{_LEGACY_WORKFLOW_KEY} → {_CANONICAL_WORKFLOW_KEY} へ移行")

    return manifest


def _migrate_root_manifest_file(root_manifest_path: str) -> int:
    """root manifest ファイルのテキストレベルで旧キーを正規化する。

    dict レベルの検証は _migrate_agent_workflow_keys で行うため、
    ここでは検証済みのテキスト置換のみ行う。0=更新あり/不要、2=競合。
    """
    if not os.path.isfile(root_manifest_path):
        return 0

    with open(root_manifest_path, "r", encoding="utf-8") as f:
        text = f.read()

    import re

    old_key_pat = re.compile(r"^(\s+)execute_skill:", re.MULTILINE)
    new_key_pat = re.compile(r"^(\s+)orchestrator_skill:", re.MULTILINE)
    old_matches = old_key_pat.findall(text)
    new_matches = new_key_pat.findall(text)

    if not old_matches:
        return 0

    if old_matches and new_matches:
        old_line = re.search(r"^\s+execute_skill:\s*(.+)$", text, re.MULTILINE)
        new_line = re.search(r"^\s+orchestrator_skill:\s*(.+)$", text, re.MULTILINE)
        if old_line and new_line and old_line.group(1).strip() != new_line.group(1).strip():
            print(
                "FATAL: root manifest に execute_skill と orchestrator_skill が異なる値で併存。",
                file=sys.stderr,
            )
            return 2
        updated = re.sub(
            r"^\s+execute_skill:.*\n?",
            "",
            text,
            count=1,
            flags=re.MULTILINE,
        )
    else:
        updated = re.sub(r"execute_skill", "orchestrator_skill", text)
    updated = re.sub(
        r"execute-agent-workflow",
        "workflow-orchestrator",
        updated,
    )

    if updated != text:
        with open(root_manifest_path, "w", encoding="utf-8") as f:
            f.write(updated)
        print(f"[migrate] root manifest のテキストレベル正規化完了: {root_manifest_path}")
    return 0


def _cleanup_legacy_skill_dir() -> int:
    """旧生成ディレクトリ .cursor/skills/execute-agent-workflow/ を安全に削除する。

    - 生成マーカー（agentic-workflow-foundation スキルの生成物）が確認できる SKILL.md のみ削除
    - 想定外の内容・追加ファイルがある場合は exit 2
    - 新スキルが存在しない場合は exit 2（新旧同時不在を防止）
    """
    legacy_dir = os.path.join(ROOT, ".cursor", "skills", "execute-agent-workflow")
    new_dir = os.path.join(ROOT, ".cursor", "skills", "workflow-orchestrator")

    if not os.path.isdir(legacy_dir):
        return 0

    if not os.path.isdir(new_dir):
        print(
            "FATAL: 旧ディレクトリ execute-agent-workflow が存在するが "
            "新ディレクトリ workflow-orchestrator が未生成。先に generate を実行してください。",
            file=sys.stderr,
        )
        return 2

    entries = os.listdir(legacy_dir)
    if set(entries) != {"SKILL.md"}:
        print(
            f"FATAL: execute-agent-workflow/ に想定外のファイルが存在: {entries}. "
            f"手動で確認してください。",
            file=sys.stderr,
        )
        return 2

    skill_path = os.path.join(legacy_dir, "SKILL.md")
    with open(skill_path, "r", encoding="utf-8") as f:
        content = f.read()
    if "agentic-workflow-foundation" not in content:
        print(
            "FATAL: execute-agent-workflow/SKILL.md に生成マーカーがありません。手動で確認してください。",
            file=sys.stderr,
        )
        return 2

    shutil.rmtree(legacy_dir)
    print("[cleanup] 旧ディレクトリ .cursor/skills/execute-agent-workflow/ を安全に削除")
    return 0


def _cleanup_legacy_decisions_record() -> int:
    """廃止された .cursor/skills/decisions-record/ を安全に削除する。"""
    legacy_dir = os.path.join(ROOT, ".cursor", "skills", "decisions-record")
    if not os.path.isdir(legacy_dir):
        return 0
    entries = os.listdir(legacy_dir)
    if not entries:
        shutil.rmtree(legacy_dir)
        print("[cleanup] .cursor/skills/decisions-record/（空）を削除")
        return 0
    if set(entries) != {"SKILL.md"}:
        print(f"FATAL: decisions-record/ に想定外のファイル: {entries}", file=sys.stderr)
        return 2
    skill_path = os.path.join(legacy_dir, "SKILL.md")
    with open(skill_path, "r", encoding="utf-8") as f:
        content = f.read()
    if "agentic-workflow-foundation" not in content:
        print("FATAL: decisions-record/SKILL.md に生成マーカーなし", file=sys.stderr)
        return 2
    shutil.rmtree(legacy_dir)
    print("[cleanup] .cursor/skills/decisions-record/ を削除")
    return 0


_LEGACY_WORKFLOW_DOCS = {
    "02-task-decision.md": "# ①退出ゲート — タスク確定の判定",
    "03-report-creation.md": "# ③ タスクレポートの作成",
    "04-implementation.md": "# ④ 実装の実行",
    "05-testing.md": "# ⑤ テスト実装",
    "06-pr-review.md": "# ⑥ PR レビュー検証",
    "07-completion.md": "# ⑦ 完了報告",
}


def _cleanup_legacy_workflow_docs() -> int:
    """連番化前の生成済み step docs を生成マーカー付きの内容だけ安全に削除する。"""
    workflow_dir = os.path.join(ROOT, "docs", "agent-tasks", "agent-workflow")
    for filename, expected_heading in _LEGACY_WORKFLOW_DOCS.items():
        path = os.path.join(workflow_dir, filename)
        if not os.path.isfile(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            first_line = f.readline().rstrip("\n")
        if first_line != expected_heading:
            print(
                f"FATAL: 旧 step doc '{path}' の内容が想定と異なります。"
                "手動で確認してください。",
                file=sys.stderr,
            )
            return 2
        os.remove(path)
        print(f"[cleanup] 旧 step doc を削除: {path}")
    return 0


_PROJECT_GATE_UNSAFE_CHARS = set('"\\$`')


def _validate_project_gate_command(manifest: dict) -> None:
    """agent_workflow.step6.project_gate_command を生成前に検証する。

    - 未設定 / None: 既存動作（プロジェクトゲートなし）
    - 設定時: 非空の文字列リスト。空文字列・改行・シェル展開を壊す文字は exit 2
    """
    aw = manifest.get("agent_workflow")
    if not isinstance(aw, dict):
        return
    step6 = aw.get("step6")
    if not isinstance(step6, dict):
        return
    cmd = step6.get("project_gate_command")
    if cmd is None:
        return
    if not isinstance(cmd, list) or len(cmd) == 0:
        print(
            "FATAL: agent_workflow.step6.project_gate_command は非空の文字列リストが必要です",
            file=sys.stderr,
        )
        sys.exit(2)
    for i, elem in enumerate(cmd):
        if not isinstance(elem, str):
            print(
                f"FATAL: project_gate_command[{i}] が文字列ではありません: {type(elem).__name__}",
                file=sys.stderr,
            )
            sys.exit(2)
        if elem == "":
            print(
                f"FATAL: project_gate_command[{i}] が空文字列です",
                file=sys.stderr,
            )
            sys.exit(2)
        if "\n" in elem:
            print(
                f"FATAL: project_gate_command[{i}] に改行が含まれています",
                file=sys.stderr,
            )
            sys.exit(2)
        unsafe = _PROJECT_GATE_UNSAFE_CHARS & set(elem)
        if unsafe:
            print(
                f"FATAL: project_gate_command[{i}] に禁止文字が含まれています: {sorted(unsafe)}",
                file=sys.stderr,
            )
            sys.exit(2)


def _validate_report_id_contract(manifest: dict) -> None:
    """agent_workflow のレポート ID 契約を生成前に fail-closed で検証する。"""
    aw = manifest.get("agent_workflow")
    if not isinstance(aw, dict):
        return
    ticket = aw.get("ticket")
    ticket_format = ticket.get("format") if isinstance(ticket, dict) else None
    if not isinstance(ticket_format, str) or not ticket_format.strip():
        print(
            "FATAL: agent_workflow.ticket.format は空でない文字列の正規表現が必要です",
            file=sys.stderr,
        )
        sys.exit(2)
    try:
        ticket_re = re.compile(ticket_format)
    except re.error as exc:
        print(
            f"FATAL: agent_workflow.ticket.format が不正な正規表現です: {exc}",
            file=sys.stderr,
        )
        sys.exit(2)

    example = ticket.get("example") if isinstance(ticket, dict) else None
    if not isinstance(example, str) or not example:
        print(
            "FATAL: agent_workflow.ticket.example は空でない文字列が必要です",
            file=sys.stderr,
        )
        sys.exit(2)
    if ticket_re.fullmatch(example) is None:
        print(
            "FATAL: agent_workflow.ticket.example は ticket.format に完全一致する必要があります",
            file=sys.stderr,
        )
        sys.exit(2)
    if ticket_re.fullmatch(f"{example}-x") is not None:
        print(
            "FATAL: agent_workflow.ticket.format が slug を取り込んでいます",
            file=sys.stderr,
        )
        sys.exit(2)
    if aw.get("report_slug_format") != "{ticket}-{slug}":
        print(
            "FATAL: agent_workflow.report_slug_format は '{ticket}-{slug}' である必要があります",
            file=sys.stderr,
        )
        sys.exit(2)


def _filter_outputs_by_features(manifest: dict) -> dict:
    """feature フラグが無効な outputs エントリを除外する。

    outputs[].feature が指定されている場合、対応する feature トグルが
    truthy でなければそのエントリを生成対象から除外する。
    feature が未指定の outputs はそのまま通過する。

    feature がリスト（例: [code_review, github_pr]）の場合は OR 判定:
    いずれか1つでも enabled なら生成対象に含める。
    """
    outputs = manifest.get("outputs") or []
    filtered = []
    for out in outputs:
        # requirement-analysis が workflow の深度判定を担う場合、旧
        # workflow-triage.md は生成しない。generate 後の legacy cleanup と
        # outputs カタログが矛盾すると audit/check が失敗するため、解決済み
        # manifest の段階で除外する。
        if (
            out.get("path")
            == ".cursor/skills/deep-thinking/references/workflow-triage.md"
            and _is_feature_enabled(manifest, "requirement_analysis")
        ):
            continue
        feature = out.get("feature")
        if feature is None:
            filtered.append(out)
            continue
        features = feature if isinstance(feature, list) else [feature]
        if any(_is_feature_enabled(manifest, f) for f in features):
            filtered.append(out)
    for out in filtered:
        _resolve_required_sections(manifest, out)
    manifest["outputs"] = filtered
    return manifest


def _resolve_required_sections(manifest: dict, out: dict) -> None:
    """required_sections の条件付き項目を、feature に応じて文字列へ展開する。

    項目は文字列（常に必須）か、`{text, feature}` のマッピング（feature が有効なときだけ必須）。
    出力側のテンプレートが feature で記述を省く節を、audit が無条件に要求しないようにする。
    engine（audit.py）には展開後の文字列リストだけを渡す。
    """
    items = out.get("required_sections")
    if not items:
        return
    resolved = []
    for item in items:
        if not isinstance(item, dict):
            resolved.append(item)
            continue
        text = item.get("text")
        feature = item.get("feature")
        features = feature if isinstance(feature, list) else [feature]
        valid_features = bool(features) and all(
            isinstance(f, str) and bool(f) for f in features
        )
        if not isinstance(text, str) or not text or not valid_features:
            print(
                f"FATAL: {out.get('path')} の required_sections は文字列か "
                f"{{text, feature}} である必要があります: {item!r}",
                file=sys.stderr,
            )
            sys.exit(2)
        if any(_is_feature_enabled(manifest, f) for f in features):
            resolved.append(text)
    out["required_sections"] = resolved


def _disabled_feature_leftovers(
    all_outputs: list[dict],
    enabled_outputs: list[dict],
    work_root: str,
) -> list[dict]:
    """feature が無効なため生成対象から外れたが、work_root に既存ファイルが残っている outputs を返す。

    split（ディレクトリ単位の出力）と marker（管理ブロックの upsert。ファイルは他用途と共有）は
    ファイル単位の残骸と言えないため対象外とする。
    """
    enabled_paths = {out.get("path") for out in enabled_outputs}
    leftovers = []
    for out in all_outputs:
        path = out.get("path")
        if not path or path in enabled_paths:
            continue
        if out.get("mode") in ("split", "marker"):
            continue
        if os.path.lexists(os.path.join(work_root, path)):
            leftovers.append(out)
    return leftovers


def _warn_disabled_feature_leftovers(
    seed_manifest_path: str,
    manifest: dict,
    work_root: str,
) -> None:
    """無効化された feature の既存ファイルを WARN で列挙する。削除はしない。"""
    seed_outputs = genlib.load_manifest(seed_manifest_path).get("outputs") or []
    leftovers = _disabled_feature_leftovers(
        seed_outputs, manifest.get("outputs") or [], work_root
    )
    if not leftovers:
        return
    print(
        f"WARN: 無効化された feature に属する既存ファイルが {len(leftovers)} 件残っています"
        "（生成対象から外れただけで、削除はしません。不要なら手動で削除してください）:"
    )
    for out in leftovers:
        feature = out.get("feature")
        label = ", ".join(feature) if isinstance(feature, list) else feature
        print(f"  - {out['path']} (feature: {label})")


def _apply_derived_budget_thresholds(merged: dict) -> dict:
    """ウィンドウサイズから budget_thresholds を再導出する。

    入力 SoT は project.context_budget.min_context_window_tokens のみ。
    root の framework.budget_thresholds は読まない。未設定時は 200K tier。
    結果は merged だけを更新し、manifest ファイルへは書き戻さない。
    """
    project = merged.get("project")
    ctx = project.get("context_budget") if isinstance(project, dict) else None
    raw = ctx.get("min_context_window_tokens") if isinstance(ctx, dict) else None
    if raw is None:
        min_window = 200000
    else:
        if isinstance(raw, bool) or not isinstance(raw, (int, str)):
            print(
                "FATAL: project.context_budget.min_context_window_tokens は整数必須です: "
                f"{raw!r}",
                file=sys.stderr,
            )
            sys.exit(2)
        try:
            min_window = int(raw)
        except ValueError:
            print(
                "FATAL: project.context_budget.min_context_window_tokens は整数必須です: "
                f"{raw!r}",
                file=sys.stderr,
            )
            sys.exit(2)
        if min_window <= 0:
            print(
                "FATAL: project.context_budget.min_context_window_tokens は正の整数必須です: "
                f"{raw!r}",
                file=sys.stderr,
            )
            sys.exit(2)
    framework = dict(merged.get("framework") or {})
    framework["budget_thresholds"] = resolve_budget_thresholds(min_window)
    merged["framework"] = framework
    return merged


def resolved_manifest(seed_manifest_path: str, root_manifest_path: str) -> dict:
    manifest = genlib.load_manifest(seed_manifest_path)
    if not os.path.isfile(root_manifest_path):
        manifest = _apply_derived_budget_thresholds(manifest)
        _validate_project_gate_command(manifest)
        _validate_report_id_contract(manifest)
        return _filter_outputs_by_features(_apply_upstream_design_inputs(manifest))

    overlay = genlib.load_manifest(root_manifest_path)
    _migrate_agent_workflow_keys(overlay)
    merged = dict(manifest)
    for key in ROOT_OVERLAY_KEYS:
        if key not in overlay:
            continue
        if (
            key in merged
            and isinstance(merged[key], dict)
            and isinstance(overlay[key], dict)
        ):
            merged[key] = genlib.deep_merge(merged[key], overlay[key])
        else:
            merged[key] = overlay[key]
    merged = _apply_framework_overlay(merged, overlay)
    merged = _apply_derived_budget_thresholds(merged)
    merged = _apply_upstream_design_inputs(merged)
    _validate_project_gate_command(merged)
    _validate_report_id_contract(merged)
    merged = _inject_approved_tech_contract(merged, root_manifest_path)
    return _filter_outputs_by_features(merged)


def _inject_approved_tech_contract(manifest: dict, root_manifest_path: str) -> dict:
    """承認済み契約を検証し、consumer 投影を overlay 上書き不能な順序で適用する。"""
    if not isinstance(manifest.get("tech_contract"), dict):
        return manifest
    import contract_projection as cp  # noqa: WPS433

    return cp.apply_contract_projection(manifest, root_manifest_path)


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _find_top_block(lines, key: str):
    """インデント0の `key:` 行から、その配下（インデント>0）が続く範囲を返す。"""
    start = None
    for idx, line in enumerate(lines):
        if line.rstrip() == f"{key}:" and _indent_of(line) == 0:
            start = idx
            break
    if start is None:
        return None, None
    last = start
    j = start + 1
    while j < len(lines):
        if lines[j].strip() == "":
            j += 1
            continue
        if _indent_of(lines[j]) > 0:
            last = j
            j += 1
            continue
        break
    return start, last


_BOOTSTRAP_DEAD_BLOCKS = ("outputs", "quality_gate_contract", "quality_gate_runtime")


def _strip_dead_blocks(lines: list[str]) -> list[str]:
    """bootstrap 時に root へ持ち込まないトップレベルブロックとその直前コメントを削除する。

    _BOOTSTRAP_DEAD_BLOCKS に列挙されたキーのブロック本体と、直前の連続コメント群を除去する。
    seed には outputs / quality_gate_runtime が SoT / schema-default として存在するが、
    resolved_manifest() は seed の outputs を基底に使い ROOT_OVERLAY_KEYS にこれらを含めないため、
    root に複製しても生成に使われない死蔵になる。
    quality_gate_contract は廃止済み（ADR-0001）だが、既存 root に残った旧ブロックを除去するため列挙を残す。
    """
    for key in _BOOTSTRAP_DEAD_BLOCKS:
        start, last = _find_top_block(lines, key)
        if start is None:
            continue
        end = last + 1
        while end < len(lines) and lines[end].strip() == "":
            end += 1
        begin = start
        while begin > 0 and (lines[begin - 1].strip().startswith("#") or lines[begin - 1].strip() == ""):
            begin -= 1
            if lines[begin].strip() == "" and (begin == 0 or not lines[begin - 1].strip().startswith("#")):
                break
        lines = lines[:begin] + lines[end:]
    return lines


def bootstrap_root_manifest(seed_manifest_path: str, root_manifest_path: str) -> int:
    """root manifest の framework 同期と死蔵ブロック除去を行う。

    - framework: seed を単一 SoT として root へ同期（生成は seed 基底）
    - outputs / quality_gate_runtime（と旧 quality_gate_contract）: ROOT_OVERLAY_KEYS に含まれず
      生成に使われないため、root に持ち込まない（seed が単一 SoT）
    """
    with open(seed_manifest_path, "r", encoding="utf-8") as f:
        seed_text = f.read()

    if not os.path.isfile(root_manifest_path):
        newline = "\r\n" if "\r\n" in seed_text else "\n"
        seed_lines = [ln.rstrip("\r") for ln in seed_text.split("\n")]
        new_lines = _strip_dead_blocks(list(seed_lines))
        new_text = newline.join(new_lines)
        with open(root_manifest_path, "w", encoding="utf-8") as f:
            f.write(new_text)
        print("[bootstrap] PASS: root manifest を seed から新規生成（project.* は Phase 1.5 で確定）")
        return 0

    with open(root_manifest_path, "r", encoding="utf-8") as f:
        root_text = f.read()

    newline = "\r\n" if "\r\n" in root_text else "\n"
    seed_lines = [ln.rstrip("\r") for ln in seed_text.split("\n")]
    root_lines = [ln.rstrip("\r") for ln in root_text.split("\n")]

    s_start, s_last = _find_top_block(seed_lines, "framework")
    r_start, r_last = _find_top_block(root_lines, "framework")
    if s_start is None or r_start is None:
        print("[bootstrap] ERROR: framework ブロックを特定できない", file=sys.stderr)
        return 2

    framework_block = seed_lines[s_start:s_last + 1]
    new_lines = root_lines[:r_start] + framework_block + root_lines[r_last + 1:]
    new_lines = _strip_dead_blocks(new_lines)
    new_text = newline.join(new_lines)
    changed = new_text != root_text

    if changed:
        with open(root_manifest_path, "w", encoding="utf-8", newline="") as f:
            f.write(new_text)
    print(f"[bootstrap] PASS: framework を seed から root へ同期（{'更新あり' if changed else '更新なし=冪等'}）")
    return 0


def prepare_skill_dir(resolved_dir: str, manifest: dict) -> str:
    with open(os.path.join(resolved_dir, "manifest.yaml"), "w", encoding="utf-8") as f:
        f.write(dump_manifest(manifest))
    shutil.copytree(
        os.path.join(SKILL_DIR, "templates"),
        os.path.join(resolved_dir, "templates"),
    )
    return resolved_dir


def _run_deep_thinking_validator(
    manifest: dict,
    work_root: str | None = None,
) -> int:
    """deep_thinking が有効なら静的契約検査を実行する。無効時は skip。"""
    if not _is_feature_enabled(manifest, "deep_thinking"):
        return 0
    audit_root = os.path.abspath(work_root or ROOT)
    config_path = os.path.join(audit_root, ".cursor", "skills", "deep-thinking", "config.yaml")
    from validate_deep_thinking import run as validate_run
    return validate_run(config_path)


def _run_requirement_analysis_validator(
    manifest: dict,
    work_root: str | None = None,
) -> int:
    """requirement_analysis が有効なら静的契約検査を実行する。無効時は skip。"""
    if not _is_feature_enabled(manifest, "requirement_analysis"):
        return 0
    audit_root = os.path.abspath(work_root or ROOT)
    config_path = os.path.join(
        audit_root, ".cursor", "skills", "requirement-analysis", "config.yaml",
    )
    deep_brief_path = os.path.join(
        audit_root, ".cursor", "skills", "requirement-analysis",
        "references", "deep-brief.md",
    )
    from validate_requirement_analysis import run as validate_run
    return validate_run(config_path, deep_brief_path, audit_root)


def _run_agent_kaizen_validator(
    manifest: dict,
    work_root: str | None = None,
) -> int:
    """agent_kaizen が有効なら静的契約検査を実行する。無効時は skip。"""
    if not _is_feature_enabled(manifest, "agent_kaizen"):
        return 0
    audit_root = os.path.abspath(work_root or ROOT)
    config_path = os.path.join(
        audit_root, ".cursor", "skills", "agent-kaizen", "config.yaml",
    )
    from validate_agent_kaizen import run as validate_run
    return validate_run(config_path)


def _cleanup_legacy_workflow_triage(manifest: dict) -> int:
    """requirement_analysis 有効時に旧 workflow-triage.md を安全に削除する。"""
    if not _is_feature_enabled(manifest, "requirement_analysis"):
        return 0
    triage_path = os.path.join(
        ROOT, ".cursor", "skills", "deep-thinking", "references", "workflow-triage.md",
    )
    if not os.path.isfile(triage_path):
        return 0
    with open(triage_path, "r", encoding="utf-8") as f:
        content = f.read()
    if "agentic-workflow-foundation" not in content and "即時起動条件" not in content:
        print(
            f"WARN: {triage_path} に生成マーカーがありません。手動で確認してください。",
        )
        return 0
    os.remove(triage_path)
    print(f"[cleanup] 旧ファイルを削除: {triage_path}（requirement-analysis へ移管済み）")
    return 0


def _run_worker_contract_validator(
    manifest: dict,
    work_root: str | None = None,
) -> int:
    """生成済み作業ツリーを対象に Worker Contract 整合テストを実行する。"""
    if not _is_feature_enabled(manifest, "agent_workflow"):
        return 0
    test_script = os.path.join(HERE, "test_worker_contract.py")
    if not os.path.isfile(test_script):
        print(
            f"[test_worker_contract] FATAL: test_worker_contract.py 不在: {test_script}",
            file=sys.stderr,
        )
        return 2
    audit_root = os.path.abspath(work_root or ROOT)
    child_env = os.environ.copy()
    child_env["AGENTIC_WORKFLOW_WORK_ROOT"] = audit_root
    try:
        return subprocess.call(
            [sys.executable, test_script],
            cwd=audit_root,
            env=child_env,
        )
    except OSError as exc:
        print(
            f"[test_worker_contract] FATAL: Worker Contract 検査を起動できません: {exc}",
            file=sys.stderr,
        )
        return 2


def _install_update_skill(
    destination_root: str | None = None,
    *,
    skip_if_source_absent: bool = False,
) -> int:
    """kit 内の updater 正本を個人スキルへ原子的に配置する。

    skip_if_source_absent=True のとき、updater 正本が ROOT に無ければ配置を省略して 0 を返す。
    updater は host 個人スキルとして配置する前提で、kit 本体を同期した対象アプリには
    置かれない。その対象アプリ内の generate が、生成後に配置失敗で exit 2 にならないようにする。
    配置先を明示した呼び出し（--update-skill-home）は、正本が無ければ従来どおり失敗させる。
    """
    source = Path(os.path.dirname(SKILL_DIR)) / "agentic-workflow-update"
    if skip_if_source_absent and not source.is_dir():
        print(
            "[KU-HOST-001] SKIP: updater 正本が無いため個人スキルの配置を省略します: "
            f"{source}"
        )
        return 0
    update_scripts = source / "scripts"
    if str(update_scripts) not in sys.path:
        sys.path.insert(0, str(update_scripts))
    try:
        from host_install import HostInstallError, install_host_updater
    except ImportError as exc:
        print(f"[KU-HOST-001] FATAL: host installer を読めません: {exc}", file=sys.stderr)
        return 2
    base = Path(
        destination_root
        or os.environ.get(
            "AGENTIC_WORKFLOW_UPDATE_HOME",
            os.path.expanduser("~/.cursor/skills"),
        )
    )
    try:
        destination = install_host_updater(source, base)
        print(f"[KU-HOST-001] PASS: 個人スキルを配置しました: {destination}")
        return 0
    except HostInstallError as exc:
        print(f"[KU-HOST-001] FATAL: 個人スキル配置に失敗しました: {exc}", file=sys.stderr)
        return 2


def run_engine(
    command: str,
    resolved_dir: str,
    manifest: dict | None = None,
    work_root: str | None = None,
    *,
    skip_seed_required_sections: bool = False,
) -> int:
    if skip_seed_required_sections and command != "audit":
        print(
            "FATAL: --skip-seed-required-sections は audit でのみ使用できます",
            file=sys.stderr,
        )
        return 2
    cwd = work_root or ROOT
    if command in ("generate", "check"):
        args = [
            sys.executable,
            os.path.join(ENGINE_DIR, "generate.py"),
            "--skill-dir",
            resolved_dir,
        ]
        if command == "check":
            args.append("--check")
    elif command == "audit":
        args = [
            sys.executable,
            os.path.join(ENGINE_DIR, "audit.py"),
            "--skill-dir",
            resolved_dir,
        ]
        if skip_seed_required_sections:
            args.append("--skip-seed-required-sections")
    else:
        raise ValueError(f"未知の command: {command}")
    rc = subprocess.call(args, cwd=cwd)
    if rc != 0:
        return rc
    if command == "audit" and manifest is not None:
        audit_root = os.path.abspath(work_root or ROOT)
        rc = _run_deep_thinking_validator(manifest, audit_root)
        if rc != 0:
            return rc
        rc = _run_requirement_analysis_validator(manifest, audit_root)
        if rc != 0:
            return rc
        rc = _run_agent_kaizen_validator(manifest, audit_root)
        if rc != 0:
            return rc
        return _run_worker_contract_validator(manifest, audit_root)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="foundation の resolved manifest で engine を実行する")
    parser.add_argument("command", choices=("generate", "audit", "check", "bootstrap"))
    parser.add_argument("--seed-manifest", default=os.path.join(SKILL_DIR, "manifest.yaml"))
    parser.add_argument("--root-manifest", default=os.path.join(ROOT, "manifest.yaml"))
    parser.add_argument("--work-root", help="generate/check の出力先リポジトリルート（省略時 kit ROOT）")
    parser.add_argument(
        "--skip-host-update",
        action="store_true",
        help="generate 成功後の個人 updater 配置を行わない（外部候補生成用。既定でも work-root 外では配置しない）",
    )
    parser.add_argument(
        "--update-skill-home",
        help="個人 updater の配置先 skills ディレクトリ（テスト用）",
    )
    parser.add_argument(
        "--skip-seed-required-sections",
        action="store_true",
        help="consumer updater 用: audit の seed は存在のみ検査する",
    )
    args = parser.parse_args(argv)
    if args.skip_seed_required_sections and args.command != "audit":
        print(
            "FATAL: --skip-seed-required-sections は audit でのみ使用できます",
            file=sys.stderr,
        )
        return 2
    work_root = os.path.abspath(args.work_root) if args.work_root else ROOT

    if args.command == "generate" and work_root == ROOT:
        rc = _migrate_root_manifest_file(args.root_manifest)
        if rc != 0:
            return rc

    if args.command == "bootstrap":
        try:
            return bootstrap_root_manifest(args.seed_manifest, args.root_manifest)
        except OSError as e:
            print(f"FATAL: bootstrap 失敗: {e}", file=sys.stderr)
            return 2

    # 公開 kit clone は root manifest を配布しないため、host updater の
    # 初回 bootstrap だけは生成入力なしで実行できるようにする。
    # --update-skill-home がない通常の generate は従来どおり入力不備で停止する。
    if (
        args.command == "generate"
        and args.update_skill_home is not None
        and not os.path.isfile(args.root_manifest)
    ):
        print(
            "[bootstrap] root manifest 不在のため host updater のみを配置します"
        )
        return _install_update_skill(args.update_skill_home)

    try:
        manifest = resolved_manifest(args.seed_manifest, args.root_manifest)
        resolved_parent = os.path.join(work_root, ".cursor", "skills")
        if args.command in ("generate", "check"):
            os.makedirs(resolved_parent, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix=".resolved-agentic-workflow-foundation-",
            dir=resolved_parent,
        ) as tmp_skill_dir:
            resolved_dir = prepare_skill_dir(tmp_skill_dir, manifest)
            rc = run_engine(
                args.command,
                resolved_dir,
                manifest,
                work_root=work_root,
                skip_seed_required_sections=args.skip_seed_required_sections,
            )
            if rc != 0:
                return rc
            if args.command == "generate" and work_root == ROOT:
                rc = _cleanup_legacy_workflow_docs()
                if rc != 0:
                    return rc
                rc = _cleanup_legacy_skill_dir()
                if rc != 0:
                    return rc
                rc = _cleanup_legacy_decisions_record()
                if rc != 0:
                    return rc
                rc = _cleanup_legacy_workflow_triage(manifest)
                if rc != 0:
                    return rc
            if args.command == "generate":
                _warn_disabled_feature_leftovers(args.seed_manifest, manifest, work_root)
            if (
                args.command == "generate"
                and not args.skip_host_update
                and (work_root == ROOT or args.update_skill_home is not None)
            ):
                rc = _install_update_skill(
                    args.update_skill_home,
                    skip_if_source_absent=args.update_skill_home is None,
                )
                if rc != 0:
                    return rc
            return 0
    except genlib.YamlError as e:
        print(f"FATAL: {e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"FATAL: resolved skill-dir 作成失敗: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        import tech_contract as tc  # noqa: WPS433

        if isinstance(e, tc.ContractError):
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        if isinstance(e, tc.SchemaError):
            print(f"FATAL: {e}", file=sys.stderr)
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())
