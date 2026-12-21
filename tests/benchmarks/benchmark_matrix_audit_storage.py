"""Authorized synthetic A53 end-to-end RSS/time/disk evidence, no market research."""
from datetime import datetime,timedelta,timezone
import argparse,json,resource,tempfile,time
from pathlib import Path
import polars as pl
from bfbt.config.backtest import BacktestConfig
from bfbt.engine.fast_matrix.target_schedule import TARGET_SCHEDULE_SCHEMA,build_target_schedule
from bfbt.engine.fast_matrix.chunked import run_fast_matrix_chunked
from bfbt.engine.fast_matrix.audit_reader import export_audit_csv
from bfbt.artifacts.matrix import MatrixResearchStore
from bfbt.artifacts.matrix_storage import rebuild_partitioned_report


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--ticks',type=int,default=25000);parser.add_argument('--symbols',type=int,default=3000)
    parser.add_argument('--export-mb',type=int,default=1536);args=parser.parse_args()
    root=Path('data/backtest/benchmarks').resolve();root.mkdir(parents=True,exist_ok=True)
    out=Path(tempfile.mkdtemp(prefix='a53-',dir=root));start=datetime(2026,1,1,tzinfo=timezone.utc);end=start+timedelta(minutes=args.ticks)
    names=[f'COIN{i:05d}' for i in range(args.symbols)]
    frame=pl.DataFrame([dict(signal_time=start-timedelta(minutes=1),fill_time=start,symbol=name,target_weight=0.,source_signal_id='synthetic',factor_version='synthetic',universe_version='synthetic',portfolio_version='synthetic') for name in names],schema=TARGET_SCHEDULE_SCHEMA)
    schedule=build_target_schedule(frame,rebalance_times=(start,),parent_manifest_sha256='f'*64)
    trade=pl.DataFrame(schema={'open_time':pl.Datetime('ms','UTC'),'close_time':pl.Datetime('ms','UTC'),'symbol':pl.String,'open':pl.Float64,'close':pl.Float64}).lazy()
    config=BacktestConfig.model_validate({'config_version':'v2','engine':{'backend':'fast_matrix','purpose':'research'},
        'run':{'start':start,'end':end},'matrix_missing_price':{'max_audit_mb':1,'max_audit_rows':1,'audit_storage':{'min_free_space_mb':128}},
        'schedule':{'factor_interval':'1m','rebalance_interval':'1m','signal_delay_bars':1},
        'portfolio':{'selection':{'long':{'ranks':[1]}},'sizing':{'mode':'target_weight','weighting':'equal','target_gross_exposure':1.,'target_net_exposure':1.}},
        'execution':{'fee':{'model':'fixed_bps','taker_bps':4},'slippage':{'model':'fixed_bps','bps':2},'funding':{'enabled':False}},
        'valuation':{'price':'trade_close'},'risk':{'leverage':2.,'evaluation_interval':'1m','trigger_price':'trade','intrabar_conflict':'worst_case','reentry_policy':'next_scheduled_rebalance'},
        'capital':{'initial_equity':10000.},'performance':{'mode':'chunked','chunk_interval':'30d','max_process_rss_mib':1024,'max_incremental_rss_mib':256,'max_position_state_rows':10000}})
    phases=[]
    def measure(name,fn):
        began=time.perf_counter();value=fn()
        phases.append({'phase':name,'seconds':time.perf_counter()-began,'peak_rss_mb':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,
            'allocated_file_bytes':sum(p.stat().st_size for p in out.rglob('*') if p.is_file())})
        return value
    result=measure('kernel_and_hash',lambda:run_fast_matrix_chunked(schedule,trade,config=config,market_identity='synthetic-a53',workspace_root=out/'workspace'))
    store=MatrixResearchStore(out/'runs')
    manifest=measure('publication_and_report',lambda:store.publish(result,schedule,resolved_config=config.model_dump(mode='json'),market_identity='synthetic-a53'))
    measure('verification',lambda:store.load(manifest.run_id))
    measure('report_rebuild',lambda:rebuild_partitioned_report(store.directory(manifest.run_id),out/'rebuilt',allow_write=True))
    measure('full_logical_export',lambda:export_audit_csv(result.gap_audit,out/'export',max_observations=args.ticks*2,max_disk_bytes=args.export_mb*1024**2,allow_write=True))
    evidence={'synthetic_only':True,'ticks':args.ticks,'symbols':args.symbols,'logical_observations':result.gap_audit.logical_rows,
        'physical_audit_records':result.gap_audit.height,'legacy_estimated_audit_bytes':result.missing_price_summary['audit_bytes'],
        'actual_audit_parquet_bytes':result.gap_audit.byte_size,'total_storage_bytes':result.diagnostics['storage_bytes'],'logical_hash':result.gap_audit.logical_hash,
        'source_result_hash':result.result_hash,'buffer_budget_mb':4,'phase_measurements':phases,'directory':str(out)}
    (out/'evidence.json').write_text(json.dumps(evidence,sort_keys=True,indent=2)+'\n');print(json.dumps(evidence,sort_keys=True))

if __name__=='__main__':main()
