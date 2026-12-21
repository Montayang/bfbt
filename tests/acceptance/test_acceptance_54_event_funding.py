"""Synthetic per-contract funding, causal prices and exact resume economics."""
from datetime import timedelta
from dataclasses import replace
from pathlib import Path
import json
import polars as pl
import pytest
from polars.testing import assert_frame_equal
from bfbt.config.backtest import BacktestConfig
from bfbt.data.hashing import sha256_file
from bfbt.engine.v2 import run_v2_backtest, run_v2_backtest_chunk, v2_engine_run_id
from bfbt.engine.v2_chunked import run_v2_backtest_chunked
from bfbt.engine.vectorized import BacktestError
from test_acceptance_18_v2_e2e import START, VERSION, _config, _targets, _rankings

SYMS = ("BTCUSDT", "ETHUSDT", "BNBUSDT")


def cfg(*, hours=9, chunk=False, policy=None, base="1h"):
    raw = _config().model_dump(mode="python")
    raw["run"]["end"] = START+timedelta(hours=hours)
    raw["schedule"].update(factor_interval=base, rebalance_interval=base)
    raw["risk"]["evaluation_interval"] = base
    raw["risk"]["symbol_exits"]["stop_loss"]["enabled"] = False
    raw["execution"]["funding"]["enabled"] = True
    if policy is not None: raw["execution"]["funding"]["event_policy"] = policy
    if chunk: raw["performance"].update(mode="chunked", chunk_interval="2h", max_process_rss_mib=5632)
    return BacktestConfig.model_validate(raw)


def market(hours=9, base="1h"):
    step = timedelta(hours=1) if base=="1h" else timedelta(days=1)
    rows = [dict(open_time=START+i*step,close_time=START+(i+1)*step,symbol=s,interval=base,
                 open=100.,high=100.,low=100.,close=100.,is_complete=True,dataset_version=VERSION)
            for i in range(int(timedelta(hours=hours)/step)) for s in SYMS]
    return pl.DataFrame(rows).with_columns(pl.col("open_time").cast(pl.Datetime("ms","UTC")),pl.col("close_time").cast(pl.Datetime("ms","UTC"))).lazy()


def strategy(extra=(), *, base="1h"):
    delay = timedelta(hours=1) if base=="1h" else timedelta(days=1)
    rows = [dict(signal_time=START-delay,rank_source_time=START-delay,symbol=s,score=1.,side="LONG") for s in SYMS]
    rows += [dict(signal_time=START+timedelta(hours=h)-delay,rank_source_time=START,symbol=s,score=1.,side=side) for h,s,side in extra]
    return pl.DataFrame(rows).with_columns(pl.col("signal_time").cast(pl.Datetime("ms","UTC")),pl.col("rank_source_time").cast(pl.Datetime("ms","UTC"))).lazy()


def events(rows):
    return pl.DataFrame([dict(funding_time=START+timedelta(hours=h),symbol=s,funding_rate=r,mark_price=p,dataset_version="fund-a54") for h,s,r,p in rows],
        schema={"funding_time":pl.Datetime("us","UTC"),"symbol":pl.String,"funding_rate":pl.Float64,"mark_price":pl.Float64,"dataset_version":pl.String}).lazy()


def run(f, *, c=None, s=None, b=None):
    c=c or cfg()
    return run_v2_backtest(s if s is not None else strategy(base=c.schedule.factor_interval),_targets(),_rankings(),
        b if b is not None else market(hours=int((c.run.end-START).total_seconds()/3600),base=c.schedule.factor_interval),None,f,
        config=c,base_interval=c.schedule.factor_interval,portfolio_version="a54",bars_dataset_version=VERSION,
        mark_dataset_version=None,funding_dataset_version="fund-a54")


@pytest.mark.parametrize("rows,count", [([(4,SYMS[0],.01,100.),(8,SYMS[0],.01,100.),(8,SYMS[1],.01,100.)],3),
    ([(h,SYMS[0],.01,100.) for h in range(1,9)]+[(4,SYMS[1],.01,100.),(8,SYMS[1],.01,100.),(8,SYMS[2],.01,100.)],11)])
