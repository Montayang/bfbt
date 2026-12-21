# Architecture decisions

## Event isolated margin (A60, 2026-12-17)

Margin ownership is independent of sizing and stop policy. Each net symbol retains its own
initial collateral and settled funding. Mark surveillance runs on the base clock and preempts
discretionary exits. See the [accounting contract](../design/event.md). The public name is
Event. Historical serialized versions, IDs and Python imports stay compatible.

## BTC 5m trigger isolation (A59, 2026-12-16)

A discriminated configuration keeps rolling probabilities exclusive to frequency v1. The
single-side band tests a current, executable offer directly and requires zero historical rounds.
The lower bound never constrains a price improvement after triggering. The shared delayed
fill and payout ledger releases only credited cash. Side, bounds, clocks, budget and the input
digests (including round-specific fees and delays) are covered by the plan. The original
frequency configuration receives no new serialized defaults.

## Shared risk allocation, template-owned permissions (A57, 2026-12-03)

Risk estimation and convex allocation are shared components. Templates define permitted adjustments;
v1 binds periodic_rank only, retaining conditional/cohort holding contracts. Scores select candidates,
not presumed expected returns. Solve at the causal decision snapshot and freeze target weights;
future opening prices only affect native execution. Invalid inputs/numerical errors are reduce-only,
including price drift; only proven infeasibility advances exposure tiers. Native Event remains the sole
cash/position/funding/risk arbiter. v7 serializes bounded pending targets and actual numerical versions
bind identities; omitted legacy fields/serialization stay unchanged. Researcher reports distinguish
estimated target risk, frozen-model actual risk and realized outcomes. No automatic live promotion.

## Researcher report consolidation (A57, 2026-12-04)

Expose three human entries: review, native Event and comparison. Allocation summary/list/detail
stay inside the same offline Event HTML: streamed generation, 25-row client pages and one selected
JSON detail parsed at a time, retaining every decision. File size still grows with full evidence;
no arbitrary-duration browser capacity claim follows. Comparison reuses the Quick table language,
filters/search/raw numeric ordering, metric groups and explicit same-phase equal-weight deltas.
Keep independent confirmation authorization/freeze/one-shot ledger and immutable machine JSON;
embed its human conclusion in final Event, never a fourth standalone HTML. Historical manifests
remain readable, saved rebuild makes new full Event views and never rewrites original artifacts.

## Shared presentation, native evidence (A55, 2026-11-20)

Matrix and Event share report CSS, tabs and chronological chart components; each retains
its native evidence semantics. Matrix reference prices/notional changes are not relabeled
as Event matching or invented position valuations. All changes/ending positions and audit
intervals remain reachable in bounded offline pages. Curve sampling does not discard audit.
Saved rebuild verifies both historical formats without reconstructing an account, preserves
old artifacts, binds renderer hashes and atomically publishes a separate derived directory.
No engine/config/checkpoint migration follows from a presentation upgrade.

## Per-contract actual funding and independent obligations (A54, 2026-11-17)

Funded Event defaults to supplied `(symbol,time)` events; a union of source timestamps
cannot establish obligations for unrelated holdings. Independent obligation evidence must be
scoped, hashed, versioned and causal, not inferred from future events or current fundingInfo
intervals. The current normalizer's interval metadata lacks historical effective dates.
Unknown fees and estimated causal prices are separate from actual zero rates and completeness.
The original implementation's close-funding-before-close-risk order is preserved; older design
prose is corrected. Sparse per-block inputs and finite evidence state feed native accounting,
not Matrix. Omitted config stays serialization-compatible; funded run identity and checkpoint
v6 prohibit cross-semantic continuation, while old codecs/artifacts stay readable.
See [usage/API](../reference/event_funding.md) and [A54](../acceptance/A54.md). Runtime rules,
resources, deployment and old-task handling remain management-owned.

## Matrix economic policy versus evidence storage (A53, 2026-11-16)

