#!/usr/bin/env python3
"""Step②→③ 承認境界と digest の契約テスト。"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent.parent.parent
GATE = ROOT / ".agents" / "skills" / "session-handover" / "scripts" / "gate-artifact.py"
TEMPLATE_ROOT = HERE.parent / "templates"
sys.path.insert(0, str(HERE))
import _contract_markers as cm  # noqa: E402
GENERATED_PATHS = [
    ROOT / ".agents/skills/workflow-orchestrator/SKILL.md",
    ROOT / ".agents/skills/workflow-orchestrator/references/worker-dispatch.md",
    ROOT / ".agents/skills/requirement-analysis/SKILL.md",
    ROOT / ".agents/skills/requirement-analysis/references/requirement-contract.md",
    ROOT / ".agents/skills/requirement-analysis/references/user-presentation.md",
    ROOT / "docs/agent-tasks/agent-workflow/02-report-creation.md",
    ROOT / "docs/agent-tasks/agent-workflow/03-implementation.md",
    ROOT / "docs/QUALITY_GATE.md",
]


def _gate():
    spec = importlib.util.spec_from_file_location("gate_artifact", GATE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


REPORT = """\
## 2. 問題・要件の詳細
- **対象**: API
- **対象外**: UI

### 受入条件

- AC-001: 不正な入力では 400 を返す
- AC-002: 正常な入力では
  従来どおり処理する

- **requirements_digest**: abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789

## 5. 実装方針
既存の API 契約を維持して検証を追加する。

## 6. コード変更の詳細
| 変更対象ファイル | 変更箇所 | 変更内容 |
| --- | --- | --- |
| src/api.py | handler | 入力検証を追加 |

## 7. テスト計画
- [ ] 正常系を検証する
- [x] 不正入力を検証する