def test_mixed_4_8_and_1_4_8_only_charge_actual_contract_events(rows,count):
    result=run(events(rows))
    assert result.checkpoint.position.cash_balance==pytest.approx(1000-count*2)
    assert result.result.diagnostics["funding"]["settled_events"]==count
    assert result.funding_events.height==count
    assert not result.result.diagnostics["funding"]["unconfirmed_events"]
    assert not any("missing_rate" in w for w in result.result.warnings)


def test_cycle_switch_milliseconds_and_no_historical_metadata_inference():
    f=events([(2,SYMS[0],.01,100.),(4,SYMS[0],.01,100.),(5.000001111111111,SYMS[0],.01,100.),(6,SYMS[0],.01,100.)])
    f=f.with_columns(pl.lit(8.).alias("funding_interval_hours"))
    result=run(f)
    assert result.result.diagnostics["funding"]["settled_events"]==4
    assert result.funding_events["timestamp"][2]==START+timedelta(hours=5,milliseconds=4)
    assert result.checkpoint.position.cash_balance==992.


def obligations(tmp_path, rows, *, rate_missing="error"):
    root=tmp_path/"data/backtest";root.mkdir(parents=True,exist_ok=True);p=root/"obligations.parquet"
    pl.DataFrame([dict(symbol=s,funding_time=START+timedelta(hours=h),known_at=START-timedelta(days=1)) for h,s in rows],
        schema={"symbol":pl.String,"funding_time":pl.Datetime("us","UTC"),"known_at":pl.Datetime("us","UTC")}).write_parquet(p)
    return dict(event_schedule="explicit_obligations",rate_missing=rate_missing,obligations=dict(path=str(p),sha256=sha256_file(p),version="independent-a54",
        evidence="synthetic independently frozen per-contract obligation facts",coverage_start=START,coverage_end=START+timedelta(days=3),symbols=SYMS))


def test_independent_calendar_detects_when_all_contracts_are_missing(tmp_path):
    policy=obligations(tmp_path,[(4,SYMS[0]),(4,SYMS[1])])
    with pytest.raises(BacktestError,match="known contract event"): run(events([]),c=cfg(policy=policy))
    policy["rate_missing"]="retain_unconfirmed"
    result=run(events([]),c=cfg(policy=policy))
    assert result.checkpoint.position.cash_balance==1000
    assert result.funding_events["status"].to_list()==["unconfirmed"]*2
    assert result.result.diagnostics["funding"]["unknown_fees_excluded_from_equity"]
    assert result.result.diagnostics["funding"]["unconfirmed_events"]==2


def test_source_only_whole_contract_absence_is_visible_without_fake_missing():
    result=run(events([(4,SYMS[0],.01,100.)]))
    info=result.result.diagnostics["funding"]
    assert info["held_without_observed_source_events"]==sorted(SYMS[1:])
    assert info["source_completeness"]=="source_events_only_not_independently_verified"
    empty=run(events([]))
    assert empty.result.diagnostics["funding"]["held_without_observed_source_events"]==sorted(SYMS)
    assert empty.result.diagnostics["funding"]["settled_events"]==0
    assert any("not_independently_verified" in w for w in empty.result.warnings)


def test_zero_no_position_and_unknown_rate_are_distinct():
    result=run(events([(1,SYMS[0],0.,100.),(2,"UNHELD",.01,100.),(3,SYMS[0],None,100.)]),c=cfg(policy={"rate_missing":"retain_unconfirmed"}))
    assert result.funding_events["status"].to_list()==["settled","no_position","unconfirmed"]
    assert result.result.diagnostics["funding"]["settled_events"]==1
    assert result.result.diagnostics["funding"]["unconfirmed_events"]==1
    assert result.funding_events["funding_rate"].to_list()==[0.,.01,None]


@pytest.mark.parametrize("rate", [float("nan"),float("inf"),float("-inf")])
def test_invalid_rate_fails_even_if_other_contracts_settle_normally(rate):
    with pytest.raises(BacktestError,match="invalid rates"):run(events([(1,SYMS[0],rate,100.)]))


def test_duplicate_keys_rejected():
    with pytest.raises(BacktestError,match="duplicate"):run(events([(1,SYMS[0],.01,100.)]*2))


