"""A48 local execution gaps, causal accounting and checkpoint equivalence."""
import json
from datetime import timedelta
from pathlib import Path

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from bfbt.config.backtest import BacktestConfig
from bfbt.engine.fast_matrix.kernel import run_fast_matrix, MatrixExecutionError
from bfbt.engine.fast_matrix.chunked import run_fast_matrix_chunked
from bfbt.engine.fast_matrix.target_schedule import build_target_schedule, TARGET_SCHEDULE_SCHEMA
from bfbt.engine.fast_matrix.missing_price import checkpoint_from_json
from test_acceptance_32_fast_matrix_kernel import _config, _bars, START


def config(**updates):
    d=_config().model_dump(mode='json');d['matrix_missing_price']={}
    d['run']['end']=(START+timedelta(minutes=6)).isoformat()
    d['performance'].update(mode='chunked',chunk_interval='2m',max_process_rss_mib=1024)
    d.update(updates)
    return BacktestConfig.model_validate(d)


def bars(gaps=(), prices=None):
    rows=[]
    for i in range(6):
        for symbol in ('A','B'):
            if (i,symbol) in gaps:continue
            p=(prices or {}).get((i,symbol),100.)
            rows.append(dict(open_time=START+timedelta(minutes=i),close_time=START+timedelta(minutes=i+1),symbol=symbol,open=p,close=p))
    return pl.DataFrame(rows,schema={'open_time':pl.Datetime('ms','UTC'),'close_time':pl.Datetime('ms','UTC'),'symbol':pl.String,'open':pl.Float64,'close':pl.Float64})


def schedule(*snapshots):
    rows=[]
    for i,targets in snapshots:
        for s,w in targets.items():
            rows.append(dict(signal_time=START+timedelta(minutes=i-1),fill_time=START+timedelta(minutes=i),symbol=s,target_weight=w,source_signal_id='a48',factor_version='factor',universe_version='universe',portfolio_version='portfolio'))
    frame=pl.DataFrame(rows,schema=TARGET_SCHEDULE_SCHEMA)
    return build_target_schedule(frame,rebalance_times=tuple(START+timedelta(minutes=i) for i,_ in snapshots),parent_manifest_sha256='d'*64)


def run(s, b, c=None, **kwargs):
    return run_fast_matrix(s,b,config=c or config(),market_identity='a48',**kwargs)


def q(result,s):
    return result.checkpoint.quantities[result.checkpoint.symbols.index(s)]


def test_missing_open_skips_only_that_entry_and_does_not_chase_or_redistribute():
    r=run(schedule((1,{'A':.5,'B':-.5})),bars(((1,'A'),)))
    assert q(r,'A')==0 and q(r,'B')==-50
    assert r.rebalance_summary.height==1
    assert r.missing_price_summary['skipped_additions']==1
    assert r.missing_price_summary['skipped_notional']==5000
    assert not r.gap_audit.filter(pl.col('symbol')=='A').filter(pl.col('event')=='target_filled').height


def test_delayed_close_executes_on_first_real_open_at_non_rebalance_with_gap_pnl_and_cost():
    s=schedule((1,{'A':.5}),(2,{}))
    r=run(s,bars(((2,'A'),(3,'A')), {(4,'A'):70.,(5,'A'):70.}))
    assert q(r,'A')==0
    fill=r.rebalance_summary.row(-1,named=True)
    assert fill['fill_time']==START+timedelta(minutes=4)
    assert fill['reference_price']==70.
    assert fill['fee_amount']==pytest.approx(1.4)
    assert r.checkpoint.cash==pytest.approx(10000-1500-5000*.0006-3500*.0006)
    assert r.missing_price_summary['max_stale_seconds']==120
    assert r.missing_price_summary['all_positions_really_closed']


def test_terminal_gap_retains_real_quantity_cost_and_pending_without_extension():
    r=run(schedule((1,{'A':.5}),(3,{})),bars(tuple((i,'A') for i in (3,4,5))))
    assert q(r,'A')==50 and r.checkpoint.average_entry_prices[0]==100
    assert r.returns['timestamp'].max()==START+timedelta(minutes=6)
    assert not r.missing_price_summary['all_positions_really_closed']
    assert r.missing_price_summary['pending_reductions']['A']['absolute_goal']==0
    assert len(r.missing_price_summary['terminal_open_positions'])==1


