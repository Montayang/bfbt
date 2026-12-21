"""Synthetic native-account evidence for buffered ranks and staggered lots."""
from datetime import timedelta
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import json
import polars as pl
import pytest
from polars.testing import assert_frame_equal
from test_acceptance_18_v2_e2e import START, VERSION, _targets, _rankings
from test_acceptance_51_strategy_research import config, prepared, grant
from bfbt.config.backtest import BacktestConfig
from bfbt.engine.v2 import run_v2_backtest
from bfbt.engine.v2_chunked import run_v2_backtest_chunked
from bfbt.strategy_research.contracts import StrategySpec, AllocationSpec, EntryRule, ExperimentSpec, TimeRange
from bfbt.strategy_research.policy import StrategyPolicy
from bfbt.strategy_research.service import execution_config, freeze, run_plan, strategy_sheet
from bfbt.strategy_research.rules import capabilities

UTC=pl.Datetime('ms','UTC')
SYMS=['BTCUSDT','ETHUSDT','BNBUSDT']

def spec(kind='cohort_rank',side='long',**kw):
    raw=dict(name='synthetic ranks',template=kind,side=side,rebalance='1m',entry=EntryRule(threshold=.34),
             allocation=AllocationSpec(mode='equal_weight',max_positions=4),max_state_symbols=100)
    raw.update(dict(cohort_count=2,cohort_positions=1) if kind=='cohort_rank' else dict(buffer_exit_quantile=.67))
    raw.update(kw)
    return StrategySpec(**raw)

def cfg(s,chunked=False):
    raw=config(chunked).model_dump(mode='python')
    raw['run']['end']=START+timedelta(minutes=12)
    raw['portfolio']['constraints']={}
    raw['portfolio']['sizing']=dict(mode='target_weight',weighting='equal',target_gross_exposure=.6,
        target_net_exposure=.6 if s.side=='long' else -.6 if s.side=='short' else 0.)
    if chunked:raw['performance']['chunk_interval']='2m'
    raw['missing_price']={}
    return BacktestConfig.model_validate(raw)

def bars():
    rows=[dict(open_time=START+timedelta(minutes=i),close_time=START+timedelta(minutes=i+1),
        symbol=s,interval='1m',open=100.,high=100.,low=100.,close=100.,is_complete=True,dataset_version=VERSION)
        for i in range(12) for s in SYMS]
    return pl.DataFrame(rows).with_columns(pl.col('open_time').cast(UTC),pl.col('close_time').cast(UTC)).lazy()

def signals(stop=10,rotate=False):
    return pl.DataFrame([dict(signal_time=START+timedelta(minutes=i),rank_source_time=START+timedelta(minutes=i),
        symbol=s,score=float(3-(j-i%3)%3) if rotate else float(3-j),valid=True,side='LONG')
        for i in range(stop) for j,s in enumerate(SYMS)]).with_columns(pl.col('signal_time').cast(UTC),pl.col('rank_source_time').cast(UTC)).lazy()

def run(s=None,data=None,market=None,c=None,**kwargs):
    s=s or spec()
    return run_v2_backtest(data if data is not None else signals(),_targets(),_rankings(),market if market is not None else bars(),None,None,
        config=c or cfg(s),base_interval='1m',portfolio_version='a52-fixture',bars_dataset_version=VERSION,
        mark_dataset_version=None,funding_dataset_version=None,strategy_policy=StrategyPolicy(s),**kwargs)

def invoke(p, minute, order, held=None):
    held=held or {}
    positions=pl.DataFrame([{'symbol':s,'quantity':q} for s,q in held.items()],schema={'symbol':pl.String,'quantity':pl.Float64})
    frame=pl.DataFrame([dict(symbol=s,score=float(len(order)-i),valid=True) for i,s in enumerate(order)],schema={'symbol':pl.String,'score':pl.Float64,'valid':pl.Boolean})
    return p.decide(opened_at=START+timedelta(minutes=minute),scheduled=frame,positions=positions,
        account=SimpleNamespace(equity=1000.),marks={s:100. for s in set(order)|set(held)},pending_symbols=set(),config=cfg(p.spec))

@pytest.mark.parametrize('fixture',json.loads((Path(__file__).parent/'fixtures/a51_legacy_strategy_identities.json').read_text()))
def test_old_serialization_strategy_and_policy_identities_unchanged(fixture):
    s=StrategySpec.model_validate(fixture['spec']);p=StrategyPolicy(s)
    assert s.model_dump(mode='json')==fixture['spec']
    assert s.identity==fixture['strategy_identity'] and p.identity==fixture['policy_identity']
    assert p.checkpoint()==fixture['checkpoint']