## 10. 完了チェック
- [ ] 実装完了
"""


def _approved_envelope(digest: str, report_path: Path, **overrides) -> dict:
    envelope = {
        "step": "step2",
        "status": "complete",
        "report_path": str(report_path),
        "implementation_approval": {
            "status": "approved",
            "approved_plan_digest": digest,
            "decider": "PO",
        },
    }
    envelope.update(overrides)
    return envelope


def test_payload_changes_invalidate_digest() -> None:
    gate = _gate()
    payload = gate.extract_approved_plan_payload(REPORT)
    assert payload == {
        "requirements_digest": "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789",
        "acceptance_criteria": [
            {"id": "AC-001", "text": "不正な入力では 400 を返す"},
            {"id": "AC-002", "text": "正常な入力では 従来どおり処理する"},
        ],
        "scope_in": ["API"],
        "scope_out": ["UI"],
        "implementation_plan": "既存の API 契約を維持して検証を追加する。",
        "change_files": [{"path": "src/api.py", "change": "入力検証を追加"}],
        "test_plan": ["正常系を検証する", "不正入力を検証する"],
    }
    baseline = gate.compute_approved_plan_digest(REPORT)
    for changed in (
        REPORT.replace("既存の API 契約", "新しい API 契約"),
        REPORT.replace("src/api.py", "src/other.py"),
        REPORT.replace("正常系を検証する", "境界値を検証する"),
        REPORT.replace("- **対象**: API", "- **対象**: API と管理画面"),
        REPORT.replace("400 を返す", "500 を返す"),
        REPORT.replace("従来どおり処理する", "従来どおり処理しない"),
    ):
        assert gate.compute_approved_plan_digest(changed) != baseline


def test_r3_text_preserves_digest() -> None:
    gate = _gate()
    assert gate.compute_approved_plan_digest(REPORT) == gate.compute_approved_plan_digest(
        REPORT.replace("- [ ] 実装完了", "- [x] 実装完了\n\n補足: 実装後の非ブロッキング記録")
    )


def test_acceptance_criteria_digest_rules() -> None:
    """AC は ID 昇順・正規化後の本文で digest に入る。並び替えと空白差では承認を失効させない。"""
    gate = _gate()
    baseline = gate.compute_approved_plan_digest(REPORT)

    swapped = REPORT.replace(
        "- AC-001: 不正な入力では 400 を返す\n- AC-002: 正常な入力では\n  従来どおり処理する\n",
        "- AC-002: 正常な入力では\n  従来どおり処理する\n- AC-001: 不正な入力では 400 を返す\n",
    )
    assert swapped != REPORT
    assert gate.compute_approved_plan_digest(swapped) == baseline

    spaced = REPORT.replace("正常な入力では\n  従来どおり処理する", "正常な入力では   従来どおり処理する")
    assert spaced != REPORT
    assert gate.compute_approved_plan_digest(spaced) == baseline

    # 正規化は空白を単一空白へ畳むだけで、空白の有無は区別する。
    assert gate.compute_approved_plan_digest(
        REPORT.replace("正常な入力では\n  従来どおり処理する", "正常な入力では従来どおり処理する")
    ) != baseline

    # 他の配列は従来どおり記載順を区別する。
    reordered_tests = REPORT.replace(
        "- [ ] 正常系を検証する\n- [x] 不正入力を検証する\n",
        "- [x] 不正入力を検証する\n- [ ] 正常系を検証する\n",
    )
    assert reordered_tests != REPORT
    assert gate.compute_approved_plan_digest(reordered_tests) != baseline

    # AC の欠落・追加は digest を変える（追加は定義として抽出できる場合のみ）。
    added = REPORT.replace(
        "\n- **requirements_digest**",
        "- AC-003: 追加条件\n\n- **requirements_digest**",
    )
    assert gate.compute_approved_plan_digest(added) != baseline
    removed = REPORT.replace("- AC-001: 不正な入力では 400 を返す\n", "")
    assert gate.compute_approved_plan_digest(removed) != baseline


def test_approval_checker_rejects_acceptance_criteria_changes() -> None:
    """承認後に AC が変わる・解釈できない・旧 payload の digest のときは実装開始を止める。"""
    gate = _gate()
    digest = gate.compute_approved_plan_digest(REPORT)
    with tempfile.TemporaryDirectory() as tmp:
        report_path = Path(tmp) / "report.md"
        report_path.write_text(REPORT, encoding="utf-8")
        approved = _approved_envelope(digest, report_path)
        assert gate.validate_implementation_approval(approved, REPORT, report_path)[0]

        flipped = REPORT.replace("400 を返す", "400 を返さない")
        ok, detail = gate.validate_implementation_approval(approved, flipped, report_path)
        assert not ok and "不一致" in detail, detail

        for broken, reason in (
            (REPORT.replace("### 受入条件\n", "### 他の条件\n"), "受入条件"),
            (REPORT.replace("AC-002:", "AC-001:"), "重複"),
            (REPORT.replace("- AC-001:", "- ac-001:"), "AC-ID"),
            (REPORT.replace("不正な入力では 400 を返す", "{テスト可能な受入条件}"), "プレースホルダ"),
        ):
            ok, detail = gate.validate_implementation_approval(approved, broken, report_path)
            assert not ok and reason in detail, (reason, detail)

        # 旧 6 項目 payload の digest は、AC を含む新 payload の承認として受理しない。
        legacy_payload = gate.extract_approved_plan_payload(REPORT)
        del legacy_payload["acceptance_criteria"]
        legacy = hashlib.sha256(
            json.dumps(legacy_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        assert legacy != digest
        ok, detail = gate.validate_implementation_approval(
            _approved_envelope(legacy, report_path), REPORT, report_path
        )
        assert not ok and "不一致" in detail, detail

        # CLI は不一致のとき非 0 で終了し、worker 入力の snapshot を返さない。
        subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
        envelope_path = Path(tmp) / "step2.md"
        envelope_path.write_text(
            "---\n" + json.dumps(approved, ensure_ascii=False) + "\n---\n", encoding="utf-8"
        )
        report_path.write_text(flipped, encoding="utf-8")
        result = subprocess.run(
            [
                sys.executable, str(GATE), "--check-implementation-approval",
                str(envelope_path), str(report_path), "--emit-validated-report-json",
            ],
            capture_output=True, check=False, cwd=tmp, text=True,
        )
        assert result.returncode == 1, result.stdout
        output = json.loads(result.stdout)
        assert output["valid"] is False and "validated_report_snapshot" not in output


def test_placement_basis_column_is_not_in_payload() -> None:
    """配置根拠の列（2列目）は、承認 payload（先頭列と末尾列だけ）に含まれない。"""
    gate = _gate()
    with_basis = REPORT.replace(
        "| 変更対象ファイル | 変更箇所 | 変更内容 |\n| --- | --- | --- |\n| src/api.py | handler | 入力検証を追加 |",
        "| 変更対象ファイル | 配置根拠 | 変更箇所 | 変更内容 |\n| --- | --- | --- | --- |\n"
        "| src/api.py | 既存踏襲（src/other.py） | handler | 入力検証を追加 |",
    )
    assert with_basis != REPORT
    payload = gate.extract_approved_plan_payload(with_basis)
    assert payload["change_files"] == [{"path": "src/api.py", "change": "入力検証を追加"}], payload
    assert gate.compute_approved_plan_digest(with_basis) == gate.compute_approved_plan_digest(REPORT)
    changed_basis = with_basis.replace("既存踏襲（src/other.py）", "ブループリント（§3.3）")
    assert gate.compute_approved_plan_digest(changed_basis) == gate.compute_approved_plan_digest(with_basis)


def test_pre_dispatch_fails_closed() -> None:
    gate = _gate()
    digest = gate.compute_approved_plan_digest(REPORT)
    with tempfile.TemporaryDirectory() as tmp:
        report_path = Path(tmp) / "report.md"
        report_path.write_text(REPORT, encoding="utf-8")
        approved = _approved_envelope(digest, report_path)
        assert gate.validate_implementation_approval(approved, REPORT, report_path)[0]
        for approval in (
            _approved_envelope(
                digest,
                report_path,
                implementation_approval={
                    "status": "pending",
                    "approved_plan_digest": digest,
                    "decider": "PO",
                },
            ),
            _approved_envelope(
                digest,
                report_path,
                implementation_approval={
                    "status": "approved",
                    "approved_plan_digest": "bad",
                    "decider": "PO",
                },
            ),
            _approved_envelope(
                digest,
                report_path,
                implementation_approval={
                    "status": "approved",
                    "approved_plan_digest": digest,
                    "decider": "agent",
                },
            ),
            {"step": "step2", "status": "complete", "report_path": str(report_path)},
        ):
            assert not gate.validate_implementation_approval(approval, REPORT, report_path)[0]
        for malformed in (
            REPORT.replace("- **対象外**: UI\n", ""),
            REPORT.replace("既存の API 契約を維持して検証を追加する。", ""),
            REPORT.replace("| src/api.py | handler | 入力検証を追加 |\n", ""),
            REPORT.replace("- [ ] 正常系を検証する\n- [x] 不正入力を検証する\n", ""),
            REPORT.replace("abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789", "bad", 1),
            REPORT.replace("### 受入条件\n", "### 他の条件\n"),
        ):
            assert not gate.validate_implementation_approval(approved, malformed, report_path)[0]


def test_step_status_report_path_binding() -> None:
    """#1: 誤 step / 非 complete / report_path 不一致は FAIL。"""
    gate = _gate()
    digest = gate.compute_approved_plan_digest(REPORT)
    with tempfile.TemporaryDirectory() as tmp:
        report_path = Path(tmp) / "report.md"
        other_path = Path(tmp) / "other.md"
        report_path.write_text(REPORT, encoding="utf-8")
        other_path.write_text(REPORT, encoding="utf-8")
        ok = _approved_envelope(digest, report_path)
        assert gate.validate_implementation_approval(ok, REPORT, report_path)[0]

        wrong_step = _approved_envelope(digest, report_path, step="step1")
        assert not gate.validate_implementation_approval(wrong_step, REPORT, report_path)[0]

        wrong_status = _approved_envelope(digest, report_path, status="incomplete")
        assert not gate.validate_implementation_approval(wrong_status, REPORT, report_path)[0]

        mismatched = _approved_envelope(digest, other_path)
        assert not gate.validate_implementation_approval(mismatched, REPORT, report_path)[0]


