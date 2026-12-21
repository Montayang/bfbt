"""Explicit cross-sectional prediction metrics, with no account economics."""

from __future__ import annotations

import math
from typing import Sequence

import polars as pl

UTC = pl.Datetime("ms", "UTC")
METRIC_SCHEMA = {
    "fold": pl.Int64, "phase": pl.String, "set": pl.String, "method": pl.String,
    "decision_time": UTC, "eligible": pl.Int64, "features_valid": pl.Int64,
    "predicted": pl.Int64, "evaluated": pl.Int64, "reason": pl.String, "spread_reason": pl.String,
    "ic": pl.Float64, "rank_ic": pl.Float64, "spread": pl.Float64,
    "tie_fraction": pl.Float64, "sse": pl.Float64, "sae": pl.Float64,
    "sum_y": pl.Float64, "sum_y2": pl.Float64, "reference_sse": pl.Float64,
}
QUANTILE_SCHEMA = {
    "fold": pl.Int64, "set": pl.String, "method": pl.String, "decision_time": UTC,
    "quantile": pl.Int64, "sample_count": pl.Int64, "mean_forward_return": pl.Float64,
}


def correlation(a: Sequence[float], b: Sequence[float]) -> float | None:
    if len(a) < 2 or len(a) != len(b):
        return None
    ma, mb = math.fsum(a)/len(a), math.fsum(b)/len(b)
    da, db = [x-ma for x in a], [x-mb for x in b]
    aa, bb = math.fsum(x*x for x in da), math.fsum(x*x for x in db)
    if aa == 0 or bb == 0:
        return None
    return max(-1.0, min(1.0, math.fsum(x*y for x, y in zip(da, db))/math.sqrt(aa)/math.sqrt(bb)))


def ranks(values: Sequence[float]) -> list[float]:
    ordered = sorted(range(len(values)), key=lambda i: values[i])
    result = [0.0]*len(values)
    i = 0
    while i < len(values):
        j = i+1
        while j < len(values) and values[ordered[j]] == values[ordered[i]]:
            j += 1
        for k in range(i, j):
            result[ordered[k]] = (i+1+j)/2
        i = j
    return result


