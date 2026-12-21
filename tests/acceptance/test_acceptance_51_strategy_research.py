"""Synthetic strategy contracts, causal Event state and research isolation."""
from datetime import timedelta
import json
from pathlib import Path
import polars as pl
import pytest
from polars.testing import assert_frame_equal
from test_acceptance_18_v2_e2e import START, VERSION, _config, _bars, _targets, _rankings
from bfbt.config.backtest import BacktestConfig
from bfbt.engine.v2 import run_v2_backtest, run_v2_backtest_chunk
from bfbt.engine.v2_chunked import run_v2_backtest_chunked
from bfbt.strategy_research.contracts import StrategySpec, AllocationSpec, EntryRule, ExperimentSpec, TimeRange
from bfbt.strategy_research.policy import StrategyPolicy

UTC = pl.Datetime("ms", "UTC")
def spec(**kw):
    return StrategySpec(name="synthetic long", template="conditional_fixed", max_hold_seconds=60,
                        allocation=AllocationSpec(max_positions=1), **kw)
def config(chunked=False):
    raw = _config().model_dump(mode="python")
    raw["portfolio"]["sizing"] = {"mode":"fixed_notional", "notional_amount":100, "reverse_policy":"flatten_then_open"}
    raw["portfolio"]["holding"] = {"mode":"independent", "existing_signal":"ignore"}
    raw["risk"]["symbol_exits"]["stop_loss"]["enabled"] = False
    raw["run"]["end"] = START+timedelta(minutes=7)
    if chunked: raw["performance"].update(mode="chunked",chunk_interval="1m",max_process_rss_mib=2048)
    return BacktestConfig.model_validate(raw)
def signals():
    return pl.DataFrame([{"signal_time":START+timedelta(minutes=i), "rank_source_time":START+timedelta(minutes=i),
                          "symbol":s,"score":v,"valid":True,"side":"LONG"}
                         for i in range(6) for s,v in [("BTCUSDT",2.),("ETHUSDT",1.)]]).with_columns(pl.col("signal_time").cast(UTC),pl.col("rank_source_time").cast(UTC)).lazy()
def run(s=None, c=None, **extra):
    c = c or config()
    return run_v2_backtest(signals(),_targets(),_rankings(),_bars(),None,None,config=c,base_interval="1m",
        portfolio_version="synthetic-strategy",bars_dataset_version=VERSION,mark_dataset_version=None,funding_dataset_version=None,
        strategy_policy=StrategyPolicy(s or spec(),base_interval="1m"),**extra)

def test_timeout_uses_actual_fill_and_next_bar():
    result=run()
    trades=result.linked_trades
    assert trades.item(0,"fill_time")==START+timedelta(minutes=1)
    assert trades.item(1,"fill_time")==START+timedelta(minutes=3)
    assert trades.item(1,"side")=="SELL"
    assert result.strategy_events.filter(pl.col("reason")=="max_holding_time").height
    assert result.checkpoint.strategy_state["version"]=="strategy-state/v1"

def test_risk_exit_has_priority_and_policy_does_not_assume_requested_fill():
    raw=config().model_dump(mode="python")
    raw["risk"]["symbol_exits"]["stop_loss"].update(enabled=True,distance=.01)
    result=run(c=BacktestConfig.model_validate(raw))
    assert result.risk_events.height>0
    assert result.linked_trades.filter(pl.col("source_event_id").is_not_null()).height>0

def test_capacity_and_cooldown_are_actual_state():
    result=run(spec(cooldown_seconds=180))
    assert result.result.positions.collect().group_by("timestamp").len()["len"].max()<=1
    assert result.strategy_events.filter(pl.col("reason")=="cooldown").height>0

def test_strategy_identity_and_chunked_resume_equivalence(tmp_path):
    c=config(True); s=spec(cooldown_seconds=120)
    kwargs=dict(config=c,base_interval="1m",portfolio_version="synthetic-strategy",bars_dataset_version=VERSION,
                mark_dataset_version=None,funding_dataset_version=None,execution_start=START,execution_end=START+timedelta(minutes=7),output_root=tmp_path/"chunks")
    actual=run_v2_backtest_chunked(signals(),_targets(),_rankings(),_bars(),None,None,strategy_policy=StrategyPolicy(s,base_interval="1m"),**kwargs)
    resumed=run_v2_backtest_chunked(signals(),_targets(),_rankings(),_bars(),None,None,strategy_policy=StrategyPolicy(s,base_interval="1m"),**kwargs)
    continuous=run(s)
    for frame in (actual,resumed):
        assert_frame_equal(frame.result.returns.collect().drop("run_id"),continuous.result.returns.collect().drop("run_id"))
        assert_frame_equal(frame.linked_trades.collect().drop("run_id","instruction_id"),continuous.linked_trades.drop("run_id","instruction_id"))
    assert actual.audit_result_hash==resumed.audit_result_hash

