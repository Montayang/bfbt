"""Synthetic causal risk allocation, native Event integration and saved evidence."""
from datetime import timedelta
import json
from pathlib import Path
import numpy as np
import polars as pl
import pytest
from polars.testing import assert_frame_equal
from bfbt.portfolio.risk_allocation import RiskAllocationSpec
from bfbt.portfolio.risk_model import estimate
from bfbt.portfolio.optimizer import allocate
from bfbt.strategy_research.contracts import AllocationSpec,StrategySpec
from bfbt.strategy_research.risk_policy import RiskAllocationPolicy
from bfbt.strategy_research.risk_data import publish_history,from_bars,load_history
from bfbt.strategy_research.runtime import RuntimeContext,reference
from bfbt.engine.v2 import run_v2_backtest
from bfbt.engine.v2_chunked import run_v2_backtest_chunked
from test_acceptance_18_v2_e2e import START,VERSION,_bars,_targets,_rankings
from test_acceptance_51_strategy_research import config,signals,prepared,grant


def risk_spec(**kw):
    return RiskAllocationSpec(**{**dict(lookback_days=10,max_weight=.6,min_weight=0.,max_beta=2.,max_volatility=2.),**kw})


def strategy(**kw):
    return StrategySpec(name="causal risk",template="periodic_rank",side="long_short",rebalance="2m",decision_offset_seconds=60,
        allocation=AllocationSpec(mode="risk_optimized",max_positions=2,optimizer=risk_spec(**kw)))


def history(tmp_path,**kw):
    rows=[]
    for i in range(12):
        at=START-timedelta(days=11-i)
        for s,k in (("BTCUSDT",1.),("ETHUSDT",.5)):
            rows.append(dict(return_time=at,known_at=at,symbol=s,simple_return=k*((i%4)-1.5)*.01))
    frame=pl.DataFrame(rows).with_columns(pl.col("return_time","known_at").cast(pl.Datetime("ms","UTC")))
    path=tmp_path/"risk.parquet";frame.write_parquet(path)
    return path,frame


def model():
    return {"symbols":["A","B","C"],"annual_covariance":[[.04,0,0],[0,.01,0],[0,0,.02]],"beta":[1.,1.,1.]}


def test_estimate_matches_library_and_future_not_visible(tmp_path):
    path,frame=history(tmp_path)
    value=estimate(path,["ETHUSDT"],START+timedelta(minutes=5),risk_spec())
    assert value["beta"]==pytest.approx([1.,.5])
    from sklearn.covariance import LedoitWolf
    panel=frame.filter(pl.col("return_time")>=START-timedelta(days=9)).pivot(on="symbol",index="return_time",values="simple_return").sort("return_time")
    expected=LedoitWolf().fit(panel.select("BTCUSDT","ETHUSDT").to_numpy()).covariance_*365
    assert np.array(value["annual_covariance"])==pytest.approx(expected)
    future=frame.with_columns((pl.col("return_time")+timedelta(days=30)).alias("return_time"),
        (pl.col("known_at")+timedelta(days=30)).alias("known_at"),pl.lit(.8).alias("simple_return"))
    pl.concat([frame,future]).write_parquet(path)
    assert estimate(path,["ETHUSDT"],START+timedelta(minutes=5),risk_spec())==value


def test_missing_not_zero_constant_benchmark_and_budget(tmp_path):
    path,frame=history(tmp_path)
    frame.filter(~((pl.col("symbol")=="ETHUSDT")&(pl.col("return_time")==START))).write_parquet(path)
    assert "ETHUSDT" in estimate(path,["ETHUSDT"],START,risk_spec())["excluded"]
    frame.with_columns(pl.lit(0.).alias("simple_return")).write_parquet(path)
    with pytest.raises(ValueError,match="variance"):estimate(path,["ETHUSDT"],START,risk_spec())
    with pytest.raises(ValueError,match="budget"):estimate(path,["A","B","C"],START,risk_spec(max_symbols=2))


def test_convex_solution_risk_bounds_and_cost_tradeoff():
    s=risk_spec(max_weight=1.,gross=1.,cost_weight=0.)
    a=allocate(model(),{"A":1,"B":1},{"A":.5,"B":.5},s,side="long",cost_rate=.0006)
    assert a["status"]=="optimal" and sum(a["weights"].values())==pytest.approx(1.)
    assert a["weights"]["A"]==pytest.approx(.2,abs=1e-4)
    b=allocate(model(),{"A":1,"B":1},{"A":.5,"B":.5},s.model_copy(update={"cost_weight":10.}),side="long",cost_rate=.0006)
    assert b["weights"]["A"]==pytest.approx(.5,abs=1e-4)
    assert b["estimated_cost"]<a["estimated_cost"]


