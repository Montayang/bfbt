"""Synthetic A46 missing-price recovery, clocks, costs and checkpoint evidence."""
from datetime import timedelta

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from test_acceptance_18_v2_e2e import (
    START, VERSION, PORTFOLIO_VERSION, _config, _bars, _strategy, _targets, _rankings,
)
from bfbt.config.backtest import BacktestConfig
from bfbt.engine.v2 import run_v2_backtest, run_v2_backtest_chunk
from bfbt.engine.v2_chunked import run_v2_backtest_chunked
from bfbt.engine.vectorized import BacktestError


def config(*, chunked=False, protection=300, risk=True, mark=False, costs=False):
    data = _config().model_dump(mode="python")
    data["missing_price"] = {"protection_after_seconds": protection}
    data["run"]["end"] = START + timedelta(minutes=7)
    data["risk"]["symbol_exits"]["stop_loss"]["enabled"] = risk
    if mark:
        data["risk"]["trigger_price"] = "mark"
        data["valuation"]["price"] = "mark_close"
    if costs:
        data["execution"]["fee"] = {"model": "fixed_bps", "taker_bps": 10}
        data["execution"]["slippage"] = {"model": "fixed_bps", "bps": 20}
    if chunked:
        data["performance"].update(mode="chunked", chunk_interval="1m", max_process_rss_mib=5632)
    return BacktestConfig.model_validate(data)


def bars(*, all_missing=False, terminal=False, risk=True):
    f = _bars().collect()
    f = f.filter(~((pl.col("open_time") >= START+timedelta(minutes=2)) &
                   (pl.col("open_time") < START+timedelta(minutes=7 if terminal else 4)) &
                   (pl.lit(all_missing) | (pl.col("symbol") == "BTCUSDT"))))
    # Recover after an adverse gap; never backfill the original trigger price.
    f = f.with_columns(*[
        pl.when((pl.col("symbol")=="BTCUSDT") & (pl.col("open_time")>=START+timedelta(minutes=4)))
        .then(pl.lit(value)).otherwise(pl.col(col)).alias(col)
        for col,value in (("open",80.),("high",81.),("low",79.),("close",80.))])
    if not risk:
        f = f.with_columns(pl.when(pl.col("symbol")=="BTCUSDT").then(pl.col("open")-.5)
                           .otherwise(pl.col("low")).alias("low"))
    return f.lazy()


def run(b=None, c=None, strategy=None, mark=None, funding=None):
    return run_v2_backtest(strategy if strategy is not None else _strategy(), _targets(), _rankings(),
                          b if b is not None else bars(), mark, funding, config=c or config(),
                          base_interval="1m", portfolio_version=PORTFOLIO_VERSION,
                          bars_dataset_version=VERSION, mark_dataset_version="mark-a46" if mark is not None else None,
                          funding_dataset_version="funding-a46" if funding is not None else None)


@pytest.mark.parametrize("all_missing", [False,True])
def test_delayed_risk_exit_uses_first_real_open_once(all_missing):
    actual = run(bars(all_missing=all_missing))
    fills = actual.linked_trades.filter(pl.col("source_event_id").is_not_null())
    assert fills.height == 1
    assert fills.item(0,"fill_time") == START+timedelta(minutes=4)
    assert fills.item(0,"reference_price") == 80
    assert actual.result.returns.collect().height == 7
    assert actual.missing_price_events.filter(pl.col("kind")=="delayed_exit").item(0,"delay_seconds")==120
    assert actual.checkpoint.risk.pending_intent_rows == 0


def test_terminal_gap_retains_position_and_pending_without_fake_fill():
    actual = run(bars(terminal=True))
    assert actual.linked_trades.filter(pl.col("source_event_id").is_not_null()).is_empty()
    assert actual.checkpoint.risk.pending_intent_rows == 1
    assert "BTCUSDT" in actual.checkpoint.position.positions["symbol"]
    assert actual.result.diagnostics["missing_price"]["classification"] == "significant_impact"
    assert actual.missing_price_events.filter(pl.col("kind")=="terminal_open_position").height==1


def test_protective_exit_is_distinct_and_no_risk_bar_is_fabricated():
    actual = run(bars(risk=False), config(protection=60,risk=False))
    assert actual.risk_events.filter(pl.col("event_type")=="data_gap_exit").height==1
    assert actual.risk_events.filter(pl.col("event_type")=="stop_loss").is_empty()
    assert actual.linked_trades.filter(pl.col("source_event_id").is_not_null()).item(0,"fill_time")==START+timedelta(minutes=4)


