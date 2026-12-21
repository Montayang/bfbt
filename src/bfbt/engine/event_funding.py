"""Sparse per-contract funding evidence; native Event remains the only account."""
from __future__ import annotations

from datetime import datetime
from math import isfinite
from pathlib import Path
import polars as pl

from bfbt.config.backtest import EventFundingPolicy
from bfbt.data.hashing import sha256_file
from bfbt.engine.funding import funding_cashflow
from bfbt.engine.vectorized import BacktestError

VERSION = "event-symbol-funding/v1"
STATE_VERSION = "event-funding-state/v1"
UTC = pl.Datetime("us", "UTC")
FUNDING_EVENT_SCHEMA = {
    "timestamp": UTC, "symbol": pl.String, "status": pl.String,
    "quantity": pl.Float64, "funding_rate": pl.Float64, "price": pl.Float64,
    "price_time": UTC, "price_source": pl.String, "cashflow": pl.Float64,
    "obligation": pl.Boolean, "reason": pl.String, "run_id": pl.String,
    "source_event_present": pl.Boolean,
}


def effective_policy(config):
    funding = config.execution.funding
    return funding.event_policy or EventFundingPolicy(
        rate_missing="error" if funding.missing_policy == "error" else "retain_unconfirmed")


def funding_summary(state, policy):
    return {**{k: state[k] for k in ("version", "settled_events", "settled_cashflow", "unconfirmed_events", "missing_obligations", "unknown_rates", "no_position_events", "estimated_price_events", "source_dataset_missing")},
            "policy_version": VERSION, "event_schedule": policy.event_schedule,
            "audit_schema_version": "event-funding-events/v1",
            "rate_missing": policy.rate_missing, "price_missing": policy.price_missing,
            "source_observations": state["source_observations"],
            "source_completeness": ("independent_obligations_checked_within_declared_scope"
                                    if policy.obligations else "source_events_only_not_independently_verified"),
            "held_without_observed_source_events": sorted(set(state["held_symbols"])-set(state["source_symbols"])),
            "unknown_fees_excluded_from_equity": state["unconfirmed_events"] > 0,
            "coverage": policy.obligations.model_dump(mode="json") if policy.obligations else None,
            "ordering": "prior close funding before same-close risk fills and next-open fills; interior events after this bar's opening fills; initial boundary before opening fills",
            "limitations": "No calendar inferred from current interval metadata or future events. Source-only completeness is unverified, including symbols with no source records. Coarse-bar fallback prices are estimates, not executions."}


def _time_column(frame, name):
    dtype = frame.collect_schema()[name]
    if not isinstance(dtype, pl.Datetime) or dtype.time_zone != "UTC":
        raise BacktestError(f"funding {name} must be an aware UTC datetime")
    if dtype.time_unit == "ns" and frame.filter(pl.col(name).dt.epoch("ns") % 1000 != 0).select(pl.len()).collect().item():
        raise BacktestError("sub-microsecond funding precision unsupported; refusing truncation")
    return pl.col(name).cast(UTC)


def _bounded(frame, columns, start, end, limit, label):
    names = frame.collect_schema().names()
    if set(columns)-set(names):
        raise BacktestError(f"{label} missing columns: {sorted(set(columns)-set(names))}")
    if frame.collect_schema()["symbol"] != pl.String:
        raise BacktestError(f"{label} symbol must be a string")
    # Project first, filter before collecting: no market x calendar cross product.
    query = frame.select(columns).with_columns(_time_column(frame, "funding_time"))
    if query.select(pl.any_horizontal(pl.col("funding_time").is_null(), pl.col("symbol").is_null()).any()).collect(engine="streaming").item():
        raise BacktestError(f"{label} has null keys")
    query = query.filter((pl.col("funding_time") >= start) & (pl.col("funding_time") <= end))
    if query.select(pl.len()).collect(engine="streaming").item() > limit:
        raise BacktestError(f"{label} exceeds bounded funding input rows")
    result = query.sort(["funding_time", "symbol"]).collect(engine="streaming")
    if result.select(pl.any_horizontal(pl.col("funding_time").is_null(), pl.col("symbol").is_null()).any()).item():
        raise BacktestError(f"{label} has null keys")
    if result.select(pl.struct("funding_time", "symbol").is_duplicated().any()).item():
        raise BacktestError(f"{label} contains duplicate time/symbol rows")
    return result


