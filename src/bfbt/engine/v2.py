"""A18 correctness-first Event event loop over a bounded DatasetSnapshot slice."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from math import isfinite
from typing import Mapping, Any

import polars as pl

from bfbt.config.backtest import (
    BacktestConfig,
    BacktestPerformanceV2Config,
    PortfolioV2Config,
    RiskV2Config,
)
from bfbt.config.durations import duration_seconds
from bfbt.data.hashing import content_sha256
from bfbt.data.resample import resample_bars
from bfbt.data.v2_contracts import EventPriority, V2ReasonCode
from bfbt.engine.missing_price import MissingPriceState, MISSING_PRICE_SCHEMA, positive_price
from bfbt.engine.costs import fee_rate, slippage_rate
from bfbt.engine.events import (
    ARBITRATION_TRACE_SCHEMA,
    INSTRUCTION_ARTIFACT_SCHEMA,
    LIQUIDATION,
    INTENT_SCHEMA,
    EventArbitrator,
    link_risk_event_fills,
)
from bfbt.engine.isolated import (
    COST_FIELDS, DETAIL_SCHEMA, POSITION_FIELDS, IsolatedLiquidations, liquidation_threshold,
)
from bfbt.engine.execution import adverse_fill_price, fill_time
from bfbt.engine.event_funding import EventFundingLedger, FUNDING_EVENT_SCHEMA, VERSION as FUNDING_VERSION, funding_summary
from bfbt.engine.vectorized import (
    COST_SCHEMA,
    POSITION_SCHEMA,
    RETURN_SCHEMA,
    TARGET_SCHEMA,
    TRADE_SCHEMA,
    BacktestError,
    BacktestResult,
)
from bfbt.portfolio.instructions import (
    IncrementalPositionEngine,
    PositionCheckpoint,
)
from bfbt.risk.state_machine import (
    RISK_EVENT_SCHEMA,
    RiskCheckpoint,
    RiskStateMachine,
)

V2_ENGINE_CODE_VERSION = "a30-engine-v2-carry-forward-valuation"
STRATEGY_EVENT_SCHEMA = {"timestamp": pl.Datetime("ms", "UTC"), "decision_time": pl.Datetime("ms", "UTC"), "symbol": pl.String, "action": pl.String, "reason": pl.String, "strategy_id": pl.String}
UTC_MS = pl.Datetime("ms", "UTC")
EPSILON = 1e-10

POSITION_V2_SCHEMA = {
    **POSITION_SCHEMA,
    "average_entry_price": pl.Float64,
    "used_margin": pl.Float64,
    "available_margin": pl.Float64,
    "consecutive_adds": pl.Int32,
}
EVENT_TRADE_SCHEMA = {
    **TRADE_SCHEMA,
    "cost_booking_time": UTC_MS,
    "fee_amount": pl.Float64,
    "slippage_amount": pl.Float64,
    "liquidation_fee_amount": pl.Float64,
}
LINKED_TRADE_SCHEMA = {
    **EVENT_TRADE_SCHEMA,
    "instruction_id": pl.String,
    "source_event_id": pl.String,
    "priority": pl.Int16,
    "instruction_reason_code": pl.String,
}


@dataclass(frozen=True)
class V2BacktestResult:
    """Economic result plus the Event audit facts published atomically."""

    result: BacktestResult
    position_instructions: pl.DataFrame | pl.LazyFrame
    risk_events: pl.DataFrame | pl.LazyFrame
    linked_trades: pl.DataFrame | pl.LazyFrame
    arbitration_trace: pl.DataFrame | pl.LazyFrame
    audit_result_hash: str
    checkpoint: "V2ExecutionCheckpoint"
    missing_price_events: pl.DataFrame | pl.LazyFrame = field(default_factory=lambda: pl.DataFrame(schema=MISSING_PRICE_SCHEMA))
    funding_events: pl.DataFrame | pl.LazyFrame = field(default_factory=lambda: pl.DataFrame(schema=FUNDING_EVENT_SCHEMA))
    strategy_events: pl.DataFrame | pl.LazyFrame = field(default_factory=lambda: pl.DataFrame(schema=STRATEGY_EVENT_SCHEMA))


@dataclass(frozen=True)
class V2ExecutionCheckpoint:
    """Minimum economic state required to continue at the next time chunk."""

    run_id: str
    position: PositionCheckpoint
    risk: RiskCheckpoint
    sequence: int
    previous_equity: float
    peak_equity: float
    warnings: tuple[str, ...]
    max_position_state_rows_observed: int
    max_risk_state_rows_observed: int
    max_pending_risk_intents_observed: int
    input_trade_bar_rows: int
    input_risk_bar_rows: int
    last_close_marks: dict[str, float]
    missing_price_state: dict | None = None
    strategy_state: dict | None = None
    funding_state: dict | None = None
    isolated_state: dict | None = None


def _frame(
    rows: list[dict[str, object]], schema: Mapping[str, pl.DataType]
) -> pl.DataFrame:
    if not rows:
        return pl.DataFrame(schema=dict(schema))
    return pl.DataFrame(rows, schema=dict(schema)).select(list(schema))


def _concat(
    frames: list[pl.DataFrame], schema: Mapping[str, pl.DataType]
) -> pl.DataFrame:
    useful = [frame for frame in frames if frame.height]
    if not useful:
        return pl.DataFrame(schema=dict(schema))
    return pl.concat(useful, how="vertical").select(list(schema)).cast(dict(schema))


def _collect_bars(
    frame: pl.LazyFrame,
    *,
    dataset_version: str,
    interval: str,
    label: str,
    max_rows: int,
    allow_empty: bool = False,
) -> pl.DataFrame:
    required = {
        "open_time",
        "close_time",
        "symbol",
        "interval",
        "open",
        "high",
        "low",
        "close",
        "is_complete",
        "dataset_version",
    }
    missing = required - set(frame.collect_schema().names())
    if missing:
        raise BacktestError(f"{label} is missing columns: {sorted(missing)}")
    query = frame.filter(
        (pl.col("dataset_version") == dataset_version)
        & (pl.col("interval") == interval)
    ).with_columns(
        pl.col("open_time").cast(UTC_MS),
        pl.col("close_time").cast(UTC_MS),
    )
    row_count = int(query.select(pl.len()).collect(engine="streaming").item())
    if row_count > max_rows:
        raise BacktestError(
            f"{label} rows {row_count} exceed max_input_rows={max_rows}"
        )
    result = query.sort(["open_time", "symbol"]).collect(engine="streaming")
    if not result.height:
        if not allow_empty:
            raise BacktestError(f"{label} has no rows for requested version/interval")
        if frame.select(pl.len()).collect(engine="streaming").item():
            raise BacktestError(f"{label} has rows but no requested dataset identity/interval")
    duplicate = (
        result.group_by(["open_time", "symbol"])
        .len()
        .filter(pl.col("len") > 1)
    )
    if duplicate.height:
        raise BacktestError(f"{label} contains duplicate open_time/symbol rows")
    if result.filter(~pl.col("is_complete")).height:
        raise BacktestError(f"{label} contains incomplete bars")
    invalid = result.filter(
        pl.any_horizontal(*[~pl.col(c).is_finite() | (pl.col(c) <= 0) | pl.col(c).is_null()
                            for c in ("open", "high", "low", "close")])
        | (pl.col("high") < pl.max_horizontal("open", "close"))
        | (pl.col("low") > pl.min_horizontal("open", "close"))
    )
    if invalid.height:
        raise BacktestError(f"{label} contains invalid OHLC prices")
    return result


def _group_bars(
    frame: pl.DataFrame, time_column: str
) -> dict[datetime, dict[str, dict[str, object]]]:
    output: dict[datetime, dict[str, dict[str, object]]] = {}
    for row in frame.to_dicts():
        timestamp = row[time_column]
        assert isinstance(timestamp, datetime)
        output.setdefault(timestamp, {})[str(row["symbol"])] = row
    return output


def _risk_input(
    source: pl.LazyFrame,
    *,
    dataset_name: str,
    source_interval: str,
    risk_interval: str,
    dataset_version: str,
    max_rows: int,
    allow_empty: bool = False,
) -> pl.DataFrame:
    if duration_seconds(risk_interval) == duration_seconds(source_interval):
        return _collect_bars(
            source,
            dataset_version=dataset_version,
            interval=source_interval,
            label=f"{dataset_name} risk bars",
            max_rows=max_rows,
            allow_empty=allow_empty,
        )
    if allow_empty and not source.select(pl.len()).collect(engine="streaming").item():
        return source.limit(0).collect(engine="streaming")
    result = resample_bars(
        source,
        dataset_name=dataset_name,  # type: ignore[arg-type]
        source_interval=source_interval,
        target_interval=risk_interval,
        source_dataset_version=dataset_version,
    )
    return _collect_bars(
        result.frame.filter(pl.col("is_complete")) if allow_empty else result.frame,
        dataset_version=result.dataset_version,
        interval=risk_interval,
        label=f"resampled {dataset_name} risk bars",
        max_rows=max_rows,
        allow_empty=allow_empty,
    )


def _intent_frame(
    instructions: pl.DataFrame,
    *,
    fill_at: datetime,
) -> pl.DataFrame:
    frame = instructions
    for name, expression in (
        ("fill_time", pl.lit(fill_at, dtype=UTC_MS)),
        ("rank_source_time", pl.lit(None, dtype=UTC_MS)),
        ("requested_target_weight", pl.lit(None, dtype=pl.Float64)),
        ("source_event_id", pl.lit(None, dtype=pl.String)),
    ):
        if name not in frame.columns:
            frame = frame.with_columns(expression.alias(name))
    return frame.select(list(INTENT_SCHEMA)).cast(INTENT_SCHEMA)


def _blocked_intent(
    row: dict[str, object],
    *,
    run_id: str,
    fill_at: datetime,
    sizing_mode: str,
    requested_delta: float,
    reason: str,
) -> dict[str, object]:
    decision_time = row["signal_time"]
    assert isinstance(decision_time, datetime)
    symbol = str(row["symbol"])
    identity = {
        "engine": V2_ENGINE_CODE_VERSION,
        "run_id": run_id,
        "decision_time": decision_time.isoformat(),
        "fill_time": fill_at.isoformat(),
        "symbol": symbol,
        "reason": reason,
    }
    return {
        "instruction_id": f"instruction-{content_sha256(identity)[:24]}",
        "decision_time": decision_time,
        "fill_time": fill_at,
        "rank_source_time": row.get("rank_source_time"),
        "symbol": symbol,
        "side": str(row["side"]),
        "instruction_mode": sizing_mode,
        "requested_delta_notional": requested_delta,
        "constrained_delta_notional": requested_delta,
        "requested_target_weight": row.get("target_weight"),
        "source_event_id": None,
        "reason_code": reason,
        "priority": int(EventPriority.SCHEDULED_STRATEGY),
        "run_id": run_id,
    }


def _requested_delta(
    row: dict[str, object],
    *,
    config: BacktestConfig,
    equity: float,
    old_notional: float,
    rolling_margin: float | None = None,
) -> float:
    portfolio = config.portfolio
    risk = config.risk
    assert isinstance(portfolio, PortfolioV2Config)
    assert isinstance(risk, RiskV2Config)
    sizing = portfolio.sizing
    side = str(row["side"])
    if side == "FLAT":
        return -old_notional
    sign = 1.0 if side == "LONG" else -1.0
    if sizing.mode == "target_weight":
        return float(row["target_weight"]) * equity - old_notional
    if sizing.mode == "fixed_margin":
        assert sizing.margin_amount is not None
        return sign * sizing.margin_amount * risk.leverage
    if sizing.mode == "rolling_margin":
        if rolling_margin is None:
            raise BacktestError("rolling sizing state is unavailable")
        return sign * rolling_margin * risk.leverage
    if sizing.mode == "fixed_notional":
        assert sizing.notional_amount is not None
        return sign * sizing.notional_amount
    if sizing.mode == "equity_margin_fraction":
        assert sizing.fraction is not None
        return sign * sizing.fraction * equity * risk.leverage
    if sizing.mode == "equity_fraction":
        assert sizing.fraction is not None
        return sign * sizing.fraction * equity
    assert sizing.fraction is not None
    if abs(old_notional) > EPSILON:
        return sign * sizing.fraction * abs(old_notional)
    return sign * float(sizing.bootstrap_notional_amount or 0.0)


def _json_rows(frame: pl.DataFrame) -> list[dict[str, object]]:
    return [
        {
            name: value.isoformat() if isinstance(value, datetime) else value
            for name, value in row.items()
        }
        for row in frame.to_dicts()
    ]


def v2_engine_run_id(
    *,
    config: BacktestConfig,
    portfolio_version: str,
    bars_dataset_version: str,
    mark_dataset_version: str | None,
    funding_dataset_version: str | None,
    base_interval: str,
    strategy_policy_id: str | None = None,
) -> str:
    identity = {
        "engine": V2_ENGINE_CODE_VERSION,
        "config": config.model_dump(mode="json"),
        "portfolio_version": portfolio_version,
        "bars_dataset_version": bars_dataset_version,
        "mark_dataset_version": mark_dataset_version,
        "funding_dataset_version": funding_dataset_version,
        "base_interval": base_interval,
    }
    if config.execution.funding.enabled:
        identity["funding_contract"] = FUNDING_VERSION
    if strategy_policy_id is not None:
        identity["strategy_policy_id"] = strategy_policy_id
    return f"a20-{content_sha256(identity)[:24]}"


def _run_v2_slice(
    strategy: pl.LazyFrame,
    targets: pl.LazyFrame,
    rankings: pl.LazyFrame,
    trade_bars: pl.LazyFrame,
    mark_bars: pl.LazyFrame | None,
    funding: pl.LazyFrame | None,
    *,
    config: BacktestConfig,
    base_interval: str,
    portfolio_version: str,
    bars_dataset_version: str,
    mark_dataset_version: str | None,
    funding_dataset_version: str | None,
    checkpoint: V2ExecutionCheckpoint | None,
    finalize: bool,
    execution_mode: str,
    slice_start: datetime | None = None,
    slice_end: datetime | None = None,
    strategy_policy: Any = None,
    cancelled=None,
) -> V2BacktestResult:
    """Execute one ordered Event market slice from an optional checkpoint."""

    if config.config_version != "v2":
        raise BacktestError("run_event_backtest requires an Event configuration")
    portfolio = config.portfolio
    risk_config = config.risk
    performance = config.performance
    capital = config.capital
    assert isinstance(portfolio, PortfolioV2Config)
    assert isinstance(risk_config, RiskV2Config)
    assert isinstance(performance, BacktestPerformanceV2Config)
    assert capital is not None
    if capital.margin_model == "isolated" or capital.isolated is not None or risk_config.enforce_liquidation:
        # Catch programmatic model_copy updates which bypass configuration validation.
        if (not capital.isolated or capital.margin_model != "isolated" or not risk_config.enforce_liquidation
                or config.valuation.price != "mark_close"
                or risk_config.leverage * capital.isolated.maintenance_margin_rate >= 1):
            raise BacktestError("inconsistent isolated margin configuration")
    gap_enabled = config.missing_price is not None
    trade = _collect_bars(
        trade_bars,
        dataset_version=bars_dataset_version,
        interval=base_interval,
        label="trade bars",
        max_rows=performance.max_input_rows_per_chunk,
        allow_empty=gap_enabled,
    )
    if config.valuation.price == "mark_close" or (gap_enabled and mark_bars is not None):
        if mark_bars is None or not mark_dataset_version:
            raise BacktestError("mark_close valuation requires versioned mark_bars")
        valuation = _collect_bars(
            mark_bars,
            dataset_version=mark_dataset_version,
            interval=base_interval,
            label="mark bars",
            max_rows=performance.max_input_rows_per_chunk,
            allow_empty=gap_enabled,
        )
    else:
        valuation = trade
    risk_source = mark_bars if risk_config.trigger_price == "mark" else trade_bars
    risk_version = (
        mark_dataset_version
        if risk_config.trigger_price == "mark"
        else bars_dataset_version
    )
    if risk_source is None or not risk_version:
        raise BacktestError("risk trigger source is unavailable")
    risk_bars = _risk_input(
        risk_source,
        dataset_name="mark_bars" if risk_config.trigger_price == "mark" else "bars",
        source_interval=base_interval,
        risk_interval=risk_config.evaluation_interval,
        dataset_version=risk_version,
        max_rows=performance.max_input_rows_per_chunk,
        allow_empty=gap_enabled,
    )
    strategy_frame = (
        strategy.with_columns(pl.col("signal_time").cast(UTC_MS))
        .sort(["signal_time", "symbol"])
        .collect(engine="streaming")
    )
    if not strategy_frame.height and execution_mode == "in_memory_v2" and strategy_policy is None:
        raise BacktestError("Event strategy has no selected rows")
    target_frame = (
        targets.with_columns(
            pl.col("signal_time").cast(UTC_MS),
            pl.lit("").alias("run_id"),
        )
        .select(list(TARGET_SCHEMA))
        .collect(engine="streaming")
    )
    run_id = v2_engine_run_id(
        config=config,
        portfolio_version=portfolio_version,
        bars_dataset_version=bars_dataset_version,
        mark_dataset_version=mark_dataset_version,
        funding_dataset_version=funding_dataset_version,
        base_interval=base_interval,
        strategy_policy_id=strategy_policy.identity if strategy_policy else None,
    )
    if checkpoint is not None and checkpoint.run_id != run_id:
        raise BacktestError("Event checkpoint run_id does not match this execution")
    if strategy_policy is not None:
        strategy_policy.restore(checkpoint.strategy_state if checkpoint else None)
    elif checkpoint is not None and checkpoint.strategy_state is not None:
        raise BacktestError("strategy checkpoint requires its decision policy")
    target_frame = target_frame.with_columns(pl.lit(run_id).alias("run_id"))

    trade_by_open = _group_bars(trade, "open_time")
    valuation_by_open = _group_bars(valuation, "open_time")
    risk_by_close = _group_bars(risk_bars, "close_time")
    strategy_by_fill: dict[datetime, pl.DataFrame] = {}
    for group in strategy_frame.partition_by("signal_time", maintain_order=True):
        signal_at = group.item(0, "signal_time")
        filled_at = fill_time(
            signal_at,
            signal_delay_bars=config.schedule.signal_delay_bars,
            base_interval=base_interval,
        )
        strategy_by_fill[filled_at] = group
    unknown_strategy_fills = set(strategy_by_fill) - set(trade_by_open)
    if unknown_strategy_fills and not gap_enabled:
        raise BacktestError(
            "Event strategy fill times have no trade bar: "
            f"{sorted(unknown_strategy_fills)!r}"
        )


    position_engine = IncrementalPositionEngine(
        sizing=portfolio.sizing,
        constraints=portfolio.constraints,
        holding=portfolio.holding,
        capital=capital,
        leverage=risk_config.leverage,
        fee=config.execution.fee,
        slippage=config.execution.slippage,
        run_id=run_id,
        max_position_state_rows=performance.max_position_state_rows,
        max_pending_instructions=performance.max_pending_instructions,
        checkpoint=checkpoint.position if checkpoint is not None else None,
    )
    if checkpoint and (checkpoint.isolated_state is not None) != (capital.isolated is not None):
        raise BacktestError("checkpoint margin model mismatch")
    isolated = IsolatedLiquidations(
        capital.isolated, position_engine, checkpoint.isolated_state if checkpoint else None
    ) if capital.isolated else None
    risk_engine = RiskStateMachine(
        config=risk_config,
        initial_equity=capital.initial_equity,
        run_id=run_id,
        max_risk_state_rows=performance.max_risk_state_rows,
        max_pending_risk_intents=performance.max_pending_risk_intents,
        checkpoint=checkpoint.risk if checkpoint is not None else None,
        defer_missing_prices=gap_enabled,
    )
    arbitrator = EventArbitrator(
        run_id=run_id,
        max_pending_intents=performance.max_pending_instructions
        + performance.max_pending_risk_intents,
        missing_price_policy=gap_enabled, isolated=bool(isolated),
    )

    trade_rows: list[dict[str, object]] = []
    position_rows: list[dict[str, object]] = []
    cost_rows: list[dict[str, object]] = []
    return_rows: list[dict[str, object]] = []
    instruction_batches: list[pl.DataFrame] = []
    accepted_batches: list[pl.DataFrame] = []
    trace_batches: list[pl.DataFrame] = []
    risk_event_batches: list[pl.DataFrame] = []
    warnings = set(checkpoint.warnings) if checkpoint is not None else set()
    sequence = checkpoint.sequence if checkpoint is not None else 0
    previous_equity = (
        checkpoint.previous_equity
        if checkpoint is not None
        else capital.initial_equity
    )
    peak = (
        checkpoint.peak_equity
        if checkpoint is not None
        else capital.initial_equity
    )
    max_position_rows = (
        checkpoint.max_position_state_rows_observed
        if checkpoint is not None
        else 0
    )
    max_risk_rows = (
        checkpoint.max_risk_state_rows_observed
        if checkpoint is not None
        else 0
    )
    max_pending = (
        checkpoint.max_pending_risk_intents_observed
        if checkpoint is not None
        else 0
    )
    last_close_marks = (
        dict(checkpoint.last_close_marks) if checkpoint is not None else {}
    )

    gap = MissingPriceState(config.missing_price, run_id,
                            checkpoint.missing_price_state if checkpoint else None,
                            expected_mark=config.valuation.price == "mark_close") if gap_enabled else None
    base_delta = timedelta(seconds=duration_seconds(base_interval))
    risk_delta = timedelta(seconds=duration_seconds(risk_config.evaluation_interval))
    clock_start = slice_start or config.run.start
    clock_end = slice_end or config.run.end
    if gap is not None:
        if clock_start is None or clock_end is None:
            raise BacktestError("missing-price policy requires explicit execution start/end")
        base_seconds = int(base_delta.total_seconds())
        risk_seconds = int(risk_delta.total_seconds())
        if (clock_start.tzinfo is None or clock_end.tzinfo is None
                or risk_seconds % base_seconds or clock_start.timestamp() % risk_seconds):
            raise BacktestError("missing-price execution must start on an aligned risk/base clock")
        step_count, remainder = divmod((clock_end - clock_start).total_seconds(), base_delta.total_seconds())
        if remainder or step_count < 1 or step_count > performance.max_input_rows_per_chunk:
            raise BacktestError("missing-price clock exceeds bounded slice budget or is unaligned")
        if any(at < clock_start or at >= clock_end for at in strategy_by_fill):
            raise BacktestError("strategy fill lies outside explicit missing-price execution bounds")
        clock = (clock_start + i * base_delta for i in range(int(step_count)))
    else:
        clock = iter(sorted(trade_by_open))
    funding_ledger = None
    if config.execution.funding.enabled:
        if checkpoint is not None and checkpoint.funding_state is None:
            raise BacktestError("legacy funding checkpoint cannot resume under per-contract semantics")
        funding_start = clock_start if gap_enabled else (slice_start or trade["open_time"].min())
        funding_end = clock_end if gap_enabled else (slice_end or trade["close_time"].max())
        if (not gap_enabled and (trade["open_time"].min() < funding_start
                                 or trade["close_time"].max() > funding_end)):
            raise BacktestError("funding bounds do not cover the actual execution clock")
        funding_ledger = EventFundingLedger(funding, config=config, dataset_version=funding_dataset_version,
            start=funding_start, end=funding_end, state=checkpoint.funding_state if checkpoint else None, run_id=run_id)
        if funding_ledger.policy.event_schedule == "source_events":
            warnings.add("funding_source_completeness:not_independently_verified")
    if (gap is not None and config.execution.funding.enabled
            and (funding is None or not funding_dataset_version)
            and not gap.counts.get("unconfirmed_funding", 0)):
        warnings.add("funding_missing_dataset:unconfirmed")
        gap.record(clock_start, "*", "unconfirmed_funding",
                   reason="missing_dataset_unconfirmed")
    if checkpoint is None and strategy_policy is not None and hasattr(strategy_policy, "on_start"):
        initial_at = clock_start if gap_enabled else min(trade_by_open)
        strategy_policy.on_start(at=initial_at, positions=position_engine.checkpoint().positions,
            account=position_engine.account_snapshot(initial_at, {}), config=config)
    def transfer(position: dict, at: datetime, mark: float, phase: str) -> bool:
        """Force a transfer in economic order, even without a strategy/risk clock tick."""
        nonlocal sequence
        assert isolated is not None
        forced = isolated.observe(position, at, mark, phase)
        if not forced:
            return False
        symbol = position["symbol"]
        cancelled_exit = risk_engine.on_liquidation(symbol, at)
        batch = [forced.intent]
        if cancelled_exit.height:
            batch.append(_intent_frame(cancelled_exit, fill_at=at))
        if phase == "open":
            # Arbitrate the old bucket against all other same-open requests below.
            opening_transfers.extend(batch)
            transfer_prices[symbol] = forced.price
        else:
            outcome = arbitrator.arbitrate(_concat(batch, INTENT_SCHEMA))
            instruction_batches.append(outcome.instructions)
            accepted_batches.append(outcome.accepted_intents)
            trace_batches.append(outcome.trace)
            intent = forced.intent.row(0, named=True)
            delta = intent["constrained_delta_notional"]
            sequence += 1
            trade_rows.append(dict(
                signal_time=at, fill_time=at, symbol=symbol, sequence=sequence,
                side="BUY" if delta > 0 else "SELL", old_weight=-delta / previous_equity,
                target_weight=0.0, filled_weight=0.0, turnover=abs(delta) / previous_equity,
                reference_price=forced.price, fill_price=adverse_fill_price(
                    forced.price, -position["quantity"], slippage_rate(config.execution.slippage)),
                notional=abs(delta), status="FILLED", constraint_flags=LIQUIDATION,
                run_id=run_id, instruction_id=intent["instruction_id"],
            ))
        risk_event_batches.append(forced.event)
        costs = event_costs.setdefault(symbol, {"fee": 0., "slippage": 0., "funding": 0.})
        costs["penalty"] = forced.penalty
        return True

    def check_payment(at: datetime, symbol: str, price: float, source: str) -> bool:
        position = position_engine.isolated_position(symbol)
        return transfer(position, at, price, "funding_" + source)

    def require_mark(symbol: str) -> dict:
        bar = values.get(symbol)
        if not bar or bar["is_complete"] is not True or bar["close_time"] != closed_at:
            raise BacktestError(f"missing complete isolated mark bar for {symbol} at {opened_at}")
        return bar

    for opened_at in clock:
        first_trade = len(trade_rows)
        opening_transfers = []
        transfer_prices = {}
        if cancelled is not None and cancelled(): raise InterruptedError("Event run cancelled; committed chunks preserved")
        market = trade_by_open.get(opened_at, {})
        values = valuation_by_open.get(opened_at, {})
        close_times = {row["close_time"] for row in market.values()}
        if close_times and (len(close_times) != 1 or next(iter(close_times)) != opened_at + base_delta):
            raise BacktestError("one trade snapshot must share base-interval close_time")
        closed_at = opened_at + base_delta
        actual_symbols = set(market)
        real_open_prices = {symbol: positive_price(row["open"]) for symbol, row in market.items()}
        open_marks = dict(real_open_prices)
        close_marks = {symbol: float(row["close"]) for symbol, row in values.items()}
        held = {str(r["symbol"]): r for r in position_engine.checkpoint().positions.to_dicts()}
        held_symbols = set(held)
        missing_open = held_symbols - set(open_marks)
        missing_close = held_symbols - set(close_marks)
        missing_marks = missing_open | missing_close
        if isolated:
            last = isolated.state["next_open"]
            if last is not None and opened_at < datetime.fromisoformat(last):
                raise BacktestError("overlapping isolated execution clock")
            if held and last is not None and last != opened_at.isoformat():
                raise BacktestError("discontinuous isolated mark surveillance clock")
            isolated.state["next_open"] = closed_at.isoformat()
            position_engine.open_valuation = {name: float(row["open"]) for name, row in values.items()}
            for symbol in held_symbols:
                require_mark(symbol)
        if gap is None:
            unavailable = missing_marks - set(last_close_marks)
            if unavailable:
                raise BacktestError("held symbols have neither a current bar nor a prior close: "
                                    f"{sorted(unavailable)}")
            pending_risk_symbols = set(risk_engine.checkpoint().pending_intents["symbol"])
            missing_pending_risk = pending_risk_symbols - actual_symbols
            if missing_pending_risk and not isolated:
                raise BacktestError("due risk exits have no real opening bar: "
                                    f"{sorted(missing_pending_risk)}")
            for symbol in sorted(missing_open):
                open_marks[symbol] = last_close_marks[symbol]
            for symbol in sorted(missing_close):
                close_marks[symbol] = last_close_marks[symbol]
            for symbol in sorted(missing_marks):
                warnings.add(f"valuation_carry_forward:{opened_at.isoformat()}:{symbol}")
        else:
            mark_values = values if mark_bars is not None else {}
            # Keep execution notionals on the real trade open; valuation fallback
            # is only needed here for non-executable held symbols.
            for symbol, position in held.items():
                price = gap.valuation(symbol, opened_at, mark_values.get(symbol), market.get(symbol),
                                      close=False, quantity=float(position["quantity"]), equity=previous_equity)
                if symbol not in open_marks:
                    open_marks[symbol] = price
            pending_before = risk_engine.checkpoint().pending_intents
            for item in pending_before.to_dicts():
                if item["fill_time"] <= opened_at and item["symbol"] not in real_open_prices:
                    gap.record(opened_at, item["symbol"], "exit_waiting", event_id=item["event_id"],
                               planned_fill_time=item["fill_time"], trigger_time=item.get("trigger_time"),
                               delay_seconds=(opened_at-item["fill_time"]).total_seconds(),
                               reason="no_real_trade_open")

        event_costs: dict[str, dict[str, float]] = {}
        pre_open_funding = 0.
        if funding_ledger:
            # Boundary settlement precedes same-time opening/risk instructions.
            pre_open_funding = funding_ledger.settle(opened_at,
                position_engine.checkpoint().positions.to_dicts(), position_engine.apply_cashflow, event_costs, gap=gap)
        if isolated:
            for position in position_engine.checkpoint().positions.to_dicts():
                transfer(position, opened_at, require_mark(position["symbol"])["open"], "open")
            if gap is None and missing_pending_risk - transfer_prices.keys():
                raise BacktestError("due risk exits have no real opening bar")
        positions_at_open = position_engine.position_snapshot(opened_at, open_marks)
        risk_fill = risk_engine.drain_due(
            open_time=opened_at,
            opening_prices=real_open_prices if gap else open_marks,
            positions=positions_at_open,
        )
        if gap is not None:
            pending_origins = {row["event_id"]: row for row in pending_before.to_dicts()}
            for item in risk_fill.instructions.to_dicts():
                if item["decision_time"] < opened_at:
                    gap.record(opened_at, item["symbol"], "delayed_exit", event_id=item["source_event_id"],
                               planned_fill_time=item["decision_time"], actual_fill_time=opened_at,
                               trigger_time=pending_origins[item["source_event_id"]].get("trigger_time"),
                               delay_seconds=(opened_at-item["decision_time"]).total_seconds(),
                               price=item["reference_price"], source="trade_open", price_time=opened_at,
                               reason="first_real_executable_open")
        risk_intents = _intent_frame(risk_fill.instructions, fill_at=opened_at)
        risk_symbols = set(risk_intents["symbol"]) | set(transfer_prices)
        if risk_intents.height:
            position_engine.apply_external_deltas(
                risk_intents,
                timestamp=opened_at,
                marks=open_marks,
            )

        scheduled = strategy_by_fill.get(opened_at)
        depleted = bool(isolated) and position_engine.account_snapshot(opened_at, open_marks).equity == 0
        if strategy_policy is not None and not depleted:
            if getattr(strategy_policy, "requires_trade_open_evidence", False):
                entry_protected = gap is not None and any(
                    (opened_at-datetime.fromisoformat(since)).total_seconds() >
                    max(config.missing_price.protection_after_seconds, base_delta.total_seconds())
                    for since in gap.gaps.values())
                entry_symbols = set()
                if not entry_protected and scheduled is not None:
                    for symbol in set(scheduled["symbol"]):
                        if symbol in actual_symbols and symbol not in risk_symbols and risk_engine.reentry_decision(symbol, scheduled_rebalance=True).allowed:
                            entry_symbols.add(symbol)
                strategy_policy.set_trade_open_symbols(actual_symbols, entry_symbols)
            scheduled = strategy_policy.decide(
                opened_at=opened_at, scheduled=scheduled,
                positions=position_engine.checkpoint().positions,
                account=position_engine.account_snapshot(opened_at, open_marks),
                marks=open_marks,
                pending_symbols=set(risk_engine.checkpoint().pending_intents["symbol"]), config=config)
        blocked_rows: list[dict[str, object]] = []
        strategy_intents = pl.DataFrame(schema=INTENT_SCHEMA)
        if depleted:
            scheduled = None
        if scheduled is not None and scheduled.height:
            candidate = scheduled
            if portfolio.sizing.mode == "target_weight":
                held = set(position_engine.checkpoint().positions["symbol"])
                chosen = set(candidate["symbol"])
                missing_targets = sorted(held - chosen)
                if missing_targets:
                    synthetic = pl.DataFrame(
                        {
                            "signal_time": [candidate.item(0, "signal_time")]
                            * len(missing_targets),
                            "rank_source_time": [None] * len(missing_targets),
                            "symbol": missing_targets,
                            "side": ["LONG"] * len(missing_targets),
                            "target_weight": [0.0] * len(missing_targets),
                        }
                    ).with_columns(
                        pl.col("signal_time").cast(UTC_MS),
                        pl.col("rank_source_time").cast(UTC_MS),
                    )
                    candidate = pl.concat(
                        [candidate, synthetic], how="diagonal_relaxed"
                    ).sort("symbol")
            allowed_rows: list[dict[str, object]] = []
            account_at_open = position_engine.account_snapshot(opened_at, open_marks)
            old_notionals = {
                str(row["symbol"]): float(row["quantity"])
                * open_marks[str(row["symbol"])]
                for row in position_engine.checkpoint().positions.to_dicts()
            }
            for row in candidate.to_dicts():
                symbol = str(row["symbol"])
                closing_target = (gap is not None and str(row["side"]) == "FLAT") or (
                    portfolio.sizing.mode == "target_weight"
                    and abs(float(row.get("target_weight") or 0.0)) <= EPSILON
                )
                decision = risk_engine.reentry_decision(
                    symbol, scheduled_rebalance=True
                )
                missing_execution_bar = symbol not in actual_symbols
                old = old_notionals.get(symbol, 0.0)
                delta = _requested_delta(row, config=config, equity=account_at_open.equity,
                                         old_notional=old, rolling_margin=position_engine.checkpoint().rolling_margin)
                reduction = old * delta < 0
                # Reversals may retain only their closing leg; never replay an expired entry.
                if portfolio.sizing.mode != "target_weight" and str(row["side"]) != "FLAT":
                    reduction = reduction and portfolio.sizing.reverse_policy == "flatten_then_open"
                protected = gap is not None and any(
                    (opened_at-datetime.fromisoformat(since)).total_seconds() >
                    max(config.missing_price.protection_after_seconds, base_delta.total_seconds())
                    for since in gap.gaps.values())
                if gap is not None and missing_execution_bar:
                    gap.record(opened_at, symbol, "skipped_instruction", reason="no_real_trade_open",
                               planned_fill_time=opened_at, trigger_time=row["signal_time"])
                    if reduction and abs(old) > EPSILON:
                        before = risk_engine.checkpoint().pending_intents.filter(pl.col("symbol") == symbol)
                        events = risk_engine.queue_missing_exit(
                            symbol=symbol, direction="LONG" if old > 0 else "SHORT",
                            planned_time=opened_at, trigger_time=row["signal_time"],
                            fraction=min(1.0, abs(delta / old)))
                        if before.height and min(1.0, abs(delta / old)) > float(before.item(0, "reduce_fraction")):
                            gap.record(opened_at, symbol, "exit_escalation",
                                       event_id=before.item(0, "event_id"), trigger_time=row["signal_time"],
                                       reason="delayed_strategy_exit")
                        risk_event_batches.append(events)
                blocked = missing_execution_bar or symbol in risk_symbols or (protected and not reduction) or (
                    not decision.allowed and not closing_target
                )
                if blocked:
                    reason = (
                        V2ReasonCode.END_OF_DATA_UNFILLED.value
                        if missing_execution_bar
                        else (
                            V2ReasonCode.SUPPRESSED_BY_HIGHER_PRIORITY.value
                            if symbol in risk_symbols
                            else V2ReasonCode.COOLDOWN_ACTIVE.value
                        )
                    )
                    blocked_row = _blocked_intent(
                        row,
                        run_id=run_id,
                        fill_at=opened_at,
                        sizing_mode=portfolio.sizing.mode,
                        requested_delta=_requested_delta(
                            row,
                            config=config,
                            equity=account_at_open.equity,
                            old_notional=old_notionals.get(symbol, 0.0),
                            rolling_margin=position_engine.checkpoint().rolling_margin,
                        ),
                        reason=reason,
                    )
                    if missing_execution_bar:
                        blocked_row["constrained_delta_notional"] = 0.0
                    blocked_rows.append(blocked_row)
                else:
                    if protected and reduction and abs(delta) > abs(old):
                        row = {**row, "side": "FLAT"}
                    allowed_rows.append(row)
            if allowed_rows:
                allowed = pl.DataFrame(allowed_rows)
                decision_at = allowed.item(0, "signal_time")
                batch = position_engine.process(
                    allowed,
                    decision_time=decision_at,
                    marks=open_marks,
                )
                strategy_intents = _intent_frame(
                    batch.instructions, fill_at=opened_at
                )
        blocked_intents = _frame(blocked_rows, INTENT_SCHEMA)
        intents = _concat(
            [*opening_transfers, risk_intents, strategy_intents, blocked_intents], INTENT_SCHEMA
        )
        if intents.height:
            arbitration = arbitrator.arbitrate(
                intents,
                cooldown_symbols={
                    str(row["symbol"])
                    for row in blocked_rows
                    if row["reason_code"] == V2ReasonCode.COOLDOWN_ACTIVE.value
                },
            )
            instruction_batches.append(arbitration.instructions)
            accepted_batches.append(arbitration.accepted_intents)
            trace_batches.append(arbitration.trace)
            end_positions = position_engine.position_snapshot(opened_at, open_marks)
            post_notional = {
                str(row["symbol"]): float(row["signed_notional"])
                for row in end_positions.to_dicts()
            }
            for intent in arbitration.accepted_intents.to_dicts():
                delta = float(intent["constrained_delta_notional"] or 0.0)
                if abs(delta) <= EPSILON and intent["reason_code"] != LIQUIDATION:
                    continue
                symbol = str(intent["symbol"])
                reference = transfer_prices.get(symbol, open_marks[symbol])
                start_equity = max(previous_equity, EPSILON)
                post = post_notional.get(symbol, 0.0)
                sequence += 1
                trade_rows.append(
                    {
                        "signal_time": intent["decision_time"],
                        "fill_time": opened_at,
                        "symbol": symbol,
                        "sequence": sequence,
                        "side": "BUY" if delta > 0 else "SELL",
                        "old_weight": (post - delta) / start_equity,
                        "target_weight": post / start_equity,
                        "filled_weight": post / start_equity,
                        "turnover": abs(delta) / start_equity,
                        "reference_price": reference,
                        "fill_price": adverse_fill_price(
                            reference,
                            delta / reference,
                            slippage_rate(config.execution.slippage),
                        ),
                        "notional": abs(delta),
                        "status": "FILLED",
                        "constraint_flags": str(intent["reason_code"]),
                        "run_id": run_id,
                        "instruction_id": intent["instruction_id"],
                        "source_event_id": intent["source_event_id"],
                        "priority": intent["priority"],
                        "instruction_reason_code": intent["reason_code"],
                    }
                )

        if isolated:
            position_engine.open_valuation.clear()
            for position in position_engine.checkpoint().positions.to_dicts():
                transfer(position, opened_at, require_mark(position["symbol"])["open"], "post_fill")
        if gap is not None:
            for position in position_engine.checkpoint().positions.to_dicts():
                symbol = str(position["symbol"])
                close_marks[symbol] = gap.valuation(
                    symbol, closed_at, mark_values.get(symbol), market.get(symbol), close=True,
                    quantity=float(position["quantity"]), equity=previous_equity)
        funding_total = pre_open_funding
        if funding_ledger:
            funding_positions = position_engine.checkpoint().positions.to_dicts()
            funding_marks = values if mark_bars is not None and (gap_enabled or config.valuation.price == "mark_close") else {}
            funding_ledger.prices(opened_at, funding_positions, market, funding_marks)
            funding_total += funding_ledger.settle(closed_at-timedelta(microseconds=1), funding_positions,
                position_engine.apply_cashflow, event_costs, gap=gap,
                after_payment=check_payment if isolated else None)
        if isolated:
            # Intra-candle ordering is unknowable from OHLC. Exact interior payments
            # precede the range test. Boundary funding cannot rescue a prior crossing.
            for position in position_engine.checkpoint().positions.to_dicts():
                bar = require_mark(position["symbol"])
                extreme = bar["low" if position["quantity"] > 0 else "high"]
                transfer(position, closed_at, extreme, "intrabar")
        if funding_ledger:
            funding_positions = position_engine.checkpoint().positions.to_dicts()
            funding_ledger.prices(closed_at, funding_positions, market, funding_marks, close=True)
            funding_total += funding_ledger.settle(closed_at, funding_positions,
                position_engine.apply_cashflow, event_costs, gap=gap,
                after_payment=check_payment if isolated else None)

        account = position_engine.account_snapshot(closed_at, close_marks)
        if not isfinite(account.equity) or account.equity < 0 or (account.equity == 0 and not isolated):
            raise BacktestError("Event equity became non-positive or non-finite")
        positions = position_engine.position_snapshot(closed_at, close_marks)
        if gap is not None:
            current_held = position_engine.checkpoint().positions.to_dicts()
            total_stale = 0.0
            threshold = max(config.missing_price.protection_after_seconds, int(base_delta.total_seconds()))
            for pos in current_held:
                symbol = str(pos["symbol"])
                cached = gap.prices[symbol]
                age = (closed_at - datetime.fromisoformat(cached["time"])).total_seconds()
                if age > 0:
                    total_stale += abs(float(pos["quantity"]) * close_marks[symbol])
                observed = symbol in risk_by_close.get(closed_at, {})
                # Only judge a risk observation on its own clock; every base
                # trade bar is also required for executable-price observability.
                risk_due = int((closed_at-clock_start).total_seconds()) % int(risk_delta.total_seconds()) == 0
                source_observed = symbol in (mark_values if risk_config.trigger_price == "mark" else market)
                unavailable = symbol not in market or not source_observed
                if risk_due and not observed and not unavailable:
                    gap.record(closed_at, symbol, "risk_window_unobservable",
                               exposure=abs(float(pos["quantity"]) * close_marks[symbol]),
                               reason="incomplete_configured_risk_window")
                gap.counts["position_observations"] = gap.counts.get("position_observations", 0) + 1
                affected = (unavailable or (risk_due and not observed)
                            or (config.valuation.price == "mark_close" and symbol not in mark_values))
                if affected:
                    gap.counts["affected_position_observations"] = gap.counts.get("affected_position_observations", 0) + 1
                if unavailable:
                    since = gap.gaps.setdefault(symbol, opened_at.isoformat())
                    elapsed = (closed_at-datetime.fromisoformat(since)).total_seconds()
                    gap.max_unobservable_seconds = max(gap.max_unobservable_seconds, elapsed)
                    gap.record(closed_at, symbol, "risk_unobservable", stale_seconds=elapsed,
                               exposure=abs(float(pos["quantity"])*close_marks[symbol]),
                               reason="missing_execution_or_configured_risk_input")
                    if elapsed > threshold:
                        events = risk_engine.queue_missing_exit(symbol=symbol,
                            direction="LONG" if float(pos["quantity"]) > 0 else "SHORT",
                            planned_time=closed_at, trigger_time=closed_at, protection=True)
                        if symbol not in gap.protections:
                            gap.protections.add(symbol)
                            gap.significant = True
                            pending = risk_engine.checkpoint().pending_intents.filter(pl.col("symbol") == symbol)
                            gap.record(closed_at, symbol, "protection_exit", event_id=pending.item(0, "event_id"),
                                       trigger_time=closed_at, planned_fill_time=closed_at, reason="data_gap_exit")
                        risk_event_batches.append(events)
                    if elapsed > config.missing_price.significant_unobservable_seconds:
                        gap.significant = True
                else:
                    gap.gaps.pop(symbol, None)
                    gap.protections.discard(symbol)
            gap.max_stale_exposure = max(gap.max_stale_exposure, total_stale)
            gap.max_stale_fraction = max(gap.max_stale_fraction, total_stale/max(account.equity, EPSILON))
            if total_stale/max(account.equity, EPSILON) > config.missing_price.significant_stale_equity_fraction:
                gap.significant = True
        risk_snapshot = risk_by_close.get(closed_at)
        risk_due = gap is not None and int((closed_at-clock_start).total_seconds()) % int(risk_delta.total_seconds()) == 0
        if risk_snapshot is not None or risk_due:
            risk_snapshot = risk_snapshot or {}
            risk_rows = list(risk_snapshot.values())
            risk_symbols_available = set(risk_snapshot)
            missing_risk = set(positions["symbol"]) - risk_symbols_available
            if missing_risk and gap is None:
                template = dict(risk_rows[0])
                for symbol in sorted(missing_risk):
                    stale = close_marks[symbol]
                    synthetic = dict(template)
                    synthetic.update(
                        {
                            "symbol": symbol,
                            "open": stale,
                            "high": stale,
                            "low": stale,
                            "close": stale,
                            "is_complete": True,
                        }
                    )
                    risk_rows.append(synthetic)
            risk_frame = pl.DataFrame(risk_rows) if risk_rows else pl.DataFrame(schema=risk_bars.schema)
            risk_evaluation = risk_engine.evaluate(
                risk_frame,
                positions,
                equity=account.equity,
                price_source=risk_config.trigger_price,
                clock=(closed_at-risk_delta, closed_at) if gap else None,
            )
            risk_event_batches.append(risk_evaluation.events)
            if gap is not None:
                for merged in risk_engine.merged_diagnostics:
                    gap.record(closed_at, str(merged["symbol"]), "exit_escalation",
                               event_id=merged["event_id"], trigger_time=merged["trigger_time"],
                               reason=str(merged["reason"]))
            max_risk_rows = max(
                max_risk_rows, risk_evaluation.checkpoint.risk_state_rows
            )
            max_pending = max(
                max_pending, risk_evaluation.checkpoint.pending_intent_rows
            )
            if risk_config.fill_model == "same_bar_trigger":
                same_bar_fill = risk_engine.drain_due(
                    open_time=closed_at,
                    opening_prices=({symbol: float(row["close"]) for symbol, row in market.items()
                                     if symbol in risk_snapshot} if gap else close_marks),
                    positions=positions,
                    same_bar_only=gap is not None,
                )
                same_bar_intents = _intent_frame(
                    same_bar_fill.instructions, fill_at=closed_at
                )
                if same_bar_intents.height:
                    reference_prices = {
                        str(row["symbol"]): float(row["reference_price"])
                        for row in same_bar_fill.instructions.to_dicts()
                    }
                    arbitration = arbitrator.arbitrate(same_bar_intents)
                    execution_marks = dict(close_marks)
                    execution_marks.update(reference_prices)
                    position_engine.apply_external_deltas(
                        arbitration.accepted_intents,
                        timestamp=closed_at,
                        marks=execution_marks,
                    )
                    instruction_batches.append(arbitration.instructions)
                    accepted_batches.append(arbitration.accepted_intents)
                    trace_batches.append(arbitration.trace)
                    end_positions = position_engine.position_snapshot(
                        closed_at, close_marks
                    )
                    post_notional = {
                        str(row["symbol"]): float(row["signed_notional"])
                        for row in end_positions.to_dicts()
                    }
                    for intent in arbitration.accepted_intents.to_dicts():
                        delta = float(
                            intent["constrained_delta_notional"] or 0.0
                        )
                        if abs(delta) <= EPSILON:
                            continue
                        symbol = str(intent["symbol"])
                        reference_price = reference_prices[symbol]
                        post = post_notional.get(symbol, 0.0)
                        sequence += 1
                        trade_rows.append(
                            {
                                "signal_time": intent["decision_time"],
                                "fill_time": closed_at,
                                "symbol": symbol,
                                "sequence": sequence,
                                "side": "BUY" if delta > 0 else "SELL",
                                "old_weight": (
                                    post - delta
                                ) / max(previous_equity, EPSILON),
                                "target_weight": post
                                / max(previous_equity, EPSILON),
                                "filled_weight": post
                                / max(previous_equity, EPSILON),
                                "turnover": abs(delta)
                                / max(previous_equity, EPSILON),
                                "reference_price": reference_price,
                                "fill_price": adverse_fill_price(
                                    reference_price,
                                    delta / reference_price,
                                    slippage_rate(config.execution.slippage),
                                ),
                                "notional": abs(delta),
                                "status": "FILLED",
                                "constraint_flags": str(
                                    intent["reason_code"]
                                ),
                                "run_id": run_id,
                                "instruction_id": intent["instruction_id"],
                                "source_event_id": intent["source_event_id"],
                                "priority": intent["priority"],
                                "instruction_reason_code": intent[
                                    "reason_code"
                                ],
                            }
                        )
                    account = position_engine.account_snapshot(
                        closed_at, close_marks
                    )
                    positions = position_engine.position_snapshot(
                        closed_at, close_marks
                    )
        if funding_ledger:
            funding_ledger.finish_bar(closed_at, position_engine.checkpoint().positions.to_dicts())
        # The previous close and this open share a clock label. Charge only new
        # sequence rows, preserving both fill time and the actual ledger boundary.
        for row in trade_rows[first_trade:]:
            costs = event_costs.setdefault(row["symbol"], {"fee": 0., "slippage": 0., "funding": 0.})
            extra = costs["penalty"] if row["constraint_flags"] == LIQUIDATION else 0.0
            fee = row["notional"] * fee_rate(config.execution.fee) + extra
            slip = row["notional"] * slippage_rate(config.execution.slippage)
            costs["fee"] += fee
            costs["slippage"] += slip
            row.update(cost_booking_time=closed_at, fee_amount=fee, slippage_amount=slip,
                       liquidation_fee_amount=extra)
        peak = max(peak, account.equity)
        fee_total = sum(value["fee"] for value in event_costs.values())
        slip_total = sum(value["slippage"] for value in event_costs.values())
        if isolated:
            for symbol, amount in position_engine.loss_offsets.items():
                event_costs[symbol]["offset"] = amount
                isolated.state["bankruptcy_offsets"] += amount
            position_engine.loss_offsets.clear()
            if not account.equity:
                warnings.add("isolated_account_depleted")
        basis = previous_equity or 1.0
        net_return = account.equity / basis - 1.0 if previous_equity else 0.0
        gross_return = (
            net_return
            + fee_total / basis
            + slip_total / basis
            - funding_total / basis
        )
        for row in positions.to_dicts():
            symbol = str(row["symbol"])
            signed_notional = float(row["signed_notional"])
            position_rows.append(
                {
                    "timestamp": closed_at,
                    "symbol": symbol,
                    "quantity": row["quantity"],
                    "signed_notional": signed_notional,
                    "target_weight": 0.0,
                    "actual_weight": signed_notional / (account.equity or 1.0),
                    "mark_price": close_marks[symbol],
                    "unrealized_pnl": row["unrealized_pnl"],
                    "run_id": run_id,
                    "average_entry_price": row["average_entry_price"],
                    "used_margin": row["used_margin"],
                    **({
                        "maintenance_margin": abs(signed_notional) * isolated.policy.maintenance_margin_rate,
                        "liquidation_threshold": liquidation_threshold(
                            row["quantity"], row["average_entry_price"], row["used_margin"],
                            isolated.policy.maintenance_margin_rate),
                    } if isolated else {}),
                    "available_margin": account.available_margin,
                    "consecutive_adds": row["consecutive_adds"],
                }
            )
        for symbol, values_for_symbol in sorted(event_costs.items()):
            cost_rows.append(
                {
                    "timestamp": closed_at,
                    "symbol": symbol,
                    "fee_cost": values_for_symbol["fee"] / basis,
                    "slippage_cost": values_for_symbol["slippage"] / basis,
                    "funding_cashflow": values_for_symbol["funding"] / basis,
                    **({"liquidation_fee_cost": values_for_symbol.get("penalty", 0.) / basis,
                        "bankruptcy_offset": values_for_symbol.get("offset", 0.) / basis} if isolated else {}),
                    "total_cost": (
                        values_for_symbol["fee"]
                        + values_for_symbol["slippage"]
                        - values_for_symbol["funding"]
                    )
                    / basis,
                    "run_id": run_id,
                }
            )
        return_rows.append(
            {
                "timestamp": closed_at,
                "gross_price_return": gross_return,
                "fee_cost": fee_total / basis,
                "slippage_cost": slip_total / basis,
                "funding_return": funding_total / basis,
                **({"liquidation_fee_cost": sum(c.get("penalty", 0.) for c in event_costs.values()) / basis,
                    "bankruptcy_offset": sum(c.get("offset", 0.) for c in event_costs.values()) / basis,
                    "starting_equity": previous_equity} if isolated else {}),
                "net_return": net_return,
                "equity": account.equity,
                "drawdown": account.equity / peak - 1.0,
                "gross_exposure": account.gross_notional / (account.equity or 1.0),
                "net_exposure": account.net_notional / (account.equity or 1.0),
                "turnover": sum(float(row["notional"]) for row in trade_rows[first_trade:]) / basis,
                "run_id": run_id,
            }
        )
        max_position_rows = max(
            max_position_rows, position_engine.checkpoint().position_state_rows
        )
        max_pending = max(max_pending, risk_engine.checkpoint().pending_intent_rows)
        if strategy_policy is not None:
            strategy_policy.observe(closed_at, position_engine.checkpoint().positions, entry_time=opened_at)
            if hasattr(strategy_policy, "on_close"):
                strategy_policy.on_close(closed_at=closed_at,
                    positions=position_engine.checkpoint().positions, account=account, marks=close_marks,
                    pending_symbols=set(risk_engine.checkpoint().pending_intents["symbol"]), config=config,
                    execution_costs={"fee":fee_total,"slippage":slip_total,"funding_cashflow":funding_total})
        previous_equity = account.equity
        if gap is not None:
            live = set(position_engine.checkpoint().positions["symbol"])
            gap.gaps = {symbol: value for symbol, value in gap.gaps.items() if symbol in live}
        last_close_marks.update(
            {
                symbol: float(row["close"])
                for symbol, row in values.items()
            }
        )
        current_symbols = set(position_engine.checkpoint().positions["symbol"])
        last_close_marks = {
            symbol: last_close_marks[symbol]
            for symbol in sorted(current_symbols)
            if symbol in last_close_marks
        }

    instructions = _concat(
        instruction_batches, INSTRUCTION_ARTIFACT_SCHEMA
    )
    accepted = _concat(accepted_batches, INTENT_SCHEMA)
    traces = _concat(trace_batches, ARBITRATION_TRACE_SCHEMA)
    expected_end = slice_end or (config.run.end if finalize else None)
    if isolated and expected_end and last_close_marks and (
        datetime.fromisoformat(isolated.state["next_open"]) < expected_end
        or (slice_end is not None and isolated.state["next_open"] != slice_end.isoformat())
    ):
        raise BacktestError("incomplete isolated mark surveillance at end of slice")
    trades = _frame(trade_rows, {**EVENT_TRADE_SCHEMA, "instruction_id": pl.String}
                    if isolated else EVENT_TRADE_SCHEMA)
    linked = arbitrator.link_trades(trades, accepted).trades
    risk_checkpoint = risk_engine.checkpoint()
    if finalize and risk_checkpoint.evaluation_count == 0:
        raise BacktestError("no complete Event risk-clock snapshot was evaluated")
    risk_events = _concat(risk_event_batches, RISK_EVENT_SCHEMA)
    terminal_risk = (
        risk_engine.finish()
        if finalize
        else pl.DataFrame(schema=RISK_EVENT_SCHEMA)
    )
    if terminal_risk.height:
        terminal_ids = terminal_risk["event_id"].unique().to_list()
        risk_events = risk_events.with_columns(
            pl.when(pl.col("event_id").is_in(terminal_ids))
            .then(pl.lit(None, dtype=UTC_MS))
            .otherwise(pl.col("fill_time"))
            .alias("fill_time"),
            pl.when(pl.col("event_id").is_in(terminal_ids))
            .then(pl.lit(V2ReasonCode.END_OF_DATA_UNFILLED.value))
            .otherwise(pl.col("reason_code"))
            .alias("reason_code"),
        )
        warnings.add(f"risk_end_of_data_unfilled:{terminal_risk.height}")
    if finalize and risk_events.height:
        risk_events = link_risk_event_fills(
            risk_events,
            linked,
            run_id=run_id,
            position_instructions=instructions,
        )

    if isolated:
        risk_events = risk_events.join(_frame(isolated.details, DETAIL_SCHEMA), on="event_id", how="left")
        if isolated.state["liquidations"]:
            warnings.add("isolated_liquidation")
        if isolated.state["bankruptcy_offsets"]:
            warnings.add("isolated_bankruptcy_offset")
    positions_result = _frame(position_rows, {**POSITION_V2_SCHEMA, **POSITION_FIELDS} if isolated else POSITION_V2_SCHEMA)
    costs_result = _frame(cost_rows, {**COST_SCHEMA, **COST_FIELDS} if isolated else COST_SCHEMA)
    returns_result = _frame(return_rows, {**RETURN_SCHEMA, **COST_FIELDS, "starting_equity": pl.Float64} if isolated else RETURN_SCHEMA)
    gap_summary = None
    if gap is not None:
        pending_count = risk_checkpoint.pending_intent_rows
        held_count = position_engine.checkpoint().position_state_rows
        if finalize:
            gap.finish(clock_end, position_engine.checkpoint().positions, risk_checkpoint.pending_intents)
        gap_summary = gap.summary(pending_count, held_count)
        if gap.has_impact:
            warnings.add("missing_price_policy:" + gap_summary["classification"])
    if funding_ledger:
        if funding_ledger.state["missing_obligations"]:
            warnings.add("funding_source_obligations:missing_events")
        if funding_ledger.state["unconfirmed_events"]:
            warnings.add("funding_unconfirmed:known_event_fee_excluded")
        if funding_ledger.state["estimated_price_events"]:
            warnings.add("funding_estimated_prices:causal")
    result_payload = {
        "run_id": run_id,
        "targets": _json_rows(target_frame),
        "trades": _json_rows(linked),
        "positions": _json_rows(positions_result),
        "costs": _json_rows(costs_result),
        "returns": _json_rows(returns_result),
        "warnings": sorted(warnings),
    }
    result_hash = content_sha256(result_payload)
    audit_payload = {
        "instructions": _json_rows(instructions),
        "risk_events": _json_rows(risk_events),
        "trades": _json_rows(linked),
        "trace": _json_rows(traces),
    }
    if strategy_policy is not None:
        audit_payload["strategy_events"] = _json_rows(strategy_policy.frame())
    if funding_ledger:
        audit_payload["funding_events"] = _json_rows(funding_ledger.frame())
    if gap is not None:
        audit_payload["missing_price_events"] = _json_rows(gap.frame())
    cumulative_trade_rows = (
        (checkpoint.input_trade_bar_rows if checkpoint is not None else 0)
        + trade.height
    )
    cumulative_risk_rows = (
        (checkpoint.input_risk_bar_rows if checkpoint is not None else 0)
        + risk_bars.height
    )
    diagnostics = {
        "max_position_state_rows_observed": max_position_rows,
        "max_risk_state_rows_observed": max_risk_rows,
        "max_pending_risk_intents_observed": max_pending,
        "input_trade_bar_rows": cumulative_trade_rows,
        "input_risk_bar_rows": cumulative_risk_rows,
    }
    if isolated:
        diagnostics["isolated_margin"] = isolated.state
    if funding_ledger:
        diagnostics["funding"] = funding_summary(funding_ledger.state, funding_ledger.policy)
    if gap_summary is not None:
        diagnostics["missing_price"] = gap_summary
    execution_checkpoint = V2ExecutionCheckpoint(
        run_id=run_id,
        position=position_engine.checkpoint(),
        risk=risk_checkpoint,
        sequence=sequence,
        previous_equity=previous_equity,
        peak_equity=peak,
        warnings=tuple(sorted(warnings)),
        max_position_state_rows_observed=max_position_rows,
        max_risk_state_rows_observed=max_risk_rows,
        max_pending_risk_intents_observed=max_pending,
        input_trade_bar_rows=cumulative_trade_rows,
        input_risk_bar_rows=cumulative_risk_rows,
        last_close_marks=last_close_marks,
        isolated_state=isolated.state if isolated else None,
        funding_state=funding_ledger.state if funding_ledger else None,
        strategy_state=strategy_policy.checkpoint() if strategy_policy else None,
        missing_price_state=gap.checkpoint(set(position_engine.checkpoint().positions["symbol"])) if gap else None,
    )
    result = BacktestResult(
        run_id=run_id,
        result_hash=result_hash,
        targets=target_frame.lazy(),
        trades=linked.lazy(),
        positions=positions_result.lazy(),
        costs=costs_result.lazy(),
        returns=returns_result.lazy(),
        warnings=tuple(sorted(warnings)),
        diagnostics=diagnostics,
        execution_mode=execution_mode,
    )
    return V2BacktestResult(
        result=result,
        position_instructions=instructions,
        risk_events=risk_events,
        linked_trades=linked,
        arbitration_trace=traces,
        audit_result_hash=content_sha256(audit_payload),
        checkpoint=execution_checkpoint,
        funding_events=funding_ledger.frame() if funding_ledger else pl.DataFrame(schema=FUNDING_EVENT_SCHEMA),
        strategy_events=strategy_policy.frame() if strategy_policy else pl.DataFrame(schema=STRATEGY_EVENT_SCHEMA),
        missing_price_events=gap.frame() if gap else pl.DataFrame(schema=MISSING_PRICE_SCHEMA),
    )


def run_v2_backtest(
    strategy: pl.LazyFrame,
    targets: pl.LazyFrame,
    rankings: pl.LazyFrame,
    trade_bars: pl.LazyFrame,
    mark_bars: pl.LazyFrame | None,
    funding: pl.LazyFrame | None,
    *,
    config: BacktestConfig,
    base_interval: str,
    portfolio_version: str,
    bars_dataset_version: str,
    mark_dataset_version: str | None,
    funding_dataset_version: str | None,
    execution_start: datetime | None = None,
    execution_end: datetime | None = None,
    strategy_policy: Any = None,
    cancelled=None,
) -> V2BacktestResult:
    """Execute one complete in-memory Event run with A18-compatible semantics."""

    if config.performance.mode != "in_memory":
        raise BacktestError(
            "run_event_backtest requires performance.mode=in_memory; "
            "use run_event_backtest_chunk for chunked slices"
        )
    return _run_v2_slice(
        strategy,
        targets,
        rankings,
        trade_bars,
        mark_bars,
        funding,
        config=config,
        base_interval=base_interval,
        portfolio_version=portfolio_version,
        bars_dataset_version=bars_dataset_version,
        mark_dataset_version=mark_dataset_version,
        funding_dataset_version=funding_dataset_version,
        checkpoint=None,
        finalize=True,
        execution_mode="in_memory_v2",
        slice_start=execution_start,
        slice_end=execution_end,
        strategy_policy=strategy_policy,
        cancelled=cancelled,
    )


def run_v2_backtest_chunk(
    strategy: pl.LazyFrame,
    targets: pl.LazyFrame,
    rankings: pl.LazyFrame,
    trade_bars: pl.LazyFrame,
    mark_bars: pl.LazyFrame | None,
    funding: pl.LazyFrame | None,
    *,
    config: BacktestConfig,
    base_interval: str,
    portfolio_version: str,
    bars_dataset_version: str,
    mark_dataset_version: str | None,
    funding_dataset_version: str | None,
    checkpoint: V2ExecutionCheckpoint | None = None,
    finalize: bool = False,
    slice_start: datetime | None = None,
    slice_end: datetime | None = None,
    strategy_policy: Any = None,
    cancelled=None,
) -> V2BacktestResult:
    """Execute one bounded Event slice and return state for the next slice."""

    if config.performance.mode != "chunked":
        raise BacktestError(
            "run_v2_backtest_chunk requires performance.mode=chunked"
        )
    if config.performance.max_process_rss_mib is None:
        raise BacktestError(
            "Event chunked execution requires max_process_rss_mib"
        )
    return _run_v2_slice(
        strategy,
        targets,
        rankings,
        trade_bars,
        mark_bars,
        funding,
        config=config,
        base_interval=base_interval,
        portfolio_version=portfolio_version,
        bars_dataset_version=bars_dataset_version,
        mark_dataset_version=mark_dataset_version,
        funding_dataset_version=funding_dataset_version,
        checkpoint=checkpoint,
        finalize=finalize,
        execution_mode="chunked_v2",
        slice_start=slice_start,
        slice_end=slice_end,
        strategy_policy=strategy_policy,
        cancelled=cancelled,
    )
