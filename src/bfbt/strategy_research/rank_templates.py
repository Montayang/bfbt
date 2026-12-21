"""Bounded rank policies. Lot quantities are reconciled to native positions, never PnL."""
from __future__ import annotations
from copy import deepcopy
from datetime import datetime, timedelta
from math import floor, isfinite, fsum, ulp
import json
from bfbt.config.durations import duration_seconds


class RankTemplateState:
    def __init__(self, spec, audit, delay):
        self.spec, self.audit, self.delay = spec, audit, delay
        self.cohorts = []
        self.pending = None
        self.last_batch = None
        self.executable_symbols = None
        self.entry_symbols = None

    def restore(self, state):
        if state is None:
            return
        if state.get("version") != "rank-template-state/v1":
            raise ValueError("unsupported rank template checkpoint")
        self.cohorts = deepcopy(state["cohorts"])
        self.last_batch = state["last_batch"]
        self._bounds()

    def _bounds(self):
        if self.spec.template=="buffered_rank" and self.cohorts:
            raise ValueError("buffered rank checkpoint cannot contain cohorts")
        limit = (self.spec.cohort_count or 0) + 1
        if len(self.cohorts) > limit:
            raise ValueError("cohort record budget exceeded")
        if sum(len(c["lots"]) for c in self.cohorts) > self.spec.max_state_symbols:
            raise ValueError("cohort lot budget exceeded")
        ids = set()
        for cohort in self.cohorts:
            born = datetime.fromisoformat(cohort["born"])
            due = datetime.fromisoformat(cohort["due"])
            if born.tzinfo is None or due.tzinfo is None or due <= born or cohort["born"] in ids:
                raise ValueError("invalid cohort timing/identity")
            ids.add(cohort["born"])
            if len(cohort["lots"]) > self.spec.cohort_positions:
                raise ValueError("per-cohort position budget exceeded")
            if any(not isinstance(s, str) or not s or not isfinite(q) or not q for s, q in cohort["lots"].items()):
                raise ValueError("invalid cohort quantity")
        signs = {}
        for c in self.cohorts:
            for s, q in c["lots"].items():
                sign = 1 if q > 0 else -1
                if signs.setdefault(s, sign) != sign:
                    raise ValueError("opposing cohort lots are not supported")
        if len(signs) > self.spec.allocation.max_positions:
            raise ValueError("total cohort position budget exceeded")

    def checkpoint(self):
        if self.pending is not None:
            raise ValueError("cannot checkpoint before native fill reconciliation")
        self._bounds()
        return {"version": "rank-template-state/v1", "cohorts": deepcopy(self.cohorts), "last_batch": self.last_batch}

    def observe(self, timestamp, positions, *, entry_time=None):
        if self.spec.template != "cohort_rank":
            return
        before = {(c["born"], c["due"], sym): q for c in self.cohorts for sym,q in c["lots"].items()}
        actual = {str(r["symbol"]): float(r["quantity"]) for r in positions.to_dicts() if r["quantity"]}
        pool = self.pending if self.pending is not None else self.cohorts
        # Retain unexpired lots before an expired unfilled reduction. Within an
        # active cohort pool, preserve older lots first; reductions consume newer.
        ordered = sorted(pool, key=lambda c: (datetime.fromisoformat(c["due"]) <= (entry_time or timestamp), c["born"]))
        remaining = dict(actual)
        kept = []
        for c in ordered:
            lots = {}
            for symbol, requested in sorted(c["lots"].items()):
                available = remaining.get(symbol, 0.)
                if requested * available <= 0:
                    continue
                amount = min(abs(requested), abs(available))
                # Native target-notional division can leave one-ULP dust. Assign
                # that observed quantity to the surviving lot, not a ghost expiry.
                if abs(abs(available)-abs(requested)) <= 4*ulp(max(abs(available),abs(requested))):
                    amount = abs(available)
                quantity = amount * (1 if requested > 0 else -1)
                if quantity:
                    lots[symbol] = quantity
                    remaining[symbol] = available - quantity
            if lots:
                kept.append({**c, "lots": lots})
        for symbol, extra in remaining.items():
            if abs(extra) > 16*ulp(abs(actual[symbol])):
                raise ValueError("native position cannot be reconciled to bounded cohort requests")
        self.cohorts = sorted(kept, key=lambda c: c["born"])
        after = {(c["born"], c["due"], sym): q for c in self.cohorts for sym,q in c["lots"].items()}
        for key in sorted(set(before)|set(after)):
            old, new = before.get(key,0.), after.get(key,0.)
            if old != new:
                born,due,symbol=key
                reason=json.dumps({"cohort_born":born,"cohort_due":due,"quantity_before":old,"quantity_after":new},sort_keys=True,separators=(",",":"))
                self.audit(timestamp,(entry_time or timestamp)-self.delay,symbol,"cohort_state",reason)
        self.pending = None
        self._bounds()

    def _ranked(self, scheduled, direction):
        if scheduled is None:
            return []
        values = []
        seen = set()
        for row in scheduled.to_dicts():
            symbol, value = str(row["symbol"]), row.get("score")
            if symbol in seen:
                raise ValueError("duplicate ranking symbol")
            seen.add(symbol)
            if row.get("valid", True) and value is not None and isfinite(float(value)):
                values.append((symbol, float(value)*direction))
        if len(seen) > self.spec.max_state_symbols:
            raise ValueError("ranking state budget exceeded")
        return sorted(values, key=lambda r: (-r[1], r[0]))

    def _candidates(self, ranked, cap):
        n = len(ranked)
        if not n or (self.spec.side == "long_short" and n < 2):
            return []
        top = max(1, floor(n*self.spec.entry.threshold))
        values = []
        for i, (symbol, score) in enumerate(ranked):
            if self.spec.side != "short" and i < top:
                values.append((symbol, 1, score))
            elif self.spec.side != "long" and n-1-i < top:
                values.append((symbol, -1, -score))
        return sorted(values, key=lambda x: (-x[2], x[0], -x[1]))[:cap]

    def _budgets(self, config):
        sizing = config.portfolio.sizing
        gross = sizing.target_gross_exposure
        net = sizing.target_net_exposure
        if self.spec.side == "long": return {1: gross, -1: 0.}
        if self.spec.side == "short": return {1: 0., -1: gross}
        return {1: (gross+net)/2, -1: (gross-net)/2}

    def _weights(self, chosen, budgets):
        result = {}
        for side in (1, -1):
            group = [r for r in chosen if r[1] == side]
            denominator = fsum(abs(r[2]) for r in group) if self.spec.allocation.mode == "score_weight" else len(group)
            if not denominator: continue
            for symbol, sign, score in group:
                share = abs(score)/denominator if self.spec.allocation.mode == "score_weight" else 1/denominator
                result[symbol] = sign * budgets[side] * share
        return result

    def decide(self, *, opened_at, scheduled, positions, account, marks, pending_symbols, config, direction):
        decision = opened_at-self.delay
        ranked = self._ranked(scheduled, direction)
        held = {str(r["symbol"]): float(r["quantity"]) for r in positions.to_dicts()}
        if account.equity <= 0:
            return {s: ("FLAT", 0., "nonpositive_equity") for s in held}
        if self.spec.template == "buffered_rank":
            if not ranked or (self.spec.side == "long_short" and len(ranked)<2) or int(decision.timestamp()) % duration_seconds(self.spec.rebalance):
                return {}
            return self._buffered(ranked, held, account, marks, pending_symbols, config)
        return self._cohort(opened_at, decision, ranked, held, account, marks, pending_symbols, config)

    def _buffered(self, ranked, held, account, marks, pending, config):
        by_symbol = dict(ranked)
        ranks = {s:i for i,(s,v) in enumerate(ranked)}
        n = len(ranked)
        exit_count = max(1, floor(n*self.spec.buffer_exit_quantile))
        locked = {s for s in held if s not in ranks or s in pending}
        chosen = []
        for symbol, quantity in sorted(held.items()):
            if symbol in locked: continue
            sign = 1 if quantity > 0 else -1
            position = ranks[symbol] if sign > 0 else n-1-ranks[symbol]
            if position < exit_count:
                chosen.append((symbol, sign, sign*by_symbol[symbol]))
        chosen_symbols = {r[0] for r in chosen} | locked
        for row in self._candidates(ranked, self.spec.allocation.max_positions):
            symbol, sign, score = row
            if symbol in chosen_symbols or symbol in pending or (symbol in held and held[symbol]*sign < 0):continue
            if len(chosen_symbols) >= self.spec.allocation.max_positions:break
            chosen.append(row);chosen_symbols.add(symbol)
        budgets = self._budgets(config)
        weights = {s:held[s]*marks[s]/account.equity for s in locked}
        for w in weights.values():budgets[1 if w>0 else -1]=max(0.,budgets[1 if w>0 else -1]-abs(w))
        weights.update(self._weights(chosen,budgets))
        actions={s:("LONG" if w>0 else "SHORT",w,"buffered_rank_target") for s,w in weights.items()}
        for s in set(held)-set(weights):actions[s]=("FLAT",0.,"rank_buffer_exit")
        return actions

    def _cohort(self, opened, decision, ranked, held, account, marks, pending, config):
        expired=[c for c in self.cohorts if datetime.fromisoformat(c["due"]) <= opened]
        alive=[deepcopy(c) for c in self.cohorts if datetime.fromisoformat(c["due"]) > opened]
        due=bool(expired)
        rebalance=int(decision.timestamp()) % duration_seconds(self.spec.rebalance) == 0
        # A residual older expiry pauses new batches. One new batch may replace
        # a cohort expiring at this exact fill clock, keeping at most count+1.
        overdue=any(datetime.fromisoformat(c["due"]) < opened for c in expired)
        candidates=[]
        if rebalance and self.last_batch != decision.isoformat():
            self.last_batch=decision.isoformat()
            if ranked and overdue:
                for c in expired:
                    for symbol in sorted(c["lots"]):
                        self.audit(opened,decision,symbol,"blocked","cohort_entry_paused_overdue_exit")
            if ranked and not overdue and len(alive)<self.spec.cohort_count:
                candidates=self._candidates(ranked,self.spec.cohort_positions)
        if not due and not candidates:return {}
        budgets={side:value/self.spec.cohort_count for side,value in self._budgets(config).items()}
        requested_weights=self._weights(candidates,budgets)
        union=set(held)
        new_lots={}
        for symbol,weight in requested_weights.items():
            reason=None
            if self.executable_symbols is None:raise ValueError("cohort allocation requires native real trade-open evidence")
            if symbol not in self.executable_symbols:reason="cohort_missing_real_open"
            elif symbol not in self.entry_symbols:reason="cohort_native_entry_blocked"
            elif symbol in pending:reason="cohort_pending_exit"
            elif symbol in held and held[symbol]*weight < 0:reason="cohort_opposite_side"
            elif symbol not in marks or not isfinite(marks[symbol]) or marks[symbol]<=0:reason="cohort_missing_price"
            elif symbol not in union and len(union)>=self.spec.allocation.max_positions:reason="cohort_total_capacity"
            if reason:
                self.audit(opened,decision,symbol,"blocked",reason);continue
            quantity=weight*account.equity/marks[symbol]
            if not isfinite(quantity):raise ValueError("non-finite cohort quantity")
            if quantity:new_lots[symbol]=quantity;union.add(symbol)
        if new_lots:
            alive.append({"born":opened.isoformat(),"due":(opened+timedelta(seconds=duration_seconds(self.spec.rebalance)*self.spec.cohort_count)).isoformat(),"lots":new_lots})
        self.pending=alive+deepcopy(expired)
        desired={}
        for c in alive:
            for symbol,quantity in c["lots"].items():desired.setdefault(symbol,[]).append(quantity)
        actions={}
        for symbol in set(held)|set(desired):
            quantity=fsum(desired.get(symbol,[]))
            if not quantity:actions[symbol]=("FLAT",0.,"cohort_expiry_target")
            else:actions[symbol]=("LONG" if quantity>0 else "SHORT",quantity*marks[symbol]/account.equity,"cohort_net_target")
        return actions
