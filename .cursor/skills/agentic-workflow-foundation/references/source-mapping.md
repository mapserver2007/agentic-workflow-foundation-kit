# source-mapping — unified design → resolved manifest/templates → 出力ファイル のトレーサビリティ

> 本スキルでは `.cursor/docs/AI_AGENT_UNIFIED_DESIGN.md` / `.cursor/docs/AI_BUSINESS_AGENT_SUITE.md` を immutable upstream SoT として読み取り、`.cursor/skills/agentic-workflow-foundation/manifest.yaml` + `templates/` を schema/default として使う。スキル実行時に `scripts/run_resolved_engine.py` が一時 resolved skill-dir を作成し、既存 engine に渡す。
>
> 技術ブループリントは per-project 入力として `init.yaml > tech_stack_design.filename` で必須指定する（配置は `.cursor/docs/` 固定）。engine の `mode: split` が、`docs/tech-stack/`（見出し単位の逐語の分割ファイル）と索引 `docs/tech-stack.md` として出力する。`.cursor` 配下に永続的な project manifest は作らない。
>
> Phase 2 / Phase 3 では `scripts/run_resolved_engine.py` が immutable design docs の fingerprint / 構造化要件と、root `manifest.yaml` の `project` / `framework.accd_axes` / `tech_contract` / `session` / `domain_docs` / feature-flag overlay keys を seed manifest に overlay する。承認済み `tech_contract` が quality gate / review / tech 依存 domain docs / provisioning の唯一 consumer 入力であり、registry live compose や tech 名カテゴリ推論は使用しない。root `manifest.yaml > design_doc`（`source_path` / `source_fingerprint`）は、最後に適用した Design Doc の変更検知だけを担い、seed への overlay 対象ではない。業務仕様本文は、foundation の生成プロセスの外で、単独起動の domain-docs が書く。
>
> **対象外**: 生成/監査エンジン `agentic-workflow-engine`（`generate.py` / `audit.py` / `genlib.py`）は本マッピングに含めない。エンジンは How ツールであり、本スキルの生成出力ではない。

## 参照文書の位置づけ

| 文書 | 位置づけ |
| --- | --- |
| `.cursor/docs/AI_AGENT_UNIFIED_DESIGN.md` | immutable upstream SoT。セッション管理、Lost in the Middle、レイヤー構造、Hook 配置の設計入力。 |
| `.cursor/docs/AI_BUSINESS_AGENT_SUITE.md` | immutable upstream SoT。ACCD / Agent Conduct / YAML正本+Gate の設計入力。 |
| `.cursor/docs/{tech_stack_design_filename}` | per-project 技術ブループリント（技術スタックと構成のベストプラクティス）の正本。ファイル名は `init.yaml > tech_stack_design.filename` で必須指定。`tech_contract` の起案元であり、`mode: split` で `docs/tech-stack/` と索引 `docs/tech-stack.md` へ出力される。 |
| `designs/docs/*.md`（見本 `*.sample.md` を除く） | per-project の業務設計入力。foundation の生成は読まない。PO が `AskQuestion` で1つ選び、seed の `outputs[]` から生成した domain-docs スキルを単独で起動して、Domain docs の本文へ構造化する（自動検知はしない）。 |

## マッピング表