def test_deselection_reversal_cost_and_true_infeasibility():
    out=allocate(model(),{"A":1,"B":-1},{"A":-.5,"C":.2},risk_spec(),side="long_short",cost_rate=.001)
    assert out["weights"]["C"]==0
    assert out["estimated_cost"]==pytest.approx(.0017,abs=1e-7)
    fail=allocate(model(),{"A":1},{},risk_spec(max_weight=.05),side="long",cost_rate=0)
    assert fail["status"]=="infeasible" and len(fail["attempts"])==4
    unknown=allocate(model(),{"A":1},{"DELISTED":.5},risk_spec(),side="long",cost_rate=0)
    assert unknown["status"]=="input_invalid" and unknown["weights"] is None


def test_tiers_and_solver_failure_are_distinct(monkeypatch):
    s=risk_spec(max_weight=1.,max_volatility=.11,cost_weight=0.)
    out=allocate(model(),{"A":1},{},s,side="long",cost_rate=0)
    assert out["tier"]==.5
    import cvxpy as cp
    def broken(*a,**kw):raise cp.error.SolverError("fixture")
    monkeypatch.setattr(cp.Problem,"solve",broken)
    out=allocate(model(),{"A":1},{},s,side="long",cost_rate=0)
    assert out["status"]=="solver_error" and not out["attempts"]


def make_policy(s,path):
    source=signals().with_columns(pl.col("signal_time").alias("decision_time"),pl.col("signal_time").alias("available_at"))
    return RiskAllocationPolicy(s,signal_source=source,history=path,source_identity={"synthetic":"fixed"})


def engine_kwargs():
    raw=config().model_dump(mode="python")
    raw["missing_price"]={}
    raw["portfolio"]["sizing"]={"mode":"target_weight","weighting":"equal","target_gross_exposure":1.,"target_net_exposure":0.}
    raw["portfolio"]["constraints"].update(max_symbol_weight=1.,max_gross_exposure=2.)
    from bfbt.config.backtest import BacktestConfig
    return dict(config=BacktestConfig.model_validate(raw),base_interval="1m",portfolio_version="a57-synthetic",bars_dataset_version=VERSION,
        mark_dataset_version=None,funding_dataset_version=None,execution_start=START,execution_end=START+timedelta(minutes=7))


def test_native_causal_clock_and_future_fill_does_not_reoptimize(tmp_path):
    path,_=history(tmp_path)
    a=run_v2_backtest(signals(),_targets(),_rankings(),_bars(),None,None,strategy_policy=make_policy(strategy(),path),**engine_kwargs())
    decisions=a.strategy_events.filter(pl.col("action")=="allocation_decision")
    assert decisions.item(0,"decision_time")==START+timedelta(minutes=1)
    assert a.linked_trades.item(0,"fill_time")==START+timedelta(minutes=2)
    # Opening price at t+1 cannot enter the first solve at t.
    changed=_bars().with_columns(pl.when(pl.col("open_time")==START+timedelta(minutes=2)).then(pl.col("open")*1.01).otherwise(pl.col("open")).alias("open"))
    changed=changed.with_columns(pl.max_horizontal("high","open").alias("high"))
    b=run_v2_backtest(signals(),_targets(),_rankings(),changed,None,None,strategy_policy=make_policy(strategy(),path),**engine_kwargs())
    assert decisions.item(0,"reason")==b.strategy_events.filter(pl.col("action")=="allocation_decision").item(0,"reason")
    assert a.strategy_events.filter(pl.col("action")=="allocation_actual").height>0


def test_chunked_checkpoint_resume_matches_continuous(tmp_path):
    path,_=history(tmp_path)
    kw=engine_kwargs();continuous=run_v2_backtest(signals(),_targets(),_rankings(),_bars(),None,None,strategy_policy=make_policy(strategy(),path),**kw)
    raw=kw["config"].model_dump(mode="python");raw["performance"].update(mode="chunked",chunk_interval="1m",max_process_rss_mib=3072)
    from bfbt.config.backtest import BacktestConfig
    kw.update(config=BacktestConfig.model_validate(raw),output_root=tmp_path/"chunks")
    count=0
    def cancelled():
        nonlocal count
        count+=1
        return count==4
    with pytest.raises(InterruptedError):
        run_v2_backtest_chunked(signals(),_targets(),_rankings(),_bars(),None,None,strategy_policy=make_policy(strategy(),path),cancelled=cancelled,**kw)
    for _ in range(2):
        result=run_v2_backtest_chunked(signals(),_targets(),_rankings(),_bars(),None,None,strategy_policy=make_policy(strategy(),path),**kw)
        assert_frame_equal(result.result.returns.collect().drop("run_id"),continuous.result.returns.collect().drop("run_id"))
        assert_frame_equal(result.strategy_events.collect(),continuous.strategy_events)