def score_cross_section(
    rows: list[dict[str, object]], *, min_cross_section: int, quantiles: int,
    min_quantile_size: int, method: str, reference_mean: float | None,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    usable = [r for r in rows if r["status"] == "predicted" and r["label_valid"]]
    metrics: dict[str, object] = {
        "eligible": len(rows), "features_valid": sum(bool(r["features_valid"]) for r in rows),
        "predicted": sum(r["status"] == "predicted" for r in rows), "evaluated": len(usable),
        "ic": None, "rank_ic": None, "spread": None, "tie_fraction": None,
        "sse": None, "sae": None, "sum_y": None, "sum_y2": None,
        "reference_sse": None, "reason": None, "spread_reason": None,
    }
    if len(usable) < min_cross_section:
        metrics["reason"] = "INSUFFICIENT_EVALUATION_CROSS_SECTION"
        metrics["spread_reason"] = metrics["reason"]
        # These rows are not scored; the evaluated count still discloses coverage.
        return metrics, []
    x = [float(r["prediction"]) for r in usable]
    y = [float(r["label"]) for r in usable]
    metrics["ic"], metrics["rank_ic"] = correlation(x, y), correlation(ranks(x), ranks(y))
    metrics["tie_fraction"] = 1-len(set(x))/len(x)
    if metrics["ic"] is None:
        metrics["reason"] = "CONSTANT_PREDICTION_OR_TARGET"
    if method != "equal_weight":
        metrics.update(sse=math.fsum((a-b)**2 for a, b in zip(x, y)),
                       sae=math.fsum(abs(a-b) for a, b in zip(x, y)),
                       sum_y=math.fsum(y), sum_y2=math.fsum(a*a for a in y),
                       reference_sse=math.fsum((a-reference_mean)**2 for a in y) if reference_mean is not None else None)
    groups = []
    if len(set(x)) > 1 and len(usable) >= quantiles*min_quantile_size:
        ordered = sorted(usable, key=lambda r: (r["prediction"], r["symbol"]))
        buckets: list[list[float]] = [[] for _ in range(quantiles)]
        for i, row in enumerate(ordered):
            buckets[i*quantiles//len(ordered)].append(float(row["label"]))
        for q, bucket in enumerate(buckets, 1):
            groups.append({"quantile": q, "sample_count": len(bucket), "mean_forward_return": math.fsum(bucket)/len(bucket)})
        metrics["spread"] = groups[-1]["mean_forward_return"]-groups[0]["mean_forward_return"]
    else:
        metrics["spread_reason"] = "CONSTANT_PREDICTION" if len(set(x)) == 1 else "INSUFFICIENT_QUANTILE_SAMPLE"
    return metrics, groups


def comparisons(frame: pl.DataFrame, set_names: list[str]) -> pl.DataFrame:
    """Retain paired deltas and missing pairs for every planned time point."""
    records = []
    for (fold, time), part in frame.group_by(["fold", "decision_time"], maintain_order=True):
        routes = {(r["set"], r["method"]): r for r in part.to_dicts()}
        pairs = []
        for name in set_names:
            pairs.extend([((name, "ols"), (name, "equal_weight")), ((name, "ridge"), (name, "equal_weight")), ((name, "ridge"), (name, "ols"))])
        for name in set_names[1:]:
            pairs.extend([((name, method), (set_names[0], method)) for method in ("equal_weight", "ols", "ridge")])
        for candidate, reference in pairs:
            a, b = routes[candidate], routes[reference]
            item = {"fold": fold, "phase": a["phase"], "decision_time": time,
                    "candidate": "/".join(candidate), "reference": "/".join(reference),
                    "evaluated": min(a["evaluated"], b["evaluated"]),
                    "delta_ic": None, "delta_rank_ic": None, "delta_spread": None,
                    "mse_reduction": None, "reason": None}
            for metric in ("ic", "rank_ic", "spread"):
                if a[metric] is not None and b[metric] is not None:
                    item[f"delta_{metric}"] = a[metric]-b[metric]
            if a["sse"] is not None and b["sse"] is not None and a["evaluated"] == b["evaluated"] and a["evaluated"]:
                item["mse_reduction"] = (b["sse"]-a["sse"])/a["evaluated"]
            if item["delta_rank_ic"] is None:
                item["reason"] = "UNPAIRED_OR_UNDEFINED_METRIC"
            records.append(item)
    schema = {"fold": pl.Int64, "phase": pl.String, "decision_time": UTC, "candidate": pl.String,
              "reference": pl.String, "evaluated": pl.Int64, "delta_ic": pl.Float64,
              "delta_rank_ic": pl.Float64, "delta_spread": pl.Float64, "mse_reduction": pl.Float64, "reason": pl.String}
    return pl.DataFrame(records, schema=schema).sort(["fold", "decision_time", "candidate", "reference"])


def summarize_lazy(frame: pl.LazyFrame, keys: list[str]) -> pl.DataFrame:
    """Bounded aggregate over all fold partitions, preserving time/row weights."""
    aggregates = [pl.len().alias("time_points")]
    aggregates += [pl.col(c).sum().alias(c) for c in ("eligible", "features_valid", "predicted", "evaluated")]
    for name in ("ic", "rank_ic", "spread"):
        aggregates += [pl.col(name).count().alias(f"{name}_count"), pl.col(name).mean().alias(f"mean_{name}"),
                       pl.col(name).std(ddof=1).alias(f"{name}_std"),
                       (pl.col(name) > 0).mean().alias(f"{name}_positive_fraction")]
    aggregates += [pl.when(pl.col("sse").is_not_null()).then(pl.col("evaluated")).otherwise(0).sum().alias("numeric_count")]
    aggregates += [pl.col(c).sum().alias(f"_{c}") for c in ("sse", "sae", "sum_y", "sum_y2", "reference_sse")]
    result = frame.group_by(keys).agg(aggregates).collect(engine="streaming").sort(keys)
    rows = []
    for item in result.iter_rows(named=True):
        n = item["numeric_count"]
        denom = item["_sum_y2"]-item["_sum_y"]**2/n if n else 0
        item.update(mse=item["_sse"]/n if n else None, mae=item["_sae"]/n if n else None,
                    r2_test_mean=1-item["_sse"]/denom if denom > 1e-30 else None,
                    skill_vs_train_mean=1-item["_sse"]/item["_reference_sse"] if n and item["_reference_sse"] > 1e-30 else None,
                    numeric_reason="NOT_APPLICABLE" if item.get("method") == "equal_weight" else ("ZERO_DENOMINATOR_OR_NO_SCORED_ROWS" if not n or denom <= 1e-30 or item["_reference_sse"] <= 1e-30 else None))
        for metric in ("ic", "rank_ic", "spread"):
            std = item[f"{metric}_std"]
            item[f"{metric}_ir"] = item[f"mean_{metric}"]/std if std and std > 0 else None
        rows.append({k: v for k, v in item.items() if not k.startswith("_")})
    return pl.DataFrame(rows, infer_schema_length=None) if rows else pl.DataFrame()
