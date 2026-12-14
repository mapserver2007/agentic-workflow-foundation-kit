# Agentic Workflow Foundation Kit

AI エージェント（Cursor Agent など）を開発プロジェクトに組み込むための基盤ファイル群を、**統一設計書 + seed manifest + templates + project manifest** から決定論的に生成・監査するツールキットです。

このリポジトリは「生成される基盤」そのものではなく、基盤を生成するための **Cursor Skill と Python エンジン一式**です。対象プロジェクトで `agentic-workflow-foundation` を実行すると、`AGENTS.md`、Cursor Rules、Hooks、運用 docs、Domain 層ドキュメント、セッション管理スキル（`session-planning` / `session-handover` / `campaign-cleanup`）、Domain 本文起案スキル（`domain-docs`。単独で起動する）、GitHub 連携スキル、多角評価スキル、wrapper スクリプト、任意の CodeRabbit / review スキル設定がワークスペース直下に展開されます。

**本リポジトリは dogfooding 構成**です。キット本体（`.agents/skills/agentic-workflow-foundation` / `agentic-workflow-engine`）に加え、ルート直下に `manifest.yaml` と生成物（`AGENTS.md`、`docs/`、`bin/` 等）が同居しています。生成物の変更は manifest / templates 経由の再生成が正規ルートです。

## できること

| 領域 | 生成・管理するもの |
| --- | --- |
| Context / Meta | `AGENTS.md`、`CLAUDE.md`、`docs/AGENT_RUNBOOK.md`、`docs/QUALITY_GATE.md` |
| Constraints | `.cursor/rules/00-init.mdc`、`01-critical-constraints.mdc`、`02-agent-conduct.mdc` |
| Capabilities | `session-planning`、`session-handover`、`campaign-cleanup`、`domain-docs`、任意の `workflow-orchestrator`、`requirement-analysis`、`maintenance-docs-workflow`、`maintenance-gotchas-workflow`、`agent-code-review`、`agent-github-pr`、`agent-github-issue`、`cross-repository-knowledge-link`、`deep-thinking` |
| Automation | `.cursor/hooks/*.sh`、`.cursor/hooks.json`、Git write guard、Context Budget Hooks（byte-count helper、progress emitter、review-start 追記 helper、compact 観測、会話ログ）、workflow / artifact / archive / review-start ゲート |
| Project Docs (Meta) | `docs/AGENT_RUNBOOK.md`、`docs/QUALITY_GATE.md`、`docs/CONTEXT_BUDGET.md`、`docs/references/context-budget-internals.md`、`docs/DECISIONS.md`、`docs/GOTCHAS.md` |
| Project Docs (Domain) | `docs/spec.md`、`docs/spec/`、`docs/architecture.md`、`docs/api.md`、`docs/data-models.md`、`docs/coding-standards.md`、`docs/workflows.md` |
| Tech Stack | `docs/tech-stack.md`（Domain 層）、quality gate contract、CodeRabbit / Domain docs の自動解決 |
| Agent Workflow | 任意の `docs/agent-tasks/agent-workflow/**`（6 段階：①〜⑥）、`docs/agent-tasks/{reports,reviews,maintenance-docs}/`、`workflow-orchestrator`、`requirement-analysis`、`maintenance-docs-workflow`、`maintenance-gotchas-workflow` |
| Multi-perspective | 任意の `.agents/skills/deep-thinking/**`（A/B 並列分析 + C 統合裁定） |
| GitHub Wrappers | `bin/_github-auth.sh`、`bin/_github-{app,keychain}-auth.sh`、`bin/github-git-fetch-safe`、`bin/github-*-safe`、`bin/cross-repo-sync-safe` |
| Cross-Repo | 任意の `.agents/skills/cross-repository-knowledge-link/**`、`bin/cross-repo-sync-safe` |
| Review Integration | 任意の `.coderabbit.yaml` と CodeRabbit path instructions |

`docs/DECISIONS.md`、`docs/GOTCHAS.md`、Domain 層ドキュメント群（`docs/spec.md` 等）、スキル設定（`campaign-cleanup` / `workflow-orchestrator` / `deep-thinking` / `requirement-analysis` の `config.yaml` と `cross-repository-knowledge-link` の `config.json`）、`docs/agent-tasks/{reports,reviews,maintenance-docs}/.gitkeep` は、存在しない場合だけ初期生成する `seed` モードです。Domain 層ドキュメントの本文は、foundation の生成では埋めません（器だけを作ります）。Design Doc はプロジェクトごとに作られ、その都度 Domain docs を更新するため、`domain-docs` スキルを単独で起動し、`designs/docs/*.md` から使うファイルを PO が選んで埋めます。`.gitignore` と `.cursorignore` は既存内容を保持し、`marker_id: agentic-foundation` の管理ブロックだけを更新します。

## 現行アーキテクチャ

```text
immutable upstream SoT
  .agents/docs/AI_AGENT_UNIFIED_DESIGN.md
  .agents/docs/AI_BUSINESS_AGENT_SUITE.md
        │
        ▼
agentic-workflow-foundation（What）
  seed manifest + templates + resolver scripts
        │
        ├─ bootstrap: root manifest.yaml を生成 / framework 同期
        ├─ contract: 技術ブループリント（SoT）→ LLM draft → validate / PO approval → tech_contract pin
        ├─ resolve: 承認済み tech_contract を quality gate / runtime / review / domain docs へ投影
        ▼
run_resolved_engine.py
  seed + upstream metadata + root manifest overlay から
  一時 resolved skill-dir を作成
        │
        ▼
agentic-workflow-engine（How）
  generate.py / audit.py / genlib.py
        │
        ▼
対象プロジェクトの基盤ファイル群
```

中核は **What / How の分離**です。

`agentic-workflow-foundation` は、どのファイルをどの内容で出すかを持つ設定スキルです。統一設計書、seed `manifest.yaml`、`templates/`、project manifest の重ね合わせ、tech stack の事実取り込み、承認済み `tech_contract` の検証・投影を担当します。G-* / runtime / CodeRabbit / Domain docs / Provisioning の技術依存入力は `tech_contract` のみです。

