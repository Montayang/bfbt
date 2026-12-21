"""Synthetic lossless storage, economic parity and bounded consumption for A53."""
from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path
import polars as pl
import pytest
from polars.testing import assert_frame_equal
from bfbt.config.backtest import BacktestConfig
from bfbt.engine.fast_matrix.kernel import run_fast_matrix
from bfbt.engine.fast_matrix.chunked import run_fast_matrix_chunked
from bfbt.engine.fast_matrix.partitioned import PartitionedTable,MatrixCapacityPause
from bfbt.engine.fast_matrix.audit_reader import iter_logical_audit
from test_acceptance_48_matrix_gaps import config,bars,schedule,START


def v2(**storage):
    c=config();raw=c.model_dump(mode='json')
    raw['matrix_missing_price']['audit_storage']={'min_free_space_mb':0,**storage}
    return BacktestConfig.model_validate(raw)

def disk_run(tmp_path,c=None,b=None,s=None,**kwargs):
    return run_fast_matrix_chunked(s or schedule((0,{'A':.5,'B':-.5}),(2,{})),(b if b is not None else bars(tuple((i,s) for i in (2,3) for s in ('A','B')))).lazy(),
        config=c or v2(),market_identity='a53',workspace_root=tmp_path/'data/backtest/work',**kwargs)

def rows(table):return table.collect(max_rows=100000,max_bytes=64*1024**2)

def test_legacy_omission_preserves_serialization():
    assert 'audit_storage' not in config().model_dump(mode='json')['matrix_missing_price']

def test_lossless_interval_audit_and_economics(tmp_path):
    c=v2();s=schedule((0,{'A':.5,'B':-.5}),(2,{}));b=bars(tuple((i,s) for i in (2,3) for s in ('A','B')))
    old=run_fast_matrix(s,b,config=config(),market_identity='a53')
    new=disk_run(tmp_path,c,b,s)
    assert isinstance(new.returns,PartitionedTable) and isinstance(new.gap_audit,PartitionedTable)
    assert_frame_equal(rows(new.returns).drop('run_id'),old.returns.drop('run_id'))
    assert_frame_equal(rows(new.rebalance_summary).drop('run_id'),old.rebalance_summary.drop('run_id'))
    expanded=list(iter_logical_audit(new.gap_audit,tmp_path/'sort',max_observations=10000,max_disk_bytes=10*1024**2))
    assert_frame_equal(pl.DataFrame(expanded,schema=old.gap_audit.schema),old.gap_audit)
    assert new.checkpoint.cash==old.checkpoint.cash
    assert new.missing_price_summary['audit_rows']==old.missing_price_summary['audit_rows']

def test_cross_chunk_resume_keeps_tail_and_logical_hash(tmp_path):
    c=v2(working_clock_ticks=1,buffer_rows=1)
    partial=disk_run(tmp_path,c,stop_after_chunks=3)
    assert partial.missing_price_summary['technical_status']=='incomplete'
    resumed=disk_run(tmp_path,c)
    fresh=disk_run(tmp_path/'fresh',c)
    assert resumed.result_hash==fresh.result_hash
    assert resumed.gap_audit.logical_hash==fresh.gap_audit.logical_hash
    assert rows(resumed.gap_audit).height<=resumed.gap_audit.logical_rows
    with pytest.raises(ValueError,match='budget'):resumed.returns.collect(max_rows=1,max_bytes=1000)


def test_no_intent_compresses_but_retains_every_observation(tmp_path):
    b=bars(tuple((i,'B') for i in range(6)))
    s=schedule((0,{'A':.5,'B':0.}))
    result=disk_run(tmp_path,v2(working_clock_ticks=1),b,s)
    raw=rows(result.gap_audit)
    background=raw.filter(pl.col('event')=='no_intent_missing')
    assert background['observations'].sum()==5
    assert background.height==1


def test_corrupt_partition_is_rejected_on_resume(tmp_path):
    result=disk_run(tmp_path,stop_after_chunks=1)
    shard=result.returns.root/result.returns.shards[0].path
    shard.write_bytes(shard.read_bytes()[:20])
    with pytest.raises(Exception,match='tampered'):disk_run(tmp_path)


