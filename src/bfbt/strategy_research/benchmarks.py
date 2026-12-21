"""Fixed Matrix mappings are prediction evidence, never a strategy parameter search."""
from __future__ import annotations
from datetime import timedelta
import json
from math import floor
import polars as pl
from pydantic import Field
from typing import Literal
from bfbt.config.common import StrictModel
from bfbt.config.backtest import BacktestConfig
from bfbt.config.durations import duration_seconds
from bfbt.data.hashing import content_sha256
from bfbt.engine.fast_matrix.target_schedule import TARGET_SCHEDULE_SCHEMA, build_target_schedule
from bfbt.engine.fast_matrix.kernel import run_fast_matrix
from bfbt.engine.fast_matrix.chunked import run_fast_matrix_chunked
from bfbt.artifacts.matrix import MatrixResearchStore
from bfbt.strategy_research.contracts import ResearchRequest, BenchmarkRequest, FileRef
from bfbt.strategy_research.runtime import read_metadata, reference, write_json
from bfbt.strategy_research.service import PROJECT, authorize, inspect_sources
from bfbt.artifacts.environment import capture_environment

class BenchmarkSpec(StrictModel):
    version: Literal["prediction-benchmark/v1"]="prediction-benchmark/v1"
    mapping: Literal["top_bottom_20_equal", "long_top_20_equal", "reverse_top_bottom_20_equal"]="top_bottom_20_equal"
    rebalance: str="1d"
    gross: float=Field(default=1.,gt=0)
    signal_missing: Literal["error"]="error"
    terminal: Literal["flatten_last_open"]="flatten_last_open"

def freeze_benchmark(request: ResearchRequest, spec: BenchmarkSpec,ctx,*,allow_write=False):
    if not allow_write: raise PermissionError("benchmark freeze requires write authorization")
    seconds=duration_seconds(spec.rebalance);base=duration_seconds(request.base_interval)
    if seconds%base: raise ValueError("benchmark clock must be a multiple of base interval")
    raw=request.backtest.model_dump(mode="json")
    raw["engine"]={"backend":"fast_matrix","purpose":"research"}
    raw["missing_price"]=None
    raw["risk"].update(symbol_exits={},portfolio_exits={},cooldown_bars=0)
    raw["portfolio"]["sizing"]={"mode":"target_weight","weighting":"equal","target_gross_exposure":spec.gross,"target_net_exposure":spec.gross if spec.mapping=="long_top_20_equal" else 0.}
    raw["portfolio"]["holding"]={"mode":"independent","existing_signal":"add"}
    raw["portfolio"]["constraints"]={}
    raw["portfolio"]["selection"]={"mode":"rank_set","clock":"rebalance","lag":0,"long":{"ranks":[1]},"short":{"ranks":[] if spec.mapping=="long_top_20_equal" else [2]}}
    raw["schedule"].update(rebalance_interval=spec.rebalance)
    raw["run"].update(name="fixed-prediction-benchmark",start=request.period.start.isoformat(),end=request.period.end.isoformat())
    config=BacktestConfig.model_validate(raw)
    inspect_sources(request,ctx,config)
    from bfbt.engine.fast_matrix.capabilities import plan_backend
    if plan_backend(config).selected_backend!="fast_matrix": raise ValueError("frozen benchmark is not Matrix-compatible")
    group={"spec":spec.model_dump(mode="json"),"config":config.model_dump(mode="json"),"market":{k:v.model_dump(mode="json") for k,v in request.market.items()},"period":request.period.model_dump(mode="json"),
           "dataset":request.dataset_identity,"universe":request.universe_identity}
    value={"version":"prediction-benchmark-plan/v1","request":request.model_dump(mode="json"),"spec":spec.model_dump(mode="json"),"config":config.model_dump(mode="json"),
           "comparison_group":content_sha256(group),"environment":json.loads(capture_environment(PROJECT).to_json()),
           "turnover_upper_bound":2*spec.gross*((request.period.end-request.period.start).total_seconds()/seconds+1),
           "cost_bps_one_way":(float(config.execution.fee.taker_bps or 0) if config.execution.fee.model=="fixed_bps" else 0)+(float(config.execution.slippage.bps or 0) if config.execution.slippage.model=="fixed_bps" else 0)}
    identity=content_sha256(value);path=ctx.output("plans/benchmark-"+identity[:24]+".json")
    with ctx.writer():write_json(path,{**value,"plan_hash":identity},immutable=True)
    return reference(path)

