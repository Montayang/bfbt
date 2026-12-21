"""Immutable, partitioned input panels and a bridge from existing factor results."""

from __future__ import annotations

import json
import math
import os
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Literal, Mapping

import polars as pl
from pydantic import Field, field_validator

from bfbt.config.durations import duration_seconds
from bfbt.config.multifactor import MultifactorStudySpec
from bfbt.config.common import StrictModel, as_utc
from bfbt.data.hashing import content_sha256, sha256_file
from bfbt.factors.base import FactorResult
from bfbt.labels.forward_returns import LabelResult

UTC = pl.Datetime("ms", "UTC")


class MultifactorError(ValueError):
    """A study cannot be executed without changing its explicit contract."""


class PanelPart(StrictModel):
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    rows: int = Field(gt=0)
    bytes: int = Field(gt=0)
    start: datetime
    end: datetime

    @field_validator("path")
    @classmethod
    def safe(cls, value: str) -> str:
        p = PurePosixPath(value)
        if not value or p.is_absolute() or ".." in p.parts or "\\" in value or value in (".", "./"):
            raise ValueError("UNSAFE_PANEL_PATH")
        return value

    @field_validator("start", "end")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        return as_utc(value)  # type: ignore[return-value]


class PanelManifest(StrictModel):
    schema_version: Literal["multifactor-panel/v1"] = "multifactor-panel/v1"
    dataset_id: str
    dataset_version: str
    bars_dataset_version: str
    snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    universe_version: str
    label_version: str
    feature_versions: dict[str, str]
    clock: dict[str, object]
    source_evidence: tuple[dict[str, object], ...] = ()
    parts: tuple[PanelPart, ...] = Field(min_length=1)

    @property
    def identity(self) -> str:
        return content_sha256(self)


def clock_identity(spec: MultifactorStudySpec) -> dict[str, object]:
    return {"version": "strict-next-open-complete-label/v1", "base_interval": spec.base_interval,
            "decision_interval": spec.decision_interval, "horizon": spec.horizon,
            "entry_delay_bars": spec.entry_delay_bars, "input_space": "raw"}


def panel_schema(spec: MultifactorStudySpec) -> dict[str, pl.DataType]:
    schema = {"decision_time": UTC, "symbol": pl.String, "is_eligible": pl.Boolean,
              "label": pl.Float64, "label_start": UTC, "label_end": UTC,
              "label_available_at": UTC, "label_valid": pl.Boolean}
    for feature in spec.features:
        schema[f"x_{feature.name}"] = pl.Float64
        schema[f"available_{feature.name}"] = UTC
    return schema


def validate_rows(frame: pl.DataFrame, spec: MultifactorStudySpec) -> pl.DataFrame:
    schema = panel_schema(spec)
    if set(frame.columns) != set(schema):
        raise MultifactorError("PANEL_COLUMNS_MISMATCH")
    for name, dtype in frame.schema.items():
        if isinstance(schema[name], pl.Datetime):
            if not isinstance(dtype, pl.Datetime) or dtype.time_zone != "UTC":
                raise MultifactorError(f"PANEL_TIME_MUST_BE_UTC:{name}")
    frame = frame.select(list(schema)).cast(schema).sort(["decision_time", "symbol"])
    if frame.select(pl.struct("decision_time", "symbol").is_duplicated().any()).item():
        raise MultifactorError("DUPLICATE_PANEL_KEY")
    base, clock, horizon = map(duration_seconds, (spec.base_interval, spec.decision_interval, spec.horizon))
    for row in frame.iter_rows(named=True):
        time = row["decision_time"]
        if time is None or not row["symbol"] or row["symbol"].strip() != row["symbol"] or row["is_eligible"] is None or row["label_valid"] is None:
            raise MultifactorError("INVALID_PANEL_KEY_OR_FLAGS")
        if time.timestamp() % clock:
            raise MultifactorError("PANEL_NOT_CLOCK_ALIGNED")
        for f in spec.features:
            x, available = row[f"x_{f.name}"], row[f"available_{f.name}"]
            if x is not None and math.isfinite(x) and available is None:
                raise MultifactorError("UNKNOWN_FEATURE_AVAILABILITY")
        if row["label_valid"]:
            entry = time+timedelta(seconds=spec.entry_delay_bars*base)
            end = entry+timedelta(seconds=horizon)
            if row["label_start"] != entry or row["label_end"] != end:
                raise MultifactorError("LABEL_EXECUTION_CLOCK_MISMATCH")
            if row["label_available_at"] is None or row["label_available_at"] < end+timedelta(seconds=base):
                raise MultifactorError("LABEL_AVAILABLE_BEFORE_COMPLETE_BAR")
            if row["label"] is None or not math.isfinite(row["label"]):
                raise MultifactorError("INVALID_VALID_LABEL")
    return frame