def test_multiple_targets_merge_strongest_reduction_keep_oldest_and_no_stale_reverse_entry():
    r=run(schedule((0,{'A':.5}),(1,{'A':.25}),(2,{'A':-.5}),(3,{'A':.6})),bars(((1,'A'),(2,'A'),(3,'A'))))
    assert q(r,'A')==0
    assert r.rebalance_summary.height==2
    assert r.rebalance_summary[-1,'signal_time']==START
    assert r.missing_price_summary['executed_delayed_reductions']==1
    assert 'reduction_merged' in r.gap_audit['event'].to_list()
    assert 'pending_retained' in r.gap_audit['event'].to_list()


def test_frozen_position_limits_fresh_risk_no_hidden_leverage():
    r=run(schedule((0,{'A':.8}),(1,{'B':.8})),bars(((1,'A'),(2,'A'))))
    at=r.rebalance_summary.filter(pl.col('fill_time')==START+timedelta(minutes=1))
    assert at['target_notional'].sum()==pytest.approx(2000-8000*.0006,abs=1e-8)
    assert r.gap_audit.filter(pl.col('event')=='addition_limited').height
    assert r.returns[1,'gross_exposure']<1.002
    assert q(r,'A')==0  # Its delayed exit executes at minute 3.


def test_empty_market_blocks_advance_clock_and_preserve_funding_without_fake_bars():
    c=config();d=c.model_dump(mode='json');d['execution']['funding']['enabled']=True;c=BacktestConfig.model_validate(d)
    events=pl.DataFrame({'funding_time':[START+timedelta(minutes=3),START+timedelta(minutes=3,seconds=30)],'symbol':['A','B'],'funding_rate':[.01,.02]})
    gaps=tuple((i,s) for i in (2,3) for s in ('A','B'))
    r=run(schedule((0,{'A':.5,'B':-.5}),(2,{})),bars(gaps),c,funding=events)
    assert r.returns.height==6 and r.checkpoint.processed_bars==8
    assert r.missing_price_summary['executed_delayed_reductions']==2
    # Different symbol/time settlements are independent, not a global missing-rate error.
    assert r.returns['funding_return'].sum()!=0
    assert r.gap_audit.filter(pl.col('event')=='funding_settled').height==2


def test_funding_uses_only_causal_price_and_discloses_unknown_rate():
    c=config();d=c.model_dump(mode='json');d['execution']['funding']['enabled']=True;c=BacktestConfig.model_validate(d)
    b=bars(prices={(1,'A'):1000.})
    # At t=30s the minute-1 price must not be used.
    events=pl.DataFrame({'funding_time':[START+timedelta(seconds=30),START+timedelta(minutes=2,seconds=30)],'symbol':['A','A'],'funding_rate':[.01,None]})
    r=run(schedule((0,{'A':.5})),b,c,funding=events)
    fee=r.gap_audit.filter(pl.col('event')=='funding_settled').row(0,named=True)
    assert fee['price']==100 and fee['amount']==-50
    assert r.missing_price_summary['unconfirmed_funding_events']==1
    assert r.missing_price_summary['research_status']=='completed_with_data_limits'


def test_mark_fallback_preserves_causality_without_granting_fills():
    c=config(valuation={'price':'mark_close'})
    t=bars(((2,'A'),(3,'A')));m=bars(prices={(2,'A'):80.,(3,'A'):75.})
    r=run(schedule((0,{'A':.5}),(2,{})),t,c,mark_bars=m)
    affected=r.gap_audit.filter((pl.col('symbol')=='A')&(pl.col('event')=='affected_valuation'))
    assert affected['price_source'].to_list()==['mark_close','mark_close']
    assert r.rebalance_summary[-1,'fill_time']==START+timedelta(minutes=4)