def test_delayed_strategy_flat_is_preserved():
    strategy = pl.concat([_strategy().filter(pl.col("signal_time")==START),
        _strategy().filter((pl.col("symbol")=="BTCUSDT") & (pl.col("signal_time")==START+timedelta(minutes=1)))
        .with_columns(pl.lit("FLAT").alias("side"))])
    actual = run(bars(risk=False),config(risk=False),strategy)
    assert actual.risk_events.filter(pl.col("event_type")=="delayed_strategy_exit").height==1
    assert actual.linked_trades.filter(pl.col("source_event_id").is_not_null()).item(0,"reference_price")==80


@pytest.mark.parametrize("missing_funding_dataset", [False, True])
def test_chunk_workers_and_resume_equal_continuous_even_with_empty_chunks(tmp_path, monkeypatch, missing_funding_dataset):
    c = config(chunked=True)
    expected_config = config()
    if missing_funding_dataset:
        def with_missing_funding(cfg):
            data = cfg.model_dump(mode="python")
            data["execution"]["funding"].update(enabled=True, missing_policy="assume_zero")
            return BacktestConfig.model_validate(data)
        c = with_missing_funding(c)
        expected_config = with_missing_funding(expected_config)
    def execute():
        return run_v2_backtest_chunked(_strategy(),_targets(),_rankings(),bars(all_missing=True),None,None,
            config=c,base_interval="1m",portfolio_version=PORTFOLIO_VERSION,bars_dataset_version=VERSION,
            mark_dataset_version=None,funding_dataset_version=None,execution_start=START,
            execution_end=START+timedelta(minutes=7),output_root=tmp_path/"runs")
    import bfbt.engine.v2_chunked as chunked_module
    original_worker = chunked_module._run_supervised_worker
    def interrupted(request, **kwargs):
        if request.chunk.ordinal == 3:
            raise RuntimeError("synthetic interruption")
        return original_worker(request, **kwargs)
    monkeypatch.setattr(chunked_module, "_run_supervised_worker", interrupted)
    with pytest.raises(RuntimeError, match="synthetic interruption"):
        execute()
    monkeypatch.setattr(chunked_module, "_run_supervised_worker", original_worker)
    expected, actual = run(bars(all_missing=True), expected_config), execute()
    assert actual.result.diagnostics["resumed_chunks"] == 3
    for table in ("trades","positions","costs","returns"):
        columns = [c for c in getattr(expected.result,table).collect_schema().names()
                   if c not in {"run_id", "instruction_id", "source_event_id"}]
        assert_frame_equal(getattr(expected.result,table).collect().select(columns),
                           getattr(actual.result,table).collect().select(columns))
    assert_frame_equal(expected.missing_price_events.drop("run_id", "event_id", "audit_id"),actual.missing_price_events.collect().drop("run_id", "event_id", "audit_id"))
    assert actual.result.result_hash==execute().result.result_hash


def test_legacy_config_identity_and_fail_fast_preserved():
    assert "missing_price" not in _config().model_dump(mode="json")
    with pytest.raises(BacktestError, match="due risk exits"):
        run(bars(),_config())


def test_corrupt_price_still_fails_closed():
    bad = bars().with_columns(pl.lit(float("nan")).alias("open"))
    with pytest.raises(BacktestError,match="invalid OHLC"):
        run(bad)


def test_known_funding_during_global_gap_and_adverse_execution_costs():
    c = config(costs=True)
    data = c.model_dump(mode="python")
    data["execution"]["funding"]["enabled"] = True
    c = BacktestConfig.model_validate(data)
    funding = pl.DataFrame({
        "funding_time": [START+timedelta(minutes=3)]*2,
        "symbol": ["BTCUSDT","ETHUSDT"], "funding_rate": [.01,0.],
        "mark_price": [None,None], "dataset_version": ["funding-a46"]*2,
    }).with_columns(pl.col("funding_time").cast(pl.Datetime("ms","UTC"))).lazy()
    actual = run(bars(all_missing=True),c,funding=funding)
    fills = actual.linked_trades.filter(pl.col("source_event_id").is_not_null())
    assert fills.item(0,"fill_price")==pytest.approx(80*(1-.002))
    assert actual.result.costs.collect().filter(pl.col("timestamp")==START+timedelta(minutes=3))["funding_cashflow"].sum() < 0
    audit = actual.missing_price_events.filter(pl.col("kind")=="funding_valuation_fallback")
    assert audit.height==2
    assert audit["price_time"].max() <= START+timedelta(minutes=3)
    assert audit.filter(pl.col("symbol")=="BTCUSDT").item(0,"price")==100
    assert actual.result.returns.collect()["fee_cost"].sum()>0
    assert not actual.linked_trades.filter(pl.col("fill_time").is_between(
        START+timedelta(minutes=2),START+timedelta(minutes=3))).height