def test_open_close_reversal_and_same_time_boundary_order():
    f=events([(0,SYMS[0],.01,100.),(2,SYMS[0],.01,100.),(2.5,SYMS[0],.01,100.),(3,SYMS[0],.01,100.),(3.5,SYMS[0],.01,100.),(4,SYMS[0],.01,100.)])
    result=run(f,s=strategy([(2,SYMS[0],"FLAT"),(3,SYMS[0],"SHORT")]))
    assert result.funding_events["quantity"].to_list()==[0.,2.,0.,0.,-2.,-2.]
    assert result.funding_events["cashflow"].to_list()==[0.,-2.,0.,0.,2.,2.]


def test_same_bar_risk_exit_is_after_boundary_funding():
    raw=cfg(hours=3).model_dump(mode="python");raw["risk"]["fill_model"]="same_bar_trigger"
    raw["risk"]["symbol_exits"]["stop_loss"]["enabled"]=True
    b=market(3).with_columns(pl.when((pl.col("symbol")==SYMS[0]) & (pl.col("open_time")==START+timedelta(hours=1))).then(80.).otherwise(pl.col("low")).alias("low"))
    result=run(events([(2,SYMS[0],.01,100.),(2.5,SYMS[0],.01,100.)]),c=BacktestConfig.model_validate(raw),b=b)
    assert result.funding_events["quantity"].to_list()==[2.,0.]
    assert result.linked_trades.filter(pl.col("source_event_id").is_not_null())["fill_time"][0]==START+timedelta(hours=2)


def test_coarse_day_replay_multiple_events_and_changes_between_days():
    c=cfg(hours=48,base="1d")
    result=run(events([(4,SYMS[0],.01,100.),(8,SYMS[0],.02,100.),(24,SYMS[0],.03,100.),(28,SYMS[0],.04,100.)]),
               c=c,s=strategy([(24,SYMS[0],"SHORT")],base="1d"))
    assert result.funding_events["quantity"].to_list()==[2.,2.,2.,-2.]
    assert result.funding_events["cashflow"].to_list()==[-2.,-4.,-6.,8.]


def test_interior_fallback_cannot_see_future_bar_close_and_price_policy_is_separate():
    b=market().with_columns(*[pl.when(pl.col("open_time")==START+timedelta(hours=4)).then(300.).otherwise(pl.col(c)).alias(c) for c in ("close","high")])
    result=run(events([(4.5,SYMS[0],.01,None)]),b=b)
    row=result.funding_events.row(0,named=True)
    assert row["price"]==100 and row["price_time"]==START+timedelta(hours=4)
    assert row["price_source"]=="trade_open"
    with pytest.raises(BacktestError,match="funding price"):
        run(events([(4.5,SYMS[0],.01,None)]),c=cfg(policy={"price_missing":"error"}),b=b)
    with pytest.raises(BacktestError,match="missing funding for"):
        run(events([(4.5,SYMS[0],None,100.)]))


def test_obligation_hash_and_future_evidence_are_rejected(tmp_path):
    policy=obligations(tmp_path,[(4,SYMS[0])]);p=policy["obligations"]["path"]
    data=pl.read_parquet(p).with_columns((pl.col("funding_time")+timedelta(seconds=1)).alias("known_at"));data.write_parquet(p)
    with pytest.raises(BacktestError,match="hash mismatch"):run(events([]),c=cfg(policy=policy))
    policy["obligations"]["sha256"]=sha256_file(Path(p))
    with pytest.raises(BacktestError,match="future/unknown"):run(events([]),c=cfg(policy=policy))