def test_publish_history_and_daily_coverage(tmp_path):
    root=tmp_path/"data/backtest/task";root.mkdir(parents=True);ctx=RuntimeContext(root)
    path,frame=history(root)
    ref=publish_history(ctx,frame,name="fixture",dataset_identity="d",universe_identity="u",sources=(reference(path),),allow_write=True)
    value,_=load_history(ctx,ref)
    assert value["qualification"]=="unverified_external"
    with pytest.raises(ValueError,match="duplicate"):
        publish_history(ctx,pl.concat([frame,frame]),name="bad",dataset_identity="d",universe_identity="u",sources=(reference(path),),allow_write=True)
    from test_acceptance_51_strategy_research import signals as unused
    daily=pl.DataFrame([dict(symbol=s,open_time=START+timedelta(days=i),close_time=START+timedelta(days=i+1),close=100.+i,is_complete=True,dataset_version="d",interval="1d")
        for s in ("BTCUSDT","ETHUSDT") for i in range(12)])
    daily.write_parquet(root/"days.parquet")
    ref=from_bars(ctx,reference(root/"days.parquet"),name="native",dataset_identity="d",universe_identity="u",base_interval="1d",allow_write=True)
    assert load_history(ctx,ref)[0]["rows"]==22


def risk_prepared(tmp_path,chunked=False):
    ctx,request=prepared(tmp_path)
    days=[]
    for i in range(13):
        at=START-timedelta(days=13-i)
        for symbol,k in (("BTCUSDT",1.),("ETHUSDT",.5)):
            days.append(dict(symbol=symbol,open_time=at,close_time=at+timedelta(days=1),
                close=100+((i%4)-1.5)*k+i*.1,is_complete=True,dataset_version="risk-daily-v1",interval="1d"))
    path=ctx.output("history-bars.parquet");pl.DataFrame(days).write_parquet(path)
    ref=from_bars(ctx,reference(path),name="native causal risk",dataset_identity=request.dataset_identity,
        universe_identity=request.universe_identity,base_interval="1d",allow_write=True)
    raw=request.model_dump(mode="json");cfg=engine_kwargs()["config"].model_dump(mode="json")
    if chunked:cfg["performance"].update(mode="chunked",chunk_interval="1m",max_process_rss_mib=3072)
    raw.update(strategy=strategy().model_dump(mode="json"),risk_history=ref.model_dump(mode="json"),backtest=cfg)
    from bfbt.strategy_research.contracts import ResearchRequest
    return ctx,ResearchRequest.model_validate(raw)


def test_standard_plan_publication_allocation_report_and_saved_rebuild(tmp_path,monkeypatch):
    from bfbt.strategy_research.service import freeze,load_plan,run_plan
    from bfbt.strategy_research.reports import rebuild_report,explain
    ctx,req=risk_prepared(tmp_path)
    ref=freeze(req,ctx,allow_write=True);plan,_=load_plan(ctx,ref)
    assert ctx.output("reviews/"+plan["plan_hash"]+"/report.zh-CN.html").is_file()
    result=run_plan(ctx,ref,grant(plan["plan_hash"]),allow_write=True)
    assert result["allocation"]["decisions"]>=2
    native=Path(result["native_manifest"]["path"]).parent
    assert 'data-report-target="allocation"' in (native/"report.zh-CN.html").read_text()
    html=(native/'report.zh-CN.html').read_text()
    assert 'id="allocation-decisions"' in html and 'id="allocation-selected"' in html
    assert 'href="allocation/' not in html and not list((native/'allocation').glob('*.html'))
    assert '实际收盘持仓' in html and html.count('class="allocation-record"')==result['allocation']['decisions']
    trial=reference(ctx.output("trials/"+result["trial_id"]+"/manifest.json"))
    from bfbt.strategy_research.reports import allocation_decision
    evidence=allocation_decision(ctx,trial,START+timedelta(minutes=1))
    assert len(evidence["events"])==3 and evidence["events"][0]["details"]["data_known_at_cutoff"]==(START+timedelta(minutes=1)).isoformat()
    before={p:str(p.stat().st_mtime_ns) for p in native.rglob("*") if p.is_file()}
    def forbid(*a,**k):raise AssertionError("saved report must not recompute")
    import bfbt.portfolio.risk_model as rm
    import bfbt.strategy_research.service as service
    monkeypatch.setattr(rm,"estimate",forbid);monkeypatch.setattr(service,"_execute",forbid)
    new=rebuild_report(ctx,trial,name="new-allocation-view",allow_write=True)
    assert Path(new.path).is_file() and explain(ctx,trial)["allocation"]["decisions"]>=2
    assert before=={p:str(p.stat().st_mtime_ns) for p in native.rglob("*") if p.is_file()}