def test_grid_budget_and_disjoint_times():
    args=dict(name="grid",base=spec(),development=TimeRange(start=START,end=START+timedelta(days=1)),
        validation=TimeRange(start=START+timedelta(days=1),end=START+timedelta(days=2)),
        holdout=TimeRange(start=START+timedelta(days=2),end=START+timedelta(days=3)))
    grid=ExperimentSpec(**args,grid={"entry.threshold":(.2,.4),"allocation.notional":(50,100)})
    assert len(grid.candidates())==4
    with pytest.raises(ValueError,match="budget"): ExperimentSpec(**args,grid={"entry.threshold":(.2,.4)},trial_budget=1)
    with pytest.raises(ValueError,match="disjoint"): ExperimentSpec(**{**args,"holdout":args["development"]})

from datetime import datetime, timezone
from bfbt.strategy_research.contracts import SignalSpec, ResearchRequest
from bfbt.strategy_research.runtime import RuntimeContext, reference, verify_manifest
from bfbt.strategy_research.signals import publish_signal, load_signal
from bfbt.strategy_research.service import freeze, run_plan, load_plan
from bfbt.agent.contracts import AuthorizationGrant, AgentActionClass

def prepared(tmp_path):
    root=tmp_path/"data/backtest/task"
    root.mkdir(parents=True)
    ctx=RuntimeContext(root)
    _bars().collect().write_parquet(root/"bars.parquet")
    from test_acceptance_17_event_report import _snapshot
    raw=_snapshot().model_dump(mode="json")
    raw.update(dataset_version="snapshot-a18")
    raw["datasets"][0].update(dataset_version=VERSION,available_from=START.isoformat(),available_to=(START+timedelta(days=1)).isoformat())
    (root/"snapshot.json").write_text(json.dumps(raw))
    (root/"provenance.txt").write_text("Synthetic causal input fixture; no real performance claim")
    sigspec=SignalSpec(name="synthetic",unit="score",horizon="1m",direction_reason="predeclared hypothesis",dataset_identity=VERSION,
        universe_identity="synthetic-universe",source_kind="factor",qualification="causal_factor",source_refs=(reference(root/"provenance.txt"),))
    frame=signals().with_columns(pl.col("signal_time").alias("decision_time"),pl.col("signal_time").alias("available_at"))
    ref=publish_signal(frame,sigspec,ctx,allow_write=True)
    raw=config().model_dump(mode="python");raw["missing_price"]={}
    request=ResearchRequest(user_text="做多最强的币，最多一币，最长持有一分钟",strategy=spec(),signal_manifest=ref,
        market={"bars":reference(root/"bars.parquet"),"snapshot":reference(root/"snapshot.json")},backtest=BacktestConfig.model_validate(raw),base_interval="1m",
        bars_version=VERSION,dataset_identity=VERSION,universe_identity="synthetic-universe",period=TimeRange(start=START,end=START+timedelta(minutes=7)))
    return ctx,request

def grant(identity,formal=False):
    now=datetime.now(timezone.utc)
    return AuthorizationGrant(plan_hash=identity,action_class=AgentActionClass.FORMAL_EVENT if formal else AgentActionClass.RESEARCH,
        approved_by="synthetic test",issued_at=now-timedelta(seconds=1),expires_at=now+timedelta(hours=1),acknowledgement_codes=("TURNOVER_COST_REVIEW",))

def test_native_publication_and_saved_signal_tampering(tmp_path):
    ctx,request=prepared(tmp_path)
    ref=freeze(request,ctx,allow_write=True)
    plan,_=load_plan(ctx,ref)
    result=run_plan(ctx,ref,grant(plan["plan_hash"]),allow_write=True)
    assert result["status"]=="succeeded" and result["native_run_id"].startswith("a17-")
    assert Path(result["native_report"]).is_file()
    assert Path(result["files"]["rule_events.parquet"]["path"]).is_file()
    # Idempotent publication verifies actual native economics, not only the pointer.
    assert run_plan(ctx,ref,grant(plan["plan_hash"]),allow_write=True)["trial_id"]==result["trial_id"]
    Path(request.signal_manifest.path).write_text("tampered")
    with pytest.raises(ValueError,match="identity changed"):load_signal(ctx,request.signal_manifest)