def test_buffer_keeps_actual_incumbent_then_fills_only_vacancies():
    p=StrategyPolicy(spec('buffered_rank',entry=EntryRule(threshold=.25),buffer_exit_quantile=.5,
        allocation=AllocationSpec(mode='equal_weight',max_positions=1)))
    rows=invoke(p,1,['A','B','C','D'],{'B':1.})
    assert rows['symbol'].to_list()==['B']
    rows=invoke(p,2,['A','C','B','D'],{'B':1.})
    assert set(rows['symbol'])=={'A','B'}
    assert rows.filter(pl.col('symbol')=='B').item(0,'side')=='FLAT'

def test_buffer_missing_incumbent_is_retained_without_using_future_ranks():
    p=StrategyPolicy(spec('buffered_rank',allocation=AllocationSpec(mode='equal_weight',max_positions=1)))
    rows=invoke(p,1,['A','C'],{'B':1.})
    assert rows['symbol'].to_list()==['B'] and rows.item(0,'target_weight')==pytest.approx(.1)

def test_cohort_repeated_symbol_adds_and_expires_without_new_signal():
    result=run(data=signals(stop=2))
    trades=result.linked_trades
    assert trades['fill_time'].to_list()==[START+timedelta(minutes=i) for i in [1,2,3,4]]
    assert trades['side'].to_list()==['BUY','BUY','SELL','SELL']
    assert result.checkpoint.position.positions.is_empty()
    assert result.checkpoint.strategy_state['rank_state']['cohorts']==[]
    details=[json.loads(r['reason']) for r in result.strategy_events.filter(pl.col('action')=='cohort_state').to_dicts()]
    assert sum(d['quantity_after']==0 for d in details)==2

def test_cohort_unchanged_symbol_rolls_without_fictitious_roundtrips():
    result=run(data=signals(stop=8))
    assert result.linked_trades['fill_time'].to_list()==[START+timedelta(minutes=i) for i in [1,2,9,10]]
    assert result.linked_trades['side'].to_list()==['BUY','BUY','SELL','SELL']
    assert result.checkpoint.strategy_state['rank_state']['cohorts']==[]

@pytest.mark.parametrize('kind',['buffered_rank','cohort_rank'])
@pytest.mark.parametrize('side',['long','short','long_short'])
def test_native_chunk_and_resumed_economics_equal_continuous(tmp_path,kind,side):
    s=spec(kind,side,cohort_positions=2 if kind=='cohort_rank' else None) if kind=='cohort_rank' else spec(kind,side)
    data=signals(rotate=True)
    continuous=run(s,data=data)
    args=dict(config=cfg(s,True),base_interval='1m',portfolio_version='a52-fixture',bars_dataset_version=VERSION,
        mark_dataset_version=None,funding_dataset_version=None,execution_start=START,execution_end=START+timedelta(minutes=12),output_root=tmp_path/'chunks')
    chunked=run_v2_backtest_chunked(data,_targets(),_rankings(),bars(),None,None,strategy_policy=StrategyPolicy(s),**args)
    resumed=run_v2_backtest_chunked(data,_targets(),_rankings(),bars(),None,None,strategy_policy=StrategyPolicy(s),**args)
    for value in [chunked,resumed]:
        assert_frame_equal(value.result.returns.collect().drop('run_id'),continuous.result.returns.collect().drop('run_id'))
        assert_frame_equal(value.linked_trades.collect().drop('run_id','instruction_id'),continuous.linked_trades.drop('run_id','instruction_id'))
        assert value.checkpoint.strategy_state==continuous.checkpoint.strategy_state
    assert chunked.audit_result_hash==resumed.audit_result_hash

def test_missing_entry_is_skipped_not_recorded_as_a_filled_cohort():
    market=bars().filter(~((pl.col('symbol')=='BTCUSDT')&(pl.col('open_time')==START+timedelta(minutes=1))))
    result=run(data=signals(stop=1),market=market)
    assert result.linked_trades.is_empty()
    assert not result.checkpoint.strategy_state['rank_state']['cohorts']

def test_missing_expiry_waits_for_actual_price_and_clears_lots():
    market=bars().filter(~((pl.col('symbol')=='BTCUSDT')&pl.col('open_time').is_between(START+timedelta(minutes=3),START+timedelta(minutes=4))))
    result=run(data=signals(stop=1),market=market)
    assert result.linked_trades['fill_time'].to_list()==[START+timedelta(minutes=1),START+timedelta(minutes=5)]
    assert not result.checkpoint.strategy_state['rank_state']['cohorts']

