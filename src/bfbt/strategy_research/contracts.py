"""Versioned, strict contracts shared by Python, CLI and an external research Agent."""
from __future__ import annotations
from datetime import datetime
from itertools import product
from typing import Literal
from pydantic import Field, model_validator, field_validator, model_serializer
from bfbt.config.common import StrictModel, as_utc
from bfbt.config.backtest import BacktestConfig
from bfbt.config.durations import duration_seconds
from bfbt.data.hashing import content_sha256
from bfbt.portfolio.risk_allocation import RiskAllocationSpec

class FileRef(StrictModel):
    path: str = Field(min_length=1,max_length=4096)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bytes: int = Field(ge=0)

class SignalSpec(StrictModel):
    version: Literal["signal/v1"] = "signal/v1"
    name: str = Field(min_length=1,max_length=200)
    unit: Literal["score", "simple_return", "return_fraction", "return_bps"]
    horizon: str
    direction: Literal[1, -1] = 1
    direction_reason: str = Field(min_length=1)
    dataset_identity: str = Field(min_length=1)
    universe_identity: str = Field(min_length=1)
    bars_dataset_version: str | None = None
    source_kind: Literal["factor", "equal_weight", "oos_prediction", "external"]
    source_refs: tuple[FileRef, ...] = Field(min_length=1,max_length=1024)
    qualification: Literal["verified_oos", "causal_factor", "unverified_external"]
    model_evidence: tuple[FileRef, ...] = ()
    source_exposure: tuple[str,...] = ()
    training_cutoff: datetime | None = None
    @field_validator("training_cutoff")
    @classmethod
    def utc(cls, value): return as_utc(value)
    @model_validator(mode="after")
    def valid(self):
        duration_seconds(self.horizon)
        if self.source_kind == "oos_prediction" and (self.qualification != "verified_oos" or not self.model_evidence):
            raise ValueError("OOS predictions require verified per-fold model evidence")
        return self

class EntryRule(StrictModel):
    operator: Literal["rank_level", "rank_cross", "score_level", "score_cross"] = "rank_level"
    threshold: float = 0.2
    unit: Literal["quantile", "score", "simple_return", "return_fraction", "return_bps"] = "quantile"
    @model_validator(mode="after")
    def valid(self):
        if self.operator.startswith("rank"):
            if self.unit != "quantile" or not 0 < self.threshold <= 1:
                raise ValueError("rank threshold must be a quantile in (0,1]")
        elif self.unit == "quantile":
            raise ValueError("score rules require an explicit score/return unit")
        return self

class AllocationSpec(StrictModel):
    mode: Literal["fixed_notional", "equity_fraction", "equal_weight", "score_weight", "risk_optimized", "risk_equal_weight"] = "fixed_notional"
    notional: float = Field(default=100.0, gt=0)
    fraction: float = Field(default=0.1, gt=0, le=1)
    max_positions: int = Field(default=10, ge=1, le=10000)
    optimizer: RiskAllocationSpec | None = None

    @model_validator(mode="after")
    def risk_binding(self):
        if self.mode.startswith("risk_") != (self.optimizer is not None):
            raise ValueError("risk allocation modes require an explicit optimizer contract")
        return self

    @model_serializer(mode="wrap")
    def legacy(self, handler):
        value=handler(self)
        if self.optimizer is None:value.pop("optimizer",None)
        return value

class ExitParameters(StrictModel):
    stop_loss: float | None = Field(default=None, gt=0, le=1)
    take_profit: float | None = Field(default=None, gt=0, le=1)
    trailing_stop: float | None = Field(default=None, gt=0, le=1)
    trailing_activation: float | None = Field(default=None, ge=0, le=1)

