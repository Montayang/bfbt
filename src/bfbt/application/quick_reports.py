"""Verify saved Quick evidence and publish new unified reports, never factors."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path,PurePosixPath

import polars as pl
import pyarrow.parquet as pq

from bfbt.artifacts.multifactor import inventory,verify_inventory,write_json
from bfbt.data.hashing import content_sha256,sha256_file
from bfbt.reports.quick import MAX_ROWS,QUICK_REPORT_VERSION,summary_rows,validate_rows,write_quick_report_variants

MAX_JSON_BYTES=64*1024**2
MAX_NATIVE_ROWS=2_000_000


def _json(path):
    if path.stat().st_size>MAX_JSON_BYTES:raise ValueError('QUICK_SOURCE_JSON_BYTE_BUDGET')
    def pairs(values):
        result={}
        for k,v in values:
            if k in result:raise ValueError('DUPLICATE_SOURCE_JSON_KEY')
            result[k]=v
        return result
    return json.loads(path.read_text(encoding='utf-8'),object_pairs_hook=pairs)


def _relative(root,descriptor,*,suffix=None):
    name=descriptor.get('path') if isinstance(descriptor,dict) else descriptor
    if not isinstance(name,str):raise ValueError('SAVED_RESULT_PATH_REQUIRED')
    rel=PurePosixPath(name)
    if rel.is_absolute() or '..' in rel.parts or '\\' in name or any(p.startswith('.env') or p.lower() in ('credentials','secrets') for p in rel.parts):raise ValueError('UNSAFE_QUICK_SOURCE_PATH')
    path=(root/name).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file() or suffix and path.suffix!=suffix:
        raise ValueError('QUICK_SOURCE_MISSING_OR_ESCAPES_ROOT')
    return path


def _finite(column):return pl.when(pl.col(column).is_finite()).then(pl.col(column)).otherwise(None)


def summarize_saved_diagnostics(tables,metadata,root,admit):
    """Stream aggregate existing diagnostic tables, not raw factor/price inputs."""
    metrics={}
    def scan(name):
        descriptor=tables.get(name)
        if descriptor is None:return None
        if not isinstance(descriptor,dict) or not descriptor.get('sha256'):
            raise ValueError('NATIVE_DIAGNOSTIC_HASH_REQUIRED')
        path=_relative(root,descriptor,suffix='.parquet');admit(path,descriptor)
        frame=pl.scan_parquet(path);columns=set(frame.collect_schema().names())
        for key,value in descriptor.get('filters',{}).items():
            if key not in columns or isinstance(value,(dict,list)):raise ValueError('INVALID_SAVED_DIAGNOSTIC_FILTER')
            frame=frame.filter(pl.col(key)==value)
        start,end=metadata.get('period_start'),metadata.get('period_end')
        if start is not None or end is not None:
            if 'timestamp' not in columns:raise ValueError('DIAGNOSTIC_TIME_SCOPE_UNAVAILABLE')
            from datetime import datetime
            for bound,lower in ((start,True),(end,False)):
                if bound is not None:
                    t=datetime.fromisoformat(str(bound).replace('Z','+00:00'))
                    if t.tzinfo is None:raise ValueError('UTC_DIAGNOSTIC_PERIOD_REQUIRED')
                    frame=frame.filter(pl.col('timestamp')>=t if lower else pl.col('timestamp')<t)
        if frame.select(pl.len()).collect(engine='streaming').item()>MAX_NATIVE_ROWS:
            raise ValueError('NATIVE_DIAGNOSTIC_ROW_BUDGET; use explicit saved period filters')
        return frame
    ic=scan('ic')
    if ic is not None:
        columns=set(ic.collect_schema().names())
        expressions=[]
        for name,output in (('ic','mean_ic'),('rank_ic','mean_rank_ic')):
            if name in columns:expressions.append(_finite(name).mean().alias(output))
        if 'rank_ic' in columns:
            expressions.extend([_finite('rank_ic').std(ddof=1).alias('_std'),_finite('rank_ic').count().alias('timestamps'),
                                (_finite('rank_ic')>0).mean().alias('rank_ic_positive_fraction')])
        if expressions:
            metrics.update(ic.select(expressions).collect(engine='streaming').row(0,named=True))
            std=metrics.pop('_std',None)
            metrics['rank_ic_ir']=metrics.get('mean_rank_ic')/std if std and std>0 else None
    quantiles=scan('quantile_returns')
    q=metadata.get('quantiles')
    if quantiles is not None and isinstance(q,int) and 2<=q<=20 and {'timestamp','quantile','mean_forward_return'}<=set(quantiles.collect_schema().names()):
        if quantiles.group_by(['timestamp','quantile']).len().filter(pl.col('len')>1).select(pl.len()).collect(engine='streaming').item():
            raise ValueError('DUPLICATE_SAVED_QUANTILE_KEY')
        by_time=quantiles.group_by('timestamp').agg(_finite('mean_forward_return').filter(pl.col('quantile')==q).first().alias('_high'),
                                                  _finite('mean_forward_return').filter(pl.col('quantile')==1).first().alias('_low'))
        metrics['quantile_spread']=by_time.select((pl.col('_high')-pl.col('_low')).mean()).collect(engine='streaming').item()
    coverage=scan('coverage')
    if coverage is not None and {'eligible_count','valid_factor_count'}<=set(coverage.collect_schema().names()):
        row=coverage.select(pl.col('eligible_count').sum(),pl.col('valid_factor_count').sum()).collect(engine='streaming').row(0)
        metrics['factor_coverage']=row[1]/row[0] if row[0] else None
    turnover=scan('turnover')
    if turnover is not None and 'rank_turnover' in turnover.collect_schema().names():
        metrics['mean_rank_turnover']=turnover.select(_finite('rank_turnover').mean()).collect(engine='streaming').item()
    return metrics


def load_saved_quick(source: Path, *, source_base: Path | None = None):
    source=source.resolve()
    if source.is_dir():source=source/'summary.json'
    if not source.is_file() or source.suffix!='.json':raise ValueError('SAVED_QUICK_JSON_OR_DIRECTORY_REQUIRED')
    parts={};total_bytes=0
    def admit(path,descriptor=None):
        nonlocal total_bytes
        path=path.resolve();size=path.stat().st_size
        if path not in parts:
            total_bytes+=size
            if total_bytes>16*1024**3 or len(parts)>=100_000:raise ValueError('QUICK_SOURCE_READ_BUDGET')
            parts[path]={'name':path.name,'bytes':size,'sha256':sha256_file(path)}
        part=parts[path]
        if descriptor:
            if descriptor.get('sha256')!=part['sha256'] or descriptor.get('bytes',size)!=size:
                raise ValueError('SAVED_QUICK_SOURCE_TAMPERED')
    admit(source);payload=_json(source)
    source_manifest=source.parent/'manifest.json'
    if source_manifest.is_file():
        manifest=_json(source_manifest)
        part=manifest.get('files',{}).get(source.name) if isinstance(manifest.get('files'),dict) else None
        if isinstance(part,dict) and 'sha256' in part:
            admit(source,part)
        admit(source_manifest)
    if isinstance(payload,list):payload={'study_id':source.stem,'status':'recorded','results':payload}
    if not isinstance(payload,dict):raise ValueError('QUICK_MAPPING_OR_RESULT_LIST_REQUIRED')
    root=(source_base or source.parent).resolve()
    if payload.get('schema_version')=='quick-research-batch/v1':
        results=[]
        for entry in payload.get('entries',[]):
            if len(results)>=MAX_ROWS:raise ValueError('QUICK_REPORT_ROW_BUDGET')
            if not isinstance(entry,dict):raise ValueError('QUICK_BATCH_ENTRY_REQUIRED')
            metadata={**payload.get('defaults',{}),**entry.get('metadata',{})}
            sealed=metadata.get('status') in ('sealed','not_opened') or metadata.get('opened') is False
            if sealed:results.append(metadata);continue
            if 'tables' in entry:
                metrics=summarize_saved_diagnostics(entry['tables'],metadata,root,admit)
                results.append({**metadata,'metrics':metrics})
            elif 'result_table' in entry:
                descriptor=entry['result_table'];path=_relative(root,descriptor,suffix='.parquet');admit(path,descriptor)
                parquet=pq.ParquetFile(path)
                if parquet.metadata.num_rows+len(results)>MAX_ROWS:raise ValueError('QUICK_REPORT_ROW_BUDGET')
                for batch in parquet.iter_batches(batch_size=4096):results.extend({**metadata,**r} for r in batch.to_pylist())
            elif 'results' in entry:
                results.extend({**metadata,**r} for r in entry['results'])
            else:raise ValueError('QUICK_BATCH_REQUIRES_TABLES_OR_SAVED_RESULTS')
        payload={**payload,'results':results}
    rows=summary_rows(payload)
    normalized={**{k:v for k,v in payload.items() if k in ('study_id','title','status','contract','scope','library_release')},
                'schema_version':'quick-research-view/v1','results':[
                    {**{k:v for k,v in r.items() if k not in ('id','factor','interval','horizon','search','recorded_fields','unavailable_reasons')},
                     'index_key':r['id'],'factor_code':r['factor'],'bar_interval':r['interval'],'prediction_horizon':r['horizon']} for r in rows]}
    normalized.setdefault('study_id',str(payload.get('batch_id') or source.stem))
    normalized.setdefault('status','recorded')
    return normalized,rows,parts


def publish_quick_reports(source: Path,output_root: Path,*,allow_write=False,source_base: Path | None = None):
    if not allow_write:raise ValueError('QUICK_REPORT_WRITE_NOT_AUTHORIZED')
    source=source.resolve();source_file=source/'summary.json' if source.is_dir() else source
    root=output_root.resolve();source_root=source if source.is_dir() else source.parent
    if (source_root/'manifest.json').exists() and (root==source_root or root.is_relative_to(source_root)):
        raise ValueError('QUICK_REPORT_OUTPUT_MUST_NOT_BE_IN_SOURCE')
    summary,rows,parts=load_saved_quick(source,source_base=source_base)
    from bfbt.reports import quick,research_study
    provenance={'schema_version':'quick-report-source/v1','report_version':QUICK_REPORT_VERSION,
        'sources':list(parts.values()),'renderer_sha256':sha256_file(Path(quick.__file__)),
        'shared_template_sha256':sha256_file(Path(research_study.__file__)),'builder_sha256':sha256_file(Path(__file__)),
        'rows':len(rows),'scope_qualification':'Only saved diagnostics/summary fields are read; formulas, PIT inputs and statistical validity are not recertified',
        'native_metric_weights':'IC/IR/positive fraction/turnover by valid decision time; coverage by eligible rows; complete top/bottom pairs only'}
    report_id='qrr-'+content_sha256(provenance)[:24];final=root/report_id
    if final.exists():
        manifest=_json(final/'manifest.json')
        if manifest.get('provenance')!=provenance:raise ValueError('QUICK_REPORT_IDENTITY_CONFLICT')
        verify_inventory(final,manifest['files'])
        for path,part in parts.items():
            if path.stat().st_size!=part['bytes'] or sha256_file(path)!=part['sha256']:
                raise ValueError('QUICK_SOURCE_CHANGED_DURING_RENDER')
        return {'report_id':report_id,'directory':str(final),'report':str(final/'quick_research.html'),'reused':True}
    root.mkdir(parents=True,exist_ok=True);staging=Path(tempfile.mkdtemp(prefix='.qrr-',dir=root))
    try:
        shutil.copyfile(source_file,staging/'input.json')
        write_json(staging/'summary.json',summary);write_json(staging/'source.json',provenance)
        write_quick_report_variants(staging,summary,rows=rows,provenance=provenance)
        for path,part in parts.items():
            if path.stat().st_size!=part['bytes'] or sha256_file(path)!=part['sha256']:raise ValueError('QUICK_SOURCE_CHANGED_DURING_RENDER')
        write_json(staging/'manifest.json',{'schema_version':'quick-research-report/v1','report_id':report_id,'provenance':provenance,'files':inventory(staging)})
        os.rename(staging,final)
    except Exception:shutil.rmtree(staging,ignore_errors=True);raise
    return {'report_id':report_id,'directory':str(final),'report':str(final/'quick_research.html'),'reused':False}


def publish_quick_results(summary,output_root: Path,*,allow_write=False):
    """Standard producer: persist saved aggregate results AND reports together.

    No factor/label evaluation is invoked. The producer supplies already computed
    metrics, including original duration/bar units and exact dataset/factor IDs.
    """
    if not allow_write:raise ValueError('QUICK_RESULT_WRITE_NOT_AUTHORIZED')
    rows=summary_rows(summary);validate_rows(rows)
    root=output_root.resolve();root.mkdir(parents=True,exist_ok=True)
    # A temporary input is scoped to this producer root, never an old result.
    work=Path(tempfile.mkdtemp(prefix='.quick-saved-',dir=root.parent))
    try:
        write_json(work/'summary.json',summary)
        return publish_quick_reports(work/'summary.json',root,allow_write=True)
    finally:shutil.rmtree(work,ignore_errors=True)


def publish_saved_quick_diagnostics(tables: dict[str,Path],metadata: dict,output_root: Path,*,allow_write=False):
    """Library/native producer hook: saved four diagnostics -> automatic report.

    The source objects are never moved or changed. Explicit paths and hashes are
    bound in a small new bundle; no caller needs to assemble HTML or rerun factors.
    """
    if not allow_write:raise ValueError('QUICK_RESULT_WRITE_NOT_AUTHORIZED')
    if not tables or set(tables)-{'ic','quantile_returns','coverage','turnover'}:
        raise ValueError('SUPPORTED_SAVED_DIAGNOSTICS_REQUIRED')
    resolved={k:Path(v).resolve() for k,v in tables.items()}
    common=Path(os.path.commonpath([str(p.parent) for p in resolved.values()]))
    descriptors={k:{'path':p.relative_to(common).as_posix(),'sha256':sha256_file(p),'bytes':p.stat().st_size} for k,p in resolved.items()}
    bundle={'schema_version':'quick-research-batch/v1','study_id':metadata.get('study_id','quick-research'),
            'status':'succeeded','entries':[{'metadata':metadata,'tables':descriptors}]}
    parent=output_root.resolve().parent;parent.mkdir(parents=True,exist_ok=True)
    work=Path(tempfile.mkdtemp(prefix='.quick-native-source-',dir=parent))
    try:
        write_json(work/'summary.json',bundle)
        return publish_quick_reports(work/'summary.json',output_root,allow_write=True,source_base=common)
    finally:shutil.rmtree(work,ignore_errors=True)