| manifest キー | 出力ファイル |
| --- | --- |
| `framework.naming` | `AGENTS.md`（Documentation Naming Convention）/ `docs/QUALITY_GATE.md`（G-DOC-NAMING） |
| `framework.hook_events` | `.cursor/hooks.json` / `.cursor/hooks/README.md` |
| `framework.exit_codes` | `docs/QUALITY_GATE.md` |
| `framework.design_dimensions` | `docs/DECISIONS.md` / `.cursor/rules/00-init.mdc` |
| `framework.accd_axes` | `docs/AGENT_RUNBOOK.md §0`（開発型の軽量実装として seed manifest に固定し、root manifest から overlay） |
| `framework.agent_conduct` | `.cursor/rules/02-agent-conduct.mdc` |
| `framework.budget_thresholds` | `.cursor/hooks/session-tracker-nudge.sh` / `.cursor/hooks/session-bootstrap.sh` / `.cursor/hooks/session-compact-observer.sh` / `.cursor/skills/session-handover/scripts/session-start-gate.sh` / `docs/CONTEXT_BUDGET.md` / `.cursor/hooks/README.md`。seed manifest の固定値が単一 SoT で、生成時の再導出は無い（`min_context_window_tokens` / `init.yaml > context_budget` / Phase 1.55 resolver は、警告閾値の撤去後に使い道が無くなったため廃止） |
| `framework.upstream_design_inputs` | `docs/CONTEXT_BUDGET.md`（生成根拠の説明） |
| `framework.handoff` | `docs/CONTEXT_BUDGET.md`（本番運用レベルのユーザー手順 / 状態ファイル / 失敗モード / manifest 必須項目 / 非採用設計(non_goals) / 将来拡張(future_notes) / 参考リンク(references)） |
| `project.workflow_pattern` / `project.tracking_artifact` | `AGENTS.md`（Workflow Pattern）/ `docs/AGENT_RUNBOOK.md` / `.cursor/skills/session-planning/SKILL.md` / `.cursor/skills/session-handover/SKILL.md`。ゲート文脈は `.cursor/skills/session-handover/scripts/session-start-gate.sh`（検査対象）/ `docs/QUALITY_GATE.md`（§1.4 検査ID / §1.5 セッション開始ゲート / §3 フェーズ境界ゲート）で補足 |
| `project.name` / `project.one_liner` | `AGENTS.md` / `CLAUDE.md` |
| `project.boundaries` | `AGENTS.md`（Boundaries）/ `.cursor/rules/01-critical-constraints.mdc` |
| `project.quality_gate` | `docs/QUALITY_GATE.md` / `AGENTS.md`（Key Commands）。`profile` は唯一の selector（`foundation` = `bin/foundation-gate self`、`application` = `bin/quality-gate verify`）。`project.quality_gate` は `profile` だけを持つ（`*_cmd` と `gen_artifact_paths` は廃止）。 |
| `project.provisioning_auto_approve` | Phase 1.68 の対話承認ポリシー。`true` は plan 検証後の AskQuestion だけを省略し、`bin/project-setup --apply --plan-file <plan_file> --approve-plan <plan_digest>` の digest 検証は維持する。CI / 非対話 generate は参照しない。 |
| `tech_contract` | `scripts/tech_contract.py` が canonical digest・設計書 fingerprint・approval を検証して pin する承認済み派生 SoT。`docs/QUALITY_GATE.md` / `bin/quality-gate` / runtime / review / Domain docs の唯一の tech 依存 consumer 入力。CI・generate・品質ゲートは LLM を呼ばない |
| `tech_contract.quality_gate` | `quality-gate.yaml`（段ごとの argv。`bin/quality-gate` が実行時に読む projection）。`docs/QUALITY_GATE.md` には各段の一般的な契約だけを書き、契約の値は投影しない。`project.quality_gate` は selector（`profile`）だけで、契約の代替 SoT ではない |
| `tech_contract.runtime_materialization` | `scripts/provision_runtime.py` / `bin/project-setup`。`--plan` は read-only、`--apply` は contract digest と target preimage が一致する承認済み plan だけを実行する |
| `.cursor/docs/{tech_stack_design_filename}`（`mode: split` の入力） | `docs/tech-stack/`（逐語の分割ファイル）/ `docs/tech-stack.md`（索引）/ `AGENTS.md`（Tech Stack はポインタのみ）。G-* / runtime / review / Domain docs / provisioning の consumer 入力には使用しない（それらは承認済み `tech_contract` だけ） |
| `tech_contract.review.coderabbit` | `.coderabbit.yaml`（CodeRabbit レビュー設定。承認済み contract の構造化データをそのまま投影） |
| `tech_contract.domain_docs.resolved` | `docs/spec.md` / `docs/spec/README.md` / `docs/architecture.md` / `docs/api.md` / `docs/data-models.md` / `docs/coding-standards.md` / `docs/workflows.md`（Domain 層スケルトン。承認済み contract の sections/content をそのまま投影、seed モード） |
| `outputs[]`（domain-docs） | `.cursor/skills/domain-docs/SKILL.md`。seed の `outputs[]` から生成する起案手順（所有権表、持ち込む内容、図の引継ぎ、契約節、機能仕様の規則）。所有権の SoT は `scripts/domain_docs_apply.py` の `OWNERSHIP` で、テンプレートへ写した表はテストで一致を検査する |
| `design_doc`（`source_path` / `source_fingerprint`） | `scripts/domain_docs_apply.py` が、PO の選んだ Design Doc と最後に適用した Design Doc の比較（`state` の unpinned / fresh / stale / switched）に使う。`docs/spec.md` / `docs/spec/README.md` / `docs/architecture.md` / `docs/api.md` / `docs/data-models.md` / `docs/workflows.md` の本文と `docs/spec/{slug}.md` は、単独起動した domain-docs の結果を apply が書く（fill は器のままの節だけ、update は承認を得て既存本文とマージ）。書込み前に `scripts/domain_docs_gate.py` が構造を検査する（`G-DOCFILL-*`）。`docs/architecture.md` の「技術ブループリントの適用」（束縛節）は所有権表の対象外で、同じ結果ファイルの `binding` を、apply が fill だけで書く（`module` の owner は `state` が git remote origin の文字列から取り出す）。 |
| `session.large_task_threshold` | `.cursor/skills/session-planning/SKILL.md` |
| `session.verification.gate_command` | `.cursor/skills/session-handover/SKILL.md` / `.cursor/skills/session-handover/scripts/verification-gate.sh` |
| `outputs[]`（campaign cleanup） | `.cursor/skills/campaign-cleanup/SKILL.md` / `.cursor/skills/campaign-cleanup/config.yaml` / `.cursor/skills/campaign-cleanup/scripts/campaign-cleanup.sh`。allowlist 内 runtime の current campaign 保護と承認なし apply の削除境界 |
| `framework.security` | `AGENTS.md > Boundaries`（宣言的ルール）/ `.cursor/hooks/guard-git-write.sh`（deterministic deny/ask 強制）/ `.cursor/skills/agent-code-review/references/gh-commands.md`（レビュー用 wrapper コマンドリファレンス）/ `.cursor/skills/agent-github-pr/references/pr-commands.md`（PR 作成用 wrapper コマンドリファレンス） |
| `github_pr` | `.cursor/skills/agent-github-pr/SKILL.md`（PR 作成ワークフロー。`wrapper_mode` で wrapper 経由 / prompt 出力を分岐）/ `.cursor/skills/agent-github-pr/references/pr-commands.md`（`github-pr-create-safe` wrapper 仕様。wrapper 専用で mode 分岐しない）/ `.cursor/skills/agent-github-pr/pr-prompt.md`（prompt モードの依頼文雛形。seed のため初回生成のみ、ユーザーが自由に編集し、`required_sections` は持たない） |
| `init.yaml > github_pr.mode` → root/resolved `github_pr.wrapper_mode` | `agent-github-pr/SKILL.md` の条件分岐と、`SKILL.md` の `required_sections`（`github-pr-create-safe` は `{text, feature: github_pr.wrapper_mode}` で wrapper 時のみ必須）。`wrapper` → `true` / `prompt` → `false`。テンプレートの `{{#if}}` は truthiness のみ評価するため bool で持つ。`github_pr` を書かなければ root に触れず、seed 既定の `true` を使う。投影は `scripts/apply_kit_init.py`（`_set_github_pr_wrapper_mode`。`wrapper_mode` 行が無い root には `enabled` の直後へ挿入する）。`gen.skills` の `agent-github-pr`（`github_pr.enabled`）とは独立 |
| `init.yaml > github_access` → root/resolved `github_access` | `bin/_github-auth.sh`（provider dispatcher / API・HTTPS Git 共通契約）/ `bin/_github-{app,keychain}-auth.sh`（backend）/ `bin/github-git-fetch-safe` / `bin/github-*-safe` / `bin/cross-repo-sync-safe`。token / PAT / JWT 本体は manifest に保持しない |
| `init.yaml > gen.skills` → root feature フラグ | `outputs[].feature` による生成対象の選択（`run_resolved_engine.py > _filter_outputs_by_features`）。対応: `agent-code-review` → `code_review.enabled` / `agent-github-pr` → `github_pr.enabled` / `agent-github-issue` → `github_issue.enabled` / `workflow-orchestrator` → `agent_workflow.orchestrator_skill` / `maintenance-docs-workflow` → `agent_workflow.maintenance_docs.enabled` / `maintenance-gotchas-workflow` → `agent_workflow.maintenance_gotchas.enabled` / `requirement-analysis` → `requirement_analysis.enabled` / `deep-thinking` → `deep_thinking.enabled` / `cross-repository-knowledge-link` → `cross_repo_knowledge.enabled`。`agent_workflow.enabled`（workflow docs と gate スクリプト群の土台）は、workflow 系 4 skill の OR で導出する。workflow 系 4 skill のいずれかが true の間、`requirement-analysis: false` は exit 2（`gate-artifact.py` が step1 の requirement-analysis 系フィールドを必須とするため）。seed の `outputs[].required_sections` は `{text, feature}` 形式で、feature が有効なときだけ必須にできる（`_filter_outputs_by_features` が解決。例: `G-MDOCS-REASON-002` は `agent_workflow.maintenance_docs`）。対応表の SoT は `scripts/apply_kit_init.py` の `SKILL_FEATURE_PATHS`。`gen.skills` を書かなければ root に触れない。常時生成の `session-planning` / `session-handover` / `campaign-cleanup` / `domain-docs` は対象外。無効化後の残骸は generate が WARN で列挙するだけで削除しない |
| `deep_thinking` | `.cursor/skills/deep-thinking/SKILL.md`（内部 A/B 並列分析 + C 統合裁定。ユーザー明示起動は自然言語、ワークフロー起動は呼出元 Investigation Memo へ出力を分岐。一次証跡優先の採用順位、同一モデル時の限定性開示、A/B 未回収時の中止規約、静的保証と実行時制約の境界表を含む）/ `config.yaml`（モデル・実行パラメータの SoT。seed モード。`require_distinct_models` / `max_issues_per_round` / `stop_when` を含む）/ `references/analyst-brief.md`（Ledger スキーマ・`不明` 正規値・ブリーフ欠落報告・検査次元カバレッジ契約）/ `../requirement-analysis/references/deep-brief.md`（requirement_analysis 有効時のワークフロー用ブリーフ。空でない検査次元インベントリを渡す契約）/ `references/verification-flags.md`（`MODEL_HOMOGENEOUS` を含む。静的検査との関係を明記）/ `references/issue-card-format.md`（再審三条件・ラウンド配布上限）/ `references/response-synthesis.md`（ユーザー明示起動時のみの一次証跡優先 tie-break）/ `validate_deep_thinking.py`（静的契約ゲート G-DEEP-*。audit 統合）/ `docs/QUALITY_GATE.md §4.1`（静的契約ゲートの検査 ID・対象外の実行時特性） |
| `tech_contract.provisioning.preflight_checks` | `executable-exists` / `path-exists` / `json-value-pattern`（形式 pattern への fullmatch。版の数値は持たない）/ `json-key-present`（`bin/project-setup --preflight`＝`runtime_plan.run_preflight` が generic 評価。subprocess は起動しない） |
| `tech_contract.provisioning.command_actions` | 常に `[]`。封印済み契約の `contract_digest` / `projection_digest` を保つためにキーだけ残す。中身のある値、`runtime_materialization.reality`、パッケージ系 preflight、`owned-text-render` / `json-key-merge` は雛形モードとともに廃止し、`tech_contract.py` が exit 2 で拒否する |
| `tech_contract.quality_gate.<段>.vessel` | `runtime_materialization.actions[].target`（`owned-text-block` / `json-key-default` / `create-if-missing`）。argv が指す入口（器）を、ブループリントのビルド方式に従って作る。スタブは fail-closed で、`bin/quality-gate verify` でだけ失敗する。kit はビルド方式を持たない |
| `tech_contract.runtime_materialization.actions` | 入口（器）を置くファイル（例: `Makefile` / `package.json`）。`provision_runtime --plan/--apply` の唯一 write path。`--plan` が描画と所有権の競合を検査する |
| `marker_id` | `.gitignore` / `.cursorignore` の固定除外パターン。Meta 常時行（`.cursor/.session/` 等）と認証情報・秘密鍵の除外はテンプレ固定。契約からの投影は無い |


