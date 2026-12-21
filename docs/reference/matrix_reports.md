# Fast Matrix interactive reports

[简体中文](matrix_reports.zh-CN.md)

New Matrix reports share the Event stylesheet, curve workspace and tab navigation.
Both storage formats and standard direct, batch, frozen-portfolio and optional strategy
benchmark publication use this renderer automatically. Agents should use these producers
instead of writing session-specific HTML.

A56 adds compact header/qualification, stacked KPI labels/values and non-overlapping mobile
toolbar groups. The analysis view keeps one primary ledger link; frozen configuration,
identity and complete audit links are grouped in Details. Metadata omitted from the mobile
hero remains in complete metrics/configuration.

Analysis supports hover/click, start/end/worst-drawdown navigation and previous/next
rebalance or position-change navigation. Strategy tabs explain factors, execution and
allocation. Details expose identities, metrics, complete paged native rebalance records,
ending positions and qualifications.

Recorded fill times remain distinct from associated valuation times, including milliseconds.
Changed-symbol panels show native before/after notional, target weight, reference price and
costs. Reference prices follow Matrix accounting, not Event matching semantics.
An unloaded rebalance at a curve point does not establish that the portfolio was empty.
Event-only risk panels are omitted. Missing per-symbol valuations, unrealized PnL, ranks
or ending snapshots are not fabricated from targets. New in-memory publications additionally
save the actual checkpoint and warnings for display; engine state codecs/economics are unchanged.

## Saved-result rebuild

Both formats use this command with complete RUN and NEW_VIEW paths:

    bfbt research matrix-report-rebuild RUN NEW_VIEW --allow-write --max-output-mb 1024

Python API:

    from pathlib import Path
    from bfbt.application.matrix_reports import rebuild_matrix_report

    manifest = rebuild_matrix_report(
        Path("data/backtest/owned/research_runs/fm-XXXXXXXXXXXXXXXXXXXXXXXX"),
        Path("data/backtest/owned/reports/NEW_VIEW"),
        allow_write=True,
        max_output_mb=1024,
    )
    report = manifest.parent / "report.en.html"

The existing research matrix-storage report-rebuild delegates to this application.
Study reports use verified saved results for both storage formats and retain old flat child
links as local redirects. Rebuild requires report-write permission, verifies sources before
and after streaming, and checks renderer fingerprints. It runs no factor/model/account
and never resumes a checkpoint.

Outputs must be new directories under data/backtest. Historical runs/reports/manifests and
frozen settings are preserved. Failures retain incomplete staging evidence rather than
publishing success. Derived manifests use matrix-derived-report/v2, source SHA-256,
renderer source fingerprints and a streaming files.jsonl inventory.

Reusing an existing run ID preserves its original report. Request a new derived report to
upgrade presentation for that result.

## Offline and resource contract

Renderer: matrix-report/v5-compact-workbench. Compatibility report.html is English; explicit
English and Simplified Chinese siblings retain language across links/navigation.
Open directly without a server, external assets or local JSON fetch.

The curve keeps at most 600 regular samples plus terminal/worst drawdown and this page's
associated valuation points. Each rebalance page has at most 200 records and approximately
128 KiB encoded records. All changes and nonzero ending positions are retained in pages,
including timestamp groups spanning boundaries. Full physical audit intervals/context are
retained without dense expansion; oversized indivisible records have a separate 32 MiB gate.
Single-file Parquet uses bounded batches, and partitioned tables stream without full collection.

Rebuild defaults to a 1 GiB new-output cap, explicitly selectable within 1–10,240 MiB.
Partitioned inputs additionally retain native publication disk/free-space budgets.
Readable pages are included in the new report tree; raw Parquet/index download links reference
verified source files relatively. Preserve that relationship when moving outputs, and share
side directories as well as the main HTML. Full economic histories need not be copied for display.

Standalone render_matrix_research_report supports small self-contained views; larger results
must provide report_root or use standard publication/rebuild. It fails explicitly rather than
silently truncating trades. Technical completion, funding/data limits, unclosed positions and
economic usefulness remain distinct. Shared presentation does not confer Event capabilities or
confirmation. A51/A52 strategies, A53 storage/recovery, A54 funding and engine identities/codecs
remain unchanged.

Acceptance: [A55](../acceptance/A55.md).

Layout and real-browser acceptance: [A56](../acceptance/A56.md).

Presentation upgrades do not waive exact source/environment checks for checkpoint resume.
Runtime integration, fixed-version deployment and member tasks remain management-owned.

The same follow-up fixes the reproduced mobile toolbar overlap in Event. Both profiles
use the corrected common group layout; Event presentation identifies itself as
a56-report/v20-responsive-toolbar.