def test_significant_classification_uses_held_exposure_and_duration_not_coin_count():
    c=config(matrix_missing_price={'significant_unobservable_seconds':60,'significant_stale_equity_fraction':.2})
    r=run(schedule((0,{'A':.5})),bars(tuple((i,'A') for i in (1,2,3,4,5))),c)
    assert r.missing_price_summary['research_status']=='severe_data_impact'
    assert r.missing_price_summary['exposure_is_not_loss_bound']


def test_continuous_chunked_and_serialized_resume_are_exact_including_audit(tmp_path):
    s=schedule((0,{'A':.5,'B':-.5}),(2,{}));b=bars(tuple((i,s) for i in (2,3) for s in ('A','B')))
    full=run(s,b)
    chunk=run_fast_matrix_chunked(s,b.lazy(),config=config(),market_identity='a48')
    assert_frame_equal(full.returns,chunk.returns)
    assert_frame_equal(full.rebalance_summary,chunk.rebalance_summary)
    assert_frame_equal(full.gap_audit,chunk.gap_audit)
    assert full.checkpoint==chunk.checkpoint and full.result_hash==chunk.result_hash
    first=run_fast_matrix_chunked(s,b.lazy(),config=config(),market_identity='a48',workspace_root=tmp_path,stop_after_chunks=2)
    assert not first.diagnostics['complete'] and first.checkpoint.gap_state['pending']
    resumed=run_fast_matrix_chunked(s,b.lazy(),config=config(),market_identity='a48',workspace_root=tmp_path)
    assert resumed.diagnostics['resumed_chunks']==2
    assert resumed.result_hash==full.result_hash
    assert checkpoint_from_json(json.loads(json.dumps(full.checkpoint.__dict__)))==full.checkpoint


def test_tampered_workspace_and_policy_conflict_fail(tmp_path):
    s=schedule((0,{'A':.5}));b=bars()
    run_fast_matrix_chunked(s,b.lazy(),config=config(),market_identity='a48',workspace_root=tmp_path,stop_after_chunks=1)
    file=next(tmp_path.glob('*/part-*/checkpoint.json'));file.write_text('{}')
    with pytest.raises(ValueError,match='TAMPERED'):
        run_fast_matrix_chunked(s,b.lazy(),config=config(),market_identity='a48',workspace_root=tmp_path)
    cp=run(s,b).checkpoint
    with pytest.raises(MatrixExecutionError,match='identity|version'):
        run(s,b,config(matrix_missing_price={'funding_rate_missing':'error'}),checkpoint=cp)
    d=config().model_dump(mode='json');d.pop('matrix_missing_price')
    with pytest.raises(MatrixExecutionError,match='original policy'):
        run(s,b,BacktestConfig.model_validate(d),checkpoint=cp)


@pytest.mark.parametrize('bad',[0.,-1.,float('nan'),None])
def test_bad_prices_are_structural_failures(bad):
    b=bars().with_columns(pl.when((pl.col('symbol')=='A')&(pl.col('open_time')==START)).then(pl.lit(bad)).otherwise(pl.col('open')).alias('open'))
    with pytest.raises(MatrixExecutionError,match='invalid|null'):
        run(schedule((0,{'A':.5})),b)


def test_duplicate_keys_still_fail_and_row_gates_run_before_collect():
    b=bars()
    with pytest.raises(MatrixExecutionError,match='duplicate'):
        run(schedule((0,{'A':.5})),pl.concat([b,b.head(1)]))
    with pytest.raises(MatrixExecutionError,match='hard limit'):
        run(schedule((0,{'A':.5})),b.lazy(),max_market_rows=2)
    with pytest.raises(MatrixExecutionError,match='output row budget'):
        run(schedule((0,{'A':.5})),b,config(matrix_missing_price={'max_output_rows':2}))
    with pytest.raises(MatrixExecutionError,match='audit row budget'):
        run(schedule((0,{'A':.5}),(1,{})),b,config(matrix_missing_price={'max_audit_rows':1}))


