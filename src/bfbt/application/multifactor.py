"""Read-only plans and recoverable bounded multifactor research publication."""

from __future__ import annotations

import json
import os
import platform
import shutil
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import polars as pl

from bfbt.artifacts.environment import capture_environment
from bfbt.artifacts.multifactor import inventory, load_study, verify_inventory, write_json
from bfbt.config.durations import duration_seconds
from bfbt.config.multifactor import MultifactorStudySpec
from bfbt.data.hashing import content_sha256, sha256_file
from bfbt.reports.multifactor import write_multifactor_reports
from bfbt.research.multifactor.evaluation import METRIC_SCHEMA, summarize_lazy
from bfbt.research.multifactor.numerics import SOLVER_VERSION
from bfbt.research.multifactor.panel import MultifactorError, load_panel
from bfbt.research.multifactor.rolling import check_memory, rss_mb, run_fold


def _json_fold(fold: dict[str, object]) -> dict[str, object]:
    return {k: v.isoformat() if isinstance(v, datetime) else v for k, v in fold.items()}


def plan_multifactor(spec: MultifactorStudySpec, panel_manifest: Path) -> dict[str, object]:
    manifest, scan = load_panel(panel_manifest, spec)
    folds, largest, disk_estimate = [], 0, 0
    routes = len(spec.feature_sets)*3
    for fold in spec.folds():
        bounds = scan.select(
            ((pl.col("decision_time") >= fold["train_start"]) & (pl.col("decision_time") < fold["test_start"])).sum().alias("train"),
            ((pl.col("decision_time") >= fold["test_start"]) & (pl.col("decision_time") < fold["test_end"])).sum().alias("test"),
            pl.col("decision_time").filter((pl.col("decision_time") >= fold["train_start"]) & (pl.col("decision_time") < fold["test_start"])).n_unique().alias("train_times"),
            pl.col("decision_time").filter((pl.col("decision_time") >= fold["test_start"]) & (pl.col("decision_time") < fold["test_end"])).n_unique().alias("test_times"),
        ).collect(engine="streaming").row(0, named=True)
        if bounds["train"] > spec.max_train_rows or bounds["test"] > spec.max_test_rows:
            raise MultifactorError("PLANNED_FOLD_ROW_BUDGET_EXCEEDED")
        estimated = (bounds["train"]*(1400+len(spec.features)*180) + bounds["test"]*(1400+len(spec.features)*180+routes*1200))
        largest = max(largest, estimated)
        disk_estimate += bounds["test"]*routes*240+bounds["train"]*len(spec.features)*40
        folds.append({**_json_fold(fold), "raw_train_rows": bounds["train"], "raw_test_rows": bounds["test"],
                      "observed_train_times": bounds["train_times"], "observed_test_times": bounds["test_times"],
                      "missing_train_times": duration_seconds(spec.train_length)//duration_seconds(spec.decision_interval)-bounds["train_times"],
                      "missing_test_times": duration_seconds(spec.test_length)//duration_seconds(spec.decision_interval)-bounds["test_times"],
                      "estimated_working_bytes": estimated})
    report_estimate = len(folds)*routes*(max(len(s.features) for s in spec.feature_sets)*2000+12000)
    largest = max(largest, report_estimate)
    if largest+128*1024**2 > spec.max_rss_mb*1024**2:
        raise MultifactorError("PLANNED_RSS_BUDGET_EXCEEDED")
    if disk_estimate > spec.max_disk_mb*1024**2:
        raise MultifactorError("PLANNED_DISK_BUDGET_EXCEEDED")
    covered_end = spec.folds()[-1]["test_end"]
    plan = {"schema_version": "multifactor-plan/v1", "spec_hash": content_sha256(spec),
            "panel_hash": manifest.identity, "folds": folds, "routes": routes,
            "uncovered_tail": [covered_end.isoformat(), spec.end.isoformat()] if covered_end < spec.end else None,
            "required_history_from": (spec.start-timedelta(seconds=duration_seconds(spec.train_length)+max(f.warmup_seconds for f in spec.features))).isoformat(),
            "required_market_tail_to": (covered_end+timedelta(seconds=spec.entry_delay_bars*duration_seconds(spec.base_interval)+duration_seconds(spec.horizon)+duration_seconds(spec.base_interval))).isoformat(),
            "estimated_working_bytes": largest, "estimated_output_bytes": disk_estimate,
            "actions": ["local_read", "research_execution", "artifact_write"],
            "warnings": ["No automatic promotion; no cost-adjusted portfolio result", "Purged training counts are finalized per fold", "RSS estimates are conservative; runtime gates remain active"]}
    plan["plan_hash"] = content_sha256(plan)
    return plan