def test_pre_dispatch_subcommand_rejects_wrong_position() -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(GATE),
            str(GATE),
            "--check-implementation-approval",
            str(GATE),
        ],
        capture_output=True,
        check=False,
        text=True,
    )
    assert result.returncode == 2
    assert "--check-implementation-approval" in result.stdout


def test_validated_report_snapshot_binds_worker_input() -> None:
    """検証後に report が変わっても worker 入力 snapshot は変化しない。"""
    gate = _gate()
    digest = gate.compute_approved_plan_digest(REPORT)
    with tempfile.TemporaryDirectory() as tmp:
        # checker は cwd の git 作業ツリーを見る（Domain docs の未コミット検査）。実リポジトリの状態に依存させない。
        subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
        report_path = Path(tmp) / "report.md"
        envelope_path = Path(tmp) / "step2.md"
        report_path.write_text(REPORT, encoding="utf-8")
        envelope_path.write_text(
            "---\n"
            + json.dumps(
                _approved_envelope(digest, report_path),
                ensure_ascii=False,
            )
            + "\n---\n",
            encoding="utf-8",
        )
        result = subprocess.run(
            [
                sys.executable,
                str(GATE),
                "--check-implementation-approval",
                str(envelope_path),
                str(report_path),
                "--emit-validated-report-json",
            ],
            capture_output=True,
            check=False,
            cwd=tmp,
            text=True,
        )
        assert result.returncode == 0, result.stdout
        payload = json.loads(result.stdout)
        assert payload["valid"] is True
        assert payload["approved_plan_digest"] == digest
        assert payload["validated_report_snapshot"] == REPORT

        report_path.write_text(
            REPORT.replace("既存の API 契約", "未承認の API 契約"),
            encoding="utf-8",
        )
        assert payload["validated_report_snapshot"] != report_path.read_text(encoding="utf-8")
        assert gate.compute_approved_plan_digest(payload["validated_report_snapshot"]) == digest


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True, text=True)


