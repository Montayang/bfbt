"""Versioned, bounded missing-price state and append-only slice audit schema.

Valuation evidence never grants execution permission. Only the caller's real
trade opening map may authorize an execution.
"""

from __future__ import annotations

from datetime import datetime
from math import isfinite
from typing import Any

import polars as pl

from bfbt.config.backtest import MissingPriceConfig
from bfbt.data.hashing import content_sha256
from bfbt.engine.vectorized import BacktestError

UTC_MS = pl.Datetime("ms", "UTC")
MISSING_PRICE_SCHEMA = {
    "audit_id": pl.String,
    "phase": pl.String,
    "timestamp": UTC_MS,
    "symbol": pl.String,
    "kind": pl.String,
    "source": pl.String,
    "price_time": UTC_MS,
    "price": pl.Float64,
    "stale_seconds": pl.Float64,
    "exposure": pl.Float64,
    "equity_fraction": pl.Float64,
    "event_id": pl.String,
    "trigger_time": UTC_MS,
    "planned_fill_time": UTC_MS,
    "actual_fill_time": UTC_MS,
    "delay_seconds": pl.Float64,
    "reason": pl.String,
    "run_id": pl.String,
}


def positive_price(value: object) -> float:
    try:
        price = float(value)
    except (TypeError, ValueError) as exc:
        raise BacktestError("missing-price policy encountered invalid price") from exc
    if not isfinite(price) or price <= 0:
        raise BacktestError("missing-price policy encountered non-positive/non-finite price")
    return price