def run_benchmark(ctx,ref,grant,*,allow_write=False):
    if not allow_write: raise PermissionError("benchmark execution requires write authorization")
    plan=read_metadata(ctx.verify(ref))
    if plan.get("version")!="prediction-benchmark-plan/v1" or content_sha256({k:v for k,v in plan.items() if k!="plan_hash"})!=plan["plan_hash"]: raise ValueError("invalid benchmark plan")
    authorize(grant,plan["plan_hash"])
    if json.loads(capture_environment(PROJECT).to_json())!=plan["environment"]:raise ValueError("benchmark environment changed")
    request=(BenchmarkRequest if plan["request"].get("version")=="benchmark-request/v1" else ResearchRequest).model_validate(plan["request"]);spec=BenchmarkSpec.model_validate(plan["spec"]);config=BacktestConfig.model_validate(plan["config"])
    bundle,signal,frame,paths,_,_=inspect_sources(request,ctx,config)
    if "TURNOVER_COST_REVIEW" not in grant.acknowledgement_codes and (config.execution.fee.model!="zero" or config.execution.slippage.model!="zero"):
        raise PermissionError("cost-bearing benchmark requires TURNOVER_COST_REVIEW acknowledgement")
    step=timedelta(seconds=duration_seconds(spec.rebalance));base=timedelta(seconds=duration_seconds(request.base_interval))
    delay=base*config.schedule.signal_delay_bars
    terminal=request.period.end-base
    time=request.period.start;rows=[];times=[]
    data=frame.filter((pl.col("decision_time")>=request.period.start)&(pl.col("decision_time")<terminal-delay)).collect(engine="streaming")
    while time+delay<terminal:
        if len(times)>ctx.max_signal_rows:raise ValueError("benchmark schedule budget exceeded")
        part=data.filter(pl.col("decision_time")==time)
        if part.is_empty() or part.filter(~pl.col("valid")).height:raise ValueError("fixed benchmark has unavailable signal; no implicit missing-signal liquidation")
        scores=sorted(((str(r["symbol"]),float(r["score"])*signal.direction) for r in part.to_dicts()),key=lambda p:(-p[1],p[0]))
        count=max(1,floor(len(scores)*.2))
        if spec.mapping!="long_top_20_equal" and len(scores)<2:raise ValueError("two-sided benchmark requires at least two eligible symbols")
        chosen=[(s,spec.gross/count if spec.mapping=="long_top_20_equal" else spec.gross/(2*count)) for s,_ in scores[:count]]
        if spec.mapping!="long_top_20_equal":chosen.extend((s,-spec.gross/(2*count)) for s,_ in scores[-count:])
        if spec.mapping=="reverse_top_bottom_20_equal":chosen=[(s,-w) for s,w in chosen]
        for symbol,weight in chosen:
            rows.append({"signal_time":time,"fill_time":time+delay,"symbol":symbol,"target_weight":weight,"source_signal_id":bundle["identity"],
                         "factor_version":bundle["identity"],"universe_version":signal.universe_identity,"portfolio_version":plan["comparison_group"]})
        times.append(time+delay);time+=step
    if not times:raise ValueError("benchmark range does not contain an entry and terminal execution bar")
    times.append(terminal)
    schedule=build_target_schedule(pl.DataFrame(rows,schema=TARGET_SCHEDULE_SCHEMA),rebalance_times=tuple(times),parent_manifest_sha256=ref.sha256)
    market_identity=content_sha256({k:v.model_dump(mode="json") for k,v in request.market.items()})
    def scan(name):
        if name not in paths:return None
        f=pl.scan_parquet(paths[name]);col="funding_time" if name=="funding" else "open_time"
        return f.filter((pl.col(col)>=request.period.start)&(pl.col(col)<request.period.end))
    with ctx.writer():
        ctx.admit()
        kwargs=dict(config=config,market_identity=market_identity,mark_bars=scan("mark_bars"),funding=scan("funding"))
        if config.matrix_missing_price and config.matrix_missing_price.audit_storage:kwargs["workspace_root"]=ctx.output("workspaces/prediction-benchmarks")
        if config.performance.mode=="chunked":result=run_fast_matrix_chunked(schedule,scan("bars"),**kwargs)
        else:result=run_fast_matrix(schedule,scan("bars"),max_market_rows=config.performance.max_input_rows_per_chunk,**kwargs)
        manifest=MatrixResearchStore(ctx.output("prediction-benchmarks")).publish(result,schedule,resolved_config=config.model_dump(mode="json"),market_identity=market_identity,
            research_context={"role":"fixed_prediction_benchmark","comparison_group":plan["comparison_group"],"benchmark":spec.model_dump(mode="json"),"signal_identity":bundle["identity"],
                              "selection_authority":"No strategy promotion; Event experiments are independent","source_plan":ref.model_dump(mode="json")})
    return manifest.model_dump(mode="json")
