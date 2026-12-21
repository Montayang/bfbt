# Matrix bounded evidence contract (A53)

## Scope and identities

A53 retains the A52 rank templates and Event checkpoint format.
Matrix economic policy remains `matrix-local-missing-price/v1`.
Storage is `matrix-audit-storage/v2`; workspace and checkpoint are `matrix-gap-workspace/v2`
and `matrix-gap-checkpoint/v2`. Published manifests use `matrix-research-run/v2`, table indexes
`matrix-partitioned-table/v1`, audit records `matrix-audit-interval/v2`, ordinary ledgers
`matrix-economic-ledger/v1`. All versions are checked, not guessed from file names.

Legacy omitted storage stays omitted from dumps/identities. Old DataFrame paths, v1 manifests
and old published reports retain their contracts. No in-place migration or reinterpretation of
old failed checkpoints exists. A new source/config/environment needs a new frozen run.

Run identity retains full native source/config/input/environment identity, including frozen
storage/chunk knobs and normalized known symbol axis. Changing those knobs creates a different
run even if economics agree. Each logical row advances a deterministic SHA256 chain seeded by
`sha256(b'matrix-logical-rows/v1')`, over canonical JSON of the prior digest and normalized row.
The audit chain covers the legacy thirteen fields in exact cursor order. A second context chain
covers those events plus actual pending/holding/executable context. Returns and fills have their
own chains. Physical files/indexes use SHA256 over bytes, row counts, sizes and cursor ranges.

`matrix-logical-result/v2` combines the original checkpoint (without physical audit-storage state),
run ID, logical hashes/counts and context chain. Layout is not a substitute for logical identity:
same frozen identity and resumed history have the same final logical result; alternative chunk/
buffer configurations may have equal expanded audit/economics but different run IDs, run-id
columns and result hashes. File-byte equality across alternate layouts is not promised.

## Lossless intervals

Only `no_intent_missing` and `affected_valuation` observations may merge. The former concerns
known symbols without a current target, actual holding or pending exit; a pending obligation
never becomes background coverage. The observed missing-symbol set is retained in the original
detail plus the known-axis identity. The latter preserves symbol, quantity, valuation price,
source and visible time, pending target/oldest identity, actual holding cost, real opening and
mark availability. All non-derived legacy fields and actual context must agree to merge.

Records add inclusive `cursor_end`, `timestamp_end`, `observations`, `cursor_step`, `clock_seconds`,
`context_hash`, full `context_json` and physical `record_cursor`. The first observation has count
one and cursor step zero. A second observation establishes logical cursor stride; subsequent
ones require that stride and exactly one base-clock time step. Gaps, partial/discontinuous clocks,
state/price/source/pending/executable changes split records; there is no implicit minute count
from elapsed wall time. Staleness is reconstructed from timestamp minus visible price time.
Dynamic equity/exposure proportions remain in per-clock returns, never a frozen interval field.

Critical events close the same symbol's active interval and remain exact one-observation rows:
fills, skips, delayed requests/recoveries, funding settlements/unconfirmed obligations and native
terminal evidence are not sampled. Account math and native unsupported-risk rejection remain
authoritative; this storage change does not add new Matrix risk exits or delisting settlement.
Shared buffer limits can split otherwise identical intervals, without changing logical sequences.
An active tail is checkpointed across chunks; only the newest snapshot appears in a partial view.
Finalization closes it once, with no invented start/end events or repeated logical counters.

## Bounded transaction and recovery

The original account loop writes returns, fills and audit through one bounded transaction sink.
An output-buffer threshold flushes Parquet and releases the list; active interval state has a
separate cap and deterministic flush. Input windows shrink before collection, preserving the
original max-input-row/state/RSS gates. Working windows never replace the full economic interval.
Single oversized records, shard/metadata budgets and input blocks that cannot fit one clock
produce explicit capacity pauses. Metadata indexes have finite configured caps; this is not an
unbounded run-length collection disguised as streaming.

