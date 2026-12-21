# Unified Quick Research reports

Quick Research publishes one offline interactive table for built-in factors, native factor
libraries and batch studies. It filters range, bar interval, factor and prediction horizon,
searches keywords together, and sorts every metric using its original numeric precision.
Unavailable values sort last in either direction. Pagination changes only the visible rows;
filters, sorting and JSON export cover the whole accepted result set.
The first column shows the short factor identifier. The full result index key is retained
for search and JSON export, without a separate visible index-key column.

## Standard publication and rebuilding

Save computed results and generate English/Chinese reports together with
`bfbt.application.quick_reports.publish_quick_results(summary, output_root, allow_write=True)`.
Native library producers with saved diagnostic Parquets use
`publish_saved_quick_diagnostics(tables, metadata, output_root, allow_write=True)`.
Both return `report_id`, `directory`, `report` and `reused`. Every producer uses the same renderer;
sessions should not assemble their own static HTML. The pure evaluator and bounded
`research preview` remain calculation/preview interfaces, not complete study publications.

For already saved summaries or batch bundles:

```bash
bfbt research quick-publish data/backtest/research_studies/example/summary.json \
  --output-root data/backtest/reports/quick-research --allow-write
bfbt research quick-report-rebuild data/backtest/research_studies/example \
  --output-root data/backtest/reports/quick-research --allow-write
```

Both commands publish the saved results with the standard report, without executing factors,
labels, Matrix or Event. Write authorization is explicit. Use a member's own task output root
in a managed multi-user workspace. Existing `research study-report` and
`render_quick_only_study_report` also use the unified renderer. Study rebuilding now publishes
new derived collections, including separate Matrix indexes/details, rather than replacing old pages.

Every new `qrr-*` directory includes `input.json` (original summary/bundle), normalized
`summary.json`, `source.json`, a hash/size manifest, `quick_research.en.html`,
`quick_research.zh-CN.html` and the English compatibility alias `quick_research.html`.
Same verified sources and renderer reuse the same directory; changed source or renderer gets a
new identity. A saved normalized summary can itself be rebuilt. Original summaries, diagnostics,
reports, run manifests and sealed holdout data remain unchanged.

## Saved input contracts

Legacy `results` arrays and monthly `months -> factors -> quick_research` summaries are accepted.
A simple producer summary is:

```json
{"study_id":"library-screen","status":"succeeded","results":[
  {"period":"2026-01","role":"development","bar_interval":"15m",
   "factor_code":"library.F1","factor_version":"v2","library_release":"native-v10",
   "prediction_horizon":"1d","metrics":{"mean_rank_ic":0.04,"rank_ic_ir":0.2,
   "quantile_spread":0.001,"factor_coverage":0.98,"mean_rank_turnover":0.12,
   "rank_ic_positive_fraction":0.6,"timestamps":31}}
]}
```

Provide distinct `index_key` values for repeated specifications, or bind factor versions/releases
and dimensions so the generated keys are unique. Source metadata must describe the actual
observations; report generation does not establish formula, point-in-time or statistical validity.
`period_start` / `period_end`, when used for native diagnostic aggregation, are explicit timezone
aware `[start,end)` bounds. A range label alone does not trim source observations.

For larger library batches, `quick-research-batch/v1` accepts `defaults` plus `entries`, each with
`metadata` and one of `results`, `result_table`, or `tables`. `result_table` is a saved aggregate
Parquet; `tables` maps `ic`, `quantile_returns`, `coverage`, `turnover` to native diagnostic
Parquets. Every table descriptor supplies a relative `path`, `sha256`, optional `bytes` and
optional exact column `filters` (native diagnostics). Explicit filters must isolate one factor,
interval and horizon. Symlinks/path traversal cannot escape the bundle root. No arbitrary code or
source discovery runs. A sealed entry displays unavailable metrics without opening its tables.

Native aggregation uses finite valid decision times for IC, Rank IC, unannualized mean/sample-SD
IR, positive-date fraction and Rank turnover; coverage is sum(valid factor)/sum(eligible).
Top-minus-bottom uses complete extreme-group pairs only and requires explicit `quantiles` (2–20).
Duplicate quantile keys fail closed. Missing columns, absent metrics, zero/undefined SD and
non-finite numbers stay unavailable. The native producer hook creates the bundle automatically.

## Interpretation and bounds

`1d`, `6h` and explicit `horizon_bars: 24` retain their actual units; bare numeric horizons have
unrecorded units and display unavailable. A duration is never relabeled as bars. Raw Rank IC and
strategy-direction Rank IC/spread are separate columns; neither is inferred from the other.
Spreads are uncharged horizon label returns, not strategy profit; Rank turnover is not account
turnover; positive Rank IC dates are not a trading win rate. Missing metrics are never zero.

Limits: 100,000 result rows, 64 MiB input JSON, 96 MiB embedded payload, 16 GiB of explicitly
referenced source files, 100,000 source files, and 2,000,000 filtered rows per native diagnostic.
Oversized sources stop explicitly; do not silently truncate or enlarge budgets. Reports render at
most 1,000 DOM rows per page, with no remote scripts/assets. Source hashes and renderer/builder
hashes identify this derived view; they do not retroactively certify an undocumented old study.

Acceptance: [A50](../acceptance/A50.md). [中文](quick_research_reports.zh-CN.md).
