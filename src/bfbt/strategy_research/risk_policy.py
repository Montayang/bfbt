"""Causal allocation at decision-close, immutable targets consumed at later Event opens."""
from datetime import datetime, timedelta
import json
import math
import polars as pl
from bfbt.config.durations import duration_seconds
from bfbt.data.hashing import content_sha256
from bfbt.portfolio.risk_model import estimate, portfolio_risk
from bfbt.portfolio.optimizer import allocate
from bfbt.portfolio.risk_allocation import numerical_environment
from bfbt.strategy_research.policy import StrategyPolicy

STATE_VERSION="strategy-state/v3-risk"


class RiskAllocationPolicy(StrategyPolicy):
    requires_trade_open_evidence=True

    def __init__(self,spec,*,signal_source,history,source_identity,direction=1,base_interval="1m",delay_bars=1,max_audit_rows=1_000_000):
        self.spec=spec;self.signal_source=signal_source;self.history=history
        self.direction=direction;self.delay=timedelta(seconds=duration_seconds(base_interval)*delay_bars)
        if self.delay.total_seconds()>=duration_seconds(spec.rebalance):
            raise ValueError("risk allocation execution delay must be shorter than rebalance period")
        self.max_audit_rows=max_audit_rows
        self.identity=content_sha256({"version":"risk-strategy-policy/v1","spec":spec.model_dump(mode="json"),
            "sources":source_identity,"numerical_environment":numerical_environment(),"direction":direction,"base_interval":base_interval,"delay":delay_bars})
        self.restore(None)

    def restore(self,state):
        self.events=[];self.pending={};self.last_decision=None;self.execution_check=None
        self.executable_symbols=set();self.entry_symbols=set()
        if state is not None:
            if state.get("version")!=STATE_VERSION or state.get("identity")!=self.identity:
                raise ValueError("risk allocation checkpoint identity/version mismatch")
            self.pending=state["pending"];self.last_decision=state["last_decision"]
            if not isinstance(self.pending,dict) or len(self.pending)>2:
                raise ValueError("risk target queue budget exceeded")
            for value in self.pending.values():
                if len(value["weights"])>self.spec.allocation.optimizer.max_symbols:
                    raise ValueError("risk checkpoint target budget exceeded")

    def checkpoint(self):
        return {"version":STATE_VERSION,"identity":self.identity,"pending":self.pending,"last_decision":self.last_decision}

    def observe(self,*args,**kwargs):
        pass  # Native Event positions are authoritative; no shadow position account.

    def set_trade_open_symbols(self,symbols,entry_symbols):
        self.executable_symbols=set(symbols);self.entry_symbols=set(entry_symbols)

    def on_start(self,*,at,positions,account,config):
        if positions.height:raise ValueError("initial risk decision requires an empty native account")
        # Initial cash is already known. No opening price is exposed to this initial decision.
        self.on_close(closed_at=at,positions=positions,account=account,marks={},pending_symbols=set(),config=config)

    def record(self,at,action,payload,*,decision=None):
        self.audit(at,decision or at,"*",action,json.dumps(payload,sort_keys=True,separators=(",",":"),allow_nan=False))

    def on_close(self,*,closed_at,positions,account,marks,pending_symbols,config,execution_costs=None):
        # Reconcile target versus actual after the fill, using frozen decision-time risk estimates.
        if self.execution_check is not None:
            item=self.execution_check;self.execution_check=None
            actual={str(r["symbol"]):float(r["quantity"])*marks[str(r["symbol"])]/account.equity for r in positions.to_dicts()}
            model=item.get("model")
            risk=portfolio_risk(model,actual) if model else {"status":"unavailable","volatility":None,"beta":None}
            deviations={s:actual.get(s,0.)-item["weights"].get(s,0.) for s in sorted(set(actual)|set(item["weights"]))}
            self.record(closed_at,"allocation_actual",{"decision":item["decision"],"target":item["weights"],"actual":actual,
                "estimated_risk_on_actual":risk,"max_weight_deviation":max(map(abs,deviations.values()),default=0.),
                "deviations":deviations,"pending_exits":sorted(pending_symbols),
                "fill_bar_costs":execution_costs,"decision_equity":item["decision_equity"],
                "cost_attribution":"All native fills in the execution bar, including risk exits; not optimizer-only attribution",
                "limitation":"Actual close weights; risk estimate is frozen at decision, not realized future risk"},decision=datetime.fromisoformat(item["decision"]))
        if config.capital.isolated and account.equity == 0:
            self.pending.clear()
            return
        period=duration_seconds(self.spec.rebalance)
        if (int(closed_at.timestamp())-self.spec.decision_offset_seconds)%period:
            return
        if self.last_decision is not None and closed_at<=datetime.fromisoformat(self.last_decision):
            return
        signal=self.signal_source.filter(pl.col("decision_time")==closed_at).select("symbol","score","valid","available_at")
        cap=self.spec.allocation.optimizer.max_symbols
        if signal.select(pl.len()).collect(engine="streaming").item()>cap:
            raise ValueError("decision cross-section exceeds risk budget")
        rows=signal.collect(engine="streaming").to_dicts()
        if not rows:
            return
        valid=[r for r in rows if r["valid"] and r["available_at"]<=closed_at and r["score"] is not None and math.isfinite(r["score"])]
        current={str(r["symbol"]):float(r["quantity"])*marks[str(r["symbol"])]/account.equity for r in positions.to_dicts()}
        risk_spec=self.spec.allocation.optimizer
        model=None;selected={}
        try:
            if not valid:raise ValueError("unavailable_signal")
            model=estimate(self.history,[r["symbol"] for r in valid]+list(current),closed_at,risk_spec)
            qualified=[r for r in valid if r["symbol"] not in model["excluded"]]
            qualified.sort(key=lambda r:(-r["score"]*self.direction,r["symbol"]))
            n=len(qualified);k=max(1,math.floor(n*self.spec.entry.threshold)) if n else 0
            per_side=self.spec.allocation.max_positions//2 if self.spec.side=="long_short" else self.spec.allocation.max_positions
            k=min(k,per_side,n//2 if self.spec.side=="long_short" else n)
            if self.spec.side in {"long","long_short"}:
                selected.update({r["symbol"]:1 for r in qualified[:k]})
            if self.spec.side in {"short","long_short"} and k:
                selected.update({r["symbol"]:-1 for r in qualified[-k:]})
            if pending_symbols:
                outcome={"status":"input_invalid","reason":"pending_risk_exit","weights":None,"attempts":[]}
            else:
                cost=(float(config.execution.fee.taker_bps or 0)+float(config.execution.slippage.bps or 0))/10000
                outcome=allocate(model,selected,current,risk_spec,side=self.spec.side,cost_rate=cost,
                    baseline=self.spec.allocation.mode=="risk_equal_weight",leverage=config.risk.leverage,
                    margin_fraction=max(0.,1.-config.capital.reserved_cost_buffer/account.equity))
        except ValueError as exc:
            outcome={"status":"input_invalid","reason":str(exc),"weights":None,"attempts":[]}
        if outcome["weights"] is None:
            # True global infeasibility requests full exit. Other failures allow mandatory deselection
            # only; they never choose a fresh portfolio based on an unreliable solve.
            valid_symbols={r["symbol"] for r in valid}
            weights={s:0. if outcome["status"]=="infeasible" or (model is not None and s in model["symbols"] and s in valid_symbols and s not in selected) else w for s,w in current.items()}
        else:weights=outcome["weights"]
        item={"decision":closed_at.isoformat(),"weights":weights,"model":model,"decision_equity":float(account.equity),"reduce_only":outcome["weights"] is None}
        filled_at=closed_at+self.delay
        self.pending[filled_at.isoformat()]=item
        if len(self.pending)>2:raise ValueError("risk pending decision budget exceeded")
        self.last_decision=closed_at.isoformat()
        self.record(closed_at,"allocation_decision",{"outcome":outcome,"current":current,"selected":selected,"target":weights,
            "risk_model":model,"limits":risk_spec.model_dump(mode="json"),"scheduled_fill":filled_at.isoformat(),"data_known_at_cutoff":closed_at.isoformat(),
            "rule":"periodic_rank; all existing holdings counted; native exits remain authoritative"})

    def decide(self,*,opened_at,scheduled,positions,account,marks,pending_symbols,config):
        item=self.pending.pop(opened_at.isoformat(),None)
        if item is None:return None
        current={str(r["symbol"]):float(r["quantity"])*marks[str(r["symbol"])]/account.equity for r in positions.to_dicts()}
        weights=dict(item["weights"])
        # Execution may block additions. It must never re-optimize against future opening prices.
        for s,w in list(weights.items()):
            old=current.get(s,0.)
            if item["reduce_only"] or s not in self.entry_symbols or s in pending_symbols:
                if old*w<=0:weights[s]=0.
                elif abs(w)>abs(old):weights[s]=old
        actions={s:("LONG" if w>0 else "SHORT" if w<0 else "FLAT",w,"frozen_risk_target") for s,w in weights.items()}
        self.execution_check=item
        self.record(opened_at,"allocation_execution",{"decision":item["decision"],"frozen_target":item["weights"],
            "executable_target":weights,"current_at_fill":current,"note":"Only reduce/block for native execution eligibility; no new solve"},decision=datetime.fromisoformat(item["decision"]))
        return self._rows(actions,datetime.fromisoformat(item["decision"]),opened_at)