def test_agent_discovery_schema_review_and_comparison_plan(tmp_path):
    from typer.testing import CliRunner
    from bfbt.cli import app
    ctx,req=risk_prepared(tmp_path)
    path=ctx.output("request.json");path.write_text(req.model_dump_json())
    runner=CliRunner();prefix=["agent","strategy","--task-root",str(ctx.task_root)]
    result=runner.invoke(app,prefix+["capabilities"])
    assert result.exit_code==0 and "risk_optimized" in result.stdout
    result=runner.invoke(app,prefix+["schema","--kind","risk-allocation"])
    assert result.exit_code==0 and "max_volatility" in result.stdout
    result=runner.invoke(app,prefix+["review",str(path),"--name","human-review","--allow-write"])
    assert result.exit_code==0,result.stdout
    from bfbt.strategy_research.contracts import ExperimentSpec,TimeRange
    spec=ExperimentSpec(name="three allocators",base=req.strategy,
        development=TimeRange(start=START,end=START+timedelta(minutes=2)),
        validation=TimeRange(start=START+timedelta(minutes=2),end=START+timedelta(minutes=4)),
        holdout=TimeRange(start=START+timedelta(minutes=4),end=START+timedelta(minutes=7)))
    sp=ctx.output("experiment.json");sp.write_text(spec.model_dump_json())
    result=runner.invoke(app,prefix+["allocation-comparison-plan",str(path),str(sp),"--allow-write"])
    assert result.exit_code==0,result.stdout
    from bfbt.strategy_research.experiments import load_experiment_plan
    from bfbt.strategy_research.contracts import FileRef
    _,_,frozen=load_experiment_plan(ctx,FileRef.model_validate(json.loads(result.stdout)))
    assert len(frozen.candidates())==3 and frozen.candidates()[0].allocation.mode=="risk_equal_weight"


def test_event_experiment_human_selection_and_independent_confirmation(tmp_path):
    from bfbt.strategy_research.contracts import ExperimentSpec,TimeRange
    from bfbt.strategy_research.experiments import freeze_experiment,run_experiment,select_candidate,freeze_confirmation
    from bfbt.strategy_research.service import run_plan,load_plan
    from bfbt.strategy_research.runtime import verify_manifest
    from bfbt.strategy_research.reports import rebuild_report
    ctx,req=risk_prepared(tmp_path)
    variants=[]
    for mode,cost in (("risk_equal_weight",0.),("risk_optimized",0.),("risk_optimized",1.)):
        raw=req.strategy.model_dump(mode="json");raw["allocation"]["mode"]=mode;raw["allocation"]["optimizer"]["cost_weight"]=cost
        variants.append(StrategySpec.model_validate(raw))
    spec=ExperimentSpec(name="synthetic comparison",base=req.strategy,variants=tuple(variants),
        development=TimeRange(start=START,end=START+timedelta(minutes=2)),
        validation=TimeRange(start=START+timedelta(minutes=2),end=START+timedelta(minutes=4)),
        holdout=TimeRange(start=START+timedelta(minutes=4),end=START+timedelta(minutes=7)))
    ref=freeze_experiment(req,spec,ctx,allow_write=True)
    value=json.loads(Path(ref.path).read_text())
    result=run_experiment(ctx,ref,grant(value["plan_hash"]),allow_write=True)
    assert result["status"]=="succeeded"
    manifest=reference(ctx.output("experiments/"+result["experiment_id"]+"/attempt-000001/manifest.json"))
    comp=json.loads((Path(manifest.path).parent/"comparison.json").read_text())
    assert len(comp["baseline_deltas"])==6
    selected=select_candidate(ctx,manifest,req.strategy.identity,reason="synthetic human review",approved_by="fixture",allow_write=True)
    confirmation_ref=freeze_confirmation(ctx,selected,min_net_return=-1.,max_drawdown=1.,allow_write=True)
    plan,_=load_plan(ctx,confirmation_ref)
    final=run_plan(ctx,confirmation_ref,grant(plan["plan_hash"],True),allow_write=True)
    assert final["purpose"]=="confirmation"
    assert not list(ctx.output('confirmations').rglob('*.html'))
    outcome=json.loads(ctx.output('confirmations/'+plan['plan_hash']+'.json').read_text())
    assert outcome['live_permission'] is False
    final_native=Path(final['native_manifest']['path']).parent
    assert 'id="confirmation-summary"' in (final_native/'report.zh-CN.html').read_text()
    assert 'synthetic human review' in (final_native/'report.zh-CN.html').read_text()
    trial=reference(ctx.output('trials/'+final['trial_id']+'/manifest.json'))
    rebuilt=rebuild_report(ctx,trial,name='confirmation-rebuilt',allow_write=True)
    assert 'id="confirmation-summary"' in (Path(rebuilt.path).parent/'report.zh-CN.html').read_text()
    # Old confirmation manifests are still readable; rebuild them into a full Event.
    from bfbt.strategy_research.runtime import publish_manifest
    legacy=ctx.output('legacy-confirmation');legacy.mkdir()
    publish_manifest(legacy,{'version':'strategy-confirmation-report/v1','outcome':outcome,'trial':trial.model_dump(mode='json')})
    old_rebuilt=rebuild_report(ctx,reference(legacy/'manifest.json'),name='legacy-confirmation-rebuilt',allow_write=True)
    old_html=(Path(old_rebuilt.path).parent/'report.zh-CN.html').read_text()
    assert 'data-report-target="analysis"' in old_html and 'id="confirmation-summary"' in old_html
    with pytest.raises(ValueError,match="already opened"):
        freeze_confirmation(ctx,selected,min_net_return=-1.,max_drawdown=1.,allow_write=True)


