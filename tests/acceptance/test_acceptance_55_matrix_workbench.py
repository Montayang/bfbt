"""A55: interactive Matrix reports over immutable, bounded native evidence."""
from datetime import timedelta
import json
from pathlib import Path
import re
import shutil
import subprocess

import polars as pl
import pytest
from typer.testing import CliRunner

from bfbt.application.matrix_reports import rebuild_matrix_report
from bfbt.artifacts.matrix import MatrixResearchStore, MatrixArtifactError
from bfbt.cli import app
from bfbt.data.hashing import sha256_file
from bfbt.engine.fast_matrix.kernel import run_fast_matrix
from bfbt.engine.fast_matrix.partitioned import PartitionedTable
from bfbt.reports.locales import html_variants
from bfbt.reports.matrix import render_matrix_research_report, matrix_report_metrics
from bfbt.reports.matrix_workbench import build_matrix_report, ParquetRows, PAGE_ROWS, VERSION
from bfbt.reports import workbench
from bfbt.reports.renderer import _interactive_html
from bfbt.reports.research_study import render_factor_study_reports
from test_acceptance_34_matrix_research import _config, _schedule, _bars, START, UTC_MS
from test_acceptance_53_matrix_audit_storage import disk_run, v2
from test_acceptance_48_matrix_gaps import schedule as gap_schedule


def payload(page):
    return json.loads(re.search(
        r'<script id="interactive-report-data" type="application/json">(.*?)</script>', page, re.S
    ).group(1))


def data():
    config, schedule = _config(), _schedule()
    result = run_fast_matrix(schedule, _bars(), config=config, market_identity="a55-synthetic")
    return config, schedule, result


def build(root=None, **updates):
    config, schedule, result = data()
    args = dict(returns=result.returns, rebalances=result.rebalance_summary,
                metrics=matrix_report_metrics(result, schedule, config.model_dump(mode="json")),
                config=config.model_dump(mode="json"), checkpoint=result.checkpoint, root=root)
    args.update(updates)
    return build_matrix_report(**args)


def publish(tmp_path, disk=False):
    if disk:
        result = disk_run(tmp_path)
        config = v2()
        schedule = gap_schedule((0, {"A": .5, "B": -.5}), (2, {}))
    else:
        config, schedule, result = data()
    store = MatrixResearchStore(tmp_path / "data/backtest/research_runs")
    store.publish(result, schedule, resolved_config=config.model_dump(mode="json"), market_identity="a55",
                  research_context={"factor_code": "simple", "factor_description": "synthetic report"})
    return store, result


@pytest.mark.parametrize("disk", [False, True])
def test_native_publication_uses_common_workspace_and_complete_pages(tmp_path, disk):
    store, result = publish(tmp_path, disk)
    root = store.directory(result.run_id)
    source = (root / "report.zh-CN.html").read_text()
    for marker in ('data-report-target="analysis"', 'data-report-target="strategy"',
                   'data-report-target="details"', 'id="interactive-equity"',
                   'data-chart-action="next-trade"', 'id="snapshot-matrix-positions"',
                   'data-local-target="warnings"'):
        assert marker in source
    assert 'data-snapshot-tab="risk-events"' not in source
    assert 'data-local-target="risk"' not in source
    assert payload(source)["profile"] == "matrix"
    assert (root / "report.html").read_bytes() == (root / "report.en.html").read_bytes()
    assert (root / "rebalance-pages/page-000001.zh-CN.html").exists()
    manifest = store.load(result.run_id)
    assert any(p.path == "rebalance-pages/page-000001.zh-CN.html" for p in manifest.files.values())
    assert json.loads((root / "metrics.json").read_text())["report_version"] == VERSION
    assert json.loads((root / "metrics.json").read_text())["terminal_equity"] == result.checkpoint.previous_equity


@pytest.mark.parametrize("disk", [False, True])
def test_saved_rebuild_preserves_sources_and_never_executes_engine(tmp_path, monkeypatch, disk):
    store, result = publish(tmp_path, disk)
    root = store.directory(result.run_id)
    before = {str(p.relative_to(root)): sha256_file(p) for p in root.rglob("*") if p.is_file()}
    def forbidden(*a, **k):
        raise AssertionError("report rebuild must not run an engine or collect history")
    monkeypatch.setattr("bfbt.engine.fast_matrix.kernel.run_fast_matrix", forbidden)
    monkeypatch.setattr(PartitionedTable, "collect", forbidden)
    manifest = rebuild_matrix_report(root, tmp_path / "data/backtest/new-view", allow_write=True)
    report = (manifest.parent / "report.zh-CN.html").read_text()
    assert 'id="interactive-equity"' in report
    assert "synthetic report" in report
    assert {str(p.relative_to(root)): sha256_file(p) for p in root.rglob("*") if p.is_file()} == before
    evidence = json.loads(manifest.read_text())
    assert evidence["source_manifest_sha256"] == before["manifest.json"]
    for line in (manifest.parent / "files.jsonl").read_text().splitlines():
        record = json.loads(line)
        assert sha256_file(manifest.parent / record["path"]) == record["sha256"]