def test_chunk_interrupt_resume_and_checkpoint_codec(tmp_path,monkeypatch):
    c=cfg(chunk=True);f=events([(2,SYMS[0],.01,100.),(4,SYMS[0],.01,100.),(4.000001111111111,SYMS[1],.02,100.),(8,SYMS[0],.01,100.)])
    s=strategy([(4,SYMS[0],"SHORT")]);continuous=run(f,s=s)
    kwargs=dict(config=c,base_interval="1h",portfolio_version="a54",bars_dataset_version=VERSION,mark_dataset_version=None,
        funding_dataset_version="fund-a54",execution_start=START,execution_end=c.run.end,output_root=tmp_path/"data/backtest/chunks")
    import bfbt.engine.v2_chunked as m
    original=m._run_supervised_worker
    def interrupt(request,**kw):
        if request.chunk.ordinal==2:raise RuntimeError("synthetic interruption")
        return original(request,**kw)
    monkeypatch.setattr(m,"_run_supervised_worker",interrupt)
    with pytest.raises(RuntimeError,match="synthetic interruption"):
        run_v2_backtest_chunked(s,_targets(),_rankings(),market(),None,f,**kwargs)
    monkeypatch.setattr(m,"_run_supervised_worker",original)
    resumed=run_v2_backtest_chunked(s,_targets(),_rankings(),market(),None,f,**kwargs)
    again=run_v2_backtest_chunked(s,_targets(),_rankings(),market(),None,f,**kwargs)
    assert resumed.audit_result_hash==again.audit_result_hash
    assert_frame_equal(resumed.funding_events.collect().drop("run_id"),continuous.funding_events.drop("run_id"))
    assert_frame_equal(resumed.result.returns.collect().drop("run_id"),continuous.result.returns.collect().drop("run_id"))
    assert_frame_equal(resumed.result.costs.collect().drop("run_id"),continuous.result.costs.collect().drop("run_id"))
    assert resumed.checkpoint.position.cash_balance==continuous.checkpoint.position.cash_balance
    codecs=[json.loads(p.read_text())["checkpoint_codec_version"] for p in (tmp_path/"data/backtest/chunks").rglob("state/engine.json")]
    assert codecs and set(codecs)=={"event-funding-v2-state/v6"}


def test_legacy_config_omission_and_legacy_checkpoint_rejection():
    c=cfg();assert "event_policy" not in c.model_dump(mode="json")["execution"]["funding"]
    raw=cfg(chunk=True);f=events([(2,SYMS[0],.01,100.)])
    first=run_v2_backtest_chunk(strategy(),_targets(),_rankings(),market().filter(pl.col("open_time")<START+timedelta(hours=2)),None,f,
        config=raw,base_interval="1h",portfolio_version="a54",bars_dataset_version=VERSION,mark_dataset_version=None,
        funding_dataset_version="fund-a54",slice_start=START,slice_end=START+timedelta(hours=2))
    with pytest.raises(BacktestError,match="legacy funding checkpoint"):
        run_v2_backtest_chunk(strategy().filter(pl.col("signal_time")>START),_targets(),_rankings(),market().filter(pl.col("open_time")>=START+timedelta(hours=2)),None,f,
            config=raw,base_interval="1h",portfolio_version="a54",bars_dataset_version=VERSION,mark_dataset_version=None,
            funding_dataset_version="fund-a54",slice_start=START+timedelta(hours=2),slice_end=raw.run.end,checkpoint=replace(first.checkpoint,funding_state=None))


def test_explicit_present_zero_and_missing_events_remain_separate(tmp_path):
    policy=obligations(tmp_path,[(4,SYMS[0]),(8,SYMS[1])],rate_missing="retain_unconfirmed")
    result=run(events([(4,SYMS[0],0.,100.)]),c=cfg(policy=policy))
    assert result.funding_events["status"].to_list()==["settled","unconfirmed"]
    assert result.result.diagnostics["funding"]["missing_obligations"]==1
    assert result.result.diagnostics["funding"]["unknown_rates"]==0


def test_clock_precision_unknown_keys_and_input_bound_fail_closed():
    f=events([(1,SYMS[0],.01,100.)])
    with pytest.raises(BacktestError,match="null keys"):
        run(f.with_columns(pl.lit(None,dtype=pl.Datetime("us","UTC")).alias("funding_time")))
    with pytest.raises(BacktestError,match="invalid rates"):
        run(f.with_columns(pl.lit("invalid").alias("funding_rate")))
    with pytest.raises(BacktestError,match="invalid event mark"):
        run(f.with_columns(pl.lit(-1.).alias("mark_price")))
    from bfbt.engine.event_funding import EventFundingLedger
    c=cfg();c=c.model_copy(update={"performance":c.performance.model_copy(update={"max_input_rows_per_chunk":1})})
    with pytest.raises(BacktestError,match="bounded funding input"):
        EventFundingLedger(events([(1,SYMS[0],.01,100.),(2,SYMS[0],.01,100.)]),config=c,dataset_version="fund-a54",
                           start=START,end=c.run.end,state=None,run_id="synthetic")