def test_disk_publication_verification_and_saved_rebuild(tmp_path):
    from bfbt.artifacts.matrix import MatrixResearchStore
    from bfbt.artifacts.matrix_storage import load_partitioned_result,rebuild_partitioned_report
    result=disk_run(tmp_path)
    store=MatrixResearchStore(tmp_path/'data/backtest/research_runs')
    s=schedule((0,{'A':.5,'B':-.5}),(2,{}));c=v2()
    manifest=store.publish(result,s,resolved_config=c.model_dump(mode='json'),market_identity='a53')
    assert manifest.manifest_version=='matrix-research-run/v2'
    assert manifest.partitioned_tables and 'missing_price_audit' in manifest.partitioned_tables
    loaded=load_partitioned_result(store,result.run_id)
    assert loaded.result_hash==result.result_hash
    original=store.directory(result.run_id)/'manifest.json';before=original.read_bytes()
    rebuilt=rebuild_partitioned_report(original.parent,tmp_path/'data/backtest/report-view',allow_write=True)
    assert rebuilt.exists() and original.read_bytes()==before
    assert (rebuilt.parent/'audit-pages/page-000001.zh-CN.html').exists()


@pytest.mark.parametrize('mark',[False,True])
def test_funding_partial_price_recovery_and_pending_context_are_lossless(tmp_path,mark):
    raw=config().model_dump(mode='json');raw['execution']['funding']['enabled']=True
    if mark:raw['valuation']['price']='mark_close'
    old_config=BacktestConfig.model_validate(raw)
    raw['matrix_missing_price']['audit_storage']={'min_free_space_mb':0,'buffer_rows':1,'working_clock_ticks':1}
    new_config=BacktestConfig.model_validate(raw)
    b=bars(tuple((i,'A') for i in (1,2,3)),{(4,'A'):80.})
    m=bars(prices={(2,'A'):90.,(3,'A'):85.}) if mark else None
    s=schedule((0,{'A':.5}),(1,{'A':.25}),(2,{'A':-.5}),(3,{'A':.6}))
    funding=pl.DataFrame({'funding_time':[START+timedelta(minutes=1,seconds=30),START+timedelta(minutes=3)],'symbol':['A','A'],'funding_rate':[.01,None]})
    old=run_fast_matrix(s,b,config=old_config,market_identity='complex',mark_bars=m,funding=funding)
    new=run_fast_matrix_chunked(s,b.lazy(),config=new_config,market_identity='complex',mark_bars=m.lazy() if m is not None else None,funding=funding.lazy(),workspace_root=tmp_path/'data/backtest/work')
    assert_frame_equal(rows(new.returns).drop('run_id'),old.returns.drop('run_id'))
    expanded=list(iter_logical_audit(new.gap_audit,tmp_path/'sort',max_observations=1000,max_disk_bytes=10*1024**2))
    assert_frame_equal(pl.DataFrame(expanded,schema=old.gap_audit.schema),old.gap_audit)
    physical=rows(new.gap_audit)
    pending=[json.loads(r['context_json'])['pending'] for r in physical.filter(pl.col('event')=='affected_valuation').iter_rows(named=True)]
    assert any(p is not None for p in pending)


def test_disk_pause_and_explicit_budget_revision_resume(tmp_path):
    from bfbt.engine.fast_matrix.bounded_gap import revise_storage_budget
    raw=v2(disk_budget_mb=1,working_clock_ticks=1).model_dump(mode='json');raw['run']['end']=(START+timedelta(minutes=200)).isoformat()
    c=BacktestConfig.model_validate(raw)
    result=disk_run(tmp_path,c,s=schedule((0,{'A':.5})))
    assert result.missing_price_summary['technical_status']=='capacity_paused'
    work=Path(result.diagnostics['workspace']);assert (work/'capacity_pause.json').exists()
    from bfbt.artifacts.matrix import MatrixResearchStore,MatrixArtifactError
    with pytest.raises(MatrixCapacityPause):MatrixResearchStore(tmp_path/'data/backtest/runs').publish(result,schedule((0,{'A':.5})),resolved_config=c.model_dump(mode='json'),market_identity='a53')
    revise_storage_budget(work,disk_budget_mb=20,approved_by='synthetic user',reason='explicit capacity test revision',allow_write=True)
    resumed=disk_run(tmp_path,c,s=schedule((0,{'A':.5})))
    assert resumed.missing_price_summary['technical_status']=='succeeded'
    assert resumed.diagnostics['resumed_chunks']>0 and resumed.diagnostics['budget_revision']['changes']['disk_budget_mb']==20