def test_trade_time_precision_reference_semantics_and_recorded_costs():
    config, schedule, result = data()
    records = result.rebalance_summary.with_columns(
        (pl.col("fill_time") + pl.duration(milliseconds=4)).alias("fill_time"),
        pl.lit(.125).alias("fee_amount"), pl.lit(.25).alias("slippage_amount"))
    _, page = build(rebalances=records)
    view = payload(page)
    observed = [r for s in view["snapshots"].values() for r in s["trades"]]
    assert [r["sequence"] for r in observed] == records["sequence"].to_list()
    assert all(".004" in r["fill_time"] and r["fee_amount"] == .125 and r["slippage_amount"] == .25 for r in observed)
    assert any(p["timestamp"] != observed[0]["fill_time"] for p in view["points"] if p["trade_event"])
    assert "Reference prices use native Matrix accounting semantics" in page
    assert all("filled_weight" not in r and "unrealized_pnl" not in r for r in observed)


def many_rows(count=1001):
    _, _, result = data()
    template = result.rebalance_summary.row(0, named=True)
    records = [{**template, "fill_time": START + timedelta(seconds=i + 1, milliseconds=4),
                "sequence": i + 1, "symbol": f"S{i}"} for i in range(count)]
    returns = result.returns.row(0, named=True)
    curve = [{**returns, "timestamp": START + timedelta(seconds=i + 1),
              "drawdown": -.8 if i == 777 else -.01, "equity": 200. if i == 777 else 999.}
             for i in range(count + 3)]
    return pl.DataFrame(records, schema=result.rebalance_summary.schema), pl.DataFrame(curve, schema=result.returns.schema)


def test_large_ledger_is_bounded_lossless_and_worst_drawdown_is_not_sampled_away(tmp_path):
    records, curve = many_rows()
    _, page = build(tmp_path, returns=curve, rebalances=records)
    seen = []
    for path in sorted((tmp_path / "rebalance-pages").glob("*.zh-CN.html")):
        view = payload(path.read_text())
        chunk = [r for s in view["snapshots"].values() for r in s["trades"]]
        assert len(chunk) <= PAGE_ROWS
        assert len(view["points"]) <= 602 + PAGE_ROWS
        assert path.stat().st_size < 1024 * 1024
        seen += [r["sequence"] for r in chunk]
    assert seen == records["sequence"].to_list()
    overview = payload(page)
    assert sum(len(s["trades"]) for s in overview["snapshots"].values()) <= PAGE_ROWS
    assert min(p["drawdown"] for p in overview["points"]) == -.8
    assert overview["page_links"]["next"] == "rebalance-pages/page-000002.html"
    assert 'matrixPageLink(links.next)' in page


def test_one_timestamp_across_page_boundary_preserves_every_symbol(tmp_path):
    records, curve = many_rows(403)
    records = records.with_columns(pl.lit(START + timedelta(seconds=1)).cast(UTC_MS).alias("fill_time"))
    build(tmp_path, returns=curve, rebalances=records)
    seen = [r["symbol"] for path in sorted((tmp_path / "rebalance-pages").glob("*.en.html"))
            for s in payload(path.read_text())["snapshots"].values() for r in s["trades"]]
    assert seen == records["symbol"].to_list()


def test_standalone_large_render_fails_explicitly_instead_of_dropping_trades():
    records, curve = many_rows(401)
    with pytest.raises(ValueError, match="standard publication"):
        build(returns=curve, rebalances=records)


def test_complete_terminal_holdings_and_unknown_historical_snapshot(tmp_path):
    state = dict(symbols=[f"S{i}" for i in range(403)], quantities=[1.] * 403,
                 average_entry_prices=[100.] * 403)
    _, report = build(tmp_path, checkpoint=state)
    counts = [json.loads(line)["physical_records"]
              for line in (tmp_path / "position-pages/pages.jsonl").read_text().splitlines()]
    assert sum(counts) == 403
    assert "Complete Ending Positions" in report
    _, unknown = build(checkpoint=None)
    assert "Ending position snapshot was not recorded" in unknown