`agentic-workflow-engine` は、解決済みの `manifest.yaml + templates/` だけを受け取る生成・監査エンジンです。統一設計書や root `manifest.yaml` を直接読まず、`render` / `seed` / `marker` モードでファイルをバイト一致再現します。Design Doc から Domain 層本文を埋める作業は、foundation の生成プロセスにも engine にも含まれず、単独起動の `domain-docs`（`domain_docs_apply.py`）が行います。

## リポジトリ構成

```text
agentic-workflow-foundation-kit/
├── README.md                          # 本ファイル（手管理）
├── setup.md                           # 外部サービス・Cursor 設定手順
├── LICENSE
├── install.sh                         # 初回のみ使う CLI 依存の install / check
├── init.yaml                          # 初期入力 SoT（project / tech stack / context budget / github_access。生成対象外）
├── manifest.yaml                      # 正式 project manifest（スキル実行で生成）
├── designs/
│   └── docs/                          # Design Doc の置き場。domain-docs 起動時に PO が *.md から選ぶ
│       └── designdoc.sample.md        # 見本（*.sample.md は選択候補から除外される）
│
├── AGENTS.md                          ┐
├── CLAUDE.md                          │
├── .coderabbit.yaml                   │
├── bin/                               │ 生成物（dogfooding）
│   ├── quality-gate                   │ アプリ品質の公開入口（常時）
│   ├── foundation-gate                │ 基盤保守の公開入口（foundation.enabled）
│   ├── project-setup                  │ runtime 計画の提示と適用（foundation.enabled）
│   ├── _github-auth.sh                │
│   ├── _github-{app,keychain}-auth.sh │
│   ├── github-pr-*-safe               │
│   ├── github-issue-*-safe            │
│   └── cross-repo-sync-safe           │
├── docs/                              │
│   ├── AGENT_RUNBOOK.md               │
│   ├── QUALITY_GATE.md                │
│   ├── CONTEXT_BUDGET.md              │
│   ├── references/                    │
│   ├── tech-stack.md / tech-stack/    │ ブループリントの索引と、見出し単位の逐語の分割ファイル
│   ├── DECISIONS.md / GOTCHAS.md      │
│   ├── spec.md / spec/                │
│   ├── architecture.md / api.md / …   │
│   └── agent-tasks/                   ┘ reports / reviews / maintenance-docs を含む
│
├── .agents/                                  # 共通層: Cursor 以外の AI からも読める資産
│   ├── docs/
│   │   ├── AI_AGENT_UNIFIED_DESIGN.md        # immutable upstream SoT
│   │   ├── AI_BUSINESS_AGENT_SUITE.md        # immutable upstream SoT
│   │   └── APP_DESIGN_BESTPRACTICE.md        # project ごとの技術ブループリント（技術スタックと構成の規範）
│   ├── .tracking/                            # 追跡ドキュメント（runtime。.gitignore 対象）
│   ├── .artifacts/                           # step envelope（runtime。.gitignore 対象）
│   └── skills/
│       ├── agentic-workflow-foundation/      # ── キット本体（What）──
│       │   ├── SKILL.md
│       │   ├── manifest.yaml                 # seed manifest
│       │   ├── templates/
│       │   │   ├── AGENTS.md.template
│       │   │   ├── CLAUDE.md.template
│       │   │   ├── coderabbit.yaml.template
│       │   │   ├── hooks.json.template
│       │   │   ├── gitignore.block.template
│       │   │   ├── cursorignore.block.template
│       │   │   ├── rules/                    # 00-init 〜 02-agent-conduct
│       │   │   ├── hooks/                    # guard-git-write, session-byte-count,
│       │   │   │                             # session-*, budget-*, progress-emitter,
│       │   │   │                             # progress-append, compact-observer,
│       │   │   │                             # response-tracker
│       │   │   ├── docs/                     # AGENT_RUNBOOK, QUALITY_GATE, tech-stack,
│       │   │   │                             # CONTEXT_BUDGET, references/, DECISIONS, GOTCHAS,
│       │   │   │                             # spec, spec/README, architecture, api,
│       │   │   │                             # data-models, coding-standards, workflows,
│       │   │   │                             # agent-tasks/**
│       │   │   ├── skills/                   # session-planning, session-handover,
│       │   │   │                             # campaign-cleanup, domain-docs,
│       │   │   │                             # agent-code-review,
│       │   │   │                             # agent-github-pr, agent-github-issue,
│       │   │   │                             # workflow-orchestrator, requirement-analysis,
│       │   │   │                             # maintenance-*-workflow, cross-repository-
│       │   │   │                             # knowledge-link, deep-thinking
│       │   │   └── bin/                      # quality-gate, foundation-gate, project-setup,
│       │   │                                 # provider auth helpers, github-*-safe,
│       │   │                                 # cross-repo-sync-safe
│       │   ├── references/
│       │   │   ├── source-mapping.md
│       │   │   └── design-conformance.md
│       │   ├── personal-skills/              # ── ホスト個人スキルへ配置する正本（対象アプリへはミラーしない）──
│       │   │   └── agentic-workflow-update/  #    子ディレクトリ名が ~/.cursor/skills/<名前>/ になる
│       │   │       ├── README.md             # 更新責務（手管理）
│       │   │       ├── SKILL.md
│       │   │       ├── scripts/
│       │   │       │   ├── kit_update.py
│       │   │       │   └── host_install.py
│       │   │       └── bin/kit-source-fetch-safe
│       │   └── scripts/
│       │       ├── run_resolved_engine.py
│       │       ├── apply_kit_init.py
│       │       ├── resolve_quality_gate.py
│       │       ├── resolve_coderabbit.py
│       │       ├── resolve_domain_docs.py
│       │       ├── domain_docs_apply.py
│       │       ├── domain_docs_gate.py
│       │       ├── tech_contract.py
│       │       ├── contract_projection.py
│       │       ├── provision_runtime.py
│       │       ├── runtime_plan.py
│       │       ├── validate_deep_thinking.py
│       │       ├── validate_requirement_analysis.py
│       │       ├── run_all_foundation_tests.py
│       │       ├── yaml_emitter.py
│       │       ├── _contract_markers.py
│       │       └── test_*.py
│       ├── agentic-workflow-engine/          # ── キット本体（How）──
│       │   ├── SKILL.md
│       │   └── scripts/
│       │       ├── genlib.py
│       │       ├── generate.py
│       │       └── audit.py
│       │
│       └── （生成スキル）                     # session-planning, session-handover,
│                                              # campaign-cleanup, domain-docs,
│                                              # workflow-orchestrator,
│                                              # requirement-analysis, maintenance-*-workflow,
│                                              # agent-code-review, agent-github-pr,
│                                              # agent-github-issue, cross-repository-
│                                              # knowledge-link, deep-thinking
│
└── .cursor/                                  # Cursor 固有層: Cursor のイベント・設定形式に依存するもの
    ├── hooks/                                # 生成 Hook スクリプト
    ├── hooks.json
    ├── rules/                                # 生成 Cursor Rules
    ├── cli.json
    ├── .session/                             # Hook の state（runtime）。AI のサンドボックスからは読めない
    └── plans/                                # Cursor の plan ファイル
```