def test_domain_docs_uncommitted_blocks_pre_dispatch() -> None:
    """Domain docs の未追跡・未コミットは承認 checker で止める。除外パス（reports/）は止めない。"""
    gate = _gate()
    sys.path.insert(0, str(GATE.parent))
    import domain_doc_scope as domain  # noqa: E402  gate と同じ生成物を参照する

    saved = domain.POLICY_ENABLED
    domain.POLICY_ENABLED = True
    identity = ("-c", "user.email=test@example.com", "-c", "user.name=test")
    try:
        probe = domain.DOMAIN_PATHS[0]
        if probe.endswith("/"):
            probe = probe + "probe.md"
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _git(repo, "init", "-q")
            _git(repo, *identity, "commit", "--allow-empty", "-qm", "init")
            target = repo / probe
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("x", encoding="utf-8")
            ok, detail = gate.check_domain_docs_committed(repo)
            assert not ok and probe in detail, detail

            _git(repo, "add", "-A")
            _git(repo, *identity, "commit", "-qm", "domain")
            ok, detail = gate.check_domain_docs_committed(repo)
            assert ok, detail

            excluded = repo / "docs/agent-tasks/reports/probe.md"
            excluded.parent.mkdir(parents=True, exist_ok=True)
            excluded.write_text("x", encoding="utf-8")
            ok, detail = gate.check_domain_docs_committed(repo)
            assert ok, detail
    finally:
        domain.POLICY_ENABLED = saved