def test_future_signal_and_absolute_units_rejected(tmp_path):
    ctx,request=prepared(tmp_path)
    _,ss,frame=load_signal(ctx,request.signal_manifest)
    with pytest.raises(ValueError,match="future"):
        publish_signal(frame.with_columns((pl.col("available_at")+timedelta(minutes=1)).alias("available_at")),ss,ctx,allow_write=True)
    bad=request.model_copy(update={"strategy":request.strategy.model_copy(update={"entry":EntryRule(operator="score_level",threshold=.01,unit="return_fraction")})})
    with pytest.raises(ValueError,match="unit"):freeze(bad,ctx,allow_write=True)

def test_managed_mode_requires_adapter_and_paths_are_bounded(tmp_path):
    ctx,request=prepared(tmp_path)
    managed=RuntimeContext(ctx.task_root,managed=True)
    with pytest.raises(PermissionError,match="admission"):managed.admit()
    with pytest.raises(ValueError,match="escapes"):ctx.output("../../outside")
    outside=tmp_path/"other";outside.write_text("a")
    with pytest.raises(ValueError,match="approved read roots"):ctx.verify(reference(outside))

from bfbt.strategy_research.experiments import freeze_experiment, run_experiment, select_candidate, freeze_confirmation

def test_experiment_selection_confirmation_and_rebuild(tmp_path):
    ctx,request=prepared(tmp_path)
    periods=[TimeRange(start=START+timedelta(minutes=a),end=START+timedelta(minutes=b)) for a,b in [(0,2),(2,4),(4,7)]]
    experiment=ExperimentSpec(name="synthetic comparison",base=request.strategy,development=periods[0],validation=periods[1],holdout=periods[2],
        grid={"allocation.notional":(50.,100.)})
    ref=freeze_experiment(request,experiment,ctx,allow_write=True)
    plan=json.loads(Path(ref.path).read_text())
    result=run_experiment(ctx,ref,grant(plan["plan_hash"]),allow_write=True)
    assert result["status"]=="succeeded" and len(result["rows"])==4
    assert result["holdout_status"]=="sealed_not_opened"
    assert len(list(ctx.output("cache/signal-slices").iterdir()))==2
    experiment_path=ctx.output(f'experiments/{result["experiment_id"]}/attempt-000001/manifest.json')
    old=experiment_path.read_bytes()
    choice=select_candidate(ctx,reference(experiment_path),experiment.candidates()[0].identity,reason="stable validation, predeclared small exposure",approved_by="synthetic researcher",allow_write=True)
    final=freeze_confirmation(ctx,choice,min_net_return=-1.,max_drawdown=1.,allow_write=True)
    finalplan,_=load_plan(ctx,final)
    with pytest.raises(PermissionError):run_plan(ctx,final,grant(finalplan["plan_hash"]),allow_write=True)
    outcome=run_plan(ctx,final,grant(finalplan["plan_hash"],formal=True),allow_write=True)
    assert outcome["purpose"]=="confirmation"
    assert list(ctx.output("confirmations").glob("*.json"))
    with pytest.raises(ValueError,match="already opened"):freeze_confirmation(ctx,choice,min_net_return=-1.,max_drawdown=1.,allow_write=True)
    from bfbt.strategy_research.reports import rebuild_report
    new=rebuild_report(ctx,reference(experiment_path),name="new-view",allow_write=True)
    assert Path(new.path).exists() and experiment_path.read_bytes()==old
    page=ctx.output("reports/new-view/report.zh-CN.html").read_text()
    assert "参数敏感性" in page and "rule_events.parquet" in page and "experiment-data" in page


def test_failure_records_every_candidate_and_resume_is_explicit(tmp_path,monkeypatch):
    ctx,request=prepared(tmp_path)
    periods=[TimeRange(start=START+timedelta(minutes=a),end=START+timedelta(minutes=b)) for a,b in [(0,2),(2,4),(4,7)]]
    experiment=ExperimentSpec(name="failing fixture",base=request.strategy,development=periods[0],validation=periods[1],holdout=periods[2],grid={"allocation.notional":(50.,100.)})
    ref=freeze_experiment(request,experiment,ctx,allow_write=True);plan=json.loads(Path(ref.path).read_text())
    import bfbt.strategy_research.experiments as module
    def fail(*args,**kw):raise RuntimeError("synthetic injected worker failure")
    monkeypatch.setattr(module,"_execute",fail)
    result=run_experiment(ctx,ref,grant(plan["plan_hash"]),allow_write=True)
    assert [r["status"] for r in result["rows"]]==["failed","not_run","not_run","not_run"]
    with pytest.raises(ValueError,match="explicit resume"):run_experiment(ctx,ref,grant(plan["plan_hash"]),allow_write=True)


