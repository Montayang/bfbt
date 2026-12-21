"""Finite chronological experiments and explicit Event-based selection/confirmation."""
from __future__ import annotations
import json
from pathlib import Path
from bfbt.artifacts.environment import capture_environment
from bfbt.data.hashing import content_sha256
from bfbt.strategy_research.contracts import ExperimentSpec, ResearchRequest, FileRef
from bfbt.strategy_research.runtime import read_metadata, reference, write_json, publish_manifest, verify_manifest
from bfbt.strategy_research.service import PROJECT, inspect_request, strategy_sheet, authorize, _execute, freeze, load_plan


def child_plan(parent, request, phase):
    from types import SimpleNamespace
    from bfbt.strategy_research.service import execution_config
    signal=SimpleNamespace(unit=parent["sheet"]["signal_unit"],horizon=parent["sheet"]["horizon"],qualification=parent["sheet"]["qualification"])
    value={"version":"strategy-plan/v1","request":request.model_dump(mode="json"),"formal":False,
        "environment":parent["environment"],"parent_experiment":parent["plan_hash"],"phase":phase,
        "signal_identity":parent["signal_identity"],"sheet":strategy_sheet(request,execution_config(request),signal)}
    if request.risk_history is not None:value["numerical_environment"]=parent["numerical_environment"]
    return {**value,"plan_hash":content_sha256(value)}


def freeze_experiment(request: ResearchRequest, spec: ExperimentSpec, ctx, *, allow_write=False):
    if not allow_write: raise PermissionError("experiment freeze requires write authorization")
    if request.strategy != spec.base: raise ValueError("experiment base must match the reviewed request")
    bundle,signal,_,_,_,config=inspect_request(request,ctx)
    # Data coverage is checked for all phases without running or collecting holdout rows.
    for period in (spec.development,spec.validation,spec.holdout):
        inspect_request(request.model_copy(update={"period":period}),ctx)
    for candidate in spec.candidates():
        inspect_request(request.model_copy(update={"strategy":candidate,"period":spec.development}),ctx)
    runs=2*len(spec.candidates())
    if runs>spec.max_event_runs: raise ValueError("total Event evaluations exceed explicit execution budget")
    from bfbt.strategy_research.service import execution_config
    sheets=[strategy_sheet(request.model_copy(update={"strategy":s}),execution_config(request.model_copy(update={"strategy":s})),signal) for s in spec.candidates()]
    sheet=strategy_sheet(request,config,signal)
    if any(s["cost_warning"] for s in sheets): sheet["cost_warning"]="TURNOVER_COST_REVIEW"
    payload={"version":"strategy-experiment-plan/v1","request":request.model_dump(mode="json"),"spec":spec.model_dump(mode="json"),
        "environment":json.loads(capture_environment(PROJECT).to_json()),"signal_identity":bundle["identity"],"sheet":sheet,
        "candidate_count":len(spec.candidates()),"event_run_budget":runs,"holdout_status":"sealed_not_opened"}
    if request.risk_history is not None:
        from bfbt.portfolio.risk_allocation import numerical_environment
        payload["numerical_environment"]=numerical_environment()
    identity=content_sha256(payload)
    path=ctx.output(f"plans/experiment-{identity[:24]}.json")
    with ctx.writer(): write_json(path,{**payload,"plan_hash":identity},immutable=True)
    return reference(path)


def load_experiment_plan(ctx, ref):
    value=read_metadata(ctx.verify(ref))
    if value.get("version")!="strategy-experiment-plan/v1" or content_sha256({k:v for k,v in value.items() if k!="plan_hash"})!=value["plan_hash"]:
        raise ValueError("invalid experiment plan")
    return value,ResearchRequest.model_validate(value["request"]),ExperimentSpec.model_validate(value["spec"])


