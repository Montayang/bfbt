"""Stable Agent-callable strategy research commands. Researchers need no Python."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Annotated
import typer
from bfbt.agent.contracts import AuthorizationGrant, AgentActionClass
from bfbt.strategy_research.contracts import ResearchRequest, StrategySpec, SignalSpec, ExperimentSpec, BenchmarkRequest, FileRef
from bfbt.strategy_research.runtime import RuntimeContext, InheritedAdmission, read_metadata, reference, write_json, verify_manifest
from bfbt.strategy_research.rules import capabilities
from bfbt.strategy_research import service, experiments, signals, jobs
from bfbt.strategy_research.benchmarks import BenchmarkSpec, freeze_benchmark, run_benchmark

app=typer.Typer(no_args_is_help=True,help="Review signals and trading rules, run Event experiments and independent confirmation.")

def output(value):
    if hasattr(value,"model_dump"):value=value.model_dump(mode="json")
    typer.echo(json.dumps(value,ensure_ascii=False,indent=2,sort_keys=True,default=str,allow_nan=False))

def read(path):
    if path.name==".env" or path.name.startswith(".env."):raise ValueError("sensitive input is not a research contract")
    return read_metadata(path)

def operation(fn):
    try: return fn()
    except (ValueError,PermissionError,FileExistsError,FileNotFoundError,BlockingIOError) as exc:
        typer.echo(str(exc),err=True);raise typer.Exit(2) from exc

@app.callback()
def context(ctx:typer.Context,
    task_root: Annotated[Path,typer.Option(help="All generated artifacts stay inside this task.")]=Path("data/backtest/strategy-task"),
    read_root: Annotated[list[Path] | None,typer.Option(help="Explicit immutable source roots.")]=None,
    managed_proof: Annotated[str | None,typer.Option(help="Management adapter JSON with actual inherited descriptor/path pairs.")]=None,
    borrowed_writer: Annotated[bool,typer.Option(help="Management controller already owns the task writer.")]=False,
    writer_lock: Annotated[Path | None,typer.Option(help="Canonical task writer, if different from state/writer.lock.")]=None):
    proof=InheritedAdmission(tuple((int(fd),str(p)) for fd,p in json.loads(managed_proof))) if managed_proof else None
    ctx.obj=RuntimeContext(task_root,tuple(read_root or ()),managed=proof is not None,admission=proof,borrowed_writer=borrowed_writer,writer_lock=writer_lock)

@app.command("capabilities")
def discover():output(capabilities())

@app.command()
def schema(kind:str="request"):
    from bfbt.portfolio.risk_allocation import RiskAllocationSpec
    kinds={"request":ResearchRequest,"strategy":StrategySpec,"signal":SignalSpec,"experiment":ExperimentSpec,"benchmark":BenchmarkSpec,"benchmark-request":BenchmarkRequest,"authorization":AuthorizationGrant}
    kinds["risk-allocation"]=RiskAllocationSpec
    if kind not in kinds:raise typer.BadParameter("choose "+", ".join(kinds))
    output(kinds[kind].model_json_schema())

@app.command("pin")
def pin_source(ctx:typer.Context,path:Path):
    def run():
        resolved=path.resolve(strict=True)
        if not any(resolved.is_relative_to(p) for p in (ctx.obj.task_root,*ctx.obj.read_roots)):raise ValueError("source is outside approved read roots")
        return reference(resolved)
    output(operation(run))

@app.command("signal-publish")
def signal_publish(ctx:typer.Context,source:Path,spec:Path,adapter:str="scores",allow_write:bool=False):
    def run():
        import polars as pl
        config=SignalSpec.model_validate(read(spec))
        pinned=reference(source);ctx.obj.verify(pinned)
        import pyarrow.parquet as pq
        metadata=pq.ParquetFile(source).metadata
        if metadata.num_rows>ctx.obj.max_signal_rows or sum(metadata.row_group(i).total_byte_size for i in range(metadata.num_row_groups))>ctx.obj.max_signal_bytes:raise ValueError("signal source exceeds decode budget")
        frame=pl.scan_parquet(source)
        if adapter=="predictions":return signals.from_predictions(frame,config,ctx.obj,allow_write=allow_write)
        if adapter!="scores":raise ValueError("choose scores or predictions; native/external FactorResult uses from_factor API")
        return signals.publish_signal(frame,config,ctx.obj,allow_write=allow_write)
    output(operation(run))

@app.command("draft")
def draft(ctx:typer.Context,request:Path):
    def run():
        value=ResearchRequest.model_validate(read(request))
        _,signal,_,_,_,config=service.inspect_request(value,ctx.obj)
        return {"version":"strategy-workflow/v2","user_text":value.user_text,"strategy_sheet":service.strategy_sheet(value,config,signal),
            "stages":["signal_binding","rule_review","experiment_freeze","event_research","human_event_selection","independent_event_confirmation","evidence_handoff"],
            "next":"Resolve questions, review costs, then freeze; Matrix evidence is optional and never a hard strategy gateway"}
    output(operation(run))

@app.command("freeze")
def freeze(ctx:typer.Context,request:Path,allow_write:bool=False):
    output(operation(lambda:service.freeze(ResearchRequest.model_validate(read(request)),ctx.obj,allow_write=allow_write)))

@app.command("experiment-plan")
def experiment_plan(ctx:typer.Context,request:Path,spec:Path,allow_write:bool=False):
    output(operation(lambda:experiments.freeze_experiment(ResearchRequest.model_validate(read(request)),ExperimentSpec.model_validate(read(spec)),ctx.obj,allow_write=allow_write)))

@app.command("authorize")
def authorize_plan(ctx:typer.Context,plan:Path,approved_by:Annotated[str,typer.Option()],note:Annotated[str,typer.Option()],formal:bool=False,hours:int=24,acknowledge_costs:bool=False,allow_write:bool=False):
    def run():
        if not allow_write:raise PermissionError("recording authorization requires write authorization")
        if not note.strip() or not approved_by.strip() or not 0<hours<=168:raise ValueError("human approval evidence and bounded expiry required")
        raw=read(plan);now=datetime.now(timezone.utc)
        value=AuthorizationGrant(plan_hash=raw["plan_hash"],approved_by=approved_by,note=note,issued_at=now,expires_at=now+timedelta(hours=hours),
            action_class=AgentActionClass.FORMAL_EVENT if formal else AgentActionClass.RESEARCH,
            acknowledgement_codes=("TURNOVER_COST_REVIEW",) if acknowledge_costs else ())
        target=ctx.obj.output(f'authorizations/{value.plan_hash}-{now.strftime("%Y%m%dT%H%M%S%f")}.json')
        with ctx.obj.writer():write_json(target,value.model_dump(mode="json"),immutable=True)
        return reference(target)
    output(operation(run))

@app.command("run")
def run(ctx:typer.Context,plan:Path,grant:Path,allow_write:bool=False,resume:bool=False):
    def call():
        auth=AuthorizationGrant.model_validate(read(grant));ref=reference(plan);raw=read(plan)
        if raw.get("version")=="strategy-experiment-plan/v1":return experiments.run_experiment(ctx.obj,ref,auth,allow_write=allow_write,resume=resume)
        if raw.get("version")=="prediction-benchmark-plan/v1":return run_benchmark(ctx.obj,ref,auth,allow_write=allow_write)
        return service.run_plan(ctx.obj,ref,auth,allow_write=allow_write)
    output(operation(call))

@app.command("start")
def start(ctx:typer.Context,plan:Path,grant:Path,allow_write:bool=False):
    output(operation(lambda:jobs.start(ctx.obj,reference(plan),AuthorizationGrant.model_validate(read(grant)),allow_write=allow_write)))

@app.command("status")
def status(ctx:typer.Context,job_id:str):output(operation(lambda:jobs.status(ctx.obj,job_id)))

@app.command("resume")
def resume(ctx:typer.Context,job_id:str,grant:Path,allow_write:bool=False):
    output(operation(lambda:jobs.resume(ctx.obj,job_id,AuthorizationGrant.model_validate(read(grant)),allow_write=allow_write)))

@app.command("cancel")
def cancel(ctx:typer.Context,job_id:str,allow_write:bool=False):output(operation(lambda:jobs.cancel(ctx.obj,job_id,allow_write=allow_write)))

@app.command("select")
def select(ctx:typer.Context,experiment:Path,candidate_id:str,reason:Annotated[str,typer.Option()],approved_by:Annotated[str,typer.Option()],allow_write:bool=False):
    output(operation(lambda:experiments.select_candidate(ctx.obj,reference(experiment),candidate_id,reason=reason,approved_by=approved_by,allow_write=allow_write)))

@app.command("confirmation-plan")
def confirmation_plan(ctx:typer.Context,selection:Path,min_net_return:Annotated[float,typer.Option()],max_drawdown:Annotated[float,typer.Option()],max_allocation_failures:int=0,max_unknown_actual_risk:int=0,allow_write:bool=False):
    output(operation(lambda:experiments.freeze_confirmation(ctx.obj,reference(selection),min_net_return=min_net_return,max_drawdown=max_drawdown,
        max_allocation_failures=max_allocation_failures,max_unknown_actual_risk=max_unknown_actual_risk,allow_write=allow_write)))

@app.command("report")
def report(ctx:typer.Context,experiment:Path,name:Annotated[str,typer.Option()],allow_write:bool=False):
    from bfbt.strategy_research.reports import rebuild_report
    output(operation(lambda:rebuild_report(ctx.obj,reference(experiment),name=name,allow_write=allow_write)))

@app.command("explain")
def explain(ctx:typer.Context,artifact:Path):
    from bfbt.strategy_research.reports import explain as explain_saved
    output(operation(lambda:explain_saved(ctx.obj,reference(artifact))))


@app.command("allocation-decision")
def allocation_decision(ctx:typer.Context,trial:Path,at:Annotated[datetime,typer.Option()]):
    from bfbt.strategy_research.reports import allocation_decision as evidence
    output(operation(lambda:evidence(ctx.obj,reference(trial),at)))

@app.command("benchmark-plan")
def benchmark_plan(ctx:typer.Context,request:Path,spec:Path,allow_write:bool=False):
    output(operation(lambda:freeze_benchmark((BenchmarkRequest if read(request).get("version")=="benchmark-request/v1" else ResearchRequest).model_validate(read(request)),BenchmarkSpec.model_validate(read(spec)),ctx.obj,allow_write=allow_write)))

@app.command("recipe-publish")
def recipe_publish(ctx:typer.Context,definition:Path,allow_write:bool=False):
    from bfbt.strategy_research.library import RecipeDefinition,publish_recipe
    output(operation(lambda:publish_recipe(ctx.obj,RecipeDefinition.model_validate(read(definition)),allow_write=allow_write)))

@app.command("recipe-list")
def recipe_list(ctx:typer.Context,manifest:Annotated[list[Path] | None,typer.Option()]=None):
    from bfbt.strategy_research.library import discover
    output(operation(lambda:discover(ctx.obj,tuple(reference(p) for p in (manifest or [])))))


@app.command("signal-from-study")
def signal_from_study(ctx:typer.Context,manifest:Path,feature_set:str,method:str,name:str,direction_reason:str,
    phase:Annotated[list[str] | None,typer.Option()]=None,allow_write:bool=False):
    output(operation(lambda:signals.from_saved_study(ctx.obj,reference(manifest),feature_set=feature_set,method=method,name=name,
        direction_reason=direction_reason,phases=tuple(phase or ("dev","validation")),allow_write=allow_write)))

@app.command("signal-list")
def signal_list(ctx:typer.Context,manifest:Annotated[list[Path] | None,typer.Option()]=None):
    def run():
        refs=[reference(p) for p in manifest] if manifest else [reference(p) for p in sorted(ctx.obj.output("signals").glob("*/manifest.json"))]
        values=[]
        for ref in refs:
            bundle,spec,_=signals.load_signal(ctx.obj,ref)
            values.append({"identity":bundle["identity"],"spec":spec.model_dump(mode="json"),"manifest":ref.model_dump(mode="json")})
        return values
    output(operation(run))

@app.command("signal-resolve")
def signal_resolve(ctx:typer.Context,name:str,manifest:Annotated[list[Path],typer.Option()],identity:str | None=None):
    output(operation(lambda:signals.resolve_signal(ctx.obj,tuple(reference(p) for p in manifest),name=name,identity=identity)))


@app.command("risk-from-bars")
def risk_from_bars(ctx:typer.Context,source:Path,name:Annotated[str,typer.Option()],dataset_identity:Annotated[str,typer.Option()],
    universe_identity:Annotated[str,typer.Option()],base_interval:str="1d",allow_write:bool=False):
    from bfbt.strategy_research.risk_data import from_bars
    output(operation(lambda:from_bars(ctx.obj,reference(source),name=name,dataset_identity=dataset_identity,
        universe_identity=universe_identity,base_interval=base_interval,allow_write=allow_write)))


@app.command("risk-publish")
def risk_publish(ctx:typer.Context,source:Path,name:Annotated[str,typer.Option()],dataset_identity:Annotated[str,typer.Option()],
    universe_identity:Annotated[str,typer.Option()],allow_write:bool=False):
    def run():
        import polars as pl
        from bfbt.strategy_research.risk_data import publish_history
        ref=reference(source);ctx.obj.verify(ref)
        return publish_history(ctx.obj,pl.scan_parquet(source),name=name,dataset_identity=dataset_identity,
            universe_identity=universe_identity,sources=(ref,),allow_write=allow_write)
    output(operation(run))


@app.command("review")
def review_strategy(ctx:typer.Context,request:Path,name:Annotated[str,typer.Option()],previous:Path | None=None,allow_write:bool=False):
    def run():
        if not allow_write:raise PermissionError("review publication requires write authorization")
        from bfbt.strategy_research.allocation_reports import review
        from bfbt.strategy_research.runtime import publish_manifest
        req=ResearchRequest.model_validate(read(request));_,sig,_,_,_,cfg=service.inspect_request(req,ctx.obj)
        prior=None
        if previous is not None:prior=read(ctx.obj.verify(reference(previous)))
        target=ctx.obj.output("reviews/"+name)
        with ctx.obj.writer():
            review(service.strategy_sheet(req,cfg,sig),target,previous=prior)
            publish_manifest(target,{"version":"strategy-review/v1","request_identity":req.identity})
        return reference(target/"manifest.json")
    output(operation(run))


@app.command("allocation-comparison-plan")
def allocation_comparison(ctx:typer.Context,request:Path,spec:Path,allow_write:bool=False):
    def run():
        req=ResearchRequest.model_validate(read(request))
        experiment=ExperimentSpec.model_validate(read(spec))
        optimizer=req.strategy.allocation.optimizer
        if optimizer is None or optimizer.cost_weight<=0:raise ValueError("comparison requires a positive risk/cost allocation policy")
        variants=[]
        for mode,cost in (("risk_equal_weight",0.),("risk_optimized",0.),("risk_optimized",optimizer.cost_weight)):
            raw=req.strategy.model_dump(mode="json");raw["allocation"]["mode"]=mode;raw["allocation"]["optimizer"]["cost_weight"]=cost
            variants.append(StrategySpec.model_validate(raw))
        raw=experiment.model_dump(mode="json");raw.update(base=req.strategy.model_dump(mode="json"),grid={},variants=[v.model_dump(mode="json") for v in variants])
        return experiments.freeze_experiment(req,ExperimentSpec.model_validate(raw),ctx.obj,allow_write=allow_write)
    output(operation(run))
