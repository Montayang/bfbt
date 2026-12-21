# BFBT

[![Offline tests](https://github.com/Montayang/bfbt/actions/workflows/tests.yml/badge.svg)](https://github.com/Montayang/bfbt/actions/workflows/tests.yml)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
[![License: MIT](https://img.shields.io/badge/License-MIT-2ea44f.svg)](LICENSE)

**An auditable research and backtesting framework for crypto perpetual futures.**

BFBT currently supports cross-sectional research on public historical market data for Binance
USDⓈ-M perpetual futures.

[中文说明](README.zh-CN.md) · [Documentation](docs/README.md) ·
[Explore the reports](showcase/README.md) · [Contributing](CONTRIBUTING.md)

> BFBT is an independent open-source research project. It is not affiliated with, endorsed by,
> sponsored by, or financially connected to Binance. It uses public historical market data only,
> contains no account client or live-order path, and does not provide investment advice.

A separate [BTC five-minute prediction study](docs/reference/prediction_btc_5m.zh-CN.md) uses local round outcomes and Share quotes. It has its own execution and payout rules.

## From research inputs to an auditable strategy

![BFBT research workflow from intent to immutable evidence](docs/assets/research-workflow.svg)

Quick Research, Fast Matrix and the Event Engine have distinct diagnostic, prediction-benchmark and
strategy-simulation roles. They work with data preparation, optional multifactor modeling, portfolio
rules, human decisions and shared evidence infrastructure:

| Component | What it does |
|---|---|
| Data preparation | Plans local coverage, prepares authorized public history, checks quality and publishes exact dataset snapshots. |
| Universe, factors and labels | Determines historical eligibility and causal factor inputs, with explicit availability and future-return timing. |
| Quick Research | Diagnoses factor IC/Rank IC, quantile returns, coverage and Rank turnover without an account simulation. |
| Optional multifactor research | Compares equal-weight, OLS and Ridge out of sample, retaining rolling coefficients, predictions and model/feature-set increments. |
| Portfolio rules and human review | Converts scores to holdings through existing selection/weighting rules: baseline → human acceptance or adjustment → frozen configuration. |
| Fast Matrix | Tests prediction economics through fixed simple mappings with explicit costs; it does not search trading strategies. |
| Strategy rules and allocation | Choose periodic, buffered or staggered ranks, or conditional entries with fixed or trailing exits. Periodic rank also supports risk and cost constraints. |
| Event Engine | Runs concrete strategies, parameter experiments and independent final confirmation through native accounts, fills, risk and recovery. |
| Agent and research controls | Supports reviewed intent, ambiguity/cost checks and separate authorization; multifactor studies add mature-label purge and frozen holdout evaluation. |
| Artifacts and reports | Preserves exact input/config/source identities, immutable results, recoverable work and evidence-linked reports. |

A typical route is **data → factor diagnostics / optional multifactor predictions → optional fixed Matrix
baseline → rules and allocation → human review and freeze → Event experiments → human selection →
independent Event confirmation**. Existing strategies can still use direct Event; legacy reviewed
portfolio-to-Matrix interfaces remain compatible. See [strategy research](docs/reference/strategy_research.zh-CN.md)
for the standard Agent surface and natural-language examples.

Portfolio rules produce weights; model coefficients describe factor contributions.

The multifactor route has [dedicated commands and review records](docs/reference/multifactor_research.md).
It is not automatically inserted into the general Agent's recorded stage sequence. Read the
[architecture overview](docs/design/architecture.md) for the full component map and boundaries.

## Upgrading an existing study

See the [unreleased changes](CHANGELOG.md#unreleased) and [upgrade guide](docs/reference/research_update.md).
Refresh the locked environment before running the new allocation tools. Matrix and Event can
rebuild views separately from the original results. Keep the original run directory and its
evidence links. Checkpoint compatibility depends on the engine, configuration and data identity.

## Explore the published report examples

BFBT is best understood through the reports it produces. Quick Research tests whether a factor is
worth pursuing, Fast Matrix evaluates selected portfolio paths after costs, and the Event Engine
turns a chosen strategy into a formal, trade-level backtest. The reports are complementary rather
than interchangeable. These three hosted examples illustrate part of the workflow; they are not
an exhaustive map of the system. Multifactor studies generate their own local parameter and
prediction reports, and portfolio review produces a frozen decision record.

![Quick Research, Fast Matrix, and Event Engine reports](docs/assets/three-layer-reports.svg)

Open the real, interactive report examples:

- [Quick Research: 12 factors and 13 evaluated series](https://montayang.github.io/bfbt/reports/quick-research.en.html)
- [Fast Matrix: one selected portfolio research run](https://montayang.github.io/bfbt/reports/fast-matrix.en.html)
- [Event Engine: one formal trade-level backtest](https://montayang.github.io/bfbt/reports/event-engine.en.html)

The [self-guided report tour](showcase/README.md) explains what each report answers, what to inspect,
and how to continue from a fresh checkout. These hosted pages are historical research examples,
not investment advice or promises of future performance.

## Implemented capabilities

- Binance USD-M USDT-margined perpetuals with 1-minute trade/mark bars, funding, and contract
  metadata.
- Immutable raw and normalized Parquet storage, quality reports, a DuckDB catalog, and versioned
  dataset snapshots.
- Point-in-time universes, causal factor/label timing, preprocessing, IC/Rank IC, quantile returns,
  and turnover diagnostics.
- Built-in momentum, reversal, volatility, volume, active-buy, Amihud, EMA, sampled-mean-ratio,
  registered GTJA191 factors, and source-pinned Qlib/`ta` trend-momentum factors.
- Local-first data requirement planning, resumable preparation and exact snapshot readiness.
- Rolling equal-weight/OLS/Ridge research with mature-label isolation, paired comparisons,
  per-block model snapshots, recoverable artifacts and independent bilingual reports.
- Human-reviewed portfolio rules and frozen configurations feeding the existing target builder
  and Fast Matrix; accepting the baseline is a valid review decision.
- Fast Matrix portfolio research with funding and mark-price valuation, costs, checkpoints, and
  comparable research results.
- Event Engine next-bar execution, explicit fees/slippage/funding, incremental sizing, leverage and
  exposure limits, fixed/trailing exits, rolling margin, and deterministic event priority.
- Event supports [isolated margin](configs/backtest_event.example.yaml) with mark-based liquidation,
  per-symbol collateral, explicit penalties and limited loss. Simplified cross remains the default.
- Bounded-memory full-market execution, atomic checkpoints, failure recovery, and continuous-versus-
  resumed economic equivalence.
- Immutable success/failure artifacts, source and dependency fingerprints, plus complete trade,
  position-change, and risk-event audit navigation.
- A general supervised Agent control plane with strict natural-language intent, semantic/data/cost
  preflight, plan-bound authorization, safe causal factor expressions, human Matrix promotion, and
  evidence-cited results. It remains model-vendor-neutral and local-first.
- Automated offline verification on supported Python versions, covering research, execution,
  recovery, reports, and immutable evidence.

## Installation

BFBT requires Python 3.10 or newer.

For a fresh Ubuntu 22.04/24.04 server, clone the repository and run the idempotent setup helper:

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/Montayang/bfbt.git
cd bfbt
bash scripts/install_ubuntu.sh
```

The [`scripts/install_ubuntu.sh`](scripts/install_ubuntu.sh) helper installs only local runtime
dependencies and creates ignored workspace directories. It does not download market data or start
a backtest. Runtime dependencies are installed from a version- and hash-locked environment;
installation fails instead of silently resolving different packages. Non-programmers should follow the complete
[server and AI Agent guide](docs/guides/ai_agent_guide.md).

For a manual installation on another supported system:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements/runtime.lock
python -m pip install --no-deps --no-build-isolation -e .
bfbt --help
bfbt doctor
```

Downloading real market history requires access to Binance public market-data services but no API
key. If an operator has already deployed BFBT with a server-connected Agent, start with the
[no-programming Agent guide](docs/guides/ai_agent_guide.md). For manual operation, use the
[beginner tutorial](docs/guides/beginner_tutorial.md), then the
[user manual](docs/guides/user_manual.md) for complete configuration and troubleshooting.
The external Agent turns the conversation into a reviewed intent; operators can inspect the
underlying [`agent_intent.example.json`](configs/agent_intent.example.json). Natural language never
becomes unreviewed execution.

## Reproducibility and auditability

- Every interval uses UTC left-closed/right-open semantics: `[start, end)`.
- Factor availability, Rank, decision, fill, risk, funding, and valuation clocks are explicit.
- Formal runs reject `latest`; they bind an exact dataset, resolved configuration, factor version,
  source state, and dependency environment.
- Successful and failed terminal artifacts are immutable. A revision receives a new alias and run
  ID instead of overwriting history.
- Display curves may be downsampled, but every fill, position-change timestamp, and risk event stays
  available in audit navigation.
- Path-dependent strategies use the Event Engine; Fast Matrix research results are never presented
  as completed formal backtests.

## Explicitly out of scope

- Exchange accounts, balances, credentials, private order streams, and live order placement.
- Full exchange liquidation tiers, ADL, order-book queueing, and tick-level fill simulation.
- Automatic Agent selection of Fast Matrix candidates.
- Direct execution of arbitrary LLM-generated Python, shell, or factor expressions.
- A built-in chat model, hosted chat UI, or unsupervised one-click research service. The general
  control plane is implemented, but a server-connected external Agent performs natural-language
  interpretation and invokes BFBT under explicit authorization.

## Human-readable output languages

Human-facing generated HTML is published as separate English and Simplified Chinese documents.
Machine-readable JSON, Parquet, manifests, hashes, and metric keys remain language-neutral and are
not duplicated. Compatibility entry pages default to English and link to the Chinese counterpart.

## Start here

- [No-programming AI Agent guide](docs/guides/ai_agent_guide.md): prepare an Ubuntu server, connect
  an Agent, describe research, authorize stages, and read evidence-backed results.
- [Beginner tutorial](docs/guides/beginner_tutorial.md): prepare public data and produce a first
  backtest report.
- [User manual](docs/guides/user_manual.md): commands, configuration, outputs, and troubleshooting.
- [Custom factor tutorial](docs/guides/custom_factor_tutorial.md): add and research a new
  cross-sectional factor.
- [Multifactor research](docs/reference/multifactor_research.md): rolling predictions, model
  comparisons and human-reviewed portfolio hand-off.
- [Architecture overview](docs/design/architecture.md): all major components and their roles.
- [Self-guided report tour](showcase/README.md): explore published examples and find the other outputs.
- [Documentation map](docs/README.md): architecture, data contracts, research records, and
  contributor references.
- [Release and dependency policy](docs/reference/open_source_release.md): locked installs,
  dependency updates, version tags, and GitHub Release artifacts.
- [Extension compatibility policy](docs/reference/extension_policy.md): supported factor and Agent
  integration surfaces, stability boundaries, and unsupported plugin behavior.

## License, contribution, and security

BFBT is released under the [MIT License](LICENSE). Development guidance is in
[`CONTRIBUTING.md`](CONTRIBUTING.md), the security boundary and private reporting route are in
[`SECURITY.md`](SECURITY.md), and behavior-level changes are tracked in
[`CHANGELOG.md`](CHANGELOG.md).

Unified offline Quick reports and saved-result rebuilding: [usage](docs/reference/quick_research_reports.md).
