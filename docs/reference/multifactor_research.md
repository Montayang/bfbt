# Multifactor prediction research v1

[简体中文](multifactor_research.zh-CN.md)

The optional multifactor research module compares equal-weight scores, pooled OLS and fixed-alpha
Ridge using causal, non-overlapping walk-forward test blocks. It predicts returns; portfolio
construction and account economics remain in the existing portfolio modules, Fast Matrix and
Event Engine. No data is downloaded by these commands.

## Inputs and timing

`bfbt research multifactor schema` prints the strict study and portfolio-choice contracts.
Supply a JSON or YAML `MultifactorStudySpec`. A minimal study has these fields:

```yaml
study_alias: momentum-volume-v1
dataset_id: research-snapshot
dataset_version: snapshot-v1
bars_dataset_version: bars-v1
snapshot_sha256: REPLACE_WITH_64_HEX_SNAPSHOT_FILE_SHA256
universe_version: universe-v1
label_version: strict-next-open-6h-v1
features:
  - {name: momentum, version: factor-version-1, direction: 1, direction_evidence: frozen-development-decision}
  - {name: volume, version: factor-version-2, direction: 1, direction_evidence: frozen-development-decision}
feature_sets:
  - {name: base, features: [momentum]}
  - {name: full, features: [momentum, volume]}
start: '2025-04-01T00:00:00Z'
end: '2025-06-30T00:00:00Z'
base_interval: 1m
decision_interval: 6h
entry_delay_bars: 1
horizon: 6h
train_length: 90d
test_length: 30d
step: 30d
ridge_alpha: 0.1
```

Replace every identity with the actual immutable input identity. Snapshot and member bar versions
can differ; `bars_dataset_version` explicitly identifies the latter. If omitted, it is resolved
to `dataset_version` and must still match the actual bar member.

The raw wide panel has `decision_time`, `symbol`, `is_eligible`, and, for each feature, Float64
`x_NAME` and UTC `available_NAME`. Label columns are `label`, `label_start`, `label_end`,
`label_available_at`, `label_valid`. Timestamps use UTC milliseconds. Keys are unique.

For this version's strict execution contract, entry is `decision_time + entry_delay_bars × base`
and exit is entry plus horizon, both real trade opens. Labels become available no earlier than
the exit bar's completion. Existing `FactorResult`, `LabelResult` and Universe frames can be
adapted using `panel_from_results`; confirm raw, unprocessed factors. Incompatible old label
timing is rejected, never silently shifted. Precomputed custom features and original publication
times remain caller-provided facts; input validation does not independently verify their formula.

At each timestamp, the comparison group's common feature-valid universe is winsorized at 1%/99%
(linear interpolation), then standardized with population standard deviation. This uses no labels.
Late or missing features are excluded with reasons. Constant feature cross-sections become zero.
Training uses only labels strictly mature before the fold cutoff, with actual interval purge.
Training rows have equal weight; IC summaries give each decision timestamp equal weight.

Ridge minimizes **mean squared error + alpha × squared coefficient norm**, excluding the intercept
from the penalty. The bounded Float64 QR/Jacobi-SVD solver requires no additional dependency. OLS
reports rank deficiency and the minimum-norm solution. Feature count is capped at 32; configured
window-row, RSS, disk and fold-count budgets apply. These limits are not market-capacity evidence.

## Prepare, plan, run and inspect

Keep configuration and generated files below `data/backtest/`. The following commands assume
the exact local snapshot, raw panel and study specification already exist:

```bash
bfbt research multifactor panel-build \
  --spec data/backtest/workspaces/mf/study.yaml \
  --input-panel data/backtest/workspaces/mf/raw-panel.parquet \
  --snapshot-manifest data/backtest/workspaces/mf/snapshot.json \
  --output data/backtest/workspaces/mf/panel --allow-write

bfbt research multifactor plan \
  --spec data/backtest/workspaces/mf/study.yaml \
  --panel data/backtest/workspaces/mf/panel/manifest.json

bfbt research multifactor run \
  --spec data/backtest/workspaces/mf/study.yaml \
  --panel data/backtest/workspaces/mf/panel/manifest.json \
  --allow-research --allow-write

bfbt research multifactor inspect data/backtest/research_runs/mf-RUN_ID
```

`plan` is read-only. Execution writes verified fold checkpoints under
`data/backtest/workspaces/multifactor/`, uses a fixed-inode nonblocking workspace lock, and publishes
one immutable `mf-*` directory atomically. Repeat the exact run command to resume complete verified
folds. A changed source/config/data identity creates a different run and cannot reuse old folds.
Measured RSS observations live separately under `workspaces/multifactor/runtime/<run_id>/` so they
do not change deterministic research artifacts. No permission is inherited from a plan or a prior run.

Only complete test blocks are evaluated; an incomplete tail is listed in the plan. An untrainable
block makes the study `incomplete` and never falls back to another model. Holdout blocks remain
sealed unless explicitly opened with `--include-holdout` and `holdout_freeze_hash` matching the
specification's `freeze_hash` property. Freeze the recipe before viewing holdout results.

## Outputs and interpretation

