"""Synthetic streaming residual/report capacity check; no model fit or backtest."""
import argparse,json,resource,tempfile,time
from datetime import datetime,timedelta,timezone
from pathlib import Path

import polars as pl
import pyarrow.parquet as pq

from bfbt.reports.multifactor import write_multifactor_reports
from bfbt.research.multifactor.evaluation import summarize_lazy


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--rows',type=int,default=50000);args=parser.parse_args()
    base=Path(__file__).resolve().parents[2]/'data/backtest/benchmarks';base.mkdir(parents=True,exist_ok=True)
    root=Path(tempfile.mkdtemp(prefix='a49-',dir=base));fold=root/'fold-0000';fold.mkdir();start=datetime(2026,1,1,tzinfo=timezone.utc)
    labels=[];predictions=[];metrics=[]
    for offset in range(0,args.rows,500):
        n=min(500,args.rows-offset);t=start+timedelta(days=offset//500);ys=[(i-250)/500 for i in range(n)]
        for i,y in enumerate(ys):labels.append(dict(decision_time=t,symbol=f'C{i}',label=y,label_valid=True))
        for method in ('equal_weight','ols','ridge'):
            p=[(.8*y+.01 if method=='ols' else .7*y+.005 if method=='ridge' else i/n) for i,y in enumerate(ys)]
            for i,(x,y) in enumerate(zip(p,ys)):predictions.append(dict(fold=0,phase='dev',set='base',method=method,decision_time=t,symbol=f'C{i}',prediction=x,status='predicted',reason=None))
            numeric=method!='equal_weight'
            metrics.append(dict(fold=0,phase='dev',set='base',method=method,decision_time=t,eligible=n,features_valid=n,predicted=n,evaluated=n,reason=None,spread_reason=None,ic=1.,rank_ic=1.,spread=.4,tie_fraction=0.,sse=sum((x-y)**2 for x,y in zip(p,ys)) if numeric else None,sae=sum(abs(x-y) for x,y in zip(p,ys)) if numeric else None,sum_y=sum(ys) if numeric else None,sum_y2=sum(y*y for y in ys) if numeric else None,reference_sse=sum(y*y for y in ys) if numeric else None))
    pl.DataFrame(labels).write_parquet(fold/'evaluation_labels.parquet');pl.DataFrame(predictions).write_parquet(fold/'predictions.parquet')
    metric=pl.DataFrame(metrics,infer_schema_length=None);metric.write_parquet(fold/'metrics_by_time.parquet')
    for filename,keys in [('metrics_summary',['set','method']),('metrics_by_phase',['phase','set','method']),('metrics_by_fold',['fold','phase','set','method'])]:summarize_lazy(metric.lazy(),keys).write_parquet(root/f'{filename}.parquet')
    del predictions,labels,metrics,metric
    (root/'resolved_config.json').write_text(json.dumps(dict(horizon='30d',train_length='180d',test_length='100d',step='100d')))
    summary=dict(status='succeeded',run_id='synthetic-a49',metrics=[])
    began=time.perf_counter();write_multifactor_reports(root,summary,[dict(fold=0,phase='dev',status='succeeded')])
    evidence={'synthetic_only':True,'labels':args.rows,'prediction_rows':args.rows*3,'diagnostic_batch_rows':4096,'max_scatter_per_model':256,'peak_process_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,'render_elapsed_seconds':time.perf_counter()-began,'html_bytes':(root/'report.zh-CN.html').stat().st_size,'directory':str(root)}
    (root/'evidence.json').write_text(json.dumps(evidence,sort_keys=True,indent=2)+'\n');print(json.dumps(evidence,sort_keys=True))


if __name__=='__main__':main()