class StrategySpec(StrictModel):
    version: Literal["strategy/v1"] = "strategy/v1"
    name: str = Field(min_length=1,max_length=200)
    template: Literal["periodic_rank", "conditional_fixed", "conditional_trailing", "buffered_rank", "cohort_rank"]
    side: Literal["long", "short", "long_short"] = "long"
    entry: EntryRule = EntryRule()
    allocation: AllocationSpec = AllocationSpec()
    exits: ExitParameters = ExitParameters()
    max_hold_seconds: int | None = Field(default=None, ge=1)
    fade_threshold: float | None = None
    cooldown_seconds: int = Field(default=0, ge=0)
    rebalance: str = "1d"
    decision_offset_seconds: int = Field(default=0, ge=0)
    buffer_exit_quantile: float | None = Field(default=None, gt=0, le=1)
    cohort_count: int | None = Field(default=None, ge=1, le=128)
    cohort_positions: int | None = Field(default=None, ge=1, le=10000)
    terminal: Literal["mark_and_report"] = "mark_and_report"
    max_state_symbols: int = Field(default=10000, ge=1, le=100000)
    @model_validator(mode="after")
    def valid(self):
        duration_seconds(self.rebalance)
        periodic = self.template in {"periodic_rank", "buffered_rank", "cohort_rank"}
        if self.template=="conditional_fixed" and (self.exits.trailing_stop is not None or self.exits.trailing_activation is not None):
            raise ValueError("trailing parameters require a trailing template")
        if periodic != (self.allocation.mode in {"equal_weight", "score_weight", "risk_optimized", "risk_equal_weight"}):
            raise ValueError("periodic templates require target weights; conditional templates require incremental sizing")
        if self.allocation.optimizer is not None and self.template != "periodic_rank":
            raise ValueError("risk allocator currently supports periodic_rank only")
        if self.allocation.optimizer is not None:
            if self.allocation.max_positions>self.allocation.optimizer.max_symbols:
                raise ValueError("position capacity exceeds risk symbol budget")
            if self.side=="long_short" and (self.allocation.max_positions<2 or self.entry.threshold>.5):
                raise ValueError("risk long/short allocation requires two positions and non-overlapping tails")
        if self.decision_offset_seconds >= duration_seconds(self.rebalance):
            raise ValueError("decision offset must be smaller than rebalance period")
        if self.decision_offset_seconds and self.template != "periodic_rank":
            raise ValueError("decision offset currently supports periodic_rank only")
        if periodic and self.entry.operator != "rank_level":
            raise ValueError("periodic template supports rank_level only")
        if periodic and (self.max_hold_seconds or self.fade_threshold is not None or self.cooldown_seconds):
            raise ValueError("conditional exits/cooldown require a conditional template")
        if self.allocation.max_positions > self.max_state_symbols:
            raise ValueError("position capacity exceeds strategy state budget")
        if self.template == "buffered_rank":
            if self.buffer_exit_quantile is None or self.buffer_exit_quantile < self.entry.threshold:
                raise ValueError("buffer exit quantile must be explicit and >= entry quantile")
        elif self.buffer_exit_quantile is not None:
            raise ValueError("buffer_exit_quantile requires buffered_rank")
        if self.template == "cohort_rank":
            if self.cohort_count is None or self.cohort_positions is None:
                raise ValueError("cohort_rank requires explicit cohort_count and cohort_positions")
            if self.cohort_positions > self.allocation.max_positions:
                raise ValueError("cohort position cap exceeds total position cap")
            if (self.cohort_count+1)*self.cohort_positions > self.max_state_symbols:
                raise ValueError("cohort lot budget exceeds max_state_symbols")
        elif self.cohort_count is not None or self.cohort_positions is not None:
            raise ValueError("cohort fields require cohort_rank")
        return self
    @model_serializer(mode="wrap")
    def compatible_payload(self, handler):
        value = handler(self)
        if not self.decision_offset_seconds:value.pop("decision_offset_seconds",None)
        if self.template != "buffered_rank": value.pop("buffer_exit_quantile", None)
        if self.template != "cohort_rank":
            value.pop("cohort_count", None); value.pop("cohort_positions", None)
        return value
    @property
    def identity(self): return content_sha256(self)

class TimeRange(StrictModel):
    start: datetime
    end: datetime
    @field_validator("start", "end")
    @classmethod
    def utc(cls, value): return as_utc(value)
    @model_validator(mode="after")
    def valid(self):
        if self.end <= self.start: raise ValueError("range must be nonempty [start,end)")
        return self

