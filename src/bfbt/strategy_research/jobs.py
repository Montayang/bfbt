"""Recorded background jobs. Slot scheduling remains owned by the calling runtime."""
from __future__ import annotations
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import uuid
from bfbt.agent.contracts import AuthorizationGrant
from bfbt.strategy_research.contracts import FileRef
from bfbt.strategy_research.runtime import read_metadata, RuntimeContext, InheritedAdmission, reference, write_json
from bfbt.strategy_research.service import load_plan, authorize, run_plan
from bfbt.strategy_research.experiments import load_experiment_plan, run_experiment

def process_identity(pid):
    try:
        stat=Path(f"/proc/{pid}/stat").read_text()
        tail=stat[stat.rindex(")")+2:].split()
        return {"pid":pid,"start_ticks":tail[19],"namespace":str(Path(f"/proc/{pid}/ns/pid").readlink()),"state":tail[0]}
    except (FileNotFoundError,ProcessLookupError,PermissionError): return None

def status(ctx, job_id):
    root=ctx.output("jobs/"+job_id)
    value=read_metadata(root/"status.json")
    if "pid" not in value and (root/"launch.json").exists():value={**value,**read_metadata(root/"launch.json")}
    actual=process_identity(value.get("pid",-1))
    if value["status"] in {"starting","running"}:
        if not actual or actual.get("start_ticks")!=value.get("start_ticks") or actual.get("namespace")!=value.get("namespace") or actual["state"]=="Z":
            value={**value,"status":"interrupted","note":"recorded process no longer running; checkpoints preserved"}
    return value

def start(ctx, plan_ref, grant, *, allow_write=False, resume=False):
    if not allow_write: raise PermissionError("job start requires write authorization")
    raw=read_metadata(ctx.verify(plan_ref))
    if raw.get("version")=="strategy-experiment-plan/v1": plan,_,_=load_experiment_plan(ctx,plan_ref)
    else: plan,_=load_plan(ctx,plan_ref)
    authorize(grant,plan["plan_hash"],formal=plan.get("formal",False))
    if plan["sheet"]["cost_warning"] and "TURNOVER_COST_REVIEW" not in grant.acknowledgement_codes: raise PermissionError("TURNOVER_COST_REVIEW acknowledgement required")
    ctx.admit()
    if ctx.managed and not isinstance(ctx.admission,InheritedAdmission):
        raise ValueError("background managed jobs require a serializable actual inherited admission lease")
    job_id="job-"+uuid.uuid4().hex[:20]
    root=ctx.output("jobs/"+job_id)
    root.mkdir(parents=True,exist_ok=False)
    descriptors=ctx.admission.descriptors if isinstance(ctx.admission,InheritedAdmission) else ()
    spec={"version":"strategy-job/v1","job_id":job_id,"task_root":str(ctx.task_root),"read_roots":[str(p) for p in ctx.read_roots],
        "managed":ctx.managed,"borrowed_writer":ctx.borrowed_writer,"writer_lock":str(ctx.writer_lock) if ctx.writer_lock else None,"descriptors":descriptors,"max_signal_rows":ctx.max_signal_rows,"max_signal_bytes":ctx.max_signal_bytes,
        "plan":plan_ref.model_dump(mode="json"),"grant":grant.model_dump(mode="json"),"resume":resume}
    write_json(root/"job.json",spec,immutable=True)
    write_json(root/"status.json",{"job_id":job_id,"status":"starting","plan_hash":plan["plan_hash"]})
    env=dict(os.environ)
    env.setdefault("POLARS_MAX_THREADS","2");env.setdefault("OMP_NUM_THREADS","2");env["PYTHONDONTWRITEBYTECODE"]="1"
    with (root/"worker.log").open("ab") as log:
        process=subprocess.Popen([sys.executable,"-B","-m","bfbt.strategy_research.jobs",str(root/"job.json")],
            stdout=log,stderr=log,stdin=subprocess.DEVNULL,start_new_session=True,env=env,pass_fds=tuple(fd for fd,_ in descriptors))
    # Worker owns status publication; parent never races an already completed child.
    write_json(root/"launch.json",process_identity(process.pid) or {"pid":process.pid},immutable=True)
    return {"job_id":job_id,"pid":process.pid,"status":"launched","status_path":str(root/"status.json"),"log":str(root/"worker.log")}

def resume(ctx, job_id, grant, *, allow_write=False):
    previous=status(ctx,job_id)
    if previous["status"] in {"starting","running"}: raise ValueError("job is still active")
    spec=read_metadata(ctx.output("jobs/"+job_id+"/job.json"))
    if previous["status"]=="succeeded": raise ValueError("job already succeeded")
    return start(ctx,FileRef.model_validate(spec["plan"]),grant,allow_write=allow_write,resume=True)

def cancel(ctx, job_id, *, allow_write=False):
    if not allow_write: raise PermissionError("cancellation requires write authorization")
    previous=status(ctx,job_id)
    if previous["status"] not in {"starting","running"}: return previous
    path=ctx.output("jobs/"+job_id+"/cancel.json")
    if not path.exists():
        try:write_json(path,{"requested_at":datetime.now(timezone.utc).isoformat()},immutable=True)
        except FileExistsError:pass # A concurrent request already recorded cancellation.
    return {**previous,"cancellation":"requested; stops between native Event trials/chunks, preserving committed checkpoints"}

def worker(path):
    spec=read_metadata(path);root=path.parent
    admission=InheritedAdmission(tuple((int(fd),p) for fd,p in spec["descriptors"])) if spec["managed"] else None
    ctx=RuntimeContext(Path(spec["task_root"]),tuple(Path(p) for p in spec["read_roots"]),managed=spec["managed"],admission=admission,
        borrowed_writer=spec["borrowed_writer"],writer_lock=Path(spec["writer_lock"]) if spec.get("writer_lock") else None,max_signal_rows=spec["max_signal_rows"],max_signal_bytes=spec["max_signal_bytes"])
    identity=process_identity(os.getpid())
    stop=threading.Event()
    value={"job_id":spec["job_id"],"status":"running",**identity}
    def heartbeat():
        while not stop.wait(5): write_json(root/"heartbeat.json",{"at":datetime.now(timezone.utc).isoformat(),**identity})
    thread=threading.Thread(target=heartbeat,daemon=True);thread.start()
    write_json(root/"status.json",value)
    try:
        grant=AuthorizationGrant.model_validate(spec["grant"]);ref=FileRef.model_validate(spec["plan"])
        raw=read_metadata(ctx.verify(ref))
        is_cancelled=lambda:(root/"cancel.json").exists()
        if is_cancelled(): value["status"]="cancelled"
        elif raw.get("version")=="strategy-experiment-plan/v1":
            result=run_experiment(ctx,ref,grant,allow_write=True,resume=spec["resume"],cancelled=is_cancelled)
            value.update(status=result["status"],experiment_id=result["experiment_id"])
        else:
            result=run_plan(ctx,ref,grant,allow_write=True,cancelled=is_cancelled)
            value.update(status="succeeded",trial_id=result["trial_id"],native_run_id=result["native_run_id"])
    except InterruptedError:
        value["status"]="cancelled"
    except Exception as exc:
        value.update(status="failed",error=f"{type(exc).__name__}: {exc}")
        import traceback;traceback.print_exc()
    finally:
        stop.set();thread.join(timeout=1)
        value["completed_at"]=datetime.now(timezone.utc).isoformat();write_json(root/"status.json",value)

if __name__=="__main__": worker(Path(sys.argv[1]))