Keep `matrix-local-missing-price/v1` accounting unchanged while introducing explicit
`matrix-audit-storage/v2` and `matrix-gap-checkpoint/v2`. Omitted new fields retain
legacy serialization/identities. New reviewed templates select bounded disk references
for audit, returns and fills; no consumer silently materializes complete history.
Only identical consecutive background/held valuation states merge; actual pending,
holding and execution context is retained. Critical events are exact, and logical
cursor/event/context hashes remain separate from physical file hashes/layout identity.
Atomic progress is the commit boundary; orphans are retained and charged, corruption
rejected, capacity pauses distinguished from economic qualification. Explicit disk-only
resource revisions preserve frozen config with separate approval evidence. Old failed
v1 tasks need new reviewed identities, not cross-version checkpoint injection.
See [format and consumer contract](../design/matrix_audit_storage.md) and
[A53 evidence](../acceptance/A53.md). Existing runtime admission/leases and management
ownership remain unchanged; A51/A52 are retained from the previous version.

This file summarizes durable choices that must survive across sessions. Detailed contracts remain
in `docs/design/` and `docs/reference/`.

## Engine roles

1. Quick Research computes factor diagnostics such as Rank IC, quantile spread, coverage, and Rank
   turnover without simulating an account.
2. Fast Matrix performs constrained, columnar portfolio research for conventional cross-sectional
   target schedules. It produces research artifacts, not formal strategy truth.
3. Event maintains chronological account, position, risk, and rolling state. It is the formal
   engine for path-dependent strategies and terminal run artifacts.
4. V1 remains readable and regression-compatible but is not the default new-strategy interface.

Unsupported Fast Matrix behavior fails closed or is explicitly promoted to Event; it must not be
silently approximated.

Fast Matrix multi-candidate execution prepares each market input once, keeps only non-zero candidate
holdings, and recurses at the union of rebalance and funding boundaries. Complete intervals between
those boundaries are valued jointly. This changes batch complexity and control depth, not economic
semantics: each candidate retains independent cash, costs, funding, audit rows, checkpoint, identity,
and result hash equivalent to its standalone execution. Dense worst-case arithmetic remains
`O(candidate × time × symbol)`; the practical sparse case scales with active holdings.

## Time and causality

- All intervals use UTC left-closed/right-open semantics.
- Factor availability, Rank, decisions, fills, risk triggers, funding, and valuation have explicit
  clocks. Future bars must never enter an earlier decision.
- Next-bar-open execution and intrabar conflict policy are part of the strategy identity.
- Point-in-time universe membership and missing-bar handling must be explicit and auditable.

## Low-memory execution

- Event formal full-market runs use chronological chunks with bounded warmup and serialized
  state checkpoints.
- Resume must be economically equivalent to continuous execution.
- Worker memory gates and staged publication are correctness constraints, not optional tuning.
- Reusable analysis and signal snapshots are immutable and content-addressed; cache reuse must not
  change economic output.

## Identity and artifacts

- Dataset snapshot, resolved configuration, factor version, source state, dependency state, and
  economic result jointly determine run identity.
- Successful and failed terminal artifacts are immutable. Revisions receive new IDs.
- Reports are deterministic views built from artifacts and may be rebuilt outside an immutable run.
- Display downsampling cannot delete trades, position changes, or risk events from audit navigation.

## Data subsystem scope

- Data acquisition/preparation and research/execution are separate paths joined only by immutable,
  verified DatasetSnapshots; an engine must never download or silently repair inputs while running.
- BFBT targets a local-first data preparation subsystem that one researcher can maintain. It stays
  in the same repository and process boundary until multiple independent consumers or continuous
  service operation create evidence for a split.
- The next data phase organizes existing Archive/REST, Raw, normalization, quality, Catalog,
  resampling and point-in-time capabilities behind a requirement, side-effect-free plan,
  recoverable preparation job and readiness result. It does not replace those components.