class EventFundingLedger:
    """One bounded sparse input slice, durable counters and a monotonic cursor."""
    def __init__(self, source, *, config, dataset_version, start, end, state, run_id):
        self.policy = effective_policy(config); self.run_id = run_id
        self.limit = config.performance.max_input_rows_per_chunk
        self.symbol_limit = self.policy.max_evidence_symbols
        self.state = ({**state, "held_symbols": list(state["held_symbols"]), "source_symbols": list(state["source_symbols"])} if state else
                      {"version": STATE_VERSION, "last_processed_close": None, "settled_events": 0,
                       "settled_cashflow": 0., "unconfirmed_events": 0, "missing_obligations": 0, "unknown_rates": 0, "no_position_events": 0,
                       "estimated_price_events": 0, "held_symbols": [], "source_symbols": [], "source_observations": {}, "prices": {}})
        if self.state["version"] != STATE_VERSION:
            raise BacktestError("unsupported Event funding checkpoint")
        self.state["prices"] = {k: dict(v) for k,v in self.state["prices"].items()}
        self.state["source_observations"] = {k: dict(v) for k,v in self.state["source_observations"].items()}
        self.held_symbols = set(self.state["held_symbols"])
        self.source_symbols = set(self.state["source_symbols"])
        self.rows = []; self.events = {}; self.times = []; self.index = 0
        if source is None or not dataset_version:
            if self.policy.rate_missing == "error":
                raise BacktestError("enabled funding requires a versioned dataset")
            self.dataset_missing = True
        else:
            self.dataset_missing = False
            source = source.filter(pl.col("dataset_version") == dataset_version)
            cols = ["funding_time", "symbol", "funding_rate"]
            if "mark_price" in source.collect_schema().names(): cols.append("mark_price")
            data = _bounded(source, cols, start, end, self.limit, "funding")
            if data.schema["funding_rate"] != pl.Null and not data.schema["funding_rate"].is_numeric():
                raise BacktestError("funding contains invalid rates")
            for row in data.iter_rows(named=True):
                rate = row["funding_rate"]
                if rate is not None and not isfinite(float(rate)):
                    raise BacktestError("funding contains invalid rates")
                price = row.get("mark_price")
                if price is not None and (not isfinite(float(price)) or price <= 0):
                    raise BacktestError("funding contains invalid event mark price")
                self.events[(row["funding_time"], row["symbol"])] = [row, False]
        self.state["source_dataset_missing"] = self.dataset_missing
        scope = self.policy.obligations
        if scope:
            declared_path = Path(scope.path)
            path = declared_path.resolve()
            if (not declared_path.is_absolute() or path.suffix != ".parquet"
                    or not any(path.parts[i:i+2] == ("data", "backtest") for i in range(len(path.parts)-1))):
                raise BacktestError("funding obligations require an absolute owned data/backtest path")
            if sha256_file(path) != scope.sha256:
                raise BacktestError("funding obligation evidence hash mismatch")
            if start < scope.coverage_start or end > scope.coverage_end:
                raise BacktestError("funding obligation coverage does not cover execution")
            data = _bounded(pl.scan_parquet(path, hive_partitioning=False), ["symbol", "funding_time", "known_at"], start, end, self.limit, "funding obligations")
            data = data.with_columns(_time_column(data.lazy(), "known_at"))
            if data.filter(pl.col("known_at").is_null() | (pl.col("known_at") > pl.col("funding_time")) | ~pl.col("symbol").is_in(scope.symbols)).height:
                raise BacktestError("funding obligations have future/unknown evidence or exceed declared symbol scope")
            for row in data.iter_rows(named=True):
                key = (row["funding_time"], row["symbol"])
                self.events.setdefault(key, [None, False])[1] = True
            if sha256_file(path) != scope.sha256:
                raise BacktestError("funding obligation evidence changed during read")
            if any(not due for record,due in self.events.values()):
                raise BacktestError("observed funding event contradicts independent obligation scope")
        self.times = sorted(self.events)
        # A boundary belongs to the previous completed bar; resume never charges it twice.
        last = datetime.fromisoformat(self.state["last_processed_close"]) if self.state["last_processed_close"] else None
        if last is not None and last != start:
            raise BacktestError("funding checkpoint must resume at its exact processed boundary")
        while self.index < len(self.times) and last is not None and self.times[self.index][0] <= last:
            self.index += 1

    def observe_holdings(self, positions):
        held = self.held_symbols | {r["symbol"] for r in positions}
        if len(held) > self.symbol_limit:
            raise BacktestError("funding symbol evidence exceeds bounded state")
        if self.policy.obligations and held-set(self.policy.obligations.symbols):
            raise BacktestError("held symbol outside independent funding obligation scope")
        self.state["held_symbols"] = sorted(held)
        self.held_symbols = held

    def prices(self, at, positions, trade, mark, *, close=False):
        key = "close" if close else "open"
        for row in positions:
            symbol = row["symbol"]
            candidate = mark.get(symbol) or trade.get(symbol)
            if candidate:
                price = candidate[key]
                if price is not None and isfinite(float(price)) and price > 0:
                    self.state["prices"][symbol] = {"price": float(price), "time": at.isoformat(), "source": ("mark_" if symbol in mark else "trade_")+key}

    def settle(self, until, positions, apply, costs, *, gap=None, after_payment=None):
        self.observe_holdings(positions)
        held = {r["symbol"]: float(r["quantity"]) for r in positions}; total = 0.
        while self.index < len(self.times) and self.times[self.index][0] <= until:
            at,symbol = self.times[self.index]; self.index += 1
            record,due = self.events[(at,symbol)]; q = held.get(symbol, 0.)
            rate = record["funding_rate"] if record else None
            status = "settled"; price = price_time = source = None; cash = 0.
            reason = "actual_source_event" if record is not None else "missing_obligated_event"
            # Data completeness and financial exposure are different counters.
            self.state["missing_obligations"] += int(due and record is None)
            self.state["unknown_rates"] += int(record is not None and rate is None)
            if record:
                if symbol not in self.source_symbols:
                    if len(self.source_symbols) >= self.symbol_limit: raise BacktestError("funding source evidence exceeds bounded state")
                    self.source_symbols.add(symbol)
                    self.state["source_symbols"].append(symbol)
                observation = self.state["source_observations"].setdefault(symbol, {"events": 0, "first_observed": at.isoformat()})
                observation["events"] += 1
                observation["last_observed"] = at.isoformat()
            if not q:
                status = "no_position"; self.state["no_position_events"] += 1
            elif rate is None:
                if self.policy.rate_missing == "error":
                    raise BacktestError(f"missing funding for {symbol} at {at.isoformat()} (known contract event)")
                status = "unconfirmed"; reason = "missing_rate" if record else "missing_obligated_event"
                self.state["unconfirmed_events"] += 1
                if gap: gap.record(at, symbol, "unconfirmed_funding", reason=reason)
            else:
                price = record.get("mark_price")
                if price is not None:
                    price_time = at; source = "event_mark"
                else:
                    evidence = self.state["prices"].get(symbol)
                    if self.policy.price_missing == "error" or not evidence:
                        raise BacktestError(f"missing causal funding price for {symbol} at {at.isoformat()}")
                    price_time = datetime.fromisoformat(evidence["time"])
                    if price_time > at: raise BacktestError("future funding valuation rejected")
                    price = evidence["price"]; source = evidence["source"]; reason = "rate_known_price_estimated"
                    self.state["estimated_price_events"] += 1
                    if gap: gap.record(at, symbol, "funding_valuation_fallback", price=price, price_time=price_time,
                                       stale_seconds=(at-price_time).total_seconds(), source=source, reason=reason)
                cash = funding_cashflow(q, price, rate); apply(cash, symbol=symbol); total += cash
                costs.setdefault(symbol, {"fee": 0., "slippage": 0., "funding": 0.})["funding"] += cash
                if after_payment is not None and after_payment(at, symbol, price, source):
                    held.pop(symbol, None)
                self.state["settled_events"] += 1; self.state["settled_cashflow"] += cash
            self.rows.append(dict(timestamp=at, symbol=symbol, status=status, quantity=q, funding_rate=rate,
                                  price=price, price_time=price_time, price_source=source, cashflow=cash,
                                  obligation=due, reason=reason, run_id=self.run_id, source_event_present=record is not None))
            if len(self.rows) > self.limit*2: raise BacktestError("funding audit exceeds bounded slice")
        return total

    def finish_bar(self, closed_at, positions):
        self.state["last_processed_close"] = closed_at.isoformat()
        held = {r["symbol"] for r in positions}
        self.state["prices"] = {s:p for s,p in self.state["prices"].items() if s in held}

    def frame(self):
        return pl.DataFrame(self.rows, schema=FUNDING_EVENT_SCHEMA)