def test_unfilled_terminal_expiry_retains_actual_position_and_expired_lot():
    market=bars().filter(~((pl.col('symbol')=='BTCUSDT')&(pl.col('open_time')>=START+timedelta(minutes=3))))
    result=run(data=signals(stop=1),market=market)
    assert result.linked_trades.height==1
    lots=result.checkpoint.strategy_state['rank_state']['cohorts']
    assert len(lots)==1 and lots[0]['lots']['BTCUSDT']>0

def test_native_risk_exit_removes_lots_and_does_not_replay_old_signals():
    s=spec();raw=cfg(s).model_dump(mode='python')
    raw['risk']['symbol_exits']['stop_loss'].update(enabled=True,distance=.01)
    market=bars().with_columns(pl.when((pl.col('symbol')=='BTCUSDT')&(pl.col('open_time')==START+timedelta(minutes=1))).then(90.).otherwise(pl.col('low')).alias('low'))
    result=run(s,data=signals(stop=1),market=market,c=BacktestConfig.model_validate(raw))
    assert result.risk_events.height and result.checkpoint.position.positions.is_empty()
    assert not result.checkpoint.strategy_state['rank_state']['cohorts']

@pytest.mark.parametrize('change',[{'buffer_exit_quantile':.2},{'buffer_exit_quantile':None}])
def test_invalid_buffer_rejected_before_run(change):
    with pytest.raises(ValueError):spec('buffered_rank',**change)

@pytest.mark.parametrize('change',[{'cohort_count':0},{'cohort_count':129},{'cohort_positions':5},{'max_state_symbols':2},{'cohort_count':None}])
def test_invalid_cohort_budgets_rejected_before_run(change):
    with pytest.raises(ValueError):spec(**change)

def test_schema_discovery_and_native_publication_for_both_templates(tmp_path):
    for kind in ['buffered_rank','cohort_rank']:
        ctx,req=prepared(tmp_path/kind)
        raw=req.model_dump(mode='python');raw['strategy']=spec(kind).model_dump(mode='python')
        req=type(req).model_validate(raw)
        plan=freeze(req,ctx,allow_write=True)
        value=run_plan(ctx,plan,grant(json.loads(Path(plan.path).read_text())['plan_hash']),allow_write=True)
        assert Path(value['native_report']).is_file()
        if kind=='cohort_rank':
            trial=Path(value['files']['cohort_ledger.parquet']['path'])
            assert pl.read_parquet(trial).height
            assert trial.with_suffix('.csv').is_file()
    info=capabilities()
    for kind,details in info['template_details'].items():assert StrategySpec.model_validate(details['example']).template==kind

def test_checkpoint_budget_and_identity_are_checked():
    p=StrategyPolicy(spec());state=p.checkpoint()
    state['rank_state']['cohorts']=[dict(born=START.isoformat(),due=(START+timedelta(minutes=1)).isoformat(),lots={'A':1.})]*4
    with pytest.raises(ValueError):p.restore(state)

def test_funding_and_adverse_costs_apply_to_actual_net_position_once():
    s=spec();raw=cfg(s).model_dump(mode='python')
    raw['execution']['fee']=dict(model='fixed_bps',taker_bps=10.)
    raw['execution']['slippage']=dict(model='fixed_bps',bps=20.)
    raw['execution']['funding']['enabled']=True
    funding=pl.DataFrame(dict(funding_time=[START+timedelta(minutes=2)],symbol=['BTCUSDT'],
        funding_rate=[.01],mark_price=[100.],dataset_version=['funding-a52'])).with_columns(pl.col('funding_time').cast(UTC)).lazy()
    result=run_v2_backtest(signals(stop=2),_targets(),_rankings(),bars(),None,funding,
        config=BacktestConfig.model_validate(raw),base_interval='1m',portfolio_version='a52-costs',
        bars_dataset_version=VERSION,mark_dataset_version=None,funding_dataset_version='funding-a52',strategy_policy=StrategyPolicy(s))
    costs=result.result.costs.collect()
    quantity=result.result.positions.collect().filter(pl.col('timestamp')==START+timedelta(minutes=2))['quantity'].sum()
    assert costs['funding_cashflow'].sum()==pytest.approx(-quantity*100*.01/1000.)
    assert costs['fee_cost'].sum()>0 and costs['slippage_cost'].sum()>0
    assert result.linked_trades.filter(pl.col('side')=='BUY')['fill_price'].min()>100
    assert result.linked_trades.filter(pl.col('side')=='SELL')['fill_price'].max()<100