## 主要スキル

| スキル | 役割 |
| --- | --- |
| [`agentic-workflow-foundation`](.agents/skills/agentic-workflow-foundation/SKILL.md) | 基盤の設定スキル。root `manifest.yaml` の生成、tech stack 事実取り込み、`tech_contract` の承認・投影、明示承認付き Provisioning、一時 resolved skill-dir 作成、生成・監査を担う（Domain 層本文の充填は担わない） |
| [`agentic-workflow-engine`](.agents/skills/agentic-workflow-engine/SKILL.md) | 生成・監査エンジン。設定スキルから渡された `manifest.yaml + templates/` を決定論的に変換する |
| [`agentic-workflow-update`](.agents/skills/agentic-workflow-foundation/personal-skills/agentic-workflow-update/SKILL.md) | 固定 public URL から kit を取得し、対象アプリの overlay で候補生成・差分承認・安全同期を行う更新専用スキル（ホスト個人スキルとして配置。正本は foundation 配下の `personal-skills/`）。更新責務は [README](.agents/skills/agentic-workflow-foundation/personal-skills/agentic-workflow-update/README.md) |

生成先プロジェクトで利用可能になるスキル（本リポジトリでは dogfooding 済み）:

| スキル | 役割 |
| --- | --- |
| [`session-planning`](.agents/skills/session-planning/SKILL.md) | 追跡ドキュメント（`.agents/.tracking/tracker-{campaign_id}.md`）の作成・更新 |
| [`session-handover`](.agents/skills/session-handover/SKILL.md) | セッション開始/終了、handoff、検証・artifact・archive・review-start ゲート |
| [`campaign-cleanup`](.agents/skills/campaign-cleanup/SKILL.md) | 現在の campaign を保護し、他 campaign の allowlist 内 runtime を削除する |
| [`domain-docs`](.agents/skills/domain-docs/SKILL.md) | 単独で起動する。PO が選んだ Design Doc から Domain 層本文を、既存 docs とマージして起案し、`tmp/domain-docs-result.yaml` だけを書く |
| [`workflow-orchestrator`](.agents/skills/workflow-orchestrator/SKILL.md) | 6 段階標準タスク実行ワークフロー（①〜⑥）の制御 |
| [`requirement-analysis`](.agents/skills/requirement-analysis/SKILL.md) | Step ①の要求正規化、3段階ガード、分析深度判定 |
| [`maintenance-docs-workflow`](.agents/skills/maintenance-docs-workflow/SKILL.md) | 起票キューから Domain 層 docs を反映する独立パイプライン |
| [`maintenance-gotchas-workflow`](.agents/skills/maintenance-gotchas-workflow/SKILL.md) | GOTCHAS の再発防止策を Meta 層へ反映する独立パイプライン |
| [`agent-code-review`](.agents/skills/agent-code-review/SKILL.md) | PR レビューコメントの検証・返答 |
| [`agent-github-pr`](.agents/skills/agent-github-pr/SKILL.md) | 選択 provider + HTTPS wrapper 経由の push / PR 作成 |
| [`agent-github-issue`](.agents/skills/agent-github-issue/SKILL.md) | 選択 provider wrapper 経由の Issue 作成・読み取り |
| [`cross-repository-knowledge-link`](.agents/skills/cross-repository-knowledge-link/SKILL.md) | 登録済み関連リポジトリの docs / コード参照 |
| [`deep-thinking`](.agents/skills/deep-thinking/SKILL.md) | A/B 並列分析 + C 統合裁定による多角評価 |

## GitHub credential provider

`init.yaml > github_access.api_credential_provider` は、GitHub API と AI が行う HTTPS Git network operation の単一 SoT です。既定の `github_app` は対象 `owner/repo` の installation を動的解決し、`keychain` は専用 service/account の PAT を完全一致で取得します。両 provider の併用や `git_protocol` selector はありません。

AI の push/fetch/clone/pull は `bin/*-safe` wrapper 経由の HTTPS に限定し、既存 SSH remote は invocation 中だけ上書きして恒久変更しません。ユーザーが端末から直接行う SSH 操作は kit の対象外です。

## seed default（オプション機能）

seed / root `manifest.yaml` では、オプション機能の seed default がすべて `enabled: true` です。無効化は `init.yaml > gen.skills`、または root manifest の直接編集 → 再生成で行います。`init.yaml` で設定できるオプション設定は、`gen.skills`（skill の有効・無効）と `github_pr.mode`（PR 発行手段。下記）だけです。