def _disk_gate(work: Path, spec: MultifactorStudySpec) -> int:
    size = sum(p.stat().st_size for p in work.rglob("*") if p.is_file())
    if size > spec.max_disk_mb*1024**2:
        raise MultifactorError("WORKSPACE_DISK_BUDGET_EXCEEDED")
    return size


def _run_multifactor(
    spec: MultifactorStudySpec, panel_manifest: Path, output_root: Path, *,
    allow_research: bool = False, allow_write: bool = False, include_holdout: bool = False,
    workspace_root: Path | None = None, stop_after_folds: int | None = None,
    project_root: Path | None = None,
) -> dict[str, object]:
    if not allow_research or not allow_write:
        raise MultifactorError("RESEARCH_AND_WRITE_AUTHORIZATION_REQUIRED")
    if include_holdout and (spec.holdout_start is None or spec.holdout_freeze_hash != spec.freeze_hash):
        raise MultifactorError("HOLDOUT_FREEZE_REQUIRED")
    plan = plan_multifactor(spec, panel_manifest)
    panel, scan = load_panel(panel_manifest, spec)
    environment = json.loads(capture_environment(project_root or Path(__file__).resolve().parents[3]).to_json())
    identity = {"spec_hash": content_sha256(spec), "panel_hash": panel.identity, "environment": environment,
                "include_holdout": include_holdout, "solver": SOLVER_VERSION}
    run_id = "mf-"+content_sha256(identity)[:24]
    final = output_root/run_id
    if final.exists():
        return load_study(final)
    workspace_root = workspace_root or output_root.parent/"workspaces"/"multifactor"
    work = workspace_root/run_id
    work.mkdir(parents=True, exist_ok=True)
    identity_file = work/"identity.json"
    if identity_file.exists():
        if json.loads(identity_file.read_text()) != identity:
            raise MultifactorError("WORKSPACE_IDENTITY_MISMATCH")
    else:
        if any(work.iterdir()):
            raise MultifactorError("UNIDENTIFIED_WORKSPACE")
        write_json(identity_file, identity)
        write_json(work/"resolved_config.json", spec.model_dump(mode="json"))
        write_json(work/"plan.json", plan)
        write_json(work/"input_manifest.json", panel.model_dump(mode="json"))
    progress_file = work/"progress.json"
    progress = json.loads(progress_file.read_text()) if progress_file.exists() else {}
    # Only incomplete fold staging directories are disposable under this verified workspace.
    for leftover in work.glob(".fold-*"):
        if leftover.is_dir():
            shutil.rmtree(leftover)
    metadata, count = [], 0
    observations = []
    execution_id = uuid.uuid4().hex
    for fold in spec.folds():
        key = f"fold-{fold['fold']:04d}"
        directory = work/key
        if directory.exists():
            manifest_path = directory/"manifest.json"
            digest = sha256_file(manifest_path)
            if key in progress and progress[key] != digest:
                raise MultifactorError("COMPLETED_FOLD_TAMPERED")
            fold_manifest = json.loads(manifest_path.read_text())
            if fold_manifest["identity"] != {"run_id": run_id, "fold": _json_fold(fold)}:
                raise MultifactorError("FOLD_IDENTITY_MISMATCH")
            verify_inventory(directory, fold_manifest["files"])
            info = json.loads((directory/"fold.json").read_text())
        else:
            check_memory(spec)
            staging = Path(tempfile.mkdtemp(prefix=".fold-", dir=work))
            try:
                if fold["phase"] == "holdout" and not include_holdout:
                    tables, info = {}, {**_json_fold(fold), "status": "sealed", "reason": "HOLDOUT_NOT_OPENED", "models": [], "correlations": []}
                else:
                    tables, info = run_fold(scan, spec, fold)
                observations.append({"fold": fold["fold"], **info.pop("_runtime", {})})
                for name, frame in tables.items():
                    frame.write_parquet(staging/f"{name}.parquet")
                write_json(staging/"fold.json", info)
                fold_manifest = {"identity": {"run_id": run_id, "fold": _json_fold(fold)}, "files": inventory(staging)}
                write_json(staging/"manifest.json", fold_manifest)
                _disk_gate(work, spec)
                os.rename(staging, directory)
                count += 1
            except Exception:
                shutil.rmtree(staging, ignore_errors=True)
                raise
        progress[key] = sha256_file(directory/"manifest.json")
        write_json(progress_file, progress)
        metadata.append(info)
        observations_root = workspace_root/"runtime"/run_id
        observations_root.mkdir(parents=True, exist_ok=True)
        write_json(observations_root/f"{execution_id}.json", {"run_id": run_id, "execution_id": execution_id,
                   "current_rss_mb": rss_mb(), "newly_computed_folds": observations})
        if stop_after_folds is not None and count >= stop_after_folds:
            return {"run_id": run_id, "status": "running", "completed_folds": len(metadata), "workspace": str(work)}
    metric_files = sorted(work.glob("fold-*/metrics_by_time.parquet"))
    metric_scan = pl.scan_parquet(metric_files) if metric_files else pl.DataFrame(schema=METRIC_SCHEMA).lazy()
    all_metrics = summarize_lazy(metric_scan, ["set", "method"])
    per_fold = summarize_lazy(metric_scan, ["fold", "phase", "set", "method"])
    per_phase = summarize_lazy(metric_scan, ["phase", "set", "method"])
    all_metrics.write_parquet(work/"metrics_summary.parquet")
    per_fold.write_parquet(work/"metrics_by_fold.parquet")
    per_phase.write_parquet(work/"metrics_by_phase.parquet")
    comparison_files = sorted(work.glob("fold-*/comparisons.parquet"))
    comparison_summary = []
    if comparison_files:
        pair_scan = pl.scan_parquet(comparison_files)
        expressions = [pl.len().alias("planned_time_points")]
        for metric in ("delta_ic", "delta_rank_ic", "delta_spread", "mse_reduction"):
            expressions += [pl.col(metric).mean().alias(f"mean_{metric}"), pl.col(metric).count().alias(f"paired_{metric}_count"), (pl.col(metric) > 0).mean().alias(f"positive_{metric}_fraction")]
        for name, keys in (("comparison_summary", ["candidate", "reference"]), ("comparisons_by_fold", ["fold", "candidate", "reference"])):
            frame = pair_scan.group_by(keys).agg(expressions).collect(engine="streaming").sort(keys)
            frame.write_parquet(work/f"{name}.parquet")
            if name == "comparison_summary":
                comparison_summary = frame.to_dicts()
    coefficient_files = sorted(work.glob("fold-*/coefficients.parquet"))
    if coefficient_files:
        coefficient_stats = pl.scan_parquet(coefficient_files).sort(["set", "method", "feature", "fold"]).with_columns(
            (pl.col("coefficient").sign() != pl.col("coefficient").shift().over(["set", "method", "feature"]).sign()).alias("sign_change")
        ).group_by(["set", "method", "feature"]).agg(pl.len().alias("fold_count"), pl.col("coefficient").mean().alias("mean"), pl.col("coefficient").std().alias("std"), pl.col("sign_change").sum().alias("sign_changes")).collect(engine="streaming").sort(["set", "method", "feature"])
        coefficient_stats.write_parquet(work/"coefficient_stability.parquet")
    summary = {"schema_version": "multifactor-summary/v1", "run_id": run_id,
               "status": "incomplete" if any(f["status"] not in ("succeeded", "sealed") for f in metadata) else ("sealed" if all(f["status"] == "sealed" for f in metadata) else "succeeded"),
               "metrics": all_metrics.to_dicts(), "comparisons": comparison_summary,
               "sealed_folds": sum(f["status"] == "sealed" for f in metadata),
               "failed_or_blocked_folds": sum(f["status"] not in ("succeeded", "sealed") for f in metadata),
               "solver": SOLVER_VERSION, "numeric_dtype": "Float64", "python": platform.python_version(),
               "uncovered_tail": plan["uncovered_tail"], "costs_included": False,
               "warnings": ["Descriptive OOS evidence; no automatic promotion or profitability claim", "Equal-weight numeric errors are not applicable", "Overlapping labels do not imply independent observations"]}
    write_json(work/"summary.json", summary)
    write_json(work/"signal_manifest.json", {"schema_version": "multifactor-signal/v1", "run_id": run_id,
                                            "spec_hash": content_sha256(spec), "snapshot_sha256": spec.snapshot_sha256,
                                            "universe_version": spec.universe_version,
                                            "partitions": [f"fold-{f['fold']:04d}/predictions.parquet" for f in metadata if f["status"] != "sealed"],
                                            "label_access_required": False})
    write_multifactor_reports(work, summary, metadata)
    check_memory(spec)
    current_panel, _ = load_panel(panel_manifest, spec)
    if current_panel.identity != panel.identity:
        raise MultifactorError("PANEL_CHANGED_DURING_RESEARCH")
    if json.loads(capture_environment(project_root or Path(__file__).resolve().parents[3]).to_json()) != environment:
        raise MultifactorError("SOURCE_OR_ENVIRONMENT_CHANGED_DURING_RESEARCH")
    size = _disk_gate(work, spec)
    files = inventory(work)
    manifest = {"schema_version": "multifactor-research/v1", "run_id": run_id, "identity": identity,
                "status": summary["status"], "files": files, "result_hash": content_sha256(files),
                "artifact_bytes_before_manifest": size}
    write_json(work/"manifest.json", manifest)
    output_root.mkdir(parents=True, exist_ok=True)
    os.rename(work, final)
    return load_study(final)


def run_multifactor(
    spec: MultifactorStudySpec, panel_manifest: Path, output_root: Path, *,
    allow_research: bool = False, allow_write: bool = False, include_holdout: bool = False,
    workspace_root: Path | None = None, stop_after_folds: int | None = None,
    project_root: Path | None = None,
) -> dict[str, object]:
    """Serialize workspace mutation with a fixed-inode, nonblocking local lock."""
    if not allow_research or not allow_write:
        raise MultifactorError("RESEARCH_AND_WRITE_AUTHORIZATION_REQUIRED")
    import fcntl
    workspace = workspace_root or output_root.parent/"workspaces"/"multifactor"
    # Validate before creating any execution state.
    plan_multifactor(spec, panel_manifest)
    workspace.mkdir(parents=True, exist_ok=True)
    with (workspace/".execution.lock").open("a+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise MultifactorError("MULTIFACTOR_WORKSPACE_BUSY") from exc
        try:
            return _run_multifactor(spec, panel_manifest, output_root, allow_research=allow_research,
                                   allow_write=allow_write, include_holdout=include_holdout,
                                   workspace_root=workspace, stop_after_folds=stop_after_folds, project_root=project_root)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