class MissingPriceState:
    """Retain held-symbol evidence and scalar diagnostics, never historical rows."""

    def __init__(
        self,
        policy: MissingPriceConfig,
        run_id: str,
        saved: dict[str, Any] | None = None,
        *,
        expected_mark: bool = False,
    ) -> None:
        self.policy = policy
        self.run_id = run_id
        self.expected_mark = expected_mark
        saved = saved or {}
        if saved and saved.get("policy_version") != policy.policy_version:
            raise BacktestError("missing-price checkpoint policy identity mismatch")
        self.prices = dict(saved.get("prices", {}))
        self.gaps = dict(saved.get("gaps", {}))
        self.protections = set(saved.get("protections", []))
        self.counts = dict(saved.get("counts", {}))
        self.max_stale_fraction = float(saved.get("max_stale_fraction", 0.0))
        self.max_exit_delay_seconds = float(saved.get("max_exit_delay_seconds", 0.0))
        self.max_stale_exposure = float(saved.get("max_stale_exposure", 0.0))
        self.max_unobservable_seconds = float(saved.get("max_unobservable_seconds", 0.0))
        self.significant = bool(saved.get("significant", False))
        # Slice-local output; the worker publishes and releases it at each chunk.
        self.rows: list[dict[str, Any]] = []

    def record(self, timestamp: datetime, symbol: str, kind: str, **values: Any) -> None:
        row = dict.fromkeys(MISSING_PRICE_SCHEMA)
        row.update(timestamp=timestamp, symbol=symbol, kind=kind, run_id=self.run_id)
        row.update(values)
        identity = {
            key: value.isoformat() if isinstance(value, datetime) else value
            for key, value in row.items()
            if key != "audit_id"
        }
        row["audit_id"] = "gap-" + content_sha256(identity)[:24]
        if row.get("delay_seconds") is not None:
            self.max_exit_delay_seconds = max(self.max_exit_delay_seconds, float(row["delay_seconds"]))
        self.rows.append(row)
        self.counts[kind] = self.counts.get(kind, 0) + 1

    def valuation(
        self,
        symbol: str,
        at: datetime,
        mark: dict | None,
        trade: dict | None,
        *,
        close: bool,
        quantity: float,
        equity: float,
    ) -> float:
        key = "close" if close else "open"
        row, source = (mark, "mark") if mark is not None else (trade, "trade")
        if row is not None:
            price_time = row["close_time"] if close else row["open_time"]
            if price_time > at:
                raise BacktestError("valuation evidence is from the future")
            price = positive_price(row[key])
            self.prices[symbol] = {
                "price": price, "time": price_time.isoformat(), "source": source,
            }
        else:
            previous = self.prices.get(symbol)
            if previous is None:
                raise BacktestError(f"no trusted valuation for held symbol {symbol}")
            price = positive_price(previous["price"])
            price_time = datetime.fromisoformat(previous["time"])
            source = "stale_" + previous["source"]
        stale = (at - price_time).total_seconds()
        if stale < 0:
            raise BacktestError("checkpoint valuation is from the future")
        if row is None or (self.expected_mark and mark is None):
            exposure = abs(quantity * price)
            self.record(
                at, symbol, "valuation_fallback", phase="close" if close else "open",
                source=source, price_time=price_time, price=price, stale_seconds=stale,
                exposure=exposure, equity_fraction=exposure / max(equity, 1e-10),
            )
        return price

    def finish(self, at: datetime, positions: pl.DataFrame, pending: pl.DataFrame) -> None:
        """Qualify terminal holdings without fabricating a close or charging a fee."""
        pending_by_symbol = {row["symbol"]: row for row in pending.to_dicts()}
        for position in positions.to_dicts():
            symbol = str(position["symbol"])
            if symbol not in self.gaps and symbol not in pending_by_symbol:
                continue
            self.significant = True
            evidence = self.prices[symbol]
            price_time = datetime.fromisoformat(evidence["time"])
            intent = pending_by_symbol.get(symbol, {})
            self.record(
                at, symbol, "terminal_open_position", reason="no_real_exit_fill",
                price=evidence["price"], price_time=price_time, source=evidence["source"],
                stale_seconds=(at - price_time).total_seconds(),
                exposure=abs(float(position["quantity"]) * evidence["price"]),
                event_id=intent.get("event_id"), trigger_time=intent.get("trigger_time"),
                planned_fill_time=intent.get("fill_time"),
                delay_seconds=(at-intent["fill_time"]).total_seconds() if intent else None,
            )

    def checkpoint(self, held: set[str]) -> dict[str, Any]:
        return {
            "policy_version": self.policy.policy_version,
            "prices": {symbol: value for symbol, value in self.prices.items() if symbol in held},
            "gaps": {symbol: value for symbol, value in self.gaps.items() if symbol in held},
            "protections": sorted(self.protections & held),
            "counts": dict(self.counts),
            "max_stale_fraction": self.max_stale_fraction,
            "max_stale_exposure": self.max_stale_exposure,
            "max_exit_delay_seconds": self.max_exit_delay_seconds,
            "max_unobservable_seconds": self.max_unobservable_seconds,
            "significant": self.significant,
        }

    @property
    def has_impact(self) -> bool:
        return any(
            count for name, count in self.counts.items()
            if name not in {"position_observations", "affected_position_observations"}
        )

    def summary(self, pending: int, held: int) -> dict[str, Any]:
        limited = bool(
            pending or self.gaps or any(self.counts.get(kind, 0) for kind in (
                "delayed_exit", "risk_unobservable", "risk_window_unobservable", "unconfirmed_funding",
            ))
        )
        classification = (
            "no_missing_price_impact" if not self.has_impact and not pending
            else "significant_impact" if self.significant or pending > 0
            else "missing_price_limited" if limited else "data_warning"
        )
        observations = max(1, self.counts.get("position_observations", 0))
        return {
            "policy_version": self.policy.policy_version,
            "classification": classification,
            "counts": dict(self.counts),
            "max_stale_equity_fraction": self.max_stale_fraction,
            "max_stale_exposure": self.max_stale_exposure,
            "max_exit_delay_seconds": self.max_exit_delay_seconds,
            "max_unobservable_seconds": self.max_unobservable_seconds,
            "pending_exits": pending,
            "open_positions": held,
            "research_status": "completed_with_limitations" if limited else "completed",
            "affected_position_observation_fraction": (
                self.counts.get("affected_position_observations", 0) / observations
            ),
            "fully_implemented_and_enabled": True,
        }

    def frame(self) -> pl.DataFrame:
        return pl.DataFrame(self.rows, schema=MISSING_PRICE_SCHEMA)