def test_delisted_held_symbol_remains_qualified_with_unverified_funding():
    raw=cfg().model_dump(mode="python");raw["missing_price"]={"protection_after_seconds":60}
    b=market().filter(~((pl.col("symbol")==SYMS[0]) & (pl.col("open_time")>=START+timedelta(hours=2))))
    result=run(events([(1,SYMS[0],.01,100.)]),c=BacktestConfig.model_validate(raw),b=b)
    assert SYMS[0] in result.checkpoint.position.positions["symbol"]
    assert result.result.diagnostics["missing_price"]["classification"]=="significant_impact"
    assert result.missing_price_events.filter(pl.col("kind")=="terminal_open_position").height>=1
    assert result.result.diagnostics["funding"]["source_completeness"].endswith("not_independently_verified")


def test_frozen_evidence_changes_native_identity(tmp_path):
    policy=obligations(tmp_path,[(4,SYMS[0])])
    kwargs=dict(portfolio_version="a54",bars_dataset_version=VERSION,mark_dataset_version=None,funding_dataset_version="fund-a54",base_interval="1h")
    before=v2_engine_run_id(config=cfg(policy=policy),**kwargs)
    policy["obligations"]["version"]="independent-a54-revision"
    assert v2_engine_run_id(config=cfg(policy=policy),**kwargs)!=before


@pytest.mark.parametrize("template", [None,"buffered_rank","cohort_rank"])
def test_standard_a51_a52_publication_with_native_obligations(tmp_path,template):
    from test_acceptance_51_strategy_research import prepared,grant
    from test_acceptance_52_rank_templates import spec
    from bfbt.strategy_research.runtime import reference
    from bfbt.strategy_research.service import freeze,load_plan,run_plan
    from bfbt.data.schemas import get_schema_definition
    ctx,request=prepared(tmp_path)
    times=[(2/60,SYMS[0]),(3/60,SYMS[1]),(7/60,SYMS[0])]
    policy=obligations(tmp_path,times)
    path=ctx.task_root/"funding.parquet";events([(h,s,.01,100.) for h,s in times]).collect().write_parquet(path)
    snapshot_path=Path(request.market["snapshot"].path);snapshot=json.loads(snapshot_path.read_text())
    dataset={**snapshot["datasets"][0],"dataset_name":"funding","dataset_version":"fund-a54","schema_fingerprint":get_schema_definition("funding","v1").fingerprint}
    snapshot["datasets"].append(dataset);snapshot_path.write_text(json.dumps(snapshot))
    raw=request.backtest.model_dump(mode="python");raw["execution"]["funding"].update(enabled=True,event_policy=policy)
    request=request.model_copy(update={"backtest":BacktestConfig.model_validate(raw),"funding_version":"fund-a54",
        "market":{**request.market,"snapshot":reference(snapshot_path),"funding":reference(path)},
        **({"strategy":spec(template)} if template else {})})
    ref=freeze(request,ctx,allow_write=True);plan,_=load_plan(ctx,ref)
    result=run_plan(ctx,ref,grant(plan["plan_hash"]),allow_write=True)
    assert result["status"]=="succeeded"
    root=Path(result["native_report"]).parent
    audit=pl.read_parquet(root/"tables/funding_events.parquet")
    assert audit.height==3 and audit["timestamp"].max()==request.period.end
    summary=json.loads((root/"funding.json").read_text())
    assert summary["source_completeness"]=="independent_obligations_checked_within_declared_scope"
    assert "Funding Evidence" in (root/"report.en.html").read_text()


