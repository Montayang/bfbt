# Buffered ranks and fixed-horizon cohorts

Two additional Event templates use existing signals, account economics, costs, risk and standard Agent operations. No optimizer or alternate scheduler/account engine is introduced.

`buffered_rank`: freeze `entry.threshold`, explicit `buffer_exit_quantile >= entry.threshold`, `rebalance`, equal/score weighting and total position cap. Retain actual incumbents inside their directional exit band, then fill vacancies from the entry band. Missing/pending incumbents retain actual allocation and capacity; absent signals never synthesize a liquidation. Ties use symbol and tail counts are max(1,floor(n*q)); LONG wins overlapping tails. Opposing old holdings must flatten before a new side enters. Ordinary target weights can rebalance; this is not fixed-quantity holding.

`cohort_rank`: freeze `rebalance`, explicit `cohort_count`, `cohort_positions`, weighting and total position cap. Holding duration is rebalance times count. Allocate gross/count per new batch using account equity at entry; unbuilt slots remain cash. Successfully allocated quantities stay fixed until fill-clock maturity, subject to native risk/constraints. Repeated same-side symbol lots share actual net positions; internal renewal does not fabricate trades or costs. Skip new opposite-side allocations, missing openings and excess capacity without redistribution or later replay.

At a normal maturity a new batch may replace the expiring batch. At most count+1 batch records are retained; an overdue unfilled expiry pauses further entries. Pending reductions are native Event obligations. Reconciliation assigns actual quantities to unexpired older lots first, then retains any residual expired exposure; thus reductions consume expired, then newer active lots. Native symbol risk applies to the aggregate account holding, not separate per-batch accounts. Never revive stopped batches. End-of-run holdings remain marked and disclosed.

Example: daily batches, count5, ten names per batch, equal weights, total capacity60 reserves one rolling batch of names without adding a sixth budget. A lower total cap is permitted and may skip allocations. This is a configuration example, not performance evidence.

The standard strategy sheet records all mechanics. Trial `cohort_ledger.parquet`/`.csv` records per-batch symbol quantity changes with born/due times. Ledger timestamps are observations; native trade artifacts remain the source for exact fills. All Event trades, position changes and risk events remain auditable. Standard discovery supplies bilingual names and ready-to-configure example objects; standard parameter experiments accept the three new parameters and retain human selection and independent confirmation.

Old three-template payloads/identities and v4 checkpoints remain unchanged. New rank-template state uses explicit v5 encoding. Do not resume old work in a changed environment. Task roots, private caches, real borrowed admission and resource budgets are unchanged. See [Chinese tutorial](rank_templates.zh-CN.md).

The cohort ledger is not an independent per-batch NAV. Native aggregate costs/funding/economics remain authoritative; observed quantities may reconcile within a few float ULPs so numerical dust does not create ghost overdue cohorts.
