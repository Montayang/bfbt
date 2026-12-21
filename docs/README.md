# BFBT documentation

[简体中文文档导航](README.zh-CN.md)

This page is the English map for BFBT's architecture, contracts, acceptance evidence, research
records, and user guides. Most detailed engineering records currently retain their original Chinese
text; filenames, commands, schemas, and immutable identities are language-neutral.

[Research update and compatibility](reference/research_update.md)

## How the pieces fit

The [architecture overview](design/architecture.md) connects data preparation and point-in-time
factor inputs to Quick Research, optional multifactor predictions, human-reviewed portfolio rules,
Fast Matrix and Event. Intent/authorization, research governance, immutable artifacts and reports
span that route. Single-factor research can bypass modeling; an existing strategy can use its
direct execution entry. The general recorded Agent route and the dedicated multifactor route have
different current contracts; neither implies automatic candidate selection.

See the [researcher and Agent workflow](guides/prediction_market_workflow.zh-CN.md). The [offline BTC 5m study](reference/prediction_btc_5m.zh-CN.md) and [prediction roadmap](design/prediction_markets.zh-CN.md) describe the separate prediction market route.

## Start here

- [Event isolated margin example](../configs/backtest_event.example.yaml) and [A60 checks](acceptance/A60.md).

- [No-programming AI Agent guide](guides/ai_agent_guide.md): prepare an Ubuntu server, install BFBT,
  connect an Agent, and complete research through reviewed natural language and staged permission.
- [Beginner tutorial](guides/beginner_tutorial.md): prepare public data and produce a first report.
- [User manual](guides/user_manual.md): CLI, configuration, outputs, interpretation, and
  troubleshooting.
- [Custom factor tutorial](guides/custom_factor_tutorial.md): implement, register, test, and run a
  cross-sectional factor.
- [Self-guided report tour](../showcase/README.md): explore three published report examples and
  locate local multifactor reports, portfolio decisions and the optional verified case study.

## Architecture and contracts

- [Fast Matrix interactive reports](reference/matrix_reports.md): shared Event workspace,
  complete paged records and saved-result rebuild for both storage formats.

- [Multifactor research](reference/multifactor_research.md): causal rolling equal-weight/OLS/Ridge
  predictions and human-reviewed portfolio hand-off to existing Fast Matrix.
- [Architecture overview](design/architecture.md): module boundaries and end-to-end data flow.
- [System design](design/system_design.md): goals, timing, correctness constraints, inputs, and
  outputs.
- [Event Engine design](design/event.md): chronological execution, state, risk, and artifact model.
- [Fast Matrix design](design/v5_fast_matrix_engine.md): capability boundary, columnar economics,
  research artifacts, and Event promotion.
- [Fast Matrix phase-two design](design/fast_matrix_phase2.md): joint candidate intervals, sparse
  holdings, complexity, and reproducible benchmark contract.
- [DE-v1 data preparation](design/data_prepare_de_v1.md): read-only planning, recorded preparation,
  exact snapshots, readiness, and local-first boundaries.
- [General Agent workflow](design/agent_workflow.md): natural-language intent contracts, semantic
  confirmation, action grants, safe expressions, human promotion, and evidence hand-offs.
- [Configuration reference](reference/configuration.md): fields, defaults, and validation rules.
- [Data contract](reference/data_contract.md): fact tables, derived tables, and artifact schemas.
- [Data management](reference/data_management.md): local layout, partitions, versions, and catalog.
- [Interfaces](reference/interfaces.md): public module responsibilities and boundaries.
- [Open-source release policy](reference/open_source_release.md): locked environments, dependency
  updates, versioning, tags, distribution gates, and GitHub Releases.
- [Extension compatibility policy](reference/extension_policy.md): supported extension paths,
  stable contracts, security boundaries, and the current no-plugin-loader decision.

## Research features and acceptance coverage

