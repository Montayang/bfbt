"""Bounded offline Matrix views: sampled curves and complete paged physical audit."""
from __future__ import annotations
from pathlib import Path

from bfbt.reports.matrix_workbench import VERSION

def metrics_for_disk(result,schedule,config):
    n=0;net=gross=1.;funding=turnover=gross_exposure=net_exposure=0.;maximum_gross=0.;drawdown=0.;start=end=None
    for row in result.returns.iter_rows():
        n+=1;start=start or row['timestamp'];end=row['timestamp']
        net*=1+row['net_return'];gross*=1+row['gross_price_return']
        funding+=row['funding_return']*row['equity']/(1+row['net_return'])
        turnover+=row['turnover'];gross_exposure+=row['gross_exposure'];net_exposure+=row['net_exposure']
        maximum_gross=max(maximum_gross,row['gross_exposure']);drawdown=min(drawdown,row['drawdown'])
    fees=slippage=0.
    for row in result.rebalance_summary.iter_rows():fees+=row['fee_amount'];slippage+=row['slippage_amount']
    frame=schedule.frame;rebalances=len(schedule.rebalance_times)
    return {'report_version':VERSION,'run_id':result.run_id,'start':str(start),'end':str(end),'initial_equity':config['capital']['initial_equity'],
        'terminal_equity':result.checkpoint.previous_equity,'total_return':net-1,'gross_price_return':gross-1,'max_drawdown':drawdown,
        'fee_amount':fees,'slippage_amount':slippage,'funding_amount':funding,'cumulative_turnover':turnover,
        'average_turnover':turnover/n if n else 0.,'average_gross_exposure':gross_exposure/n if n else 0.,
        'maximum_gross_exposure':maximum_gross,'average_net_exposure':net_exposure/n if n else 0.,'rows':n,'valuation_rows':n,
        'adjustment_rows':result.rebalance_summary.height,'target_rows':frame.height,'rebalance_count':rebalances,
        'symbols':frame['symbol'].n_unique(),'average_long_count':float((frame['target_weight']>0).sum())/max(1,rebalances),
        'average_short_count':float((frame['target_weight']<0).sum())/max(1,rebalances),'missing_price':dict(result.missing_price_summary)}


def write_disk_report(result, schedule, config, root, *, context=None, charge=lambda path: None, cached_metrics=None):
    from bfbt.reports.matrix_workbench import build_matrix_report
    from bfbt.reports.locales import write_html_variants
    metrics = dict(cached_metrics) if cached_metrics is not None else metrics_for_disk(result, schedule, config)
    identities = {} if schedule is None else {"target_schedule_id": schedule.schedule_id,
                                              "target_parent_sha256": schedule.parent_manifest_sha256}
    metrics, document = build_matrix_report(
        returns=result.returns, rebalances=result.rebalance_summary, metrics=metrics, config=config,
        context=context, identities=identities, summary=result.missing_price_summary,
        gap_audit=result.gap_audit, checkpoint=result.checkpoint, root=Path(root), charge=charge,
        warnings=result.warnings,
    )
    for path in set(write_html_variants(Path(root) / "report.html", document).values()):
        charge(path)
    return metrics
