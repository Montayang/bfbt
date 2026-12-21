"""Public Fast Matrix research result contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Any

import polars as pl
from bfbt.engine.fast_matrix.partitioned import PartitionedTable


@dataclass(frozen=True)
class MatrixCheckpoint:
    identity_sha256: str
    symbols: tuple[str, ...]
    quantities: tuple[float, ...]
    average_entry_prices: tuple[float, ...]
    last_close_prices: tuple[float | None, ...]
    cash: float
    previous_equity: float
    peak_equity: float
    sequence: int
    processed_bars: int


@dataclass(frozen=True)
class GapMatrixCheckpoint(MatrixCheckpoint):
    """JSON-serializable causal continuation, never accepted by the legacy kernel."""

    gap_state: Mapping[str, Any]


@dataclass(frozen=True)
class MatrixResult:
    run_id: str
    result_hash: str
    returns: pl.DataFrame | PartitionedTable
    rebalance_summary: pl.DataFrame | PartitionedTable
    checkpoint: MatrixCheckpoint
    warnings: tuple[str, ...]
    diagnostics: Mapping[str, object]
    gap_audit: pl.DataFrame | PartitionedTable | None = None
    missing_price_summary: Mapping[str, object] | None = None