def test_overdue_expiry_pauses_new_cohorts_without_dropping_unfilled_lots():
    market=bars().filter(~((pl.col('symbol')=='BTCUSDT')&pl.col('open_time').is_between(START+timedelta(minutes=3),START+timedelta(minutes=5))))
    result=run(data=signals(stop=8),market=market)
    assert result.strategy_events.filter(pl.col('reason')=='cohort_entry_paused_overdue_exit').height
    assert not result.checkpoint.strategy_state['rank_state']['cohorts']

@pytest.mark.parametrize('kind',['buffered_rank','cohort_rank'])
def test_cancel_then_resume_new_template_preserves_native_economics(tmp_path,kind):
    s=spec(kind);data=signals(rotate=True)
    args=dict(config=cfg(s,True),base_interval='1m',portfolio_version='a52-cancel',bars_dataset_version=VERSION,
        mark_dataset_version=None,funding_dataset_version=None,execution_start=START,execution_end=START+timedelta(minutes=12),output_root=tmp_path/'chunks')
    calls=0
    def cancel():
        nonlocal calls
        calls+=1
        return calls>2
    with pytest.raises(InterruptedError):
        run_v2_backtest_chunked(data,_targets(),_rankings(),bars(),None,None,strategy_policy=StrategyPolicy(s),cancelled=cancel,**args)
    resumed=run_v2_backtest_chunked(data,_targets(),_rankings(),bars(),None,None,strategy_policy=StrategyPolicy(s),**args)
    fresh=run_v2_backtest_chunked(data,_targets(),_rankings(),bars(),None,None,strategy_policy=StrategyPolicy(s),**{**args,'output_root':tmp_path/'fresh'})
    assert resumed.result.diagnostics['resumed_chunks']==2
    assert resumed.result.result_hash==fresh.result.result_hash
    assert resumed.audit_result_hash==fresh.audit_result_hash

def test_new_grid_parameters_validate_all_candidates_and_change_identity():
    ranges=dict(development=TimeRange(start=START,end=START+timedelta(days=1)),validation=TimeRange(start=START+timedelta(days=1),end=START+timedelta(days=2)),holdout=TimeRange(start=START+timedelta(days=2),end=START+timedelta(days=3)))
    e=ExperimentSpec(name='cohort grid',base=spec(),grid={'cohort_count':(2,3),'cohort_positions':(1,2)},**ranges)
    assert len({s.identity for s in e.candidates()})==4
    with pytest.raises(ValueError):ExperimentSpec(name='bad grid',base=spec('buffered_rank'),grid={'buffer_exit_quantile':(.5,.1)},**ranges)

def test_partial_native_risk_exit_cannot_be_renewed_as_a_new_batch():
    s=spec();raw=cfg(s).model_dump(mode='python')
    raw['risk']['symbol_exits']['stop_loss'].update(enabled=True,distance=.01,action='reduce_fraction',reduce_fraction=.5)
    market=bars().with_columns(pl.when((pl.col('symbol')=='BTCUSDT')&(pl.col('open_time')==START+timedelta(minutes=1))).then(90.).otherwise(pl.col('low')).alias('low'))
    result=run(s,data=signals(stop=2),market=market,c=BacktestConfig.model_validate(raw))
    assert result.linked_trades.filter(pl.col('side')=='BUY').height==1
    assert result.strategy_events.filter(pl.col('reason')=='cohort_native_entry_blocked').height
    details=[json.loads(r['reason']) for r in result.strategy_events.filter(pl.col('action')=='cohort_state').to_dicts()]
    assert all(d['cohort_born']!=(START+timedelta(minutes=2)).isoformat() for d in details)
    assert not result.checkpoint.strategy_state['rank_state']['cohorts']

def test_fixed_cohort_quantities_survive_price_changes_until_expiry():
    s=spec()
    market=bars().with_columns(*[(100.+pl.col('open_time').dt.minute().cast(pl.Float64)).alias(k) for k in ['open','high','low','close']])
    result=run(s,data=signals(stop=2),market=market)
    states=[json.loads(r['reason']) for r in result.strategy_events.filter(pl.col('action')=='cohort_state').to_dicts()]
    for born in {(START+timedelta(minutes=i)).isoformat() for i in [1,2]}:
        rows=[r for r in states if r['cohort_born']==born]
        assert rows[0]['quantity_before']==0 and rows[-1]['quantity_after']==0
        for r in rows[:-1]:assert r['quantity_after']==pytest.approx(rows[0]['quantity_after'],rel=2e-15,abs=0)
        assert rows[0]['quantity_after']==pytest.approx(rows[-1]['quantity_before'],rel=2e-15,abs=0)
