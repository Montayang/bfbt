"""Versioned BTC five-minute studies. UTC milliseconds and USDT throughout."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

ROUND_MS = 300_000
Timestamp = Annotated[int, Field(strict=True, ge=1_000_000_000_000, lt=10_000_000_000_000)]
Offset = Annotated[int, Field(strict=True, ge=0, le=ROUND_MS)]
Money = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=8, allow_inf_nan=False)]
MarketId = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class _Execution(StrictModel):
    start_ms: Timestamp
    end_ms: Timestamp
    initial_cash: Money
    stake: Money
    window_start_ms: Offset = 0
    window_end_ms: Offset = ROUND_MS
    latency_ms: Offset
    max_age_ms: int = Field(strict=True, ge=1, le=ROUND_MS)
    max_wait_ms: int = Field(strict=True, ge=1, le=ROUND_MS)
    evidence: Literal["synthetic", "observed", "scenario"]

    @model_validator(mode="after")
    def validate_bounds(self):
        if self.start_ms % ROUND_MS or self.end_ms % ROUND_MS or not (
            0 < self.end_ms - self.start_ms <= 366 * 86_400_000
        ):
            raise ValueError("expected aligned UTC [start_ms, end_ms), up to 366 days")
        if self.window_start_ms >= self.window_end_ms:
            raise ValueError("empty entry window")
        if self.stake > self.initial_cash:
            raise ValueError("stake exceeds initial cash")
        return self


class Round(StrictModel):
    series: Literal["btc-updown-5m"]
    market_id: MarketId
    start_ms: Timestamp
    close_ms: Timestamp  # exclusive trading cutoff
    up_index: int = Field(strict=True, ge=1, le=2)
    fee_bps: int = Field(strict=True, ge=0, le=10_000)
    delay_ms: Offset
    outcome: Literal["UP", "DOWN", "FLAT"]
    known_ms: Timestamp  # first observable outcome
    credited_ms: Timestamp  # capital reusable

    @model_validator(mode="after")
    def validate_times(self):
        end = self.start_ms + ROUND_MS
        if self.start_ms % ROUND_MS or not self.start_ms < self.close_ms <= end:
            raise ValueError("invalid five-minute clock or close_ms")
        if not end <= self.known_ms <= self.credited_ms:
            raise ValueError("require end <= known_ms <= credited_ms")
        return self

    @property
    def up_halves(self) -> int:
        return {"UP": 2, "FLAT": 1, "DOWN": 0}[self.outcome]


Price = Annotated[Decimal, Field(gt=0, lt=1, max_digits=18, decimal_places=18)]
Size = Annotated[Decimal, Field(gt=0, max_digits=38, decimal_places=18)]
Level = tuple[Price, Size]


class Study(_Execution):
    """Historical frequency v1. Preserve the original Python and JSON contract."""

    version: Literal["btc-5m-frequency/v1"]
    n: int = Field(strict=True, ge=1, le=10_000)
    min_edge: Decimal = Field(gt=0, lt=1, max_digits=8, decimal_places=8)

    @property
    def warmup_rounds(self) -> int:
        return self.n


class PriceBandStudy(_Execution):
    """First eligible best ask in the closed interval, one fixed outcome, no history."""

    version: Literal["btc-5m-price-band/v1"]
    side: Literal["UP", "DOWN"]
    price_min: Price
    price_max: Price

    @model_validator(mode="after")
    def validate_prices(self):
        if self.price_min > self.price_max:
            raise ValueError("require price_min <= price_max")
        return self

    @property
    def warmup_rounds(self) -> int:
        return 0


StudySpec = Annotated[Study | PriceBandStudy, Field(discriminator="version")]
STUDY_ADAPTER = TypeAdapter(StudySpec)


class Book(StrictModel):
    """One complete, single-outcome book; not a last sale or a mid price."""

    marketId: MarketId
    updateTimestampMs: Timestamp
    received_ms: Timestamp
    asks: list[Level] = Field(max_length=4096)
    bids: list[Level] = Field(max_length=4096)
    trading: bool = Field(strict=True)

    @model_validator(mode="after")
    def validate_snapshot(self):
        if self.received_ms < self.updateTimestampMs:
            raise ValueError("quote received before source timestamp")
        if any(a[0] >= b[0] for a, b in zip(self.asks, self.asks[1:])) or any(
            a[0] <= b[0] for a, b in zip(self.bids, self.bids[1:])
        ):
            raise ValueError("unsorted or duplicate levels")
        if self.bids and self.asks and self.bids[0][0] >= self.asks[0][0]:
            raise ValueError("locked or crossed book")
        return self

    def offers(self, up_index: int) -> dict[str, Level]:
        # The other outcome's offer comes from the bid, never from the ask.
        yes, no = ("UP", "DOWN") if up_index == 1 else ("DOWN", "UP")
        result = {}
        if self.asks:
            result[yes] = self.asks[0]
        if self.bids:
            price, size = self.bids[0]
            result[no] = (1 - price, size)
        return result

    def in_window(self, market: Round, spec: StudySpec) -> bool:
        offset = self.received_ms - market.start_ms
        return (spec.window_start_ms <= offset < spec.window_end_ms
                and self.received_ms < market.close_ms)

    def usable_signal_quote(self, market: Round, spec: StudySpec) -> bool:
        if (not self.in_window(market, spec) or not self.trading
                or self.received_ms - self.updateTimestampMs > spec.max_age_ms):
            return False
        if isinstance(spec, PriceBandStudy):
            return spec.side in self.offers(market.up_index)
        return bool(self.asks or self.bids)