| 設定キー | seed default | 生成物 |
| --- | --- | --- |
| `code_review.enabled` | `true` | `agent-code-review`、`bin/github-git-fetch-safe`、`bin/github-pr-{reviews,comment,reply}-safe` |
| `github_pr.enabled` | `true` | `agent-github-pr`、`agent-github-pr/pr-prompt.md`（seed）、`bin/github-pr-create-safe` |
| `github_pr.wrapper_mode` | `true` | `agent-github-pr` の PR 発行手段。`true` は wrapper 経由、`false` は `pr-prompt.md` を展開した任意プロンプトを出力。`init.yaml > github_pr.mode` から投影される |
| `github_issue.enabled` | `true` | `agent-github-issue`、`bin/github-issue-{create,read}-safe` |
| `coderabbit.enabled` | `true` | `.coderabbit.yaml` |
| `agent_workflow.enabled` | `true` | `docs/agent-tasks/**`、`workflow-orchestrator`、`requirement-analysis`、各種 gate スクリプト |
| `agent_workflow.maintenance_docs.enabled` | `true` | `maintenance-docs-workflow`、`docs/agent-tasks/maintenance-docs/` |
| `agent_workflow.maintenance_gotchas.enabled` | `true` | `maintenance-gotchas-workflow` |
| `deep_thinking.enabled` | `true` | `deep-thinking`（`config.yaml` + references） |
| `cross_repo_knowledge.enabled` | `true` | `cross-repository-knowledge-link`、`bin/cross-repo-sync-safe` |
| `foundation.enabled` | `true` | `bin/foundation-gate`、`bin/project-setup` |

`bin/_github-auth.sh` と `bin/_github-{app,keychain}-auth.sh` は、`code_review` / `github_pr` / `github_issue` / `cross_repo_knowledge` のいずれかが有効な場合に共通 backend として生成されます。

### PR 発行手段（`github_pr.mode`）

`agent-github-pr` が PR をどう発行するかは、`init.yaml > github_pr.mode` で選びます。スキル自体の有効・無効（`gen.skills.agent-github-pr`）とは別の設定です。

| `mode` | root manifest への投影 | 動作 |
| --- | --- | --- |
| `wrapper`（既定） | `github_pr.wrapper_mode: true` | `bin/github-pr-create-safe` 経由で GitHub PR を作成する（`github_access` の provider を使用） |
| `prompt` | `github_pr.wrapper_mode: false` | GitHub API / push を行わず、`.agents/skills/agent-github-pr/pr-prompt.md` のプレースホルダ（`{base}` `{head}` `{title}` `{body}`）を展開した任意プロンプトを出力する。GitHub App を使えない環境（Devin など）向け |

- `github_pr` を書かない場合、root manifest の `wrapper_mode` には触れません（seed 既定の `true` = wrapper）。
- `pr-prompt.md` は `mode: seed` で、初回生成のみです。ユーザーが任意のプロンプトに編集でき、再生成で上書きされません。audit も必須文字列を要求しません。
- `prompt` モードでも `bin/github-pr-create-safe` と共通 backend は生成されます（`agent-code-review` などが共有するため）。AI は push しないので、ヘッドブランチはユーザーが事前に push します。PR を作成した後は、PR URL をチャットで共有すると、`agent-code-review` や workflow-orchestrator の Step ⑤ に進めます。

> Phase 1.68 は承認済み `tech_contract.runtime_materialization.actions` を扱います。kit の provisioning は品質ゲートの入口（器）を作ることだけで、依存の install・lockfile 更新・ツールチェーンの導入は行いません（雛形モードは廃止しました）。`bin/project-setup --plan` は書込みをせず、描画と所有権の競合を検査して計画を提示します。入口の作成・追記は、その計画を明示承認した後の `--apply` だけが実行します。`Makefile` / `package.json` 等はアプリ所有ファイルであり `outputs[]` / audit の対象外です。

## 生成ワークフロー

Cursor では対象プロジェクトで「Agentic 基盤を生成して」「基盤ファイルを更新して」「techstack を取り込んで再生成して」などと依頼すると、`agentic-workflow-foundation` が次の流れを実行します。

1. **Phase 1**: seed manifest / templates / resolver を変更する必要がある場合だけ更新する
2. **Phase 1.45**: `run_resolved_engine.py bootstrap` で root `manifest.yaml` を作成、または `framework:` ブロックを seed から同期する
3. **Phase 1.5**: `init.yaml` → `apply_kit_init.py` で project / `github_access`（API と AI HTTPS Git の単一 credential provider）/ `github_pr.mode`（PR 発行手段）を確定する
4. **Phase 1.55**: 廃止。`min_context_window_tokens` は警告閾値の撤去後に使い道が無くなったため、入力（`init.yaml > context_budget`）ごと削除した。`framework.budget_thresholds` は seed manifest の固定値
5. **Phase 1.6**: 廃止。技術ブループリントは Phase 2 の `mode: split` の出力（`docs/tech-stack/` と索引 `docs/tech-stack.md`）に置き換えた
6. **Contract lifecycle**: SoT fingerprint 不一致時だけ対話 SKILL が draft を起案し、schema・安全性検証と PO 承認後に root `manifest.yaml > tech_contract` へ pinする
7. **Phase 1.65**: 承認済み `tech_contract.quality_gate` を G-* と package script contract へ投影する
8. **Phase 1.66**: `tech_contract.review.coderabbit` を CodeRabbit 設定へ投影する
9. **Phase 1.67**: `tech_contract.domain_docs.resolved` を Domain 層ドキュメント入力へ投影する
10. **Phase 1.68**: `project-setup --plan` で計画を検査・提示し、必要な書込みは明示承認付き `project-setup --apply` で行い、`project-setup --preflight` で承認済み契約の declarative preflight と実リポジトリの整合を確認する（旧 Phase 1.7 はここへ統合した）
11. **Phase 2**: 一時 resolved skill-dir から基盤ファイル群を生成する
12. **Phase 3**: 冪等性、required sections、deep-thinking / requirement-analysis の静的契約、`agent_workflow` 有効時の Worker Contract を監査する
13. **Phase 4**: 確定値、生成物、ゲート結果を報告する（Domain 層本文は未充填で、`domain-docs` を単独で起動して埋める旨を案内する）

## 適用済みアプリへの kit 更新

初回導入と継続更新は別の操作です。更新専用スキルの正本
`.agents/skills/agentic-workflow-foundation/personal-skills/agentic-workflow-update/` は
`~/.cursor/skills/agentic-workflow-update/` へ原子的に配置されます。`personal-skills/` 直下の
子ディレクトリ名が、そのまま `~/.cursor/skills/<名前>/` になります。`personal-skills/` は
foundation の内側にありますが、対象アプリへは同期しません（kit 本体のミラーから外れます）。