| Workflow | Usage and design | Synthetic acceptance |
|---|---|---|
| Factor diagnostics and forecasts | [Quick reports](reference/quick_research_reports.md), [rolling models](reference/multifactor_research.md) | [A47](acceptance/A47.md), [A49](acceptance/A49.md), [A50](acceptance/A50.md) |
| Portfolio benchmarks | [Local gaps](reference/fast_matrix_missing_price.md), [execution](design/matrix_local_missing_price.md), [audit storage](reference/matrix_audit_storage.md), [recovery](design/matrix_audit_storage.md) | [A48](acceptance/A48.md), [A53](acceptance/A53.md) |
| Event execution | [Missing prices](reference/missing_price_policy.md), [funding](reference/event_funding.md), [margin and liquidation](design/event.md) | [A46](acceptance/A46.md), [A54](acceptance/A54.md), [A60](acceptance/A60.md) |
| Strategy experiments | [Signal strategies](reference/strategy_research.zh-CN.md), [rank templates](reference/rank_templates.md), [risk allocation](reference/risk_allocation.zh-CN.md), [walkthrough](guides/risk_allocation_workflow.zh-CN.md) | [A51](acceptance/A51.md), [A52](acceptance/A52.md), [A57](acceptance/A57.md) |
| Interactive reports | [Matrix and Event navigation](reference/matrix_reports.md) | [A55](acceptance/A55.md), [A56](acceptance/A56.md) |
| Prediction markets | [BTC five-minute rules](reference/prediction_btc_5m.zh-CN.md), [Agent workflow](guides/prediction_market_workflow.zh-CN.md) | [A58](acceptance/A58.md), [A59](acceptance/A59.md) |

The [strategy design](design/signal_strategy_research_v1.zh-CN.md) and [integration guide](design/signal_strategy_runtime_integration.zh-CN.md)
explain how a deployment can supply task ownership and resource controls. These two documents are in Chinese.

## Verification and audit evidence

- [A55](acceptance/A55.md): shared Matrix/Event presentation, bounded complete records and saved rebuild.

- [Verified Showcase](acceptance/A39.md): ResearchIntent, read-only doctor, immutable evidence, and
  deterministic presentation.
- [Public-release contract](acceptance/A40.md): BFBT identity and independent English/Chinese HTML.
- [Fast Matrix phase-two acceptance](acceptance/A41.md): joint execution, sparse state, economic
  equivalence, and offline performance evidence.
- [DE-v1 acceptance](acceptance/A42.md): deterministic planning, resumable preparation, readiness,
  lineage, and authorization gates.
- [General Agent acceptance](acceptance/A43.md): safe factor expressions, unified preflight,
  plan-bound authorization, resumable stages, human promotion, and cited evidence.
- [Open-source release acceptance](acceptance/A44.md): lock integrity, tag/version equality,
  package content, checksums, dependency updates, and release automation.
- [Multifactor acceptance](acceptance/A47.md): rolling models, OOS comparisons, recovery and reviewed
  portfolio hand-off; includes explicit local runtime qualifications.

## Research and real strategy records

- [Research registry](research/registry.md): factor candidates, QR-v1 decisions, and promotion state.
- [Open-source trend/momentum batch](research/open_source_trend_momentum_candidates.md): pinned
  Qlib/`ta` formulas, BFBT adaptations, de-duplication, parameters, and implementation state.
- [Research rules](research/rules/QR-v1.md): current versioned Quick Research decision rule.
- [Strategy identities](../strategies/README.md): real strategy specifications and formal-run maps.

## Maintainer records

- [Start here](maintainer/START_HERE.md): required reading order and authorization boundaries.
- [Current state](maintainer/CURRENT_STATE.md): implemented capabilities and verified baselines.
- [Active work](maintainer/ACTIVE_WORK.md): current research and development facts.
- [Development backlog](maintainer/DEVELOPMENT_BACKLOG.md): confirmed unfinished work, owner
  decisions, and conditional directions.
- [Data subsystem plan](maintainer/DATA_ENGINE_PLAN.md): local-first data preparation goals and the
  next bounded development phase.
- [Architecture decisions](maintainer/ARCHITECTURE_DECISIONS.md): durable cross-session decisions.
- [AI Agent readiness](maintainer/AI_AGENT_READINESS.md): implemented thin slice and remaining gaps.
- [Operations](maintainer/OPERATIONS.md): data, artifacts, reports, jobs, and formal-run handling.