## 変更時の運用

1. immutable upstream docs / stateless resolver / `framework.*` / `outputs[]` / `templates/*` / seed `session.*` の変更は、基盤定義変更として扱う。PO 確定済み事項は再質問せず、未確定事項のみ PO 承認を得る。`outputs[]` は seed manifest が単一 SoT であり、root manifest には保持しない（`ROOT_OVERLAY_KEYS` に含まれず生成に使われないため、bootstrap が除去する）。
2. `project.*` と `github_access`、および `gen.skills`（書いた場合のみ。生成する skill の feature フラグ）は Phase 1.5 の `init.yaml` → `apply_kit_init.py` で確定する（workflow_pattern は開発型固定、GitHub provider は `github_app | keychain`）。`gen.skills` に関する設計判断（`gen` 名前空間、省略時に root へ触れないこと、`agent_workflow` の導出、残骸を削除しないこと）は ADR を起票せず、`SKILL.md` の「`gen.skills`（生成 skill の選択）」と本書に残す。`framework.accd_axes` は開発型の軽量実装として seed manifest に固定する。確定値は root `manifest.yaml` に保存する。
3. 技術ブループリントは `manifest.yaml` へ取り込まず、`mode: split` で `docs/tech-stack/` と索引へ出力する。G-* / runtime / CodeRabbit / Domain docs / provisioning は承認済み `tech_contract` だけを consumer とし、契約外の技術名判定や fallback を行わない。
4. `design_doc` は、単独起動の domain-docs（`domain_docs_apply.py`）が、fill の初回成功時と update の適用時に、最後に適用した Design Doc の `source_path` / `source_fingerprint` の2キーで固定する。foundation の生成プロセスは書かない。手で書いた Domain docs 節の更新は `maintenance-docs-workflow` が担う。
5. Phase 2 / Phase 3 は `run_resolved_engine.py` 経由で engine を呼び、unified design / root manifest overlay を foundation 側の stateless 前処理に閉じ込める。
6. root `manifest.yaml` と生成ファイルの評価は PO が行う。プラン実装中に勝手に生成物を作らない。
