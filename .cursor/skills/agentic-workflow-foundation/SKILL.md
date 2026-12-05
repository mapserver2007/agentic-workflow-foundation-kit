---
name: agentic-workflow-foundation
description: >-
  統一設計書を immutable upstream SoT として読み、スキル内 seed
  manifest + templates + root manifest から一時 resolved skill-dir を
  stateless に作成して Python generator に渡し、
  Agentic Workflow 基盤ファイル群（AGENTS.md / CLAUDE.md /
  .cursor/rules/*.mdc / .cursor/hooks/* / .cursor/hooks.json /
  docs/AGENT_RUNBOOK.md / DECISIONS.md / GOTCHAS.md / QUALITY_GATE.md /
  CONTEXT_BUDGET.md / docs/tech-stack.md / session-planning /
  session-handover / campaign-cleanup / .gitignore / .cursorignore）を
  冪等・再現的に生成/メンテナンスする。「Agentic 基盤を生成して」
  「基盤ファイルを作って/更新して」「techstack を取り込んで再生成して」
  「session 系スキルも含めて整備して」「agentic-workflow-foundation スキル」
  等を検知したときに使う。
  Generate / maintain the agentic workflow foundation files deterministically
  from immutable unified design inputs, a skill-bundled seed manifest +
  templates, and a stateless resolved skill-dir.
  Do NOT use for: Design Doc（基本設計書）自体の作成・テンプレート書き出し、
  手編集した Domain 層 docs 節の更新、Design Doc から Domain 層 docs の本文を埋める作業
  （domain-docs スキルを単独で起動する）。Domain 層 docs の器の生成は対象。
disable-model-invocation: true
---

# agentic-workflow-foundation

Agentic Workflow 基盤ファイル群を、**immutable upstream SoT（統一設計書） + スキル内 seed `manifest.yaml` / `templates/` + root `manifest.yaml`** から、毎回一時 resolved skill-dir を作って冪等・再現的に生成/メンテナンスするスキル。

> `AI_AGENT_UNIFIED_DESIGN.md` / `AI_BUSINESS_AGENT_SUITE.md` は immutable upstream SoT として読み取り、`run_resolved_engine.py` が一時 resolved skill-dir の `manifest.yaml` へ決定論的に展開する。スキル内 seed `manifest.yaml` / `templates/` は schema / default / fallback であり、実行結果によって永続更新しない。
>
> 技術ブループリントは per-project 入力として `init.yaml > tech_stack_design.filename` で必須指定する（配置は `.cursor/docs/` 固定）。engine の `mode: split` が、ブループリントを見出し単位で機械的に分割した逐語ファイル群 `docs/tech-stack/` と、その索引 `docs/tech-stack.md` として出力する（取り込み用の中間データ `tech_stack` は持たない）。**G-* / runtime / review / domain docs / provisioning の consumer 入力は承認済み `tech_contract` のみ**（tech 名カテゴリ推論・legacy live compose・AI path hash は使用しない）。
>
> リポジトリ直下 `manifest.yaml` は本スキル実行の生成物であり、生成ファイルの評価は PO が別途行う。tech 依存値は承認済み `tech_contract` を派生 SoT とし、対話 SKILL が作成した draft を `tech_contract.py validate/apply` で pin した後だけ consumer が利用する。承認は既定で `AskQuestion`。`init.yaml > tech_contract.auto_approve: true`（→ `project.tech_contract_auto_approve`）のときだけ validate PASS 後に契約 pin の AskQuestion を省略する。Provisioning は別ポリシー `init.yaml > provisioning.auto_approve`（→ `project.provisioning_auto_approve`）で Phase 1.68 の AskQuestion 省略を制御する。

## アーキテクチャ（stateless 決定論型）

```text
immutable upstream SoT(.cursor/docs/AI_AGENT_UNIFIED_DESIGN.md / AI_BUSINESS_AGENT_SUITE.md)
       │
seed schema/default(.cursor/skills/agentic-workflow-foundation/manifest.yaml + templates)
       │
       ├─ Phase 1.5: init.yaml → apply_kit_init.py → root manifest.yaml の project.*
       ├─ Phase 1.55: min_context_window_tokens → budget_thresholds 算出
       │
       ├─ Phase 1.6: tech_contract status → (未承認/stale なら) draft-skeleton → 記入 → validate/apply で pin
       ├─ Phase 1.65–1.67: 承認済み tech_contract → quality_gate / coderabbit / domain_docs 投影
       ├─ Phase 1.68: materialize_runtime --check → provision_runtime --plan/--apply
       │
      └─ run_resolved_engine.py（unified design + root manifest overlay）
             │
             ├─ 一時 resolved skill-dir（実行後破棄 / 永続状態なし）
             │
             └─ 100%決定論 engine ──▶ 出力ファイル群
                                      │
                                      └─ audit.py / conformance gate

（生成の後に、Domain 層本文は domain-docs スキルを単独で起動して埋める。上図の生成プロセスには含めない）
```

- **統一設計書は immutable upstream SoT**。実行時に読み取り、fingerprint と構造化要件を一時 resolved manifest へ展開する。読み取り専用であり、スキル実行で書き換えない。
- **スキル内 `manifest.yaml` は root manifest 生成前の汎用 seed / schema / default**。統一設計書から一意に抽出できない既定値を保持するが、実行結果によって永続更新しない。
- **リポジトリ直下 `manifest.yaml` は本スキル実行で生成される正式 project manifest**。`project.*` / `framework.accd_axes` / `session.verification.*` / `code_review` / `github_pr` / `github_issue` / `coderabbit` は生成後の root manifest で PO が評価する。
- **技術ブループリントは per-project パラメータ**。配布時点の seed manifest には具体スタックを焼き込まない。`project.tech_stack_design_filename`（`init.yaml` で必須指定）が `.cursor/docs/{filename}` の正本を指す。正本は、`mode: split` で `docs/tech-stack/` と索引 `docs/tech-stack.md` へ出力される（技術・版の表を `manifest.yaml` へ取り込む処理はない。版の正本はプロジェクトの宣言ファイルである）。SoT 更新時は対話 SKILL が `tmp/tech-stack-contract-draft.yaml` を起案し、`tech_contract.py` が検証・承認済み pin を行う。consumer は未承認契約を fail-closed で拒否する。
- **Design Doc は本スキルの入力ではない**。kit は Domain 層ドキュメント（spec / spec/README / architecture / api / data-models / workflows）の器（見出し・節順・`[TODO]`）だけを決定論で生成し、Design Doc を読まない。Design Doc はプロジェクトごとに作られ、その都度 Domain docs を更新するため、本文は、seed の `outputs[]` から生成する [`domain-docs`](../domain-docs/SKILL.md) を**単独で起動**して埋める。`designs/docs/*.md`（見本 `*.sample.md` を除く）から使うファイルを PO が `AskQuestion` で選ぶ（自動検知はしない）。起動したエージェントが既存 docs とマージして起案し、結果ファイルだけを返す。`scripts/domain_docs_apply.py` が所有権・根拠見出し・整合を検証して書き込む。root `manifest.yaml > design_doc` は `source_path` と `source_fingerprint` の2キーで、最後に適用した Design Doc の変更検知だけに使う（foundation の生成は書かない）。
- **生成/監査エンジン（how）は独立スキル [`agentic-workflow-engine`](../agentic-workflow-engine/SKILL.md) に分離**。本スキルは「what（manifest + templates + 固有の取り込み/整合ロジック）」を担う設定スキル。
- **unified design / root manifest overlay は本スキルの前処理責務**。`run_resolved_engine.py` が immutable design docs、seed manifest、root `manifest.yaml` の per-project 値（`project` / `tech_contract` / `session` / `domain_docs` / `code_review` / `github_pr` / `github_issue` / `coderabbit`）を合成し、承認済み `tech_contract.quality_gate` から `quality_gate_runtime`（`bin/quality-gate` の実行時設定）を一時展開した skill-dir を作る。engine には解決済み入力だけを渡し、`outputs` は seed が単一 SoT であり root には保持しない。
- **session 管理（Layer 3）は親に内包**。`session-planning` / `session-handover` / `campaign-cleanup` は本スキルの `outputs[]` から生成し、別の `agentic-session-management` スキルは不要。runtime cleanup は current campaign を保護し、承認なしの apply で他 campaign の allowlist 内 runtime を削除する。

### 構成ファイル

| ファイル | 役割 |
| --- | --- |
| `.cursor/docs/AI_AGENT_UNIFIED_DESIGN.md` / `.cursor/docs/AI_BUSINESS_AGENT_SUITE.md` | immutable upstream SoT。session handoff を含む基盤思想と本番運用知の上流入力 |
| `.cursor/skills/agentic-workflow-foundation/manifest.yaml` | スキル内 seed YAML（framework 要件 / handoff schema-default / outputs カタログ / `marker_id` / project の初期雛形） |
| `manifest.yaml` | スキル実行で生成されるリポジトリ直下の正式 project manifest（project 設定 / ACCD 採用・非採用 / session.verification） |
| `references/source-mapping.md` | manifest キー → 出力ファイル のトレーサビリティ |
| `templates/*` | 出力ファイルのテンプレート |
| `templates/bin/*` | wrapper スクリプトのテンプレート。`_github-auth.sh` が `github_app` / `keychain` を dispatch し、GitHub API と AI の Git network operation を同一 provider + HTTPS に統一する。`.cursorignore` で AI アクセス遮断 |
| `scripts/tech_contract.py` | 契約の lifecycle。`status`（READY=0 / NEEDS_DRAFT=1 / BROKEN=2、`--json` 可）、`draft-skeleton`（骨組みの生成。空欄は validate が拒否）、`validate [--check]`（版の数値らしき表記を WARN で報告）、`apply`（preimage 照合つき pin）。手順は Phase 1.6 |
| `scripts/resolve_quality_gate.py` | 承認済み `tech_contract.classification` を `project.quality_gate`（`profile` のみ）と `session.verification.gate_command` へ投影 |
| `scripts/materialize_runtime.py` | 承認済み `tech_contract.runtime_materialization.actions` の renderability 検査（`--check` のみ。書込みは `provision_runtime` 単一路） |
| `scripts/check_tech_stack_conformance.py` | 承認済み `tech_contract.provisioning.preflight_checks` の declarative contract 評価（generic preflight / installed-marker validation） |
| `scripts/resolve_coderabbit.py` | 承認済み `tech_contract.review.coderabbit` を投影 |
| `scripts/resolve_domain_docs.py` | 承認済み `tech_contract.domain_docs.resolved` を投影 |
| `scripts/domain_docs_apply.py` | domain-docs（単独起動）が使う。PO が選んだ Design Doc の状態判定（`state --design-doc`）、結果ファイルの検証と atomic 適用（`apply` / `apply --check` / `apply --refresh`）、`design_doc` の2キー固定（`pin --design-doc`）。foundation の生成プロセスからは呼ばない |
| `scripts/domain_docs_gate.py` | domain-docs の決定論ゲート（`G-DOCFILL-001`〜`006`）。apply が書込み前に呼び、`tmp/domain-docs-findings.yaml` を書く。標準ライブラリのみ |
| [`../domain-docs/SKILL.md`](../domain-docs/SKILL.md) | seed の `outputs[]` から生成する、単独起動の domain-docs の手順（Design Doc の選択・起案・マージ・承認、所有権表・結果ファイル形式・分割規則） |
| `scripts/run_resolved_engine.py` | immutable design docs + seed manifest + root `manifest.yaml` の per-project 値から一時 resolved skill-dir を作り、engine を呼び出す stateless resolver。`bootstrap` サブコマンドで root `manifest.yaml` の `framework:` ブロックを seed から単一 SoT として生成/同期する |

> 生成エンジン（`generate.py` / `audit.py` / `genlib.py`）は本スキルには含まれず、[`agentic-workflow-engine`](../agentic-workflow-engine/SKILL.md) が提供する。engine は統一設計書や root `manifest.yaml` を直接読まず、渡された一時 skill-dir の `manifest.yaml + templates/` だけを決定論変換する。
> 依存: Python 3.9 以上（本スキルと engine のスクリプトは標準ライブラリのみ、PyYAML 不要。ただし生成される `bin/quality-gate`（`application` profile）と step artifact ゲートは実行時に PyYAML を使う）。Hook 実行時は `jq` を推奨（未インストール時はフェイルオープン）。
>
> Python runtime contract: Python 3.9 以上。生成する Python スクリプトで PEP 604 (`X | Y`) や built-in generics (`list[str]` 等) を使う場合は、全 `*.py.template` 先頭に `from __future__ import annotations` を置く。

## ワークフロー（6フェーズ）

Phase は番号順に実行する。「不要」と自己判断してスキップしない。

```text
- [ ] Phase 1: unified design resolver / manifest / templates のフレームワーク変更（必要時のみ。PO 確定事項は再質問しない）
- [ ] Phase 1.45: root manifest framework 同期（run_resolved_engine.py bootstrap。root 不在時は新規生成 / `framework.*` 変更時のみ再同期）
- [ ] Phase 1.5: init.yaml 適用（apply_kit_init.py。開発型固定 / name・slug 導出 / context_budget 適用）
- [ ] Phase 1.55: budget_thresholds 算出（resolve_budget_thresholds.py）
- [ ] Phase 1.6: tech_contract 起案・pin（tech_contract.py status が READY でないとき: draft-skeleton → 空欄を記入 → validate --check → apply。想定内の分岐であり中断しない）
- [ ] Phase 1.65: G-* 投影（resolve_quality_gate.py — `tech_contract` のみ。段ごとの argv は実行時設定へ投影）
- [ ] Phase 1.66: CodeRabbit 投影（resolve_coderabbit.py — `tech_contract.review.coderabbit` のみ）
- [ ] Phase 1.67: Domain docs 投影（resolve_domain_docs.py — `tech_contract.domain_docs.resolved` のみ）
- [ ] Phase 1.68: runtime renderability 検査（materialize_runtime.py --check）→ Provisioning（provision_runtime.py --plan/--apply/--preflight）
- [ ] Phase 1.7: techstack 整合ゲート（check_tech_stack_conformance.py）
- [ ] Phase 2: 生成（generate.py）
- [ ] Phase 3: 監査ゲート（audit.py）
- [ ] Phase 4: 報告
```

### 対話と中断の原則（全フェーズ共通）

- **AskQuestion は1ステップ＝1論点ずつ提示する**。複数の確認事項を1回の `AskQuestion` にまとめない。
- **各 AskQuestion には推奨案を必ず1つ添える**。トレードオフを1〜2行で示し、判断を丸投げしない。
- **ステップが失敗・問題を検知したら、そのステップで中断する**。次フェーズへ進まず、検知内容・原因・影響範囲・推奨対応を PO に報告する。
- **例外: 契約が未起案・未承認・stale（`tech_contract.py status` が NEEDS_DRAFT / exit 1、または consumer が「未承認」「source_fingerprint 不一致」の exit 1）は、失敗ではなく想定内の分岐である**。中断も質問もせず、Phase 1.6 を実行して続行する。中断するのは BROKEN（exit 2。manifest / 設計書 / 契約の schema 破損）と、Phase 1.6 が定める質問条件に当たる場合だけである。
- unified/bas は immutable input として読み取り、毎回 resolved skill-dir に fingerprint と構造化要件を展開する。永続 seed を更新する同期処理や、前回実行結果との stateful drift 照合は行わない。

### Phase 1: manifest / templates 更新（必要時のみ）

自己完結 SoT または stateless resolver を更新する必要がある場合だけ実行する。

1. 変更が unified design resolver / `framework.*` / `templates/*` / `outputs[]` / `session.*` など基盤定義に及ぶか確認する。
2. 設計判断に該当する場合は、PO 確定済み事項かを先に確認する。確定済みなら AskQuestion せず実装し、未確定なら `AskQuestion` で PO に1論点ずつ確認する。
3. `project.*` は Phase 1.5 で扱い、スキル実行で生成されるリポジトリ直下 `manifest.yaml` に保存する。Phase 1 では混ぜない。

#### PO 確定済みの stateless resolver 方針

以下は採用済みの前提であり、実装時に AskQuestion しない。

- 統一設計書を immutable upstream SoT とする。
- SKILL 内部では永続更新せず、一時 resolved manifest/templates を毎回生成して既存 engine に渡す。
- session handoff の本番運用知は統一設計書に構造化し、resolver が `framework.handoff.*` 相当に展開する。
- 入力が同じなら同じ resolved manifest/templates と同じ出力になることを最優先する。

> `docs/DECISIONS.md` はこの基盤を利用して実アプリを作るときの判断記録であり、本ツールキット内部の変更理由を必ず ADR 化する場所ではない。

### Phase 1.45: root manifest framework 同期（bootstrap）

root `manifest.yaml` の `framework:` ブロックは seed manifest を単一 SoT とする生成物である。生成に実際に使われる framework は seed 側であり（`run_resolved_engine.py > resolved_manifest` が seed.framework を基底にし、root からは `project` / `session` / `framework.accd_axes` のみ overlay する）、root の framework は複製。手編集するとドリフト源になるため、`framework.*` を変更したら bootstrap で root へ同期する。bootstrap は `outputs` / `quality_gate_runtime`（と廃止済みの旧 `quality_gate_contract`）を root に持ち込まない（seed が単一 SoT。`ROOT_OVERLAY_KEYS` に含まれず生成に使われないため）。

```bash
python3 .cursor/skills/agentic-workflow-foundation/scripts/run_resolved_engine.py bootstrap
```

- root `manifest.yaml` が**不在**なら、seed manifest から `outputs` / `quality_gate_runtime` / `quality_gate_contract` を除去して root へ新規生成する（`project.*` は Phase 1.5、`quality_gate` は Phase 1.65 で確定する placeholder のまま）。
- root が**存在**するなら、`framework:` ブロックを seed 由来に置換し、`outputs` / `quality_gate_runtime` / `quality_gate_contract` があれば除去する。root のファイルヘッダ・`project.*` / `session` の確定値は保持する。
- 冪等。`framework.*` 未変更なら「更新なし=冪等」を出力する。`framework:` ブロックを特定できない場合は exit 2。
- 実行順序: Phase 1（seed/templates 編集）→ **Phase 1.45（bootstrap で root へ同期）** → Phase 1.5（project 設定）→ **Phase 1.55（budget_thresholds 算出）** → Phase 1.65 以降（quality_gate 確定）→ Phase 2（generate）。

#### `AGENTS.md > Context Budget Protocol` 節の取り扱い

`AGENTS.md` には `## Context Budget Protocol` 独立節を持たせる。これは、複数の生成物（`docs/CONTEXT_BUDGET.md` / `.cursor/hooks/README.md` / `session-tracker-nudge.sh` / `session-bootstrap.sh` / `framework.handoff.references`）が `AGENTS.md > Context Budget Protocol` を参照しているのに、実体の `AGENTS.md` には独立節がなく Layer 1 のアンカーが欠けている drift を解消するためである。

**名称の位置づけ（断定の根拠を必ず書く）**:

- `Context Budget Protocol` は統一設計書（`AI_AGENT_UNIFIED_DESIGN.md` / `AI_BUSINESS_AGENT_SUITE.md`）の正式見出しではなく、複数の上流概念を本基盤向けに束ねた **foundation 側の運用名** である。節本文にこの旨を明記し、上流に存在しない用語が無根拠に増えたと誤解されないようにする。
- 上流の根拠概念は以下に対応づける。
  - `AI_AGENT_UNIFIED_DESIGN.md`: 「追跡ドキュメント / 検証ゲート / 再開プロトコル」の3要素、原則4「コンテキストの即時外部化」、原則5「コンテキスト保護」、原則6「コンテキストコストの管理」、および `stop` / `preCompact` / `sessionStart` Hook。
  - `AI_BUSINESS_AGENT_SUITE.md`: ACCD 軸 A「制約の補完」（容量上限・揮発性・断崖性への対処）、軸 D「段階的圧縮」、Context Loading、Handover、Context/Session/State SoT。

**`AGENTS.md > Context Budget Protocol` 節が満たすべき最低要件**:

- **目的**: LLM のコンテキストウィンドウは有限かつ揮発的であり、長時間セッションでは判断・進捗・制約が文脈から落ちる。これを防ぐため作業状態を追跡ドキュメントの「現在の状況」へ外部化し、compact 後は同じチャットへ再注入する旨を書く（自動の警告と新規チャットへの誘導は行わない。ADR-0003）。
- **根拠**: 上記の統一設計書概念から派生した運用名であることを1行で示す。
- **契機**: 警告（Yellow / Red / Checkpoint）の判定は行わない。compact 直後の再注入（`session-compact-reread.sh`）と、追跡ドキュメントの更新が止まったときの催促（`session-tracker-nudge.sh`。値は `framework.budget_thresholds.tracker_nudge_*`）を契機とする旨を書く。
- **AI の行動**: 再注入・催促を受けたら、追跡ドキュメントの `## 現在の状況` を確認・更新する（`updated_at` も書き換える）。新規チャットへの移行は手動のときだけで、その場合に `framework.handoff.active_manifest_path`（`.cursor/.session/handoff-{session_id}.md`）へ handoff manifest を書き出す。
- **詳細委譲**: 詳細手順・閾値・失敗モードは `docs/CONTEXT_BUDGET.md` を SoT とし、Hook 技術詳細は `.cursor/hooks/README.md` を参照する旨を書く（AGENTS には短い規範のみ置き、内容を二重管理しない）。

> 重複防止: この節は新規 Meta doc（例: `docs/CONTEXT_BUDGET_PROTOCOL.md`）として切り出さない。詳細 doc の役割は既に `docs/CONTEXT_BUDGET.md` が担っており、`AGENTS.md` には Layer 1 の短い入口だけを置く方針とする。

#### `01-critical-constraints.mdc` の出力仕様

**評価根拠**: 評価レポート §3.4（89点）— A2 重複行 / A3 空行不足 / B2 整合性 / B4 フォーマット

**`01-critical-constraints.mdc` テンプレートが満たすべき最低要件**:

- **重複排除（SoT 一元化）**: `project.boundaries.always` のうち「ファイル操作」セクション（ハードコード）と意味が重複する項目を、テンプレートの `仕様確認` セクションに展開しない。重複排除は `manifest.yaml` から対象項目を除外し、`AGENTS.md` テンプレートの Boundaries Always にはハードコードで維持する方法を取る。根拠: 同一制約が `ファイル操作` と `仕様確認` の2箇所に異なる表現で存在すると、AI が矛盾と解釈するリスクがある。
- **Markdown セクション境界**: 各 `##` 見出しの直前には空行を1行入れ、セクション境界を視覚的に明確にする。

#### `.cursor/hooks/README.md` の出力仕様

**評価根拠**: 評価レポート §3.7（89点）— A2 リンク集/チェックリスト/統合確認なし / B1 人間可読表記/挙動説明なし / B3 共通テスト/統合確認なし / B4 運用ガイドとしてコンパクトすぎ

**`.cursor/hooks/README.md` テンプレートが満たすべき最低要件**:

- **固定値テーブル**: `framework.budget_thresholds` に残る固定値（`max_injection_bytes` / `max_snapshot_bytes` / `checkpoint_interval_prompts` / `tracker_nudge_*`）と参照元を表で示す。警告閾値（compact の token% / proxy / thrashing）は ADR-0003 で撤去した。
- **tracker 書き込み催促**: 催促の契機（`updated_at` が古い / compact 直後）と AI が取るべきアクション、速い経路（`tracker-nudge` マーカー）を表で明記する。`last_warning_level` は書き手の無い互換フィールドである旨を state 表に書く。
- **Hook 追加チェックリスト**: 新規 Hook 追加時に確認すべき項目をチェックリスト形式で記載する。最低限の項目: hooks.json 登録 / 実行ビット付与 / フェイル戦略決定 + README 一覧表追記 / テストケース追加 / `manifest.yaml > outputs[]` 追加 / Cursor Settings 確認 / 再生成 + audit PASS。
- **Cursor 統合確認**: Cursor Settings > Features > Hooks での有効化確認手順を記載する。
- **関連ドキュメントリンク集**: `AGENTS.md > Context Budget Protocol` / `docs/QUALITY_GATE.md §2.1` / `docs/CONTEXT_BUDGET.md` / `docs/DECISIONS.md` / `.cursor/hooks.json` へのリンクテーブルを設ける。

#### `session-planning/SKILL.md` の出力仕様

**`session-planning/SKILL.md` テンプレートが満たすべき最低要件**:

- **開発型固定の宣言**: `workflow_pattern` は `"開発型"` 固定であり、パターン選択フローは不要であることを明記する。
- **新キャンペーン開始フロー**: 追跡ドキュメントが存在しない場合に新キャンペーンと判断し、追跡ドキュメントを新規作成して `framework.plan_required_sections` の必須セクションをすべて設ける。

### Phase 1.5: init.yaml 適用（apply_kit_init.py）

`init.yaml`（リポジトリ直下の初期入力 SoT）を読み込み、root `manifest.yaml` の `project.*` / `context_budget` / `github_access` と、生成する skill の feature フラグ（`gen.skills`）を適用する。

```bash
python3 .cursor/skills/agentic-workflow-foundation/scripts/apply_kit_init.py
```

**`init.yaml` の役割**:

- 配置: リポジトリ直下 `init.yaml`。kit 導入時から存在し、初回スキル実行前に PO が設定する。
- 生成物ではない。`outputs[]` に含めず、generator は作成・上書きしない。
- SoT 境界: `project.name`、`tech_stack_design.filename`、`context_budget.min_context_window_tokens`、任意の `tech_contract.auto_approve` / `provisioning.auto_approve`、`github_access` の provider / Keychain locator、任意の `gen.skills`（生成する skill の選択）。token / PAT / JWT、`framework` / `quality_gate*` は書かない。feature フラグは `gen.skills` 経由でのみ書き、`features` などの直接キーは書かない。

**apply が書くもの**:

1. `project.name`（`init.yaml` の値。null / 省略時はリポジトリのディレクトリ名から導出）
2. `project.slug`（name から自動導出）
3. `project.workflow_pattern: "開発型"`（固定）
4. `project.tech_stack_design_filename`（`init.yaml > tech_stack_design.filename` から。必須）
5. `project.context_budget.min_context_window_tokens`
6. `project.tech_contract_auto_approve`（`init.yaml > tech_contract.auto_approve`。省略時 `false`）
7. `project.provisioning_auto_approve`（`init.yaml > provisioning.auto_approve`。省略時 `false`）
8. `github_access.api_credential_provider`（`github_app | keychain`。省略時 `github_app`）
9. `github_access.keychain.service` / `account`（service 既定 `agentic-workflow-github-api`。provider=`keychain` は account 非空必須）
10. 生成する skill の feature フラグ 10 項目と、導出した `agent_workflow.enabled`（`init.yaml > gen.skills` を書いたときのみ。「`gen.skills`（生成 skill の選択）」を参照）

**apply が書かないもの**: `framework.accd_axes`（seed/bootstrap 固定値）、`gen.skills` の対象外の feature フラグ（`coderabbit` 等）と各 feature の `models` / `execution` などの子設定、`quality_gate*`、固定説明文（`one_liner` / `agent_role` / `priorities` / `boundaries` / `doc_navigation`）。sealed `tech_contract` ブロック本体も書かない（2つの `auto_approve` は project 側の対話承認ポリシー投影）。

feature の seed default はいずれも `enabled: true`。`gen.skills` を書かない場合に限り、無効化は root `manifest.yaml` を直接編集して再生成する。

#### `gen.skills`（生成 skill の選択）

`init.yaml > gen` は生成ファイルの制御の入れ物であり、現在のキーは `skills` のみ。キーは生成される skill のディレクトリ名、値は bool。

```yaml
gen:
  skills:
    agent-code-review: true
    agent-github-pr: true
    agent-github-issue: true
    workflow-orchestrator: true
    maintenance-docs-workflow: true
    maintenance-gotchas-workflow: true
    requirement-analysis: true
    deep-thinking: true
    agent-kaizen: true
    cross-repository-knowledge-link: true
```

| `gen.skills` のキー | root `manifest.yaml` の投影先 |
| --- | --- |
| `agent-code-review` | `code_review.enabled` |
| `agent-github-pr` | `github_pr.enabled` |
| `agent-github-issue` | `github_issue.enabled` |
| `workflow-orchestrator` | `agent_workflow.orchestrator_skill` |
| `maintenance-docs-workflow` | `agent_workflow.maintenance_docs.enabled` |
| `maintenance-gotchas-workflow` | `agent_workflow.maintenance_gotchas.enabled` |
| `requirement-analysis` | `requirement_analysis.enabled` |
| `deep-thinking` | `deep_thinking.enabled` |
| `agent-kaizen` | `agent_kaizen.enabled` |
| `cross-repository-knowledge-link` | `cross_repo_knowledge.enabled` |

- **省略時**: `gen` または `gen.skills` を書かなければ、root `manifest.yaml` の feature フラグには一切触れない（既に root を直接編集して無効化したプロジェクトを壊さないため）。`gen.skills` を書いた場合は 10 項目すべての SoT になり、書かなかったキーは `true`（seed 既定）。
- **土台の導出**: `agent_workflow` に対応する skill は無く、`agent_workflow` は workflow docs（`docs/agent-tasks/agent-workflow/*`）と gate スクリプト群の土台である。`workflow-orchestrator` / `maintenance-docs-workflow` / `maintenance-gotchas-workflow` / `requirement-analysis` のいずれかが true なら `agent_workflow.enabled: true`、すべて false なら `false` に導出する（`_is_feature_enabled` は親 `agent_workflow.enabled` が false だとこれら 4 つを無効扱いにするため、導出しないと無音で無効化される）。土台が入る・外れるときは INFO で要因を表示する。
- **`requirement-analysis` の依存**: workflow 系 skill（上記 4 つ）のいずれかが true の間は、`requirement-analysis: false` を指定できない（exit 2）。生成される `gate-artifact.py` は step1 envelope の requirement-analysis 系フィールドを無条件に必須とし、`requirement_analysis.enabled: false` の step 文書とは整合しないため、生成後の audit（`test_worker_contract`）が失敗する。workflow 系をすべて false にするか、`requirement-analysis` を true にする。
- **audit の必須節**: skill の無効化でテンプレートが記述を省く節を audit が無条件に要求しないよう、seed の `outputs[].required_sections` は `{text, feature}` 形式の項目（feature が有効なときだけ必須）を持てる。`run_resolved_engine.py` の `_filter_outputs_by_features` が resolved manifest で文字列へ展開するため、engine（`audit.py`）は変更しない。`feature` を持つ skill を新規に条件生成にするときは、テンプレートが省く節を `{text, feature}` にする。
- **常時生成の skill**: `session-planning` / `session-handover` / `campaign-cleanup` / `domain-docs` は feature 化しない（Session Protocol と Hook が前提。`domain-docs` は feature 化を禁止している）。`gen.skills` で指定すると exit 2。
- **共有される生成物**: `bin/_github-*.sh` は `code_review` / `github_pr` / `github_issue` / `cross_repo_knowledge` のいずれかが有効なら生成される。4 つすべてを無効にすると `github_access` は未使用になる。
- **許容する組み合わせ**: `requirement-analysis` 有効 + `deep-thinking` 無効は、deep 判定が standard に降格する（`requirement-analysis` の SKILL に明記）。
- **残骸**: skill を無効にしても、以前に生成したファイルは削除しない。`run_resolved_engine.py generate` が、生成対象から外れた outputs のうち既存のファイルを WARN で列挙する（`split` / `marker` は対象外）。不要なら手動で削除する。kit updater 経由の consumer は lock ベースの `retirement` で扱う。
- **投影の失敗**: 投影先のブロック・キーが root `manifest.yaml` に無い、または bool 以外の値のときは、無音でスキップせず exit 2。
- **設計判断**: ADR は起票しない（本ツールキット内部の変更理由を必ず ADR 化する場所ではない。上記「`docs/DECISIONS.md` は…」参照）。判断の根拠は本節と `references/source-mapping.md` に残す。

**バリデーション**:

- `init.yaml` 不在時は exit 2（必須初期設定の欠落）
- `version` は `1` 必須
- `project.workflow_pattern` / `features` / `deep_thinking` / `cross_repo_knowledge` キーが `init.yaml` にあれば exit 2（禁止キー）。トップレベルの `skills` も exit 2（`gen.skills` に書くこと）
- `gen` は任意。キーは `skills` のみ。`gen` / `gen.skills` はマッピング必須（`gen:` / `skills:` だけを書いて値を空にすると exit 2）。`gen.skills` のキーは上表の 10 個のみ（未知キー・常時生成 skill は exit 2）で、値は bool。workflow 系 skill が true のときの `requirement-analysis: false` も exit 2
- `project.name` は文字列または null（空文字 / 非 string は exit 2）
- `tech_stack_design` は必須。`tech_stack_design.filename` は basename のみ（`/` `\` `..` 禁止）、`.md` 末端、非空（省略時 exit 2）
- `tech_contract` は任意。キーは `auto_approve` のみ。`auto_approve` は bool（省略時 false）
- `provisioning` は任意。キーは `auto_approve` のみ。`auto_approve` は bool（省略時 false）
- `context_budget.min_context_window_tokens` は正の整数かつ 50000 以上（省略時 200000）
- `github_access` は `api_credential_provider` / `keychain` のみ。provider は `github_app | keychain`、service/account は制御文字と shell 展開文字を含まない文字列。provider=`keychain` では account 非空必須
- 未知キーは exit 2
- apply 後に所有キーに `"開発型"` 以外の `workflow_pattern` や `[要確認]` が残存なら exit 1

**冪等性**: `init.yaml` が不変なら再 apply しても root manifest は変化しない。

#### tech_contract 承認（AskQuestion / auto-apply）

`tech_contract.py status` が READY でない（未 pin・未承認・fingerprint stale）とき、対話 SKILL は Phase 1.6 に従って draft を起案し `tech_contract.py validate --check` する。承認経路は次のとおり。

| `project.tech_contract_auto_approve` | 挙動 |
| --- | --- |
| `false`（省略時既定） | `AskQuestion` で PO 明示承認後に `tech_contract.py apply` |
| `true`（`init.yaml > tech_contract.auto_approve: true`） | AskQuestion を出さず、validate PASS 後に即 `apply`。ログに「init.yaml opt-in auto_approve」と記録する |

制約:

- auto_approve は **PO が init.yaml に書いた明示 opt-in** であり、CI / 非対話 generate が勝手に true にする経路はない。
- validate FAIL 時は auto_approve でも apply しない。
- `review.coderabbit.path_instructions` と `domain_docs.resolved.*_sections` の本文は自由文としてテンプレートへ展開する。manifest 由来の `{{variable}}` / `{{#each}}` は engine がリテラル保護するため、Mustache 構文を説明する本文にもそのまま記述できる。
- `tech_contract.py validate --check` は runtime action に加えて `.coderabbit.yaml.template` の描画可能性も検査する。Domain docs 全テンプレートの事前描画検査は行わない。
- **provisioning**（`bin/project-setup --apply`）の計画承認には使わない。契約 pin 専用であり、Provisioning は `project.provisioning_auto_approve` で別に制御する。
- sealed `tech_contract` スキーマに `auto_approve` を混ぜない（`project.tech_contract_auto_approve` が投影先）。

#### tech_contract 起案時のバージョンの扱い

起案する draft には、バージョンの数値を書かない。版の正本はプロジェクト自身の宣言ファイル（契約が宣言する path）だけであり、契約に写すと、プロジェクトが宣言を変えたときに食い違う。

- **書かない**: file action の `content`、preflight、postcondition、command の `argv` に、版の数値（exact・範囲・pattern 内の数字）を書かない。設計書にない具体値を補わない。
- **写さない**: 設計書 §9 の「バージョン方針」セルは不透明な宣言として扱い、数値として解釈しない。`宣言:` / `[要確認]` / `—` の別を問わず、そこから範囲 pattern を導かない。
- **検査は存在と形式だけ**: `json-value-pattern` と `capture-toolchain-version` の `pattern` は、数字クラス（`\d+` など）で書く形式 pattern にする。版の充足は、command が起動する各エコシステムのツール（install / build）が担保する。
- **識別は版以外のフィールドで行う**: `installed-marker` の `json-field` は、`name` など版以外のフィールドで識別する。
- **初回の content にも版を書かない**: 依存は名前だけを command で追加し、版の解決はエコシステムのツールが行い、lockfile が記録する。宣言ファイルが既にある既存 repo 由来の設計書では、kit は宣言ファイルを書かない。
- **言語固有の記述表を持たない**: 言語・ツールごとの違いは、per-project の契約（executable 名、版照会、宣言ファイルの path）に入れる。この手順に言語名や版数を書かない。
- 既存の封印済み契約は kit の更新では自動で直らない。版の数値を持つ契約は、再起案（`tech_contract.py validate --check` → 承認 → `apply`）で置き換える。

### Phase 1.55: budget_thresholds 算出（resolve_budget_thresholds.py）

Phase 1.5 で確定した `project.context_budget.min_context_window_tokens` から `framework.budget_thresholds` を決定論的に算出し、root `manifest.yaml` に書き込む。

```bash
python3 .cursor/skills/agentic-workflow-foundation/scripts/resolve_budget_thresholds.py
```

- `project.context_budget` が未設定の場合は WARN（exit 1）で seed default（200000）にフォールバックする。固定値のみを出力する（警告閾値と tier テーブルは ADR-0003 で撤去）。
- bootstrap（Phase 1.45）が seed から同期した `framework.budget_thresholds` を上書きするため、最終値は resolver 由来になる。
- `--check` フラグで dry-run（書き込みなし）を実行可能。
- exit 2 は致命的エラー（manifest 破損等）。

### Phase 1.6: tech_contract 起案・pin（`status` が READY でないとき）

旧 Phase 1.6（techstack 取り込み）は廃止した。技術ブループリントは、Phase 2 の `mode: split` の出力（`docs/tech-stack/` と索引 `docs/tech-stack.md`）に置き換えた。この Phase は、承認済み `tech_contract`（Phase 1.65 以降の唯一の入力）を用意する。契約が既に READY なら何もしない。

```bash
TC=.cursor/skills/agentic-workflow-foundation/scripts/tech_contract.py
DESIGN=.cursor/docs/<init.yaml の tech_stack_design.filename>

python3 "$TC" --design-doc "$DESIGN" status            # --json で機械可読（state / reason / next_action）
python3 "$TC" --design-doc "$DESIGN" draft-skeleton    # tmp/tech-stack-contract-draft.yaml を生成（既存は --force でのみ上書き）
# 空欄（"" と []）をブループリントの根拠に基づいて埋める
python3 "$TC" --design-doc "$DESIGN" validate --check
pre="$(shasum -a 256 manifest.yaml | cut -d' ' -f1)"
python3 "$TC" --design-doc "$DESIGN" apply --preimage "$pre"   # 承認は「tech_contract 承認」の表に従う
```

**`status` の状態**

| 状態 | exit | 意味 | 対応 |
| --- | --- | --- | --- |
| `READY` | 0 | 承認済みで、設計書と一致している | 次の Phase へ進む |
| `NEEDS_DRAFT` | 1 | 未起案・未承認（seed の placeholder）・設計書と不一致（stale） | **中断も質問もせず**、この Phase を実行する |
| `BROKEN` | 2 | manifest / 設計書 / 契約の schema 破損 | 中断して PO に報告する（draft の再起案では直らない場合がある） |

`generate` / `audit` / `check` と各 resolver（Phase 1.65 以降）も、契約が未承認・stale のときは exit 1 で「Phase 1.6 を実行する」と案内する。致命（exit 2）にはならない。

**起案の規則**

- `draft-skeleton` は、`schema_version`、`source_fingerprint`、節の骨組みだけを決定論で書く。判断が要る欄は空欄で、空欄のままでは `validate` が拒否する（埋め忘れた契約は pin できない）。
- **`classification.profile`**: ブループリントが規定する対象で選び、`evidence_ref` に根拠の見出し名を書く。`gate_command` は `application` が `bin/quality-gate verify`、`foundation` が `bin/foundation-gate self` になる。
- **雛形を作らないとき**（既定）: `provisioning.policy: none`、`runtime_materialization.actions: []`、`provisioning.command_actions: []` のままにする。ブループリントの `{{module}}` などのプレースホルダの具体値は、この契約には不要で、入れない。雛形を作るときだけ `policy: explicit` にし、file / command action にその値が要る。
- **`quality_gate`**: 各段の `argv` は、ブループリントが固定している名称（Makefile のターゲット名、`package.json` の script 名など）だけで書く。固有名が要るパスは含めない。`gen` / `build` / `lint` / `test` の4段は**一律必須**で、省略できる段も、実行時に SKIP される段も無い（`gen` が欠けた契約は `validate` が拒否し、実行時に `gen` の argv が未定義なら exit 2 になる）。生成物が無い対象でも `gen` は省略せず、入口を置いて何もしない実装（exit 0）にする。`gen` の入口の名前は、ブループリントが固定する生成の段のターゲット名で書く。`gen_artifact_paths` は廃止した（書くと `validate` が拒否する。G-GEN は gen の前後で作業ツリーが変わらないことを検査する）。`contract` は人間向けの根拠メモで、書かなくてよい。Meta 層には投影しない。
- **`quality_gate` の器（`vessel`）**: `application` プロファイルでは、各段の `argv` が指す入口（器）が実在しないと `bin/quality-gate` は実行時に失敗する。そこで foundation が器を実装する。**中身（何を実行するか）は書かない。入口だけ作る。** kit はビルド方式を知らない。方式の選択は契約が持つ。
  1. **方式はブループリントに従う**。ビルド・生成・テストの方式を述べた節（見出し名）を読み、その方式が入口を置く場所（ビルド定義ファイル、パッケージ宣言ファイルなど）を決める。方式を kit 側で決めない。節の見出し名を、その action の `evidence_ref` に書く。
  2. 入口を作る action を `runtime_materialization.actions` に書き、各段の `vessel` にその `target` を書く（`provisioning.policy: explicit`）。`vessel` は、器に使える kind（`owned-text-block` / `json-key-default` / `create-if-missing`）の action の `target` でなければならない。入口は `gen` / `build` / `lint` / `test` の**4段すべて**に置く（`gen` も省略しない）。未宣言の段があると `validate` が `WARN:` で報告する。
  3. **kind の選び方**。入口が、定義を並べるテキストファイルに置かれる方式なら `owned-text-block`。宣言ファイルの JSON キーに置かれる方式なら `json-key-default`。入口を専用ファイルとして丸ごと新規に作るだけでよい方式なら `create-if-missing`（`conflict_policy: merge_owned`。ファイルが既にあれば何もしない）。`owned-text-block` / `json-key-default` は、ファイルが既に存在していても、利用者の既存の記述・値を変更せずに足りない入口だけを足す。いずれの kind も、新規に作るファイルへ実行ビットは付けない（既存ファイルの mode は保つ）。そのため、器のスクリプトを `argv[0]` に直接指定（例: `./scripts/build.sh`）せず、argv の先頭にはツールかインタプリタを置く。実行ビットが無いと、`bin/quality-gate` は実行時に exit 2（コマンドを起動できません）になる。
  4. **`owned-text-block`**: 管理ブロックを `comment_prefix`（その方式のコメント記号）と `block_id` で囲んで追記する。段ごとの `entries[]` に、入口の `name`、実装済み判定の `defined_pattern`、スタブの `content` を書く。`defined_pattern` は、利用者が自分で定義した入口を、管理ブロックの外から見つける正規表現で、空の内容に一致してはならない。ブロック外に実装が見つかった `entry` は次回の apply でブロックから除かれ、実装が上書きされることはない。全て実装済みならブロックごと消える。
  5. **スタブは fail-closed**。終了コードが 0 以外で、「未実装」と分かるメッセージを出すだけにする。これにより foundation 自体は失敗せず（foundation 側は入口を実行しない）、実装の品質検証（`bin/quality-gate verify`）のときだけ、未実装の段が失敗する。
  6. スタブの `content`・`defined_pattern` に、版の数値と、言語・ツール固有の値を書かない。
  7. **スタブの書式（make 系の器の場合）**: 入口ごとに次の形にする。
     - 1 行目に `.PHONY: <name>`、2 行目に `<name>:`（ターゲット行）を置く。
     - レシピ行は必ずタブで字下げし、`<name>: ; <command>` のような 1 行形式（`;` 連結）にしない。
     - `echo` で「未実装」を stderr へ出し、続けて `exit 1` を置く。
     - 契約 YAML の `content` は **block literal（`|`）で書き、レシピ行の字下げは実タブにする**。この YAML の読み込みは二重引用符内の `\n` / `\t` を解釈せず、リテラルの文字列のまま Makefile に書かれる。リスト（`argv` など）も block style で書く（非空の `[...]` flow style は読めない）。
     - `content` の末尾に空行を書く必要はない。エントリ間の空行は描画（`runtime_plan.render_text_block`）が入れる（entry ごとに空行 1 行で区切る）。
     - 実装の入口（ターゲット）が利用者によって管理ブロック外に定義されると、そのスタブ（`.PHONY` 行を含む）はブロックごと除かれる。実装側で `.PHONY` を自分で書く。
- **版の数値は書かない**（「tech_contract 起案時のバージョンの扱い」）。`validate` は、版の数値らしき表記を stderr に `WARN:` で報告する（拒否はしない）。WARN が出たら、その表記を取り除く。
- **`domain_docs` の節**: 「`domain_docs` 起案プレイブック」に従う。

**質問してよい条件（これ以外は質問せずに進める）**

1. 雛形を作る場合に、プレースホルダの具体値や配置が、設計書・`init.yaml`・既存実装のどれからも決まらないとき。
2. `validate --check` が FAIL し、ブループリントの記述からは直せないとき。
3. `project.tech_contract_auto_approve` が `false` のときの承認。

契約が未起案・stale であること自体は質問の理由にならない。`auto_approve: true` は、PO が `init.yaml` に書いた「質問せず進めてよい」という委任である。

### Phase 1.65: G-* 投影（contract-only）

承認済み `tech_contract.classification` を root `manifest.yaml > project.quality_gate`（`profile` だけ）と `session.verification.gate_command` へ投影する。段ごとの argv は root へ書かず、生成時に `quality-gate.yaml`（`bin/quality-gate` が実行時に読む設定）へ投影する（ADR-0001）。

```bash
python3 .cursor/skills/agentic-workflow-foundation/scripts/resolve_quality_gate.py
```

- 入力は承認済み `tech_contract` のみ。技術名の推論・legacy live materializer は行わない。
- 各 gate の `argv` は契約からそのまま `quality_gate_runtime`（生成時だけ一時展開する値）へ投影し、`quality-gate.yaml` を生成する。`work_tree` は既定で `.`（リポジトリルート）。root へ永続書き戻ししない。
- 旧 `gen_artifact_paths`・`*_cmd`・`quality_gate_contract` は廃止した。root に残っていれば resolver / bootstrap が除去する。
- exit 0 → 投影成功。exit 1 → 契約が未承認 / stale（Phase 1.6 へ。中断ではない）。exit 2 → manifest 破損。

### Phase 1.66: CodeRabbit 投影（contract-only）

**発火条件**: `tech_contract.review.coderabbit.enabled: true` の場合のみ。

```bash
python3 .cursor/skills/agentic-workflow-foundation/scripts/resolve_coderabbit.py
```

- 入力は承認済み `tech_contract.review.coderabbit` のみ（tools / path_filters / path_instructions / language）。
- tech 名カテゴリ分類・legacy path hash 再生成フローは使用しない。
- Phase 2 で `.coderabbit.yaml` を生成する。

### Phase 1.67: Domain 層ドキュメント投影（contract-only）

承認済み `tech_contract.domain_docs.resolved` を root manifest の `domain_docs` へ投影する。

```bash
python3 .cursor/skills/agentic-workflow-foundation/scripts/resolve_domain_docs.py
```

- 入力は承認済み `tech_contract.domain_docs.resolved` のみ。技術の layer/technology 分析は行わない。
- テンプレートは `{{#each domain_docs.xxx_sections}}` で展開する。
- section item は `title` とテンプレート対応の本文フィールドのみを指定する。`coding_standards_sections` は `content` のみ、`api_sections` / `data_model_sections` / `workflow_sections` は `guidance` のみを許可する。逆フィールドおよび `guidance` と `content` の同時指定は許可しない。
- pin 前に `tech_contract.py validate --check` を実行し、section 契約と runtime action / `.coderabbit.yaml.template` の描画可能性を確認する。Domain docs 全テンプレートの事前描画・参照検査は対象外である。
- root `manifest.yaml > domain_docs` へ書き込む。`run_resolved_engine.py` の `ROOT_OVERLAY_KEYS` に `domain_docs` が含まれており、resolved manifest に overlay される。
- exit 0 → 決定済みとして継続可。
- exit 2 → manifest 破損など致命的エラー。中断する。

#### `domain_docs` 起案プレイブック（tech_contract 起案時）

対話 SKILL が `tech_contract.domain_docs.resolved` を起案するときの規則。節は、技術ブループリント（`.cursor/docs/` の正本）の**見出しの役割**で選ぶ。節番号はブループリントごとに異なるので、番号では選ばない。`evidence_ref` にも、番号ではなくブループリントの見出し名を書く。

| 契約の配列 | 描画先 | 入れる内容（設計書のどの役割の節から取るか） |
| --- | --- | --- |
| `api_sections` | `docs/api.md` | 公開契約の正本の置き場所、エンコード規約（命名・ID・日時・金額）、エラー応答の方式。API 定義・interface の役割の節から取る |
| `data_model_sections` | `docs/data-models.md` | 識別子・型・時刻の規約、トランザクションと排他の実装方式、スキーマ管理と初期データの投入。data・storage の役割の節から取る |
| `workflow_sections` | `docs/workflows.md` | ローカル開発の手順、変更の種類ごとの順序、品質ゲート。ローカル開発・実装順序・CI の役割の節から取る。品質ゲートは `tech_contract.quality_gate` と整合させる |
| `coding_standards_sections` | `docs/coding-standards.md` | 依存の向き、生成物の扱い、時刻・ID、データアクセス、テスト。レイヤ責務・テスト層の役割の節から取る（`content` で書く） |
| `spec_sections` / `architecture_sections` | なし | 空にする。テンプレートに受け皿の節が無い。構成の内容は、所有権表の `architecture` の節が Design Doc から埋める |

- **guidance は技術規約（形式・方式・手順）に限る。** 業務語彙（エラーコード名、ステータス値、エンティティ名、画面名）は契約に入れない。業務語彙は Design Doc 由来の本文が担う。`domain_docs_apply.py state` は、Design Doc のコードスパンの識別子が guidance に現れたとき WARN を出す（報告専用）。
- **ブループリントを複製しない。** ブループリントが規定する領域（ディレクトリ構成、コードの配置、レイヤ、ライブラリ、ビルド、設定など）は、`coding_standards_sections` に本文として書き写さず、`docs/tech-stack.md`（索引）の該当節への参照と、このリポジトリ固有の内容にとどめる。節を指すときは、節番号だけでなく、ブループリントの版と見出し名を併記する。
- 設計書に根拠が無い節は作らない（配列を空にする）。設計書にない値や手順を補わない。
- 1つの節は1つの論点にし、節数は必要最小限にする。同じ内容を `docs/api.md` の所有節と重ねない。
- 版の数値は書かない（`tech_contract` 起案時のバージョンの扱いに従う）。
- 本文（`[TODO]` の置換文）は、単独起動の domain-docs が書く。guidance は kit が引用段落として残すので、本文で繰り返さない。`state` が `tmp/domain-docs-targets.yaml` の `files[].guidance`（契約節名 → 引用の本文）で guidance を渡す。

### Phase 1.68: runtime renderability + Provisioning（唯一 write path）

承認済み `tech_contract.runtime_materialization.actions` を **plan/apply 経由だけ** filesystem へ反映する。`materialize_runtime.py` は read-only `--check`（renderability / ownership dry-run）のみ。

```bash
# renderability 検査（書込みなし）
python3 .cursor/skills/agentic-workflow-foundation/scripts/materialize_runtime.py --check

# 唯一の write path（plan JSON は一時ファイルへ保存）
plan_file="$(mktemp)"
cleanup_plan_file() { rm -f -- "$plan_file"; }
trap cleanup_plan_file EXIT INT TERM
bin/project-setup --plan > "$plan_file"
bin/project-setup --apply --plan-file "$plan_file" --approve-plan <plan_digest>
cleanup_plan_file
trap - EXIT INT TERM
bin/project-setup --preflight
```

- **深さ**: file action 適用 + 宣言的 preflight + 明示承認済み command action のみ。任意 subprocess preflight は禁止。
- **導出方式**: 承認済み `tech_contract` の `runtime_materialization.actions`（json-key-merge / json-key-default / owned-text-render / owned-text-block / create-if-missing）。スタック別 capability 合成や legacy fallback は廃止。`quality_gate.<段>.vessel` が指す器は、この plan/apply で作られる。`owned-text-block` は plan のたびに「実装済み入口」を再判定するため、利用者が入口を実装した後に再実行すると、該当スタブが除かれる（実装は上書きされない）。
- **所有権**: `owned_keys` は JSON Pointer leaf 単位。merge_owned は非所有 nested key を保持。
- **G-GEN**: 生成物のパス一覧は持たない。`bin/quality-gate gen` の前後で作業ツリーの tree ハッシュが変わらないことを `workflow-gate.sh step4` が検査する（`gen_artifact_paths` は廃止）。
- **pin/round-trip**: draft→pin は genlib loader で data/digest 一致を検証。multiline content は block literal で byte 保持。
- **承認ポリシー境界**: `init.yaml > provisioning.auto_approve` は Phase 1.68 の対話承認ポリシーであり、sealed `tech_contract.provisioning.preflight_checks`（runtime 検証契約）とは別物とする。

| `project.provisioning_auto_approve` | 挙動 |
| --- | --- |
| `false`（省略時既定） | `--plan` の JSON を一時 plan file に保存し、`AskQuestion` で PO 承認後に `--apply --plan-file <plan_file> --approve-plan <plan_digest>` |
| `true`（`init.yaml > provisioning.auto_approve: true`） | AskQuestion を出さず、同じ apply コマンドを実行。ログに「init.yaml opt-in provisioning auto_approve」と記録する |

実行順は次のとおり。

1. `materialize_runtime.py --check` を実行し、PASS しなければ中断する。
2. `tech_contract.provisioning.policy` を確認する。`none` では AskQuestion と `--apply` をスキップし、`bin/project-setup --preflight` へ進む。foundation かつ runtime 不要の draft は `policy: none`、空 actions、空 reality とする。`none` は変更操作なしを意味するが、既存 runtime の marker 等を検査する preflight-only は許容する。`non-empty-workspace` は使わない。空通過の根拠は `auto_approve` ではなく policy である。
3. `explicit` のときだけ、一時 plan file の作成直後に cleanup finalizer を登録してから、`bin/project-setup --plan` の stdout JSON を保存する。shell の同一実行 scope なら `trap`、AskQuestion をまたぐ orchestration なら同等の `try/finally` を使う。plan が exit 0 でなければ apply せず、finalizer で削除してから中断する。
4. plan JSON から `plan_digest` を抽出する。欠落・不正なら finalizer で一時 plan file を削除し、exit 2 相当として中断する。`none` でも `--plan` は `actions: []` と `plan_digest` を exit 0 で返すが、通常フローでは apply しない。
5. `project.provisioning_auto_approve` で承認分岐する。拒否・キャンセル時も finalizer で削除してから中断する。承認時は `--apply --plan-file <plan_file> --approve-plan <plan_digest>` を実行する。`true` は AskQuestion の省略だけを意味し、CLI の明示承認トークンを省略しない。
6. apply の成否にかかわらず finalizer で一時 plan file を削除する。成功時に明示 cleanup した場合は二重削除を防ぐため finalizer を解除する。cleanup 完了前に postflight へ進まない。
7. `explicit` の apply 後、または `none` の policy 分岐後に `bin/project-setup --preflight` と Phase 1.7 を実行する。初回 provisioning 前の preflight は apply 前ゲートにしない。

追加制約:

- auto approve は、承認済み contract に宣言された file action / command action（network / host write を含む）を実行することへの PO の明示 opt-in である。
- auto approve は対話 SKILL の承認分岐だけが参照する。`provision_runtime.py` に AskQuestion や manifest flag の強制ロジックを追加せず、既存の contract digest / target preimage / plan digest 検証を安全境界として維持する。
- CI / 非対話 generate / quality gate は auto apply しない。
- command action の途中失敗による部分変更は既存制約どおり rollback を保証しない。成功済み action・未実行 action・変更対象・復旧手順を報告する。

### Phase 1.7: techstack 整合ゲート（contract declarative preflight）

承認済み `tech_contract.provisioning.preflight_checks` を generic に評価する。subprocess 禁止。

```bash
python3 .cursor/skills/agentic-workflow-foundation/scripts/check_tech_stack_conformance.py
```

- `installed-marker` は marker path の存在に加え、closed `validation`（`json-field` / `executable-file`）で内容を意味検証する。`covers_packages` は schema が `required_packages` と exact cover することを検証する。
- `state-digests` は apply 後記録 digest と現 digest の比較。`json-value-pattern` は契約が宣言した形式 pattern への `re.fullmatch` で値の形式を検査する（版の数値は持たない。版の充足は install / build のツールが担保する）。
- exit 0 → PASS。exit 1 → preflight 違反。exit 2 → manifest 破損 / schema 不正。

### Phase 2: 生成

基盤一式と session 系3スキルを、immutable design docs、スキル内 seed、**リポジトリ直下 manifest.yaml** の per-project 値を重ねた一時 resolved manifest を正として生成する。

```bash
python3 .cursor/skills/agentic-workflow-foundation/scripts/run_resolved_engine.py generate
```

- `run_resolved_engine.py` は `.cursor/skills/` 配下に一時 resolved skill-dir を作り、統一設計書メタデータと root `manifest.yaml` の overlay を seed manifest へ deep merge した後、**承認済み `tech_contract` を検証して `project.quality_gate` / `coderabbit` / `domain_docs` / `quality_gate_runtime` / `session.verification.gate_command` を contract から再投影**してから engine を呼ぶ。旧 root projection は上書きできない。終了時に一時ディレクトリは削除する。
- engine は統一設計書や root `manifest.yaml` を直接読まない。unified design / root manifest overlay は foundation 固有の入力解決であり、engine の How 境界へ混ぜない。
- manifest + templates から全出力ファイルを生成/上書きする（冪等）。生成ファイルの評価は PO が行う。
- feature が無効で生成対象から外れた outputs のうち、出力先に既存ファイルが残っているものは WARN で列挙する（削除しない。`generate` のときだけ。`gen.skills` で skill を無効にした後の残骸の確認用）。
- `.gitignore` / `.cursorignore` はマーカーブロックを upsert（既存内容は保持。`marker_id: agentic-foundation`）。
- Hook スクリプトと `session-handover/scripts/verification-gate.sh` には実行ビットを付与する。
- `bin/_github-auth.sh` / `bin/_github-{app,keychain}-auth.sh` は `code_review` / `github_pr` / `github_issue` / `cross_repo_knowledge` のいずれかが有効な場合に生成し、各 operation wrapper は対応 feature で条件生成する。API と Git は `init.yaml` の単一 provider を使用する。`github_app` は対象 owner/repo の installation を動的解決し、`keychain` は専用 service/account の PAT を完全一致で取得する。AI の clone/fetch/pull/push は wrapper 内で HTTPS + operation-scoped `GIT_ASKPASS` を使い、既存 credential helper と SSH remote を恒久変更しない。
- `session-planning` / `session-handover` / `campaign-cleanup` は本スキルの `templates/skills/*` から生成する。別スキルの orchestration は行わない。

### Domain docs 本文の充填（本スキルの生成プロセスの外）

Phase 2 の generate は、Domain 層ドキュメントの器（見出し・節順・`[TODO]`）だけを書く。Design Doc から本文を埋める作業は、本スキルの Phase に含めない。Design Doc はプロジェクトごとに作られ、その都度 Domain docs を更新するため、kit の初回生成で埋める意味が小さい。本文の充填と更新は、[`domain-docs`](../domain-docs/SKILL.md) を単独で起動して行う。

- 起動するのは PO（またはその明示指示を受けたエージェント）である。generate / audit は `domain_docs_apply.py` を呼ばない。
- 使う Design Doc は、`designs/docs/*.md`（見本 `*.sample.md` を除く）から PO が `AskQuestion` で選ぶ。自動検知はしない。
- 起案は起動したエージェント自身が行い、既存 docs とマージする（コードベースがあれば整合を確認する）。結果ファイル `tmp/domain-docs-result.yaml` だけを書き、docs への書込みは `domain_docs_apply.py`（`state --design-doc` → `apply --check` → `apply`、update は `apply --refresh` の計画を承認して `--approve`）だけが行う。
- 実行はキャンペーン外か実装開始前に限る。workflow の Step③〜⑥の間は `G-WRITE-SCOPE-DOMAIN-001` が Domain docs の変更を拒否する。
- 手順と規則の正本は、生成された `.cursor/skills/domain-docs/SKILL.md`（`templates/skills/domain-docs/SKILL.md.template`）である。

決定論ゲート（`G-DOCFILL-*`。`domain_docs_apply.py` が書込み前に実行する）:

| ID | 判定 | 内容 |
| --- | --- | --- |
| `G-DOCFILL-001` | FAIL | 今回置換する本文に、コードフェンス外の `[TODO]` と雛形名（偽の図の雛形）が残っていない |
| `G-DOCFILL-002` | WARN | `docs/workflows.md` の `sequenceDiagram` と `stateDiagram` の本数が、Design Doc の本数以上 |
| `G-DOCFILL-003` | WARN | Design Doc の `データベース設計` にあるテーブル名と列名が `docs/data-models.md` にある |
| `G-DOCFILL-004` | WARN | Design Doc の `API設計` の「メソッドとパス」表のエンドポイントが `docs/api.md` にある |
| `G-DOCFILL-005` | WARN | 今回作成・置換する機能仕様に `## エラーハンドリング` がある |

### Phase 3: 監査ゲート

resolved manifest で親 skill-dir 相当の出力だけを監査する。session 系出力も親 `outputs[]` に含まれる。

```bash
python3 .cursor/skills/agentic-workflow-foundation/scripts/run_resolved_engine.py audit
```

- exit 0 → 冪等性 + required sections OK（`[要確認]` は WARN 表示だが PASS）。
- exit 1 → drift / 必須要件欠落 / ファイル不在。原因を特定し Phase 2 から再生成して修正する。
- exit 2 → テンプレート不在 / manifest 破損。中断してユーザーに報告する。

冪等性の最終確認は次でも確認できる。

```bash
python3 .cursor/skills/agentic-workflow-foundation/scripts/run_resolved_engine.py check
```

### Phase 4: 報告

以下を報告する。

- Phase 1.7 の結果（techstack 整合ゲート）
- Domain docs の本文は未充填（器のみ）であること。充填は domain-docs を単独で起動して行う旨を案内する
- Phase 1.65 の結果（G-* の profile と gate_command の自動決定。段ごとの argv は実行時設定へ投影）
- 生成/更新した出力ファイル一覧（generate.py の出力）
- audit.py の結果（PASS / FAIL）
- Phase 1.5 で確定した `project.*` 値一覧と `framework.accd_axes` の採用/非採用一覧
- 実行できなかったゲートがあれば理由

## 重要な制約

- **出力ファイルを直接編集しない**。変更は必ず immutable upstream docs / seed `manifest.yaml` / 生成済み root `manifest.yaml` / `templates/` / stateless resolver を編集して再生成する。
- **Python template 追加時は `from __future__ import annotations` を先頭へ置き、Python 3.9 互換性チェックを追加・実行する**。
- **root `manifest.yaml` の `framework:` ブロックを手編集しない**。framework の SoT は seed `manifest.yaml` であり、root へは Phase 1.45 の `run_resolved_engine.py bootstrap` で同期する。ただし `framework.budget_thresholds` は Phase 1.55 の `resolve_budget_thresholds.py` が `project.context_budget.min_context_window_tokens` から算出して上書きする（唯一の例外）。root を直接書き換えてよいのは Phase 1.5/1.55/1.65 が扱う `project.*` / `framework.budget_thresholds`（resolver 経由）/ `quality_gate*` / `session` の per-project 値（およびスクリプトによる自動反映）に限る。
- **unified/bas は immutable 実行時入力として扱う**。読み取り専用で、スキル内部に前回実行状態を保存しない。seed manifest/templates を実行結果で永続更新しない。
- **技術ブループリントは、`.cursor/docs/` の正本を編集して再生成する**。生成物 `docs/tech-stack.md` と `docs/tech-stack/` を入力として扱わず、直接編集しない。
- **unified design / root manifest overlay は foundation 側の `run_resolved_engine.py` で行う**。engine に foundation 固有の upstream / per-project 解決ロジックを追加しない。
- **`project.*` は AskQuestion / 自動導出 / 固定値の3分類で確定し、`framework.accd_axes` は自動導出で確定する**。`framework.accd_axes` は開発型 / パイプライン型 / ドキュメント型では軽量実装を自動導出し、ACCD 軸ごとの AskQuestion は行わない。未確定で残った `[要確認]` は audit が WARN 扱い。
- **`quality_gate` は承認済み `tech_contract.quality_gate` から投影する**。技術の一覧や workflow_pattern から段ごとの command を再導出したり、`package.json` の script を検出したりしない。公開入口は `bin/quality-gate`。
- **wrapper スクリプト（`bin/`）は生成物であり直接編集しない**。変更は `templates/bin/*.template` を編集して再生成する。`.cursorignore` により AI のコンテキストから除外されるが、`templates/bin/` は SoT として編集可能。GitHub API と AI の Git network operation は `github_access` の選択 provider + HTTPS wrapper を前提とし、第2の provider / transport selector を追加しない。
- 既存の `.gitignore` / `.cursorignore` の他の行を消さない（マーカーブロックのみ管理）。
- 不要になった `agentic-session-management` は再作成しない。session 系出力は生成済み root manifest から生成する。
- **`AGENTS.md` 出力仕様の変更（例: `Context Budget Protocol` 節の追加）は、本来 `templates/AGENTS.md.template` と、必要なら `manifest.yaml` を更新して再生成する対象である**。ただし PO が明示的に「`SKILL.md` 内部のみの修正」を指定した場合は、生成物（`AGENTS.md` / `templates/*` / `manifest.yaml`）を変更せず、要件と手順の文書化だけに留める。その場合 `SKILL.md` の記述と実出力の間に一時的な乖離が残ることを許容し、後続の再生成タスクで解消する。

## スコープ外

- **生成/監査エンジン `agentic-workflow-engine` 自体の生成**。エンジン（How）は独立スキルで、本スキルは `--skill-dir` 付きで呼び出すだけ。
- Domain docs の本文生成（Design Doc から本文を埋める・更新する作業）、および手編集した Domain docs 節の更新。器の生成だけが対象で、本文は domain-docs を単独で起動して扱う。
- feature 単位の Design Doc 作成。
- unified/bas への永続同期、前回実行結果を前提にした stateful drift 追跡。