def test_no_gap_economic_values_match_legacy_and_old_omission_identity():
    c=config();d=c.model_dump(mode='json');d.pop('matrix_missing_price');old=BacktestConfig.model_validate(d)
    s=schedule((1,{'A':.5,'B':-.5}),(3,{'A':-.5,'B':.5}));b=bars()
    strict=run(s,b,old);new=run(s,b,c)
    assert 'matrix_missing_price' not in old.model_dump(mode='json')
    assert strict.run_id!=new.run_id
    assert_frame_equal(strict.returns.drop('run_id'),new.returns.drop('run_id'),abs_tol=1e-12)
    keys=['fill_time','symbol','reference_price']
    values=['delta_notional','fee_amount','slippage_amount']
    normalized=lambda r:r.rebalance_summary.group_by(keys).agg([pl.col(c).sum() for c in values]).sort(['fill_time','symbol'])
    assert_frame_equal(normalized(strict),normalized(new),abs_tol=1e-12)
    assert new.checkpoint.cash==pytest.approx(strict.checkpoint.cash,abs=1e-9)


def test_published_audit_checkpoint_and_qualified_report_are_immutable(tmp_path):
    from bfbt.artifacts.matrix import MatrixResearchStore
    s=schedule((0,{'A':.5}),(3,{}));r=run(s,bars(tuple((i,'A') for i in (3,4,5))))
    store=MatrixResearchStore(tmp_path);m=store.publish(r,s,resolved_config=config().model_dump(mode='json'),market_identity='a48')
    assert 'missing_price_audit' in m.tables and 'checkpoint' in m.files
    assert store.load(r.run_id)==m
    report=(tmp_path/r.run_id/'report.zh-CN.html').read_text()
    assert '期末未平仓' in report and 'delayed_reductions' not in report
    assert 'Completed' not in str(r.missing_price_summary['all_positions_really_closed'])


def test_portfolio_preflight_allows_missing_keys_only_under_new_policy(tmp_path):
    from test_acceptance_47_multifactor import _draft
    from bfbt.application.multifactor_portfolio import PortfolioChoice,draft_portfolio
    from bfbt.research.multifactor.panel import MultifactorError
    choice,draft=_draft(tmp_path)
    market=Path(draft['market_files']['trade']['path']);frame=pl.read_parquet(market)
    target_time=frame['open_time'].min()
    # Remove every bar: the account clock must still be defined by the frozen period.
    frame.clear().write_parquet(market)
    files={'trade':str(market)}
    with pytest.raises(MultifactorError,match='COVERAGE'):
        draft_portfolio(Path(draft['source_study']),choice,files,market_snapshot_sha256=draft['market_snapshot_sha256'])
    d=choice.model_dump(mode='json');d['execution']['matrix_missing_price']={}
    revised=PortfolioChoice.model_validate(d)
    new=draft_portfolio(Path(draft['source_study']),revised,files,market_snapshot_sha256=draft['market_snapshot_sha256'])
    assert new['target_preview']['missing_execution_keys']>0


def test_explicit_funding_obligations_record_missing_rate_per_symbol_and_resume(tmp_path):
    d=config().model_dump(mode='json');d['execution']['funding']['enabled']=True
    d['matrix_missing_price']['funding_event_schedule']='explicit_obligations'
    c=BacktestConfig.model_validate(d)
    event=START+timedelta(minutes=3)
    funding=pl.DataFrame({'funding_time':[event],'symbol':['B'],'funding_rate':[.01]})
    owed=pl.DataFrame({'funding_time':[event,event],'symbol':['A','B']})
    s=schedule((0,{'A':.5,'B':-.5}));b=bars()
    full=run(s,b,c,funding=funding,funding_schedule=owed)
    assert full.missing_price_summary['unconfirmed_funding_events']==1
    assert full.gap_audit.filter(pl.col('event')=='funding_settled')['symbol'].to_list()==['B']
    assert full.gap_audit.filter(pl.col('event')=='funding_unconfirmed')['symbol'].to_list()==['A']
    chunk=run_fast_matrix_chunked(s,b.lazy(),config=c,market_identity='a48',funding=funding.lazy(),funding_schedule=owed.lazy(),workspace_root=tmp_path)
    assert chunk.result_hash==full.result_hash
    with pytest.raises(MatrixExecutionError,match='obligations are required'):
        run(s,b,c,funding=funding)