class ExperimentSpec(StrictModel):
    version: Literal["strategy-experiment/v1"] = "strategy-experiment/v1"
    name: str = Field(min_length=1,max_length=200)
    base: StrategySpec
    development: TimeRange
    validation: TimeRange
    holdout: TimeRange
    grid: dict[str, tuple[float | int, ...]] = Field(default_factory=dict)
    variants: tuple[StrategySpec, ...] = Field(default=(), max_length=64)
    trial_budget: int = Field(default=64, ge=1, le=4096)
    max_event_runs: int = Field(default=128, ge=2, le=8192)
    failure_policy: Literal["stop"] = "stop"
    metric: Literal["net_return", "sharpe", "max_drawdown"] = "net_return"
    selection_reason: str = "Human selection required; no automatic promotion"
    @model_validator(mode="after")
    def valid(self):
        if self.development.end > self.validation.start or self.validation.end > self.holdout.start:
            raise ValueError("development, validation and holdout must be chronological and disjoint")
        allowed = {"entry.threshold", "allocation.notional", "allocation.fraction", "allocation.max_positions", "max_hold_seconds", "fade_threshold", "cooldown_seconds", "exits.stop_loss", "exits.take_profit", "exits.trailing_stop", "exits.trailing_activation", "buffer_exit_quantile", "cohort_count", "cohort_positions"}
        allowed |= {"allocation.optimizer.cost_weight", "allocation.optimizer.max_beta", "allocation.optimizer.max_volatility"}
        if set(self.grid) - allowed: raise ValueError("unsupported parameter; execution/data identities cannot be swept")
        if any(k.startswith("allocation.optimizer.") for k in self.grid) and self.base.allocation.optimizer is None:
            raise ValueError("optimizer parameters require a risk allocation strategy")
        count = 1
        for values in self.grid.values():
            if not values or len(set(values)) != len(values): raise ValueError("grid values must be nonempty and unique")
            count *= len(values)
        if count > self.trial_budget: raise ValueError("candidate grid exceeds explicit trial budget")
        if self.variants and (self.grid or len(self.variants)>self.trial_budget or len({s.identity for s in self.variants})!=len(self.variants)):
            raise ValueError("explicit variants require a unique bounded list and no grid")
        # Validate every candidate before writing or launching any work.
        self.candidates()
        return self
    def candidates(self):
        if self.variants:return self.variants
        keys = sorted(self.grid)
        result = []
        for values in product(*(self.grid[k] for k in keys)):
            payload = self.base.model_dump(mode="json")
            for key, value in zip(keys, values):
                node = payload
                parts = key.split(".")
                for part in parts[:-1]: node = node[part]
                node[parts[-1]] = value
            result.append(StrategySpec.model_validate(payload))
        return tuple(result)

    @model_serializer(mode="wrap")
    def legacy(self, handler):
        value=handler(self)
        if not self.variants:value.pop("variants",None)
        return value

class ResearchRequest(StrictModel):
    version: Literal["strategy-request/v1"] = "strategy-request/v1"
    user_text: str = Field(min_length=1,max_length=32000)
    strategy: StrategySpec
    signal_manifest: FileRef
    risk_history: FileRef | None = None
    market: dict[Literal["bars", "mark_bars", "funding", "snapshot"], FileRef]
    backtest: BacktestConfig
    base_interval: str
    bars_version: str
    mark_version: str | None = None
    funding_version: str | None = None
    dataset_identity: str
    universe_identity: str
    period: TimeRange
    assumptions: tuple[str, ...] = ()
    unresolved: tuple[str, ...] = ()
    decisions: tuple[str, ...] = ()
    @model_validator(mode="after")
    def valid(self):
        duration_seconds(self.base_interval)
        if "bars" not in self.market or "snapshot" not in self.market:
            raise ValueError("exact bars and native snapshot references required")
        if self.backtest.config_version != "v2": raise ValueError("strategy research requires native Event")
        if self.backtest.schedule.signal_delay_bars < 1: raise ValueError("next-bar execution required")
        if (self.strategy.allocation.optimizer is not None) != (self.risk_history is not None):
            raise ValueError("risk allocation requires a frozen risk_history reference")
        return self
    @model_serializer(mode="wrap")
    def legacy(self, handler):
        value=handler(self)
        if self.risk_history is None:value.pop("risk_history",None)
        return value
    @property
    def identity(self): return content_sha256(self)

class BenchmarkRequest(StrictModel):
    """Prediction evidence needs signal/market inputs, not a concrete trading strategy."""
    version: Literal["benchmark-request/v1"]="benchmark-request/v1"
    signal_manifest: FileRef
    market: dict[Literal["bars","mark_bars","funding","snapshot"],FileRef]
    backtest: BacktestConfig
    base_interval: str
    bars_version: str
    mark_version: str | None=None
    funding_version: str | None=None
    dataset_identity: str
    universe_identity: str
    period: TimeRange
    @model_validator(mode="after")
    def valid(self):
        duration_seconds(self.base_interval)
        if self.backtest.config_version!="v2" or self.backtest.schedule.signal_delay_bars<1:raise ValueError("versioned next-bar configuration required")
        return self