def load_panel(path: Path, spec: MultifactorStudySpec) -> tuple[PanelManifest, pl.LazyFrame]:
    manifest = PanelManifest.model_validate_json(path.read_text())
    for key in ("dataset_id", "dataset_version", "snapshot_sha256", "universe_version", "label_version"):
        if getattr(manifest, key) != getattr(spec, key):
            raise MultifactorError(f"PANEL_IDENTITY_MISMATCH:{key}")
    if manifest.bars_dataset_version != spec.bars_version:
        raise MultifactorError("PANEL_BARS_VERSION_MISMATCH")
    if manifest.feature_versions != {f.name: f.version for f in spec.features} or manifest.clock != clock_identity(spec):
        raise MultifactorError("PANEL_FEATURE_OR_CLOCK_MISMATCH")
    root = path.parent.resolve()
    files = []
    last_end = None
    for part in manifest.parts:
        file = (root/part.path).resolve()
        if not file.is_relative_to(root) or file.is_symlink() or not file.is_file():
            raise MultifactorError("UNSAFE_OR_MISSING_PANEL_PART")
        if file.stat().st_size != part.bytes or sha256_file(file) != part.sha256:
            raise MultifactorError("PANEL_PART_TAMPERED")
        if part.end <= part.start or (last_end is not None and part.start < last_end):
            raise MultifactorError("OVERLAPPING_PANEL_PARTS")
        last_end = part.end
        scan = pl.scan_parquet(file)
        summary = scan.select(pl.len().alias("n"), pl.col("decision_time").min().alias("lo"), pl.col("decision_time").max().alias("hi")).collect().row(0, named=True)
        if summary["n"] != part.rows or summary["lo"] < part.start or summary["hi"] >= part.end:
            raise MultifactorError("PANEL_PART_RANGE_MISMATCH")
        if scan.collect_schema() != pl.Schema(panel_schema(spec)):
            raise MultifactorError("PANEL_SCHEMA_MISMATCH")
        files.append(file)
    return manifest, pl.scan_parquet(files)


