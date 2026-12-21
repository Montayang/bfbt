"""Bounded Event decision policy. It requests actions; native Event owns all fills."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from math import floor
import polars as pl
from bfbt.config.durations import duration_seconds
from bfbt.data.hashing import content_sha256
from bfbt.strategy_research.contracts import StrategySpec

UTC = pl.Datetime("ms", "UTC")
EVENT_SCHEMA = {"timestamp": UTC, "decision_time": UTC, "symbol": pl.String, "action": pl.String, "reason": pl.String, "strategy_id": pl.String}
SELECTION_SCHEMA = {"signal_time": UTC, "rank_source_time": UTC, "symbol": pl.String, "side": pl.String, "target_weight": pl.Float64}

class StrategyPolicy:
    def __init__(self, spec: StrategySpec, *, direction=1, base_interval="1m", delay_bars=1, max_audit_rows=1_000_000):
        if spec.allocation.optimizer is not None:
            raise ValueError("risk allocations require RiskAllocationPolicy with frozen risk history")
        self.spec = spec
        self.requires_trade_open_evidence = spec.template == "cohort_rank"
        self.direction = direction
        self.delay = timedelta(seconds=duration_seconds(base_interval)*delay_bars)
        self.max_audit_rows = max_audit_rows
        self.identity = content_sha256({"version": "event-strategy-policy/v1", "spec": spec.model_dump(mode="json"), "direction": direction,
                                        "base_interval": base_interval, "delay": delay_bars})
        self.restore(None)
    def restore(self, state):
        self.rank_template = None
        if self.spec.template in {"buffered_rank", "cohort_rank"}:
            from bfbt.strategy_research.rank_templates import RankTemplateState
            if state is not None and (state.get("version")!="strategy-state/v2-rank" or not isinstance(state.get("rank_state"),dict)):
                raise ValueError("missing versioned rank template checkpoint state")
            self.rank_template = RankTemplateState(self.spec, self.audit, self.delay)
            self.rank_template.restore(state.get("rank_state") if state else None)
        self.entries = {}; self.exits = {}; self.previous = {}; self.held = set(); self.events = []
        if state is not None:
            if state.get("identity") != self.identity: raise ValueError("strategy checkpoint identity mismatch")
            for name in ("entries", "exits", "previous"):
                data = state[name]
                if not isinstance(data, dict) or len(data) > self.spec.max_state_symbols*(2 if name=="previous" else 1): raise ValueError("strategy checkpoint exceeds state budget")
                setattr(self, name, dict(data))
            self.held = set(state["held"])
            if len(self.held) > self.spec.allocation.max_positions: raise ValueError("checkpoint exceeds position capacity")
    def checkpoint(self):
        value = {"version": "strategy-state/v1", "identity": self.identity, "entries": self.entries,
                "exits": self.exits, "previous": self.previous, "held": sorted(self.held)}
        if self.rank_template is not None:
            value["version"] = "strategy-state/v2-rank"
            value["rank_state"] = self.rank_template.checkpoint()
        return value
    def audit(self, now, decision, symbol, action, reason):
        if len(self.events) >= self.max_audit_rows: raise ValueError("strategy audit row budget exceeded")
        self.events.append({"timestamp": now, "decision_time": decision, "symbol": symbol, "action": action,
                            "reason": reason, "strategy_id": self.identity})
    def frame(self): return pl.DataFrame(self.events, schema=EVENT_SCHEMA)
    def observe(self, timestamp, positions, *, entry_time=None):
        if self.rank_template is not None:
            self.rank_template.observe(timestamp, positions, entry_time=entry_time)
        held = set(positions["symbol"])
        for symbol in self.held - held:
            self.exits[symbol] = timestamp.isoformat(); self.entries.pop(symbol, None)
        for symbol in held - self.held:
            self.entries[symbol] = (entry_time or timestamp).isoformat()
        self.held = held
        # Expired cooldown state is not retained indefinitely.
        self.exits = {s:t for s,t in self.exits.items() if (timestamp-datetime.fromisoformat(t)).total_seconds() < self.spec.cooldown_seconds}
        if len(self.entries) + len(self.exits) > self.spec.max_state_symbols: raise ValueError("strategy state symbol budget exceeded")
    def set_trade_open_symbols(self, symbols, entry_symbols):
        if self.rank_template is not None:
            self.rank_template.executable_symbols = set(symbols)
            self.rank_template.entry_symbols = set(entry_symbols)
    def decide(self, *, opened_at, scheduled, positions, account, marks, pending_symbols, config):
        self.observe(opened_at, positions)
        spec = self.spec
        if self.rank_template is not None:
            actions = self.rank_template.decide(opened_at=opened_at, scheduled=scheduled, positions=positions,
                account=account, marks=marks, pending_symbols=pending_symbols, config=config, direction=self.direction)
            return self._rows(actions, opened_at-self.delay, opened_at)
        decision = opened_at-self.delay
        by_symbol = {str(row["symbol"]): row for row in positions.to_dicts()}
        actions = {}
        for symbol, entered in self.entries.items():
            if spec.max_hold_seconds and (decision-datetime.fromisoformat(entered)).total_seconds() >= spec.max_hold_seconds:
                actions[symbol] = ("FLAT", 0.0, "max_holding_time")
        eligible = []
        if scheduled is not None:
            for row in scheduled.to_dicts():
                symbol = str(row["symbol"])
                score = row.get("score")
                if not row.get("valid", True) or score is None:
                    self.audit(opened_at, decision, symbol, "blocked", "unavailable_signal"); continue
                eligible.append((symbol, float(score)*self.direction))
            if len(eligible) > spec.max_state_symbols: raise ValueError("ranking state exceeds strategy symbol budget")
            ranked = sorted(eligible, key=lambda item: (-item[1], item[0]))
            n = len(ranked)
            if spec.template=="periodic_rank" and (not n or (spec.side=="long_short" and n<2)):
                self.previous={}
                return self._rows(actions,decision,opened_at)
            top = max(1, floor(n*spec.entry.threshold)) if spec.entry.operator.startswith("rank") and n else 0
            ranks = {s:i for i,(s,_) in enumerate(ranked)}
            proposals = []
            current = {}
            for symbol, score in ranked:
                # With overlapping tails, the leading side wins deterministically.
                side = None
                metric = None
                for choice in (["LONG", "SHORT"] if spec.side == "long_short" else [spec.side.upper()]):
                    directional = score if choice == "LONG" else -score
                    if spec.entry.operator.startswith("rank"):
                        position = ranks[symbol] if choice == "LONG" else n-1-ranks[symbol]
                        hit = position < top
                        value = float(position+1)/n
                        previous = self.previous.get(symbol+":"+choice)
                        crossed = previous is not None and previous > spec.entry.threshold
                    else:
                        hit = directional >= spec.entry.threshold
                        value = directional
                        previous = self.previous.get(symbol+":"+choice)
                        crossed = previous is not None and previous < spec.entry.threshold
                    current[symbol+":"+choice] = value
                    if hit and (not spec.entry.operator.endswith("cross") or crossed) and side is None:
                        side = choice; metric = directional
                if symbol in by_symbol and spec.fade_threshold is not None:
                    held_score = score if float(by_symbol[symbol]["quantity"]) > 0 else -score
                    if held_score < spec.fade_threshold: actions[symbol] = ("FLAT", 0.0, "signal_fade")
                if side: proposals.append((symbol, side, metric))
            # Crosses require consecutive observations; absence breaks continuity.
            self.previous = current
            if len(current) > spec.max_state_symbols*2: raise ValueError("cross state budget exceeded")
            proposals.sort(key=lambda item: (-item[2], item[0], item[1]))
            if spec.template == "periodic_rank":
                epoch = int(decision.timestamp())
                if (epoch-spec.decision_offset_seconds) % duration_seconds(spec.rebalance): return self._rows(actions, decision, opened_at)
                chosen = proposals[:spec.allocation.max_positions]
                # Exact gross/net targets come from the frozen native sizing contract.
                sizing = config.portfolio.sizing
                long = [p for p in chosen if p[1] == "LONG"]
                short = [p for p in chosen if p[1] == "SHORT"]
                gross = sizing.target_gross_exposure
                net = sizing.target_net_exposure
                unavailable=set(by_symbol)-set(ranks)
                retained_long=retained_short=0.
                for symbol in unavailable:
                    weight=float(by_symbol[symbol]["quantity"])*marks[symbol]/account.equity
                    actions[symbol] = ("LONG" if weight>0 else "SHORT",weight,"retain_unavailable_signal")
                    retained_long+=max(weight,0.);retained_short+=max(-weight,0.)
                two_sided=spec.side=="long_short"
                long_budget=max(0.,((gross+net)/2 if two_sided else gross)-retained_long)
                short_budget=max(0.,((gross-net)/2 if two_sided else gross)-retained_short)
                legs = [(long,long_budget,1),(short,short_budget,-1)]
                for group, budget, sign in legs:
                    denominator = sum(abs(p[2]) for p in group) if spec.allocation.mode == "score_weight" else len(group)
                    for symbol, side, score in group:
                        share = abs(score)/denominator if spec.allocation.mode == "score_weight" and denominator else 1/max(len(group),1)
                        actions[symbol] = (side, sign*budget*share, "periodic_target")
                for symbol in set(by_symbol)-set(actions): actions[symbol] = ("FLAT", 0., "periodic_deselection")
            else:
                remaining = spec.allocation.max_positions-len(by_symbol)
                gross_limit=config.portfolio.constraints.max_gross_exposure
                gross_budget = max(0., gross_limit*account.equity-account.gross_notional) if gross_limit is not None else float("inf")
                margin_budget = max(0., account.available_margin) # Native snapshot already deducts the reserved cost buffer.
                # Entries are ordered once for the whole decision. Requested exits do not release capacity.
                amount = spec.allocation.notional if spec.allocation.mode == "fixed_notional" else account.equity*spec.allocation.fraction
                cost = (float(config.execution.fee.taker_bps or 0) if config.execution.fee.model == "fixed_bps" else 0.)/10000
                cost += (float(config.execution.slippage.bps or 0) if config.execution.slippage.model == "fixed_bps" else 0.)/10000
                for symbol, side, score in proposals:
                    reason = None
                    if symbol in by_symbol: reason = "already_held"
                    elif symbol in pending_symbols: reason = "pending_exit"
                    elif symbol in self.exits: reason = "cooldown"
                    elif symbol not in marks: reason = "no_executable_price"
                    elif remaining <= 0: reason = "position_capacity"
                    elif amount > gross_budget+1e-10 or amount/config.risk.leverage+amount*cost > margin_budget+1e-10: reason = "whole_decision_budget"
                    if reason:
                        self.audit(opened_at, decision, symbol, "blocked", reason); continue
                    actions[symbol] = (side, None, "conditional_entry")
                    remaining -= 1; gross_budget -= amount
                    margin_budget -= amount/config.risk.leverage+amount*cost
        return self._rows(actions, decision, opened_at)
    def _rows(self, actions, decision, opened_at):
        if not actions: return None
        rows = []
        for symbol, (side, weight, reason) in sorted(actions.items()):
            self.audit(opened_at, decision, symbol, "request", reason)
            rows.append({"signal_time": decision, "rank_source_time": decision, "symbol": symbol, "side": side, "target_weight": weight})
        return pl.DataFrame(rows, schema=SELECTION_SCHEMA)