この正本の移設前の updater（`.agents/skills/agentic-workflow-update/` を読む版）と、共通層を `.cursor/` から
`.agents/` へ移す前の updater（`.cursor/skills/` と `.cursor/docs/` を読む版）は、移設後の clone に対して
`plan` が通りません（`KU-HOST-001` / `KU-KITBODY-001`）。移設後の最初の一度は、次の初回 bootstrap で host updater を更新してください。

初回利用時は、clone に root manifest がある場合は throwaway work root へ生成し、
host updater だけを更新します。公開 clone のように root manifest がない場合は
updater-only fallback となり、生成や対象アプリへの書込みは行いません。

```bash
python3 /tmp/agentic-workflow-foundation-kit/.agents/skills/agentic-workflow-foundation/scripts/run_resolved_engine.py generate \
  --seed-manifest /tmp/agentic-workflow-foundation-kit/.agents/skills/agentic-workflow-foundation/manifest.yaml \
  --root-manifest /tmp/agentic-workflow-foundation-kit/manifest.yaml \
  --work-root /tmp/kit-updater-bootstrap \
  --update-skill-home ~/.cursor/skills
```

更新は対象アプリの root で次の dry-run から始めます。

```bash
python3 ~/.cursor/skills/agentic-workflow-update/scripts/kit_update.py plan \
  --plan-file /tmp/kit-update-plan.json
```

更新元は固定 public URL
`https://github.com/mapserver2007/agentic-workflow-foundation-kit.git` です。
`bin/kit-source-fetch-safe` 経由の無認証 HTTPS で取得します。固定パス
`/tmp/agentic-workflow-foundation-kit` は、上の初回 bootstrap 専用です。
`plan` は plan ごとの権限限定一時 root 配下の `kit/` へ clone します。対象アプリの
`init.yaml`、credential provider、並置 kit は参照しません。

dry-run は clone の seed / templates / engine と対象アプリの root `manifest.yaml` を
一時 overlay に渡し、plan ごとの権限限定一時ディレクトリで
generate → check → audit → profile quality gate を実行します。audit 後段の静的
validator も同じ一時 work root を検査します。`--root-manifest` は対象アプリの
`manifest.yaml` 自身か、同一 sha256 のコピーだけを受け付けます。内容が違う外部ファイルは
fetch 前に拒否し、アプリの `manifest.yaml` は上書きしません。

対象アプリ直下に `manifest.yaml` が無く、`--root-manifest` も未指定のときは、上の生成・検証を行わず、
plan が `scope: kit_body_only` になります。この plan は
**kit 本体のミラー同期とホスト個人スキルの配置だけ**を行い、render / marker、`mode: split` の出力、
lock、適用後の `check` と quality gate は対象外です。plan の `warnings` に警告が出ますが plan は止まらないため、
承認の前に内容を確認してください。生成成果物も更新するときは `manifest.yaml` を置いて `plan` をやり直します。
manifest があるアプリの挙動は変わりません（`scope: full`）。対象が Git リポジトリであることは、
manifest の有無に関わらず必須です。旧 host updater は manifest が無いと停止するため、
最初の一度は上の初回 bootstrap で updater を更新してください。

候補と digest を確認し、承認した計画だけを適用します。

```bash
python3 ~/.cursor/skills/agentic-workflow-update/scripts/kit_update.py apply \
  --plan-file /tmp/kit-update-plan.json \
  --approve-plan <plan_digest>
```

同期対象は次の3つと lock です。

- **kit 本体**（foundation / engine / upstream design docs 2 本）:
  kit の clone と対象アプリを直接比較してミラーします。clone に無いファイルは削除対象です。
  updater（`agentic-workflow-update`）自身は同期しません。
- **アプリ overlay から再生成された render / marker 成果物**: 従来どおり lock と比較します。
- **`mode: split` の出力**（`docs/tech-stack.md` と `docs/tech-stack/`）: 対象アプリのブループリントから
  生成した結果と比較します。kit の clone とは比較しません。

`init.yaml`、root `manifest.yaml`、技術スタック設計書、`docs/spec/**`、ADR / GOTCHAS、reports、
seed、アプリコードは保護されます。orphan / rename、kit 本体と split の削除候補は、
plan の `retirement` が指定されたときだけ、計画全体の承認後に解消します。kit 本体と split の
削除は `delete` のときだけ実行し、`keep` は使えません（ミラーが収束しないため）。
`mode: split` の索引（`docs/tech-stack.md`）は orphan にしません。以前の kit では同じパスが
`render` で、旧 lock に残っていても、所有が render から split へ移っただけだからです。

廃止した kit 同梱スキル `technology-stack-unified-design` は、同期対象から外れました。updater は
廃止したルートを知らないため、配置済みの対象アプリの `.agents/skills/technology-stack-unified-design/`（旧配置では
`.cursor/skills/technology-stack-unified-design/`）を削除候補にせず、そのまま残します。不要なら対象アプリで手動で削除してください。旧 host updater は
このルートを clone に求めて `KU-KITBODY-001` で停止するため、更新前に host updater の bootstrap
（updater の SKILL.md「初回利用時の host updater bootstrap」）が必要です。

`scope: full` の適用後は、対象アプリ内の foundation で `run_resolved_engine.py check` を実行し、再生成差分が
ゼロであることを確認します（`generate` は実行しません）。`scope: kit_body_only` では実行しません。
未指定、allowlist外の差分、
preimage 不一致、生成・監査・`check`・quality gate の失敗は自動解決せず、適用を停止します。
`scope: full` では、ファイル適用、`check`、quality gate、host 配置は一つのトランザクションです
（`kit_body_only` はファイル適用と host 配置だけ）。いずれかが例外で
失敗した場合は、同期済みファイルと host 個人スキルを適用前へ戻します（`check` は host 配置より
前に走るため、`check` が失敗しても host は未変更です）。ただし、host 配置の後に行う updater 旧ツリー
（退避）の削除が `OSError` で失敗した場合は、`scope` を問わず復元せず、更新済みのアプリと host 個人スキルを
保持したまま `KU-HOST-001`（更新は適用済みであることを示すメッセージ）で停止します。この場合は、アプリは
`git status` / `git diff` で kit 本体の更新が適用済みであることを、host は
`~/.cursor/skills/agentic-workflow-update/SKILL.md`（`AGENTIC_WORKFLOW_UPDATE_HOME` を指定した場合はその配下）が
新しい版であることを確認し、残った退避 `.agentic-workflow-update.previous.<pid>` は新しい版を確認してから
手動で削除します。プロセスが強制終了された場合は復元されず、
同期済みファイルや host 個人スキルに混在状態が残ります。次回の apply は preimage 不一致で停止します。
自動 commit / push は行いません。