def test_domain_check_failure_is_not_uncommitted_id() -> None:
    """git が評価できないときは未コミット ID を返さず、検査不能 ID を返す。"""
    gate = _gate()
    sys.path.insert(0, str(GATE.parent))
    import domain_doc_scope as domain  # noqa: E402

    saved = domain.POLICY_ENABLED
    domain.POLICY_ENABLED = True
    try:
        with tempfile.TemporaryDirectory() as tmp:
            ok, detail = gate.check_domain_docs_committed(Path(tmp))
        assert not ok, detail
        assert detail.startswith(gate.DOMAIN_CHECK_GATE_ID + ":"), detail
        assert gate.DOMAIN_CLEAN_GATE_ID not in detail, detail
    finally:
        domain.POLICY_ENABLED = saved


def test_domain_docs_dirty_cli_detail_has_gate_id() -> None:
    """CLI は Domain docs 未コミット時に exit 1 とし、detail を固定 ID で始める（親が承認維持を判別する）。"""
    gate = _gate()
    sys.path.insert(0, str(GATE.parent))
    import domain_doc_scope as domain  # noqa: E402

    if not domain.POLICY_ENABLED:
        print("  SKIP: 生成済み domain_doc_scope の policy が無効（CLI では切り替えられない）", file=sys.stderr)
        return
    digest = gate.compute_approved_plan_digest(REPORT)
    probe = domain.DOMAIN_PATHS[0]
    if probe.endswith("/"):
        probe = probe + "probe.md"
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        _git(repo, "init", "-q")
        report_path = repo / "report.md"
        envelope_path = repo / "step2.md"
        report_path.write_text(REPORT, encoding="utf-8")
        envelope_path.write_text(
            "---\n" + json.dumps(_approved_envelope(digest, report_path), ensure_ascii=False) + "\n---\n",
            encoding="utf-8",
        )
        target = repo / probe
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x", encoding="utf-8")
        result = subprocess.run(
            [
                sys.executable,
                str(GATE),
                "--check-implementation-approval",
                str(envelope_path),
                str(report_path),
                "--emit-validated-report-json",
            ],
            capture_output=True,
            check=False,
            cwd=tmp,
            text=True,
        )
        assert result.returncode == 1, result.stdout
        payload = json.loads(result.stdout)
        assert payload["valid"] is False
        assert payload["detail"].startswith(gate.DOMAIN_CLEAN_GATE_ID + ":"), payload["detail"]
        assert "validated_report_snapshot" not in payload


def _contract_sources() -> list:
    """(label, template_path, generated_path) を返す。契約マーカーは両方に存在する。"""
    pairs = [
        ("skills/workflow-orchestrator/SKILL.md", ".agents/skills/workflow-orchestrator/SKILL.md"),
        (
            "skills/workflow-orchestrator/references/worker-dispatch.md",
            ".agents/skills/workflow-orchestrator/references/worker-dispatch.md",
        ),
        ("skills/requirement-analysis/SKILL.md", ".agents/skills/requirement-analysis/SKILL.md"),
        (
            "skills/requirement-analysis/references/requirement-contract.md",
            ".agents/skills/requirement-analysis/references/requirement-contract.md",
        ),
        (
            "docs/agent-tasks/agent-workflow/02-report-creation.md",
            "docs/agent-tasks/agent-workflow/02-report-creation.md",
        ),
        (
            "docs/agent-tasks/agent-workflow/03-implementation.md",
            "docs/agent-tasks/agent-workflow/03-implementation.md",
        ),
    ]
    return [
        (label, TEMPLATE_ROOT / f"{label}.template", ROOT / generated)
        for label, generated in pairs
    ]