def test_mark_fallback_does_not_substitute_trade_risk_or_use_future_close():
    c = config(mark=True)
    mark = _bars().filter(~((pl.col("symbol")=="BTCUSDT") &
        (pl.col("open_time")==START+timedelta(minutes=1)))).with_columns(pl.lit("mark-a46").alias("dataset_version"))
    actual = run(_bars(), c, mark=mark)
    assert actual.risk_events.filter(pl.col("event_type")=="stop_loss").is_empty()
    fallback = actual.missing_price_events.filter((pl.col("symbol")=="BTCUSDT") &
                                                 (pl.col("kind")=="valuation_fallback"))
    assert fallback.height > 0
    assert set(fallback["source"])=={"trade"}
    assert not fallback.filter(pl.col("price_time")>pl.col("timestamp")).height


@pytest.mark.parametrize("recovery_minute", [3, 4])
def test_same_bar_reference_cannot_fill_without_trade_or_survive_delay(recovery_minute):
    data = config(mark=True).model_dump(mode="python")
    data["risk"]["fill_model"] = "same_bar_trigger"
    c = BacktestConfig.model_validate(data)
    mark = _bars().with_columns(
        pl.lit("mark-a46").alias("dataset_version"),
        pl.when((pl.col("symbol")=="BTCUSDT") & (pl.col("open_time")==START+timedelta(minutes=1)))
        .then(100.).otherwise(pl.col("low")).alias("low"),
    ).with_columns(
        pl.when((pl.col("symbol")=="BTCUSDT") & (pl.col("open_time")==START+timedelta(minutes=2)))
        .then(90.).otherwise(pl.col("low")).alias("low"),
    )
    trade = bars()
    if recovery_minute == 3:
        recovered = _bars().filter((pl.col("symbol") == "BTCUSDT") &
                                  (pl.col("open_time") == START + timedelta(minutes=3)))
        recovered = recovered.with_columns(pl.lit(80.).alias("open"), pl.lit(81.).alias("high"),
                                           pl.lit(79.).alias("low"), pl.lit(80.).alias("close"))
        trade = pl.concat([trade, recovered])
    actual = run(trade,c,mark=mark)
    fill = actual.linked_trades.filter(pl.col("source_event_id").is_not_null())
    assert fill.height==1
    assert fill.item(0,"fill_time")==START+timedelta(minutes=recovery_minute)
    assert fill.item(0,"reference_price")==80


def test_no_gap_economics_match_legacy_with_identical_execution_extent():
    data = config().model_dump(mode="python")
    data.pop("missing_price")
    old = run(_bars(),BacktestConfig.model_validate(data))
    new = run(_bars())
    for table in ("positions","costs","returns"):
        assert_frame_equal(getattr(old.result,table).collect().drop("run_id"),
                           getattr(new.result,table).collect().drop("run_id"))
    assert new.missing_price_events.is_empty()
    assert new.result.warnings == old.result.warnings