- On-demand bounded preparation is preferred to retaining every market, period, interval and
  feature. Enterprise schedulers, clusters, a universal feature store and permanent online services
  are not architectural goals.
- Futures trades/aggregate trades and derived second bars require a separate demand-backed data and
  execution contract; generic duration parsing alone does not make them supported inputs.
- DE-v1 planning is a pure local observation: it cannot create the workspace, contact a source, or
  select a floating/latest version. Network acquisition and local mutation are distinct recorded
  action classes and both require explicit approval.
- Historical contract state fails closed. A current public `exchangeInfo` snapshot may be used only
  when the requirement explicitly accepts that limitation, which remains in readiness evidence.
- DE-v1 uses one four-step recorded job (`acquire_raw`, `normalize`, `publish_snapshot`,
  `readiness`) and resumes succeeded steps by plan hash. This is the data-specific first slice of a
  future shared job service, not a competing general scheduler.

## Strategy research governance

Multifactor prediction is an optional research module, not another account engine.
One pooled coefficient vector is fitted per causal rolling block; equal-weight, OLS
and fixed-alpha Ridge share feature-valid cohorts, clocks and scoring identities.
Time-local cross-sectional normalization never depends on future labels. OLS uses a
rank-aware minimum-norm solve; Ridge's penalty is defined against mean loss.

Human-reviewed portfolio rules are a separate downstream object: baseline → review or
adjustment → frozen configuration → existing portfolio targets → Fast Matrix. Accepting
the baseline is a valid decision; rebalances run automatically inside a frozen research
round. Review does not authorize execution. Changed rules produce new frozen identities.
Static portfolio construction is reused without invoking V1 accounting. Model snapshots,
signal provenance and the final empty liquidation snapshot remain traceable through the
existing TargetSchedule/Matrix identities. A47 does not replace A43's later human Event promotion.

- Quick Research rules may be versioned and automated.
- Fast Matrix has no universal automatic promotion rule; the user reviews its reports and chooses
  candidates and Event overlays.
- Event strategy acceptance is manual economically, while technical correctness remains covered by
  shared contracts and acceptance tests.

## Agent and showcase boundary

- Natural language is translated into a versioned ResearchIntent before deterministic application
  code is invoked. Unresolved economic ambiguity fails closed.
- The public Showcase entry is a self-guided report tour: Quick Research, Fast Matrix, and Event
  Engine reports are the primary product surfaces. A selected multi-run comparison is an optional
  evidence case, not the repository's main product preview or a required fresh-checkout path.
- The bounded showcase implements this contract for a curated result-query scenario; it is not a
  general no-code Agent service and never embeds arbitrary code execution.
- Showcase pages are deterministic derived views of verified immutable artifacts. They may compare
  runs and derive opening margin from audited notional/leverage, but cannot rewrite result truth.
- Public hosted report examples are byte-for-byte copies of generated, self-contained language
  variants after path/secret/network-reference screening. They contain no datasets or mutable run
  directories, and their labels must preserve the underlying research/formal-run distinction.
- Dirty source provenance, data warnings, and authorization action classes are presentation facts,
  not details the renderer may suppress.
- The general Agent API begins at a strict `AgentResearchIntent`; natural-language interpretation is
  supplied by the integrating Agent and remains reviewable. BFBT does not embed a model vendor or
  accept generated shell/Python as a research specification.
- Authorization is capability-specific, expiring, and bound to one exact workflow-plan hash.
  Acknowledging semantic or cost warnings does not authorize network, data writes, research, Event,
  tests, or Git unless the matching action is separately granted.
- Novel formula factors use the bounded causal expression language. The parser never calls
  `eval`/`exec`; rolling state is per symbol and continuous segment, gaps reset history, and future
  lags are structurally impossible.
- Fast Matrix promotion is a human artifact, not an Agent ranking decision. Event evidence must
  retain the selected `fm-*` identity in resolved configuration.