# 契約マーカー: (対象 label, marker id, 同一行に存在すべき安定トークン)
# 文言ではなく「その契約が、その文書に1箇所だけ存在すること」を固定する。
BOUNDARY_MARKERS = (
    (
        "skills/workflow-orchestrator/SKILL.md",
        "step3-parent-pre-dispatch-fail-closed",
        (
            "implementation_approval.status: approved", "digest", "pending", "R1/R2",
            "G-PREDISPATCH-DOMAIN-CLEAN-001",
        ),
    ),
    (
        "skills/workflow-orchestrator/SKILL.md",
        "resume-pending-approval",
        ("implementation_approval.status: pending", "旧 6 項目 payload", "再生成"),
    ),
    (
        "skills/workflow-orchestrator/SKILL.md",
        "resume-approved-digest-mismatch",
        ("approved", "digest 不一致", "R1/R2", "旧 6 項目 payload", "再承認"),
    ),
    (
        "skills/workflow-orchestrator/SKILL.md",
        "step1-pass-dispatches-step2-immediately",
        ("campaign_slug", "dispatch"),
    ),
    (
        "skills/workflow-orchestrator/references/worker-dispatch.md",
        "step1-artifact-retention-exception",
        ("implementation_approval.status: approved", "digest"),
    ),
    (
        "skills/workflow-orchestrator/references/worker-dispatch.md",
        "step1-pass-dispatches-step2-immediately",
        ("dispatch",),
    ),
    (
        "skills/requirement-analysis/SKILL.md",
        "step1-pass-dispatches-step2-immediately",
        ("dispatch",),
    ),
    (
        "skills/requirement-analysis/references/requirement-contract.md",
        "step1-pass-dispatches-step2-immediately",
        ("dispatch",),
    ),
    (
        "skills/workflow-orchestrator/references/worker-dispatch.md",
        "legacy-pending-regenerates-digest",
        ("pending", "step2-report", "step2", "再提示"),
    ),
    (
        "skills/workflow-orchestrator/references/worker-dispatch.md",
        "legacy-approved-invalidated",
        ("approved", "pending", "再承認", "R1/R2"),
    ),
    (
        "skills/workflow-orchestrator/references/worker-dispatch.md",
        "legacy-step3-started-not-retroactive",
        ("Step③ 開始済み", "遡及適用しない"),
    ),
    (
        "docs/agent-tasks/agent-workflow/02-report-creation.md",
        "step3-checker-does-not-mutate-state",
        ("--check-implementation-approval", "pending", "R1/R2", "G-PREDISPATCH-DOMAIN-CLEAN-001"),
    ),
)


