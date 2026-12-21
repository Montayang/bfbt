# Research update and compatibility

[简体中文](research_update.zh-CN.md) · [Changelog](../../CHANGELOG.md#unreleased)

This guide covers the unreleased changes through [A60](../acceptance/A60.md).
The Python distribution still declares 0.1.0. Record the Git revision and the matching lock
when comparing results. Use the [installation guide](../../README.md#installation) for a fresh
environment. The runtime lock now includes NumPy, scikit-learn and CVXPY.

## Choose the question first

| Question | Entry point | Evidence |
|---|---|---|
| Which factors order future returns? | [Quick Research](quick_research_reports.md) | Compare the same universe, dates, bar size and horizon. Distinguish missing observations from zero. |
| Does a model improve on equal weights? | [Multifactor research](multifactor_research.md) | Compare rolling out-of-sample forecasts from equal weights, OLS and Ridge. Training excludes labels unavailable at the cutoff. |
| Does a simple mapping survive costs? | [Fast Matrix](matrix_reports.md) | Review a fixed portfolio mapping and compare costs, turnover and exposures. This baseline is optional. |
| How does the strategy trade? | [Event](../design/event.md) | Review execution, sizing and exits. Freeze a finite experiment and select the candidate before opening independent confirmation. |

Existing strategies can go directly to Event. With saved signals, use
`bfbt agent strategy` or `bfbt research strategy`. Choose `periodic_rank` for periodic
rebalancing, [`buffered_rank` or `cohort_rank`](rank_templates.md) for retention or staggered
expiry, or `conditional_fixed` and `conditional_trailing` for entry conditions with different exits.
The optional [risk allocator](risk_allocation.zh-CN.md) currently supports `periodic_rank` only.
It uses historical observations available at the decision time and records constraints,
fallbacks and executed holdings. Model coefficients alone do not specify positions.

## Reuse results without changing them

- Rebuild a [Quick report](quick_research_reports.md), [multifactor report](multifactor_research.md)
  or [Matrix report](matrix_reports.md) from verified saved artifacts into a new directory.
  Keep the page directories and relative links to the original evidence when sharing offline.
- For new local-gap Matrix plans, review `matrix_missing_price.audit_storage: {}` before freezing.
  The legacy format remains available when omitted. Preserve earlier checkpoints in their original
  environment. A [capacity pause](matrix_audit_storage.md) is distinct from economic eligibility.
- Event now processes [funding](event_funding.md) at each contract's actual event timestamps.
  Source events alone do not prove completeness. Do not resume a funded checkpoint from before
  this change under the new policy. A missing rate may leave an unresolved cost.
- Simplified cross margin remains the default. [Isolated margin](../../configs/backtest_event.example.yaml)
  requires liquidation and complete base mark bars. Freeze leverage, maintenance and penalty rates.
  The scenario does not model every exchange tier or automatic deleveraging mechanism.

## Separate prediction market research

`bfbt agent prediction schema` describes the [five-minute BTC study](prediction_btc_5m.zh-CN.md).
It uses local round outcomes and Share order books, with frequency and one-sided ask-band rules.
The Chinese report separates execution, fees and delayed payout. It measures drawdown on realized
profit and loss. There is no live feed, order client or automatic promotion to trading.
