# Local missing prices in Fast Matrix

For new target-weight research, explicitly freeze this **Matrix** policy:

```yaml
config_version: v2
engine: {backend: fast_matrix, purpose: research}
run: {start: '2026-01-01T00:00:00Z', end: '2026-02-01T00:00:00Z'}
matrix_missing_price:
  audit_storage: {}
```

These fields supplement a complete valid backtest configuration. Omission keeps
historical strict behavior. Never put Event's `missing_price` into Matrix.
`portfolio-template --local-missing-price` prints an opt-in reviewed baseline;
existing frozen portfolios must not be edited. New choices need a new draft/review/freeze.

Missing new risk is skipped once and stays cash; missing reductions wait for the
first real opening price, without losing real holdings or occupying imaginary cash.
Last valuation is not a fill. Frozen holdings consume gross/margin budget. A
terminal gap preserves open positions and publishes a qualified result.

The independent funding policy accepts explicit symbol/time obligations via
`--funding-schedule` on `matrix-run` or `portfolio-draft` when
`matrix_missing_price.funding_event_schedule: explicit_obligations` is frozen.
That Parquet contains `symbol,funding_time`; it must come from independently
admitted facts, not an invented global settlement grid. Missing expected rates
remain unconfirmed by default; set `funding_rate_missing: error` to fail instead.
With `source_events` only the supplied rows are admitted and completeness is not
independently verified. All these objects must enter the exact market identity.

Use chunked execution and owned task output/workspace roots. Reviewed execution
and the Matrix CLI persist gap workspaces beside research outputs under
`workspaces/matrix/`; exact reruns resume verified parts. Do not resume a historical
strict/Event checkpoint under the new policy or a changed source/environment.

New templates explicitly enable [bounded disk audit v2](matrix_audit_storage.md):
4 MiB shared write buffer, separately bounded active state and a 10 GiB actual-disk
budget, with existing input/state/RSS gates. Serial candidates share the batch disk
ceiling. Omitting `audit_storage` retains the legacy cumulative limits (250,000
output/fill rows, 500,000 audit rows / 64 MiB estimated audit bytes). Those legacy
limits do not constrain v2 logical observations. Capacity failure never truncates
economic evidence; synthetic validation is not a promise of real-market capacity.

Read `missing_price.json`, the full missing-price audit and terminal holdings before
interpreting equity. Unknown funding is excluded from provisional equity, not
asserted to be zero. Affected notional/equity is not a loss bound. Event promotion
preserves provenance but requires a separate Event economic policy.

See [the execution contract](../design/matrix_local_missing_price.md) and
[A48 acceptance](../acceptance/A48.md).
