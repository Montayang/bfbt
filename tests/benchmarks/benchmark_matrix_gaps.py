"""Offline synthetic bounded-scan capacity evidence; never a market backtest.

Run under an explicitly authorized test task. All generated state is confined to
an exclusively created directory below data/backtest/benchmarks/.
"""
import argparse
from datetime import datetime,timedelta,timezone
from pathlib import Path
import json,resource,tempfile,time

import polars as pl
import pyarrow.parquet as pq

from bfbt.config.backtest import BacktestConfig
from bfbt.engine.fast_matrix.chunked import run_fast_matrix_chunked
from bfbt.engine.fast_matrix.target_schedule import TARGET_SCHEDULE_SCHEMA,build_target_schedule


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--minutes',type=int,default=1440);parser.add_argument('--symbols',type=int,default=600)
    args=parser.parse_args();root=Path(__file__).resolve().parents[2]/'data/backtest/benchmarks';root.mkdir(parents=True,exist_ok=True)
    out=Path(tempfile.mkdtemp(prefix='a48-',dir=root));start=datetime(2026,1,1,tzinfo=timezone.utc);end=start+timedelta(minutes=args.minutes)
    clock=pl.datetime_range(start,end-timedelta(minutes=1),interval='1m',eager=True,time_unit='ms').alias('open_time')
    symbols=pl.DataFrame({'symbol':[f'COIN{i:04d}' for i in range(args.symbols)],'sid':range(args.symbols)})
    path=out/'synthetic.parquet';writer=None;rows=0
    for offset in range(0,args.minutes,60):
        frame=clock.slice(offset,60).to_frame().join(symbols,how='cross').with_columns((pl.col('open_time')+timedelta(minutes=1)).alias('close_time'),pl.lit(100.).alias('open'),pl.lit(100.).alias('close'))
        # One complete global gap and local gaps. No repaired/synthetic fill rows.
        frame=frame.filter(~((pl.col('open_time')>=start+timedelta(minutes=120))&(pl.col('open_time')<start+timedelta(minutes=180))))
        frame=frame.filter(~((pl.col('sid')%11==0)&(pl.col('open_time').dt.minute()==1))).drop('sid')
        table=frame.to_arrow()
        if writer is None:writer=pq.ParquetWriter(path,table.schema)
        writer.write_table(table);rows+=frame.height
    writer.close();del frame,table,symbols,clock
    times=[start+timedelta(minutes=i) for i in range(1,args.minutes-1,240)]+[end-timedelta(minutes=1)]
    targets=[]
    for at in times[:-1]:
        for i in range(10):targets.append(dict(signal_time=at-timedelta(minutes=1),fill_time=at,symbol=f'COIN{i:04d}',target_weight=.05 if i<5 else -.05,source_signal_id='synthetic',factor_version='synthetic',universe_version='synthetic',portfolio_version='synthetic'))
    schedule=build_target_schedule(pl.DataFrame(targets,schema=TARGET_SCHEDULE_SCHEMA),rebalance_times=tuple(times),parent_manifest_sha256='f'*64)
    cfg=BacktestConfig.model_validate(dict(config_version='v2',engine={'backend':'fast_matrix','purpose':'research'},matrix_missing_price={},run={'start':start,'end':end},
        schedule={'factor_interval':'1m','rebalance_interval':'4h','signal_delay_bars':1},portfolio={'selection':{'long':{'ranks':[1]}},'sizing':{'mode':'target_weight','weighting':'equal','target_gross_exposure':.5,'target_net_exposure':0.}},
        execution={'fee':{'model':'fixed_bps','taker_bps':4},'slippage':{'model':'fixed_bps','bps':2},'funding':{'enabled':False}},valuation={'price':'trade_close'},risk={'leverage':2.,'evaluation_interval':'1m','trigger_price':'trade','intrabar_conflict':'worst_case','reentry_policy':'next_scheduled_rebalance'},capital={'initial_equity':10000.},
        performance={'mode':'chunked','chunk_interval':'1h','max_input_rows_per_chunk':60*args.symbols,'max_process_rss_mib':4096}))
    began=time.perf_counter();result=run_fast_matrix_chunked(schedule,pl.scan_parquet(path),config=cfg,market_identity='synthetic-capacity',workspace_root=out/'workspace')
    evidence={'synthetic_only':True,'symbols':args.symbols,'minutes':args.minutes,'input_rows':rows,'file_bytes':path.stat().st_size,'chunks':result.diagnostics['chunk_count'],'hard_rows_per_chunk':60*args.symbols,'peak_process_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,'elapsed_seconds':time.perf_counter()-began,'returns':result.returns.height,'audit_rows':result.gap_audit.height,'result_hash':result.result_hash,'directory':str(out)}
    (out/'evidence.json').write_text(json.dumps(evidence,indent=2,sort_keys=True)+'\n');print(json.dumps(evidence,sort_keys=True))


if __name__=='__main__':main()