def test_missing_metrics_are_unavailable_and_source_text_is_safe():
    config, schedule, result = data()
    metrics = matrix_report_metrics(result, schedule, config.model_dump(mode="json"))
    metrics["total_return"] = None
    _, report = build(metrics=metrics, context={"factor_description": '<script>alert("unsafe")</script>'})
    english = html_variants(report)["en"]
    assert '<strong>N/A</strong>' in english
    assert '<script>alert("unsafe")</script>' not in report
    assert "&lt;script&gt;" in report
    assert payload(report)["points"]


def test_empty_trade_ledger_and_zero_fee_remain_valid():
    _, _, result = data()
    _, report = build(rebalances=result.rebalance_summary.head(0))
    view = payload(report)
    assert all(not p["trade_event"] for p in view["points"])
    assert "fee " in report  # shared numeric display, no fake positive cost
    assert all(p["fee_cost"] == 0 for p in view["points"])


def test_report_permissions_tamper_and_output_boundaries(tmp_path):
    store, result = publish(tmp_path)
    root = store.directory(result.run_id)
    destination = tmp_path / "data/backtest/new-report"
    with pytest.raises(PermissionError):
        rebuild_matrix_report(root, destination)
    with pytest.raises(ValueError, match="outside"):
        rebuild_matrix_report(root, root / "new-report", allow_write=True)
    with pytest.raises(ValueError, match="data/backtest"):
        rebuild_matrix_report(root, tmp_path / "elsewhere", allow_write=True)
    table = root / "tables/returns.parquet"
    table.write_bytes(table.read_bytes() + b"tamper")
    with pytest.raises(MatrixArtifactError, match="tampered"):
        rebuild_matrix_report(root, destination, allow_write=True)
    assert not destination.exists()


def test_legacy_artifact_without_checkpoint_is_not_claimed_flat(tmp_path):
    store, result = publish(tmp_path)
    root = store.directory(result.run_id)
    manifest = json.loads((root / "manifest.json").read_text())
    manifest["files"].pop("checkpoint")
    (root / "checkpoint.json").unlink()
    (root / "manifest.json").write_text(json.dumps(manifest))
    rebuilt = rebuild_matrix_report(root, tmp_path / "data/backtest/legacy-view", allow_write=True)
    assert "Ending position snapshot was not recorded" in (rebuilt.parent / "report.en.html").read_text()


def test_output_budget_failure_never_publishes_a_successful_manifest(tmp_path):
    store, result = publish(tmp_path)
    with pytest.raises(ValueError, match="max_output_mb"):
        rebuild_matrix_report(store.directory(result.run_id), tmp_path / "data/backtest/view", allow_write=True, max_output_mb=0)
    assert not (tmp_path / "data/backtest/view").exists()


def test_unadmitted_metrics_are_never_used_as_verified_evidence(tmp_path):
    store, result = publish(tmp_path)
    root = store.directory(result.run_id)
    manifest = json.loads((root / "manifest.json").read_text())
    manifest["files"].pop("metrics")
    (root / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="manifest-admitted"):
        rebuild_matrix_report(root, tmp_path / "data/backtest/unverified", allow_write=True)


def test_cli_standard_rebuild_and_preserved_storage_entry(tmp_path):
    store, result = publish(tmp_path)
    root = store.directory(result.run_id)
    output = tmp_path / "data/backtest/cli-view"
    runner = CliRunner()
    denied = runner.invoke(app, ["research", "matrix-report-rebuild", str(root), str(output)])
    assert denied.exit_code == 2 and not output.exists()
    accepted = runner.invoke(app, ["research", "matrix-report-rebuild", str(root), str(output), "--allow-write"])
    assert accepted.exit_code == 0, accepted.output
    assert (output / "report.zh-CN.html").exists()


def test_event_component_is_shared_without_changing_its_default_profile():
    assert _interactive_html is workbench.interactive_html
    assert 'id="snapshot-risk-events"' in _interactive_html('{"points":[],"snapshots":{}}')
    assert "matrix-record-note" not in _interactive_html('{"points":[],"snapshots":{}}')
    with pytest.raises(ValueError):
        _interactive_html("{}", profile="unknown")