def test_cli_and_agent_use_same_contract():
    from typer.testing import CliRunner
    from bfbt.cli import app
    cli=CliRunner()
    for prefix in (["research","strategy"],["agent","strategy"]):
        result=cli.invoke(app,[*prefix,"capabilities"])
        assert result.exit_code==0,result.output
        assert json.loads(result.output)["backend"]=="event"
        assert cli.invoke(app,[*prefix,"schema","--kind","request"]).exit_code==0


def test_fixed_matrix_benchmark_is_real_and_distinct(tmp_path):
    from bfbt.strategy_research.benchmarks import BenchmarkSpec,freeze_benchmark,run_benchmark
    ctx,request=prepared(tmp_path)
    ref=freeze_benchmark(request,BenchmarkSpec(rebalance="1m"),ctx,allow_write=True)
    plan=json.loads(Path(ref.path).read_text())
    value=run_benchmark(ctx,ref,grant(plan["plan_hash"]),allow_write=True)
    assert value["run_id"].startswith("fm-")
    assert ctx.output("prediction-benchmarks/"+value["run_id"]+"/manifest.json").is_file()

@pytest.mark.parametrize("side",["long","short","long_short"])
def test_periodic_templates_and_native_target_weights(side):
    s=StrategySpec(name="ranked",template="periodic_rank",side=side,rebalance="1m",entry=EntryRule(threshold=.5),
        allocation=AllocationSpec(mode="equal_weight",max_positions=2))
    raw=config().model_dump(mode="python")
    raw["portfolio"]["sizing"]={"mode":"target_weight","weighting":"equal","target_gross_exposure":.4,"target_net_exposure":.4 if side=="long" else -.4 if side=="short" else 0.}
    result=run(s,BacktestConfig.model_validate(raw))
    positions=result.result.positions.collect()
    if side=="long":assert positions["quantity"].min()>0
    elif side=="short":assert positions["quantity"].max()<0
    else:assert positions["quantity"].min()<0<positions["quantity"].max()


def test_crossing_requires_prior_observation_and_missing_breaks_it():
    s=spec(entry=EntryRule(operator="score_cross",threshold=1.5,unit="score"))
    data=signals().with_columns(pl.when(pl.col("signal_time")==START).then(.5).otherwise(pl.col("score")).alias("score"))
    c=config()
    result=run_v2_backtest(data,_targets(),_rankings(),_bars(),None,None,config=c,base_interval="1m",portfolio_version="crossing",
        bars_dataset_version=VERSION,mark_dataset_version=None,funding_dataset_version=None,strategy_policy=StrategyPolicy(s,base_interval="1m"))
    assert result.linked_trades.item(0,"fill_time")==START+timedelta(minutes=2)
    no_initial=run(s)
    assert no_initial.linked_trades.is_empty()


def test_rule_library_preserves_supported_recipe_and_rejects_unbounded_code(tmp_path):
    from bfbt.strategy_research.library import RecipeDefinition,publish_recipe,discover
    ctx,request=prepared(tmp_path)
    recipe=RecipeDefinition(name="long fixed",description="fixed exits",hypothesis="momentum persists",input_conditions=("causal comparable score",),strategy=request.strategy,example_request="做多前20%，固定金额",author="synthetic")
    ref=publish_recipe(ctx,recipe,allow_write=True)
    assert discover(ctx,(ref,))["recipes"][0]["definition"]["strategy"]==request.strategy.model_dump(mode="json")
    with pytest.raises(ValueError):StrategySpec.model_validate({**request.strategy.model_dump(),"runtime_python":"arbitrary code"})


def test_grid_includes_fixed_and_trailing_exit_distances(tmp_path):
    from bfbt.strategy_research.service import execution_config
    ctx,request=prepared(tmp_path)
    args=dict(name="risk grid",base=request.strategy,development=TimeRange(start=START,end=START+timedelta(minutes=2)),
        validation=TimeRange(start=START+timedelta(minutes=2),end=START+timedelta(minutes=4)),holdout=TimeRange(start=START+timedelta(minutes=4),end=START+timedelta(minutes=7)))
    grid=ExperimentSpec(**args,grid={"exits.stop_loss":(.01,.02),"exits.take_profit":(.02,.04)})
    assert len(grid.candidates())==4
    for candidate in grid.candidates():
        config=execution_config(request.model_copy(update={"strategy":candidate}))
        assert config.risk.symbol_exits.stop_loss.distance==candidate.exits.stop_loss
        assert config.risk.symbol_exits.take_profit.distance==candidate.exits.take_profit