def test_publish_catalog_and_bilingual_audit_report(tmp_path):
    import json
    from test_acceptance_17_event_report import _snapshot, _environment, _payload, _ResolvedConfig, SHA_A
    from bfbt.artifacts.v2 import V2RunArtifactStore, V2AuditArtifacts
    from bfbt.config.backtest import BacktestOutputConfig
    from bfbt.data.manifests import FactorVersionReference
    from bfbt.reports.renderer import render_report_from_artifacts, _interactive_payload
    from bfbt.data.catalog import DuckDBCatalog
    from test_acceptance_03_catalog import _register_dataset_chain

    actual = run(bars(terminal=True))
    catalog = DuckDBCatalog(tmp_path/"catalog.duckdb")
    catalog.initialize()
    snapshot = _register_dataset_chain(catalog)
    store = V2RunArtifactStore(tmp_path/"runs", catalog=catalog)
    audit = V2AuditArtifacts(rankings=_rankings(), position_instructions=actual.position_instructions,
        risk_events=actual.risk_events, linked_trades=actual.linked_trades,
        arbitration_trace=actual.arbitration_trace, missing_price_events=actual.missing_price_events,
        audit_result_hash=actual.audit_result_hash)
    published = store.publish_success_v2(actual.result, audit=audit,
        snapshot=snapshot,resolved_config=_ResolvedConfig(),resolved_config_payload=_payload(),
        resolved_config_hash=SHA_A, factor_versions=(FactorVersionReference(factor_name="momentum",factor_version="v1"),),
        environment=_environment(),base_interval="1m", output=BacktestOutputConfig(root=tmp_path/"runs"))
    root = published.path
    store.verify(root,published.manifest)
    assert published.catalog_registration.inserted
    assert "missing_price_events" in {r.artifact_name for r in published.manifest.artifact_schema_versions}
    assert json.loads((root/"missing_price.json").read_text())["research_status"]=="completed_with_limitations"
    assert (root/"report.en.html").is_file()
    assert (root/"report.zh-CN.html").is_file()
    assert "Missing Price Impact" in (root/"report.en.html").read_text()
    assert "缺价影响" in (root/"report.zh-CN.html").read_text()
    returns = actual.result.returns.collect()
    payload = json.loads(_interactive_payload(root, returns, source_return_rows=returns.height))
    # Every audit row survives curve downsampling and reaches snapshot navigation.
    assert payload is not None
    rows = sum(len(s["missing_price_events"]) for s in payload["snapshots"].values())
    assert rows==actual.missing_price_events.height


@pytest.mark.parametrize("short", [False, True])
@pytest.mark.parametrize("fraction", [0.5, 1.0])
def test_partial_long_short_exits_keep_quantity_and_priority(short, fraction):
    data = config().model_dump(mode="python")
    data["risk"]["symbol_exits"]["stop_loss"].update(
        action="close" if fraction==1 else "reduce_fraction", reduce_fraction=None if fraction==1 else fraction)
    c = BacktestConfig.model_validate(data)
    strategy = _strategy().filter((pl.col("symbol")=="BTCUSDT") & (pl.col("signal_time")==START))
    if short:
        strategy = strategy.with_columns(pl.lit("SHORT").alias("side"))
    b = bars()
    if short:
        b = b.with_columns(pl.when((pl.col("symbol")=="BTCUSDT") &
            (pl.col("open_time")==START+timedelta(minutes=1))).then(102.)
            .otherwise(pl.col("high")).alias("high"))
    actual = run(b,c,strategy)
    fills = actual.linked_trades.filter(pl.col("source_event_id").is_not_null())
    assert fills.height==1
    assert fills.item(0,"notional")==pytest.approx(2*80*fraction)
    assert fills.item(0,"side")==("BUY" if short else "SELL")
    assert actual.checkpoint.risk.pending_intent_rows==0
    if fraction==1:
        assert actual.checkpoint.position.positions.is_empty()
    else:
        assert actual.checkpoint.position.positions.item(0,"quantity")==pytest.approx(-1 if short else 1)


def test_portfolio_exit_can_fill_symbols_on_different_real_opens():
    data = config(risk=False).model_dump(mode="python")
    data["risk"]["portfolio_exits"]["stop_loss"] = .001
    c = BacktestConfig.model_validate(data)
    b = bars(risk=False).with_columns(pl.when((pl.col("symbol")=="BTCUSDT") &
        (pl.col("open_time")==START+timedelta(minutes=1))).then(98.).otherwise(pl.col("close")).alias("close"))
    # Keep the new close inside its true OHLC range.
    b = b.with_columns(pl.min_horizontal("low","close").alias("low"))
    actual = run(b,c,_strategy().filter(pl.col("signal_time")==START))
    assert actual.risk_events.filter(pl.col("event_type")=="portfolio_stop_loss").height==2
    fills = actual.linked_trades.filter(pl.col("source_event_id").is_not_null())
    assert fills["fill_time"].n_unique()==2


def test_explicit_matrix_refuses_path_dependent_gap_policy():
    from bfbt.engine.fast_matrix.capabilities import plan_backend, MatrixCapabilityError
    data = config(risk=False).model_dump(mode="python")
    data["engine"] = {"backend":"fast_matrix"}
    with pytest.raises(MatrixCapabilityError,match="UNSUPPORTED_MISSING_PRICE_POLICY"):
        plan_backend(BacktestConfig.model_validate(data))


