# Operations and formal-run handling

## Fixed release adoption

Pin the full Git commit, dependency lock and permitted entrypoints. Check active jobs and
writer leases before switching. Keep immutable runs, old source identities, member rules,
data and credentials outside the change. Verify the managed entry and effective permissions
after deployment. Rebuild reports only from validated saved results into separate locations.
For incompatible changes, retain failed tasks and checkpoints and freeze new runs under fresh
authorization. See [Event](../design/event.md), [strategy integration](../design/signal_strategy_runtime_integration.zh-CN.md),
[Matrix storage](../reference/matrix_audit_storage.md) and [report rebuilding](../reference/matrix_reports.md).

## Offline prediction studies (A58 and A59)

Use the site's release-specific managed entry. Pin the selected checkout's actual Git commit,
runtime lock, rule and input hashes. A parallel release must preserve the original entry and
source for existing jobs and use the same member, writer and team locks. No grant transfers
across plans or releases. Single-side prices require no history and use the same round and
book files. Show the participant any scenario assumptions before execution.

Use [the BTC 5m contract](../reference/prediction_btc_5m.zh-CN.md) with local inputs.
Schema and plan are read-only. Only explicit research and write authority permit a frozen run.
A plan, a test or a deployment does not launch research. Managed use goes through the separate
site prediction entry and existing task writer, gate and lease. The runner binds the owning root
in the plan and publishes only in its research_runs. See [workflow](../guides/prediction_market_workflow.zh-CN.md).

## Optional risk allocation (A57)

Use the existing strategy entry, task writer and actual inherited leases. Prepare and pin daily risk
history separately. Optimizer requests require its exact manifest. Plans and v7 state bind numeric
library versions. Source or dependency mismatches require new frozen plans.
The [researcher workflow](../guides/risk_allocation_workflow.zh-CN.md) covers review, Event and
comparison. Allocation and final confirmation are inline in Event. Preserve old reports when rebuilding.

## Matrix layout upgrade (A56)

The v5 Matrix workbench fixes summary markup, compact responsive layout and evidence
placement; existing HTML still needs a separate saved-result view. A56 has focused and
real-browser [acceptance evidence](../acceptance/A56.md). Rebuild into a new directory and retain
the original evidence. Obtain separate authorization for any deployment.

## Matrix interactive report upgrade (A55)

Standard Matrix publication now uses the shared Event workbench automatically; no economic
configuration flag or engine migration is needed. Use research matrix-report-rebuild for
both saved formats, retaining old outputs. The legacy matrix-storage rebuild delegates to
the same application. Keep the full report side directory for offline use; raw download
links retain relative references to verified immutable source artifacts. Rebuild needs
report-write authority, not research execution. See [usage](../reference/matrix_reports.md).
Runtime adoption remains management-owned; do not rerun or restart member tasks for a UI upgrade.

## Event funding upgrade (A54)

New funded Event runs use per-contract source events by default; source completeness remains
unverified without independently scoped obligations. Preserve actual timestamps and terminal
boundary events when adapting inputs. Freeze optional evidence in `execution.funding.event_policy`,
not private wrapper arguments. Standard publication includes exact funding audit and qualifications.
Existing fundingInfo interval metadata does not prove historical validity. Old funded checkpoints
cannot resume under the new identity/codec; preserve old attempts and obtain new research execution
authorization before freezing a new task. Never replace raw funding with zero-filled/daily aggregates
to conceal old errors. See [funding guide](../reference/event_funding.zh-CN.md),
[A54](../acceptance/A54.md).

## Fresh Ubuntu deployment

The public no-programming path assumes a normal-user checkout on a 64-bit Ubuntu 22.04/24.04 LTS
server. After cloning the repository, `scripts/install_ubuntu.sh` creates or reuses the local
`.venv`, installs runtime dependencies, creates ignored `data/backtest/` directories, and runs the
read-only doctor. It may install missing `python3`/`python3-venv` packages through `sudo` on an
`apt`-based host; it must not overwrite an invalid existing `.venv`.

The helper does not configure an Agent vendor, download market data, execute research, start a
formal run, open a port, or create a background service. Those remain separate setup or authorized
actions. A server-connected Agent should use the repository as its workspace and `.venv/bin/bfbt`
as the executable. Never expose `data/backtest/` directly to the public internet.

