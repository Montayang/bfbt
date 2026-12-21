"""Frozen contracts for shared risk estimation and bounded convex allocation."""
from pydantic import Field, model_validator
from typing import Literal
from bfbt.config.common import StrictModel


def numerical_environment():
    """Bind actual estimator/solver versions, including transitive numeric dependencies."""
    from importlib.metadata import version
    return {name:version(name) for name in ("numpy","scipy","scikit-learn","cvxpy","clarabel")}


class RiskAllocationSpec(StrictModel):
    version: Literal["risk-allocation/v1"] = "risk-allocation/v1"
    lookback_days: int = Field(default=180, ge=3, le=730)
    benchmark: str = Field(default="BTCUSDT", min_length=1)
    annual_days: Literal[365] = 365
    estimator: Literal["ledoit_wolf"] = "ledoit_wolf"
    gross: float = Field(default=1., gt=0, le=4)
    min_weight: float = Field(default=.01, ge=0, le=1)
    max_weight: float = Field(default=.05, gt=0, le=1)
    max_beta: float = Field(default=.10, ge=0, le=10)
    max_volatility: float = Field(default=.15, gt=0, le=10)
    tiers: tuple[float, ...] = (1., .75, .5, .25)
    cost_weight: float = Field(default=1., ge=0, le=100)
    cost_scale: float = Field(default=.0005, gt=0, le=1)
    max_symbols: int = Field(default=128, ge=2, le=512)
    solver: Literal["CLARABEL"] = "CLARABEL"
    max_iterations: int = Field(default=200, ge=1, le=1000)
    tolerance: float = Field(default=1e-7, ge=1e-9, le=1e-5)
    failure: Literal["reduce_only"] = "reduce_only"

    @model_validator(mode="after")
    def valid(self):
        if self.min_weight > self.max_weight:
            raise ValueError("minimum weight exceeds maximum")
        if not self.tiers or self.tiers[0] != 1. or any(not 0 < t <= 1 for t in self.tiers):
            raise ValueError("tiers must start at 1 and lie in (0,1]")
        if any(a <= b for a, b in zip(self.tiers, self.tiers[1:])):
            raise ValueError("tiers must be strictly descending")
        return self