def publish_panel(
    frame: pl.LazyFrame | pl.DataFrame, spec: MultifactorStudySpec, root: Path, *,
    source_evidence: tuple[dict[str, object], ...] = (), partition_seconds: int = 86400,
    allow_write: bool = False,
) -> Path:
    if not allow_write:
        raise MultifactorError("PANEL_WRITE_NOT_AUTHORIZED")
    if root.exists() or partition_seconds < duration_seconds(spec.decision_interval):
        raise MultifactorError("PANEL_EXISTS_OR_INVALID_PARTITION")
    lazy = frame.lazy() if isinstance(frame, pl.DataFrame) else frame
    span = lazy.select(pl.col("decision_time").min().alias("lo"), pl.col("decision_time").max().alias("hi")).collect().row(0, named=True)
    if span["lo"] is None:
        raise MultifactorError("EMPTY_PANEL")
    root.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".mf-panel-", dir=root.parent))
    parts = []
    try:
        c = span["lo"]
        while c <= span["hi"]:
            end = c+timedelta(seconds=partition_seconds)
            part = lazy.filter((pl.col("decision_time") >= c) & (pl.col("decision_time") < end)).limit(max(spec.max_train_rows, spec.max_test_rows)+1).collect(engine="streaming")
            if part.height > max(spec.max_train_rows, spec.max_test_rows):
                raise MultifactorError("PANEL_PART_ROW_BUDGET")
            if part.height:
                part = validate_rows(part, spec)
                name = f"part-{len(parts):05d}.parquet"
                file = staging/name
                part.write_parquet(file)
                parts.append(PanelPart(path=name, sha256=sha256_file(file), rows=part.height, bytes=file.stat().st_size, start=c, end=end))
            if sum(p.bytes for p in parts) > spec.max_disk_mb*1024**2:
                raise MultifactorError("PANEL_DISK_BUDGET")
            c = end
        manifest = PanelManifest(dataset_id=spec.dataset_id, dataset_version=spec.dataset_version, bars_dataset_version=spec.bars_version,
                                 snapshot_sha256=spec.snapshot_sha256, universe_version=spec.universe_version,
                                 label_version=spec.label_version, feature_versions={f.name: f.version for f in spec.features},
                                 clock=clock_identity(spec), source_evidence=source_evidence, parts=tuple(parts))
        (staging/"manifest.json").write_text(json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=True)+"\n")
        os.rename(staging, root)
        return root/"manifest.json"
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def panel_from_results(
    spec: MultifactorStudySpec, factors: Mapping[str, FactorResult], labels: LabelResult,
    universe: pl.LazyFrame, *, raw_preprocessing_confirmed: bool,
) -> pl.LazyFrame:
    """Adapt existing results without relabeling historical execution timestamps.

    Callers must supply factors computed without preprocessing. Existing labels
    with different entry timing fail validate_rows rather than being shifted.
    """
    if not raw_preprocessing_confirmed or set(factors) != {f.name for f in spec.features}:
        raise MultifactorError("RAW_FACTOR_INPUT_REQUIRED")
    if labels.label_version != spec.label_version or labels.universe_version != spec.universe_version or labels.bars_dataset_version != spec.bars_version or labels.base_interval != spec.base_interval:
        raise MultifactorError("LABEL_RESULT_IDENTITY_MISMATCH")
    result = universe.filter(pl.col("universe_version") == spec.universe_version).select(
        pl.col("timestamp").alias("decision_time"), "symbol", "is_eligible").filter(
            pl.col("decision_time").dt.epoch("s") % duration_seconds(spec.decision_interval) == 0)
    for feature in spec.features:
        item = factors[feature.name]
        if item.factor_version != feature.version or item.universe_version != spec.universe_version or item.bars_dataset_version != spec.bars_version or item.base_interval != spec.base_interval:
            raise MultifactorError("FACTOR_RESULT_IDENTITY_MISMATCH")
        values = item.frame.select(pl.col("timestamp").alias("decision_time"), "symbol",
                                   pl.when(pl.col("is_valid")).then(pl.col("value")).otherwise(None).cast(pl.Float64).alias(f"x_{feature.name}"),
                                   pl.col("timestamp").alias(f"available_{feature.name}"))
        result = result.join(values, on=["decision_time", "symbol"], how="left")
    label = labels.frame.select(pl.col("timestamp").alias("decision_time"), "symbol",
                                pl.col("forward_return").alias("label"), pl.col("entry_time").alias("label_start"),
                                pl.col("exit_time").alias("label_end"), pl.col("is_valid").alias("label_valid"))
    result = result.join(label, on=["decision_time", "symbol"], how="left").with_columns(
        (pl.col("label_end")+pl.duration(seconds=duration_seconds(spec.base_interval))).alias("label_available_at"),
        pl.col("label_valid").fill_null(False))
    return result.select(list(panel_schema(spec))).cast(panel_schema(spec))
