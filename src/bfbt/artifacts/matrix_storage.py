"""Versioned partitioned Matrix publication and read-only-source report rebuild."""
from __future__ import annotations
from dataclasses import replace
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import shutil
import tempfile
from time import perf_counter
import polars as pl
from bfbt.data.hashing import content_sha256,sha256_file
from bfbt.engine.fast_matrix.partitioned import PartitionedTable,TableShard,atomic_json,MatrixCapacityPause
from bfbt.engine.fast_matrix.bounded_gap import SCHEMAS,logical_result_hash,checked_json
from bfbt.engine.fast_matrix.missing_price import checkpoint_from_json,_rss
from bfbt.engine.fast_matrix.result import MatrixResult
from bfbt.reports.matrix_storage import write_disk_report,VERSION


def read_table(root,index):
    value=checked_json(root/index,128*1024**2)
    if value['version']!='matrix-partitioned-table/v1' or value['kind'] not in SCHEMAS:raise ValueError('unknown Matrix table storage version')
    expected_schema='matrix-audit-interval/v2' if value['kind']=='audit' else 'matrix-economic-ledger/v1'
    if value.get('schema_version')!=expected_schema or value['schema']!={k:str(v) for k,v in SCHEMAS[value['kind']].items()}:raise ValueError('unknown or conflicting Matrix shard schema')
    table_root=(root/index).parent
    table=PartitionedTable(table_root,tuple(TableShard(**p) for p in value['shards']),SCHEMAS[value['kind']],value['logical_hash'],value['logical_rows'],value['kind'],value.get('context_logical_hash'))
    if table.height!=value['physical_rows'] or table.byte_size!=value['stored_bytes']:raise ValueError('table index totals mismatch')
    return table

def verify_table(root,index):
    table=read_table(root,index);physical=logical=0
    for batch in table.iter_batches():
        physical+=batch.height
        if table.kind=='audit' and batch.filter((pl.col('observations')<1)|(pl.col('cursor')<1)|(pl.col('cursor_end')<pl.col('cursor'))).height:raise ValueError('invalid audit interval count/cursor')
        logical+=int(batch['observations'].sum()) if table.kind=='audit' else batch.height
    if physical!=table.height or logical!=table.logical_rows:raise ValueError('table logical/physical row count mismatch')
    return table

class PublicationBudget:
    def __init__(self,root,config,source_bytes,effective_policy=None):
        self.root=root;self.used=0;self.source_bytes=source_bytes
        self.started=perf_counter();self.last_progress=0.
        self.progress_path=root.parent/(root.name+".resources.json")
        policy=effective_policy or config['matrix_missing_price']['audit_storage']
        self.cap=policy['disk_budget_mb']*1024**2;self.free_floor=policy['min_free_space_mb']*1024**2
    def check(self,planned=0):
        if self.source_bytes+self.used+planned>self.cap:raise MatrixCapacityPause('publication_disk_budget',self.root,{'source_bytes':self.source_bytes,'publication_bytes':self.used})
        if shutil.disk_usage(self.root).free-planned<self.free_floor:raise MatrixCapacityPause('publication_disk_free',self.root)
    def charge(self,path):
        self.used+=path.stat().st_size;self.check()
        elapsed=perf_counter()-self.started
        if elapsed-self.last_progress>=1:
            atomic_json(self.progress_path,{'phase':'publication_or_rebuild','status':'running','elapsed_seconds':elapsed,'written_bytes':self.used,
                'rss_mb':_rss(),'remaining_disk_budget_bytes':self.cap-self.source_bytes-self.used,'eta_seconds':None,
                'estimate_limitation':'publication includes data copies and variable-size audit pages; no reliable full-phase ETA yet'})
            self.last_progress=elapsed
    def copy(self,source,destination):
        size=source.stat().st_size;self.check(size);destination.parent.mkdir(parents=True,exist_ok=True)
        with source.open('rb') as src,destination.open('xb') as dst:
            shutil.copyfileobj(src,dst,length=1024*1024);dst.flush();os.fsync(dst.fileno())
        self.charge(destination)


