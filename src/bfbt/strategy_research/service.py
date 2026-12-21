"""Reviewed strategy plans and native Event publication; no alternative account engine."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import polars as pl
from pydantic import model_serializer
from bfbt.agent.contracts import AuthorizationGrant, AgentActionClass
from bfbt.artifacts.environment import capture_environment
from bfbt.artifacts.v2 import V2RunArtifactStore, V2AuditArtifacts
from bfbt.config.backtest import BacktestConfig
from bfbt.config.common import StrictModel
from bfbt.config.durations import duration_seconds
from bfbt.data.hashing import content_sha256
from bfbt.data.manifests import DatasetSnapshotManifest, FactorVersionReference
from bfbt.engine.v2 import run_v2_backtest
from bfbt.engine.v2_chunked import run_v2_backtest_chunked
from bfbt.engine.vectorized import TARGET_SCHEMA
from bfbt.strategy_research.contracts import ResearchRequest, FileRef
from bfbt.strategy_research.policy import StrategyPolicy
from bfbt.strategy_research.rules import validate_binding
from bfbt.strategy_research.runtime import read_metadata, RuntimeContext, reference, write_json, publish_manifest, verify_manifest, verify_native
from bfbt.strategy_research.signals import load_signal

PROJECT = Path(__file__).resolve().parents[3]
class StrategyResolved(StrictModel):
    backtest: BacktestConfig
    strategy: dict
    signal: dict
    request_hash: str
    purpose: str
    confirmation: dict | None = None

    @model_serializer(mode='wrap')
    def legacy(self,handler):
        value=handler(self)
        if self.confirmation is None:value.pop('confirmation',None)
        return value


def authorize(grant: AuthorizationGrant, plan_hash: str, *, formal=False):
    action = AgentActionClass.FORMAL_EVENT if formal else AgentActionClass.RESEARCH
    now = datetime.now(timezone.utc)
    if grant.plan_hash != plan_hash or grant.action_class != action or not grant.issued_at <= now < grant.expires_at:
        raise PermissionError("authorization must be current and bound to this exact plan and action")


def execution_config(request: ResearchRequest, *, formal=False):
    raw = request.backtest.model_dump(mode="json")
    raw["run"].update(start=request.period.start.isoformat(), end=request.period.end.isoformat(), name=request.strategy.name)
    raw["engine"] = {"backend":"event", "purpose":"formal" if formal else "research"}
    for name in ("stop_loss","take_profit","trailing_stop"):
        value=getattr(request.strategy.exits,name)
        if value is not None:
            raw["risk"]["symbol_exits"][name].update(enabled=True,distance=value,long_distance=None,short_distance=None)
    if request.strategy.exits.trailing_activation is not None:
        raw["risk"]["symbol_exits"]["trailing_stop"]["activation_distance"]=request.strategy.exits.trailing_activation
    allocation = request.strategy.allocation
    if allocation.mode in {"equal_weight", "score_weight", "risk_optimized", "risk_equal_weight"}:
        sizing = request.backtest.portfolio.sizing
        gross = allocation.optimizer.gross if allocation.optimizer else (sizing.target_gross_exposure or 1.)
        side = request.strategy.side
        net = gross if side=="long" else -gross if side=="short" else (sizing.target_net_exposure or 0.)
        raw["portfolio"]["sizing"] = {"mode":"target_weight", "weighting":"score" if allocation.mode=="score_weight" else "equal", "target_gross_exposure":gross, "target_net_exposure":net}
    else:
        raw["portfolio"]["sizing"] = {"mode":allocation.mode,"reverse_policy":"flatten_then_open",
            **({"notional_amount":allocation.notional} if allocation.mode=="fixed_notional" else {"fraction":allocation.fraction})}
    raw["portfolio"]["holding"] = {"mode":"independent", "existing_signal":"ignore"}
    raw["schedule"]["rebalance_interval"] = request.strategy.rebalance if request.strategy.template in {"periodic_rank","buffered_rank","cohort_rank"} else request.base_interval
    raw["output"]["root"] = "data/backtest/runs" # Actual runtime root is supplied to the native store.
    raw["output"].update(save_factor_values=False,save_universe=False,save_positions=True,save_trades=True,save_costs=True,render_html=True)
    return BacktestConfig.model_validate(raw)


def inspect_sources(request, ctx: RuntimeContext, config, *, formal=False):
    bundle, signal, frame = load_signal(ctx,request.signal_manifest)
    if (signal.dataset_identity, signal.universe_identity) != (request.dataset_identity, request.universe_identity):
        raise ValueError("bound signal data/universe identities do not match request")
    if formal and signal.qualification=="unverified_external": raise ValueError("unverified external signal cannot be used for confirmation")
    paths = {key:ctx.verify(ref) for key,ref in request.market.items()}
    snapshot = DatasetSnapshotManifest.model_validate(read_metadata(paths["snapshot"]))
    if snapshot.dataset_version != request.backtest.run.dataset_version: raise ValueError("native snapshot identity mismatch")
    references={item.dataset_name:item for item in snapshot.datasets}
    for name, version in (("bars",request.bars_version),("mark_bars",request.mark_version),("funding",request.funding_version)):
        required=name=="bars" or (name=="mark_bars" and (config.valuation.price=="mark_close" or config.risk.trigger_price=="mark")) or (name=="funding" and config.execution.funding.enabled)
        if required and (name not in paths or not version): raise ValueError(f"required versioned market source missing: {name}")
        if name in paths and (name not in references or references[name].dataset_version!=version): raise ValueError(f"snapshot {name} version mismatch")
        if required and (references[name].available_from>request.period.start or references[name].available_to<request.period.end):
            raise ValueError(f"snapshot does not cover execution range: {name}")
    if config.performance.mode=="chunked" and config.performance.max_process_rss_mib is None: raise ValueError("chunked resource budget must be explicit")
    base = duration_seconds(request.base_interval)
    if any(at.timestamp()%base for at in (request.period.start,request.period.end)):raise ValueError("execution boundaries must align to base clock")
    risk_seconds=duration_seconds(config.risk.evaluation_interval)
    if risk_seconds % base: raise ValueError("risk clock must be a multiple of base clock")
    if (request.period.end-request.period.start).total_seconds()<risk_seconds:raise ValueError("execution range must contain a complete risk-clock observation")
    if config.performance.mode=="chunked" and (duration_seconds(config.performance.chunk_interval)%base or duration_seconds(config.performance.chunk_interval)%risk_seconds):
        raise ValueError("chunk clock must be a multiple of base and risk clocks")
    return bundle,signal,frame,paths,snapshot,config


def inspect_request(request: ResearchRequest, ctx: RuntimeContext, *, formal=False):
    # Internal candidate model_copy must enforce the same binding as public JSON validation.
    if (request.strategy.allocation.optimizer is not None)!=(request.risk_history is not None):
        raise ValueError("risk allocation requires a matching frozen risk_history contract")
    config=execution_config(request,formal=formal)
    values=inspect_sources(request,ctx,config,formal=formal)
    validate_binding(request.strategy,values[1],config)
    if request.unresolved:raise ValueError("unresolved research choices: "+"; ".join(request.unresolved))
    if config.missing_price is None:raise ValueError("new strategy plans require an explicit native missing_price policy")
    if duration_seconds(request.strategy.rebalance)%duration_seconds(request.base_interval):raise ValueError("rebalance must be a multiple of base clock")
    if request.strategy.decision_offset_seconds % duration_seconds(request.base_interval):raise ValueError("decision offset must align to base clock")
    if request.risk_history is not None:
        from bfbt.strategy_research.risk_data import load_history
        history,_=load_history(ctx,request.risk_history,request)
        if formal and history["qualification"]!="native_complete_days":raise ValueError("confirmation requires native complete-day risk history")
        if config.execution.fee.model not in {"fixed_bps","zero"} or config.execution.slippage.model not in {"fixed_bps","zero"}:
            raise ValueError("risk allocation requires fixed_bps or explicit zero transaction cost models")
        if config.performance.sparse_execution:raise ValueError("risk allocation requires complete decision-price snapshots; disable sparse_execution")
        limits=config.portfolio.constraints
        if limits.max_gross_exposure is not None and request.strategy.allocation.optimizer.gross>limits.max_gross_exposure:
            raise ValueError("optimizer gross exceeds native account constraint")
        optimizer=request.strategy.allocation.optimizer
        if limits.max_symbol_weight is not None and optimizer.max_weight>limits.max_symbol_weight:
            raise ValueError("optimizer symbol cap exceeds native account constraint")
        if request.strategy.side!="long_short" and limits.max_net_exposure is not None and optimizer.gross>limits.max_net_exposure:
            raise ValueError("optimizer net exposure exceeds native account constraint")
        if duration_seconds(request.base_interval)*config.schedule.signal_delay_bars>=duration_seconds(request.strategy.rebalance):
            raise ValueError("risk delay must be shorter than rebalance")
    return values


def strategy_sheet(request, config, signal):
    fee=(float(config.execution.fee.taker_bps or 0) if config.execution.fee.model=="fixed_bps" else 0.)
    slip=(float(config.execution.slippage.bps or 0) if config.execution.slippage.model=="fixed_bps" else 0.)
    # A conservative full-capacity entry+exit each decision; an estimate, not an economic result.
    seconds=duration_seconds(request.strategy.rebalance if request.strategy.template in {"periodic_rank","buffered_rank","cohort_rank"} else request.base_interval)
    gross=(config.portfolio.sizing.target_gross_exposure or (request.strategy.allocation.notional*request.strategy.allocation.max_positions/config.capital.initial_equity
           if request.strategy.allocation.mode=="fixed_notional" else request.strategy.allocation.fraction*request.strategy.allocation.max_positions))
    daily_upper=2*gross*86400/seconds
    sheet = {"title":request.strategy.name,"user_text":request.user_text,"template":request.strategy.template,"side":request.strategy.side,
            "entry":request.strategy.entry.model_dump(mode="json"),"allocation":request.strategy.allocation.model_dump(mode="json"),
            "signal_unit":signal.unit,"horizon":signal.horizon,"qualification":signal.qualification,
            "decision_clock":config.schedule.factor_interval,"rebalance":request.strategy.rebalance,"fill":"next_bar_open",
            "signal_delay_bars":config.schedule.signal_delay_bars,"risk":config.risk.model_dump(mode="json"),
            "max_hold_seconds":request.strategy.max_hold_seconds,"fade_threshold":request.strategy.fade_threshold,
            "cooldown_seconds":request.strategy.cooldown_seconds,"missing_signal":"block new entry; retain existing risk rules",
            "rank_buffer": {"exit_quantile": request.strategy.buffer_exit_quantile} if request.strategy.template=="buffered_rank" else None,
            "cohort": {"count":request.strategy.cohort_count,"positions_per_batch":request.strategy.cohort_positions,
                       "holding_seconds":duration_seconds(request.strategy.rebalance)*request.strategy.cohort_count,
                       "budget_per_batch":"gross/count at first fill; fixed quantities until expiry",
                       "missing_open":"skip new additions; no later replay", "opposite_existing_side":"skip new allocation; retain cash",
                       "risk_exit":"native aggregate-symbol exit; actual quantities reconciled"} if request.strategy.template=="cohort_rank" else None,
            "terminal":"mark existing positions; report pending exits; no invented forced fill",
            "period":request.period.model_dump(mode="json"),"cost_bps_one_way":fee+slip,
            "turnover_upper_bound_per_day":daily_upper,"estimated_cost_upper_bound_per_day":daily_upper*(fee+slip)/10000,
            "cost_warning":"TURNOVER_COST_REVIEW" if daily_upper*(fee+slip)/10000>.01 else None,
            "estimate_note":"Conservative capacity bound, not expected return or a substitute for realized turnover",
            "assumptions":request.assumptions,"decisions":request.decisions,"unresolved":request.unresolved}

    if config.capital.isolated:
        sheet["isolated_margin"] = {
            **config.capital.isolated.model_dump(mode="json"),
            "surveillance": "every complete base mark bar, mandatory",
            "priority": "isolated transfer before discretionary exits",
            "loss_limit": "per symbol collateral including settled funding",
            "cost_scope": "turnover estimate excludes liquidation penalty",
        }
    if request.strategy.template != "buffered_rank":sheet.pop("rank_buffer")
    if request.strategy.template != "cohort_rank":sheet.pop("cohort")
    if request.strategy.decision_offset_seconds:sheet["decision_offset_seconds"]=request.strategy.decision_offset_seconds
    if request.risk_history is not None:
        sheet["risk_allocation"]={"policy":request.strategy.allocation.optimizer.model_dump(mode="json"),
            "risk_history":request.risk_history.model_dump(mode="json"),"mode":request.strategy.allocation.mode,
            "objective":"annual variance / volatility budget squared + cost weight * transaction cost / cost scale; no expected-return objective",
            "decision_state":"actual decision-close holdings and causal marks; target frozen before execution",
            "failure":"only proven infeasible triggers tiers; other errors reduce-only; actual unfilled exits remain held",
            "risk_limit":"estimated target risk, not realized risk or drawdown guarantee"}
        evidence=read_metadata(Path(request.risk_history.path))
        sheet["risk_allocation"].update(history_qualification=evidence["qualification"],history_coverage=evidence.get("coverage",{}),
            readiness_note="Coverage metadata does not prove complete rolling windows; each decision validates its own causal window")
    return sheet

def freeze(request: ResearchRequest, ctx: RuntimeContext, *, allow_write=False, formal=False):
    if not allow_write: raise PermissionError("freezing requires write authorization")
    bundle,signal,_,_,_,config=inspect_request(request,ctx,formal=formal)
    environment=json.loads(capture_environment(PROJECT).to_json())
    payload={"version":"strategy-plan/v1","request":request.model_dump(mode="json"),"formal":formal,
             "signal_identity":bundle["identity"],"environment":environment,"sheet":strategy_sheet(request,config,signal)}
    if request.risk_history is not None:
        from bfbt.portfolio.risk_allocation import numerical_environment
        payload["numerical_environment"]=numerical_environment()
    identity=content_sha256(payload)
    with ctx.writer(): write_json(ctx.output(f"plans/plan-{identity[:24]}.json"),{**payload,"plan_hash":identity},immutable=True)
    if request.risk_history is not None:
        from bfbt.strategy_research.allocation_reports import review
        review_root=ctx.output(f"reviews/{identity}")
        if not review_root.exists():
            with ctx.writer():
                review(payload["sheet"],review_root)
                publish_manifest(review_root,{"version":"strategy-review/v1","plan_hash":identity})
    return reference(ctx.output(f"plans/plan-{identity[:24]}.json"))


def load_plan(ctx, ref):
    payload=read_metadata(ctx.verify(ref))
    if payload.get("version")!="strategy-plan/v1": raise ValueError("unsupported strategy plan")
    if content_sha256({k:v for k,v in payload.items() if k!="plan_hash"})!=payload["plan_hash"]: raise ValueError("plan hash mismatch")
    return payload,ResearchRequest.model_validate(payload["request"])


def run_plan(ctx, plan_ref, grant, *, allow_write=False, cancelled=None):
    if not allow_write: raise PermissionError("execution requires write authorization")
    plan,request=load_plan(ctx,plan_ref)
    authorize(grant,plan["plan_hash"],formal=plan["formal"])
    if plan["sheet"]["cost_warning"] and "TURNOVER_COST_REVIEW" not in grant.acknowledgement_codes:
        raise PermissionError("high turnover cost bound requires explicit TURNOVER_COST_REVIEW acknowledgement")
    if json.loads(capture_environment(PROJECT).to_json())!=plan["environment"]: raise ValueError("source/dependency environment changed after plan freeze")
    with ctx.writer():
        ctx.admit()
        if plan["formal"]:
            if "selection" not in plan or "acceptance" not in plan: raise ValueError("confirmation requires frozen Event selection and acceptance criteria")
            from bfbt.strategy_research.experiments import verify_confirmation
            verify_confirmation(ctx,plan,request)
            ledger=ctx.output(f"state/holdout-exposure/{plan['lineage']}.json")
            if ledger.exists():
                recorded=read_metadata(ledger)
                if recorded["plan_hash"]!=plan["plan_hash"]: raise ValueError("holdout already opened under another plan")
            else: write_json(ledger,{"plan_hash":plan["plan_hash"],"status":"opened", "scope":plan["holdout_scope"]},immutable=True)
        value=_execute(ctx,plan,request,cancelled=cancelled)
        if plan["formal"]:
            metrics=value["metrics"]["performance"]
            acceptance=plan["acceptance"]
            outcome={"version":"strategy-confirmation/v1","plan_hash":plan["plan_hash"],"native_run_id":value["native_run_id"],
                     "passed":metrics["total_return"]>=acceptance["min_net_return"] and abs(metrics["max_drawdown"])<=acceptance["max_drawdown"],
                     "acceptance":acceptance,"metrics":metrics,"scope":plan["holdout_scope"],"live_permission":False}
            if request.risk_history is not None:
                from bfbt.strategy_research.allocation_reports import confirmation_result
                outcome=confirmation_result(_confirmation_context(ctx,plan),metrics,value.get('allocation',{}),value['native_run_id'])
            write_json(ctx.output(f"confirmations/{plan['plan_hash']}.json"),outcome,immutable=True)
        return value


def _confirmation_context(ctx,plan):
    choice=read_metadata(ctx.verify(FileRef.model_validate(plan['selection'])))
    prior=[]
    for raw in choice['event_evidence']:
        trial=verify_manifest(ctx,FileRef.model_validate(raw))
        prior.append({'period':trial['period'],'performance':trial['metrics']['performance'],
                      'allocation':trial.get('allocation'),'native_run_id':trial['native_run_id']})
    return {'plan_hash':plan['plan_hash'],'acceptance':plan['acceptance'],'scope':plan['holdout_scope'],
            'selection_reason':choice['reason'],'prior_evidence':prior}


def _execute(ctx,plan,request, *, cancelled=None):
    if request.risk_history is not None:
        from bfbt.portfolio.risk_allocation import numerical_environment
        if plan.get("numerical_environment")!=numerical_environment():
            raise ValueError("risk numerical environment changed after freeze")
    bundle,signal,frame,paths,snapshot,config=inspect_request(request,ctx,formal=plan["formal"])
    trial_id="trial-"+plan["plan_hash"][:24]
    root=ctx.output("trials/"+trial_id)
    if (root/"manifest.json").exists():
        value=verify_manifest(ctx,reference(root/"manifest.json"))
        verify_native(ctx,FileRef.model_validate(value["native_manifest"]))
        return value
    delay=timedelta(seconds=duration_seconds(request.base_interval)*config.schedule.signal_delay_bars)
    cache_id=content_sha256({"signal":bundle["identity"],"period":request.period.model_dump(mode="json"),"delay_seconds":delay.total_seconds(),"version":"causal-signal-slice/v1"})
    cache=ctx.output("cache/signal-slices/"+cache_id)
    if (cache/"manifest.json").exists():
        verify_manifest(ctx,reference(cache/"manifest.json"))
    else:
        cache.mkdir(parents=True,exist_ok=True)
        frame.filter((pl.col("decision_time")>=request.period.start-delay)&(pl.col("decision_time")<request.period.end-delay)).sink_parquet(cache/"signals.parquet")
        publish_manifest(cache,{"version":"causal-signal-slice/v1","identity":cache_id,"signal_identity":bundle["identity"],"period":request.period.model_dump(mode="json")})
    source=pl.scan_parquet(cache/"signals.parquet")
    if source.filter(pl.col("decision_time").dt.epoch("ms")%(duration_seconds(request.base_interval)*1000)!=0).select(pl.len()).collect(engine="streaming").item():
        raise ValueError("signal decisions must align to executable base clock")
    strategy=source.with_columns(pl.col("decision_time").alias("signal_time"),pl.col("decision_time").alias("rank_source_time"),pl.lit("LONG").alias("side"))
    targets=pl.DataFrame(schema=TARGET_SCHEMA).lazy()
    # Native audit rankings retain all eligible scores and invalid reasons, independent of future labels.
    rankings=source.with_columns(pl.col("decision_time").alias("timestamp"),pl.lit(trial_id).alias("run_id"))
    market={}
    for key,path in paths.items():
        if key=="snapshot":continue
        clock="funding_time" if key=="funding" else "open_time"
        upper = pl.col(clock)<=request.period.end if key=="funding" else pl.col(clock)<request.period.end
        market[key]=pl.scan_parquet(path).filter((pl.col(clock)>=request.period.start)&upper)
    policy=None
    if request.risk_history is not None:
        from bfbt.strategy_research.risk_data import load_history
        from bfbt.strategy_research.risk_policy import RiskAllocationPolicy
        history,history_path=load_history(ctx,request.risk_history,request)
        policy=RiskAllocationPolicy(request.strategy,signal_source=source,history=history_path,
            source_identity={"risk":history["identity"],"signal":bundle["identity"]},direction=signal.direction,
            base_interval=request.base_interval,delay_bars=config.schedule.signal_delay_bars,
            max_audit_rows=config.performance.max_input_rows_per_chunk*4)
    else:
        policy=StrategyPolicy(request.strategy,direction=signal.direction,base_interval=request.base_interval,delay_bars=config.schedule.signal_delay_bars,
            max_audit_rows=config.performance.max_input_rows_per_chunk*4)
    kwargs=dict(config=config,base_interval=request.base_interval,portfolio_version=plan["plan_hash"],cancelled=cancelled,bars_dataset_version=request.bars_version,
        mark_dataset_version=request.mark_version,funding_dataset_version=request.funding_version,execution_start=request.period.start,execution_end=request.period.end,
        strategy_policy=policy)
    if config.performance.mode=="chunked":
        result=run_v2_backtest_chunked(strategy,targets,rankings,market["bars"],market.get("mark_bars"),market.get("funding"),output_root=ctx.output("workspaces/"+trial_id),admission_fds=getattr(ctx.admission,"fds",()),**kwargs)
    else: result=run_v2_backtest(strategy,targets,rankings,market["bars"],market.get("mark_bars"),market.get("funding"),**kwargs)
    resolved=StrategyResolved(backtest=config,strategy=request.strategy.model_dump(mode="json"),signal={"identity":bundle["identity"],"spec":signal.model_dump(mode="json")},
                              request_hash=request.identity,purpose="confirmation" if plan["formal"] else "research",
                              confirmation=_confirmation_context(ctx,plan) if plan["formal"] and request.risk_history is not None else None)
    # The native audit schema uses explicit rank columns. Keep the full signal table separately.
    ranked=source.filter(pl.col("valid")).with_columns(pl.col("decision_time").alias("timestamp"),
        (pl.col("score")*signal.direction).rank("ordinal",descending=True).over("decision_time").cast(pl.Int64).alias("rank"))
    audit_rankings=ranked.with_columns((pl.col("score")*signal.direction).alias("raw_score"),pl.col("rank").cast(pl.Int32).alias("ordinal_rank"),
        pl.len().over("decision_time").cast(pl.Int32).alias("sample_count"),pl.lit("factor").alias("rank_clock"),
        pl.lit(signal.name).alias("factor_name"),pl.lit("sig-"+bundle["identity"][:24]).alias("factor_version"),
        pl.lit(signal.universe_identity).alias("universe_version"),pl.lit(trial_id).alias("run_id"))
    audit_rankings=audit_rankings.with_columns(pl.when(pl.col("sample_count")>1)
        .then((pl.col("sample_count")-pl.col("ordinal_rank"))/(pl.col("sample_count")-1))
        .otherwise(1.).alias("percentile_rank"))
    native_environment=capture_environment(PROJECT)
    if json.loads(native_environment.to_json())!=plan["environment"]:raise ValueError("source/dependency environment changed during execution; publication refused")
    native=V2RunArtifactStore(ctx.output("runs")).publish_success_v2(result.result,
        audit=V2AuditArtifacts(rankings=audit_rankings,position_instructions=result.position_instructions,risk_events=result.risk_events,
                              linked_trades=result.linked_trades,audit_result_hash=result.audit_result_hash,arbitration_trace=result.arbitration_trace,
                              missing_price_events=result.missing_price_events if config.missing_price else None,strategy_events=result.strategy_events,
                              funding_events=result.funding_events if config.execution.funding.enabled else None),
        snapshot=snapshot,resolved_config=resolved,resolved_config_payload=resolved.model_dump(mode="json"),resolved_config_hash=content_sha256(resolved),
        factor_versions=(FactorVersionReference(factor_name=signal.name,factor_version="sig-"+bundle["identity"][:24]),),
        environment=native_environment,base_interval=request.base_interval,output=config.output,
        max_audit_rows=None)
    root.mkdir(parents=True,exist_ok=True)
    events=result.strategy_events
    if isinstance(events,pl.LazyFrame): events.sink_parquet(root/"rule_events.parquet")
    else: events.write_parquet(root/"rule_events.parquet")
    if request.strategy.template == "cohort_rank":
        details=pl.Struct({"cohort_born":pl.String,"cohort_due":pl.String,"quantity_before":pl.Float64,"quantity_after":pl.Float64})
        ledger=pl.scan_parquet(root/"rule_events.parquet").filter(pl.col("action")=="cohort_state").select(
            "timestamp","decision_time","symbol",pl.col("reason").str.json_decode(details).alias("details")).unnest("details")
        ledger.sink_parquet(root/"cohort_ledger.parquet")
        ledger.sink_csv(root/"cohort_ledger.csv")
    source.sink_parquet(root/"signals.parquet")
    write_json(root/"plan.json",plan,immutable=True)
    summary={"version":"strategy-trial/v1","trial_id":trial_id,"plan_hash":plan["plan_hash"],"status":"succeeded",
        "purpose":"confirmation" if plan["formal"] else "research","strategy":request.strategy.model_dump(mode="json"),"period":request.period.model_dump(mode="json"),
        "native_run_id":native.manifest.run_id,"native_manifest":reference(native.path/"manifest.json").model_dump(mode="json"),
        "native_report":str(native.path/"report.zh-CN.html"),"metrics":dict(native.metrics or {}),"signal_identity":bundle["identity"],
        "disclosure":"Research evidence only; no live account or order permission"}
    if request.risk_history is not None:
        summary["allocation"]=read_metadata(native.path/"allocation/summary.json")
        summary["allocation_report"]=str(native.path/"report.zh-CN.html")+"#allocation"
        summary["risk_history"]=request.risk_history.model_dump(mode="json")
    write_json(root/"summary.json",summary,immutable=True)
    return publish_manifest(root,summary)
