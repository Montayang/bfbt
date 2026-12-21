"""Event-only, one-way isolated USDT margin. No exchange liquidation feed is implied."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from typing import Any

import polars as pl

from bfbt.config.backtest import IsolatedMarginConfig
from bfbt.data.hashing import content_sha256
from bfbt.data.v2_contracts import EventPriority
from bfbt.engine.events import INTENT_SCHEMA, LIQUIDATION
from bfbt.engine.vectorized import BacktestError
from bfbt.portfolio.instructions import IncrementalPositionEngine
from bfbt.risk.state_machine import RISK_EVENT_SCHEMA

DETAIL_SCHEMA = {
    "event_id": pl.String,
    "liquidation_phase": pl.String,
    "liquidation_price": pl.Float64,
    "isolated_collateral": pl.Float64,
    "maintenance_margin": pl.Float64,
    "liquidation_fee": pl.Float64,
    "bankruptcy_offset": pl.Float64,
}
POSITION_FIELDS = {"maintenance_margin": pl.Float64, "liquidation_threshold": pl.Float64}
COST_FIELDS = {"liquidation_fee_cost": pl.Float64, "bankruptcy_offset": pl.Float64}


def liquidation_threshold(quantity: float, entry: float, collateral: float, rate: float) -> float:
    """Solve collateral + q * (mark - entry) = abs(q) * mark * rate."""
    return (quantity * entry - collateral) / (quantity - abs(quantity) * rate)


@dataclass(frozen=True)
class ForcedClose:
    event: pl.DataFrame
    intent: pl.DataFrame
    price: float
    penalty: float


class IsolatedLiquidations:
    """One audit row per transfer. Only aggregate counters cross chunk boundaries."""

    def __init__(self, policy: IsolatedMarginConfig, engine: IncrementalPositionEngine,
                 checkpoint: dict | None):
        self.policy = policy
        self.engine = engine
        self.details: list[dict[str, Any]] = []
        self.state = dict(checkpoint) if checkpoint is not None else {
            "version": policy.version, "liquidations": 0, "liquidation_fees": 0.0,
            "bankruptcy_offsets": 0.0, "next_open": None,
        }
        if (self.state.get("version") != policy.version
                or not isinstance(self.state.get("liquidations"), int)
                or self.state["liquidations"] < 0
                or any(not isfinite(self.state[k]) or self.state[k] < 0
                       for k in ("liquidation_fees", "bankruptcy_offsets"))):
            raise BacktestError("invalid isolated margin checkpoint")

    def observe(self, position: dict, at: datetime, mark: float, phase: str) -> ForcedClose | None:
        symbol = position["symbol"]
        q = position["quantity"]
        entry = position["average_entry_price"]
        locked = position["isolated_collateral"]
        rate = self.policy.maintenance_margin_rate
        level = liquidation_threshold(q, entry, locked, rate)
        if (q > 0 and mark > level) or (q < 0 and mark < level):
            return None
        # The candle only proves a crossing. At an observed discontinuity use
        # the actual mark, never assume a transfer at a skipped threshold.
        price = level if phase == "intrabar" else mark
        run_id = self.engine.run_id
        key = content_sha256([run_id, symbol, at.isoformat(), phase, self.state["liquidations"]])[:24]
        event_id = "liquidation-" + key
        before = self.engine.loss_offsets.get(symbol, 0.0)
        penalty = self.engine.liquidate(symbol, price)
        offset = self.engine.loss_offsets.get(symbol, 0.0) - before
        self.state["liquidations"] += 1
        self.state["liquidation_fees"] += penalty
        self.details.append(dict(event_id=event_id, liquidation_phase=phase,
                                 liquidation_price=price, isolated_collateral=locked,
                                 maintenance_margin=abs(q) * mark * rate,
                                 liquidation_fee=penalty, bankruptcy_offset=offset))
        event = dict(event_id=event_id, evaluation_time=at, trigger_time=at,
                     symbol=symbol, event_type="isolated_liquidation",
                     direction="LONG" if q > 0 else "SHORT", entry_price=entry,
                     trigger_level=level, observed_price=mark,
                     conflict_policy="liquidation_first", action="close", fill_time=at,
                     reason_code=LIQUIDATION, run_id=run_id)
        intent = dict(instruction_id="transfer-" + key, source_event_id=event_id,
                      decision_time=at, fill_time=at, symbol=symbol, side="FLAT",
                      instruction_mode="isolated_liquidation", requested_delta_notional=-q * price,
                      constrained_delta_notional=-q * price, reason_code=LIQUIDATION,
                      priority=int(EventPriority.LIQUIDATION_RESERVED), run_id=run_id)
        return ForcedClose(pl.DataFrame([event], schema=RISK_EVENT_SCHEMA),
                           pl.DataFrame([intent], schema=INTENT_SCHEMA), price, penalty)
