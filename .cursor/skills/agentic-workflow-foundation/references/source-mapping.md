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
| `framework.budget_thresholds` | `.cursor/hooks/session-budget-evaluator.sh` / `docs/CONTEXT_BUDGET.md` / `.cursor/hooks/README.md` |
| `framework.upstream_design_inputs` | `docs/CONTEXT_BUDGET.md`（生成根拠の説明） |
| `framework.handoff` | `docs/CONTEXT_BUDGET.md`（本番運用レベルのユーザー手順 / 状態ファイル / 失敗モード / manifest 必須項目 / 非採用設計(non_goals) / 将来拡張(future_notes) / 参考リンク(references)） |
| `project.workflow_pattern` / `project.tracking_artifact` | `AGENTS.md`（Workflow Pattern）/ `docs/AGENT_RUNBOOK.md` / `.cursor/skills/session-planning/SKILL.md` / `.cursor/skills/session-handover/SKILL.md`。ゲート文脈は `.cursor/skills/session-handover/scripts/session-start-gate.sh`（検査対象）/ `docs/QUALITY_GATE.md`（§1.4 検査ID / §1.5 セッション開始ゲート / §3 フェーズ境界ゲート）で補足 |
| `project.name` / `project.one_liner` | `AGENTS.md` / `CLAUDE.md` |
| `project.boundaries` | `AGENTS.md`（Boundaries）/ `.cursor/rules/01-critical-constraints.mdc` |
| `project.quality_gate` | `docs/QUALITY_GATE.md` / `AGENTS.md`（Key Commands）。`profile` は唯一の selector（`foundation` = `bin/foundation-gate self`、`application` = `bin/quality-gate verify`）。`project.quality_gate` は `profile` だけを持つ（`*_cmd` と `gen_artifact_paths` は ADR-0001 で廃止）。 |
| `project.provisioning_auto_approve` | Phase 1.68 の対話承認ポリシー。`true` は plan 検証後の AskQuestion だけを省略し、`bin/project-setup --apply --plan-file <plan_file> --approve-plan <plan_digest>` の digest 検証は維持する。CI / 非対話 generate は参照しない。 |
| `tech_contract` | `scripts/tech_contract.py` が canonical digest・設計書 fingerprint・approval を検証して pin する承認済み派生 SoT。`docs/QUALITY_GATE.md` / `bin/quality-gate` / runtime / review / Domain docs の唯一の tech 依存 consumer 入力。CI・generate・品質ゲートは LLM を呼ばない |
| `tech_contract.quality_gate` | `quality-gate.yaml`（段ごとの argv。`bin/quality-gate` が実行時に読む projection）。`docs/QUALITY_GATE.md` には各段の一般的な契約だけを書き、契約の値は投影しない（ADR-0001）。`project.quality_gate` は selector（`profile`）だけで、契約の代替 SoT ではない |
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
| `github_pr` | `.cursor/skills/agent-github-pr/SKILL.md`（PR 作成ワークフロー）/ `.cursor/skills/agent-github-pr/references/pr-commands.md`（`github-pr-create-safe` wrapper 仕様） |
| `init.yaml > github_access` → root/resolved `github_access` | `bin/_github-auth.sh`（provider dispatcher / API・HTTPS Git 共通契約）/ `bin/_github-{app,keychain}-auth.sh`（backend）/ `bin/github-git-fetch-safe` / `bin/github-*-safe` / `bin/cross-repo-sync-safe`。token / PAT / JWT 本体は manifest に保持しない |
| `init.yaml > gen.skills` → root feature フラグ | `outputs[].feature` による生成対象の選択（`run_resolved_engine.py > _filter_outputs_by_features`）。対応: `agent-code-review` → `code_review.enabled` / `agent-github-pr` → `github_pr.enabled` / `agent-github-issue` → `github_issue.enabled` / `workflow-orchestrator` → `agent_workflow.orchestrator_skill` / `maintenance-docs-workflow` → `agent_workflow.maintenance_docs.enabled` / `maintenance-gotchas-workflow` → `agent_workflow.maintenance_gotchas.enabled` / `requirement-analysis` → `requirement_analysis.enabled` / `deep-thinking` → `deep_thinking.enabled` / `agent-kaizen` → `agent_kaizen.enabled` / `cross-repository-knowledge-link` → `cross_repo_knowledge.enabled`。`agent_workflow.enabled`（workflow docs と gate スクリプト群の土台）は、workflow 系 4 skill の OR で導出する。workflow 系 4 skill のいずれかが true の間、`requirement-analysis: false` は exit 2（`gate-artifact.py` が step1 の requirement-analysis 系フィールドを必須とするため）。seed の `outputs[].required_sections` は `{text, feature}` 形式で、feature が有効なときだけ必須にできる（`_filter_outputs_by_features` が解決。例: `G-MDOCS-REASON-002` は `agent_workflow.maintenance_docs`）。対応表の SoT は `scripts/apply_kit_init.py` の `SKILL_FEATURE_PATHS`。`gen.skills` を書かなければ root に触れない。常時生成の `session-planning` / `session-handover` / `campaign-cleanup` / `domain-docs` は対象外。無効化後の残骸は generate が WARN で列挙するだけで削除しない |
| `deep_thinking` | `.cursor/skills/deep-thinking/SKILL.md`（内部 A/B 並列分析 + C 統合裁定。ユーザー明示起動は自然言語、ワークフロー起動は呼出元 Investigation Memo へ出力を分岐。一次証跡優先の採用順位、同一モデル時の限定性開示、A/B 未回収時の中止規約、静的保証と実行時制約の境界表を含む）/ `config.yaml`（モデル・実行パラメータの SoT。seed モード。`require_distinct_models` / `max_issues_per_round` / `stop_when` を含む）/ `references/analyst-brief.md`（Ledger スキーマ・`不明` 正規値・ブリーフ欠落報告・検査次元カバレッジ契約）/ `../requirement-analysis/references/deep-brief.md`（requirement_analysis 有効時のワークフロー用ブリーフ。空でない検査次元インベントリを渡す契約）/ `references/verification-flags.md`（`MODEL_HOMOGENEOUS` を含む。静的検査との関係を明記）/ `references/issue-card-format.md`（再審三条件・ラウンド配布上限）/ `references/response-synthesis.md`（ユーザー明示起動時のみの一次証跡優先 tie-break）/ `validate_deep_thinking.py`（静的契約ゲート G-DEEP-*。audit 統合）/ `docs/QUALITY_GATE.md §4.1`（静的契約ゲートの検査 ID・対象外の実行時特性） |
| `tech_contract.provisioning.preflight_checks` | `installed-marker`（`covers_packages` + closed `validation`）/ `absent-marker`（`forbidden_packages` exact cover）/ `state-digests` / `json-value-pattern`（形式 pattern への fullmatch。版の数値は持たない）等（`check_tech_stack_conformance.py` が generic 評価） |
| `tech_contract.runtime_materialization.reality.required_packages` | `installed-marker.covers_packages` union による exact cover（schema 検証 + runtime `validation` 意味検証。Python 推論なし） |
| `tech_contract.runtime_materialization.reality.forbidden_packages` | `absent-marker.covers_packages` union による exact cover（schema 検証のみ。target 存在時 fail） |
| `tech_contract.quality_gate.<段>.vessel` | `runtime_materialization.actions[].target`（`owned-text-block` / `json-key-default` / `create-if-missing`）。argv が指す入口（器）を、ブループリントのビルド方式に従って作る。スタブは fail-closed で、`bin/quality-gate verify` でだけ失敗する。kit はビルド方式を持たない |
| `tech_contract.runtime_materialization.actions` | `package.json` / `tsconfig.json` / `pnpm-workspace.yaml`（`provision_runtime --plan/--apply` の唯一 write path。`materialize_runtime --check` は renderability のみ） |
| `marker_id` | `.gitignore` / `.cursorignore` の固定除外パターン。Meta 常時行（`.cursor/.session/` 等）と認証情報・秘密鍵の除外はテンプレ固定。 |
| `project.ignore_dirs` | `.gitignore` managed ブロック。`tech_contract.provisioning.command_actions[].writes` と postcondition `marker` から `contract_projection.project_ignore_dirs` が決定論的に投影する。技術名推論は行わない。 |