def test_interval_noncontiguous_observations_do_not_invent_ticks(tmp_path):
    from bfbt.config.backtest import MatrixAuditStorageConfig
    from bfbt.engine.fast_matrix.audit_storage import AuditTransaction,AUDIT_V2_SCHEMA,expand_record
    root=tmp_path/'data/backtest/transaction';root.mkdir(parents=True)
    sink=AuditTransaction(root,MatrixAuditStorageConfig(min_free_space_mb=0),{'audit':AUDIT_V2_SCHEMA})
    for cursor,minute in [(1,0),(2,2)]:sink.emit({'cursor':cursor,'timestamp':START+timedelta(minutes=minute),'symbol':None,'event':'no_intent_missing','quantity':1.,'detail':'["A"]'},clock_seconds=60,context={})
    sink.finish(True)
    physical=pl.concat([pl.read_parquet(root/p.path) for p in sink.shards['audit']])
    assert physical.height==2
    assert [r['timestamp'] for row in physical.iter_rows(named=True) for r in expand_record(row)]==[START,START+timedelta(minutes=2)]


def test_consumer_chain_never_calls_full_materialization(tmp_path,monkeypatch):
    from bfbt.artifacts.matrix import MatrixResearchStore
    from bfbt.artifacts.matrix_storage import rebuild_partitioned_report
    from bfbt.engine.fast_matrix.audit_reader import export_audit_csv
    result=disk_run(tmp_path)
    def forbidden(*args,**kwargs):raise AssertionError('unbounded table collect attempted')
    monkeypatch.setattr(PartitionedTable,'collect',forbidden)
    store=MatrixResearchStore(tmp_path/'data/backtest/runs')
    manifest=store.publish(result,schedule((0,{'A':.5,'B':-.5}),(2,{})),resolved_config=v2().model_dump(mode='json'),market_identity='a53')
    assert store.load(manifest.run_id)==manifest
    rebuild_partitioned_report(store.directory(manifest.run_id),tmp_path/'data/backtest/new-report',allow_write=True)
    exported=export_audit_csv(result.gap_audit,tmp_path/'data/backtest/export',max_observations=10000,max_disk_bytes=10*1024**2,allow_write=True)
    assert exported.exists()


def test_cli_default_new_template_and_old_config_remains_unchanged(tmp_path):
    from typer.testing import CliRunner
    from bfbt.cli import app
    import yaml
    old=tmp_path/'old.yml';old.write_text(yaml.safe_dump(config().model_dump(mode='json')));before=old.read_bytes()
    rendered=CliRunner().invoke(app,['research','matrix-storage','template',str(old)])
    assert rendered.exit_code==0,rendered.output
    assert json.loads(rendered.output)['matrix_missing_price']['audit_storage']['storage_version']=='matrix-audit-storage/v2'
    assert old.read_bytes()==before


def test_atomic_commit_interruption_retains_orphan_without_reuse(tmp_path,monkeypatch):
    import errno
    import bfbt.engine.fast_matrix.bounded_gap as module
    original=module.atomic_json
    def fail(path,payload):
        if Path(path).name=='progress.json':raise OSError(errno.EIO,'synthetic interrupted progress commit')
        return original(path,payload)
    monkeypatch.setattr(module,'atomic_json',fail)
    with pytest.raises(MatrixCapacityPause,match='io_write_failure'):disk_run(tmp_path)
    work=next((tmp_path/'data/backtest/work').iterdir())
    orphan=next(work.glob('part-*'))
    saved={str(p.relative_to(orphan)):p.read_bytes() for p in orphan.iterdir() if p.is_file()}
    monkeypatch.setattr(module,'atomic_json',original)
    result=disk_run(tmp_path)
    assert result.missing_price_summary['technical_status']=='succeeded'
    assert all((orphan/name).read_bytes()==raw for name,raw in saved.items())
    assert orphan.name in json.loads((work/'resources.json').read_text())['orphans']


