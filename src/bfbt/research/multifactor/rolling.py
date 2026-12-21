"""One bounded fold: causal transforms, pooled models, OOS predictions and metrics."""

from __future__ import annotations

import hashlib
import math
from datetime import datetime, timedelta
from pathlib import Path

import polars as pl

from bfbt.config.multifactor import MultifactorStudySpec
from bfbt.config.durations import duration_seconds
from bfbt.data.hashing import canonical_json_bytes, content_sha256
from bfbt.research.multifactor.evaluation import (
    METRIC_SCHEMA, QUANTILE_SCHEMA, comparisons, correlation, score_cross_section,
)
from bfbt.research.multifactor.numerics import SOLVER_VERSION, fit_linear, predict
from bfbt.research.multifactor.panel import MultifactorError, UTC, validate_rows

METHODS = ("equal_weight", "ols", "ridge")
PREDICTION_SCHEMA = {
    "fold": pl.Int64, "phase": pl.String, "set": pl.String, "method": pl.String,
    "decision_time": UTC, "available_at": UTC, "symbol": pl.String, "model_id": pl.String,
    "prediction": pl.Float64, "unit": pl.String, "status": pl.String, "reason": pl.String,
    "features_valid": pl.Boolean,
}
LABEL_SCHEMA = {"decision_time": UTC, "symbol": pl.String, "label": pl.Float64,
                "label_start": UTC, "label_end": UTC, "label_available_at": UTC,
                "label_valid": pl.Boolean, "reason": pl.String}
COEFFICIENT_SCHEMA = {"fold": pl.Int64, "phase": pl.String, "set": pl.String, "method": pl.String,
                      "model_id": pl.String, "feature": pl.String, "coefficient": pl.Float64,
                      "intercept": pl.Float64, "alpha": pl.Float64, "training_mean": pl.Float64,
                      "coefficient_type": pl.String}
TRANSFORM_SCHEMA = {"fold": pl.Int64, "scope": pl.String, "decision_time": UTC, "feature": pl.String,
                    "count": pl.Int64, "lower": pl.Float64, "upper": pl.Float64,
                    "mean": pl.Float64, "std": pl.Float64, "reason": pl.String}