### 旧配置（`.cursor/{skills,docs}`）からの移行

共通層を `.cursor/` から `.agents/` へ移した版へ更新するとき、updater は旧配置の残りを次のとおり扱います
（plan の `legacy_moves` / `legacy_removed`、change の `kind: legacy`）。

- **利用者が管理するファイルは新配置へ移します。** seed の出力（各スキルの `config.yaml` / `config.json`、
  `pr-prompt.md` など）と、旧 `.cursor/docs/` 直下の技術ブループリントです。移動先が既に存在するときは
  上書きせず、旧ファイルを残して `KU-LEGACY-001` の警告を出します。
- **旧配置に残る kit 本体のミラー**（`.cursor/skills/agentic-workflow-foundation`、`agentic-workflow-engine`、
  上流設計書 2 本）は、新配置のミラーと二重に読み込まれるため、削除対象です。`retirement=delete` のときだけ
  削除し、`keep` は使えません。
- **旧 `generated` 成果物**（render / marker）は、従来どおり lock の orphan として `retirement` で解消します。
- 上記のどれにも当たらない旧配置の残り（利用者が自作したスキルなど）と、旧 `.cursor/.tracking/` と
  `.cursor/.artifacts/` の runtime は触らず、`KU-LEGACY-001` の警告で知らせます。進行中の campaign が
  あれば `.agents/.tracking/` と `.agents/.artifacts/` へ手動で移してください。
- `.cursor/hooks/`、`.cursor/hooks.json`、`.cursor/rules/`、`.cursor/.session/` は Cursor 固有層として
  `.cursor/` に残り、移行の対象外です。
- `kit_body_only` の plan は manifest が無く seed の所有が分からないため、旧 kit 本体のミラーの削除だけを行い、
  利用者ファイルの移動は行いません。

更新時の検査 ID は `KU-OVERLAY-001`（アプリ overlay）、`KU-SCOPE-001`
（所有範囲）、`KU-KITBODY-001`（kit 本体の同期範囲）、`KU-PREIMAGE-001`（承認後変更）、
`KU-ORPHAN-001`（削除・rename・orphan）、`KU-DENY-001`（seed / denylist 保護）、
`KU-LOCK-001`（lock 構造）、`KU-HOST-001`（ホスト個人スキル配置）、
`KU-LEGACY-001`（旧配置の移行と残存）です。

## 手動実行

通常は Cursor Skill 経由で実行します。手動で確認する場合は、foundation 専用ラッパーを入口にします。

```bash
# root manifest.yaml を seed から作成 / framework ブロックを同期
python3 .agents/skills/agentic-workflow-foundation/scripts/run_resolved_engine.py bootstrap

# init.yaml → root manifest.yaml の project.* を適用（旧版の project.context_budget は除去）
python3 .agents/skills/agentic-workflow-foundation/scripts/apply_kit_init.py

# 承認済み tech_contract から quality gate / package script contract を投影
python3 .agents/skills/agentic-workflow-foundation/scripts/resolve_quality_gate.py

# CodeRabbit 設定を承認済み tech_contract から投影
python3 .agents/skills/agentic-workflow-foundation/scripts/resolve_coderabbit.py

# Domain 層ドキュメント入力を承認済み tech_contract から投影
python3 .agents/skills/agentic-workflow-foundation/scripts/resolve_domain_docs.py

# Domain 層本文の充填は生成プロセスの外。domain-docs スキルを単独で起動し、PO が選んだ Design Doc で実行する
# （手順の正本は生成された .agents/skills/domain-docs/SKILL.md）
python3 .agents/skills/agentic-workflow-foundation/scripts/domain_docs_apply.py state --design-doc designs/docs/<選んだファイル>.md
python3 .agents/skills/agentic-workflow-foundation/scripts/domain_docs_apply.py apply --check   # action が update のときは --refresh も付ける

# runtime / dependency 変更計画の提示（描画と所有権の競合も検査）と明示承認後の適用
bin/project-setup --plan
bin/project-setup --apply --plan-file <plan.json> --approve-plan <plan_digest>

# 承認済み契約の preflight と実リポジトリの整合確認
bin/project-setup --preflight

# 生成
python3 .agents/skills/agentic-workflow-foundation/scripts/run_resolved_engine.py generate

# 冪等性ドライラン（foundation-gate 経由）
bin/foundation-gate check

# 監査（foundation-gate 経由）
bin/foundation-gate audit

# kit 全自己検証（audit + foundation script tests）
bin/foundation-gate self

# 下流プロジェクトの検証（build → lint → test）
bin/quality-gate verify
```

`agentic-workflow-engine/scripts/generate.py` と `audit.py` を直接呼ぶのは、エンジン単体の検証時だけです。通常の foundation 生成では `run_resolved_engine.py` が upstream metadata と root manifest overlay を解決してから engine を呼びます。`bin/quality-gate` はアプリ品質の公開入口（gen/build/lint/test/verify）、`bin/foundation-gate` は基盤保守の公開入口（generate/audit/check/scripts/self）です。

## 生成物

現行 seed manifest の `outputs[]` は次を管理します。