- Agent explanations are data products: each fact, qualification, or warning cites admitted
  evidence hashes. Free-form prose cannot become workflow truth without those references.

## Public identity and languages

- The public brand is the standalone name **BFBT**. Its public descriptor is “an auditable research
  and backtesting framework for crypto perpetual futures”; distribution, import namespace, module
  entry point, and CLI use `bfbt`. No pre-release `bianbt` compatibility package is retained.
- Third-party venue names may appear only as factual compatibility or data-source references, not
  as part of BFBT's product name or in language that suggests affiliation.
- User-facing surfaces call the chronological formal engine the **Event Engine**. Internal module,
  configuration, schema, and compatibility identities may retain `v2`; they are implementation
  contracts and must not leak into README, guides, Showcase copy, or generated report headings.
- The historical `bianbt.*` Arrow metadata namespace is frozen as part of v1 wire-schema and run
  fingerprints. Brand migration must not invalidate immutable evidence by renaming those keys.
- English is the default repository and generated-report language. Human-facing HTML also publishes
  an independent Simplified-Chinese sibling. Machine-readable identities and evidence are not
  translated or duplicated.
- HTML localization may translate visible text and JavaScript presentation string literals, but it
  must preserve JavaScript syntax, JSON payloads, CSS, preformatted code, and machine-readable
  evidence byte-for-byte. Executable or literal blocks must not pass through HTML text-node regexes.
- Public Markdown entry points follow the same convention: the unsuffixed file is English and an
  independent `.zh-CN.md` sibling contains Simplified Chinese. This includes the documentation map,
  no-programming Agent guide, beginner tutorial, user manual, custom-factor tutorial, and Showcase
  guide.
- BFBT is independent from Binance and has no affiliation, endorsement, sponsorship, or financial
  relationship with Binance. This disclaimer must remain visible in the public front door.

## Packaging, releases, and extensions

- End-user and CI environments install hash-locked dependency sets before installing BFBT with
  dependency resolution disabled. `pyproject.toml`, the bootstrap input, both locks, and their
  exact `uv` generator version form one verified contract.
- A release is an owner-controlled `vMAJOR.MINOR.PATCH` tag whose version matches package metadata
  and dated bilingual changelogs. CI verifies the tag, full supported-Python matrix, wheel/sdist
  contents, and checksums before publishing one GitHub Release.
- GitHub Releases are the authoritative downloadable packages. PyPI stays disabled until Trusted
  Publishing and a protected release environment are configured; long-lived upload tokens are not
  an accepted shortcut.
- Dependency and GitHub Actions updates are review-only. Actions are pinned to immutable commit
  SHAs, and neither Dependabot nor another bot may auto-merge a dependency change.
- The supported external extension surfaces are the versioned causal expression contract and
  documented CLI/schema/artifact protocols. Reviewed in-repository factors are source
  contributions; arbitrary Python plugin discovery and internal monkey-patching are not public APIs.

## Versioned Event missing-price recovery

`automatic-missing-price/v1` is an explicit new-task policy, never a global change
to historical configs. Valuation fallback and execution permission are separate:
only a real trade open drains a delayed exit, while a causal mark/trade/prior
valuation can maintain the account. Missing symbol risk inputs are unobservable,
not synthetic flat bars. A bounded base clock advances through whole-market gaps;
source gaps can cause a distinct protective exit and account risk pause. Pending
reductions preserve their oldest identity and strongest priority/quantity, with
merges separately audited. Technical publication and qualified research status
are distinct. The optional artifact schema and v3 checkpoint codec retain the
legacy omission contracts. See [A46 design](../design/missing_price_recovery.md).


## Matrix-local gaps and report derivation (A48/A49)