def _tables(result,root,budget):
    from bfbt.artifacts.matrix import MatrixPart
    indices={}
    for name,table in (('returns',result.returns),('rebalance_summary',result.rebalance_summary),('missing_price_audit',result.gap_audit)):
        target=root/'tables'/name;target.mkdir(parents=True)
        shards=[]
        for ordinal,source in enumerate(table.shards):
            old=(table.root/source.path).resolve()
            if not old.is_relative_to(table.root.resolve()) or old.stat().st_size!=source.bytes or sha256_file(old)!=source.sha256:raise ValueError('source table changed before publication')
            path=target/f'part-{ordinal:08d}.parquet';budget.copy(old,path)
            shards.append(replace(source,path=path.name))
        published=replace(table,root=target,shards=tuple(shards))
        path=target/'index.json';atomic_json(path,published.index());budget.charge(path)
        indices[name]=MatrixPart(path=str(path.relative_to(root)),row_count=table.height,byte_size=path.stat().st_size,sha256=sha256_file(path))
    return indices


def _write(result,schedule,root,config,context,*,cached_metrics=None):
    budget=PublicationBudget(root,config,int(result.diagnostics.get('allocated_workspace_bytes',result.diagnostics.get('storage_bytes',0))),result.diagnostics.get('effective_storage_policy'))
    indices=_tables(result,root,budget)
    payloads={'resolved_config.json':config,'missing_price.json':dict(result.missing_price_summary),'checkpoint.json':result.checkpoint.__dict__,
        'environment.json':result.diagnostics.get('execution_environment',{}),'research_context.json':context,'storage_progress.json':dict(result.diagnostics),
        'warnings.json':list(result.warnings)}
    for name,payload in payloads.items():
        path=root/name;atomic_json(path,payload);budget.charge(path)
    metrics=write_disk_report(result,schedule,config,root,context=context,charge=budget.charge,cached_metrics=cached_metrics)
    path=root/'metrics.json';atomic_json(path,metrics);budget.charge(path)
    return indices,budget