def test_enospc_rolls_back_current_part_and_resumes(tmp_path,monkeypatch):
    import errno
    original=pl.DataFrame.write_parquet
    calls=0
    def fail(frame,path,*args,**kwargs):
        nonlocal calls
        if Path(path).name.startswith('returns-'):
            calls+=1
            if calls==2:
                Path(path).write_bytes(b'incomplete parquet')
                raise OSError(errno.ENOSPC,'synthetic disk full')
        return original(frame,path,*args,**kwargs)
    monkeypatch.setattr(pl.DataFrame,'write_parquet',fail)
    paused=disk_run(tmp_path)
    assert paused.missing_price_summary['technical_status']=='capacity_paused'
    assert paused.diagnostics['capacity_pause']['reason']=='io_write_failure'
    last=paused.checkpoint.gap_state['next_open']
    monkeypatch.setattr(pl.DataFrame,'write_parquet',original)
    resumed=disk_run(tmp_path)
    assert resumed.diagnostics['resumed_chunks']==1 and resumed.checkpoint.gap_state['next_open']>last


def test_layout_changes_preserve_legacy_and_context_logical_stream(tmp_path):
    one=disk_run(tmp_path/'one',v2(buffer_rows=1,working_clock_ticks=1))
    other=disk_run(tmp_path/'other',v2(buffer_rows=4096,working_clock_ticks=6))
    assert_frame_equal(rows(one.returns).drop('run_id'),rows(other.returns).drop('run_id'))
    assert one.gap_audit.logical_hash==other.gap_audit.logical_hash
    assert one.missing_price_summary['storage']['context_logical_hash']==other.missing_price_summary['storage']['context_logical_hash']


def test_exact_events_flush_within_one_long_native_clock_block(tmp_path):
    from bfbt.engine.fast_matrix.target_schedule import build_target_schedule,TARGET_SCHEDULE_SCHEMA
    symbols=[f'S{i:03d}' for i in range(20)]
    s=schedule((0,{name:.05 for name in symbols}))
    frame=pl.DataFrame([{'open_time':START,'close_time':START+timedelta(minutes=1),'symbol':name,'open':100.,'close':100.} for name in symbols])
    funding=pl.DataFrame([{'funding_time':START+timedelta(minutes=i),'symbol':name,'funding_rate':.00001} for i in range(1,61) for name in symbols])
    raw=v2(buffer_rows=128).model_dump(mode='json');raw['run']['end']=(START+timedelta(minutes=60)).isoformat()
    raw['performance'].update(chunk_interval='1d',max_input_rows_per_chunk=5000);raw['execution']['funding']['enabled']=True
    raw['matrix_missing_price'].update(max_audit_rows=1,max_audit_mb=1)
    result=run_fast_matrix_chunked(s,frame.lazy(),config=BacktestConfig.model_validate(raw),market_identity='events',funding=funding.lazy(),workspace_root=tmp_path/'data/backtest/work')
    assert result.diagnostics['chunk_count']==1
    assert len(result.gap_audit.shards)>1
    physical=rows(result.gap_audit)
    assert physical.filter(pl.col('event')=='funding_settled').height==1200
    resources=json.loads(Path(result.diagnostics['resources_path']).read_text())
    assert resources['buffer_peak_estimated_bytes']<=4*1024**2
    assert resources['estimates']['eta_seconds']==[0.,0.]


def test_export_refuses_implicit_unbounded_expansion(tmp_path):
    from bfbt.engine.fast_matrix.audit_reader import export_audit_csv
    result=disk_run(tmp_path)
    with pytest.raises(ValueError,match='observation budget'):
        export_audit_csv(result.gap_audit,tmp_path/'data/backtest/export',max_observations=1,max_disk_bytes=1024*1024,allow_write=True)
    assert not (tmp_path/'data/backtest/export/manifest.json').exists()


def test_coverage_set_changes_partial_clocks_and_no_false_severity(tmp_path):
    from bfbt.engine.fast_matrix.target_schedule import TargetSchedule
    base=schedule((0,{'A':0.,'B':0.}))
    b=bars(tuple((i,s) for i in range(6) for s in ('A','B') if not (i==0 and s=='A' or i==3 and s=='B')))
    b=b.with_columns(pl.when(pl.col('open_time')==START).then(START+timedelta(seconds=30)).otherwise(pl.col('close_time')).alias('close_time'))
    old=run_fast_matrix(base,b,config=config(),market_identity='sets')
    new=run_fast_matrix_chunked(base,b.lazy(),config=v2(),market_identity='sets',workspace_root=tmp_path/'data/backtest/work')
    expanded=list(iter_logical_audit(new.gap_audit,tmp_path/'sort',max_observations=100,max_disk_bytes=1024*1024))
    assert_frame_equal(pl.DataFrame(expanded,schema=old.gap_audit.schema),old.gap_audit)
    assert not new.missing_price_summary['severe_data_impact']
    assert len(rows(new.gap_audit)['detail'].unique())>1


