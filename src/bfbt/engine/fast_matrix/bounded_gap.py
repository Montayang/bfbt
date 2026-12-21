"""Atomic disk-backed Matrix gap transactions; the existing account loop is reused."""
from __future__ import annotations
from dataclasses import replace
from datetime import datetime,timedelta
import errno
import fcntl
import json
import os
from pathlib import Path
import shutil
from time import perf_counter
import uuid
import polars as pl
from bfbt.config.durations import duration_seconds
from bfbt.data.hashing import content_sha256,sha256_file
from bfbt.engine.fast_matrix.kernel import _identity,RETURN_SCHEMA,REBALANCE_SCHEMA,MatrixExecutionError
from bfbt.engine.fast_matrix.missing_price import run_matrix_with_gaps,checkpoint_from_json,_rss
from bfbt.engine.fast_matrix.audit_storage import AuditTransaction,AUDIT_V2_SCHEMA
from bfbt.engine.fast_matrix.partitioned import PartitionedTable,TableShard,MatrixCapacityPause,atomic_json
from bfbt.engine.fast_matrix.target_schedule import TargetSchedule
from bfbt.engine.fast_matrix.result import MatrixResult

SCHEMAS={'returns':RETURN_SCHEMA,'rebalances':REBALANCE_SCHEMA,'audit':AUDIT_V2_SCHEMA}

def checked_json(path,limit):
    if path.stat().st_size>limit:raise MatrixExecutionError('Matrix metadata byte budget exceeded')
    return json.loads(path.read_text())

def verify_part(work,part):
    directory=(work/part['name']).resolve()
    if directory.parent!=work.resolve() or not part['name'].startswith('part-'):raise MatrixExecutionError('unsafe Matrix part path')
    for name,info in part['files'].items():
        path=(directory/name).resolve()
        if path.parent!=directory or path.stat().st_size!=info['bytes'] or sha256_file(path)!=info['sha256']:
            raise MatrixExecutionError('Matrix part missing/truncated/tampered')

def table_from_parts(work,parts,kind,checkpoint):
    shards=[]
    for part in parts:
        for raw in part['tables'][kind]:
            shards.append(TableShard(**{**raw,'path':part['name']+'/'+raw['path']}))
    state=checkpoint.gap_state['audit_storage']
    # Only the newest committed open-interval snapshot participates in a partial view.
    if kind=='audit' and parts and parts[-1].get('active'):
        shards.append(TableShard(**{**parts[-1]['active'],'path':parts[-1]['name']+'/'+parts[-1]['active']['path']}))
    return PartitionedTable(work,tuple(shards),SCHEMAS[kind],state['hashes'][kind],state['rows'][kind],kind,state['context_logical_hash'] if kind=='audit' else None)

def logical_result_hash(run_id,checkpoint):
    state=json.loads(json.dumps(checkpoint.gap_state));storage=state.pop('audit_storage')
    payload={**checkpoint.__dict__,'gap_state':state}
    return content_sha256({'version':'matrix-logical-result/v2','run_id':run_id,'checkpoint':payload,
                           'table_logical_hashes':storage['hashes'],'table_logical_rows':storage['rows'],'context_logical_hash':storage['context_logical_hash']})

def _estimates(samples,remaining,used):
    if not samples:return {'eta_seconds':None,'disk_bytes':None,'basis':'insufficient completed blocks; estimates are not guarantees'}
    times=[s['seconds']/max(s['ticks'],1) for s in samples]
    rates=[s['bytes']/max(s['ticks'],1) for s in samples]
    logical_rates=[s.get('new_logical_observations',0)/max(s['ticks'],1) for s in samples]
    physical_rates=[s.get('new_physical_records',0)/max(s['ticks'],1) for s in samples]
    return {'sample_blocks':len(samples),'logical_observations_per_tick':[min(logical_rates),max(logical_rates)],'physical_records_per_tick':[min(physical_rates),max(physical_rates)],'eta_seconds':[remaining*min(times)*.8,remaining*max(times)*1.5],
            'disk_bytes':[used+remaining*min(rates),used+remaining*max(rates)*1.5],
            'basis':'up to 16 recent committed blocks; low/peak rates with safety margin; changes in symbol state can exceed this range'}