## Local storage

All generated state is rooted at `data/backtest/` and ignored by Git:

```text
data/backtest/
├── datasets/
├── catalogs/
├── workspaces/
├── reuse/
├── runs/
├── reports/
├── research_runs/
├── research_studies/
├── event_studies/
├── showcases/
├── agent_jobs/
└── jobs/
```

Dataset snapshots and immutable runs are facts. Workspace files, caches, and rebuilt reports may be
derived from them, but must not be used to rewrite their identities or economic results.

## Formal backtest checklist

Before an authorized formal run:

1. Freeze strategy alias and revision.
2. Freeze dataset ID/version and exact UTC interval.
3. Confirm factor timing, Rank path, decision/rebalance clocks, and fill timing.
4. Confirm sizing, leverage, costs, funding, valuation, risk exits, and terminal handling.
5. Estimate turnover and expected fee/slippage drag; stop for confirmation when cost may dominate.
6. Validate local inputs and output identity without substituting `latest`.
7. Record the background job identity, log, and status file.

For long user-facing runs, launch the job and return control. Do not spend a session continuously
polling it. A later status request should read the recorded status/log and verify completed artifact
manifests before reporting success.

## Reports

- A run-directory report is part of the immutable run when included in its manifest.
- A display report under `reports/` may be deterministically rebuilt from verified artifacts.
- Every curve report with trade artifacts must expose every fill and every position-change timestamp.
- Strategy-family parent reports may index multiple immutable child reports but must not merge their
  identities.
- New human-facing HTML publishes `*.en.html` and `*.zh-CN.html`; the compatibility `*.html` path is
  the English document. JSON, Parquet, manifests, hashes, and metric keys remain language-neutral.
- Existing immutable runs are not rewritten merely to add a language file. Rebuild language variants
  under `reports/` or another derived-output root after verifying the original manifest.

Showcase pages under `showcases/` are derived presentation views. They must verify every selected
immutable run before reading metrics, display source/warning qualifications, avoid absolute machine
paths and remote assets, and never write inside `runs/`. Rebuilding a showcase does not authorize a
research run or formal backtest.

## Supervised Agent jobs

Agent workflow state is recorded under `data/backtest/agent_jobs/` and remains untracked. An Agent
first creates a side-effect-free plan from a complete `AgentResearchIntent`; the plan does not
authorize execution. Every mutating stage requires an unexpired grant bound to the exact plan hash
and action class.

The A43 v1 recorded route is Data preparation → Quick Research → Fast Matrix → human promotion → Event →
evidence summary. Completed stages may be resumed across sessions only after their evidence hashes
are revalidated. Fast Matrix selection remains a human decision, and Event evidence must name the
selected Matrix source run. Long authorized operations follow the same background-job rule as
formal backtests: launch the recorded job, return control, and inspect it only after a later status
request.

The Agent surface never authorizes model-generated shell/Python, account access, credentials, live
orders, or silent expansion from research into a formal Event run. See
`docs/design/agent_workflow.md` and `docs/acceptance/A43.md` for the exact contracts and gates.

## Multifactor research operations

`bfbt research multifactor plan` is read-only. Panel publication and research execution
are explicit separate operations; `run` requires both research and write approval.
Published `mf-*` artifacts are immutable; exact resume uses verified complete folds under
`workspaces/multifactor/` and a fixed-inode workspace lock. Runtime RSS observations are
kept outside stable result artifacts under that workspace's `runtime/<run_id>/` tree.

The portfolio hand-off uses `portfolio-template`, `portfolio-draft`, `portfolio-freeze`,
optional `portfolio-schedule`, then separately authorized `portfolio-matrix-run`.
Human acceptance/adjustment, final config hash, real-open readiness, costs, model-block
mapping and an explicit terminal empty target snapshot are retained. Changed frozen
configurations fail closed. Do not write review records into an old immutable study.
Holdout opening requires a pre-frozen study hash and an explicit evaluation operation.
See [the reference](../reference/multifactor_research.md) for actual contracts and limits.

## Development workflow

1. Inspect `main`, upstream state, and the worktree.
2. With authorization for network synchronization, update local `main` without rewriting history.
3. Create a `codex/<task>` feature branch.
4. Implement only the requested scope and preserve unrelated work.
5. Run only the tests or checks authorized for the current task.
6. Review diff, artifacts, and documentation before any authorized commit/push/merge.

