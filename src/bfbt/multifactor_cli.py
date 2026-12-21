"""CLI for explicit multifactor studies and reviewed portfolio hand-offs."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Annotated, Callable

import polars as pl
import typer
import yaml

from bfbt.application.multifactor import plan_multifactor, run_multifactor
from bfbt.application.multifactor_portfolio import (
    PortfolioChoice, baseline_choice, build_reviewed_schedule, draft_portfolio,
    freeze_portfolio, run_reviewed_matrix,
)
from bfbt.artifacts.multifactor import load_study, write_json
from bfbt.config.loader import project_root
from bfbt.config.multifactor import MultifactorStudySpec
from bfbt.data.hashing import sha256_file
from bfbt.data.manifests import DatasetSnapshotManifest
from bfbt.research.multifactor.panel import MultifactorError, publish_panel

app = typer.Typer(no_args_is_help=True, help="Plan causal OOS studies and reviewed portfolio hand-offs.")


def _mapping(path: Path) -> dict:
    value = yaml.safe_load(path.read_text())
    if not isinstance(value, dict):
        raise MultifactorError("MAPPING_DOCUMENT_REQUIRED")
    return value


def _spec(path: Path) -> MultifactorStudySpec:
    return MultifactorStudySpec.model_validate(_mapping(path))


def _storage(path: Path) -> Path:
    root = project_root()/"data"/"backtest"
    resolved = (path if path.is_absolute() else project_root()/path).resolve()
    if not resolved.is_relative_to(root.resolve()) or resolved == root.resolve():
        raise MultifactorError("OUTPUT_MUST_BE_BELOW_DATA_BACKTEST")
    return resolved


def _emit(operation: Callable):
    try:
        value = operation()
        if hasattr(value, "model_dump"):
            value = value.model_dump(mode="json")
        typer.echo(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=str))
    except (ValueError, OSError, KeyError, TypeError, RuntimeError, pl.exceptions.PolarsError) as exc:
        typer.echo(f"Multifactor error: {exc}", err=True)
        raise typer.Exit(code=2) from exc


@app.command("schema")
def schema():
    """Print the strict study and portfolio-choice schemas without side effects."""
    _emit(lambda: {"study": MultifactorStudySpec.model_json_schema(), "portfolio_choice": PortfolioChoice.model_json_schema()})


@app.command("panel-build")
def panel_build(
    spec: Annotated[Path, typer.Option()], input_panel: Annotated[Path, typer.Option()],
    snapshot_manifest: Annotated[Path, typer.Option()], output: Annotated[Path, typer.Option()],
    allow_write: Annotated[bool, typer.Option("--allow-write")] = False,
    partition_seconds: Annotated[int, typer.Option(min=1)] = 86400,
):
    """Validate and partition a raw wide panel, bound to an exact snapshot manifest."""
    def operation():
        config = _spec(spec)
        snapshot = DatasetSnapshotManifest.model_validate(_mapping(snapshot_manifest))
        if sha256_file(snapshot_manifest) != config.snapshot_sha256 or snapshot.dataset_id != config.dataset_id or snapshot.dataset_version != config.dataset_version:
            raise MultifactorError("SNAPSHOT_MANIFEST_IDENTITY_MISMATCH")
        if not any(d.dataset_name == "bars" and d.dataset_version == config.bars_version for d in snapshot.datasets):
            raise MultifactorError("SNAPSHOT_BARS_VERSION_MISMATCH")
        return {"panel_manifest": publish_panel(pl.scan_parquet(input_panel), config, _storage(output), allow_write=allow_write,
                    partition_seconds=partition_seconds,
                    source_evidence=({"kind": "dataset_snapshot", "sha256": sha256_file(snapshot_manifest)},
                                     {"kind": "caller_supplied_raw_factor_panel", "sha256": sha256_file(input_panel),
                                      "qualification": "Factor formulas and original label publication times are caller-provided facts"}))}
    _emit(operation)


@app.command("plan")
def plan(spec: Annotated[Path, typer.Option()], panel: Annotated[Path, typer.Option()]):
    """Inspect local coverage, folds, causal contracts and resource budgets; no writes."""
    _emit(lambda: plan_multifactor(_spec(spec), panel))


@app.command("run")
def run(
    spec: Annotated[Path, typer.Option()], panel: Annotated[Path, typer.Option()],
    output_root: Annotated[Path, typer.Option()] = Path("data/backtest/research_runs"),
    allow_research: Annotated[bool, typer.Option("--allow-research")] = False,
    allow_write: Annotated[bool, typer.Option("--allow-write")] = False,
    include_holdout: Annotated[bool, typer.Option("--include-holdout")] = False,
    stop_after_folds: Annotated[int | None, typer.Option(min=1)] = None,
):
    """Execute/resume authorized bounded research; never download or run Event."""
    _emit(lambda: run_multifactor(_spec(spec), panel, _storage(output_root), allow_research=allow_research,
                                allow_write=allow_write, include_holdout=include_holdout, stop_after_folds=stop_after_folds))


@app.command("inspect")
def inspect(study: Annotated[Path, typer.Argument()]):
    """Verify the complete immutable study inventory."""
    _emit(lambda: load_study(study))


@app.command("portfolio-template")
def portfolio_template(
    spec: Annotated[Path, typer.Option()], feature_set: Annotated[str, typer.Option()],
    method: Annotated[str, typer.Option()], fee_bps: Annotated[float, typer.Option(min=0)],
    slippage_bps: Annotated[float, typer.Option(min=0)],
    expected_turnover: Annotated[float, typer.Option(min=0)],
    local_missing_price: Annotated[bool, typer.Option("--local-missing-price")] = False,
):
    """Print an expanded baseline for review, with explicit trading cost assumptions."""
    _emit(lambda: baseline_choice(_spec(spec), feature_set=feature_set, method=method, fee_bps=fee_bps,
                                 slippage_bps=slippage_bps, expected_turnover_per_rebalance=expected_turnover, local_missing_price=local_missing_price))


@app.command("portfolio-draft")
def portfolio_draft(
    study: Annotated[Path, typer.Option()], choice: Annotated[Path, typer.Option()],
    trade_bars: Annotated[Path, typer.Option()], snapshot_sha256: Annotated[str, typer.Option()],
    mark_bars: Annotated[Path | None, typer.Option()] = None,
    funding: Annotated[Path | None, typer.Option()] = None,
    funding_schedule: Annotated[Path | None, typer.Option()] = None,
):
    """Print a read-only portfolio draft and its review/cost requirements."""
    def operation():
        files = {"trade": str(trade_bars)}
        if mark_bars:
            files["mark"] = str(mark_bars)
        if funding:
            files["funding"] = str(funding)
        if funding_schedule:
            files["funding_schedule"] = str(funding_schedule)
        return draft_portfolio(study, PortfolioChoice.model_validate(_mapping(choice)), files, market_snapshot_sha256=snapshot_sha256)
    _emit(operation)


@app.command("portfolio-freeze")
def portfolio_freeze(
    draft: Annotated[Path, typer.Option()], choice: Annotated[Path, typer.Option()],
    reviewer: Annotated[str, typer.Option()], rationale: Annotated[str, typer.Option()],
    reviewed_at: Annotated[str, typer.Option(help="Explicit UTC review time.")],
    output_root: Annotated[Path, typer.Option()] = Path("data/backtest/research_studies/portfolio_reviews"),
    allow_write: Annotated[bool, typer.Option("--allow-write")] = False,
    acknowledge_cost: Annotated[bool, typer.Option("--acknowledge-cost")] = False,
):
    """Record a human decision and freeze the exact final portfolio configuration."""
    _emit(lambda: {"frozen_record": freeze_portfolio(_mapping(draft), PortfolioChoice.model_validate(_mapping(choice)),
                  _storage(output_root), reviewer=reviewer, rationale=rationale,
                  reviewed_at=datetime.fromisoformat(reviewed_at.replace("Z", "+00:00")),
                  allow_write=allow_write, acknowledged_cost=acknowledge_cost)})


@app.command("portfolio-schedule")
def portfolio_schedule(
    frozen: Annotated[Path, typer.Option()], output: Annotated[Path, typer.Option()],
    allow_write: Annotated[bool, typer.Option("--allow-write")] = False,
):
    """Export a schedule from the reviewed configuration, without running Matrix."""
    def operation():
        if not allow_write:
            raise MultifactorError("SCHEDULE_WRITE_NOT_AUTHORIZED")
        root = _storage(output)
        if root.exists():
            raise MultifactorError("SCHEDULE_OUTPUT_EXISTS")
        schedule = build_reviewed_schedule(frozen)
        root.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".schedule-", dir=root.parent))
        try:
            schedule.frame.write_parquet(staging/"target_schedule.parquet")
            write_json(staging/"rebalance_times.json", [t.isoformat() for t in schedule.rebalance_times])
            write_json(staging/"schedule.json", {"schedule_id": schedule.schedule_id, "parent_manifest_sha256": schedule.parent_manifest_sha256,
                                               "target_sha256": sha256_file(staging/"target_schedule.parquet")})
            os.rename(staging, root)
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        return {"schedule_id": schedule.schedule_id, "directory": str(root)}
    _emit(operation)


@app.command("portfolio-matrix-run")
def portfolio_matrix_run(
    frozen: Annotated[Path, typer.Option()],
    output_root: Annotated[Path, typer.Option()] = Path("data/backtest/research_runs"),
    allow_research: Annotated[bool, typer.Option("--allow-research")] = False,
    allow_write: Annotated[bool, typer.Option("--allow-write")] = False,
):
    """Run existing Matrix accounting from the frozen human-reviewed hand-off."""
    _emit(lambda: run_reviewed_matrix(frozen, _storage(output_root), allow_research=allow_research, allow_write=allow_write))


@app.command('report-rebuild')
def report_rebuild(
    study: Annotated[Path, typer.Argument(help='Existing immutable mf-* study directory.')],
    output_root: Annotated[Path, typer.Option()] = Path('data/backtest/reports/multifactor'),
    allow_write: Annotated[bool, typer.Option('--allow-write')] = False,
    matrix_run: Annotated[Path | None, typer.Option(help='Optional verified fm-* directory from this study.')] = None,
):
    """Verify a study and render new bilingual reports, without training or research."""
    from bfbt.application.multifactor_reports import rebuild_multifactor_reports
    _emit(lambda: rebuild_multifactor_reports(study,_storage(output_root),allow_write=allow_write,matrix_run=matrix_run))