def test_actual_lease_descriptor_and_canonical_inode(tmp_path):
    import fcntl
    from bfbt.strategy_research.runtime import InheritedAdmission
    lock=tmp_path/"canonical.lock";lock.touch()
    other=tmp_path/"other.lock";other.touch()
    with lock.open("r+") as stream:
        proof=InheritedAdmission(((stream.fileno(),str(lock)),))
        with pytest.raises(PermissionError,match="exclusive"):proof()
        fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        proof()
        with pytest.raises(PermissionError,match="canonical"):InheritedAdmission(((stream.fileno(),str(other)),))()
        # Validator did not unlock or replace the lease.
        with lock.open("r+") as rival:
            with pytest.raises(BlockingIOError):fcntl.flock(rival,fcntl.LOCK_EX|fcntl.LOCK_NB)


def _wait_for_terminal_status(ctx, job_id, timeout_seconds=90):
    """Bound the test by elapsed time, including process startup on busy CI runners."""
    import time
    from bfbt.strategy_research import jobs

    deadline = time.monotonic() + timeout_seconds
    while True:
        status = jobs.status(ctx, job_id)
        if status["status"] not in {"starting", "running"}:
            return status
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            pytest.fail(f"Job {job_id} still {status['status']} after {timeout_seconds}s")
        time.sleep(min(0.1, remaining))


def test_background_job_returns_and_records_exact_identity(tmp_path):
    from bfbt.strategy_research import jobs
    ctx,request=prepared(tmp_path)
    ref=freeze(request,ctx,allow_write=True);plan,_=load_plan(ctx,ref)
    started=jobs.start(ctx,ref,grant(plan["plan_hash"]),allow_write=True)
    value = _wait_for_terminal_status(ctx, started["job_id"])
    assert value["status"]=="succeeded",value
    assert value["start_ticks"] and value["namespace"]
    assert Path(started["log"]).is_file()


def test_saved_multifactor_adapter_preserves_native_units_and_folds(tmp_path):
    from test_acceptance_47_multifactor import make_panel
    from bfbt.application.multifactor import run_multifactor
    from bfbt.strategy_research.signals import from_saved_study
    study_spec,panel=make_panel(tmp_path)
    # Source remains a real native synthetic study, not fabricated provenance.
    result=run_multifactor(study_spec,panel,output_root=tmp_path/"studies",workspace_root=tmp_path/"work",allow_write=True,allow_research=True)
    study=tmp_path/"studies"/result["run_id"]
    ctx=RuntimeContext(tmp_path/"data/backtest/target",read_roots=(tmp_path,))
    ref=from_saved_study(ctx,reference(study/"manifest.json"),feature_set="base",method="ols",name="OLS signal",direction_reason="predeclared",allow_write=True)
    manifest,saved,frame=load_signal(ctx,ref)
    assert saved.unit=="simple_return" and saved.horizon==study_spec.horizon
    assert saved.model_evidence and frame.collect()["model_id"].n_unique()>0


def test_natural_language_cli_closed_loop_without_stage_patching(tmp_path):
    from typer.testing import CliRunner
    from bfbt.cli import app
    ctx,request=prepared(tmp_path)
    runner=CliRunner();prefix=["agent","strategy","--task-root",str(ctx.task_root)]
    def call(*args):
        result=runner.invoke(app,[*prefix,*map(str,args)])
        assert result.exit_code==0,result.output
        return json.loads(result.output)
    reqpath=ctx.output("request.json");reqpath.write_text(request.model_dump_json())
    ex=ExperimentSpec(name="natural language fixture",base=request.strategy,
        development=TimeRange(start=START,end=START+timedelta(minutes=2)),validation=TimeRange(start=START+timedelta(minutes=2),end=START+timedelta(minutes=4)),
        holdout=TimeRange(start=START+timedelta(minutes=4),end=START+timedelta(minutes=7)),grid={"exits.stop_loss":(.01,.02)})
    expath=ctx.output("experiment.json");expath.write_text(ex.model_dump_json())
    sheet=call("draft",reqpath)
    assert sheet["strategy_sheet"]["user_text"]==request.user_text
    plan=call("experiment-plan",reqpath,expath,"--allow-write")
    auth=call("authorize",plan["path"],"--approved-by","synthetic human","--note","current synthetic experiment approval","--acknowledge-costs","--allow-write")
    result=call("run",plan["path"],auth["path"],"--allow-write")
    manifest=ctx.output(f'experiments/{result["experiment_id"]}/attempt-000001/manifest.json')
    assert call("explain",manifest)["holdout_status"]=="sealed_not_opened"
    choice=call("select",manifest,ex.candidates()[0].identity,"--reason","explicit human selection","--approved-by","synthetic human","--allow-write")
    final=call("confirmation-plan",choice["path"],"--min-net-return","-1","--max-drawdown","1","--allow-write")
    finalauth=call("authorize",final["path"],"--approved-by","synthetic human","--note","current synthetic final approval","--formal","--allow-write")
    outcome=call("run",final["path"],finalauth["path"],"--allow-write")
    explanation=call("explain",ctx.output("trials/"+outcome["trial_id"]+"/manifest.json"))
    assert explanation["purpose"]=="confirmation" and "rule_reasons" in explanation
    assert call("report",manifest,"--name","another-report","--allow-write")["path"].endswith("manifest.json")


