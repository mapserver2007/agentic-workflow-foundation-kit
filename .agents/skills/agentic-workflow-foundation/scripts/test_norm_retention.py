#!/usr/bin/env python3
"""規範保持テスト: 文書の圧縮・統合・移設で、守るべき規範が失われないことを機械検査する。

背景:
  - 契約マーカー（`<!-- contract: ... -->`）の検査は、マーカーの存在・個数・順序・範囲を見る。
    本文の削除は検知しない（test_workflow_orchestrator_gate_matrix.py の冒頭に明記）。
  - `outputs[].required_sections` の検査（audit）は、文字列が1回でも現れれば通る部分文字列検査で、
    agent-code-review の references の多くには設定がない。
  - そこで本テストは、規範ごとに「それを担うファイル」と「そこに必ず残る識別トークン」を固定し、
    トークンの欠落を検知する。対象はテンプレート（`templates/`）で、描画前の文字列を読む。

更新規則（文書を統合・改名・移設するとき）:
  1. 同じ変更の中で、本テストの NORMS の `file` を新しい担当ファイルへ書き換える。
  2. 規範を別のファイルへ移す場合は、移設先に同じトークンがあることを確認してから書き換える。
  3. トークンを削る場合は、その規範を削る判断（ADR または PO 承認）を記録してから削除する。
     トークンの削除だけで本テストを通すことは許されない。

検査内容:
  A. NORMS: 規範ごとのトークンが、担当ファイルに含まれること（担当ファイルの存在も検査する）。
  B. GATE_IDS_BASELINE: QUALITY_GATE §1.7 の検査 ID が、gate スクリプトのテンプレート側に残っていること。
     docs の ID 表を縮小しても、ID の正本（スクリプト）が失われないことを保証する。
  C. HOOK_SCOPE_TOKENS: QUALITY_GATE §2.1 の deny / ask の対象が、guard-git-write.sh に残っていること。

テスト名に `test_` を付けているため、run_all_foundation_tests.py の TESTS_IN_ORDER に登録する。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
TEMPLATES = SKILL_DIR / "templates"

CR = "skills/agent-code-review"
REFS = f"{CR}/references"
WF = "docs/agent-tasks/agent-workflow"

# (規範 ID, 担当ファイル（templates/ からの相対パス）, 必ず残るトークン)
NORMS = [
    # --- agent-code-review ---
    (
        "CR-WRAPPER",
        f"{CR}/SKILL.md.template",
        ("github-pr-reviews-safe", "github-pr-reply-safe", "github-pr-comment-safe", "github-git-fetch-safe"),
    ),
    ("CR-THREAD", f"{CR}/SKILL.md.template", ("isResolved", "outdated")),
    ("CR-POST-RULE-SKILL", f"{CR}/SKILL.md.template", ("reply_only", "pending", "保留")),
    ("CR-COMMIT-POLICY", f"{CR}/SKILL.md.template", ("code-review-commit-policy", "commit")),
    (
        "CR-J-HARDSTOP",
        f"{CR}/SKILL.md.template",
        ("judgment-contract.md 読込済み", "approval-contract.md 読込済み", "Hard Stop"),
    ),
    (
        "CR-J-CONTRACT",
        f"{REFS}/judgment-contract.md.template",
        ("judgment-contract.md 読込済み", "Hard Stop", "Blind", "[REPO]", "ask_first", "Phase 3.5", "challenge"),
    ),
    (
        "CR-J-PROTOCOL",
        f"{REFS}/judgment-protocol.md.template",
        ("[REPO]", "Blind", "ask_first", "challenge", "Phase 3.5", "C-{"),
    ),
    ("CR-SELF-REBUTTAL", f"{REFS}/self-rebuttal.md.template", ("Phase 3.5", "[REPO]", "P1", "challenge", "Blind")),
    (
        "CR-A-CONTRACT",
        f"{REFS}/approval-contract.md.template",
        ("approval-contract.md 読込済み", "Hard Stop", "pending", "reply_only", "保留"),
    ),
    (
        "CR-A-LOOP",
        f"{REFS}/approval-loop.md.template",
        ("approval-contract.md 読込済み", "pending", "reply_only", "保留", "ask_first", "文体原則"),
    ),
    (
        "CR-USER-MESSAGING-GROUP",
        f"{REFS}/group-presentation-templates.md.template",
        ("reply_only", "pending", "保留", "ask_first"),
    ),
    (
        "CR-USER-MESSAGING-REPLY",
        f"{REFS}/reply-templates.md.template",
        ("文体原則", "ask_first", "pending", "reply_only"),
    ),
    (
        "CR-REPORT-FORMAT",
        f"{REFS}/review-report-format.md.template",
        ("TBD", "C-{", "段階的作成", "StrReplace", "保留", "ask_first", "[REPO]"),
    ),
    (
        "CR-COMPLETION",
        f"{REFS}/review-completion.md.template",
        ("6.7-A", "6.7-B", "TBD", "保留", "StrReplace", "段階的作成"),
    ),
    (
        "CR-GH-COMMANDS",
        f"{REFS}/gh-commands.md.template",
        ("github-pr-reviews-safe", "github-pr-reply-safe", "github-pr-comment-safe", "github-git-fetch-safe", "isResolved"),
    ),
    (
        "CR-MODE-B",
        f"{REFS}/mode-b-reminder.md.template",
        ("Hard Stop", "読込済み", "TBD", "StrReplace", "Mode B", "Phase 3.5"),
    ),
    ("CR-CHECKLIST", f"{REFS}/checklist.md.template", ("読込済み", "6.7-A", "6.7-B", "保留", "Hard Stop", "Mode B")),
    # --- 運用文書 ---
    (
        "OPS-QG-DISPATCH",
        "docs/QUALITY_GATE.md.template",
        ("workflow-gate.sh", "fail-closed", "bin/foundation-gate", "review-start", "G-PLAN-SECTION-001"),
    ),
    (
        "OPS-QG-HOOK-SCOPE",
        "docs/QUALITY_GATE.md.template",
        (
            "guard-git-write.sh",
            "git push --force",
            "gh pr merge",
            "git reset --hard",
            "git commit --amend",
            "git rebase",
            "gh auth token",
            "git credential fill",
            "printenv",
        ),
    ),
    (
        "OPS-INVESTIGATION",
        f"{WF}/01-investigation.md.template",
        ("Worker Contract", "docs-first", "ドキュメントの参照", "コードの調査", "ADR 起票判定"),
    ),
    ("OPS-REPORT", f"{WF}/02-report-creation.md.template", ("campaign_slug",)),
    ("OPS-IMPLEMENTATION", f"{WF}/03-implementation.md.template", ("maintenance-docs",)),
    (
        "OPS-PR-REVIEW",
        f"{WF}/05-pr-review.md.template",
        ("fail-closed", "review-start", "review-pr-url", "workflow-gate.sh review-start", "review_start"),
    ),
    ("OPS-COMPLETION", f"{WF}/06-completion.md.template", ("archive",)),
    ("OPS-ORCHESTRATOR", "skills/workflow-orchestrator/SKILL.md.template", ("campaign_slug",)),
    ("OPS-WORKER-DISPATCH", "skills/workflow-orchestrator/references/worker-dispatch.md.template", ("親代行", "digest")),
    (
        "OPS-HOOKS-README",
        "hooks/README.md.template",
        ("tracker-nudge", "fail_open", "tracker 書き込み催促", "仕組みの全体像", "review_start"),
    ),
    (
        "OPS-CONTEXT-BUDGET",
        "docs/CONTEXT_BUDGET.md.template",
        ("handoff-{session_id}.md", "tracker-{campaign_id}.md", "並行セッション対応", "## なぜ必要か", "handoff"),
    ),
    (
        "OPS-DOMAIN-DOCS",
        "skills/domain-docs/SKILL.md.template",
        ("domain_docs_apply", "終了コード", "## 所有権表", "tmp/domain-docs-result.yaml"),
    ),
]

# QUALITY_GATE §1.7 に記載された検査 ID（2026-11-29 時点のベースライン）。
# 末尾が 3 桁の数字の ID は個別の検査、それ以外は検査の系統名。
GATE_IDS_BASELINE = [
    "G-ARCHIVE-ARTIFACT-001",
    "G-ARCHIVE-CHECK-001",
    "G-ARTIFACT",
    "G-ARTIFACT-ADR-ALTS-001",
    "G-ARTIFACT-ADR-SHA-001",
    "G-ARTIFACT-RA-ACK",
    "G-ARTIFACT-RA-ACK-001",
    "G-ARTIFACT-RA-ACK-002",
    "G-ARTIFACT-RA-ACK-003",
    "G-ARTIFACT-RA-ACK-004",
    "G-ARTIFACT-RA-ACS",
    "G-ARTIFACT-RA-ACS-001",
    "G-ARTIFACT-RA-ACS-002",
    "G-ARTIFACT-RA-DEPTH-CONSIST-001",
    "G-ARTIFACT-RA-DEPTH-SCHEMA-001",
    "G-ARTIFACT-RA-GATE-SOURCE-001",
    "G-ARTIFACT-RA-ISSUE-001",
    "G-ARTIFACT-RA-MEMO-001",
    "G-ARTIFACT-RA-MEMO-002",
    "G-ARTIFACT-RA-MEMO-AC-001",
    "G-ARTIFACT-RA-MEMO-AC-002",
    "G-ARTIFACT-RA-MEMO-AC-003",
    "G-ARTIFACT-RA-MEMO-AC-004",
    "G-ARTIFACT-RA-NORM-PROV",
    "G-ARTIFACT-RA-NORM-PROV-001",
    "G-ARTIFACT-RA-NORM-PROV-002",
    "G-ARTIFACT-RA-NORM-PROV-003",
    "G-ARTIFACT-RA-NORM-PROV-004",
    "G-ARTIFACT-RA-NORM-PROV-005",
    "G-ARTIFACT-RA-NORM-PROV-006",
    "G-ARTIFACT-RA-NORM-SCHEMA-001",
    "G-ARTIFACT-RA-REF",
    "G-ARTIFACT-RA-REF-001",
    "G-ARTIFACT-STEP2-APPROVAL",
    "G-ARTIFACT-STEP2-APPROVAL-001",
    "G-ARTIFACT-STEP2-APPROVAL-002",
    "G-ARTIFACT-STEP2-APPROVAL-003",
    "G-ARTIFACT-STEP2-APPROVAL-004",
    "G-ARTIFACT-STEP3-UNTRACKED-001",
    "G-ARTIFACT-STEP4-GATES-001",
    "G-GEN",
    "G-REDISPATCH",
    "G-REPORT-RA",
    "G-REPORT-RA-AC-001",
    "G-REPORT-RA-AC-002",
    "G-REPORT-RA-DIGEST-001",
    "G-REVIEW-START-BIND-001",
    "G-REVIEW-START-IDEMPOTENCY-001",
    "G-REVIEW-START-INPUT-001",
    "G-REVIEW-START-LOCK-001",
    "G-REVIEW-START-PROMPT-001",
    "G-REVIEW-START-READBACK-001",
    "G-REVIEW-START-REPORT-001",
    "G-REVIEW-START-SESSION-001",
    "G-REVIEW-START-STEP4-001",
    "G-REVIEW-START-URL-001",
    "G-REVIEW-START-WRITE-001",
    "G-WRITE-SCOPE-BASE-001",
    "G-WRITE-SCOPE-DOMAIN-001",
]

# ID の正本を持つスクリプトのテンプレート群。
GATE_SCRIPT_DIRS = ("skills/session-handover/scripts", "bin", "hooks")

# QUALITY_GATE §2.1 の deny / ask の対象のうち、guard-git-write.sh 側に文字列として現れるもの。
HOOK_SCOPE_TOKENS = [
    "force-with-lease",
    "--delete",
    "repo delete",
    "--hard",
    "amend",
    "rebase",
    "find-generic-password",
    "dump-keychain",
    "credential",
    "printenv",
    "show-token",
    "with-token",
    "secretsmanager",
    "vault",
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "pr create",
    "pr comment",
    "issue comment",
    "gh api",
]


def _read(rel: str) -> str:
    return (TEMPLATES / rel).read_text(encoding="utf-8")


def check_tokens(text: str, tokens) -> list:
    """text に含まれないトークンを返す。"""
    return [t for t in tokens if t not in text]


def check_norms(norms=None) -> list:
    errors = []
    for norm_id, rel, tokens in NORMS if norms is None else norms:
        path = TEMPLATES / rel
        if not path.is_file():
            errors.append(
                f"{norm_id}: 担当ファイルがありません: templates/{rel}"
                "（統合・改名した場合は、NORMS の file を同じ変更で更新すること）"
            )
            continue
        missing = check_tokens(path.read_text(encoding="utf-8"), tokens)
        if missing:
            errors.append(f"{norm_id}: templates/{rel} からトークンが欠落: {missing}")
    return errors


def _gate_script_text() -> str:
    chunks = []
    for d in GATE_SCRIPT_DIRS:
        for p in sorted((TEMPLATES / d).rglob("*")):
            if p.is_file() and not p.name.endswith(".md.template"):
                chunks.append(p.read_text(encoding="utf-8", errors="ignore"))
    return "\n".join(chunks)


def check_gate_ids(ids=None, script_text=None) -> list:
    """検査 ID の正本（スクリプト）側に ID が残っていることを検査する。

    個別の検査 ID（末尾が 3 桁の数字）は、他の ID の接頭辞としてではなく単独で現れること。
    系統名（それ以外）は、部分文字列として現れればよい。
    """
    text = _gate_script_text() if script_text is None else script_text
    errors = []
    for gid in GATE_IDS_BASELINE if ids is None else ids:
        if re.search(r"-\d{3}$", gid):
            pattern = re.escape(gid) + r"(?![A-Z0-9-])"
            found = re.search(pattern, text) is not None
        else:
            found = gid in text
        if not found:
            errors.append(f"検査 ID がスクリプトのテンプレートにありません: {gid}")
    return errors


def check_hook_scope() -> list:
    text = (TEMPLATES / "hooks/guard-git-write.sh.template").read_text(encoding="utf-8")
    missing = check_tokens(text, HOOK_SCOPE_TOKENS)
    return [f"guard-git-write.sh.template から deny / ask の対象が欠落: {missing}"] if missing else []


def self_check() -> list:
    """検査関数自体が、欠落を検知できることを確認する（常に PASS する検査への退化を防ぐ）。"""
    errors = []
    if check_tokens("alpha beta", ("alpha", "gamma")) != ["gamma"]:
        errors.append("self-check: check_tokens が欠落を検知しない")
    fake = [("X-1", "docs/QUALITY_GATE.md.template", ("このトークンは存在しない-zzz",))]
    if not check_norms(fake):
        errors.append("self-check: check_norms がトークンの欠落を検知しない")
    fake = [("X-2", "docs/存在しないファイル.md.template", ("x",))]
    if not check_norms(fake):
        errors.append("self-check: check_norms が担当ファイルの欠落を検知しない")
    if not check_gate_ids(["G-NOPE-001"], script_text="G-NOPE-0019 G-OTHER-001"):
        errors.append("self-check: check_gate_ids が個別 ID の接頭辞一致を誤って許可する")
    if check_gate_ids(["G-OK-001", "G-FAMILY"], script_text="G-OK-001 G-FAMILY-X"):
        errors.append("self-check: check_gate_ids が正しい ID を誤って拒否する")
    return errors


def main() -> int:
    sections = [
        ("self-check", self_check()),
        (f"NORMS（{len(NORMS)} 規範）", check_norms()),
        (f"GATE_IDS_BASELINE（{len(GATE_IDS_BASELINE)} 件）", check_gate_ids()),
        (f"HOOK_SCOPE_TOKENS（{len(HOOK_SCOPE_TOKENS)} 件）", check_hook_scope()),
    ]
    failed = 0
    for label, errors in sections:
        if errors:
            failed += len(errors)
            print(f"[test_norm_retention] FAIL: {label}")
            for e in errors:
                print(f"  - {e}")
        else:
            print(f"[test_norm_retention] PASS: {label}")
    total_tokens = sum(len(t) for _, _, t in NORMS)
    print(f"[test_norm_retention] 規範 {len(NORMS)} 件 / トークン {total_tokens} 個を検査")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