def test_legacy_payload_and_unsupported_bindings():
    from pydantic import ValidationError
    old=StrategySpec(name="legacy",template="periodic_rank",allocation=AllocationSpec(mode="equal_weight"))
    assert "optimizer" not in old.model_dump()["allocation"] and "decision_offset_seconds" not in old.model_dump()
    with pytest.raises(ValidationError,match="periodic_rank"):
        StrategySpec(name="bad",template="buffered_rank",buffer_exit_quantile=.3,allocation=strategy().allocation)


@pytest.mark.parametrize("bad",[None,float("nan"),float("inf"),-1.])
def test_invalid_risk_return_is_not_zero(tmp_path,bad):
    root=tmp_path/"data/backtest/task";root.mkdir(parents=True);ctx=RuntimeContext(root)
    path,frame=history(root)
    frame=frame.with_columns(pl.when((pl.col("symbol")=="ETHUSDT")&(pl.col("return_time")==START)).then(pl.lit(bad,dtype=pl.Float64)).otherwise(pl.col("simple_return")).alias("simple_return"))
    with pytest.raises(ValueError,match="invalid"):
        publish_history(ctx,frame,name="invalid",dataset_identity="d",universe_identity="u",sources=(reference(path),),allow_write=True)


def test_delayed_known_at_and_true_zero_return(tmp_path):
    path,frame=history(tmp_path)
    frame.with_columns(pl.when(pl.col("symbol")=="ETHUSDT").then(0.).otherwise(pl.col("simple_return")).alias("simple_return")).write_parquet(path)
    zero=estimate(path,["ETHUSDT"],START,risk_spec())
    assert zero["beta"][zero["symbols"].index("ETHUSDT")]==0
    frame.with_columns(pl.when(pl.col("symbol")=="ETHUSDT").then(pl.col("known_at")+timedelta(days=30)).otherwise(pl.col("known_at")).alias("known_at")).write_parquet(path)
    assert "ETHUSDT" in estimate(path,["ETHUSDT"],START,risk_spec())["excluded"]


def test_missing_daily_bar_invalidates_adjacent_returns(tmp_path):
    root=tmp_path/"data/backtest/task";root.mkdir(parents=True);ctx=RuntimeContext(root)
    days=pl.DataFrame([dict(symbol="BTCUSDT",open_time=START+timedelta(hours=i),close_time=START+timedelta(hours=i+1),
        close=100.+i,is_complete=True,dataset_version="d",interval="1h") for i in range(24*5) if i!=24+5])
    p=root/"hours.parquet";days.write_parquet(p)
    ref=from_bars(ctx,reference(p),name="gap",dataset_identity="d",universe_identity="u",base_interval="1h",allow_write=True)
    _,returns=load_history(ctx,ref)
    frame=pl.read_parquet(returns)
    assert frame.height==2  # No day1→day2 or day2→day3 across the incomplete second day.
    assert frame["return_time"].to_list()==[START+timedelta(days=4),START+timedelta(days=5)]