def rss_mb() -> float:
    """Read only this process's public memory counters."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return float(line.split()[1])/1024
    except OSError:
        pass
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024


def check_memory(spec: MultifactorStudySpec) -> float:
    value = rss_mb()
    if value > spec.max_rss_mb:
        raise MultifactorError("RSS_BUDGET_EXCEEDED")
    return value


def quantile(values: list[float], probability: float) -> float:
    position = (len(values)-1)*probability
    lo = int(position)
    hi = min(lo+1, len(values)-1)
    return values[lo]+(values[hi]-values[lo])*(position-lo)


def transform(
    frame: pl.DataFrame, spec: MultifactorStudySpec, *, fold: int, scope: str,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    rows, stats = [], []
    for (time,), part in frame.group_by("decision_time", maintain_order=True):
        eligible = part.filter(pl.col("is_eligible")).to_dicts()
        valid = []
        for row in eligible:
            reason = None
            for f in spec.features:
                v, at = row[f"x_{f.name}"], row[f"available_{f.name}"]
                if v is None or not math.isfinite(v):
                    reason = "MISSING_OR_NONFINITE_FEATURE"
                    break
                if at is None or at > time:
                    reason = "FEATURE_NOT_AVAILABLE"
                    break
            row.update(features_valid=reason is None, feature_reason=reason)
            if reason is None:
                valid.append(row)
        enough = len(valid) >= spec.min_cross_section
        for row in eligible:
            row["cross_section_valid"] = enough
        for feature in spec.features:
            if not valid:
                continue
            col = f"x_{feature.name}"
            values = sorted(float(r[col]) for r in valid)
            lower, upper = quantile(values, 0.01), quantile(values, 0.99)
            clipped = [max(lower, min(float(r[col]), upper)) for r in valid]
            mean = math.fsum(clipped)/len(clipped)
            std = math.sqrt(math.fsum((v-mean)**2 for v in clipped)/len(clipped))
            for row, value in zip(valid, clipped):
                row[f"z_{feature.name}"] = (value-mean)/std if std else 0.0
            stats.append({"fold": fold, "scope": scope, "decision_time": time,
                          "feature": feature.name, "count": len(valid), "lower": lower, "upper": upper,
                          "mean": mean, "std": std, "reason": "CONSTANT_CROSS_SECTION" if not std else ("INSUFFICIENT_CROSS_SECTION" if not enough else None)})
        rows.extend(eligible)
        check_memory(spec)
    return rows, stats


def sample_hash(rows: list[dict[str, object]], names: tuple[str, ...]) -> str:
    digest = hashlib.sha256()
    for row in rows:
        item = {"decision_time": row["decision_time"].isoformat(), "symbol": row["symbol"],
                "x": [row[f"z_{n}"] for n in names], "y": row["label"]}
        digest.update(canonical_json_bytes(item)+b"\n")
    return digest.hexdigest()


def run_fold(scan: pl.LazyFrame, spec: MultifactorStudySpec, fold: dict[str, object]) -> tuple[dict[str, pl.DataFrame], dict[str, object]]:
    index, start, end, cutoff = fold["fold"], fold["test_start"], fold["test_end"], fold["cutoff"]
    train = scan.filter((pl.col("decision_time") >= fold["train_start"]) & (pl.col("decision_time") < start)).limit(spec.max_train_rows+1).collect(engine="streaming")
    test = scan.filter((pl.col("decision_time") >= start) & (pl.col("decision_time") < end)).limit(spec.max_test_rows+1).collect(engine="streaming")
    if train.height > spec.max_train_rows or test.height > spec.max_test_rows:
        raise MultifactorError("FOLD_ROW_BUDGET_EXCEEDED")
    train, test = validate_rows(train, spec), validate_rows(test, spec)
    peak = check_memory(spec)
    train_rows, train_stats = transform(train, spec, fold=index, scope="train")
    test_rows, test_stats = transform(test, spec, fold=index, scope="test")
    exclusions = []
    for row in train_rows:
        reason = row["feature_reason"]
        if reason is None:
            if not row["cross_section_valid"]:
                reason = "INSUFFICIENT_FEATURE_CROSS_SECTION"
            elif not row["label_valid"]:
                reason = "INVALID_OR_MISSING_LABEL"
            elif row["decision_time"] >= cutoff:
                reason = "DECISION_AFTER_INFORMATION_CUTOFF"
            elif row["label_end"] >= cutoff:
                reason = "LABEL_INTERVAL_CROSSES_CUTOFF"
            elif row["label_available_at"] >= cutoff:
                reason = "LABEL_NOT_MATURE"
        if reason:
            exclusions.append({"fold": index, "decision_time": row["decision_time"], "symbol": row["symbol"],
                               "reason": reason, "label_end": row["label_end"], "label_available_at": row["label_available_at"]})
    feature_train = [r for r in train_rows if r["features_valid"] and r["cross_section_valid"] and r["label_valid"]]
    mature = [r for r in feature_train if r["decision_time"] < cutoff and r["label_end"] < cutoff and r["label_available_at"] < cutoff]
    train_times = len({r["decision_time"] for r in mature})
    required = max(spec.min_train_rows, 10*(max(len(s.features) for s in spec.feature_sets)+1))
    blocked = len(mature) < required or train_times < spec.min_train_times
    metadata: dict[str, object] = {
        **{k: v.isoformat() if isinstance(v, datetime) else v for k, v in fold.items()},
        "raw_train_rows": train.height, "raw_test_rows": test.height, "eligible_train_rows": len(train_rows),
        "feature_and_label_valid_rows": len(feature_train), "purged_rows": len(feature_train)-len(mature),
        "train_rows": len(mature), "train_times": train_times,
        "actual_train_start": min((r["decision_time"] for r in mature), default=None),
        "actual_train_end": max((r["decision_time"] for r in mature), default=None)+timedelta(seconds=duration_seconds(spec.decision_interval)) if mature else None,
        "status": "blocked" if blocked else "succeeded", "reason": "INSUFFICIENT_TRAINING" if blocked else None,
        "models": [], "correlations": [],
        "training_weight": "equal_rows", "metric_weight": "equal_decision_times",
        "overlapping_labels": duration_seconds(spec.horizon) > duration_seconds(spec.decision_interval),
    }
    coefficients, predictions, metrics, groups = [], [], [], []
    label_rows = [{**{k: r[k] for k in LABEL_SCHEMA if k != "reason"},
                   "reason": None if r["label_valid"] else "INVALID_OR_MISSING_LABEL"} for r in test_rows]
    by_time: dict[datetime, list[dict[str, object]]] = {}
    for row in test_rows:
        by_time.setdefault(row["decision_time"], []).append(row)
    directions = {f.name: f.direction for f in spec.features}
    all_names = [f.name for f in spec.features]
    for i, a in enumerate(all_names):
        for b in all_names[i:]:
            metadata["correlations"].append({"set": "comparison_group", "a": a, "b": b,
                                             "correlation": correlation([r[f"z_{a}"] for r in mature], [r[f"z_{b}"] for r in mature])})
    for feature_set in spec.feature_sets:
        names = feature_set.features
        x = [[float(r[f"z_{n}"]) for n in names] for r in mature]
        y = [float(r["label"]) for r in mature]
        reference = math.fsum(y)/len(y) if y else None
        for method in METHODS:
            snapshot = None
            reason = "INSUFFICIENT_TRAINING" if blocked else None
            if not blocked:
                try:
                    alpha = spec.ridge_alpha if method == "ridge" else 0.0
                    if method == "equal_weight":
                        beta, intercept, diagnostic = [directions[n]/len(names) for n in names], 0.0, {}
                    else:
                        fit = fit_linear(x, y, alpha=alpha, fit_intercept=spec.fit_intercept, rtol=spec.svd_rtol)
                        beta, intercept = list(fit.coefficients), fit.intercept
                        diagnostic = {"rank": fit.rank, "singular_values": list(fit.singular_values),
                                      "condition_number": fit.condition_number, "singular_cutoff": fit.cutoff,
                                      "warning": fit.warning, "solver": SOLVER_VERSION}
                    snapshot = {"fold": index, "phase": fold["phase"], "set": feature_set.name, "method": method,
                                "features": list(names), "feature_versions": {f.name: f.version for f in spec.features if f.name in names},
                                "coefficients": beta, "intercept": intercept, "alpha": alpha,
                                "sum_loss_alpha": len(y)*alpha, "fit_intercept": spec.fit_intercept,
                                "training_sample_hash": sample_hash(mature, names), "training_rows": len(y),
                                "training_mean": reference, "cutoff": cutoff.isoformat(),
                                "preprocessing": "cross-sectional-linear-q01-q99-population-zscore/v1", "diagnostic": diagnostic}
                    snapshot["model_id"] = "model-"+content_sha256(snapshot)[:24]
                    metadata["models"].append(snapshot)
                    for n, value in zip(names, beta):
                        coefficients.append({"fold": index, "phase": fold["phase"], "set": feature_set.name, "method": method,
                                             "model_id": snapshot["model_id"], "feature": n, "coefficient": value,
                                             "intercept": intercept, "alpha": alpha, "training_mean": reference,
                                             "coefficient_type": "fixed_direction_weight" if method == "equal_weight" else "standardized_feature_coefficient"})
                except (ValueError, OverflowError, ArithmeticError) as exc:
                    reason = f"FIT_FAILED:{exc}"
                    metadata.update(status="incomplete", reason=reason)
            time = start
            while time < end:
                scoring = []
                for row in by_time.get(time, []):
                    local_reason = reason or row["feature_reason"] or ("INSUFFICIENT_FEATURE_CROSS_SECTION" if not row["cross_section_valid"] else None)
                    value = predict([row[f"z_{n}"] for n in names], snapshot["coefficients"], snapshot["intercept"]) if local_reason is None and snapshot else None
                    if value is not None and not math.isfinite(value):
                        local_reason, value = "NONFINITE_PREDICTION", None
                    pred = {"fold": index, "phase": fold["phase"], "set": feature_set.name, "method": method,
                            "decision_time": time, "available_at": time, "symbol": row["symbol"],
                            "model_id": snapshot["model_id"] if snapshot else None,
                            "prediction": value, "unit": "score" if method == "equal_weight" else "simple_return",
                            "status": "predicted" if value is not None else "unavailable", "reason": local_reason,
                            "features_valid": row["features_valid"]}
                    predictions.append(pred)
                    if len(predictions) % 1024 == 0:
                        peak = max(peak, check_memory(spec))
                    scoring.append({**pred, "label": row["label"], "label_valid": row["label_valid"]})
                scored, quantiles = score_cross_section(scoring, min_cross_section=spec.min_cross_section,
                                                       quantiles=spec.quantiles, min_quantile_size=spec.min_quantile_size,
                                                       method=method, reference_mean=reference)
                metrics.append({"fold": index, "phase": fold["phase"], "set": feature_set.name, "method": method,
                                "decision_time": time, **scored})
                groups.extend({"fold": index, "set": feature_set.name, "method": method, "decision_time": time, **q} for q in quantiles)
                time += timedelta(seconds=duration_seconds(spec.decision_interval))
            peak = max(peak, check_memory(spec))
        del x, y
    metric_frame = pl.DataFrame(metrics, schema=METRIC_SCHEMA)
    metadata["_runtime"] = {"peak_observed_rss_mb": peak}
    metadata["actual_train_start"] = metadata["actual_train_start"].isoformat() if metadata["actual_train_start"] else None
    metadata["actual_train_end"] = metadata["actual_train_end"].isoformat() if metadata["actual_train_end"] else None
    return {
        "predictions": pl.DataFrame(predictions, schema=PREDICTION_SCHEMA),
        "evaluation_labels": pl.DataFrame(label_rows, schema=LABEL_SCHEMA),
        "training_exclusions": pl.DataFrame(exclusions, schema={"fold": pl.Int64, "decision_time": UTC,
            "symbol": pl.String, "reason": pl.String, "label_end": UTC, "label_available_at": UTC}),
        "coefficients": pl.DataFrame(coefficients, schema=COEFFICIENT_SCHEMA),
        "transform_stats": pl.DataFrame(train_stats+test_stats, schema=TRANSFORM_SCHEMA),
        "metrics_by_time": metric_frame,
        "quantile_returns": pl.DataFrame(groups, schema=QUANTILE_SCHEMA),
        "comparisons": comparisons(metric_frame, [s.name for s in spec.feature_sets]),
    }, metadata