def test_task_scoped_holdout_lineage_ignores_display_aliases(tmp_path):
    from bfbt.strategy_research.experiments import holdout_lineage
    ctx,request=prepared(tmp_path)
    other=request.model_copy(update={"user_text":"another name","strategy":request.strategy.model_copy(update={"name":"renamed strategy"})})
    assert holdout_lineage(request,request.period)==holdout_lineage(other,other.period)


def test_source_guard_authorization_and_cancel_do_not_publish_false_success(tmp_path):
    ctx,request=prepared(tmp_path)
    ref=freeze(request,ctx,allow_write=True);plan,_=load_plan(ctx,ref)
    wrong=grant("f"*64)
    with pytest.raises(PermissionError):run_plan(ctx,ref,wrong,allow_write=True)
    with pytest.raises(InterruptedError):run_plan(ctx,ref,grant(plan["plan_hash"]),allow_write=True,cancelled=lambda:True)
    assert not list(ctx.output("trials").glob("*/manifest.json"))
    bars=Path(request.market["bars"].path);bars.write_bytes(bars.read_bytes()+b"x")
    with pytest.raises(ValueError,match="identity changed"):run_plan(ctx,ref,grant(plan["plan_hash"]),allow_write=True)


def test_prediction_benchmark_does_not_require_a_trading_strategy(tmp_path):
    from bfbt.strategy_research.contracts import BenchmarkRequest
    from bfbt.strategy_research.benchmarks import BenchmarkSpec,freeze_benchmark,run_benchmark
    ctx,request=prepared(tmp_path)
    data={k:v for k,v in request.model_dump(mode="json").items() if k in BenchmarkRequest.model_fields and k!="version"}
    value=BenchmarkRequest.model_validate(data)
    ref=freeze_benchmark(value,BenchmarkSpec(rebalance="1m"),ctx,allow_write=True)
    plan=json.loads(Path(ref.path).read_text())
    assert run_benchmark(ctx,ref,grant(plan["plan_hash"]),allow_write=True)["run_id"].startswith("fm-")


def test_pending_exit_does_not_release_capacity_before_real_fill():
    s=spec(entry=EntryRule(threshold=1.),cooldown_seconds=120)
    b=_bars().filter(~((pl.col("symbol")=="BTCUSDT")&(pl.col("open_time")==START+timedelta(minutes=3))))
    raw=config().model_dump(mode="python");raw["missing_price"]={}
    result=run_v2_backtest(signals(),_targets(),_rankings(),b,None,None,config=BacktestConfig.model_validate(raw),base_interval="1m",portfolio_version="pending-budget",
        bars_dataset_version=VERSION,mark_dataset_version=None,funding_dataset_version=None,strategy_policy=StrategyPolicy(s,base_interval="1m"))
    btc_exit=result.linked_trades.filter((pl.col("symbol")=="BTCUSDT")&(pl.col("side")=="SELL"))
    assert btc_exit.item(0,"fill_time")==START+timedelta(minutes=4)
    eth_entry=result.linked_trades.filter((pl.col("symbol")=="ETHUSDT")&(pl.col("side")=="BUY"))
    assert eth_entry.item(0,"fill_time")>=btc_exit.item(0,"fill_time")


