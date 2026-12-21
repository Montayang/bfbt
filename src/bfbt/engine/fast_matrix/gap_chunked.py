"""Bounded time windows and verified on-disk continuation for Matrix gaps."""
from __future__ import annotations

import fcntl
import json
from datetime import timedelta, datetime
from pathlib import Path

import polars as pl

from bfbt.config.durations import duration_seconds
from bfbt.data.hashing import sha256_file
from bfbt.engine.fast_matrix.kernel import MatrixExecutionError, _identity
from bfbt.engine.fast_matrix.missing_price import run_matrix_with_gaps, checkpoint_from_json, result_digest
from bfbt.engine.fast_matrix.result import MatrixResult
from bfbt.engine.fast_matrix.target_schedule import TargetSchedule
from bfbt.artifacts.multifactor import write_json, inventory, verify_inventory


def run_gap_chunked(schedule, trade, *, config, market_identity, mark_bars=None, funding=None,
                    window_start=None, window_end=None, workspace_root=None, stop_after_chunks=None,
                    funding_schedule=None):
    if config.matrix_missing_price.audit_storage is not None:
        from bfbt.engine.fast_matrix.bounded_gap import run_bounded_gap
        return run_bounded_gap(schedule,trade,config=config,market_identity=market_identity,mark_bars=mark_bars,funding=funding,
            window_start=window_start,window_end=window_end,workspace_root=workspace_root,stop_after_chunks=stop_after_chunks,funding_schedule=funding_schedule)
    start,end=window_start or config.run.start,window_end or config.run.end
    step=timedelta(seconds=duration_seconds(config.performance.chunk_interval))
    base=timedelta(seconds=duration_seconds(config.risk.evaluation_interval))
    if config.performance.mode!='chunked' or step % base or start is None or end is None:
        raise MatrixExecutionError('gap chunk windows must align with the explicit base clock')
    if (end-start)/base>config.matrix_missing_price.max_output_rows:
        raise MatrixExecutionError('Matrix output row budget exceeded before scan')
    run_id,digest=_identity(config,schedule,market_identity)
    work=Path(workspace_root)/run_id if workspace_root else None
    lock=None
    if work:
        work.mkdir(parents=True,exist_ok=True)
        lock=(work/'.execution.lock').open('a+b')
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            lock.close();raise MatrixExecutionError('Matrix gap workspace is busy')
    try:
        identity={'identity_sha256':digest,'execution_start':start.isoformat(),'execution_end':end.isoformat(),
                  'chunk_seconds':step.total_seconds(),'checkpoint_version':'matrix-gap-checkpoint/v1'}
        checkpoint=None;cursor=start;parts=[];outputs=[];resumed=0
        if work and (work/'progress.json').exists():
            record=json.loads((work/'progress.json').read_text())
            if record['identity']!=identity:raise MatrixExecutionError('Matrix workspace identity conflict')
            parts=record['parts']
            if len(parts)>4096:raise MatrixExecutionError('Matrix checkpoint part budget exceeded')
            for part in parts:
                directory=work/part['name']
                if directory.parent!=work or not part['name'].startswith('part-'):
                    raise MatrixExecutionError('unsafe Matrix checkpoint part')
                verify_inventory(directory,part['files'])
            checkpoint=checkpoint_from_json(json.loads((work/parts[-1]['name']/'checkpoint.json').read_text())) if parts else None
            if checkpoint:
                if checkpoint.identity_sha256!=digest:raise MatrixExecutionError('Matrix checkpoint identity conflict')
                cursor=datetime.fromisoformat(checkpoint.gap_state['next_open'])
            resumed=len(parts)
        def window(frame,column,lo,hi,inclusive_end=False):
            if frame is None:return None
            source=frame.lazy() if isinstance(frame,pl.DataFrame) else frame
            return source.filter((pl.col(column)>=lo)&((pl.col(column)<=hi) if inclusive_end else (pl.col(column)<hi)))
        while cursor<end:
            if len(parts)+len(outputs)>=4096:raise MatrixExecutionError('Matrix checkpoint part budget exceeded')
            terminal=min(cursor+step,end)
            clipped=TargetSchedule(schedule.frame.filter((pl.col('fill_time')>=cursor)&(pl.col('fill_time')<terminal)),
                tuple(t for t in schedule.rebalance_times if cursor<=t<terminal),schedule.schedule_id,schedule.parent_manifest_sha256,
                schedule.symbol_axis or tuple(sorted(schedule.frame['symbol'].cast(pl.String).unique().to_list())))
            result=run_matrix_with_gaps(clipped,window(trade,'open_time',cursor,terminal),config=config,
                market_identity=market_identity,mark_bars=window(mark_bars,'open_time',cursor,terminal),
                funding=window(funding,'funding_time',cursor,terminal,True),checkpoint=checkpoint,
                finalize=terminal==end,max_market_rows=config.performance.max_input_rows_per_chunk,
                window_start=cursor,window_end=terminal,
                funding_schedule=window(funding_schedule,"funding_time",cursor,terminal,True))
            checkpoint=result.checkpoint;cursor=terminal
            if work:
                import shutil, tempfile, os
                part_index=len(parts)
                name=f'part-{part_index:05d}'
                destination=work/name
                if destination.exists():
                    # A fully written part without a committed progress entry is
                    # retained as orphan evidence; never overwrite or reuse it.
                    import uuid
                    name=f'part-{part_index:05d}-{uuid.uuid4().hex[:8]}'
                    destination=work/name
                staging=Path(tempfile.mkdtemp(prefix='.part-',dir=work))
                try:
                    result.returns.write_parquet(staging/'returns.parquet')
                    result.rebalance_summary.write_parquet(staging/'rebalances.parquet')
                    result.gap_audit.write_parquet(staging/'gap_audit.parquet')
                    write_json(staging/'checkpoint.json',checkpoint.__dict__)
                    write_json(staging/'summary.json',dict(result.missing_price_summary))
                    write_json(staging/'diagnostics.json',dict(result.diagnostics))
                    files=inventory(staging)
                    os.rename(staging,destination)
                    parts.append({'name':name,'files':files})
                    write_json(work/'progress.json',{'identity':identity,'parts':parts})
                except Exception:
                    shutil.rmtree(staging,ignore_errors=True);raise
            else:outputs.append(result)
            completed=len(parts) if work else len(outputs)
            if stop_after_chunks and completed-resumed>=stop_after_chunks:break
        if work:
            if not parts:raise MatrixExecutionError('empty Matrix checkpoint workspace')
            # Counts are already bounded in the persisted state before any merge.
            returns=pl.concat([pl.read_parquet(work/p['name']/'returns.parquet') for p in parts])
            rebalances=pl.concat([pl.read_parquet(work/p['name']/'rebalances.parquet') for p in parts])
            audits=pl.concat([pl.read_parquet(work/p['name']/'gap_audit.parquet') for p in parts])
            last=work/parts[-1]['name']
            summary=json.loads((last/'summary.json').read_text());diagnostics=json.loads((last/'diagnostics.json').read_text())
        else:
            returns=pl.concat([r.returns for r in outputs]);rebalances=pl.concat([r.rebalance_summary for r in outputs]);audits=pl.concat([r.gap_audit for r in outputs])
            summary=outputs[-1].missing_price_summary;diagnostics=outputs[-1].diagnostics
        if cursor<end:summary={**summary,'technical_status':'incomplete'}
        return MatrixResult(run_id,result_digest(run_id,returns,rebalances,checkpoint,audits),returns,rebalances,
            checkpoint,() if summary['research_status']=='completed' else (summary['research_status'],),
            {**diagnostics,'execution_mode':'gap_chunked','chunk_count':len(parts) if work else len(outputs),
             'resumed_chunks':resumed,'complete':cursor==end,'checkpoint_version':'matrix-gap-checkpoint/v1'},audits,summary)
    finally:
        if lock:
            fcntl.flock(lock,fcntl.LOCK_UN);lock.close()
