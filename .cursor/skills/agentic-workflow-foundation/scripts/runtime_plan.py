"""tech_contract runtime file action の plan・apply・preflight 実行。"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path

# いずれも quality_gate.<stage>.vessel が指せる kind（既存ファイルへ追記できるもの + 無ければ作るもの）。
FILE_KINDS = frozenset({
    "create-if-missing",
    "json-key-default",
    "owned-text-block",
})
BLOCK_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
PREFLIGHT_KINDS = frozenset({
    "executable-exists",
    "path-exists",
    "json-value-pattern",
    "json-key-present",
})


class PreflightFatal(Exception):
    """preflight 設定不正（exit 2）。"""


class PathSafetyError(PreflightFatal):
    """project root 外への write / resolve を拒否。"""


def digest_path(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "absent"


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def payload_digest(action: dict) -> str:
    payload = {k: v for k, v in action.items() if k != "evidence_ref"}
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def preflight_payload_digest(check: dict) -> str:
    payload = {k: v for k, v in check.items() if k not in {"guidance", "evidence_ref"}}
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _split_pointer(key: str) -> list[str]:
    if not key:
        raise ValueError("empty JSON pointer")
    return key.split(".")


def _set_at(doc: dict, parts: list[str], value: object) -> None:
    cur: dict = doc
    for part in parts[:-1]:
        nxt = cur.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[part] = nxt
        cur = nxt
    cur[parts[-1]] = copy.deepcopy(value)


def _walk_default_target(doc: dict, parts: list[str], key: str) -> bool:
    """既存 doc に key が既にあれば True。中間が mapping でなければ上書きせず ValueError。"""
    cur: object = doc
    for index, part in enumerate(parts):
        if not isinstance(cur, dict):
            raise ValueError(
                f"json-key-default: {'.'.join(parts[:index])!r} が mapping でないため {key!r} を既定追加できません"
            )
        if part not in cur:
            return False
        cur = cur[part]
    return True


def default_json_keys(current: dict, values: dict, owned_keys: list[str]) -> dict:
    """owned_keys のうち現在値に存在しない葉だけを追加する。既存の値は決して変更しない。"""
    merged = copy.deepcopy(current)
    for key in owned_keys:
        if key not in values:
            raise ValueError(f"missing value for owned key {key!r}")
        parts = _split_pointer(key)
        if _walk_default_target(merged, parts, key):
            continue
        _set_at(merged, parts, values[key])
    return merged


def block_markers(action: dict) -> tuple[str, str]:
    prefix = action["comment_prefix"]
    block_id = action["block_id"]
    return f"{prefix} >>> {block_id} managed >>>", f"{prefix} <<< {block_id} managed <<<"


def render_text_block(action: dict, existing: str | None) -> str | None:
    """管理ブロックを再計算した全文を返す。None は「ファイルを作らない」。

    - ブロック外に defined_pattern が見つかる entry は「実装済み」としてブロックから除く
    - 残る entry が無ければブロックごと除去する（ファイルが無ければ作らない）
    - ブロックが無ければ末尾に追記し、あれば同じ位置で置換する
    """
    start, end = block_markers(action)
    lines = existing.splitlines(keepends=True) if existing else []
    start_index: int | None = None
    end_index: int | None = None
    for index, line in enumerate(lines):
        stripped = line.rstrip("\r\n")
        if start_index is None and stripped == start:
            start_index = index
        elif start_index is not None and stripped == end:
            end_index = index
            break
    if start_index is not None and end_index is None:
        raise ValueError(f"{action['target']}: 管理ブロックの終端 {end!r} がありません")
    if start_index is None:
        before, after = lines, []
    else:
        before, after = lines[:start_index], lines[end_index + 1 :]
    outside = "".join(before) + "".join(after)
    # defined_pattern の照合は改行コードに依存させない（CRLF のファイルでも `$` が行末に合う）。
    # 書き戻す内容（outside）の改行は変換しない。
    matchable = outside.replace("\r\n", "\n")
    pending = [
        entry
        for entry in action["entries"]
        if not re.search(entry["defined_pattern"], matchable, re.MULTILINE)
    ]
    if not pending:
        return None if existing is None else outside
    # entry 間は空行 1 行で区切る（末尾の改行は正規化するため、content 側の末尾空行の有無に依存しない）
    body = "\n".join(e["content"].rstrip("\n") + "\n" for e in pending)
    block = f"{start}\n{body}{end}\n"
    if start_index is not None:
        return "".join(before) + block + "".join(after)
    head = outside
    if head and not head.endswith("\n"):
        head += "\n"
    if head and not head.endswith("\n\n"):
        head += "\n"
    return head + block


def _read_text_target(target: Path, rel: str) -> str | None:
    if not target.is_file():
        return None
    try:
        # newline="" で改行を変換せずに読む。CRLF を LF に変換すると、管理ブロック外の
        # 利用者の記述まで書き戻しで書き換わる。Path.read_text(newline=) は 3.13 以降のため open() を使う。
        with target.open("r", encoding="utf-8", newline="") as handle:
            return handle.read()
    except UnicodeDecodeError as exc:
        raise PreflightFatal(f"{rel}: UTF-8 として読めません（owned-text-block は text のみ）") from exc


def resolve_in_project(root: Path, rel: str) -> Path:
    if not isinstance(rel, str) or not rel.strip():
        raise PathSafetyError(f"invalid relative path: {rel!r}")
    if rel.startswith("/") or ".." in Path(rel).parts:
        raise PathSafetyError(f"path traversal forbidden: {rel!r}")
    root_real = root.resolve()
    candidate = (root / rel).resolve()
    try:
        candidate.relative_to(root_real)
    except ValueError as exc:
        raise PathSafetyError(f"path escapes project root: {rel!r}") from exc
    return candidate


def render_file_bytes(action: dict, root: Path) -> bytes:
    kind = action["kind"]
    target = resolve_in_project(root, action["target"])
    if kind == "json-key-default":
        current: dict = {}
        if target.is_file():
            current = _read_json_object(target, action["target"])
        merged = default_json_keys(current, action["values"], action["owned_keys"])
        if target.is_file() and merged == current:
            return target.read_bytes()  # 追加が無ければ利用者の整形を保つ
        return (json.dumps(merged, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    if kind == "owned-text-block":
        text = render_text_block(action, _read_text_target(target, action["target"]))
        return (text or "").encode("utf-8")
    if kind == "create-if-missing":
        if "content" in action:
            return str(action["content"]).encode("utf-8")
        if "values" in action:
            return (json.dumps(action["values"], indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        raise ValueError("create-if-missing requires content or values")
    raise ValueError(f"unsupported file action kind: {kind}")


def render_file_image(action: dict, root: Path) -> bytes | None:
    """適用後のファイル全文。None は「ファイルが作られない（不在のまま）」を表す。"""
    if action["kind"] == "owned-text-block":
        target = resolve_in_project(root, action["target"])
        text = render_text_block(action, _read_text_target(target, action["target"]))
        return None if text is None else text.encode("utf-8")
    return render_file_bytes(action, root)


def check_ownership_conflict(action: dict, root: Path) -> str | None:
    target = resolve_in_project(root, action["target"])
    if not target.is_file():
        return None
    existing = target.read_bytes()
    desired = render_file_bytes(action, root)
    if existing == desired:
        return None
    policy = action["conflict_policy"]
    if policy == "merge_owned":
        return None
    if policy == "fail":
        ownership = action["ownership"]
        label = "project-owned で" if ownership == "project" else ""
        return f"{action['target']} は {label}既存内容と異なります（fail）"
    return f"{action['target']} の conflict_policy では上書きできません"


def _atomic_write_bytes(path: Path, payload: bytes, default_mode: int = 0o644) -> None:
    """既存 mode を保って置換し、失敗時は一時ファイルを除去する。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    target_mode = stat.S_IMODE(path.stat().st_mode) if path.is_file() else default_mode
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            temp_name = tmp.name
            tmp.write(payload)
        os.chmod(temp_name, target_mode)
        os.replace(temp_name, path)
    except BaseException:
        if temp_name is not None:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
        raise