def test_native_chunk_cancellation_resumes_without_economic_drift(tmp_path):
    from bfbt.engine.v2_chunked import run_v2_backtest_chunked
    c=config(True);s=spec(cooldown_seconds=120)
    kwargs=dict(config=c,base_interval="1m",portfolio_version="resume-policy",bars_dataset_version=VERSION,mark_dataset_version=None,funding_dataset_version=None,
                execution_start=START,execution_end=START+timedelta(minutes=7),output_root=tmp_path/"workspace")
    calls=0
    def cancel_after_two():
        nonlocal calls
        calls+=1;return calls>2
    with pytest.raises(InterruptedError):
        run_v2_backtest_chunked(signals(),_targets(),_rankings(),_bars(),None,None,strategy_policy=StrategyPolicy(s,base_interval="1m"),cancelled=cancel_after_two,**kwargs)
    resumed=run_v2_backtest_chunked(signals(),_targets(),_rankings(),_bars(),None,None,strategy_policy=StrategyPolicy(s,base_interval="1m"),**kwargs)
    fresh=run_v2_backtest_chunked(signals(),_targets(),_rankings(),_bars(),None,None,strategy_policy=StrategyPolicy(s,base_interval="1m"),**{**kwargs,"output_root":tmp_path/"fresh"})
    assert resumed.result.diagnostics["resumed_chunks"]==2
    assert resumed.result.result_hash==fresh.result.result_hash
    assert resumed.audit_result_hash==fresh.audit_result_hash


def test_fade_and_trailing_rules_use_existing_native_risk_engine():
    from bfbt.strategy_research.contracts import ExitParameters
    s=StrategySpec(name="trailing",template="conditional_trailing",allocation=AllocationSpec(max_positions=1),
        entry=EntryRule(operator="score_level",threshold=1.5,unit="score"),fade_threshold=.5,exits=ExitParameters(trailing_stop=.01,trailing_activation=.001))
    raw=config().model_dump(mode="python")
    raw["risk"]["symbol_exits"]["trailing_stop"].update(enabled=True,distance=.01,activation_distance=.001)
    rising=_bars().with_columns(pl.when((pl.col("symbol")=="BTCUSDT")&(pl.col("open_time")==START+timedelta(minutes=1)))
        .then(110.).otherwise(pl.col("high")).alias("high"))
    result=run_v2_backtest(signals(),_targets(),_rankings(),rising,None,None,config=BacktestConfig.model_validate(raw),base_interval="1m",portfolio_version="trailing",
        bars_dataset_version=VERSION,mark_dataset_version=None,funding_dataset_version=None,strategy_policy=StrategyPolicy(s,base_interval="1m"))
    assert result.risk_events.filter(pl.col("event_type")=="trailing_stop").height>0
    data=signals().with_columns(pl.when(pl.col("signal_time")>=START+timedelta(minutes=1)).then(0.).otherwise(pl.col("score")).alias("score"))
    fixed=spec(fade_threshold=.5,entry=EntryRule(operator="score_level",threshold=1.5,unit="score"))
    result=run_v2_backtest(data,_targets(),_rankings(),_bars(),None,None,config=config(),base_interval="1m",portfolio_version="fade",
        bars_dataset_version=VERSION,mark_dataset_version=None,funding_dataset_version=None,strategy_policy=StrategyPolicy(fixed,base_interval="1m"))
    assert result.strategy_events.filter(pl.col("reason")=="signal_fade").height>0


def test_native_factor_bridge_retains_validity_version_and_unit(tmp_path):
    from bfbt.factors.base import FactorResult
    from bfbt.strategy_research.signals import from_factor
    ctx,request=prepared(tmp_path)
    _,signal,_=load_signal(ctx,request.signal_manifest)
    source=signals().select(pl.col("signal_time").alias("timestamp"),"symbol",pl.col("score").alias("value"),
        pl.lit(False).alias("is_valid"),pl.lit("source input condition failed").alias("invalid_reason"))
    native=FactorResult(source,"accepted-external","release-and-implementation-hash",VERSION,"synthetic-universe","1m")
    ref=from_factor(native,signal,ctx,allow_write=True)
    _,_,frame=load_signal(ctx,ref);frame=frame.collect()
    assert frame["valid"].sum()==0 and frame["model_id"].unique().to_list()==[native.factor_version]


def test_periodic_missing_signal_retains_actual_holdings():
    s=StrategySpec(name="hold missing",template="periodic_rank",side="long",rebalance="1m",entry=EntryRule(threshold=.5),allocation=AllocationSpec(mode="equal_weight",max_positions=1))
    raw=config().model_dump(mode="python")
    raw["portfolio"]["sizing"]={"mode":"target_weight","weighting":"equal","target_gross_exposure":.4,"target_net_exposure":.4}
    data=signals().with_columns((pl.col("signal_time")==START).alias("valid"))
    result=run_v2_backtest(data,_targets(),_rankings(),_bars(),None,None,config=BacktestConfig.model_validate(raw),base_interval="1m",portfolio_version="missing hold",
        bars_dataset_version=VERSION,mark_dataset_version=None,funding_dataset_version=None,strategy_policy=StrategyPolicy(s,base_interval="1m"))
    assert result.linked_trades.height==1
    assert result.checkpoint.position.positions.height==1