Matrix's explicit `matrix-local-missing-price/v1` is independent of Event's risk
policy. Absence never creates fill permission, a target, a redistributed allocation
or free capital. Pending reductions retain the oldest identity and strongest
absolute goal; true recovery open precedes fresh risk. Whole-market gaps advance
only the account clock. Funding uses explicit symbol/time facts and optional
independent obligations, never a guessed universal fee grid. Technical success and
research data limitations are separate. Legacy omission identities stay unchanged.

New gap-policy candidates are serial and share whole-batch caps; they do not inherit
A41's shared-boundary performance claim. Input, preflight, state, output and audit
row/byte/RSS bounds remain part of correctness. Versioned parts/checkpoints bind
exact source and environment; Event promotion removes the Matrix-specific policy.

Regression reports consume recorded full-scope metrics, not averaged per-fold R²
or sampled errors. Complete residual bins and bounded scatter are display evidence;
no training or holdout opening occurs in rendering. Derived `mfr-*` reports verify
source hashes and never overwrite immutable studies. Missing historical diagnostics
stay unrecorded; verified Matrix linkage is optional and never fabricated.

## Quick report publication (A50)

Quick diagnostics remain pure computation; saved-result publication automatically builds one
shared bilingual interactive view. Factor libraries and batch jobs adapt saved metrics or the
native four diagnostic tables, never fork an HTML generator. Rebuilding reports writes new
content-derived collections and preserves original artifacts. Units and raw/direction metric
bases remain explicit; missing/non-finite/sealed values never become zero.

## Signal strategy core and management boundary (2026-11-11)

The [v1 development plan](../design/signal_strategy_research_v1.zh-CN.md) adopts the user's
new workflow position: Fast Matrix is a fixed economic probe within prediction research;
all concrete strategy and trading-parameter experiments use Event. A benchmark is evidence,
not an automatic pass/fail promotion gate. Existing Matrix capabilities and old artifacts
remain compatible; this plan does not change their implemented behavior.

Rules and allocation share one frozen strategy definition. State-dependent actions must use
actual candidate account state and existing Event arbitration; no independent account engine
or precomputed stateful order stream is introduced. Agent operations must call standard
applications, with versioned discovery, planning, jobs and evidence. The v1 Matrix-only
promotion contract remains historical; A51 selects real Event research
candidates for independent confirmation without fabricated Matrix identities.

The [runtime integration contract](../design/signal_strategy_runtime_integration.zh-CN.md)
requires an environment adapter to existing member/task policies and real admission leases;
no second scheduler, unconditional shared writes or hardcoded member/release list is introduced.
Faithful owned-task adapters and ordinary direct Event remain supported. Accepted external
factor runtimes are distinct from the native factor registry. Runtime documentation/template
updates belong to the management handoff, using narrow concurrent-edit-safe changes and old-data protection.

A51 implements saved native signal adapters, versioned rule recipes, bounded native Event decision
policies/checkpoints, finite Event experiments, actual Event selection and independent confirmation.
`bfbt agent strategy` and `bfbt research strategy` share one application surface. Its optional Matrix
benchmarks freeze a common mapping rather than optimizing trading patterns.

The deployment operator controls membership, local policy and resource admission. Core supplies task-local paths and borrowed actual lease
interfaces, never a second management system. Site documentation and deployment checks are a handoff,
not actions this development session should perform. See A51 and the management reminder.


## Buffered rank / cohort ownership (A52)

Two named templates avoid hidden reinterpretation of the legacy periodic/conditional contracts. Preserve old serialization identities by excluding new fields for legacy templates. Cohorts record bounded actual quantities and expiry, never independent cash/PnL accounts; native net fills, fees, funding, missing-price arbitration and risk remain authoritative. Opposing cohorts are skipped rather than manufacturing simultaneous symbol-side accounts. Overdue exits pause entry; one rolling record is the hard overhead bound. Expose all mechanics in strategy sheets, capability examples and immutable cohort ledgers. New state uses v5; legacy v4 output stays identical.