def apply_file_action(action: dict, root: Path, dry_run: bool = False) -> None:
    target = resolve_in_project(root, action["target"])
    conflict = check_ownership_conflict(action, root)
    if conflict:
        raise ValueError(conflict)
    if action["kind"] == "create-if-missing" and target.is_file():
        return
    content = render_file_image(action, root)
    if content is None or dry_run:
        return
    if target.is_file() and target.read_bytes() == content:
        return
    _atomic_write_bytes(target, content)


def collect_file_actions(contract: dict) -> list[dict]:
    raw = (contract.get("runtime_materialization") or {}).get("actions")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("runtime_materialization.actions must be a list")
    return list(raw)


def collect_preflight_checks(contract: dict) -> list[dict]:
    prov = contract.get("provisioning") or {}
    raw = prov.get("preflight_checks")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("provisioning.preflight_checks must be a list")
    return list(raw)


def _read_json_object(path: Path, label: str) -> dict:
    if not path.is_file():
        raise PreflightFatal(f"{label}: JSON target が存在しません: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise PreflightFatal(f"{label}: UTF-8 decode 失敗: {exc}") from exc
    except OSError as exc:
        raise PreflightFatal(f"{label}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PreflightFatal(f"{label}: JSON 解析失敗: {exc}") from exc
    if not isinstance(data, dict):
        raise PreflightFatal(f"{label}: JSON root は mapping である必要があります")
    return data


def _pattern_fullmatch(pattern: str, text: str, label: str) -> bool:
    try:
        compiled = re.compile(pattern)
    except re.error as exc:
        raise PreflightFatal(f"{label}.pattern が不正です: {exc}") from exc
    return compiled.fullmatch(text) is not None


def _json_pointer_get(data: object, pointer: str) -> object:
    parts = _split_pointer(pointer)
    cur = data
    for part in parts:
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def run_preflight(contract: dict, root: Path) -> list[str]:
    errors: list[str] = []
    file_actions = collect_file_actions(contract)
    policy = (contract.get("provisioning") or {}).get("policy")
    if not file_actions and policy != "none":
        errors.append("runtime_materialization.actions が空です")
    for index, check in enumerate(collect_preflight_checks(contract)):
        kind = check.get("kind")
        guidance = check.get("guidance") or "bin/project-setup --plan を確認してください"
        label = f"provisioning.preflight_checks[{index}]"
        try:
            if kind == "executable-exists":
                exe = check.get("executable")
                if not isinstance(exe, str) or not exe.strip():
                    raise PreflightFatal(f"{label}.executable は必須です")
                if shutil.which(exe) is None:
                    errors.append(f"{exe} がありません。{guidance}")
            elif kind == "path-exists":
                rel = check.get("target")
                if not isinstance(rel, str) or not rel.strip():
                    raise PreflightFatal(f"{label}.target は必須です")
                if not resolve_in_project(root, rel).is_file():
                    errors.append(f"{rel} がありません。{guidance}")
            elif kind == "json-value-pattern":
                rel = check.get("target")
                pointer = check.get("pointer")
                pattern = check.get("pattern")
                if not isinstance(rel, str) or not rel.strip():
                    raise PreflightFatal(f"{label}.target は必須です")
                if not isinstance(pointer, str) or not pointer.strip():
                    raise PreflightFatal(f"{label}.pointer は必須です")
                if not isinstance(pattern, str) or not pattern.strip():
                    raise PreflightFatal(f"{label}.pattern は必須です")
                path = resolve_in_project(root, rel)
                if not path.is_file():
                    errors.append(f"{rel} がありません。{guidance}")
                    continue
                try:
                    data = _read_json_object(path, label)
                except PreflightFatal as exc:
                    raise exc
                value = _json_pointer_get(data, pointer)
                if value is None:
                    errors.append(f"{rel} に {pointer} がありません。{guidance}")
                    continue
                text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                if not _pattern_fullmatch(pattern, text, label):
                    errors.append(f"json-value-pattern 不一致: {pointer}={text!r} pattern={pattern!r}。{guidance}")
            elif kind == "json-key-present":
                rel = check.get("target")
                key = check.get("key")
                if not isinstance(rel, str) or not rel.strip():
                    raise PreflightFatal(f"{label}.target は必須です")
                if not isinstance(key, str) or not key.strip():
                    raise PreflightFatal(f"{label}.key は必須です")
                path = resolve_in_project(root, rel)
                if not path.is_file():
                    errors.append(f"{rel} がありません。{guidance}")
                    continue
                data = _read_json_object(path, label)
                if key not in data:
                    errors.append(f"{rel} に {key} がありません。{guidance}")
            else:
                raise PreflightFatal(f"未知の preflight kind: {kind}")
        except PathSafetyError as exc:
            raise exc
        except PreflightFatal as exc:
            raise exc
        except UnicodeDecodeError as exc:
            raise PreflightFatal(f"{label}: UTF-8 decode 失敗: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise PreflightFatal(f"{label}: JSON 解析失敗: {exc}") from exc
        except re.error as exc:
            raise PreflightFatal(f"{label}.pattern が不正です: {exc}") from exc
        except (TypeError, AttributeError) as exc:
            raise PreflightFatal(f"{label}: {exc}") from exc
        except OSError as exc:
            raise PreflightFatal(f"{label}: {exc}") from exc
    return errors


def build_plan(contract: dict, root: Path) -> dict:
    actions: list[dict] = []
    for action in collect_file_actions(contract):
        target = resolve_in_project(root, action["target"])
        # apply は action ごとに書き込むため、競合を plan の時点で止めないと途中まで書き換わる。
        conflict = check_ownership_conflict(action, root)
        if conflict:
            raise ValueError(conflict)
        rendered = render_file_image(action, root)
        actions.append({
            "phase": "file",
            "kind": action["kind"],
            "target": action["target"],
            "ownership": action["ownership"],
            "conflict_policy": action["conflict_policy"],
            "payload_digest": payload_digest(action),
            "preimage": digest_path(target),
            "postimage": "absent" if rendered is None else hashlib.sha256(rendered).hexdigest(),
        })
    plan = {
        "contract_digest": contract["contract_digest"],
        "manifest_preimage": digest_path(root / "manifest.yaml"),
        "actions": actions,
    }
    plan["plan_digest"] = hashlib.sha256(_canonical_json(plan).encode("utf-8")).hexdigest()
    return plan


def apply_plan(plan: dict, contract: dict, root: Path) -> tuple[int, dict]:
    file_actions = collect_file_actions(contract)
    policy = (contract.get("provisioning") or {}).get("policy")
    if not file_actions:
        if policy == "none":
            return 0, {
                "completed": [],
                "pending": [],
                "changed_targets": [],
                "recovery": "不要",
            }
        return 2, _report([], plan.get("actions", []), [], "runtime_materialization.actions が空です")
    completed: list[str] = []
    changed_targets: list[str] = []
    pending = list(plan["actions"])

    for action, planned in zip(file_actions, list(pending)):
        target = resolve_in_project(root, action["target"])
        if digest_path(target) != planned["preimage"]:
            return 2, _report(completed, pending, changed_targets, "target preimage drift")
        if payload_digest(action) != planned["payload_digest"]:
            return 2, _report(completed, pending, changed_targets, "payload digest drift")
        before = digest_path(target)
        try:
            apply_file_action(action, root, dry_run=False)
        except (ValueError, PathSafetyError, PreflightFatal) as exc:
            after = digest_path(target)
            if after != before:
                changed_targets.append(action["target"])
            return 2, _report(completed, pending, changed_targets, str(exc))
        after = digest_path(target)
        expected = planned.get("postimage")
        if expected and after != expected:
            changed_targets.append(action["target"])
            return 2, _report(completed, pending, changed_targets, "postimage digest mismatch")
        if after != before:
            changed_targets.append(action["target"])
        completed.append(action["target"])
        pending.pop(0)

    missing = [a["target"] for a in file_actions if a["target"] not in completed]
    if missing:
        return 2, _report(completed, [], changed_targets, f"file actions not executed: {', '.join(missing)}")

    return 0, {
        "completed": completed,
        "pending": [],
        "changed_targets": changed_targets,
        "recovery": "不要",
    }


def _report(completed: list[str], pending: list[dict], changed: list[str], recovery: str) -> dict:
    return {
        "completed": completed,
        "pending": [x.get("target") for x in pending],
        "changed_targets": changed,
        "recovery": recovery,
    }