def run_bounded_gap(schedule,trade,*,config,market_identity,mark_bars=None,funding=None,
                    window_start=None,window_end=None,workspace_root=None,stop_after_chunks=None,
                    funding_schedule=None,storage_reserved_bytes=0,storage_disk_budget_mb=None,max_market_rows=None):
    base_policy=config.matrix_missing_price.audit_storage
    input_limit=min(max_market_rows or config.performance.max_input_rows_per_chunk,config.performance.max_input_rows_per_chunk)
    start,end=window_start or config.run.start,window_end or config.run.end
    if start is None or end is None or start>=end:raise MatrixExecutionError('explicit nonempty Matrix bounds required')
    base=timedelta(seconds=duration_seconds(config.risk.evaluation_interval))
    if (end-start)%base:raise MatrixExecutionError('unaligned Matrix storage clock')
    run_id,digest=_identity(config,schedule,market_identity)
    parent=Path(workspace_root) if workspace_root else Path(config.output.root).parent/'workspaces'/'matrix-audit'
    work=parent/run_id;work.mkdir(parents=True,exist_ok=True)
    with (work/'.execution.lock').open('a+b') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc:raise MatrixExecutionError('Matrix storage workspace is busy') from exc
        identity={'version':'matrix-gap-workspace/v2','identity_sha256':digest,'start':start.isoformat(),'end':end.isoformat()}
        identity_path=work/'identity.json'
        if identity_path.exists() and checked_json(identity_path,1024*1024)!=identity:raise MatrixExecutionError('workspace source identity mismatch')
        if not identity_path.exists():atomic_json(identity_path,identity)
        policy=base_policy
        revision=None
        if (work/'budget-revision.json').exists():
            revision=checked_json(work/'budget-revision.json',1024*1024)
            if revision['identity']!=identity or not revision['approved_by'] or not revision['reason']:raise MatrixExecutionError('budget revision does not match workspace')
            from bfbt.config.backtest import MatrixAuditStorageConfig
            policy=MatrixAuditStorageConfig.model_validate({**base_policy.model_dump(mode='json'),**revision['changes']})
            if set(revision['changes'])-{'disk_budget_mb','min_free_space_mb'}:raise MatrixExecutionError('unsupported budget revision fields')
        if storage_disk_budget_mb is not None:policy=policy.model_copy(update={'disk_budget_mb':min(policy.disk_budget_mb,storage_disk_budget_mb)})
        limit=policy.metadata_mb*1024**2
        progress_path=work/'progress.json';parts=[];checkpoint=None;cursor=start;samples=[];summary=None;diagnostics={}
        if progress_path.exists():
            previous=checked_json(progress_path,limit)
            if previous['identity']!=identity:raise MatrixExecutionError('Matrix storage workspace identity/environment conflict')
            parts=previous['parts'];samples=previous.get('samples',[])
            for part in parts:verify_part(work,part)
            if parts:
                last=work/parts[-1]['name'];checkpoint=checkpoint_from_json(checked_json(last/'checkpoint.json',limit))
                if checkpoint.identity_sha256!=digest or checkpoint.gap_state.get('checkpoint_version')!='matrix-gap-checkpoint/v2':raise MatrixExecutionError('Matrix v2 checkpoint identity/version conflict')
                stored=checkpoint.gap_state['audit_storage']
                if stored['rows']['audit']!=checkpoint.gap_state['audit_cursor'] or stored['rows']['audit']!=checkpoint.gap_state['stats']['audit_rows']:raise MatrixExecutionError('audit checkpoint counters disagree')
                cursor=datetime.fromisoformat(checkpoint.gap_state['next_open'])
                summary=checked_json(last/'summary.json',limit);diagnostics=checked_json(last/'diagnostics.json',limit)
        known_parts={p['name'] for p in parts};orphans=[];orphan_bytes=0
        for directory in work.iterdir():
            if directory.is_dir() and (directory.name.startswith('part-') or directory.name.startswith('.part-')) and directory.name not in known_parts:
                orphans.append(directory.name)
                orphan_bytes+=sum(f.stat().st_size for f in directory.iterdir() if f.is_file())
        if len(orphans)>1024:raise MatrixExecutionError('too many orphan transactions; explicit maintenance required')
        resumed=len(parts);pause=None
        reserve=work/'capacity-reserve.bin'
        if not reserve.exists():
            try:
                with reserve.open('wb') as stream:stream.write(b'\0'*65536);stream.flush();os.fsync(stream.fileno())
            except OSError as exc:raise MatrixCapacityPause('io_reserve_unavailable',work,{'errno':exc.errno}) from exc
        def window(frame,column,lo,hi,inclusive=False):
            if frame is None:return None
            lazy=frame.lazy() if isinstance(frame,pl.DataFrame) else frame
            return lazy.filter((pl.col(column)>=lo)&((pl.col(column)<=hi) if inclusive else (pl.col(column)<hi)))
        while cursor<end:
            ticks=min(policy.working_clock_ticks,max(1,int(duration_seconds(config.performance.chunk_interval)/base.total_seconds())))
            terminal=min(cursor+base*ticks,end);began=perf_counter()
            committed=sum(p['bytes'] for p in parts)+orphan_bytes+sum(p.stat().st_size for p in work.iterdir() if p.is_file())
            staging=work/('.part-'+uuid.uuid4().hex);staging.mkdir()
            writer=AuditTransaction(staging,policy,SCHEMAS,state=checkpoint.gap_state['audit_storage'] if checkpoint else None,
                committed_bytes=committed,reserved_bytes=storage_reserved_bytes)
            try:
                # Bound the account input before collection; shrink the working
                # window automatically rather than asking users to tune chunks.
                while True:
                    counts=[]
                    for source,column,inclusive,weight in ((trade,'open_time',False,1200),(mark_bars,'open_time',False,1200),(funding,'funding_time',True,800),(funding_schedule,'funding_time',True,800)):
                        if source is not None:
                            count=window(source,column,cursor,terminal,inclusive).select(pl.len()).collect(engine='streaming').item()
                            counts.append((count,weight))
                    memory=min(4096.,float(config.performance.max_incremental_rss_mib))
                    if config.performance.max_process_rss_mib:memory=min(memory,max(0.,config.performance.max_process_rss_mib-_rss()-128.))
                    if all(n<=input_limit for n,_ in counts) and sum(n*w for n,w in counts)<=memory*1024**2:break
                    if terminal-cursor<=base:raise MatrixCapacityPause('input_working_set',work,{'input_counts':counts,'available_mib':memory})
                    terminal=cursor+base*max(1,int((terminal-cursor)/base)//2)
                clipped=TargetSchedule(schedule.frame.filter((pl.col('fill_time')>=cursor)&(pl.col('fill_time')<terminal)),
                    tuple(t for t in schedule.rebalance_times if cursor<=t<terminal),schedule.schedule_id,schedule.parent_manifest_sha256,
                    schedule.symbol_axis or tuple(sorted(schedule.frame['symbol'].cast(pl.String).unique().to_list())))
                result=run_matrix_with_gaps(clipped,window(trade,'open_time',cursor,terminal),config=config,market_identity=market_identity,
                    mark_bars=window(mark_bars,'open_time',cursor,terminal),funding=window(funding,'funding_time',cursor,terminal,True),
                    checkpoint=checkpoint,finalize=terminal==end,max_market_rows=input_limit,
                    window_start=cursor,window_end=terminal,funding_schedule=window(funding_schedule,'funding_time',cursor,terminal,True),_storage=writer)
                next_cp=result.checkpoint
                active=next_cp.gap_state['audit_storage']['active']
                active_part=None
                if active:
                    rows=[writer.decode(active[k]) for k in sorted(active)]
                    # A checkpoint snapshot, not a second emission/start event.
                    frame=pl.DataFrame(rows,schema=AUDIT_V2_SCHEMA)
                    writer.guard(frame.estimated_size()*2+65536)
                    file=staging/'active.parquet';frame.write_parquet(file,compression='zstd')
                    writer.local_bytes+=file.stat().st_size
                    active_part=TableShard(file.name,sha256_file(file),frame.height,file.stat().st_size,
                        int(frame['cursor'].min()),int(frame['cursor_end'].max())).as_dict()
                payloads={'checkpoint.json':next_cp.__dict__,'summary.json':dict(result.missing_price_summary),'diagnostics.json':dict(result.diagnostics)}
                encoded={k:json.dumps(v,default=str,sort_keys=True,allow_nan=False).encode() for k,v in payloads.items()}
                if any(len(v)>limit for v in encoded.values()):raise MatrixCapacityPause('checkpoint_metadata_budget',work)
                writer.guard(sum(map(len,encoded.values()))+len(parts)*2048+65536)
                for name,payload in payloads.items():atomic_json(staging/name,payload)
                files={p.name:{'bytes':p.stat().st_size,'sha256':sha256_file(p)} for p in staging.iterdir() if p.is_file()}
                part={'name':f'part-{len(parts):08d}-{uuid.uuid4().hex[:8]}','files':files,'tables':{k:[p.as_dict() for p in v] for k,v in writer.shards.items()},
                      'active':active_part,'bytes':sum(p['bytes'] for p in files.values()),'start':cursor.isoformat(),'end':terminal.isoformat()}
                prospective={'identity':identity,'parts':parts+[part],'samples':(samples+[{'ticks':int((terminal-cursor)/base),'seconds':perf_counter()-began,'bytes':part['bytes'],
                    'logical_observations':next_cp.gap_state['stats']['audit_rows'],'physical_records':writer.state['physical_records'],
                    'new_logical_observations':next_cp.gap_state['stats']['audit_rows']-(checkpoint.gap_state['stats']['audit_rows'] if checkpoint else 0),
                    'new_physical_records':writer.state['physical_records']-(checkpoint.gap_state['audit_storage']['physical_records'] if checkpoint else 0)}])[-16:]}
                index_bytes=len(json.dumps(prospective).encode())
                if index_bytes>limit:raise MatrixCapacityPause('workspace_index_budget',work)
                writer.guard(index_bytes+65536)
                os.rename(staging,work/part['name'])
                atomic_json(progress_path,prospective)
                parts=prospective['parts'];samples=prospective['samples'];checkpoint=next_cp;cursor=terminal
                summary=dict(result.missing_price_summary);diagnostics=dict(result.diagnostics)
                remaining=int((end-cursor)/base);used=committed+part['bytes']
                atomic_json(work/'resources.json',{'version':'matrix-resource-progress/v1','phase':'execution','status':'succeeded' if cursor==end else 'running','next_open':cursor.isoformat(),
                    'total_ticks':int((end-start)/base),'completed_ticks':int((cursor-start)/base),'committed_parts':len(parts),'committed_disk_bytes':used,
                    'logical_observations':checkpoint.gap_state['stats']['audit_rows'],'physical_records_closed':writer.state['physical_records'],
                    'open_intervals':len(writer.state['active']),'buffer_peak_estimated_bytes':writer.peak_buffer_bytes,'rss_mb':_rss(),
                    'free_disk_bytes':shutil.disk_usage(work).free,'estimates':_estimates(samples,remaining,used),'orphans':orphans,
                    'capacity_warning':used>=policy.disk_budget_mb*1024**2*.8 or _estimates(samples,remaining,used)['disk_bytes'][1]>policy.disk_budget_mb*1024**2,
                    'budget_revision':revision})
                if stop_after_chunks and len(parts)-resumed>=stop_after_chunks:break
            except (MatrixCapacityPause,OSError) as exc:
                if isinstance(exc,OSError) and exc.errno not in {errno.ENOSPC,errno.EDQUOT,errno.EIO}:raise
                pause=exc if isinstance(exc,MatrixCapacityPause) else MatrixCapacityPause('io_write_failure',work,{'errno':exc.errno})
                if reserve.exists():reserve.unlink() # Only this task's reserved emergency space.
                status={**pause.as_dict(),'workspace':str(work),'next_open':cursor.isoformat(),'committed_parts':len(parts),
                    'last_valid_checkpoint':str(work/parts[-1]['name']/'checkpoint.json') if parts else None,'uncommitted_transaction':str(staging),
                    'recoverable':'retry same identity after capacity returns, or explicit budget revision; no old checkpoints are modified'}
                try:
                    atomic_json(work/'pauses'/('pause-'+uuid.uuid4().hex+'.json'),status)
                    atomic_json(work/'capacity_pause.json',status)
                    atomic_json(work/'resources.json',{'version':'matrix-resource-progress/v1',**status})
                except OSError:pass # The typed exception still reports failure if even reserved space is unavailable.
                if checkpoint is None:raise MatrixCapacityPause(pause.reason,work,status) from exc
                break
        if checkpoint is None:raise MatrixExecutionError('Matrix storage contains no committed clock boundary')
        complete=cursor==end and pause is None
        summary={**summary,'technical_status':'capacity_paused' if pause else 'succeeded' if complete else 'incomplete'}
        tables={k:table_from_parts(work,parts,k,checkpoint) for k in SCHEMAS}
        storage=checkpoint.gap_state['audit_storage'];total_bytes=sum(p['bytes'] for p in parts)
        summary['storage']={'version':'matrix-audit-storage/v2','logical_observations':storage['rows']['audit'],
            'physical_records':tables['audit'].height,'closed_records':storage['physical_records'],'open_intervals':len(storage['active']),
            'stored_part_bytes':total_bytes,'current_audit_parquet_bytes':tables['audit'].byte_size,'return_parquet_bytes':tables['returns'].byte_size,'rebalance_parquet_bytes':tables['rebalances'].byte_size,'legacy_estimated_audit_bytes':summary['audit_bytes'],'audit_logical_hash':storage['hashes']['audit'],
            'context_logical_hash':storage['context_logical_hash'],'record_semantics':'clock observations, not loss amounts; exposure ratios are joined to per-clock equity, never frozen in an interval'}
        diagnostics={**diagnostics,'complete':complete,'execution_mode':'gap_disk_v2','chunk_count':len(parts),'resumed_chunks':resumed,
            'workspace':str(work),'storage_bytes':total_bytes,'resources_path':str(work/'resources.json'),'capacity_pause':pause.as_dict() if pause else None,
            'budget_revision':revision,'effective_storage_policy':policy.model_dump(mode='json'),'allocated_workspace_bytes':sum(p['bytes'] for p in parts)+orphan_bytes+sum(p.stat().st_size for p in work.iterdir() if p.is_file()),'checkpoint_version':'matrix-gap-checkpoint/v2'}
        return MatrixResult(run_id,logical_result_hash(run_id,checkpoint),tables['returns'],tables['rebalances'],checkpoint,
            () if summary['research_status']=='completed' else (summary['research_status'],),diagnostics,tables['audit'],summary)


def revise_storage_budget(workspace,*,disk_budget_mb=None,min_free_space_mb=None,approved_by,reason,allow_write=False):
    """Explicit non-economic resource revision; preserves original source/config identity."""
    if not allow_write or not approved_by.strip() or not reason.strip():raise PermissionError('explicit current-task resource approval required')
    from bfbt.config.backtest import MatrixAuditStorageConfig
    work=Path(workspace).resolve()
    if not any(work.parts[i:i+2]==('data','backtest') for i in range(len(work.parts)-1)):raise ValueError('workspace must belong under data/backtest')
    with (work/'.execution.lock').open('a+b') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        record=checked_json(work/'progress.json',128*1024**2) if (work/'progress.json').exists() else {'identity':checked_json(work/'identity.json',1024*1024),'parts':[]}
        for part in record['parts']:verify_part(work,part)
        changes={k:v for k,v in (('disk_budget_mb',disk_budget_mb),('min_free_space_mb',min_free_space_mb)) if v is not None}
        if not changes:raise ValueError('no resource changes requested')
        MatrixAuditStorageConfig.model_validate(changes)
        old=checked_json(work/'budget-revision.json',1024*1024) if (work/'budget-revision.json').exists() else None
        value={'version':'matrix-budget-revision/v1','identity':record['identity'],'approved_by':approved_by,'reason':reason,
            'changes':{**(old['changes'] if old else {}),**changes},'parent_sha256':sha256_file(work/'budget-revision.json') if old else None}
        identity=content_sha256(value)
        atomic_json(work/'budget-revisions'/f'{identity}.json',value)
        atomic_json(work/'budget-revision.json',value)
        return value