def test_full_export_context_and_explicit_disk_limit(tmp_path):
    from bfbt.engine.fast_matrix.audit_reader import export_audit_csv
    result=disk_run(tmp_path)
    full=export_audit_csv(result.gap_audit,tmp_path/'data/backtest/full-export',max_observations=1000,max_disk_bytes=1024*1024,allow_write=True)
    import csv
    with full.open() as stream:exported=list(csv.DictReader(stream))
    assert len(exported)==result.gap_audit.logical_rows and 'context_json' in exported[0]
    with pytest.raises(MatrixCapacityPause,match='disk_budget'):
        export_audit_csv(result.gap_audit,tmp_path/'data/backtest/tiny-export',max_observations=1000,max_disk_bytes=1000,allow_write=True)


def test_new_templates_default_to_disk_storage_without_mutating_legacy():
    from bfbt.application.multifactor_portfolio import baseline_choice
    from test_acceptance_47_multifactor import spec
    choice=baseline_choice(spec(),feature_set='full',method='ridge',fee_bps=4,slippage_bps=2,expected_turnover_per_rebalance=.5,local_missing_price=True)
    assert choice.execution.matrix_missing_price.audit_storage is not None
    assert choice.template_version=='top-bottom-20pct-equal/v3-disk-audit'
    assert 'audit_storage' not in config().matrix_missing_price.model_dump(mode='json')


def test_same_size_hash_damage_and_future_schema_are_rejected(tmp_path):
    result=disk_run(tmp_path,stop_after_chunks=1)
    path=result.returns.root/result.returns.shards[0].path
    value=bytearray(path.read_bytes());value[len(value)//2]^=1;path.write_bytes(value)
    with pytest.raises(Exception,match='tampered'):disk_run(tmp_path)


def test_publication_capacity_status_is_distinct_and_source_stays_reusable(tmp_path,monkeypatch):
    from bfbt.artifacts.matrix import MatrixResearchStore
    from bfbt.artifacts.matrix_storage import PublicationBudget
    from typer.testing import CliRunner
    from bfbt.cli import app
    result=disk_run(tmp_path);store=MatrixResearchStore(tmp_path/'data/backtest/runs')
    original=PublicationBudget.check
    def no_room(self,planned=0):raise MatrixCapacityPause('publication_disk_budget',self.root)
    monkeypatch.setattr(PublicationBudget,'check',no_room)
    with pytest.raises(MatrixCapacityPause) as error:
        store.publish(result,schedule((0,{'A':.5,'B':-.5}),(2,{})),resolved_config=v2().model_dump(mode='json'),market_identity='a53')
    assert Path(error.value.workspace).is_dir()
    assert not store.directory(result.run_id).exists()
    status=CliRunner().invoke(app,['research','matrix-storage','status',result.diagnostics['workspace']])
    assert status.exit_code==0 and json.loads(status.output)['status']=='capacity_paused'
    monkeypatch.setattr(PublicationBudget,'check',original)
    assert store.publish(result,schedule((0,{'A':.5,'B':-.5}),(2,{})),resolved_config=v2().model_dump(mode='json'),market_identity='a53').run_id==result.run_id


def test_resource_progress_updates_with_actual_committed_work(tmp_path):
    first=disk_run(tmp_path,stop_after_chunks=1)
    path=Path(first.diagnostics['resources_path']);before=json.loads(path.read_text())
    assert 0<before['completed_ticks']<before['total_ticks']
    assert before['estimates']['eta_seconds'][1]>0
    final=disk_run(tmp_path);after=json.loads(path.read_text())
    assert after['completed_ticks']==after['total_ticks'] and after['committed_parts']>before['committed_parts']
    assert after['logical_observations']>before['logical_observations']
    assert after['estimates']['eta_seconds']==[0.,0.]
    assert 'not guarantees' in after['estimates']['basis'] or 'exceed this range' in after['estimates']['basis']
