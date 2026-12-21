# Current project state

Updated 2026-12-17. See the [architecture](../design/architecture.md) and
[per-release evidence](../acceptance/). The most recent change is [A60](../acceptance/A60.md).
Git and installation receipts determine what is actually checked out and deployed.

## Working routes

- Public market data → point-in-time universe and factors → Quick Research.
  [Reports](../reference/quick_research_reports.md) can be rebuilt from saved studies.
- [Multifactor](../reference/multifactor_research.md) compares equal weights, rolling OLS
  and Ridge. Freeze a reviewed portfolio mapping for optional Fast Matrix prediction research.
  [Bounded audit storage](../reference/matrix_audit_storage.md) and
  [interactive reports](../reference/matrix_reports.md) retain evidence with the original run.
- [Signal strategies](../reference/strategy_research.zh-CN.md) include periodic rank, fixed
  and trailing conditional entries, [buffered and cohort rank](../reference/rank_templates.zh-CN.md).
  [Risk and cost allocation](../reference/risk_allocation.zh-CN.md) supports periodic portfolios.
  Use Event for parameter trials and independent confirmation.
- [Event](../design/event.md) handles incremental sizing, costs, [per-symbol funding](../reference/event_funding.md),
  risk exits and chunk recovery. Cross remains the default. Isolated mode requires a frozen
  rate scenario and complete base mark bars. Use [the example](../../configs/backtest_event.example.yaml).
- BTC five-minute prediction studies run separately using [frequency and ask-band rules](../reference/prediction_btc_5m.zh-CN.md).
  A managed site may pin a separate release for these studies.
- [Operations](OPERATIONS.md) covers releases and immutable results.
  [Research registry](../research/registry.md) records research outcomes and limitations.
  [Showcase](../../showcase/README.md) contains published examples.

## Known boundaries

- Market-history downloads use public Binance archive/market-data endpoints; no authenticated
  trading endpoint is supported.
- Full exchange liquidation tiers, ADL, order-book queueing, and tick-level fills are outside the
  current execution model.
- Fast Matrix supports conventional target-weight paths and linear economics. Path-dependent risk
  state and event arbitration require Event.
- Minute-level full-market schedules can create very large target sets and extreme turnover; they
  require an explicit cost warning before execution.