def test_report_interaction_dom_when_node_is_available():
    import shutil,subprocess
    from bfbt.strategy_research.reports import SCRIPT
    node=shutil.which("node")
    if not node:pytest.skip("Node unavailable; the same harness is also executable in the tool V8 runtime")
    harness=Path(__file__).with_name("strategy_report_dom.cjs")
    completed=subprocess.run([node,str(harness)],input=json.dumps({"script":SCRIPT}),text=True,capture_output=True,check=True)
    assert "strategy-report-dom: passed" in completed.stdout


def test_optional_exposure_caps_and_native_cost_buffer_are_not_double_charged():
    s=StrategySpec(name="capacity",template="conditional_fixed",max_hold_seconds=60,
        allocation=AllocationSpec(notional=850,max_positions=1))
    raw=config().model_dump(mode="python");raw["portfolio"]["constraints"]={}
    raw["portfolio"]["sizing"]["notional_amount"]=850
    raw["risk"]["leverage"]=1;raw["capital"]["reserved_cost_buffer"]=100
    result=run(s,BacktestConfig.model_validate(raw))
    assert result.linked_trades.height>0
    assert result.linked_trades.item(0,"notional")==850


class LeaseCheckingPolicy(StrategyPolicy):
    """Test-only observer proves the executing spawned worker owns the real lease."""
    expected_inode=None
    def decide(self,**kwargs):
        import os
        found=False
        for item in Path('/proc/self/fdinfo').iterdir():
            try:
                info=os.fstat(int(item.name))
                if (info.st_dev,info.st_ino)==self.expected_inode and any('FLOCK' in line and 'WRITE' in line for line in item.read_text().splitlines() if line.startswith('lock:')):
                    found=True
            except (OSError,ValueError):continue
        assert found,"native Event worker did not retain the actual admission flock"
        return super().decide(**kwargs)


def test_spawned_event_worker_retains_actual_admission_descriptor(tmp_path):
    import fcntl,os
    lock=tmp_path/'admission.lock'
    with lock.open('w+') as stream:
        fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        inode=os.fstat(stream.fileno())
        policy=LeaseCheckingPolicy(spec(),base_interval='1m');policy.expected_inode=(inode.st_dev,inode.st_ino)
        kwargs=dict(config=config(True),base_interval='1m',portfolio_version='lease-fixture',bars_dataset_version=VERSION,
            mark_dataset_version=None,funding_dataset_version=None,execution_start=START,execution_end=START+timedelta(minutes=2))
        result=run_v2_backtest_chunked(signals(),_targets(),_rankings(),_bars(),None,None,
            strategy_policy=policy,admission_fds=(stream.fileno(),),output_root=tmp_path/'leased',**kwargs)
        ordinary=run_v2_backtest_chunked(signals(),_targets(),_rankings(),_bars(),None,None,
            strategy_policy=StrategyPolicy(spec(),base_interval='1m'),output_root=tmp_path/'ordinary',**kwargs)
        assert result.result.result_hash==ordinary.result.result_hash
        with lock.open('r+') as rival:
            with pytest.raises(BlockingIOError):fcntl.flock(rival,fcntl.LOCK_EX|fcntl.LOCK_NB)


def test_background_cancel_is_idempotent_and_resume_records_new_job(tmp_path):
    from bfbt.strategy_research import jobs
    ctx,request=prepared(tmp_path)
    raw=request.backtest.model_dump(mode="python")
    raw["performance"].update(mode="chunked",chunk_interval="1m",max_process_rss_mib=2048)
    request=request.model_copy(update={"backtest":BacktestConfig.model_validate(raw)})
    ref=freeze(request,ctx,allow_write=True);plan,_=load_plan(ctx,ref)
    started=jobs.start(ctx,ref,grant(plan["plan_hash"]),allow_write=True)
    jobs.cancel(ctx,started["job_id"],allow_write=True)
    flag=ctx.output('jobs/'+started['job_id']+'/cancel.json');first=flag.read_bytes()
    jobs.cancel(ctx,started["job_id"],allow_write=True)
    assert flag.read_bytes()==first
    cancelled = _wait_for_terminal_status(ctx, started["job_id"])
    assert cancelled["status"] == "cancelled", cancelled
    restarted = jobs.resume(ctx, started["job_id"], grant(plan["plan_hash"]), allow_write=True)
    assert restarted["job_id"] != started["job_id"]
    completed = _wait_for_terminal_status(ctx, restarted["job_id"])
    assert completed["status"] == "succeeded", completed