def run_experiment(ctx, plan_ref, grant, *, allow_write=False, resume=False, cancelled=lambda:False):
    if not allow_write: raise PermissionError("experiment execution requires write authorization")
    plan,request,spec=load_experiment_plan(ctx,plan_ref)
    authorize(grant,plan["plan_hash"])
    if plan["sheet"]["cost_warning"] and "TURNOVER_COST_REVIEW" not in grant.acknowledgement_codes:
        raise PermissionError("TURNOVER_COST_REVIEW acknowledgement required")
    if json.loads(capture_environment(PROJECT).to_json())!=plan["environment"]: raise ValueError("source/dependency environment changed after freeze")
    eid="exp-"+plan["plan_hash"][:24]
    statepath=ctx.output("state/strategy-experiments/"+eid+".json")
    with ctx.writer():
        ctx.admit()
        prior=read_metadata(statepath) if statepath.exists() else None
        if prior and prior["plan_hash"]!=plan["plan_hash"]: raise ValueError("experiment state identity mismatch")
        if prior and prior["status"]=="succeeded": return verify_manifest(ctx,FileRef.model_validate(prior["manifest"]))
        if prior and not resume: raise ValueError("existing experiment requires explicit resume")
        attempt=(prior["attempt"] if prior else 0)+1
        rows=[]
        for candidate in spec.candidates():
            for phase,period in (("development",spec.development),("validation",spec.validation)):
                rows.append({"candidate_id":candidate.identity,"strategy":candidate.model_dump(mode="json"),"phase":phase,
                    "period":period.model_dump(mode="json"),"status":"not_run","metrics":None,"trial":None,"error":None})
        state={"version":"strategy-experiment-state/v1","plan_hash":plan["plan_hash"],"attempt":attempt,"status":"running","rows":rows}
        write_json(statepath,state)
        failed=False; was_cancelled=False
        for row in rows:
            if cancelled(): was_cancelled=True; break
            candidate=next(s for s in spec.candidates() if s.identity==row["candidate_id"])
            period=spec.development if row["phase"]=="development" else spec.validation
            childrequest=request.model_copy(update={"strategy":candidate,"period":period})
            child=child_plan(plan,childrequest,row["phase"])
            row["status"]="running"; write_json(statepath,state)
            try:
                result=_execute(ctx,child,childrequest,cancelled=cancelled)
                row.update(status="succeeded",metrics=result["metrics"],trial=reference(ctx.output("trials/"+result["trial_id"]+"/manifest.json")).model_dump(mode="json"),native_run_id=result["native_run_id"])
                if "allocation" in result:row["allocation"]=result["allocation"]
            except InterruptedError:
                row.update(status="cancelled",error="cancelled between native chunks")
                was_cancelled=True; write_json(statepath,state); break
            except Exception as exc:
                row.update(status="failed",error=f"{type(exc).__name__}: {exc}")
                failed=True
            write_json(statepath,state)
            if failed: break
        state["status"]="cancelled" if was_cancelled else "failed" if failed else "succeeded"
        root=ctx.output(f"experiments/{eid}/attempt-{attempt:06d}")
        root.mkdir(parents=True,exist_ok=False)
        summary={"version":"strategy-experiment/v1","experiment_id":eid,"plan_hash":plan["plan_hash"],"status":state["status"],
                 "attempt":attempt,"spec":spec.model_dump(mode="json"),"rows":rows,"holdout_status":"sealed_not_opened", "plan":plan_ref.model_dump(mode="json"),
                 "comparison":"same causal signals, market, explicit costs and disjoint ranges; independent account state for every phase and candidate"}
        write_json(root/"summary.json",summary,immutable=True)
        from bfbt.strategy_research.reports import write_experiment_report
        write_experiment_report(summary,root)
        manifest=publish_manifest(root,summary)
        state["manifest"]=reference(root/"manifest.json").model_dump(mode="json")
        write_json(statepath,state)
        return manifest


def select_candidate(ctx, experiment_ref, candidate_id, *, reason, approved_by, allow_write=False):
    if not allow_write: raise PermissionError("selection requires write authorization")
    if not reason.strip() or not approved_by.strip(): raise ValueError("explicit human selection identity and reason required")
    result=verify_manifest(ctx,experiment_ref)
    if result.get("version")!="strategy-experiment/v1": raise ValueError("selection requires actual Event experiment evidence")
    rows=[r for r in result["rows"] if r["candidate_id"]==candidate_id]
    if len(rows)!=2 or any(r["status"]!="succeeded" for r in rows): raise ValueError("candidate must have successful development and validation Event evidence")
    for row in rows:
        trial=verify_manifest(ctx,FileRef.model_validate(row["trial"]))
        if trial["strategy"]!=row["strategy"]: raise ValueError("trial strategy differs from candidate")
        from bfbt.strategy_research.runtime import verify_native
        verify_native(ctx,FileRef.model_validate(trial["native_manifest"]))
    value={"version":"event-candidate-decision/v1","experiment":experiment_ref.model_dump(mode="json"),"candidate_id":candidate_id,
        "strategy":rows[0]["strategy"],"reason":reason,"approved_by":approved_by,"event_evidence":[r["trial"] for r in rows],
        "holdout_status":"sealed_not_opened"}
    identity=content_sha256(value)
    path=ctx.output(f"decisions/choice-{identity[:24]}.json")
    with ctx.writer(): write_json(path,value,immutable=True)
    return reference(path)