@pytest.mark.parametrize("protection, expected_fill", [(300, True), (60, False)])
def test_global_risk_pause_begins_only_after_protection_threshold(protection, expected_fill):
    other = _strategy().head(1).with_columns(
        pl.lit("BNBUSDT").alias("symbol"),
        pl.lit(START+timedelta(minutes=3)).cast(pl.Datetime("ms","UTC")).alias("signal_time"))
    strategy = pl.concat([_strategy().filter(pl.col("signal_time")==START),other])
    actual = run(bars(terminal=True,risk=False), config(protection=protection,risk=False),strategy)
    assert (actual.linked_trades.filter(pl.col("symbol")=="BNBUSDT").height==1)==expected_fill


def test_slow_mark_risk_clock_still_protects_missing_base_source():
    data = config(protection=60,mark=True).model_dump(mode="python")
    data["risk"]["evaluation_interval"]="5m"
    c = BacktestConfig.model_validate(data)
    mark = _bars().filter(~((pl.col("symbol")=="BTCUSDT") &
        pl.col("open_time").is_between(START+timedelta(minutes=2),START+timedelta(minutes=3))))
    mark = mark.with_columns(pl.lit("mark-a46").alias("dataset_version"))
    actual = run(_bars(),c,mark=mark)
    assert actual.risk_events.filter(pl.col("event_type")=="data_gap_exit").height==1
    fill = actual.linked_trades.filter(pl.col("source_event_id").is_not_null())
    assert fill.item(0,"fill_time")==START+timedelta(minutes=4)
    assert actual.checkpoint.risk.evaluation_count==1
    assert actual.missing_price_events.filter(pl.col("kind")=="risk_unobservable").height==2


def test_intrabar_funding_cannot_use_a_future_close():
    data = config(risk=False).model_dump(mode="python")
    data["risk"]["evaluation_interval"]="5m"
    data["run"]["end"]=START+timedelta(minutes=15)
    data["execution"]["funding"]["enabled"]=True
    c=BacktestConfig.model_validate(data)
    b=_bars().filter((pl.col("symbol")=="BTCUSDT") & (pl.col("open_time")<START+timedelta(minutes=3)))
    b=b.with_columns(
        (pl.lit(START)+(pl.col("open_time")-pl.lit(START))*5).alias("open_time"),
        (pl.lit(START)+(pl.col("close_time")-pl.lit(START))*5).alias("close_time"),
        pl.lit("5m").alias("interval"), pl.lit(100.).alias("low"),
        pl.lit(1001.).alias("high"), pl.lit(1000.).alias("close"))
    funding=pl.DataFrame({"funding_time":[START+timedelta(minutes=6)],"symbol":["BTCUSDT"],
        "funding_rate":[.01],"mark_price":[None],"dataset_version":["funding-a46"]}).lazy()
    actual=run_v2_backtest(_strategy().filter((pl.col("symbol")=="BTCUSDT") & (pl.col("signal_time")==START)),
        _targets(),_rankings(),b,None,funding,config=c,base_interval="5m",
        portfolio_version=PORTFOLIO_VERSION,bars_dataset_version=VERSION,
        mark_dataset_version=None,funding_dataset_version="funding-a46")
    estimate=actual.missing_price_events.filter(pl.col("kind")=="funding_valuation_fallback")
    assert estimate.item(0,"price")==100.
    assert estimate.item(0,"price_time")==START+timedelta(minutes=5)


def test_strategy_close_escalates_pending_partial_risk_without_double_fill():
    data=config().model_dump(mode="python")
    data["risk"]["symbol_exits"]["stop_loss"].update(action="reduce_fraction",reduce_fraction=.5)
    strategy=pl.concat([_strategy().filter(pl.col("signal_time")==START),
        _strategy().filter((pl.col("signal_time")==START+timedelta(minutes=1)) & (pl.col("symbol")=="BTCUSDT"))
        .with_columns(pl.lit("FLAT").alias("side"))])
    actual=run(bars(),BacktestConfig.model_validate(data),strategy)
    fill=actual.linked_trades.filter(pl.col("source_event_id").is_not_null())
    assert fill.height==1
    assert fill.item(0,"notional")==160
    assert "BTCUSDT" not in actual.checkpoint.position.positions["symbol"]
    assert actual.missing_price_events.filter(pl.col("kind")=="exit_escalation").height==1


def test_price_identity_mismatch_is_not_an_empty_market_gap():
    with pytest.raises(BacktestError,match="requested dataset identity"):
        run(bars().with_columns(pl.lit("wrong-version").alias("dataset_version")))
