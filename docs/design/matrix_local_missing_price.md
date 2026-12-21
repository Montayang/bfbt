# Versioned local gaps in Fast Matrix

Implemented contract: `matrix-local-missing-price/v1` (A48). This is target-schedule
accounting, not an Event risk-exit engine. Historical omitted configurations keep
A41's dispatch, identities and strict behavior. Event's policy remains separate.

## Admission and clocks

An explicit `backtest.matrix_missing_price: {}` requires `v2`,
`engine.backend: fast_matrix`, `purpose: research` and a frozen UTC execution
period. It cannot coexist with `backtest.missing_price`. The risk evaluation
interval is the base account clock; chunk boundaries and the right-open end must
align. Empty-market blocks advance that clock without creating OHLC or signals.
A reviewed multifactor handoff includes its already-frozen entry/liquidation tail;
it never extends that tail merely to find a closing price.

The complete configuration, target identity, declared complete market identity,
policy engine generation, exact Git/source fingerprint, Python and dependency
fingerprints identify each run/checkpoint. Changed inputs/policy/source/environment
are not a compatible resume. The caller must bind ALL market/obligation objects to
the supplied market identity; reviewed portfolio files additionally bind byte hashes.

## Deterministic accounting

| Condition | Action |
|---|---|
| Missing open, no position or target | Aggregate absence on the admitted schedule symbol axis; continue. This is not full-universe/PIT coverage certification. |
| Missing real open for an increase | Skip that increase once, retain cash; no replacement, reweighting or later stale entry. |
| Held with missing trade price | Keep quantity and average cost. Use currently available preferred mark, trade, or last trusted valuation; disclose source/time/age. |
| Missing real open for reduction | Retain an absolute quantity goal, oldest signal/due time and strongest reduction. Never reverse or increase through that queue. |
| Recovered real open | Execute due reductions before fresh scheduled targets, even outside rebalance times, with actual gap PnL, fee and slippage. |
| New contradictory target while missing | Merge reductions toward the smallest absolute remaining quantity, preserve oldest identity; later increases cannot cancel an overdue reduction. Opposite opening risk is skipped, not queued. |
| Terminal gap | Keep unfilled position and pending reduction at the frozen end; publish qualified evidence without a fictitious close. |

A fresh executable target at a recovery/rebalance boundary may increase again
AFTER the overdue reduction: it has a fresh signal, unlike a queued stale entry.
Reversals execute their reduction and opening legs separately. Their additive
PnL/cost/turnover equals the strict no-gap economics; audit row count may differ.

Frozen holdings consume actual valued exposure and margin. Executable reductions
run before additions. Additions are scaled DOWN together if frozen exposure or
reserved capital/margin leaves insufficient room; missing allocations are never
redistributed. The target gross budget uses frozen pretrade equity; the leverage
budget reserves explicit cost buffer and additive transaction costs. Target net
exposure is a target, not an extra undocumented hard limit. Unsupported stateful
constraints continue to fail capability planning. Nonpositive equity, invalid
prices, null/duplicate keys and broken checkpoint accounting remain hard failures.

## Funding and valuation

Settlement uses explicit **symbol/time** events, without assuming a common 1/4/8h
exchange grid. A settlement at a clock boundary applies before fresh opening
trades; events inside a bar use only prices already available at that event.
Known event mark is preferred; otherwise the last causal observation is used and
its provenance/age is audited. A later close never prices an earlier fee.

`funding_event_schedule: source_events` admits only supplied settlement rows; its
completeness is NOT independently verified and is explicitly qualified. To expose
omitted expected rates, freeze `explicit_obligations` and supply a separately
versioned `funding_schedule` with `symbol,funding_time`. Missing source records at
those obligations become unconfirmed events, independently per symbol. No universal
settlement schedule is inferred. Duplicate/invalid obligations fail closed.

`funding_rate_missing: retain_unconfirmed` retains unknown obligations without
silently declaring zero fees; equity is provisional and reports disclose excluded
unknown fees and corresponding notional. `error` is an explicit alternative frozen
at review. An absent entire funding stream fails because obligations cannot be
inferred. Funding disabled remains an explicit economic choice, never a repair.

## Resources and recovery

Projection/time/key filters precede bounded collection and sorting. Target preflight
joins at most 1,024 necessary keys at once; each market/mark/funding scan is gated
before materialization by the configured per-block row limit. Schedule/pending/
position/clock/return/fill/audit limits and an audit byte budget prevent unbounded
state, including empty/full-market gaps. RSS gates remain active. Output tables
are bounded by explicit whole-run caps; exceeding a cap fails, never truncates an
economic history or silently changes the requested period.

Chunked execution writes verified Parquet parts and JSON checkpoints to an owned
workspace under a fixed-inode writer lock. Progress commits atomically after a
complete part. Resume verifies every committed part and its exact identity; orphan
parts remain evidence. State carries cash, quantities/cost, causal price provenance,
pending reductions, unknown fees, impact counters and the monotonic audit cursor.
Interrupted results cannot be published as successful runs.

The new policy uses serial bounded candidate execution; it does not claim A41's
shared-boundary acceleration. Candidates share ONE output/audit/RSS budget, not a
multiplied per-model allowance. Legacy A41 joint execution remains unchanged.

## Publication and interpretation

New runs include `missing_price.json`, `checkpoint.json`, `environment.json` and
`tables/missing_price_audit.parquet`. The report retains every audit row and shows
technical success separately from completed / data-limited / severe-data-impact
research status. Severity uses actual held valued exposure and duration; missing
coin count alone is not a severity rule. Exposure is not a loss upper bound.

Reports show original targets, actual fills, retained positions, skipped notional,
delayed fee/times, valuation age/source, maximum affected exposure/equity,
affected holding-observation fraction, terminal pending positions and unconfirmed
funding. Ordinary gaps need no repeated user decision after this policy is frozen.
A material research choice still requires concrete held-exposure/fee evidence.

Event promotion removes this Matrix policy and keeps the source `fm-*` identity.
Event's own missing-price/risk policy must be frozen separately. No old task,
checkpoint, DatasetSnapshot, source market file or immutable result is migrated.
