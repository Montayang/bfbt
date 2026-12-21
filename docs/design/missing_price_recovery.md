# Event missing-price recovery (A46)

`automatic-missing-price/v1` is an explicit Event economic policy. It is not a data
repair policy and does not authorize downloads, research, or formal execution.

## Identity and compatibility

A new task enables `backtest.missing_price: {}` in its resolved configuration.
Defaults are a protection delay of 300 seconds, significant stale exposure above
20% of account equity, and significant continuous unobservability above 86,400
seconds. The effective protection delay is at least one base execution interval;
protection starts when the duration **exceeds** that delay. These are policy
parameters, not claims about economic significance below a threshold.

Omission retains historical behavior and canonical config identity. Never insert
this section into a historical config or rewrite an old run to change its result.
The policy participates in run/config identity; new checkpoints use
`a46-v2-state/v3`, retaining source/time, gap start, protection notification,
counters, pending exit trigger/planned times and priority. Legacy checkpoints
retain their codec and remain readable. Fast Matrix refuses this policy: queued
exits, stale state and protection are Event semantics.

## Execution and time

- Signals continue to use the existing complete-history, causal factor contracts.
  No bar is interpolated and no future missingness is used to select the universe.
- A missing real trade open blocks new exposure without redistributing its budget
  or replaying an expired entry later. Strategy reductions and closes enter the
  native risk queue. A reversal retains only its closing leg.
- Due and overdue exits remain pending without a real trade opening price. They
  retain original identity, trigger/planned times and priority. No position,
  margin or cash is released and no execution cost is charged while waiting.
- The first real executable opening price fills the remaining reduction once,
  using the existing adverse slippage and fee model. A delayed same-bar reference
  price cannot survive as an ideal fill price. Quantity always comes from the
  actual remaining position.
- Concurrent exits merge by strongest reduction and highest priority while
  preserving the oldest pending identity. Escalations are separate gap audit
  facts. An existing pending exit prevents new risk in that symbol. Portfolio
  triggers have per-symbol event identities so different recovery times remain
  unambiguous in the standard risk/trade linkage.
- Once a continuous gap exceeds the protection delay, `data_gap_exit` requests a
  full close and pauses additional account risk until observability recovers.
  The notification remains distinct even when merged into an existing exit.
- The base execution clock advances independently of trade rows, including empty
  slices and entire empty worker chunks. Risk clocks advance on their own grid;
  missing risk ranges are never evaluated as synthetic flat OHLC. Source
  observability is checked every base bar, even for a slower risk clock.

Execution starts on an aligned UTC risk/base grid; the risk interval must be a
multiple of the base interval. Explicit execution start/end bounds are required, including any configured fill
or future tail. The application passes the same bounds to memory and worker
execution. Clock length is capped by the existing per-slice input budget; this
policy does not replace bounded workers with full-history collection.

## Valuation, funding and terminal state

A54 corrects Event funding clocks independently of the gap policy: only actual per-contract
events or independently evidenced per-contract obligations are due. Source-only absence is
not completeness or a zero fee. Funded checkpoints use a separate v6 codec carrying this gap
state as before; old funded checkpoints cannot resume across that change. See
[per-contract funding](../reference/event_funding.md) for causal price and boundary ordering.

At each valuation event use a real contemporaneous mark, then real trade price,
then the previous trusted price. Store the actual source timestamp and staleness.
Opening execution notionals still use real trade opens. No future close enters an
earlier event and no valuation fallback grants permission to trade. Mark risk
requires real mark ranges; trade fallback cannot substitute for that risk source.

Known funding rates continue to apply during gaps. A missing funding mark uses
only valuation evidence already available at the funding event, with a separate
estimated-price audit. Missing rates retain the independent explicit funding
policy and warnings; a price gap never implies a zero rate. BFBT's existing
funding input contract supplies event times; this policy does not invent an
exchange funding calendar when the complete event dataset is absent.

At the terminal clock leave unfillable positions and exit intentions on the
books using the last trusted valuation. `succeeded` describes technical
publication; `missing_price.json` independently states research limitations and
impact classification. Never claim a clean liquidation. Ordinary gaps do not
stop other symbols. Invalid OHLC, duplicates, identity conflicts, exhausted
budgets, missing trusted starting valuation and non-positive equity still fail
closed; no catch-all exception is converted to success.

## Audit and publication

`missing_price_events/v1` is an opt-in schema extension; the original v1 artifact
set and events/v3 fingerprint remain frozen. It records skipped instructions,
waiting/delayed exits, source/time/staleness/exposure of valuation fallbacks,
funding estimates, unobservable risk windows, protection/escalation and terminal
open positions. `audit_id` is deterministic. The table is included in chunk
outputs, audit identity, immutable manifests and private Catalog registration.

The summary reports event counters, maximum stale account exposure/equity,
maximum continuous unobservability, affected position observations / all held
position observations, pending exits and technical-versus-research status. This
ratio is a time/symbol observation measure, not a count of distinct traded coins.
English and Chinese reports expose the summary and preserve every gap audit row
in curve navigation, alongside every trade, risk and position-change event.
Stale flat equity is explicitly qualified and must not imply an observed absence
of drawdown or intrabar risk.

Protection, terminal unfillable holdings, stale exposure above the configured
fraction, or long continuous unobservability cause `significant_impact`; other
unobservable/delayed paths are `missing_price_limited`; isolated valuation
fallbacks are `data_warning`. These classifications do not guarantee conservative
bias or equality to a complete-market counterfactual.

## Verification scope

Synthetic offline acceptance: `tests/acceptance/test_acceptance_46_missing_price.py`.
No real market-data run, live account, long capacity run or deployment is needed
for these contracts. See [A46](../acceptance/A46.md) for current execution evidence.