Each exclusive canonical workspace transaction writes a unique staging directory, fsyncs shards
and JSON, inventories hashes/sizes, renames its part and atomically replaces fsynced progress.
Only progress commits a checkpoint. Resume verifies all committed file inventory and audit
counter/version agreement before using the checkpoint. A part completed before progress commit
is an orphan, retained and charged; it is not overwritten or blindly adopted. Truncated/hash-
damaged committed parts are rejected. ENOSPC, quota, EIO and capacity failures preserve the last
valid commit. Only a task-owned 64 KiB emergency reserve may be removed to record pause evidence.
If even emergency reporting cannot write, the typed exception still identifies the workspace.

Original frozen budgets remain immutable. Explicit disk/free-space revisions bind the workspace
identity, approver and reason, have immutable history and use the same lock. They cannot revise
economic fields, buffer layout or a parent's batch ceiling. No other task files are deleted.
Resources distinguish actual bytes, logical events, physical records and estimated memory/legacy
audit volume. Execution ETA/disk ranges use up to sixteen recent low/peak rates with safety factors;
state changes may invalidate projections. Publication ETA is explicitly unavailable when unknown.
`capacity_paused`, incomplete execution and economic qualification are separate states.

## Consumer migration

| Caller | New contract |
|---|---|
| `run_fast_matrix`, chunked/direct gap entry | Explicit v2 dispatch to shared disk coordinator; supplied workspace owns continuation. Direct manual checkpoint/finalize-false is rejected for v2; use workspace plus `stop_after_chunks`. Legacy calls stay unchanged. |
| `MatrixResult` | `returns`, `rebalance_summary`, `gap_audit` are explicitly DataFrame **or** `PartitionedTable`; never an omitted audit. |
| `PartitionedTable` | Verified bounded `iter_batches` / `iter_rows`, physical `height`, separate `logical_rows`/hash/context hash/bytes. `collect` requires explicit row and decoded-byte caps; native consumers do not call it. Lazy `scan` is available for deliberate bounded queries, not automatic full materialization. |
| Serial candidate batch | Shared whole-batch actual disk ceiling and reserved earlier-workspace bytes. Capacity pause stops remaining candidates; no new parallelism. |
| Standard Matrix CLI / A47 / optional strategy benchmark | Pass owned workspace; new local-policy choices explicitly freeze v2. Old saved choices stay legacy. Capacity CLI responses use structured status / exit 3. |
| `MatrixResearchStore` | Publish/verify legacy v1 or partitioned v2. Copy in bounded blocks, index all tables, stream audit pages; do not concatenate final ledgers. Partial/paused executions cannot publish. Failed publication preserves verified source for retry and records its own pause. |
| Metrics / bilingual report | Streaming sums/compounding and bounded curve sample; full static physical audit pages and JSONL cursor ranges, exact event/interval JSON and underlying indexes. Legacy in-memory renderer explicitly rejects disk results and directs standard publication/rebuild. |
| Saved-result loader / verification | Check byte hashes, schema/counts and checkpoint/result/table identities. Default verification reads physical rows without logical expansion; explicit expansion checks every reconstructed logical row and both audit chains. |
| Report rebuild | Verify immutable v2 source, copy partitions and saved metrics, write a new derived manifest and offline pages; no factor/regression/account replay or target schedule collect. |
| Logical CSV export | Explicit new output, row/disk bounds, bounded Arrow reads, disk SQLite ordering, limited active merge heap and per-row writes. All legacy fields plus context retained; failure is incomplete, success requires final count/hash checks. |

Whole-run output, reports, exports and scratch remain under `data/backtest/`, untracked.
Runtime member slots, borrowed real leases, 6 GiB batch defaults/two-thread policy and public
admission remain external management responsibilities. No new scheduler, data rewrite, process
control, remote operation or runtime deployment is part of this implementation.

See [usage](../reference/matrix_audit_storage.md) and [current validation](../acceptance/A53.md).