def publish_partitioned(store,result,schedule,*,resolved_config,market_identity,research_context=None):
    from bfbt.artifacts.matrix import MatrixResearchManifest,MatrixPart,MatrixArtifactError
    if result.missing_price_summary['technical_status']=='capacity_paused':raise MatrixCapacityPause(result.diagnostics['capacity_pause']['reason'],result.diagnostics['workspace'],{'source_complete':False})
    if result.missing_price_summary['technical_status']!='succeeded':raise MatrixArtifactError('incomplete Matrix execution cannot be published')
    existing=store.load(result.run_id);config_hash=content_sha256(resolved_config)
    if existing:
        if existing.result_hash!=result.result_hash or existing.resolved_config_sha256!=config_hash:raise MatrixArtifactError('matrix identity collision')
        return existing
    staging=Path(tempfile.mkdtemp(prefix='.'+result.run_id+'-',dir=store.root))
    try:
        indices,budget=_write(result,schedule,staging,resolved_config,research_context or {})
        target=staging/'tables'/'target_schedule.parquet';schedule.frame.write_parquet(target);budget.charge(target)
        axis=staging/'target_schedule_metadata.json'
        atomic_json(axis,{'target_schedule_id':schedule.schedule_id,'parent_sha256':schedule.parent_manifest_sha256,'symbol_axis':list(schedule.symbol_axis or tuple(sorted(schedule.frame['symbol'].cast(pl.String).unique().to_list()))),'rebalance_times':[t.isoformat() for t in schedule.rebalance_times]});budget.charge(axis)
        tables={'target_schedule':MatrixPart(path=str(target.relative_to(staging)),row_count=schedule.frame.height,byte_size=target.stat().st_size,sha256=sha256_file(target))}
        files={str(p.relative_to(staging)):MatrixPart(path=str(p.relative_to(staging)),row_count=0,byte_size=p.stat().st_size,sha256=sha256_file(p))
               for p in staging.rglob('*') if p.is_file() and 'tables' not in p.relative_to(staging).parts}
        manifest=MatrixResearchManifest(manifest_version='matrix-research-run/v2',run_id=result.run_id,created_at=datetime.now(timezone.utc),
            result_hash=result.result_hash,target_schedule_id=schedule.schedule_id,target_parent_sha256=schedule.parent_manifest_sha256,
            market_identity=market_identity,resolved_config_sha256=config_hash,backend_decision=dict(result.diagnostics['backend_decision']),
            research_context=dict(research_context or {}),tables=tables,files=files,partitioned_tables=indices)
        raw=manifest.model_dump(mode='json')
        if len(json.dumps(raw).encode())>resolved_config['matrix_missing_price']['audit_storage']['metadata_mb']*1024**2:raise MatrixCapacityPause('publication_index_budget',staging)
        atomic_json(staging/'manifest.json',raw);budget.charge(staging/'manifest.json')
        final=store.directory(result.run_id);os.rename(staging,final);store.verify(final,manifest)
        resources=Path(result.diagnostics['workspace'])/'publication-resources.json'
        atomic_json(resources,{'version':'matrix-publication-resources/v1','status':'succeeded','source_bytes':budget.source_bytes,'published_bytes':budget.used,'rss_mb':_rss()})
        return manifest
    except Exception as exc:
        recoverable=isinstance(exc,MatrixCapacityPause) or isinstance(exc,OSError) and exc.errno in {28,122,5}
        if isinstance(exc,MatrixCapacityPause) or isinstance(exc,OSError) and exc.errno in {28,122,5}:
            work=Path(result.diagnostics['workspace'])
            reserve=work/'capacity-reserve.bin'
            if reserve.exists():reserve.unlink()
            try:atomic_json(work/'publication-resources.json',{'status':'capacity_paused','reason':getattr(exc,'reason','io_write_failure'),'message':str(exc)})
            except OSError:pass
        shutil.rmtree(staging,ignore_errors=True)
        if recoverable:raise MatrixCapacityPause(getattr(exc,'reason','io_write_failure'),result.diagnostics['workspace'],{'phase':'publication','source_complete':True,'recovery':'retry publication from verified workspace after restoring capacity or an explicit budget revision'}) from exc
        raise


def load_partitioned_result(store,run_id):
    manifest=store.load(run_id)
    if manifest is None or manifest.manifest_version!='matrix-research-run/v2':raise ValueError('partitioned Matrix v2 run required')
    root=store.directory(run_id)
    tables={key:read_table(root,value.path) for key,value in manifest.partitioned_tables.items()}
    checkpoint=checkpoint_from_json(checked_json(root/'checkpoint.json',128*1024**2))
    if logical_result_hash(run_id,checkpoint)!=manifest.result_hash:raise ValueError('saved Matrix checkpoint/result identity mismatch')
    summary=checked_json(root/'missing_price.json',128*1024**2)
    diagnostics=checked_json(root/'storage_progress.json',128*1024**2)
    result=MatrixResult(run_id,manifest.result_hash,tables['returns'],tables['rebalance_summary'],checkpoint,() if summary['research_status']=='completed' else (summary['research_status'],),diagnostics,tables['missing_price_audit'],summary)
    for kind,table in (('returns',result.returns),('rebalances',result.rebalance_summary),('audit',result.gap_audit)):
        if table.logical_hash!=checkpoint.gap_state['audit_storage']['hashes'][kind]:raise ValueError('table/checkpoint logical hash mismatch')
        if kind=='audit' and table.context_logical_hash!=checkpoint.gap_state['audit_storage']['context_logical_hash']:raise ValueError('context/checkpoint logical hash mismatch')
    return result


def rebuild_partitioned_report(run, output, *, allow_write=False):
    """Compatibility entry; use the unified saved-result report application."""
    from bfbt.application.matrix_reports import rebuild_matrix_report
    return rebuild_matrix_report(run, output, allow_write=allow_write)
