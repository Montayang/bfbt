# Missing prices in Event runs

[简体中文](missing_price_policy.zh-CN.md)

For a **new** Event task, freeze the automatic policy explicitly:

```yaml
backtest:
  config_version: v2
  missing_price:
    policy_version: automatic-missing-price/v1
    protection_after_seconds: 300
    significant_stale_equity_fraction: 0.2
    significant_unobservable_seconds: 86400
```

Merge this section into a complete configuration; it is not a standalone run
config. Omitting it keeps historical fail-fast behavior. A research plan or this
example does not authorize execution. Fast Matrix cannot apply this policy.

The engine skips unavailable entries, retains reductions and exits, and waits for
the first real executable open. Valuation may fall back without creating a fill.
After a long continuous gap it requests a distinct protective exit and pauses new
account risk. Funding continues under its separately frozen rate policy.

Review **Missing Price Impact** in either report language and
`missing_price.json`. Unfillable terminal positions remain open, and technical
publication success can carry research limitations. The audit navigation retains
every gap event. A stale flat curve does not establish low risk; protective exits
can change the economic path in either direction.

Full contract: [design](../design/missing_price_recovery.md).
