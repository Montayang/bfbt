"""Bounded Matrix local-gap accounting. Prices never grant execution permission.

Old schedules/configs use the unchanged A41 kernel. This policy's state is sparse,
JSON serializable and resumable at base-clock boundaries, including empty blocks.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from math import isfinite
from time import perf_counter
import json

import polars as pl

from bfbt.config.durations import duration_seconds
from bfbt.data.hashing import content_sha256
from bfbt.engine.costs import fee_rate, slippage_rate
from bfbt.engine.fast_matrix.capabilities import plan_backend
from bfbt.engine.fast_matrix.kernel import (
    EPSILON, UTC_MS, RETURN_SCHEMA, REBALANCE_SCHEMA, MatrixExecutionError,
    _frame, _identity, _gap_environment, _validate_bars,
)
from bfbt.engine.fast_matrix.result import GapMatrixCheckpoint, MatrixResult

AUDIT_SCHEMA = {
    'cursor': pl.Int64, 'timestamp': UTC_MS, 'symbol': pl.String,
    'event': pl.String, 'signal_time': UTC_MS, 'due_time': UTC_MS,
    'quantity': pl.Float64, 'amount': pl.Float64, 'price': pl.Float64,
    'price_time': UTC_MS, 'price_source': pl.String, 'stale_seconds': pl.Float64,
    'detail': pl.String,
}


def bounded_collect(frame, limit, label):
    """Gate before materializing/sorting, also for mark and funding inputs."""
    if frame is None:
        return None
    if isinstance(frame, pl.LazyFrame):
        count = frame.select(pl.len()).collect(engine='streaming').item()
        if count > limit:
            raise MatrixExecutionError(f'{label} rows {count} exceed hard limit {limit}')
        return frame.limit(limit+1).collect(engine='streaming')
    if frame.height > limit:
        raise MatrixExecutionError(f'{label} rows {frame.height} exceed hard limit {limit}')
    return frame


def _iso(t):
    return t.isoformat() if isinstance(t, datetime) else t


def _time(t):
    return datetime.fromisoformat(t) if isinstance(t, str) else t


def _rss():
    from bfbt.research.multifactor.rolling import rss_mb
    return rss_mb()


def result_digest(run_id, returns, rebalances, checkpoint, audit):
    # Bounded part hashes avoid a full Python copy of long output tables.
    from bfbt.engine.fast_matrix.chunked import _frame_digest
    return content_sha256({'run_id': run_id, 'returns': _frame_digest(returns),
        'rebalances': _frame_digest(rebalances), 'checkpoint': checkpoint.__dict__,
        'gap_audit': _frame_digest(audit)})


def run_matrix_with_gaps(schedule, trade_bars, *, config, market_identity,
                         mark_bars=None, funding=None, checkpoint=None, finalize=True,
                         max_market_rows=None, window_start=None, window_end=None, funding_schedule=None, _storage=None):
    started = perf_counter()
    policy = config.matrix_missing_price
    if policy.audit_storage is not None and _storage is None:raise MatrixExecutionError("disk-backed audit requires the public Matrix runner and its verified workspace")
    decision = plan_backend(config)
    if decision.selected_backend != 'fast_matrix':
        raise MatrixExecutionError('versioned Matrix policy requires Fast Matrix')
    run_id, digest = _identity(config, schedule, market_identity)
    start, end = window_start or config.run.start, window_end or config.run.end
    step = timedelta(seconds=duration_seconds(config.risk.evaluation_interval))
    origin = config.run.start
    if (start is None or end is None or start >= end or (end-start) % step
            or (start-origin) % step or start < origin or end > config.run.end):
        raise MatrixExecutionError('Matrix clock must have explicit, aligned non-empty bounds')
    ticks = int((end-start)/step)
    if _storage is None and ticks > policy.max_output_rows:
        raise MatrixExecutionError('Matrix output row budget exceeded before scan')
    initial_rss = _rss()
    limit = max_market_rows or config.performance.max_input_rows_per_chunk
    hard_mib=config.performance.max_process_rss_mib
    available_mib=min(4096.,float(config.performance.max_incremental_rss_mib),
                      max(0.,hard_mib-initial_rss-128.) if hard_mib else 4096.)
    prepared_bytes=0
    def reserve_preparation(count,bytes_per_row):
        nonlocal prepared_bytes
        prepared_bytes+=count*bytes_per_row
        if prepared_bytes>available_mib*1024**2:
            raise MatrixExecutionError('Matrix planned preparation memory budget exceeded; reduce the working time block')
    def bars(frame, name):
        if frame is None:
            return pl.DataFrame(schema={'open_time': UTC_MS, 'close_time': UTC_MS,
                                       'symbol': pl.String, 'open': pl.Float64, 'close': pl.Float64})
        lazy = frame.lazy() if isinstance(frame, pl.DataFrame) else frame
        required = {'open_time','close_time','symbol','open','close'}
        if not required <= set(lazy.collect_schema().names()):
            raise MatrixExecutionError(f'{name} missing columns')
        if lazy.select((pl.col('open_time').is_null() | pl.col('symbol').is_null()).any()).collect(engine='streaming').item():
            raise MatrixExecutionError(f'{name} contains null keys')
        selected=lazy.filter((pl.col('open_time') >= start) & (pl.col('open_time') < end)).select(sorted(required))
        reserve_preparation(selected.select(pl.len()).collect(engine='streaming').item(),1200)
        part = bounded_collect(selected, limit, name)
        part = _validate_bars(part, name)
        if part.filter(pl.any_horizontal(pl.col('open').is_null(), pl.col('close').is_null(), pl.col('symbol').is_null(),
                                         pl.col('close_time').is_null(), pl.col('open_time').is_null())).height:
            raise MatrixExecutionError(f'{name} contains null prices/keys')
        for row in part.select('open_time','close_time').unique().iter_rows(named=True):
            if ((row['open_time']-origin) % step or row['close_time'] <= row['open_time']
                    or row['close_time'] > row['open_time']+step):
                raise MatrixExecutionError(f'{name} clock is invalid')
        return part
    trade, mark = bars(trade_bars, 'trade bars'), bars(mark_bars, 'mark bars')
    if config.valuation.price == 'mark_close' and mark_bars is None:
        raise MatrixExecutionError('mark_close requires mark input (local gaps are allowed)')
    if checkpoint is not None:
        if not isinstance(checkpoint, GapMatrixCheckpoint) or checkpoint.identity_sha256 != digest:
            raise MatrixExecutionError('checkpoint identity/version does not match Matrix gap policy')
        old = json.loads(json.dumps(checkpoint.gap_state))
        if old.get('version') != policy.policy_version or _time(old['next_open']) != start:
            raise MatrixExecutionError('checkpoint clock/version conflict')
        state = old['holdings']; prices = old['prices']; pending = old['pending']
        stats = old['stats']; known = set(old['known_symbols']); audit_cursor = old['audit_cursor']
        cash, prev, peak = checkpoint.cash, checkpoint.previous_equity, checkpoint.peak_equity
        sequence, processed = checkpoint.sequence, checkpoint.processed_bars
        if any(not isfinite(v) for v in (cash, prev, peak)) or prev<=0 or peak<prev:
            raise MatrixExecutionError('checkpoint account invariants are invalid')
        if any(not isfinite(p['price']) or p['price']<=0 or _time(p['time'])>start for p in prices.values()):
            raise MatrixExecutionError('checkpoint valuation is invalid or from the future')
        if any(s not in prices or not isfinite(h['q']) or not isfinite(h['avg']) or h['avg']<=0 for s,h in state.items()):
            raise MatrixExecutionError('checkpoint holdings are invalid')
        observed = cash+sum(h['q']*(prices[s]['price']-h['avg']) for s,h in state.items())
        if abs(observed-prev)>1e-9*max(1.,abs(prev)):
            raise MatrixExecutionError('checkpoint cash/position/equity identity is broken')
    else:
        state, prices, pending = {}, {}, {}
        stats = {'skipped_additions':0, 'skipped_notional':0., 'delayed_reductions':0,
                 'executed_delayed_reductions':0, 'delayed_fees':0., 'max_stale_seconds':0.,
                 'holding_observations':0, 'affected_holding_observations':0,
                 'max_affected_equity_fraction':0., 'unconfirmed_funding_events':0,
                 'unconfirmed_funding_notional':0., 'severe_data_impact':False,
                 'output_rows':0, 'rebalance_rows':0, 'audit_rows':0, 'audit_bytes':0}
        known, audit_cursor = set(), 0
        cash = prev = peak = config.capital.initial_equity
        sequence = processed = 0
    known.update(schedule.symbol_axis or (str(s) for s in schedule.frame['symbol'].unique().to_list()))
    known.update(state)
    if len(known) > config.performance.max_position_state_rows:
        raise MatrixExecutionError('Matrix symbol-state row budget exceeded')
    snapshots = {t[0,'fill_time']: {str(r['symbol']):(r['signal_time'],float(r['target_weight']))
                 for r in t.iter_rows(named=True)}
                 for t in schedule.frame.partition_by('fill_time',maintain_order=True)}
    rebalance_times = set(schedule.rebalance_times)
    if any(t < start or t >= end for t in rebalance_times):
        raise MatrixExecutionError('schedule lies outside explicit Matrix execution window')
    groups = lambda frame: {g[0,'open_time']: {str(r['symbol']):r for r in g.iter_rows(named=True)}
                            for g in frame.partition_by('open_time',maintain_order=True)}
    trades, marks = groups(trade), groups(mark)
    events = {}
    if config.execution.funding.enabled:
        if funding is None:
            raise MatrixExecutionError('funding event stream required; missing events cannot be inferred')
        f = funding.lazy() if isinstance(funding,pl.DataFrame) else funding
        if not {'funding_time','symbol','funding_rate'} <= set(f.collect_schema().names()):
            raise MatrixExecutionError('funding missing columns')
        if f.select((pl.col('funding_time').is_null() | pl.col('symbol').is_null()).any()).collect(engine='streaming').item():
            raise MatrixExecutionError('funding null key')
        f = f.filter((pl.col('funding_time') >= start) & (pl.col('funding_time') <= end)).select(['funding_time','symbol','funding_rate']+(['mark_price'] if 'mark_price' in f.collect_schema().names() else []))
        reserve_preparation(f.select(pl.len()).collect(engine='streaming').item(),800)
        f = bounded_collect(f,limit,'funding').with_columns(pl.col('funding_time').cast(UTC_MS),pl.col('symbol').cast(pl.String))
        if f.group_by(['funding_time','symbol']).len().filter(pl.col('len') > 1).height:
            raise MatrixExecutionError('funding duplicate symbol/time')
        if policy.funding_event_schedule=='explicit_obligations':
            if funding_schedule is None:
                raise MatrixExecutionError('explicit symbol/time funding obligations are required')
            obligations=funding_schedule.lazy() if isinstance(funding_schedule,pl.DataFrame) else funding_schedule
            if not {'funding_time','symbol'}<=set(obligations.collect_schema().names()):
                raise MatrixExecutionError('funding obligations missing columns')
            obligations=bounded_collect(obligations.filter((pl.col('funding_time')>=start)&(pl.col('funding_time')<=end)),limit,'funding obligations').select(pl.col('funding_time').cast(UTC_MS),pl.col('symbol').cast(pl.String))
            if obligations.null_count().sum_horizontal().item() or obligations.group_by(['funding_time','symbol']).len().filter(pl.col('len')>1).height:
                raise MatrixExecutionError('funding obligations have null/duplicate keys')
            missing=obligations.join(f.select('funding_time','symbol'),on=['funding_time','symbol'],how='anti')
            if missing.height:
                missing=missing.with_columns(pl.lit(None,dtype=pl.Float64).alias('funding_rate'))
                f=pl.concat([f,missing],how='diagonal_relaxed')
        elif funding_schedule is not None:
            raise MatrixExecutionError('funding obligations require explicit_obligations policy')
        for r in f.sort(['funding_time','symbol']).iter_rows(named=True):
            if r['symbol'] is None or r['funding_time'] is None:
                raise MatrixExecutionError('funding null key')
            rate, price = r['funding_rate'], r.get('mark_price')
            if rate is not None and not isfinite(rate) or price is not None and (not isfinite(price) or price <= 0):
                raise MatrixExecutionError('funding invalid rate/price')
            if checkpoint is not None and r['funding_time'] <= start:
                continue
            events.setdefault(r['funding_time'],[]).append(r)
    event_times = sorted(events); event_index = 0
    costs = fee_rate(config.execution.fee)+slippage_rate(config.execution.slippage)
    fee, slip = fee_rate(config.execution.fee), slippage_rate(config.execution.slippage)
    audits, returns, fills = [], [], []

    def emit(t,s,event,**values):
        nonlocal audit_cursor
        if _storage is None and stats['audit_rows'] >= policy.max_audit_rows:
            raise MatrixExecutionError('Matrix audit row budget exceeded')
        estimated=len(json.dumps(values,default=str,ensure_ascii=False).encode())+len(event)+len(s or '')+256
        if _storage is None and stats['audit_bytes']+estimated>policy.max_audit_mb*1024**2:
            raise MatrixExecutionError('Matrix audit byte budget exceeded')
        stats['audit_bytes']+=estimated
        audit_cursor += 1; stats['audit_rows'] += 1
        row=dict(cursor=audit_cursor,timestamp=t,symbol=s,event=event,**values)
        if _storage is None:audits.append(row)
        else:_storage.emit(row,clock_seconds=step.total_seconds(),context={
            'pending':pending.get(s),'holding':state.get(s),'real_open':s in real,
            'mark_bar':s in marks_now,'known':s in known if s is not None else True})

    def remember(s,price,t,source):
        if s not in known:
            return
        old = prices.get(s)
        if old is None or _time(old['time']) <= t:
            prices[s] = {'price':float(price),'time':t.isoformat(),'source':source}

    def equity():
        value = cash + sum(h['q']*(prices[s]['price']-h['avg']) for s,h in state.items())
        if not isfinite(value) or value <= 0:
            raise MatrixExecutionError('account equity non-positive/non-finite')
        return value

    def execute(s, qnew, real, t, signal, weight, delayed=False, due=None):
        nonlocal cash, sequence
        old = state.get(s,{'q':0.,'avg':0.})
        q, average = old['q'],old['avg']; delta=(qnew-q)*real
        if abs(delta) <= EPSILON:return (0.,0.,0.)
        closing = abs(q) if q*qnew <= 0 else max(abs(q)-abs(qnew),0.)
        realized=closing*(real-average)*(1 if q > 0 else -1 if q < 0 else 0)
        cash += realized-abs(delta)*costs
        if abs(qnew) <= EPSILON: state.pop(s,None)
        else:
            avg=real if q*qnew <= 0 else ((abs(q)*average+(abs(qnew)-abs(q))*real)/abs(qnew) if abs(qnew)>abs(q) else average)
            state[s]={'q':qnew,'avg':avg}
        sequence += 1; stats['rebalance_rows'] += 1
        if _storage is None and stats['rebalance_rows'] > policy.max_output_rows:
            raise MatrixExecutionError('Matrix fill row budget exceeded')
        fill=dict(signal_time=signal,fill_time=t,symbol=s,sequence=sequence,
                          target_weight=weight,old_notional=q*real,target_notional=qnew*real,
                          delta_notional=delta,reference_price=real,fee_amount=abs(delta)*fee,
                          slippage_amount=abs(delta)*slip,run_id=run_id)
        if _storage is None:fills.append(fill)
        else:_storage.append("rebalances",fill)
        emit(t,s,'delayed_reduction_filled' if delayed else 'target_filled',
             signal_time=signal,due_time=due,quantity=qnew-q,amount=abs(delta),price=real,
             price_time=t,price_source='real_trade_open')
        if delayed:
            stats['executed_delayed_reductions'] += 1; stats['delayed_fees'] += abs(delta)*costs
        return abs(delta)*fee,abs(delta)*slip,abs(delta)

    def funding_event(t, rows):
        nonlocal cash
        amount=0.
        for r in rows:
            s=str(r['symbol']); h=state.get(s)
            if h is None:continue
            rate=r['funding_rate']; source='event_mark';price=r.get('mark_price');pt=t
            if price is None:
                p=prices.get(s)
                if p is not None:price,pt,source=p['price'],_time(p['time']),p['source']
            if rate is None or price is None:
                if policy.funding_rate_missing == 'error':
                    raise MatrixExecutionError('unconfirmed funding rate/valuation')
                notional=abs(h['q']*prices[s]['price'])
                stats['unconfirmed_funding_events']+=1;stats['unconfirmed_funding_notional']+=notional
                emit(t,s,'funding_unconfirmed',quantity=h['q'],amount=notional,
                     detail='missing_rate' if rate is None else 'missing_causal_price')
                continue
            flow=-h['q']*float(price)*float(rate);amount+=flow
            emit(t,s,'funding_settled',quantity=h['q'],amount=flow,price=price,
                 price_time=pt,price_source=source,stale_seconds=(t-pt).total_seconds())
        cash+=amount
        return amount

    t=start
    while t < end:
        if _storage is None and stats['output_rows'] >= policy.max_output_rows:
            raise MatrixExecutionError('Matrix output row budget exceeded')
        if stats['output_rows'] % 128 == 0:
            rss=_rss();hard=config.performance.max_process_rss_mib
            if (hard is not None and rss>hard) or rss-initial_rss>config.performance.max_incremental_rss_mib:
                raise MatrixExecutionError('Matrix RSS budget exceeded')
        closed=t+step; real=trades.get(t,{}); marks_now=marks.get(t,{})
        fee_total=slip_total=turnover=funding_total=0.
        # Settlement at the opening boundary precedes new targets. At a previous
        # close it has already been consumed, including after checkpoint restore.
        while event_index<len(event_times) and event_times[event_index] <= t:
            at=event_times[event_index];funding_total+=funding_event(at,events[at]);event_index+=1
        for s,r in sorted(marks_now.items()):remember(s,r['open'],t,'mark_open')
        for s,r in sorted(real.items()):remember(s,r['open'],t,'trade_open')
        for s in sorted(list(pending)):
            if s not in real:continue
            p=pending.pop(s);h=state.get(s)
            if h is None:continue
            q=h['q']; goal=min(abs(q),p['absolute_goal'])*(1 if q>0 else -1)
            a,b,c=execute(s,goal,float(real[s]['open']),t,_time(p['signal_time']),p['weight'],True,_time(p['due_time']))
            fee_total+=a;slip_total+=b;turnover+=c
        if t in rebalance_times:
            targets=snapshots.get(t,{})
            e=equity();adds=[]
            for s in sorted(set(state)|set(targets)):
                signal,weight=targets.get(s,(t,0.));h=state.get(s,{'q':0.,'avg':0.});q=h['q']
                price=prices.get(s,{}).get('price')
                desired=weight*e/price if price is not None else 0.
                # Reductions never reverse. Opposite risk is a fresh addition.
                goal=0. if q*weight<=0 else min(abs(q),abs(desired))*(1 if q>0 else -1)
                if s not in real:
                    skipped=max(0.,abs(weight*e)-(abs(q)*price if q*weight>0 and price else 0.))
                    if skipped>EPSILON:
                        stats['skipped_additions']+=1;stats['skipped_notional']+=skipped
                        emit(t,s,'addition_skipped',signal_time=signal,amount=skipped,quantity=q,
                             detail='no_real_open; no replacement or later entry')
                    if abs(q)>abs(goal)+EPSILON:
                        old=pending.get(s)
                        if old is None:
                            pending[s]={'absolute_goal':abs(goal),'signal_time':signal.isoformat(),'due_time':t.isoformat(),'weight':weight}
                            stats['delayed_reductions']+=1
                        else:old['absolute_goal']=min(old['absolute_goal'],abs(goal))
                        emit(t,s,'reduction_merged' if old else 'reduction_queued',signal_time=signal,
                             due_time=_time(pending[s]['due_time']),quantity=q,amount=pending[s]['absolute_goal'],
                             detail='oldest identity, strongest reduction; later increases do not cancel')
                    elif s in pending:
                        emit(t,s,'pending_retained',quantity=q,detail='fresh target cannot cancel overdue reduction')
                    continue
                price=float(real[s]['open']);desired=weight*e/price
                if abs(q-goal)>EPSILON:
                    a,b,c=execute(s,goal,price,t,signal,weight)
                    fee_total+=a;slip_total+=b;turnover+=c
                qnow=state.get(s,{}).get('q',0.)
                if abs(desired)>abs(qnow)+EPSILON:adds.append((s,desired-qnow,price,signal,weight))
            # Frozen holdings use capital and exposure. Scale only requested
            # additions down, never redistribute skipped capital or boost others.
            gross=sum(abs(h['q']*prices[s]['price']) for s,h in state.items())
            e_now=equity();gross_cap=config.portfolio.sizing.target_gross_exposure*e
            margin_cap=config.risk.leverage*(e_now-config.capital.reserved_cost_buffer)
            room=max(0.,min(gross_cap-gross,(margin_cap-gross)/(1+config.risk.leverage*costs)))
            requested=sum(abs(dq*p) for _,dq,p,_,_ in adds)
            scale=min(1.,room/requested) if requested>EPSILON else 1.
            for s,dq,p,signal,weight in adds:
                if scale<1:
                    emit(t,s,'addition_limited',signal_time=signal,amount=abs(dq*p)*(1-scale),
                         detail='frozen holdings/exposure/capital; no hidden leverage')
                a,b,c=execute(s,state.get(s,{}).get('q',0.)+dq*scale,p,t,signal,weight)
                fee_total+=a;slip_total+=b;turnover+=c
        if len(pending)>config.performance.max_pending_instructions:
            raise MatrixExecutionError('Matrix pending reduction budget exceeded')
        # Only closes actually published by an event may enter its valuation.
        close_events=[]
        for s,r in real.items():close_events.append((r['close_time'],0,s,r['close'],'trade_close'))
        if config.valuation.price=='mark_close':
            for s,r in marks_now.items():close_events.append((r['close_time'],1,s,r['close'],'mark_close'))
        close_events.sort()
        vindex=0
        while event_index<len(event_times) and event_times[event_index]<=closed:
            at=event_times[event_index]
            while vindex<len(close_events) and close_events[vindex][0]<=at:
                vt,_,s,p,source=close_events[vindex];remember(s,p,vt,source);vindex+=1
            funding_total+=funding_event(at,events[at]);event_index+=1
        for vt,_,s,p,source in close_events[vindex:]:remember(s,p,vt,source)
        e=equity();peak=max(peak,e);affected=0.;held_affected=False
        for s,h in sorted(state.items()):
            p=prices.get(s)
            if p is None:raise MatrixExecutionError('held symbol has no trustworthy causal valuation')
            age=max(0.,(closed-_time(p['time'])).total_seconds())
            stats['max_stale_seconds']=max(stats['max_stale_seconds'],age)
            stats['holding_observations']+=1
            missing=s not in real or (config.valuation.price=='mark_close' and s not in marks_now) or _time(p['time']) < t
            if missing:
                stats['affected_holding_observations']+=1;affected+=abs(h['q']*p['price']);held_affected=True
                emit(closed,s,'affected_valuation',quantity=h['q'],price=p['price'],
                     price_time=_time(p['time']),price_source=p['source'],stale_seconds=age,
                     amount=abs(h['q']*p['price']),detail='valuation only; not an executable price')
                if age>=policy.significant_unobservable_seconds and abs(h['q']*p['price'])/e>=policy.significant_stale_equity_fraction:
                    stats['severe_data_impact']=True
        fraction=affected/e;stats['max_affected_equity_fraction']=max(stats['max_affected_equity_fraction'],fraction)
        absent=sorted(known-set(real)-set(state)-set(snapshots.get(t,{}))-(set(pending) if _storage else set()))
        if absent:emit(closed,None,'no_intent_missing',quantity=float(len(absent)),detail=json.dumps(absent))
        net=e/prev-1.;signed=[h['q']*prices[s]['price'] for s,h in state.items()]
        return_row=dict(timestamp=closed,gross_price_return=net+fee_total/prev+slip_total/prev-funding_total/prev,
                            fee_cost=fee_total/prev,slippage_cost=slip_total/prev,funding_return=funding_total/prev,
                            net_return=net,equity=e,drawdown=e/peak-1.,gross_exposure=sum(abs(v) for v in signed)/e,
                            net_exposure=sum(signed)/e,turnover=turnover/prev,run_id=run_id)
        if _storage is None:returns.append(return_row)
        else:_storage.append("returns",return_row)
        prev=e;stats['output_rows']+=1;processed+=len(real);t=closed
    if _identity(config,schedule,market_identity)[1] != digest:
        raise MatrixExecutionError('source or dependency environment changed during Matrix execution')
    summary={**stats,'policy_version':policy.policy_version,'technical_status':'succeeded' if finalize else 'incomplete',
        'funding_completeness':'explicit_obligations' if policy.funding_event_schedule=='explicit_obligations' else 'source_events_only_not_independently_verified',
        'research_status':'severe_data_impact' if stats['severe_data_impact'] else (
            'completed_with_data_limits' if stats['skipped_additions'] or stats['delayed_reductions'] or stats['affected_holding_observations'] or stats['unconfirmed_funding_events'] else 'completed'),
        'affected_holding_fraction':stats['affected_holding_observations']/stats['holding_observations'] if stats['holding_observations'] else 0.,
        'terminal_open_positions':[{'symbol':s,'quantity':h['q'],'average_entry_price':h['avg'],**prices[s]} for s,h in sorted(state.items())] if finalize else [],
        'pending_reductions':pending,'all_positions_really_closed':not state if finalize else None,
        'exposure_is_not_loss_bound':True,'funding_stream_scope':'explicit symbol/time events; no global settlement grid inferred'}
    gap_state={'version':policy.policy_version,'next_open':end.isoformat(),'holdings':state,
               'prices':prices,'pending':pending,'stats':stats,'known_symbols':sorted(known),'audit_cursor':audit_cursor}
    if _storage is not None:
        gap_state['audit_storage']=_storage.finish(finalize)
        gap_state['checkpoint_version']='matrix-gap-checkpoint/v2'
    symbols=tuple(sorted(known|set(prices)))
    cp=GapMatrixCheckpoint(digest,symbols,tuple(state.get(s,{}).get('q',0.) for s in symbols),
         tuple(state.get(s,{}).get('avg',0.) for s in symbols),tuple(prices.get(s,{}).get('price') for s in symbols),
         cash,prev,peak,sequence,processed,gap_state)
    ret,reb,audit=_frame(returns,RETURN_SCHEMA),_frame(fills,REBALANCE_SCHEMA),pl.DataFrame(audits,schema=AUDIT_SCHEMA)
    warnings=() if summary['research_status']=='completed' else (summary['research_status'],)
    return MatrixResult(run_id,result_digest(run_id,ret,reb,cp,audit) if _storage is None else "0"*64,ret,reb,cp,warnings,
        {'engine_version':'a48-matrix-local-gaps-v1','execution_mode':'gap_bounded_block','market_rows':trade.height,
         'symbol_width':len(symbols),'elapsed_seconds':perf_counter()-started,'backend_decision':decision.as_dict(),
         'input_row_limit':limit,'base_clock_ticks':ticks,'observed_rss_mb':_rss(),
         'execution_environment':_gap_environment()},audit,summary)


def checkpoint_from_json(payload):
    """Strict version dispatch; an old checkpoint never silently gains gap state."""
    if not isinstance(payload,dict) or 'gap_state' not in payload:
        raise MatrixExecutionError('versioned Matrix checkpoint is required')
    fields=dict(payload)
    if fields['gap_state'].get('checkpoint_version')=='matrix-gap-checkpoint/v2' and fields['gap_state'].get('audit_storage',{}).get('version')!='matrix-audit-state/v2':raise MatrixExecutionError('invalid Matrix v2 audit checkpoint')
    for name in ('symbols','quantities','average_entry_prices','last_close_prices'):
        fields[name]=tuple(fields[name])
    return GapMatrixCheckpoint(**fields)