def freeze_confirmation(ctx, selection_ref, *, min_net_return, max_drawdown, max_allocation_failures=0, max_unknown_actual_risk=0, allow_write=False):
    if not allow_write: raise PermissionError("confirmation freeze requires write authorization")
    import math
    if not math.isfinite(min_net_return) or not math.isfinite(max_drawdown) or not 0<=max_drawdown<=1: raise ValueError("finite acceptance criteria and drawdown in [0,1] required")
    choice=read_metadata(ctx.verify(selection_ref))
    if choice.get("version")!="event-candidate-decision/v1": raise ValueError("Event selection required")
    experiment=verify_manifest(ctx,FileRef.model_validate(choice["experiment"]))
    parent,request,spec=load_experiment_plan(ctx,FileRef.model_validate(experiment["plan"]))
    from bfbt.strategy_research.contracts import StrategySpec
    candidate=StrategySpec.model_validate(choice["strategy"])
    if max_allocation_failures<0 or max_unknown_actual_risk<0:
        raise ValueError("allocation acceptance counts must be nonnegative")
    if candidate.identity!=choice["candidate_id"] or candidate not in spec.candidates(): raise ValueError("candidate does not belong to experiment")
    for row in experiment["rows"]:
        if row["candidate_id"]==candidate.identity and (row["status"]!="succeeded" or row["trial"] not in choice["event_evidence"]):
            raise ValueError("selection evidence mismatch")
    # Register holdout exposure per source lineage in this task. No machine-global unseen claim.
    lineage=holdout_lineage(request,spec.holdout)
    ledger=ctx.output(f"state/holdout-exposure/{lineage}.json")
    if ledger.exists(): raise ValueError("holdout already opened for this task/source lineage; choose a new independent range")
    req=request.model_copy(update={"strategy":candidate,"period":spec.holdout,"decisions":(*request.decisions,choice["reason"])})
    ref=freeze(req,ctx,allow_write=True,formal=True)
    plan,_=load_plan(ctx,ref)
    payload={k:v for k,v in plan.items() if k!="plan_hash"}
    payload.update(selection=selection_ref.model_dump(mode="json"),lineage=lineage,
        acceptance={"min_net_return":float(min_net_return),"max_drawdown":float(max_drawdown)},
        holdout_scope="No prior opening recorded for this task/source lineage; not a global unseen-data guarantee")
    if candidate.allocation.optimizer is not None:
        payload["acceptance"].update(max_allocation_failures=max_allocation_failures,max_unknown_actual_risk=max_unknown_actual_risk)
    identity=content_sha256(payload)
    path=ctx.output(f"plans/confirmation-{identity[:24]}.json")
    with ctx.writer(): write_json(path,{**payload,"plan_hash":identity},immutable=True)
    return reference(path)


def holdout_lineage(request,period):
    # Display aliases, task names, strategy and model names cannot reset exposure.
    return content_sha256({"market_content":{k:{"sha256":v.sha256,"bytes":v.bytes} for k,v in request.market.items() if k!="snapshot"},
        "versions":[request.bars_version,request.mark_version,request.funding_version],"period":period.model_dump(mode="json")})


def verify_confirmation(ctx,plan,request):
    selection=read_metadata(ctx.verify(FileRef.model_validate(plan["selection"])))
    if selection.get("version")!="event-candidate-decision/v1":raise ValueError("invalid Event selection")
    result=verify_manifest(ctx,FileRef.model_validate(selection["experiment"]))
    parent,original,spec=load_experiment_plan(ctx,FileRef.model_validate(result["plan"]))
    rows=[r for r in result["rows"] if r["candidate_id"]==selection["candidate_id"]]
    if len(rows)!=2 or any(r["status"]!="succeeded" for r in rows):raise ValueError("confirmation requires complete selected Event evidence")
    from bfbt.strategy_research.runtime import verify_native
    for row in rows:
        if row["trial"] not in selection["event_evidence"]:raise ValueError("selection evidence mismatch")
        trial=verify_manifest(ctx,FileRef.model_validate(row["trial"]))
        verify_native(ctx,FileRef.model_validate(trial["native_manifest"]))
        if trial["strategy"]!=request.strategy.model_dump(mode="json"):raise ValueError("selected strategy differs from confirmation")
    if request.strategy.identity!=selection["candidate_id"] or request.period!=spec.holdout or request.signal_manifest!=original.signal_manifest or request.market!=original.market or request.risk_history!=original.risk_history:
        raise ValueError("confirmation must retain selected signals, market and independent holdout")
    if plan["lineage"]!=holdout_lineage(request,request.period):raise ValueError("holdout lineage mismatch")
    if request.strategy not in spec.candidates():raise ValueError("selected candidate is not part of original experiment")

    from bfbt.strategy_research.service import execution_config
    def economic_config(value):
        raw=execution_config(value).model_dump(mode="json")
        for key in ("start","end"):raw["run"].pop(key,None)
        return raw
    if economic_config(request)!=economic_config(original.model_copy(update={"strategy":request.strategy})) or request.base_interval!=original.base_interval:
        raise ValueError("confirmation cannot change selected account, costs, risk or execution rules")