The report exposes every fold's coefficients, trajectories, training correlations, diagnostics,
predictions, label maturity exclusions, quantile tables and evidence links. `report.html` and
`report.en.html` are English; `report.zh-CN.html` is independent Simplified Chinese.

- All three routes share IC, Rank IC, quantile spreads, coverage and block stability.
- OLS/Ridge additionally have MSE, MAE, test-mean R² and skill against the frozen training mean.
  Equal-weight scores have no return units: their numerical error metrics are not applicable.
- ICIR is unannualized and descriptive; overlapping labels do not create independent samples.
- Set comparisons use a common training/evaluation cohort. Each later feature set is compared with
  the first set, under each model. Model comparisons also retain paired counts and missing reasons.
- Group label returns omit fees, funding and execution effects; they are not strategy equity.

## Human-reviewed portfolio hand-off

The route is **baseline rules → human review/adjustment → frozen configuration → Fast Matrix**.
Prediction-only research can stop before this stage. Use these subcommands:

1. `portfolio-template`: print an expanded top/bottom 20%, equal-weight baseline. Supply the study,
   feature set, method, fee/slippage bps and expected turnover explicitly. Funding is disabled in
   this baseline and remains visible for review; enable it and bind data when appropriate.
2. `portfolio-draft`: bind the selected immutable study, choice document, exact trade/mark/funding
   files and matching snapshot hash. It prints source models, target preview and cost requirements.
3. `portfolio-freeze`: supply the draft, final choice, reviewer, rationale and explicit UTC review
   time. `--allow-write` records acceptance or an adjusted configuration with its diff. Excessive
   estimated cost requires `--acknowledge-cost` bound into this frozen record.
4. `portfolio-schedule`: optionally export the reviewed TargetSchedule using `--allow-write`.
5. `portfolio-matrix-run`: execute the existing Matrix path only with separate
   `--allow-research --allow-write`. It publishes an ordinary `fm-*` result with review/source lineage.

Run each subcommand with `--help` for its complete argument list. Drafts and choice documents are
JSON/YAML; review records live outside immutable study directories. Human acceptance need not change
the baseline. Rules freeze between research rounds, not at every rebalance. Later changes require a
new review/freeze; no old result is overwritten. Matrix-to-Event human promotion remains unchanged.

The existing stateless `PortfolioConfig` in `choice.rules` is the selection authority. Its top/bottom
count or quantile rules, equal/score weighting, exposures and static single-symbol clipping are
reused. `choice.execution` is the Matrix accounting configuration; its overlapping sizing fields
must match the rules. Its rank metadata does not replace the externally constructed TargetSchedule.
Single-symbol clipping leaves the remainder unallocated. Stateful turnover caps and unbound
inverse-volatility inputs fail closed. No V1 account engine or new portfolio optimizer is invoked.

Missing signals either stop the hand-off or flatten that whole scheduled cross-section, according
to the explicit policy. Real opens are required for entries/exits. An explicit final empty snapshot
flattens positions at `end + delay × base`; market data must cover that fill bar. Execution data is
restricted to the frozen period and tail. Review is not research execution authorization.

For a clean model comparison, keep the portfolio and costs identical across routes. Frozen records
and Matrix context carry `portfolio_comparison_hash` for this purpose. Separately optimized
portfolio recipes constitute a strategy comparison, not a pure model increment.

See the [design](../design/multifactor_research_v1.md) and [A47 evidence](../acceptance/A47.md).

## Prediction-first reports and rebuilding historical evidence (A49)

Reports lead with the prediction horizon, clocks, opened phases and valid samples,
then overall OOS, separate development/validation, each rolling block and paired
baseline increments. Coefficients are later/collapsible. R² uses the displayed
scope's retrospective test mean; skill uses the frozen per-block training mean.
MAE/RMSE are return percentage points, MSE is decimal return squared; error skill
is relative error improvement, not strategy return. Equal-weight scores have no
numeric-return error/R²/skill. Counts are dates or symbol-date rows, not iid samples.

Full residual bins and extreme-label error contributions are streamed from existing
OOS evidence. Only the scatter is deterministically sampled (256 points/set/model),
with explicit units and y=x. Historical training fit is not recorded, never rebuilt
by secretly fitting again. Sealed holdout is not opened. Main figures, metrics and
explanations are embedded in each offline HTML; audit links may need neighboring
files. Raw values remain downloadable at original precision.

```bash
bfbt research multifactor report-rebuild data/backtest/research_runs/mf-EXACT_ID \
  --output-root data/backtest/reports/multifactor --allow-write
```

Use a task-owned output root. This verifies the source inventory and writes a NEW
`mfr-*` directory with source manifest/hash and renderer version; it does not need
research authorization, train, prepare data, run Matrix or modify the source.
`--matrix-run <verified-fm-directory>` optionally links an actual Matrix result
from this study. Without that verified identity the page says not run/linked.
Large/unsupported historical diagnostics degrade explicitly; no invented values.

For newly reviewed Matrix portfolios, `portfolio-template --local-missing-price`
prints an explicit opt-in baseline. See [Matrix gap policy](fast_matrix_missing_price.md).
Changed policies require a NEW review/freeze; do not edit an existing frozen choice.