## 変更時の運用

1. immutable upstream docs / stateless resolver / `framework.*` / `outputs[]` / `templates/*` / seed `session.*` の変更は、基盤定義変更として扱う。PO 確定済み事項は再質問せず、未確定事項のみ PO 承認を得る。`outputs[]` は seed manifest が単一 SoT であり、root manifest には保持しない（`ROOT_OVERLAY_KEYS` に含まれず生成に使われないため、bootstrap が除去する）。
2. `project.*` と `github_access`、および `gen.skills`（書いた場合のみ。生成する skill の feature フラグ）は Phase 1.5 の `init.yaml` → `apply_kit_init.py` で確定する（workflow_pattern は開発型固定、GitHub provider は `github_app | keychain`）。`gen.skills` に関する設計判断（`gen` 名前空間、省略時に root へ触れないこと、`agent_workflow` の導出、残骸を削除しないこと）は ADR を起票せず、`SKILL.md` の「`gen.skills`（生成 skill の選択）」と本書に残す。`framework.accd_axes` は開発型の軽量実装として seed manifest に固定する。確定値は root `manifest.yaml` に保存する。
3. 技術ブループリントは `manifest.yaml` へ取り込まず、`mode: split` で `docs/tech-stack/` と索引へ出力する。G-* / runtime / CodeRabbit / Domain docs / provisioning は承認済み `tech_contract` だけを consumer とし、契約外の技術名判定や fallback を行わない。
4. `design_doc` は、単独起動の domain-docs（`domain_docs_apply.py`）が、fill の初回成功時と update の適用時に、最後に適用した Design Doc の `source_path` / `source_fingerprint` の2キーで固定する。foundation の生成プロセスは書かない。手で書いた Domain docs 節の更新は `maintenance-docs-workflow` が担う。
5. Phase 2 / Phase 3 は `run_resolved_engine.py` 経由で engine を呼び、unified design / root manifest overlay を foundation 側の stateless 前処理に閉じ込める。
6. root `manifest.yaml` と生成ファイルの評価は PO が行う。プラン実装中に勝手に生成物を作らない。
7. 親コンテキスト削減（Step① の読み込みと Gate C の子への委譲）。ADR は起票しない（`SKILL.md` の「`docs/DECISIONS.md` は…」参照）。PO 承認済み。
   - 親の責務: 文書を全文読まず、パスと返却契約を子へ渡し、結論を左右する根拠の `ファイル:行範囲` だけを確認する。
   - Gate C: 判定主体を「親が直接実施」から「レビューワーカーが調べ、親が根拠を確認して `feasibility_gate` を書く」に変える。モデルは `models.standard_investigation` を再利用する。読む範囲は、変更対象の全文・直接の呼び出し元と呼び出し先・関連テスト・契約（「コード整合性は実装コンテキスト依存」という現行の理由を、この読む範囲で満たす）。
   - Memo: ワーカーが `{slug}--step1-memo.md` に書く。親は step1 envelope の front matter と `investigation_memo_path` だけを書く（deep 経路は deep-thinking の裁定を移管するまで envelope 本文のまま）。Memo は「Step①系 artifact」に加え、削除ルールと退出契約の例を揃える。
   - 返却契約: status / 成果物パス / 結論 3 行以内 / 根拠の行範囲。Gate C は 8 項目 × 1 行（判定・根拠）+ 読んだファイル一覧。
   - 補強（ゲートの FAIL 条件が増える）: Memo に「Gate C 実現可能性」節を必須見出しとして加え、`gate-artifact.py` が 8 項目の存在・`ファイル:行範囲`・引用先の実在・行数の範囲内を検査する。引用先は repo root を cwd とする `Path.resolve()` で解決する（`--check-implementation-approval` と同じ規則。現行の Memo 検査の「ファイル名のみ解決」とは別規則）。確かめるのは引用の実在まで。既存の Memo と進行中キャンペーンの Memo は FAIL するため、kit-update の適用は進行中キャンペーンの archive 後に行う。
   - 差し戻し: Step③・④ で Gate C の 8 項目に Memo に無い事実が見つかったら Step① の再調査へ戻し、tracker に項目名と件数だけを記録する。
   - digest ヘルパー（判定の意味・終了コードは変えない）: `gate-artifact.py --compute-requirements-digest <normalize-artifact> <memo-file>` が `requirements_digest` を計算して `PASS: <64桁 hex>` を出す。契約が固定していなかった直列化を、`task_type` + `fields[]` の name/value + Memo の AC-ID/content、UTF-8・key 辞書順・compact JSON、文字列の空白畳み込み、fields は (name, value) 順・AC は id 順、と決める（`requirement-contract.md` の「requirements_digest の生成方法」）。照合するゲートは無いので、既存の値との食い違いでは止まらない。`workflow-gate.sh` には追加しない。
   - 撤退条件: 測定キャンペーンで (a) 判断を要する項目（並行性・性能制約 / docs と実装の乖離 / 依存関係）の見落としによる差し戻しが 1 件以上、(b) 同じ項目の見落としが 2 キャンペーン続く、(c) 親が根拠確認でレビューワーカーの誤りを 1 キャンペーンで 2 件以上見つけた、のいずれかなら Gate C の判定主体を親に戻す（他の変更は維持）。閾値は暫定で、最初の測定後に PO と見直す。