| 種別 | ファイル |
| --- | --- |
| Context | `AGENTS.md`、`CLAUDE.md` |
| Cursor Rules | `.cursor/rules/00-init.mdc`、`01-critical-constraints.mdc`、`02-agent-conduct.mdc` |
| Hooks | `.cursor/hooks/guard-git-write.sh`、`session-byte-count.sh`、`session-bootstrap.sh`、`session-budget-tracker.sh`、`session-shell-tracker.sh`、`session-response-tracker.sh`、`session-progress-emitter.sh`、`session-progress-append.sh`、`session-compact-observer.sh`、`session-budget-evaluator.sh`、`.cursor/hooks/README.md`、`.cursor/hooks.json` |
| Docs (Meta) | `docs/AGENT_RUNBOOK.md`、`docs/QUALITY_GATE.md`、`docs/CONTEXT_BUDGET.md`、`docs/references/context-budget-internals.md`、`docs/DECISIONS.md`、`docs/GOTCHAS.md` |
| Docs (Domain) | `docs/tech-stack.md`、`docs/spec.md`、`docs/spec/README.md`、`docs/architecture.md`、`docs/api.md`、`docs/data-models.md`、`docs/coding-standards.md`、`docs/workflows.md` |
| Domain Docs Skill | `.agents/skills/domain-docs/SKILL.md` |
| Session Skills | `.agents/skills/session-planning/SKILL.md`、`.agents/skills/campaign-cleanup/**`、`.agents/skills/session-handover/SKILL.md`、`.agents/skills/session-handover/scripts/verification-gate.sh`、`.agents/skills/session-handover/scripts/session-start-gate.sh`、`.agents/skills/session-handover/scripts/plan-gate.sh` |
| Public Wrappers | `bin/quality-gate`、`bin/foundation-gate`、`bin/project-setup` |
| Shared GitHub Auth | `bin/_github-auth.sh`、`bin/_github-{app,keychain}-auth.sh` |
| Optional Review | `.agents/skills/agent-code-review/**`、`bin/github-git-fetch-safe`、`bin/github-pr-{reviews,comment,reply}-safe`、`.coderabbit.yaml`、`docs/agent-tasks/reviews/.gitkeep` |
| Optional GitHub PR | `.agents/skills/agent-github-pr/**`、`bin/github-pr-create-safe` |
| Optional GitHub Issue | `.agents/skills/agent-github-issue/**`、`bin/github-issue-{create,read}-safe` |
| Optional Agent Workflow | `docs/agent-tasks/agent-workflow/**`、`docs/agent-tasks/README.md`、`docs/agent-tasks/{reports,maintenance-docs}/`、`.agents/skills/workflow-orchestrator/**`、`.agents/skills/requirement-analysis/**`、任意の `.agents/skills/maintenance-{docs,gotchas}-workflow/**`、`.agents/skills/session-handover/scripts/` の `workflow-gate.sh`、`review-start-gate.sh`、`archive-gate.sh`、`gate-report.py`、`domain_doc_scope.py`、`acceptance_criteria.py`、`gate-domain-write-scope.py`、`gate-test.py`、`gate-adr.py`、`gate-artifact.py`、`gate-redispatch.py`、`gate-maintenance-docs.py` |
| Optional Deep Thinking | `.agents/skills/deep-thinking/SKILL.md`、`.agents/skills/deep-thinking/config.yaml`、`.agents/skills/deep-thinking/README.md`、`.agents/skills/deep-thinking/references/**` |
| Optional Cross-Repo | `.agents/skills/cross-repository-knowledge-link/**`、`bin/cross-repo-sync-safe` |
| Ignore Blocks | `.gitignore`、`.cursorignore` |

出力条件:

- `bin/quality-gate` — 常時生成
- `bin/foundation-gate` と `bin/project-setup` — `foundation.enabled: true` の場合のみ
- `.agents/skills/domain-docs/SKILL.md` と `.agents/skills/campaign-cleanup/**` — 常時生成
- `bin/_github-auth.sh` と `bin/_github-{app,keychain}-auth.sh` — `code_review.enabled` / `github_pr.enabled` / `github_issue.enabled` / `cross_repo_knowledge.enabled` のいずれかが `true` の場合
- `.agents/skills/agent-code-review/**`、`bin/github-git-fetch-safe`、`bin/github-pr-{reviews,comment,reply}-safe` — `code_review.enabled: true` の場合のみ
- `docs/agent-tasks/reviews/.gitkeep` — `code_review.enabled: true` の場合のみ
- `.agents/skills/agent-github-pr/**` と `bin/github-pr-create-safe` — `github_pr.enabled: true` の場合のみ
- `.agents/skills/agent-github-issue/**` と `bin/github-issue-{create,read}-safe` — `github_issue.enabled: true` の場合のみ
- `.coderabbit.yaml` — `coderabbit.enabled: true` の場合のみ
- `docs/agent-tasks/agent-workflow/**`、`docs/agent-tasks/reports/`、`.agents/skills/workflow-orchestrator/**`、`.agents/skills/session-handover/scripts/` の `workflow-gate.sh`、`review-start-gate.sh`、`archive-gate.sh`、`gate-report.py`、`domain_doc_scope.py`、`acceptance_criteria.py`、`gate-domain-write-scope.py`、`gate-test.py`、`gate-adr.py`、`gate-artifact.py`、`gate-redispatch.py`、`gate-maintenance-docs.py` — `agent_workflow.enabled: true` の場合のみ
- `.agents/skills/requirement-analysis/**` — `agent_workflow.enabled: true` の場合
- `.agents/skills/maintenance-docs-workflow/**` — `agent_workflow.maintenance_docs.enabled: true` の場合のみ
- `.agents/skills/maintenance-gotchas-workflow/**` — `agent_workflow.maintenance_gotchas.enabled: true` の場合のみ
- `.agents/skills/deep-thinking/**` — `deep_thinking.enabled: true` の場合のみ
- `.agents/skills/cross-repository-knowledge-link/**` と `bin/cross-repo-sync-safe` — `cross_repo_knowledge.enabled: true` の場合のみ

Domain 層ドキュメント（`docs/spec.md` 等）は `seed` モードで初回のみ生成し、以降は PO が内容を充実させます。本文は `domain-docs` を単独で起動して埋めます。fill は器のままの節だけを埋め、update（別の Design Doc の選択、Design Doc の変更など）は承認を得て既存本文とマージします。スキル設定の `config.yaml` / `config.json` も `seed` です。

## 5層モデル