def test_unconfirmed_funding_can_be_frozen_as_a_hard_error():
    d=config().model_dump(mode='json');d['execution']['funding']['enabled']=True
    d['matrix_missing_price']['funding_rate_missing']='error';c=BacktestConfig.model_validate(d)
    f=pl.DataFrame({'funding_time':[START+timedelta(minutes=1)],'symbol':['A'],'funding_rate':[None]},schema_overrides={'funding_rate':pl.Float64})
    with pytest.raises(MatrixExecutionError,match='unconfirmed funding'):
        run(schedule((0,{'A':.5})),bars(),c,funding=f)


def test_direct_checkpoint_account_identity_and_future_valuation_fail():
    from dataclasses import replace
    s=schedule((0,{'A':.5}));b=bars()
    first=run(s,b,window_end=START+timedelta(minutes=2),finalize=False)
    # Clip the continuation without changing its full schedule identity or axis.
    from bfbt.engine.fast_matrix.target_schedule import TargetSchedule
    clipped=TargetSchedule(s.frame.clear(),(),s.schedule_id,s.parent_manifest_sha256,s.symbol_axis)
    with pytest.raises(MatrixExecutionError,match='identity is broken'):
        run(clipped,b,checkpoint=replace(first.checkpoint,cash=first.checkpoint.cash+1),window_start=START+timedelta(minutes=2))
    data=json.loads(json.dumps(first.checkpoint.__dict__))
    data['gap_state']['prices']['A']['time']=(START+timedelta(minutes=4)).isoformat()
    with pytest.raises(MatrixExecutionError,match='future'):
        run(clipped,b,checkpoint=checkpoint_from_json(data),window_start=START+timedelta(minutes=2))


def test_serial_multi_candidate_gap_batch_shares_one_output_budget():
    from bfbt.engine.fast_matrix.batch import run_fast_matrix_batch
    s=schedule((0,{'A':.5}),(2,{}));b=bars(((2,'A'),))
    batch=run_fast_matrix_batch({'one':s,'two':s},b,config=config(),market_identity='batch')
    for name,result in batch.candidates.items():
        standalone=run_fast_matrix(s,b,config=config(),market_identity=f'batch:{name}')
        assert result.result_hash==standalone.result_hash
    with pytest.raises(MatrixExecutionError,match='whole batch output'):
        run_fast_matrix_batch({'one':s,'two':s},b,config=config(matrix_missing_price={'max_output_rows':6}),market_identity='batch')


def test_null_target_and_null_market_clock_are_not_silently_dropped():
    from bfbt.engine.fast_matrix.target_schedule import TargetScheduleError
    s=schedule((0,{'A':.5}))
    with pytest.raises(TargetScheduleError,match='null'):
        build_target_schedule(s.frame.with_columns(pl.lit(None,dtype=pl.Float64).alias('target_weight')),rebalance_times=s.rebalance_times,parent_manifest_sha256='e'*64)
    b=bars().with_columns(pl.when(pl.col('symbol')=='A').then(pl.lit(None,dtype=pl.Datetime('ms','UTC'))).otherwise(pl.col('open_time')).alias('open_time'))
    with pytest.raises(MatrixExecutionError,match='null keys'):
        run(s,b)


def test_event_promotion_removes_matrix_policy_and_requires_own_event_choice():
    from bfbt.application.matrix import prepare_event_promotion
    event=prepare_event_promotion('fm-'+'1'*24,config()).event_config
    assert event.matrix_missing_price is None and event.missing_price is None
    assert event.engine.source_matrix_run_id=='fm-'+'1'*24
    assert 'matrix_missing_price' not in event.model_dump(mode='json')


def test_real_close_timestamp_before_clock_edge_is_not_a_missing_bar():
    b=bars().with_columns((pl.col('close_time')-timedelta(milliseconds=1)).alias('close_time'))
    r=run(schedule((0,{'A':.5}),(5,{})),b)
    assert r.missing_price_summary['affected_holding_observations']==0
    assert r.missing_price_summary['research_status']=='completed'