def test_missing_signal_and_unknown_held_risk_never_manufacture_zero(tmp_path):
    from types import SimpleNamespace
    path,frame=history(tmp_path)
    policy=make_policy(strategy(),path)
    policy.signal_source=policy.signal_source.with_columns(pl.lit(False).alias("valid"))
    position=pl.DataFrame({"symbol":["DELISTED"],"quantity":[2.]})
    at=START+timedelta(minutes=1)
    policy.on_close(closed_at=at,positions=position,account=SimpleNamespace(equity=1000.),marks={"DELISTED":100.},pending_symbols=set(),config=engine_kwargs()["config"])
    value=json.loads(policy.events[-1]["reason"])
    assert value["outcome"]["status"]=="input_invalid" and value["target"]=={"DELISTED":.2}
    assert value["risk_model"] is None


def test_funding_mixed_clock_with_risk_checkpoint(tmp_path):
    from bfbt.config.backtest import BacktestConfig
    path,_=history(tmp_path)
    kw=engine_kwargs();raw=kw["config"].model_dump(mode="python");raw["execution"]["funding"]["enabled"]=True
    kw.update(config=BacktestConfig.model_validate(raw),funding_dataset_version="fund-a57")
    funding=pl.DataFrame([dict(funding_time=START+timedelta(minutes=m),symbol=s,funding_rate=.001,mark_price=100.,dataset_version="fund-a57")
        for m,s in [(2,"BTCUSDT"),(4,"BTCUSDT"),(4,"ETHUSDT"),(6,"BTCUSDT")]]).lazy()
    continuous=run_v2_backtest(signals(),_targets(),_rankings(),_bars(),None,funding,strategy_policy=make_policy(strategy(),path),**kw)
    raw["performance"].update(mode="chunked",chunk_interval="2m",max_process_rss_mib=3072)
    kw.update(config=BacktestConfig.model_validate(raw),output_root=tmp_path/"funded")
    actual=run_v2_backtest_chunked(signals(),_targets(),_rankings(),_bars(),None,funding,strategy_policy=make_policy(strategy(),path),**kw)
    assert_frame_equal(actual.result.returns.collect().drop("run_id"),continuous.result.returns.collect().drop("run_id"))
    assert_frame_equal(actual.funding_events.collect().drop("run_id"),continuous.funding_events.drop("run_id"))
    engines=list((tmp_path/"funded").rglob("engine.json"))
    assert engines and all(json.loads(p.read_text())["checkpoint_codec_version"]=="risk-allocation-v2-state/v7" for p in engines)


def test_allocation_pages_are_bounded_and_all_decisions_reachable(tmp_path):
    from bfbt.strategy_research.allocation_reports import allocation_views
    from bfbt.engine.v2 import STRATEGY_EVENT_SCHEMA
    rows=[]
    for i in range(105):
        at=START+timedelta(minutes=i)
        item={"outcome":{"status":"input_invalid","reason":"fixture"},"current":{},"target":{},"selected":{},"risk_model":None}
        rows.append({"timestamp":at,"decision_time":at,"symbol":"*","action":"allocation_decision","reason":json.dumps(item),"strategy_id":"fixture"})
        # Finish immediately so this models a bounded outstanding queue rather than 105 open plans.
        actual={"actual":{},"pending_exits":[],"estimated_risk_on_actual":{"status":"unavailable","volatility":None,"beta":None},"max_weight_deviation":0.}
        rows.append({"timestamp":at,"decision_time":at,"symbol":"*","action":"allocation_actual","reason":json.dumps(actual),"strategy_id":"fixture"})
    p=tmp_path/"events.parquet";pl.DataFrame(rows,schema=STRATEGY_EVENT_SCHEMA).write_parquet(p)
    root=tmp_path/"pages";summary=allocation_views(p,root)
    assert summary["decisions"]==105 and summary["estimated_cost_total"] is None
    fragment=(root/'view.zh-CN.fragment').read_text()
    assert fragment.count('class="allocation-record"')==105
    assert not list(root.glob('*.html')) and '不可用' in fragment
    assert '2025-' in fragment and 'allocation-next-decision' in fragment


@pytest.mark.parametrize("side",["long","short","long_short"])
def test_initial_cash_decision_and_all_supported_directions(tmp_path,side):
    path,_=history(tmp_path)
    s=strategy(max_weight=1.).model_copy(update={"side":side,"decision_offset_seconds":0})
    out=run_v2_backtest(signals(),_targets(),_rankings(),_bars(),None,None,strategy_policy=make_policy(s,path),**engine_kwargs())
    first=out.strategy_events.filter(pl.col("action")=="allocation_decision").row(0,named=True)
    assert first["decision_time"]==START
    decision=json.loads(first["reason"])
    assert decision["outcome"]["status"]=="optimal"
    assert out.linked_trades.item(0,"fill_time")==START+timedelta(minutes=1)
    weights=decision["target"]
    if side=="long":assert all(w>=0 for w in weights.values())
    if side=="short":assert all(w<=0 for w in weights.values())