Never force-push, rewrite immutable results, or modify another system as an implied part of a
backtest task.

## Dependency and release operations

- Validate the committed dependency state offline with
  `.venv/bin/python scripts/release_tools.py check-lock`.
- Regenerating locks is a deliberate networked maintenance operation using the exact `uv` version
  in `requirements/lock-manifest.json`; review the complete diff and never edit a generated lock by
  hand.
- A release requires matching versions in `pyproject.toml` and `bfbt.__version__`, dated English and
  Chinese changelog sections, a clean merged `main`, and an owner-created annotated or signed tag.
- The tag workflow is the package/release gate; it does not create tags, publish to PyPI, download
  market data, or modify immutable research artifacts.
- Never move or delete a published release tag. Publish a corrective patch release and retain the
  original evidence. Full procedure: `docs/reference/open_source_release.md`.

## Missing-price policy for new Event tasks

Freeze `backtest.missing_price: {}` explicitly for the automatic v1 policy; do
not retrofit historical configs. An ordinary missing trade opening bar retains
an exit without granting a synthetic fill. Review `missing_price.json` and the
full gap audit table/report before interpreting results: technical publication
success can coexist with unfilled positions or unconfirmed fees. New policy
checkpoints retain price provenance, pending timing and data protection state.
See [the user policy](../reference/missing_price_policy.md) and
[the execution contract](../design/missing_price_recovery.md). This changes no
execution, test, network, Git or other-workspace authorization boundary.

## New Matrix policy and historical report rebuilds

Freeze `matrix_missing_price: {audit_storage: {}}` only for a new explicit Fast Matrix/research
configuration. Preserve the current team admission and memory rules; candidates
share one job/budget. A policy or source/environment change requires a new run,
not an edited historical checkpoint. Read the full audit, open positions and
unconfirmed fee limitations. [Matrix usage](../reference/fast_matrix_missing_price.md)
records bounds and recovery. Event retains a separate policy.

New choices use disk storage v2 by default. Omitting only `audit_storage` keeps old
DataFrame serialization and limits. Old v1 failed checkpoints are not migrated:
preserve them and freeze a new identity, optionally reusing verified saved predictions.
`bfbt research matrix-storage` provides native status, explicit disk/free-space budget
revision, bounded logical export and saved-result report rebuild. A capacity pause is
not economic qualification or a publishable success. Source workspaces and new report
copies count toward disk planning; retained orphan parts need explicit maintenance.
See [the storage guide](../reference/matrix_audit_storage.md). This implementation
does not change runtime admission/leases, member rules, memory or thread defaults.

`bfbt research multifactor report-rebuild` verifies an existing study and writes a
new derived `mfr-*` under an owned reports root. It requires report-write authority,
not a new regression/backtest. Keep old manifest/report bytes; do not rerun a model
merely for display changes. Optional Matrix links require verified source lineage.
See [A49](../acceptance/A49.md).

## Quick saved-result publication

Use `research quick-publish` / `research quick-report-rebuild --allow-write`, or the standard
`publish_quick_results` / `publish_saved_quick_diagnostics` producer APIs. See the
[contract](../reference/quick_research_reports.md). Rebuilds require report-write authority,
not authorization to recalculate factors. Existing `study-report` now publishes separate
new derived collections; preserve old report files and manifests. In managed workspaces,
keep output in the member's own task root and preserve existing resource admission.

## Signal strategy experiments (A51)

Use `bfbt agent strategy` / `bfbt research strategy`; see
[the reference](../reference/strategy_research.zh-CN.md). Freeze exact signals, rules, sizing, clocks,
costs, missing-price and terminal semantics before an Event experiment. Matrix is an optional fixed
prediction benchmark. Current plan/action grants cover a finite experiment, not independent final
confirmation or live activity. Long jobs start in the background and return without agent monitoring.

The runtime manager supplies approved task/read roots and existing admission leases. A controller's
canonical task writer is borrowed with its real descriptor; neither reacquire it nor take a second
slot. Native spawned Event workers retain lease descriptors. Failure stops the serial queue; explicit
resume preserves immutable attempts and committed checkpoints without changing resource limits.
Do not mutate old task records or deploy as a side effect of developing this module.
