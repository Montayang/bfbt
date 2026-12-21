"""Strict contracts for causal, pooled multifactor prediction studies."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from pydantic import Field, field_validator, model_validator

from bfbt.config.common import StrictModel, as_utc
from bfbt.config.durations import duration_seconds
from bfbt.data.hashing import content_sha256


class FeatureSpec(StrictModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,47}$")
    version: str = Field(min_length=1)
    direction: Literal[-1, 1]
    direction_evidence: str = Field(min_length=1)
    input_space: Literal["raw"] = "raw"
    warmup_seconds: int = Field(default=0, ge=0)

    @field_validator("version")
    @classmethod
    def explicit_version(cls, value: str) -> str:
        if value.lower() == "latest":
            raise ValueError("LATEST_NOT_ALLOWED")
        return value


class FeatureSet(StrictModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,47}$")
    features: tuple[str, ...] = Field(min_length=1)


class MultifactorStudySpec(StrictModel):
    schema_version: Literal["multifactor-study/v1"] = "multifactor-study/v1"
    study_alias: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}$")
    dataset_id: str = Field(min_length=1)
    dataset_version: str = Field(min_length=1)
    bars_dataset_version: str | None = Field(default=None, min_length=1)
    snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    universe_version: str = Field(min_length=1)
    label_version: str = Field(min_length=1)
    features: tuple[FeatureSpec, ...] = Field(min_length=1, max_length=32)
    feature_sets: tuple[FeatureSet, ...] = Field(min_length=1, max_length=16)
    start: datetime
    end: datetime
    validation_start: datetime | None = None
    holdout_start: datetime | None = None
    holdout_freeze_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    base_interval: str
    decision_interval: str
    entry_delay_bars: int = Field(default=1, ge=1)
    horizon: str
    train_length: str
    test_length: str
    step: str
    safety_gap_seconds: int = Field(default=0, ge=0)
    fit_intercept: bool = True
    ridge_alpha: float = Field(gt=0)
    min_train_rows: int = Field(default=1000, ge=2)
    min_train_times: int = Field(default=30, ge=2)
    min_cross_section: int = Field(default=20, ge=2)
    quantiles: int = Field(default=5, ge=2, le=20)
    min_quantile_size: int = Field(default=4, ge=1)
    max_train_rows: int = Field(default=200_000, ge=2)
    max_test_rows: int = Field(default=200_000, ge=2)
    max_folds: int = Field(default=256, ge=1, le=4096)
    max_rss_mb: int = Field(default=1024, ge=64)
    max_disk_mb: int = Field(default=1024, ge=1)
    svd_rtol: float = Field(default=1e-12, gt=0, le=1e-3)

    @field_validator("start", "end", "validation_start", "holdout_start")
    @classmethod
    def utc(cls, value: datetime | None) -> datetime | None:
        return as_utc(value)

    @field_validator("dataset_id", "dataset_version", "bars_dataset_version", "universe_version", "label_version")
    @classmethod
    def explicit(cls, value: str | None) -> str | None:
        if value is not None and value.lower() == "latest":
            raise ValueError("LATEST_NOT_ALLOWED")
        return value

    @property
    def bars_version(self) -> str:
        return self.bars_dataset_version or self.dataset_version

    @field_validator("base_interval", "decision_interval", "horizon", "train_length", "test_length", "step")
    @classmethod
    def duration(cls, value: str) -> str:
        duration_seconds(value)
        return value

    @model_validator(mode="after")
    def consistent(self) -> "MultifactorStudySpec":
        if self.end <= self.start:
            raise ValueError("INVALID_STUDY_RANGE")
        base = duration_seconds(self.base_interval)
        clock = duration_seconds(self.decision_interval)
        if clock % base or duration_seconds(self.horizon) % base:
            raise ValueError("CLOCK_NOT_BASE_ALIGNED")
        for value in (self.train_length, self.test_length, self.step):
            if duration_seconds(value) % clock:
                raise ValueError("WINDOW_NOT_CLOCK_ALIGNED")
        if duration_seconds(self.step) != duration_seconds(self.test_length):
            raise ValueError("OVERLAPPING_OR_GAPPED_TEST_BLOCKS_UNSUPPORTED")
        if any(t.timestamp() % clock for t in (self.start, self.end)):
            raise ValueError("STUDY_NOT_CLOCK_ALIGNED")
        count = int((self.end - self.start).total_seconds()) // duration_seconds(self.test_length)
        if not 1 <= count <= self.max_folds:
            raise ValueError("FOLD_COUNT_OUT_OF_BOUNDS")
        for t in (self.validation_start, self.holdout_start):
            if t is not None and (not self.start <= t < self.end or (t-self.start).total_seconds() % duration_seconds(self.test_length)):
                raise ValueError("PHASE_NOT_FOLD_ALIGNED")
        if self.validation_start and self.holdout_start and self.validation_start >= self.holdout_start:
            raise ValueError("INVALID_PHASE_ORDER")
        names = [f.name for f in self.features]
        sets = [s.name for s in self.feature_sets]
        if len(set(names)) != len(names) or len(set(sets)) != len(sets):
            raise ValueError("DUPLICATE_FEATURE_OR_SET")
        used: set[str] = set()
        for item in self.feature_sets:
            if len(set(item.features)) != len(item.features) or not set(item.features) <= set(names):
                raise ValueError("INVALID_FEATURE_SET")
            used.update(item.features)
        if used != set(names):
            raise ValueError("UNUSED_FEATURES")
        if self.min_train_rows > self.max_train_rows:
            raise ValueError("TRAIN_RESOURCE_GATE_CONFLICT")
        return self

    @property
    def freeze_hash(self) -> str:
        return content_sha256(self.model_dump(mode="json", exclude={"holdout_freeze_hash"}))

    def phase(self, time: datetime) -> str:
        if self.holdout_start is not None and time >= self.holdout_start:
            return "holdout"
        if self.validation_start is not None and time >= self.validation_start:
            return "validation"
        return "dev"

    def folds(self) -> list[dict[str, object]]:
        length = timedelta(seconds=duration_seconds(self.test_length))
        train = timedelta(seconds=duration_seconds(self.train_length))
        rows = []
        c = self.start
        while c + length <= self.end:
            rows.append({"fold": len(rows), "train_start": c-train, "test_start": c,
                         "test_end": c+length, "cutoff": c-timedelta(seconds=self.safety_gap_seconds),
                         "phase": self.phase(c)})
            c += length
        return rows
