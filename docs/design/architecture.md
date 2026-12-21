# BFBT architecture

[简体中文](architecture.zh-CN.md)

BFBT connects data preparation, factor research, optional predictive modeling, portfolio rules,
human decisions and backtest execution through immutable evidence. Quick Research, Fast Matrix
and the Event Engine retain different responsibilities within this larger system.

![BFBT components and research flow](../assets/research-workflow.svg)

## Components and boundaries

| Component | Responsibility | Output / hand-off |
|---|---|---|
| Data preparation | Inspect local coverage, prepare authorized public history, normalize and validate it, preserve source lineage | Exact DatasetSnapshot and readiness evidence |
| Universe and factors | Reconstruct historical eligibility, compute causal factor values and explicitly timed labels | Versioned factor/label results |
| Quick Research | Diagnose individual factor coverage, IC/Rank IC, quantile returns and turnover | Factor evidence and retained candidates, without account simulation |
| Optional multifactor research | Pool past mature samples, fit rolling equal-weight/OLS/Ridge routes and evaluate OOS predictions | Per-block model snapshots, predictions, paired increments and reports |
| Portfolio rules and review | Turn a selected score into targets with existing selection/weighting/constraint modules; record acceptance or adjustment and freeze the configuration | Reviewed rules, exact source-model mapping and TargetSchedule |
| Fast Matrix | Fixed simple prediction mappings with explicit costs, funding and valuation | Prediction benchmark evidence; legacy portfolio interfaces remain compatible |
| Rules and basic allocation | Versioned strategy recipes, conditional/periodic actions and bounded native sizing | Human-reviewed frozen experiments |
| Event Engine | Execute strategy experiments and final confirmation with native accounts and risk | Actual Event research/final runs and complete trade/position/risk evidence |
| Agent / CLI and application services | Translate reviewed intent into explicit operations, plans, authorization and recorded hand-offs | Action-specific execution and evidence records |
| Governance, artifacts and reports | Preserve causal clocks, costs, identities, research qualifications and immutable results | Verifiable manifests, checkpoints, metrics and bilingual views |

The portfolio module is a rule implementation, not another account engine. Factor coefficients
combine information; portfolio weights allocate exposure to symbols. The existing stateless
portfolio rule contract can produce targets for Fast Matrix without invoking V1 accounting.

## Routes are question-dependent

A typical combined-factor development route is:

```text
Research intent and data requirements
  -> local coverage plan -> authorized data preparation -> exact snapshot
  -> point-in-time universe / factor inputs -> Quick Research
  -> optional multifactor walk-forward prediction and evaluation
  -> optional fixed Matrix prediction benchmark
  -> strategy rules / allocation -> human review -> frozen experiment
  -> Event strategy and parameter trials -> human candidate selection
  -> independent Event confirmation
```

Factor diagnosis can stop at Quick Research. Multifactor evaluation can stop at prediction evidence.
A single-factor signal can go directly to portfolio rules. Reproducing an already specified strategy
can use its existing Event entry point without repeating factor discovery. These routes preserve
the distinction between predictive evidence, portfolio economics and formal simulation.

For the multifactor route, review happens between research rounds; rebalances execute the frozen
rules automatically. Changed rules create a new review/freeze and candidate. Accepting a baseline
unchanged is valid. The later human choice of an Event candidate is a separate decision.


A51 adds the [signal strategy workflow](../reference/strategy_research.zh-CN.md). Matrix is an optional
fixed prediction baseline; concrete trading experiments use Event. Legacy portfolio review/freeze,
A43 Matrix promotion and direct Event remain supported. Management owns runtime admission and member policy.

## Control, governance and evidence span the workflow

The general supervised Agent control plane uses a strict intent, semantic/data/backend/cost
preflight, plan-bound grants, staged evidence and human Matrix-to-Event promotion. An external Agent
interprets natural language; BFBT performs deterministic validation and calculation.

A47 multifactor research has dedicated application/CLI operations and its own verifiable portfolio
review/freeze records. It is not automatically inserted into A43's recorded stage sequence. An Agent
can assist with those explicit operations, but cannot claim that a general autonomous modeling
workflow has been implemented. See [Agent contracts](agent_workflow.md).

Mature-label purge, shared training/evaluation cohorts and frozen holdout opening are implemented
inside multifactor studies. This does not complete the pending unified governance migration for
all historical Quick Research studies or provide automatic factor selection.

All routes preserve exact dataset, factor, config, source and dependency identities. Reports read
verified artifacts; they do not rewrite economic results. Successful and failed terminal artifacts
remain immutable. Research/final status and warnings are visible rather than hidden by presentation.

Reusable analysis/signal snapshots and bounded parameter studies support repeated research where
their exact dependencies match. Reuse cannot change timing, costs or results, and a parameter sweep
does not choose a candidate automatically. See [analysis and replay](v4_reusable_analysis_and_fast_replay.md).

Data preparation, multifactor studies, Fast Matrix and Event use their own bounded work and recovery
contracts. Event continuous/resumed economic equivalence remains mandatory. These facilities do not
constitute a generic daemon, hosted service or universal background-job/cancellation system.

## Main implementation areas

| Area | Existing location |
|---|---|
| Data preparation and sources | `application/data_prepare.py`, `data/preparation.py`, `data/` |
| Universe / factor / label calculation | `universe/`, `factors/`, `labels/` |
| Single-factor research | `research/evaluator.py`, `research/ic.py`, `research/quantiles.py` |
| Multifactor contracts and computation | `config/multifactor.py`, `research/multifactor/` |
| Multifactor execution / portfolio hand-off | `application/multifactor.py`, `application/multifactor_portfolio.py`, `multifactor_cli.py` |
| Portfolio rules | `portfolio/selection.py`, `portfolio/weighting.py`, `portfolio/constraints.py` |
| Matrix execution / promotion | `engine/fast_matrix/`, `application/matrix.py` |
| Event execution / recovery | `engine/event.py`, `engine/isolated.py`, `application/run.py`, `application/chunked.py` |
| Intent / grants / evidence control | `agent/`, `cli.py` |
| Immutable output and presentation | `artifacts/`, `metrics/`, `reports/` |
| Analysis/signal reuse and parameter studies | `application/reuse.py`, `artifacts/reuse.py`, `research/replay_sweep.py` |

Paths in this table are relative to `src/bfbt/`. The table is a component index rather than a
complete file tree. Catalog indexes and resolves versions; Parquet and immutable manifests retain
the facts. Data acquisition is separate from execution: engines do not download or repair inputs.
V1 is retained for compatibility and historical reproduction.

## Further reading

- [Data preparation](data_prepare_de_v1.md): coverage, readiness, exact snapshots and local lineage.
- [Multifactor reference](../reference/multifactor_research.md) and [design](multifactor_research_v1.md):
  exact inputs, rolling rules, comparison metrics, human review and limits.
- [Fast Matrix](v5_fast_matrix_engine.md) and [Event](event.md): execution semantics and capabilities.
- [Interfaces](../reference/interfaces.md): module contracts and historical interface sketches.
- [Current state](../maintainer/CURRENT_STATE.md): actual implemented and verified source status.

Public historical market data is the only market interface. BFBT has no account client, credential
access or live-order path; a formal backtest is not an authorization or readiness claim for live trading.