def test_physical_audit_keeps_large_interval_context_without_expanding_it(tmp_path):
    detail = "x" * (130 * 1024)
    audit = pl.DataFrame([{"cursor": 1, "cursor_end": 9000, "observations": 9000,
                           "event": "affected_valuation", "context_json": detail}])
    _, page = build(tmp_path, gap_audit=audit, summary={"technical_status": "succeeded",
        "research_status": "qualified", "terminal_open_positions": [{"symbol": "A"}]})
    saved = (tmp_path / "audit-pages/page-000001.en.html").read_text()
    assert detail in saved and "9000" in saved
    from html import unescape
    assert "Complete Gap & Funding Audit" in unescape(page)
    assert "terminal_open_positions" not in page  # full raw qualifications use their own evidence link


def test_nonfinite_equity_is_rejected_instead_of_drawn_as_zero():
    _, _, result = data()
    broken = result.returns.with_columns(pl.lit(float("nan")).alias("equity"))
    with pytest.raises(ValueError, match="unavailable equity"):
        build(returns=broken)


def test_standalone_small_gap_audit_is_complete_and_large_one_requires_publication():
    small = pl.DataFrame([{"event": "delayed_reduction", "symbol": "A", "quantity": 3.}])
    _, report = build(gap_audit=small)
    assert "delayed_reduction" in report and "Complete Gap Audit" in report
    large = pl.concat([small] * 201)
    with pytest.raises(ValueError, match="standard publication"):
        build(gap_audit=large)


def test_source_change_during_rebuild_cannot_publish_a_report(tmp_path, monkeypatch):
    store, result = publish(tmp_path)
    root = store.directory(result.run_id)
    original = MatrixResearchStore.verify
    calls = 0
    def mutate_before_final_verify(self, directory, manifest):
        nonlocal calls
        calls += 1
        if calls == 2:
            path = root / "tables/returns.parquet"
            path.write_bytes(path.read_bytes() + b"changed")
        return original(self, directory, manifest)
    monkeypatch.setattr(MatrixResearchStore, "verify", mutate_before_final_verify)
    output = tmp_path / "data/backtest/changed"
    with pytest.raises(MatrixArtifactError, match="tampered"):
        rebuild_matrix_report(root, output, allow_write=True)
    assert not output.exists()
    assert any("incomplete" in p.read_text() for p in output.parent.glob(".matrix-report-*/status.json"))


def test_localization_preserves_source_urls_and_machine_values(tmp_path):
    store, result = publish(tmp_path / "bfbt-lowercase-source")
    root = store.directory(result.run_id)
    rebuilt = rebuild_matrix_report(root, tmp_path / "data/backtest/view", allow_write=True)
    document = (rebuilt.parent / "report.en.html").read_text()
    assert "bfbt-lowercase-source" in document and "BFBT-lowercase-source" not in document
    _, page = build(context={"factor_description": "bfbt-machine-identity/v1"})
    assert "bfbt-machine-identity/v1" in html_variants(page)["en"]


def test_both_study_child_storage_formats_use_native_saved_rebuild(tmp_path):
    store, result = publish(tmp_path, disk=True)
    root = tmp_path / "data/backtest/study"
    root.mkdir()
    summary = {"status": "succeeded", "study_id": "a55-study",
        "policy": {"factor_interval": "1m", "rebalance_interval": "2m"},
        "factors": {"F": {"name": "example", "description": "source description",
                           "parameters": {}, "direction": 1}},
        "months": {"2026-03": {"factors": {"F": {
            "quick_research": {"1h": {"mean_rank_ic_direction_adjusted": .04}},
            "fast_matrix": {"zero": {"run_id": result.run_id, "total_return": 0.,
                "max_drawdown": -.01, "cumulative_turnover": 1., "fee_amount": 0.,
                "slippage_amount": 0., "funding_amount": 0.}}
        }}}}}
    (root / "summary.json").write_text(json.dumps(summary))
    rendered = render_factor_study_reports(root, matrix_runs_root=store.root,
                                          output_root=tmp_path / "data/backtest/study-reports")
    child = rendered["landing"].parent / "fast_matrix_reports" / result.run_id / "report.en.html"
    assert 'id="interactive-equity"' in child.read_text()
    assert "source description" in child.read_text()
    assert (child.parent / "audit-pages/page-000001.en.html").exists()


def test_offline_dom_harness_when_node_is_available(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node unavailable; the same harness is separately executable in the tool V8 runtime")
    _, page = build(tmp_path)
    harness = Path(__file__).with_name("matrix_report_dom.cjs")
    for language, document in html_variants(page).items():
        checked = subprocess.run([node, str(harness)], input=json.dumps({"html": document}),
                                 text=True, capture_output=True)
        assert checked.returncode == 0, (language, checked.stderr)