def test_signal_replay_parameter_sweep_continuous_and_chunked_funding_match():
    from test_acceptance_29_replay_sweep import _config as configuration,_selections,_bars,START as BEGIN
    from bfbt.research.replay_sweep import ReplaySweepCandidate,run_replay_sweep,run_chunked_replay_sweep
    from bfbt.portfolio.ranking import RANKING_SCHEMA
    def config_for(mode):
        raw=configuration(margin=10.,mode=mode).model_dump(mode="python")
        raw["execution"]["funding"].update(enabled=True,event_policy={})
        return BacktestConfig.model_validate(raw)
    f=pl.DataFrame(dict(funding_time=[BEGIN+timedelta(minutes=2),BEGIN+timedelta(minutes=3,milliseconds=4)],symbol=[SYMS[0]]*2,
        funding_rate=[.01,.02],mark_price=[110.,115.],dataset_version=["fund-a54"]*2)).lazy()
    common=dict(base_interval="1m",factor_version="factor-a29",universe_version="universe-a29",bars_dataset_version="bars-a29",mark_dataset_version=None,funding_dataset_version="fund-a54")
    old=run_replay_sweep(candidates=(ReplaySweepCandidate("one",config_for("in_memory")),),selections=_selections(),rankings=pl.DataFrame(schema=RANKING_SCHEMA),trade_bars=_bars(),mark_bars=None,funding=f.collect(),**common)
    new=run_chunked_replay_sweep(candidates=(ReplaySweepCandidate("one",config_for("chunked")),),selections=_selections().lazy(),rankings=pl.DataFrame(schema=RANKING_SCHEMA).lazy(),trade_bars=_bars().lazy(),mark_bars=None,funding=f,
        execution_start=BEGIN,execution_end=BEGIN+timedelta(minutes=5),**common)
    assert old[0].ending_equity==pytest.approx(new[0].ending_equity)


def test_data_store_preserves_optional_terminal_boundary_partition(tmp_path):
    from types import SimpleNamespace
    from bfbt.data.storage import ParquetDataStore
    root=tmp_path/"data/backtest/normalized";root.mkdir(parents=True)
    parts=[]
    for hour in (1,2):
        path=root/f"part-{hour}.parquet"
        events([(hour,SYMS[0],.01,100.)]).collect().write_parquet(path)
        parts.append(SimpleNamespace(partition_path=path.name,partition_values={},min_time=START+timedelta(hours=hour),max_time=START+timedelta(hours=hour)))
    catalog=SimpleNamespace(resolve_partitions=lambda *_:parts)
    store=ParquetDataStore(normalized_root=root,catalog=catalog)
    kw=dict(dataset_version="fund-a54",start=START,end=START+timedelta(hours=2))
    assert store.scan_funding(**kw).collect().height==1
    assert store.scan_funding(**kw,inclusive_end=True).collect().height==2


def test_microsecond_events_are_not_rounded_to_milliseconds():
    at=START+timedelta(hours=4,milliseconds=4,microseconds=1)
    result=run(events([(4,SYMS[0],.01,100.)]).with_columns(pl.lit(at,dtype=pl.Datetime("us","UTC")).alias("funding_time")))
    assert result.funding_events["timestamp"][0]==at


def test_independent_scope_conflict_and_duplicate_obligation_fail(tmp_path):
    policy=obligations(tmp_path,[(4,SYMS[0])])
    with pytest.raises(BacktestError,match="contradicts independent"):
        run(events([(5,SYMS[0],.01,100.)]),c=cfg(policy=policy))
    policy=obligations(tmp_path,[(4,SYMS[0]),(4,SYMS[0])])
    with pytest.raises(BacktestError,match="duplicate"):
        run(events([]),c=cfg(policy=policy))


def test_empty_source_history_and_expired_coverage_are_not_claimed_complete(tmp_path):
    result=run(events([(1,SYMS[0],.01,100.)]))
    info=result.result.diagnostics["funding"]
    assert info["source_observations"][SYMS[0]]["last_observed"]==(START+timedelta(hours=1)).isoformat()
    assert "not_independently_verified" in info["source_completeness"]
    policy=obligations(tmp_path,[(4,SYMS[0])])
    policy["obligations"]["coverage_end"]=START+timedelta(hours=6)
    with pytest.raises(BacktestError,match="coverage does not cover"):
        run(events([]),c=cfg(policy=policy))


