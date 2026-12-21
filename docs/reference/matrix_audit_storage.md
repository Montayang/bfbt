# Bounded Matrix audit storage

New reports use the [shared Event-style interactive workspace](matrix_reports.md).
Static physical audit pages remain the complete evidence surface. Both saved formats support
the unified research matrix-report-rebuild command without recomputing accounts.

New reviewed Fast Matrix/research tasks opt in with `matrix_missing_price: {audit_storage: {}}`.
New `portfolio-template --local-missing-price` choices use it by default. This is storage v2,
not a change to the `matrix-local-missing-price/v1` economic policy. Prices, fills, costs,
funding, stale severity and terminal holdings retain native accounting semantics.

Omitting the entire missing-price policy retains strict behavior. Omitting only `audit_storage`
retains legacy DataFrame output, serialized configuration, identity and cumulative limits.
Never edit a frozen configuration to upgrade storage; create, review and freeze a new task.
`bfbt research matrix-storage template CONFIG` prints a new expanded configuration without
changing its input. `schema` exposes all native fields.

Defaults are a shared 4 MiB encoded output buffer / 4,096 rows per kind, 16 MiB / 20,000 active
intervals, at most 1,024 clock ticks per working window, 10 GiB actual disk, 128 MiB minimum
free disk, 32 MiB checked metadata and 4,096 shards per part. Existing input/state/RSS limits
remain. Working windows shrink automatically to fit input limits. Legacy estimated audit/output
caps do not constrain disk-v2 logical observation counts. Serial candidates share the batch
disk ceiling; publication accounts for the source workspace plus its new copies/pages.

`resources.json` separates logical observations, physical records, real bytes, buffer estimates,
RSS and technical capacity status from economic qualification. Recent block rates drive ETA
and disk ranges with safety margins, not a guarantee. Publication records its own progress;
unreliable ETA is explicitly unavailable. A native capacity pause is recoverable at the last
verified commit and cannot be published as a successful result.

```bash
bfbt research matrix-storage status data/backtest/owned/workspaces/RUN_ID
bfbt research matrix-storage report-rebuild data/backtest/owned/runs/RUN_ID \
  data/backtest/owned/reports/NEW_VIEW --allow-write
bfbt research matrix-storage export data/backtest/owned/runs/RUN_ID \
  data/backtest/owned/exports/NEW_EXPORT \
  --max-observations 1000000 --max-disk-mb 2048 --allow-write
```

Reports have bounded summaries, sampled curves and complete static offline audit pages with
cursor ranges, previous/next links and partition indexes. Exact economic events are retained.
Coverage-only counts and held exposure are distinct; neither implies a loss bound. Dynamic
exposure ratios require the per-clock equity ledger. Saved-result rebuilds never retrain,
replay accounting or overwrite source artifacts. Explicit logical export streams through a
bounded disk index/merge and checks both event and context hashes; full expansion may dwarf
compressed storage and requires explicit observation/disk limits.

V2 workspaces verify committed shard bytes/hashes and checkpoints before resume. Incomplete
staging and orphan parts are retained and charged, never silently reused. Corruption is rejected.
There is no v1 checkpoint migration: preserve old failures and start a newly frozen run. Verified
saved predictions/data may be reused through their normal lineage contracts.

Only disk budget and free-space floor may receive a separately recorded resource revision,
under an exclusive workspace lock, without changing original economic/config identity:

```bash
bfbt research matrix-storage revise-budget data/backtest/owned/workspaces/RUN_ID \
  --disk-budget-mb 20480 --approved-by reviewer --reason 'approved owned disk allocation' \
  --allow-write
```

This does not bypass team admission or a batch ceiling. Original and revised budgets remain
auditable; other configuration changes require a new run. All write/execute/deployment authority
remains task scoped. Runtime integration remains management-owned.

See the [detailed Chinese guide](matrix_audit_storage.zh-CN.md), [format/API contract](../design/matrix_audit_storage.md),
[A53 evidence](../acceptance/A53.md) and [release checklist](../maintainer/OPERATIONS.md#fixed-release-adoption).
