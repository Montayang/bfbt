# Per-contract Event funding

Event consumes each actual `(symbol, funding_time)` independently. One contract settling
does not create obligations for every holding. Corrected source-event semantics are the default
for funded Event runs, including omitted new policy. Serialized legacy configs remain unchanged;
the funded engine identity has a new semantic version so old funded checkpoints cannot resume.

```yaml
execution:
  funding:
    enabled: true
    missing_policy: error
    event_policy:
      policy_version: event-symbol-funding/v1
      event_schedule: source_events
      rate_missing: error
      price_missing: causal_last
      max_evidence_symbols: 100000
```

Source mode proves only that supplied events were processed. Missing whole-contract streams
and source completeness remain unverified; no record does not establish a zero fee. True zero
rates are valid. Null rates are unknown; `rate_missing` either fails or retains an unconfirmed
fee excluded from provisional equity. Non-finite/non-numeric rates, duplicate keys and invalid
nonempty event marks are rejected. Omitted policy maps legacy error to error and legacy
exclude/assume-zero to explicitly qualified unconfirmed fees, without deleting contracts or
creating zero-rate events. Explicit new policy takes precedence.

For independently evidenced obligations use `event_schedule: explicit_obligations` and a frozen
`obligations` object: absolute owned `data/backtest/*.parquet` path, SHA256, version, evidence,
UTC coverage bounds and symbol scope. Required Parquet columns are `symbol, funding_time, known_at`;
keys are unique and `known_at <= funding_time`. Evidence must be independently reviewed, not
inferred from future rates or gaps in the same source. Scope covers all held contracts and the
entire execution tail, including terminal settlement. Actual records must agree with the list.
Missing obligations are visited even if no contract has any observed event at that time.

Current `funding_interval_hours` normalization can copy a fundingInfo response onto historical
records. It is advisory metadata without proven historical validity, never a historical calendar.
Actual event precision is retained (milliseconds/microseconds); sub-microsecond values are rejected
rather than silently truncated. No fixed four/eight-hour grid or daily aggregation is introduced.

Opening fills precede interior events. Close-boundary funding precedes same-close risk fills
and next-open orders; initial-boundary funding precedes initial entry. This preserves existing
implementation order and corrects the older design prose. Coarse replay still processes each
event against its actual native holding; it cannot reconstruct unobserved intrabar position paths.
Use event mark first, then explicitly qualified causal valuation; never use a future bar close.
Missing price and missing rate have distinct errors/policies.

Direct, chunked, signal replay, parameter sweep and A51/A52 routes share the native implementation.
An explicit Event policy forces auto backend selection to Event. Native non-gap slices without
explicit execution bounds derive them from their actual market clock; explicit bounds must cover
that clock. Empty-market gap slices require explicit bounds, supplied by the standard applications.
Evidence lives in frozen config and run identity, not private wrapper arguments. Chunked inputs
are projected/time-filtered and row capped; sparse event cursors and bounded symbol evidence
avoid a dense market/calendar product. Existing resource supervision/admission remains.

`result.funding_events` holds exact events (DataFrame or chunked LazyFrame);
`result.result.diagnostics['funding']` holds cumulative qualification and cashflow. Native publication
adds hashed `funding.json` / `tables/funding_events.parquet` and bilingual report links. Observed
per-contract first/last source events do not imply an inferred schedule or source coverage end.
Audit schema `event-funding-events/v1` includes `source_event_present`. An unheld missing
obligation remains a source data gap; it does not manufacture a financially unconfirmed fee.

Funded checkpoint codec is `event-funding-v2-state/v6`, retaining nested native strategy/gap state.
Old codecs remain readable and unfunded output stays unchanged. Preserve old failed tasks and
artifacts; with new execution authorization, freeze a new task and reuse only verified matching
data/signals. Do not reuse aggregated/zero-filled funding as raw source or continue an old funded
checkpoint across this change. Delisting, unfillable exits and unknown fees remain qualifications.

See [detailed configuration and API](event_funding.zh-CN.md), [A54](../acceptance/A54.md),
and [release checklist](../maintainer/OPERATIONS.md#fixed-release-adoption).