def test_explicit_event_policy_cannot_disappear_in_auto_backend_selection():
    from bfbt.engine.fast_matrix.capabilities import plan_backend
    raw=cfg(policy={}).model_dump(mode="python")
    raw["engine"]={"backend":"auto","purpose":"research"}
    raw["portfolio"]["sizing"]={"mode":"target_weight","weighting":"equal","target_gross_exposure":1.,"target_net_exposure":1.}
    raw["portfolio"]["constraints"]={};raw["risk"]["cooldown_bars"]=0
    result=plan_backend(BacktestConfig.model_validate(raw))
    assert result.selected_backend=="event"
    assert "UNSUPPORTED_EVENT_FUNDING_POLICY" in result.reason_codes
    raw["execution"]["funding"].pop("event_policy")
    assert plan_backend(BacktestConfig.model_validate(raw)).selected_backend=="fast_matrix"


def test_manual_chunk_api_derives_actual_clock_without_extra_boundary_arguments():
    c=cfg(chunk=True);f=events([(2,SYMS[0],.01,100.),(4,SYMS[0],.01,100.)])
    kw=dict(config=c,base_interval="1h",portfolio_version="a54",bars_dataset_version=VERSION,mark_dataset_version=None,funding_dataset_version="fund-a54")
    first=run_v2_backtest_chunk(strategy(),_targets(),_rankings(),market().filter(pl.col("open_time")<START+timedelta(hours=2)),None,f,**kw)
    second=run_v2_backtest_chunk(strategy().filter(pl.col("signal_time")>START),_targets(),_rankings(),market().filter(pl.col("open_time")>=START+timedelta(hours=2)),None,f,checkpoint=first.checkpoint,finalize=True,**kw)
    assert second.checkpoint.position.cash_balance==run(f).checkpoint.position.cash_balance
    assert second.result.diagnostics["funding"]["settled_events"]==2


def test_native_execution_tail_consumes_events_and_explicit_mismatch_fails():
    result=run(events([(10,SYMS[0],.01,100.)]),c=cfg(hours=9),b=market(10))
    assert result.funding_events["timestamp"][0]==START+timedelta(hours=10)
    assert result.checkpoint.position.cash_balance==998.
    with pytest.raises(BacktestError,match="funding bounds"):
        run_v2_backtest(strategy(),_targets(),_rankings(),market(10),None,events([]),config=cfg(hours=9),base_interval="1h",
            portfolio_version="a54",bars_dataset_version=VERSION,mark_dataset_version=None,funding_dataset_version="fund-a54",execution_start=START,execution_end=START+timedelta(hours=9))


def test_unheld_missing_obligation_is_a_data_gap_without_invented_fee(tmp_path):
    policy=obligations(tmp_path,[(0,SYMS[0])])
    result=run(events([]),c=cfg(policy=policy))
    row=result.funding_events.row(0,named=True)
    assert row["status"]=="no_position" and row["cashflow"]==0.
    assert not row["source_event_present"] and row["reason"]=="missing_obligated_event"
    assert result.result.diagnostics["funding"]["missing_obligations"]==1
    assert result.result.diagnostics["funding"]["unconfirmed_events"]==0
    assert "funding_source_obligations:missing_events" in result.result.warnings


def test_trade_valuation_provenance_is_not_mislabeled_as_mark_risk_input():
    raw=cfg().model_dump(mode="python");raw["risk"]["trigger_price"]="mark"
    b=market();mark=b.with_columns(*[(pl.col(c)*2).alias(c) for c in ("open","high","low","close")],pl.lit("mark-a54").alias("dataset_version"))
    result=run_v2_backtest(strategy(),_targets(),_rankings(),b,mark,events([(2.5,SYMS[0],.01,None)]),config=BacktestConfig.model_validate(raw),
        base_interval="1h",portfolio_version="a54",bars_dataset_version=VERSION,mark_dataset_version="mark-a54",funding_dataset_version="fund-a54")
    row=result.funding_events.row(0,named=True)
    assert row["price"]==100. and row["price_source"]=="trade_open"
    assert row["cashflow"]==-2.