def test_planned_preparation_memory_gate_precedes_materialization(monkeypatch):
    import bfbt.engine.fast_matrix.missing_price as native
    monkeypatch.setattr(native,'_rss',lambda:1024.)
    with pytest.raises(MatrixExecutionError,match='planned preparation memory'):
        run(schedule((0,{'A':.5})),bars())


def test_explicit_end_cannot_be_extended_and_partial_publication_is_denied(tmp_path):
    from bfbt.artifacts.matrix import MatrixResearchStore,MatrixArtifactError
    s=schedule((0,{'A':.5}));b=bars()
    with pytest.raises(MatrixExecutionError,match='bounds'):
        run(s,b,window_end=START+timedelta(minutes=7))
    partial=run(s,b,window_end=START+timedelta(minutes=2),finalize=False)
    with pytest.raises(MatrixArtifactError,match='incomplete'):
        MatrixResearchStore(tmp_path).publish(partial,s,resolved_config=config().model_dump(mode='json'),market_identity='a48')


def test_reviewed_gap_policy_expands_only_the_already_frozen_tail(tmp_path):
    from test_acceptance_47_multifactor import _draft
    from bfbt.application.multifactor_portfolio import PortfolioChoice,draft_portfolio,freeze_portfolio,run_reviewed_matrix
    choice,draft=_draft(tmp_path)
    market=Path(draft['market_files']['trade']['path'])
    pl.read_parquet(market).clear().write_parquet(market)
    d=choice.model_dump(mode='json');d['execution']['matrix_missing_price']={};choice=PortfolioChoice.model_validate(d)
    draft=draft_portfolio(Path(draft['source_study']),choice,{'trade':str(market)},market_snapshot_sha256=draft['market_snapshot_sha256'])
    frozen=freeze_portfolio(draft,choice,tmp_path/'reviews',reviewer='fixture',rationale='approved local gaps',reviewed_at=START,allow_write=True)
    manifest=run_reviewed_matrix(frozen,tmp_path/'matrix',allow_research=True,allow_write=True)
    output=tmp_path/'matrix'/manifest.run_id
    resolved=json.loads((output/'resolved_config.json').read_text())
    assert resolved['run']['end']==draft['preflight']['execution_end'].replace('+00:00','Z')
    summary=json.loads((output/'missing_price.json').read_text())
    assert summary['technical_status']=='succeeded' and summary['skipped_additions']>0
    assert (output/'checkpoint.json').is_file()


@pytest.mark.parametrize('with_marks_and_funding',[False,True])
def test_no_gap_drifting_account_matches_legacy_including_averages_and_costs(with_marks_and_funding):
    from test_acceptance_32_fast_matrix_kernel import _targets
    trade=_bars();old=_config();d=old.model_dump(mode='json');kwargs={}
    if with_marks_and_funding:
        d['valuation']['price']='mark_close';d['execution']['funding']['enabled']=True
        kwargs['mark_bars']=trade.with_columns((pl.col('close')*.999).alias('close'))
        kwargs['funding']=pl.DataFrame({'funding_time':[START+timedelta(minutes=2)]*2,
            'symbol':['BTCUSDT','ETHUSDT'],'funding_rate':[.001,.0007],'mark_price':[102.,48.]})
    old=BacktestConfig.model_validate(d);d['matrix_missing_price']={};new=BacktestConfig.model_validate(d)
    s=build_target_schedule(_targets(),rebalance_times=(START+timedelta(minutes=1),START+timedelta(minutes=3)),parent_manifest_sha256='b'*64)
    a=run_fast_matrix(s,trade,config=old,market_identity='drift',**kwargs)
    b=run_fast_matrix(s,trade,config=new,market_identity='drift',**kwargs)
    assert_frame_equal(a.returns.drop('run_id'),b.returns.drop('run_id'),abs_tol=1e-10,rel_tol=1e-10)
    assert b.checkpoint.cash==pytest.approx(a.checkpoint.cash,abs=1e-9)
    assert b.checkpoint.quantities==pytest.approx(a.checkpoint.quantities,abs=1e-10)
    assert b.checkpoint.average_entry_prices==pytest.approx(a.checkpoint.average_entry_prices,abs=1e-10)