このキットは AI エージェント運用を 5 層で整理します。

| Layer | 役割 | 本キットでの表現 |
| --- | --- | --- |
| 1. Context | 目的・判断基準・運用入口 | `AGENTS.md`、`CLAUDE.md`、`docs/*` |
| 2. Constraints | 常時適用される制約 | `.cursor/rules/*.mdc` |
| 3. Capabilities | 必要時に呼び出す専門手順 | `session-*`、`campaign-cleanup`、`domain-docs`、`workflow-orchestrator`、`requirement-analysis`、`maintenance-*-workflow`、GitHub 連携、`cross-repository-knowledge-link`、`deep-thinking` |
| 4. Automation | ツール実行前後・セッション境界の自動処理 | `.cursor/hooks/*`、`.cursor/hooks.json` |
| 5. Delegation | 子エージェントへの委譲 | 本キットでは生成しない。Cursor 組み込み Subagent を利用する |

Meta 層 / Domain 層はドキュメント命名上の 2 層モデルです。Layer 1〜5 は運用アーキテクチャ上の分類で、別軸として扱います。

## 設計原則

### 生成物を直接編集しない

`AGENTS.md`、Rules、Hooks、生成 docs、生成スキル、`bin/` wrapper は出力です。`render` の変更は upstream docs、seed `manifest.yaml`、`templates/`、resolver scripts、または root `manifest.yaml` の project 値を更新して再生成します。直接編集は `audit` が drift として検出します。`seed` の Domain 層ドキュメント、ADR / GOTCHAS、スキル設定は初回生成後の編集が正規経路です。

### root manifest の責務を分ける

root `manifest.yaml` は対象プロジェクトの正式 project manifest です。ただし `framework:` ブロックの SoT は seed manifest で、root 側は同期された複製です。`framework.budget_thresholds` は seed manifest の固定値が単一 SoT で、生成時の再導出はありません。`outputs` / `quality_gate_contract` は root に保持せず seed / 承認済み `tech_contract` から一時展開します。`tech_contract` は手編集せず、対話 SKILL の draft → validate → PO 承認 → apply で pin します。

### upstream docs は immutable input

`AI_AGENT_UNIFIED_DESIGN.md` と `AI_BUSINESS_AGENT_SUITE.md` は読み取り専用の upstream SoT です。`run_resolved_engine.py` が存在有無と fingerprint を resolved manifest に反映しますが、スキル実行で書き換えません。

### tech stack は project input

技術ブループリント（技術スタックと構成のベストプラクティス）はプロジェクトごとに選ぶ技術入力です。ファイル名は `init.yaml > tech_stack_design.filename` で必須指定し、配置は `.agents/docs/` 固定です。engine の `mode: split` が、ブループリントを見出し単位で機械的に分割した逐語ファイル群 `docs/tech-stack/` と、その索引 `docs/tech-stack.md` として出力します。orchestrator は、索引の「タスク別の必読節」から該当のファイルを読んで、ディレクトリ構成・コードの配置・命名に従います。プロジェクト固有の値（プレースホルダの具体値、名前決定表）は `docs/architecture.md` の「技術ブループリントの適用」に書きます。G-* / runtime / CodeRabbit / Domain docs / Provisioning は、設計書から対話 SKILL が起案し承認後に pin した `tech_contract` だけを入力にします。

### Context Budget は Hook で観測する

生成される Hooks は、危険な Git 操作のガードと長時間セッションの引き継ぎ促進を担います。`session-byte-count.sh` は各観測 Hook が source する UTF-8 byte-count の共通ライブラリで、`hooks.json` には登録しません。`session-progress-emitter.sh` が会話ログを `progress.jsonl` へ書き、`session-progress-append.sh` は `review-start-gate.sh` の内部から `kind=review_start` を追記します。`prompt_count`、`shell_bytes`、compact イベントを proxy 指標として Yellow / Red を判定し、必要に応じて handoff manifest（`.cursor/.session/handoff-{session_id}.md`）を使った新規チャット移行を促します。技術詳細は `docs/CONTEXT_BUDGET.md` と `.cursor/hooks/README.md` を参照。

## 前提条件

- Python 3.9 以上（生成・監査エンジンは標準ライブラリのみ）
- 言語固有のツール（toolchain）は kit 共通の前提に含めない。承認済み契約が必要とするツールは、契約の preflight と `bin/project-setup` が案内する
- PyYAML（`application` profile で生成される `bin/quality-gate` が実行時設定 `quality-gate.yaml` を読むために必須。`agent_workflow.enabled: true` の step artifact ゲートでも使う。生成・監査エンジン自体は不要）
- `git`
- `jq`（Hook 実行時を推奨。未インストール時は fail-open）
- `gh`（GitHub 連携スキル使用時を推奨）
- `.agents/docs/` 配下の技術ブループリント（ファイル名は `init.yaml > tech_stack_design.filename` で指定）
- Optional: CodeRabbit / GitHub review 運用を使う場合は、対象プロジェクト側の GitHub / CodeRabbit 設定

macOS では `./install.sh` / `./install.sh --check` で CLI 依存を一括導入・確認できます。

外部サービス・Cursor 設定を含む詳細なセットアップ手順は **[setup.md](setup.md)** を参照。

## このリポジトリと生成先

本リポジトリはジェネレータ・ツールキット本体です。対象プロジェクトにこのキットの `.agents/skills/agentic-workflow-foundation` と `.agents/skills/agentic-workflow-engine` を配置し、Cursor から `agentic-workflow-foundation` を起動すると、対象プロジェクトのルートに基盤ファイル群が生成されます。

本リポジトリ自身も dogfooding 対象のため、ルート直下に `manifest.yaml` と生成物が存在します。キット開発時は seed manifest / templates を変更し、再生成 + audit で整合を保ちます。

詳細な運用手順は [`agentic-workflow-foundation/SKILL.md`](.agents/skills/agentic-workflow-foundation/SKILL.md)、エンジン仕様は [`agentic-workflow-engine/SKILL.md`](.agents/skills/agentic-workflow-engine/SKILL.md) を参照してください。

## ライセンス

[Apache License 2.0](LICENSE)
