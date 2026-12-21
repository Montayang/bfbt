"""Public Event API. Legacy module paths and saved run identifiers remain valid."""

from bfbt.engine.v2 import (
    V2BacktestResult as EventBacktestResult,
    V2ExecutionCheckpoint as EventExecutionCheckpoint,
    run_v2_backtest as run_event_backtest,
    run_v2_backtest_chunk as run_event_backtest_chunk,
    v2_engine_run_id as event_engine_run_id,
)
from bfbt.engine.v2_chunked import run_v2_backtest_chunked as run_event_backtest_chunked

__all__ = [
    "EventBacktestResult",
    "EventExecutionCheckpoint",
    "event_engine_run_id",
    "run_event_backtest",
    "run_event_backtest_chunk",
    "run_event_backtest_chunked",
]