def test_template_and_generated_boundary_contract() -> None:
    template_paths = [
        TEMPLATE_ROOT / "skills/workflow-orchestrator/SKILL.md.template",
        TEMPLATE_ROOT / "skills/workflow-orchestrator/references/worker-dispatch.md.template",
        TEMPLATE_ROOT / "skills/requirement-analysis/SKILL.md.template",
        TEMPLATE_ROOT / "skills/requirement-analysis/references/requirement-contract.md.template",
        TEMPLATE_ROOT / "skills/requirement-analysis/references/user-presentation.md.template",
        TEMPLATE_ROOT / "docs/agent-tasks/agent-workflow/02-report-creation.md.template",
        TEMPLATE_ROOT / "docs/agent-tasks/agent-workflow/03-implementation.md.template",
        TEMPLATE_ROOT / "docs/QUALITY_GATE.md.template",
    ]
    # 旧契約の再混入防止（旧文言そのものを禁止するため固定文字列で検査する）
    legacy = (
        "Step②内承認",
        "この内容で実装を進めてよろしいですか？",
        "Step②承認後",
        "全て `[ ]` | Step ③",
        "step2-report PASS 後に削除",
        "step2-report PASS 後に step1 envelope と同時に削除",
        "Advisory fail-closed",
        "再ack",
        "Step ② レポート作成に進んでよろしいですか？",
    )
    # 状態値・識別子（機械が解釈するトークン）は固定文字列で検査する。
    required_tokens = (
        "R1/R2",
        "pending",
        "approved_plan_digest",
        "validated_report_snapshot",
        "implementation_approval.status: approved",
    )
    for paths in (template_paths, GENERATED_PATHS):
        text = "\n".join(path.read_text(encoding="utf-8") for path in paths)
        for token in required_tokens:
            assert token in text, f"契約トークンが欠落: {token}"
        for phrase in legacy:
            assert phrase not in text, f"旧契約が残存: {phrase}"

    for label, template_path, generated_path in _contract_sources():
        for kind, path in (("template", template_path), ("generated", generated_path)):
            text = path.read_text(encoding="utf-8")
            for marker_label, marker, tokens in BOUNDARY_MARKERS:
                if marker_label != label:
                    continue
                cm.require_tokens_on_line(
                    text,
                    marker,
                    tokens,
                    label=f"{kind}:{label}",
                )

    impl_template = (
        TEMPLATE_ROOT / "docs/agent-tasks/agent-workflow/03-implementation.md.template"
    ).read_text(encoding="utf-8")
    impl_generated = (
        ROOT / "docs/agent-tasks/agent-workflow/03-implementation.md"
    ).read_text(encoding="utf-8")
    for kind, content in (("template", impl_template), ("generated", impl_generated)):
        assert "| `approved_plan` |" not in content  # 旧 payload 名の再混入防止
        assert "| `approved_plan_digest` |" in content
        assert "| `validated_report_snapshot` |" in content
        cm.require_tokens_on_line(
            content,
            "payload-snapshot-sole-input",
            ("validated_report_snapshot",),
            label=f"{kind}:03-implementation snapshot",
        )
        cm.require_tokens_on_line(
            content,
            "payload-report-path-no-reread",
            ("report_path",),
            label=f"{kind}:03-implementation report_path",
        )


def test_approval_copy_remains_within_ten_required_sections() -> None:
    """実装開始承認は完了チェックのsubsectionであり、第11必須節ではない。"""
    paths = (
        TEMPLATE_ROOT / "docs/agent-tasks/agent-workflow/02-report-creation.md.template",
        ROOT / "docs/agent-tasks/agent-workflow/02-report-creation.md",
    )
    for path in paths:
        content = path.read_text(encoding="utf-8")
        # 旧形式（独立した第11必須節）の再混入防止
        assert "11. **実装開始承認**" not in content
        assert "## 11. 実装開始承認" not in content
        # 完了チェック節（## 10.）の後ろに、承認コピー subsection が1個だけ存在する
        marker = cm.require(content, "approval-copy-subsection", label=str(path.name))
        assert content.count("## 10. 完了チェック") == 1
        assert content.index("## 10. 完了チェック") < marker.start


def main() -> int:
    tests = [
        test_payload_changes_invalidate_digest,
        test_r3_text_preserves_digest,
        test_acceptance_criteria_digest_rules,
        test_approval_checker_rejects_acceptance_criteria_changes,
        test_placement_basis_column_is_not_in_payload,
        test_pre_dispatch_fails_closed,
        test_step_status_report_path_binding,
        test_pre_dispatch_subcommand_rejects_wrong_position,
        test_validated_report_snapshot_binds_worker_input,
        test_domain_docs_uncommitted_blocks_pre_dispatch,
        test_domain_check_failure_is_not_uncommitted_id,
        test_domain_docs_dirty_cli_detail_has_gate_id,
        test_template_and_generated_boundary_contract,
        test_approval_copy_remains_within_ten_required_sections,
    ]
    for test in tests:
        test()
    print(f"[test_step2_approval_boundary] {len(tests)}/{len(tests)} passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