def test_beta_limit_and_independent_solution_postcheck(monkeypatch):
    m=model();m["beta"]=[1.,.5,1.]
    out=allocate(m,{"A":1,"B":1},{},risk_spec(max_weight=1.,max_beta=.55,cost_weight=0.),side="long",cost_rate=0.)
    assert out["risk"]["beta"]<=.550001 and out["weights"]["A"]==pytest.approx(.1,abs=1e-4)
    import cvxpy as cp
    original=cp.Problem.solve
    def corrupt(self,*a,**kw):
        result=original(self,*a,**kw)
        for variable in self.variables():
            if variable.shape==(2,):variable.value=np.array([5.,5.])
        return result
    monkeypatch.setattr(cp.Problem,"solve",corrupt)
    out=allocate(m,{"A":1,"B":1},{},risk_spec(max_weight=1.),side="long",cost_rate=0.)
    assert out["status"]=="solver_error" and out["reason"].startswith("postcheck:")


def test_daily_0805_decision_is_next_minute_not_midnight(tmp_path):
    path,_=history(tmp_path)
    s=strategy().model_copy(update={"rebalance":"1d","decision_offset_seconds":300})
    out=run_v2_backtest(signals(),_targets(),_rankings(),_bars(),None,None,strategy_policy=make_policy(s,path),**engine_kwargs())
    assert out.strategy_events.filter(pl.col("action")=="allocation_decision")["decision_time"].to_list()==[START+timedelta(minutes=5)]
    assert out.linked_trades.item(0,"fill_time")==START+timedelta(minutes=6)


def test_failure_is_reduce_only_even_when_prices_drift(tmp_path):
    from types import SimpleNamespace
    path,frame=history(tmp_path)
    frame.filter(pl.col("symbol")=="ETHUSDT").write_parquet(path)
    policy=make_policy(strategy(),path);at=START+timedelta(minutes=1)
    positions=pl.DataFrame({"symbol":["BTCUSDT"],"quantity":[2.]})
    policy.on_close(closed_at=at,positions=positions,account=SimpleNamespace(equity=1000.),marks={"BTCUSDT":100.},pending_symbols=set(),config=engine_kwargs()["config"])
    policy.set_trade_open_symbols({"BTCUSDT"},{"BTCUSDT"})
    request=policy.decide(opened_at=at+timedelta(minutes=1),scheduled=None,positions=positions,
        account=SimpleNamespace(equity=1000.),marks={"BTCUSDT":90.},pending_symbols=set(),config=engine_kwargs()["config"])
    assert request.item(0,"target_weight")==.18


def test_numerical_versions_are_bound_to_plan_and_checkpoint(tmp_path,monkeypatch):
    from bfbt.strategy_research.service import freeze,load_plan,_execute
    import bfbt.strategy_research.risk_policy as rp
    ctx,req=risk_prepared(tmp_path)
    ref=freeze(req,ctx,allow_write=True);plan,_=load_plan(ctx,ref)
    assert set(plan["numerical_environment"])=={"numpy","scipy","scikit-learn","cvxpy","clarabel"}
    with pytest.raises(ValueError,match="numerical environment"):
        _execute(ctx,{**plan,"numerical_environment":{}},req)
    path,_=history(tmp_path);old=make_policy(strategy(),path).checkpoint()
    monkeypatch.setattr(rp,"numerical_environment",lambda:{"fixture":"different"})
    with pytest.raises(ValueError,match="identity"):
        make_policy(strategy(),path).restore(old)


def test_margin_reserve_and_transaction_budget_participate_in_tiers():
    out=allocate(model(),{"A":1},{},risk_spec(max_weight=1.),side="long",cost_rate=.001,margin_fraction=.8,leverage=1.)
    assert out["tier"]==.75 and out["estimated_margin_and_cost"]<=.8
    empty=allocate(model(),{"A":1},{},risk_spec(max_weight=1.),side="long",cost_rate=.001,margin_fraction=.1,leverage=1.)
    assert empty["status"]=="infeasible"


