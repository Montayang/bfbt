# Explore BFBT

[简体中文](README.zh-CN.md)

This is a self-guided tour for someone exploring BFBT from a fresh checkout. It is not a
presentation script. Start with the published reports, then follow the wider workflow: data
preparation, factor inputs, optional multifactor predictions, reviewed portfolio rules, Matrix
research and Event formal simulation. Each output answers a different question.

> BFBT uses public historical market data only. It does not connect to an exchange account or
> place live orders. Backtest results are not investment advice or a promise of future returns.

## Published report examples

| Component | Example report | Question it answers |
|---|---|---|
| Quick Research | [Open the real report](https://montayang.github.io/bfbt/reports/quick-research.en.html) | Does a factor's cross-sectional ranking contain useful information? |
| Fast Matrix | [Open the real report](https://montayang.github.io/bfbt/reports/fast-matrix.en.html) | How does a selected portfolio path behave after turnover, fees, slippage, funding, and valuation? |
| Event Engine | [Open the real report](https://montayang.github.io/bfbt/reports/event-engine.en.html) | What happened to the account, positions, fills, margin, and risk events through time? |

![Published Quick Research, Fast Matrix and Event report previews](../docs/assets/three-layer-reports.svg)

These historical examples cover three output types, not the full architecture. A local
[multifactor study](../docs/reference/multifactor_research.md) adds rolling coefficients, predictions,
model comparisons and an independent report. Its portfolio hand-off records baseline rules → human
acceptance/adjustment → frozen configuration before using the existing target builder and Matrix.
There is no hosted multifactor example linked here. See the
[component overview](../docs/design/architecture.md) for data, control and audit facilities.

### 1. Quick Research

Start here when evaluating a factor. The report focuses on Rank IC, quantile returns, coverage,
and turnover without simulating an account. Use it to compare candidates and reject weak or
unstable ideas cheaply.

The hosted example compares 12 registered factors across 13 evaluated series and 1,638 research
results, including a separately labelled July holdout.

Look for:

- whether the configured trading direction agrees with Rank IC;
- whether quantile behavior is ordered rather than driven by one bucket;
- whether coverage is broad enough across symbols and time;
- whether turnover makes the signal implausibly expensive.

### 2. Fast Matrix

Newly generated reports share Event curve interaction, rebalance navigation and tabs.
Hosted examples remain historical; use [saved-result rebuild](../docs/reference/matrix_reports.md) for new views.

Send retained signals into portfolio research. Portfolio rules create the targets; Fast Matrix
evaluates those targets with rebalancing, fees, slippage, funding, mark-price valuation, exposure and equity. Its searchable
index compares research runs; each detail page explains one exact configuration.

These remain research results. The user decides which candidates deserve a formal backtest.

The hosted example is one selected research run. Its negative net return is retained deliberately:
the report demonstrates cost-aware evaluation rather than presenting a cherry-picked profit claim.

### 3. Event Engine

Use the Event Engine for the formal backtest, especially when results depend on chronological
state such as trailing exits, risk priority, rolling margin, or interrupted-run recovery. Its
report connects headline performance to the exact fills, position changes, risk events, settings,
data version, and source fingerprint.

The checked-in hosted example identifies immutable May run `a17-ca0c6d168e37c07b06239452`.
Its independent English report links the curve to the complete fill, position and risk evidence.

## A practical exploration path

1. Install BFBT and confirm that `bfbt --help` and `bfbt doctor` run locally.
2. Follow the [beginner tutorial](../docs/guides/beginner_tutorial.md) to download a small public
   dataset and produce a first formal report. No API key is required.
3. Open the report in a browser and trace one trade from the equity curve to its position and risk
   evidence.
4. Use the [user manual](../docs/guides/user_manual.md#13-fast-matrix-portfolio-research) to explore Quick
   Research and Fast Matrix on versioned local data.
5. For joint signals, use [multifactor research](../docs/reference/multifactor_research.md), inspect
   OOS prediction evidence, then review/freeze the portfolio rules before authorizing Matrix.
6. Compare outputs by their question: prediction ability, portfolio economics and formal execution
   are separate evidence. The general Agent recorded route does not yet insert multifactor stages.

Useful discovery commands:

```bash
bfbt research list-factors
bfbt research preview --help
bfbt data plan --help
bfbt research multifactor --help
bfbt research matrix-run --help
bfbt research study-report --help
bfbt run --help
bfbt report --help
```

All generated data and reports remain under `data/backtest/` and are excluded from Git.

## Optional verified case study

The file [`r5_t4_h2_rolling_202605_202607.json`](r5_t4_h2_rolling_202605_202607.json) defines an
additional three-month evidence case. It can verify and compare three already-completed local runs,
but those large market-data and run artifacts are intentionally not stored in this repository.
Therefore it is not the default path for a new user.

If those exact runs are already available locally, inspect them without writing output:

```bash
bfbt showcase inspect \
  --spec showcase/r5_t4_h2_rolling_202605_202607.json
```

Or verify them and build the bilingual derived comparison page:

```bash
bfbt showcase prepare \
  --spec showcase/r5_t4_h2_rolling_202605_202607.json
```

The generated page belongs under `data/backtest/showcases/`. It is a case-study view of existing
evidence. It does not generate new predictions or replace the full research workflow.
