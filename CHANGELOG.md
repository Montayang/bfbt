# Changelog

[简体中文](CHANGELOG.zh-CN.md)

BFBT keeps a behavior-oriented changelog. Release dates use UTC.

## Unreleased

### Research workflow and compatibility (A46–A60)

- Added causal rolling multifactor forecasts, paired comparisons, prediction diagnostics and reviewed portfolio mappings. Quick reports now support offline filtering, sorting and saved-result rebuilds.
- Added saved-signal Event experiments, five strategy templates, explicit human selection and independent confirmation. Periodic rank can use risk and cost constraints. The runtime now includes NumPy, scikit-learn and CVXPY.
- Added bounded local missing-price handling, partitioned Matrix audit storage and shared interactive Matrix/Event navigation. Verified reports can be rebuilt in separate directories.
- Fixed false funding gaps across contracts on different schedules. Added optional isolated margin, liquidation and separate fill and ledger cost displays. Simplified cross remains the default.
- Added separate offline BTC five-minute prediction studies for frequency and one-sided ask-band rules.
- Review the [upgrade guide](docs/reference/research_update.md) before reusing results. Keep legacy Matrix audit and pre-change funded Event checkpoints in their original environments.

### Added

- Controlled Showcase contracts, ResearchIntent semantic freeze, and action-class boundaries.
- Read-only `bfbt doctor` and verified `showcase inspect/build/prepare` workflows.
- Multi-period static presentation, cost/risk/provenance qualifications, and opening-margin paths
  derived from immutable runs.
- A39 offline acceptance, presentation assets, and public contribution/security documentation.
- Independent English and Simplified-Chinese HTML artifacts plus the A40 public-release contract.
- Hosted, self-contained English and Simplified-Chinese examples for all three report layers.
- Joint Fast Matrix candidate execution with state-boundary interval valuation, sparse holdings,
  A41 equivalence coverage, and a reproducible offline benchmark.
- DE-v1 research-data requirements, side-effect-free bilingual plans, resumable recorded
  preparation, exact snapshot readiness, and minimal lineage with A42 offline acceptance.
- General supervised Agent contracts, causal expression factors, semantic/cost preflight,
  plan-bound grants, resumable evidence hand-offs, human promotion, and A43 acceptance.
- Hash-locked runtime/development environments, offline release-contract tooling, tag-triggered
  GitHub Release automation, reviewed dependency updates, bilingual release/extension policies,
  and A44 acceptance.

### Changed

- Public product naming now treats BFBT as a standalone brand with a venue-neutral
  crypto-perpetuals descriptor; Binance appears only in factual support and data-source references
  alongside the existing non-affiliation disclosure.
- Added independent English and Simplified-Chinese no-programming guides for using a deployed BFBT
  system through a supervised external Agent, and separated that path from the terminal tutorial.
- Added an idempotent Ubuntu setup helper and expanded the no-programming guides from Linux server
  selection through installation, Agent workspace connection, readiness, and research use.
- The hosted Event example now uses the clean-source, 1x-leverage May run, and all hosted report
  language selectors retain consistent right-aligned machine identifiers.
- The root README now describes the A01–A40 architecture, implemented capabilities, bounded
  Showcase, and explicit exclusions.
- Brand, Python distribution, import namespace, CLI, and repository links migrated completely to
  BFBT/`bfbt`; English is the default public entry point with separate Chinese documents.
- Public contribution, security, changelog, documentation-map, and Showcase-preview surfaces use
  English-first presentation with linked Simplified-Chinese counterparts where applicable.
- The README research architecture now uses dedicated static English and Chinese editorial diagrams
  with a vertical hierarchy and an explicit human decision gate.
- Python 3.10 compatibility now uses an explicit `StrEnum` fallback and `timezone.utc`, matching the
  declared interpreter floor and CI matrix.
- Report localization preserves executable JavaScript, embedded JSON, CSS, and preformatted code;
  the public README and Showcase tour link directly to the corresponding hosted report language.
- Fast Matrix batch research now prepares the market once and values all candidates jointly between
  rebalance/funding boundaries while retaining independent identities, costs, funding, and audits.

## 0.1.0

- Standalone repository baseline.
- Quick Research, Fast Matrix, Event Engine, bounded-memory recovery, immutable artifacts, and
  interactive audit reports.