def test_hundred_symbol_causal_risk_and_forty_position_solve(tmp_path):
    rng=np.random.default_rng(57);benchmark=rng.normal(0,.008,180)
    names=[f"S{i:03d}" for i in range(100)]
    values={s:benchmark*(.5+i/100)+rng.normal(0,.01,180) for i,s in enumerate(names)}
    values["BTCUSDT"]=benchmark
    rows=[{"return_time":START-timedelta(days=179-i),"known_at":START-timedelta(days=179-i),"symbol":s,"simple_return":float(v)} for s,series in values.items() for i,v in enumerate(series)]
    path=tmp_path/"hundred.parquet";pl.DataFrame(rows).write_parquet(path)
    spec=RiskAllocationSpec(cost_weight=.5)
    m=estimate(path,names,START,spec)
    selected={s:1 for s in names[:20]};selected.update({s:-1 for s in names[-20:]})
    out=allocate(m,selected,{},spec,side="long_short",cost_rate=.0006,margin_fraction=.99,leverage=2.)
    assert out["status"]=="optimal"
    assert len(out["weights"])==40
    assert out["risk"]["volatility"]<=.150001 and abs(out["risk"]["beta"])<=.100001


def test_readiness_checks_new_numeric_stack_and_bad_grid_has_clear_error(tmp_path,monkeypatch):
    from bfbt.showcase.doctor import doctor
    import importlib.metadata
    original=importlib.metadata.version
    def version(name):
        if name=="clarabel":raise importlib.metadata.PackageNotFoundError(name)
        return original(name)
    monkeypatch.setattr(importlib.metadata,"version",version)
    result=doctor(project_root=Path.cwd(),output_root=tmp_path)
    dep=next(c for c in result["checks"] if c["check_id"]=="runtime.dependencies")
    assert dep["status"]=="fail" and "clarabel" in dep["summary"]
    from bfbt.strategy_research.contracts import ExperimentSpec,TimeRange
    legacy=StrategySpec(name="legacy",template="periodic_rank",allocation=AllocationSpec(mode="equal_weight"))
    with pytest.raises(ValueError,match="optimizer parameters require"):
        ExperimentSpec(name="bad grid",base=legacy,development=TimeRange(start=START,end=START+timedelta(days=1)),
            validation=TimeRange(start=START+timedelta(days=1),end=START+timedelta(days=2)),
            holdout=TimeRange(start=START+timedelta(days=2),end=START+timedelta(days=3)),grid={"allocation.optimizer.cost_weight":(0.,1.)})


def test_internal_candidate_copies_and_base_policy_cannot_silently_skip_optimizer(tmp_path):
    from bfbt.strategy_research.policy import StrategyPolicy
    from bfbt.strategy_research.service import inspect_request
    from bfbt.strategy_research.experiments import freeze_experiment
    from bfbt.strategy_research.contracts import ExperimentSpec,TimeRange
    ctx,request=prepared(tmp_path)
    with pytest.raises(ValueError,match="RiskAllocationPolicy"):
        StrategyPolicy(strategy())
    copied=request.model_copy(update={"strategy":strategy()})
    with pytest.raises(ValueError,match="risk_history contract"):
        inspect_request(copied,ctx)
    spec=ExperimentSpec(name="unsupported mixed binding",base=request.strategy,variants=(strategy(),),
        development=TimeRange(start=START,end=START+timedelta(minutes=2)),
        validation=TimeRange(start=START+timedelta(minutes=2),end=START+timedelta(minutes=4)),
        holdout=TimeRange(start=START+timedelta(minutes=4),end=START+timedelta(minutes=7)))
    with pytest.raises(ValueError,match="risk_history contract"):
        freeze_experiment(request,spec,ctx,allow_write=True)
    assert not list(ctx.output("plans").glob("*.json"))


def test_comparison_missing_ambiguous_control_and_escaping(tmp_path):
    from bfbt.strategy_research.reports import write_experiment_report
    base={'candidate_id':'a'*64,'phase':'validation','status':'succeeded','strategy':strategy().model_dump(mode='json')}
    equal=json.loads(json.dumps(base));equal['strategy']['allocation']['mode']='risk_equal_weight'
    other={**equal,'candidate_id':'b'*64}
    failed={**base,'candidate_id':'c'*64,'status':'failed','error':'<script>unsafe</script>'}
    root=tmp_path/'comparison';root.mkdir()
    write_experiment_report({'rows':[equal,other,failed],'spec':{'grid':{}},'holdout_status':'sealed'},root)
    comp=json.loads((root/'comparison.json').read_text())
    assert not comp['baseline_deltas'] and all(r['delta_return'] is None for r in comp['rows'])
    page=(root/'report.zh-CN.html').read_text()
    assert '同资格池等权' in page and 'data-metric-view="risk"' in page
    assert '<script>unsafe</script>' not in page and 'page-size' in page
