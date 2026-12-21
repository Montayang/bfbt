"""Human-reviewed portfolio hand-off, reusing portfolio construction and Matrix.

PortfolioConfig describes the existing stateless target builder. BacktestConfig
describes Matrix accounting. Both are frozen and their overlapping sizing fields
must agree; no V1 accounting engine is called.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

import polars as pl
from pydantic import Field, model_validator

from bfbt.artifacts.matrix import MatrixResearchStore
from bfbt.artifacts.multifactor import load_study, prediction_scan, write_json
from bfbt.config.backtest import BacktestConfig, PortfolioConfig
from bfbt.config.common import StrictModel
from bfbt.config.durations import duration_seconds
from bfbt.config.multifactor import MultifactorStudySpec
from bfbt.data.hashing import content_sha256, sha256_file
from bfbt.engine.costs import fee_rate, slippage_rate
from bfbt.engine.fast_matrix.capabilities import plan_backend
from bfbt.engine.fast_matrix.chunked import run_fast_matrix_chunked
from bfbt.engine.fast_matrix.kernel import run_fast_matrix
from bfbt.engine.fast_matrix.target_schedule import TARGET_SCHEDULE_SCHEMA, build_target_schedule
from bfbt.portfolio.constraints import construct_portfolio
from bfbt.research.multifactor.panel import MultifactorError


class PortfolioChoice(StrictModel):
    schema_version: Literal["multifactor-portfolio-choice/v1"] = "multifactor-portfolio-choice/v1"
    template_version: str = Field(min_length=1)
    feature_set: str
    method: Literal["equal_weight", "ols", "ridge"]
    rules: PortfolioConfig
    execution: BacktestConfig
    signal_missing: Literal["error", "flatten"]
    terminal: Literal["flatten"] = "flatten"
    expected_turnover_per_rebalance: float = Field(ge=0)
    expected_gross_return_bps: float | None = Field(default=None, ge=0)
    max_acceptable_cost_share: float = Field(default=.5, gt=0, le=1)
    max_schedule_rows: int = Field(default=200_000, ge=1)

    @model_validator(mode="after")
    def compatible(self) -> "PortfolioChoice":
        decision = plan_backend(self.execution)
        if decision.selected_backend != "fast_matrix" or self.execution.engine.purpose != "research":
            raise ValueError("MATRIX_RESEARCH_CONFIG_REQUIRED")
        portfolio = self.execution.portfolio
        if portfolio.selection.mode != "rank_set" or portfolio.selection.lag != 0 or portfolio.selection.clock != "rebalance":
            raise ValueError("HANDOFF_REQUIRES_STATELESS_PORTFOLIO_RULES")
        sizing = portfolio.sizing
        if sizing.mode != "target_weight" or sizing.weighting != self.rules.weighting or sizing.target_gross_exposure != self.rules.gross_exposure or sizing.target_net_exposure != self.rules.net_exposure:
            raise ValueError("RULE_AND_ACCOUNT_SIZING_MISMATCH")
        if self.rules.weighting == "inverse_volatility":
            raise ValueError("VOLATILITY_INPUT_NOT_BOUND_IN_V1_HANDOFF")
        if self.rules.max_turnover is not None:
            raise ValueError("MATRIX_UNSUPPORTED_STATEFUL_TURNOVER_CONSTRAINT")
        if self.execution.run.start is None or self.execution.run.end is None:
            raise ValueError("EXPLICIT_MATRIX_PERIOD_REQUIRED")
        return self


def baseline_choice(
    spec: MultifactorStudySpec, *, feature_set: str, method: str, fee_bps: float,
    slippage_bps: float, expected_turnover_per_rebalance: float, local_missing_price: bool = False,
) -> PortfolioChoice:
    """A fully expanded top/bottom 20% equal-weight template for human review."""
    rules = PortfolioConfig()
    config = BacktestConfig.model_validate({
        "config_version": "v2", "engine": {"backend": "fast_matrix", "purpose": "research"},
        "run": {"name": spec.study_alias, "start": spec.start, "end": spec.end, "dataset_version": spec.dataset_version},
        "schedule": {"factor_interval": spec.decision_interval, "rebalance_interval": spec.decision_interval, "signal_delay_bars": spec.entry_delay_bars},
        # Selection is performed by the separately frozen stateless rules below.
        "portfolio": {"selection": {"long": {"ranks": [1]}, "short": {"ranks": [2]}},
                      "sizing": {"mode": "target_weight", "weighting": rules.weighting,
                                 "target_gross_exposure": rules.gross_exposure, "target_net_exposure": rules.net_exposure}},
        "execution": {"fee": {"model": "fixed_bps", "taker_bps": fee_bps}, "slippage": {"model": "fixed_bps", "bps": slippage_bps}, "funding": {"enabled": False}},
        "valuation": {"price": "trade_close"},
        "risk": {"leverage": 2., "evaluation_interval": spec.base_interval, "trigger_price": "trade",
                 "intrabar_conflict": "worst_case", "reentry_policy": "next_scheduled_rebalance"},
        "capital": {"initial_equity": 10_000.},
    })
    if local_missing_price:
        config = BacktestConfig.model_validate({**config.model_dump(mode="json"), "matrix_missing_price": {"audit_storage": {}}})
    return PortfolioChoice(template_version="top-bottom-20pct-equal/v3-disk-audit" if local_missing_price else "top-bottom-20pct-equal/v1", feature_set=feature_set, method=method,
                           rules=rules, execution=config, signal_missing="error",
                           expected_turnover_per_rebalance=expected_turnover_per_rebalance)


def _market_inputs(files: dict[str, str]) -> dict[str, dict[str, object]]:
    if "trade" not in files or set(files)-{"trade", "mark", "funding", "funding_schedule"}:
        raise MultifactorError("INVALID_MARKET_INPUT_SET")
    bound = {}
    for key, name in files.items():
        path = Path(name).resolve()
        if path.suffix != ".parquet" or not path.is_file():
            raise MultifactorError("EXPLICIT_MARKET_PARQUET_REQUIRED")
        bound[key] = {"path": str(path), "sha256": sha256_file(path), "bytes": path.stat().st_size}
    return bound


def _choice_preflight(study: Path, choice: PortfolioChoice, manifest: dict[str, object]) -> dict[str, object]:
    if manifest["status"] != "succeeded":
        raise MultifactorError("COMPLETE_STUDY_REQUIRED_FOR_HANDOFF")
    spec = MultifactorStudySpec.model_validate_json((study/"resolved_config.json").read_text())
    config = choice.execution
    if choice.feature_set not in {s.name for s in spec.feature_sets}:
        raise MultifactorError("UNKNOWN_FEATURE_SET")
    start, end = config.run.start, config.run.end
    full_end = spec.folds()[-1]["test_end"]
    if not spec.start <= start < end <= full_end:
        raise MultifactorError("HANDOFF_OUTSIDE_OOS_INTERVAL")
    rebalance = duration_seconds(config.schedule.rebalance_interval)
    clock = duration_seconds(spec.decision_interval)
    if rebalance % clock or (start-spec.start).total_seconds() % clock or (end-start).total_seconds() % rebalance:
        raise MultifactorError("HANDOFF_CLOCK_MISMATCH")
    if config.schedule.factor_interval != spec.decision_interval or config.schedule.signal_delay_bars != spec.entry_delay_bars or config.risk.evaluation_interval != spec.base_interval or config.run.dataset_version != spec.dataset_version:
        raise MultifactorError("HANDOFF_CLOCK_OR_DATASET_MISMATCH")
    n = math.ceil((end-start).total_seconds()/rebalance)
    # Includes the explicit terminal liquidation, conservatively estimated.
    drag_bps = (n+1)*choice.expected_turnover_per_rebalance*(fee_rate(config.execution.fee)+slippage_rate(config.execution.slippage))*10_000
    gross = choice.expected_gross_return_bps
    excessive = drag_bps/gross > choice.max_acceptable_cost_share if gross and gross > 0 else drag_bps >= 100
    scan = prediction_scan(study, manifest).filter((pl.col("set") == choice.feature_set) & (pl.col("method") == choice.method) & (pl.col("decision_time") >= start) & (pl.col("decision_time") < end))
    count = scan.select(pl.len()).collect().item()
    if count > choice.max_schedule_rows:
        raise MultifactorError("HANDOFF_SCHEDULE_ROW_BUDGET")
    mapping = scan.select("fold", "model_id").unique().sort(["fold", "model_id"]).collect(engine="streaming").to_dicts()
    if not mapping:
        raise MultifactorError("NO_OOS_SIGNALS_FOR_HANDOFF")
    signal = json.loads((study/"signal_manifest.json").read_text())
    models = {row["model_id"] for row in mapping if row["model_id"]}
    for fold in spec.folds():
        if fold["phase"] == "holdout" and not manifest["identity"]["include_holdout"] and start < fold["test_end"] and end > fold["test_start"]:
            raise MultifactorError("SEALED_HOLDOUT_IN_HANDOFF")
    return {"snapshot_sha256": spec.snapshot_sha256, "universe_version": spec.universe_version,
            "models": mapping, "model_ids": sorted(models), "signal_manifest_sha256": sha256_file(study/"signal_manifest.json"),
            "predicted_rows": count, "rebalance_count": n, "estimated_cost_drag_bps": drag_bps,
            "required_acknowledgements": ["COST_DRAG_CONFIRMATION_REQUIRED"] if excessive else [],
            "execution_end": (end+timedelta(seconds=(spec.entry_delay_bars+1)*duration_seconds(spec.base_interval))).isoformat(),
            "signal_schema": signal["schema_version"]}


def draft_portfolio(
    study: Path, baseline: PortfolioChoice, market_files: dict[str, str], *,
    market_snapshot_sha256: str,
) -> dict[str, object]:
    manifest = load_study(study)
    preflight = _choice_preflight(study, baseline, manifest)
    if market_snapshot_sha256 != preflight["snapshot_sha256"]:
        raise MultifactorError("MARKET_SNAPSHOT_MISMATCH")
    market = _market_inputs(market_files)
    if baseline.execution.valuation.price == "mark_close" and "mark" not in market or baseline.execution.execution.funding.enabled and "funding" not in market:
        raise MultifactorError("MISSING_MARKET_INPUT")
    if "funding_schedule" in market and (baseline.execution.matrix_missing_price is None or baseline.execution.matrix_missing_price.funding_event_schedule != "explicit_obligations"):
        raise MultifactorError("MATRIX_FUNDING_SCHEDULE_POLICY_REQUIRED")
    if baseline.execution.matrix_missing_price and baseline.execution.execution.funding.enabled and baseline.execution.matrix_missing_price.funding_event_schedule == "explicit_obligations" and "funding_schedule" not in market:
        raise MultifactorError("EXPLICIT_FUNDING_OBLIGATIONS_REQUIRED")
    draft = {"schema_version": "multifactor-portfolio-draft/v1", "state": "awaiting_review",
             "source_study": str(study.resolve()), "source_manifest_sha256": sha256_file(study/"manifest.json"),
             "source_run_id": manifest["run_id"], "market_snapshot_sha256": market_snapshot_sha256,
             "baseline": baseline.model_dump(mode="json"), "market_files": market,
             "preflight": preflight}
    draft["target_preview"] = _target_readiness(study, baseline, manifest, market)
    draft["draft_hash"] = content_sha256(draft)
    return draft


def _differences(before: object, after: object, prefix: str = "") -> list[dict[str, object]]:
    if isinstance(before, dict) and isinstance(after, dict):
        rows = []
        for key in sorted(set(before) | set(after)):
            rows.extend(_differences(before.get(key), after.get(key), f"{prefix}.{key}".strip(".")))
        return rows
    return [] if before == after else [{"field": prefix, "before": before, "after": after}]


def freeze_portfolio(
    draft: dict[str, object], final_choice: PortfolioChoice, root: Path, *, reviewer: str,
    rationale: str, reviewed_at: datetime, allow_write: bool = False,
    acknowledged_cost: bool = False,
) -> Path:
    if not allow_write:
        raise MultifactorError("REVIEW_RECORD_WRITE_NOT_AUTHORIZED")
    if draft.get("schema_version") != "multifactor-portfolio-draft/v1" or draft.get("state") != "awaiting_review" or draft.get("draft_hash") != content_sha256({k: v for k,v in draft.items() if k != "draft_hash"}):
        raise MultifactorError("DRAFT_TAMPERED_OR_NOT_AWAITING_REVIEW")
    if not reviewer.strip() or not rationale.strip() or reviewed_at.tzinfo is None or reviewed_at.utcoffset().total_seconds() != 0:
        raise MultifactorError("EXPLICIT_HUMAN_REVIEW_REQUIRED")
    study = Path(draft["source_study"])
    manifest = load_study(study, expected_manifest_sha256=draft["source_manifest_sha256"])
    preflight = _choice_preflight(study, final_choice, manifest)
    _verify_market(draft["market_files"])
    if final_choice.execution.valuation.price == "mark_close" and "mark" not in draft["market_files"] or final_choice.execution.execution.funding.enabled and "funding" not in draft["market_files"]:
        raise MultifactorError("MISSING_MARKET_INPUT")
    if preflight["required_acknowledgements"] and not acknowledged_cost:
        raise MultifactorError("COST_DRAG_CONFIRMATION_REQUIRED")
    _market_readiness(draft["market_files"], final_choice, preflight)
    target_preview = _target_readiness(study, final_choice, manifest, draft["market_files"])
    final = final_choice.model_dump(mode="json")
    differences = _differences(draft["baseline"], final)
    record = {"schema_version": "multifactor-portfolio-freeze/v1", "state": "frozen",
              "source_study": draft["source_study"], "source_run_id": manifest["run_id"],
              "source_manifest_sha256": draft["source_manifest_sha256"], "draft_hash": draft["draft_hash"],
              "baseline": draft["baseline"], "final": final, "differences": differences,
              "review": {"reviewer": reviewer, "rationale": rationale, "reviewed_at": reviewed_at.isoformat(),
                         "decision": "accept_adjusted" if differences else "accept_baseline"},
              "market_snapshot_sha256": draft["market_snapshot_sha256"], "market_files": draft["market_files"],
              "preflight": preflight, "acknowledged_cost": acknowledged_cost,
              "target_preview": target_preview,
              "portfolio_comparison_hash": _comparison_hash(manifest, final_choice, draft["market_files"]),
              "execution_authorized": False}
    record["freeze_hash"] = content_sha256(record)
    root.mkdir(parents=True, exist_ok=True)
    path = root/f"portfolio-{record['freeze_hash'][:24]}.json"
    if path.exists():
        if json.loads(path.read_text()) != record:
            raise MultifactorError("FROZEN_RECORD_COLLISION")
        return path
    write_json(path, record)
    return path


def _verify_market(market: dict[str, dict[str, object]]) -> None:
    for part in market.values():
        path = Path(part["path"])
        if path.suffix != ".parquet" or not path.is_file() or path.stat().st_size != part["bytes"] or sha256_file(path) != part["sha256"]:
            raise MultifactorError("FROZEN_MARKET_INPUT_TAMPERED")


def _market_readiness(market: dict[str, dict[str, object]], choice: PortfolioChoice, preflight: dict[str, object]) -> None:
    start = choice.execution.run.start
    end = datetime.fromisoformat(preflight["execution_end"])
    for name, part in market.items():
        if name in ("funding", "funding_schedule"):
            continue
        scan = pl.scan_parquet(part["path"])
        required = {"open_time", "close_time", "symbol", "open", "close"}
        if not required <= set(scan.collect_schema().names()):
            raise MultifactorError("MARKET_SCHEMA_INCOMPLETE")
        if choice.execution.matrix_missing_price is not None:
            continue  # Explicit bounded account clock can cover empty-market blocks.
        lo, hi, n = scan.select(pl.col("open_time").min(), pl.col("close_time").max(), pl.len().alias("rows")).collect().row(0)
        if not n or lo > start or hi < end:
            raise MultifactorError("MARKET_TIME_COVERAGE_INCOMPLETE")


def load_frozen_portfolio(path: Path) -> tuple[dict[str, object], PortfolioChoice, dict[str, object]]:
    record = json.loads(path.read_text())
    if record.get("schema_version") != "multifactor-portfolio-freeze/v1" or record.get("state") != "frozen":
        raise MultifactorError("FROZEN_REVIEW_REQUIRED")
    if record.get("freeze_hash") != content_sha256({k:v for k,v in record.items() if k != "freeze_hash"}):
        raise MultifactorError("FROZEN_CONFIGURATION_CHANGED")
    choice = PortfolioChoice.model_validate(record["final"])
    study = Path(record["source_study"])
    manifest = load_study(study, expected_manifest_sha256=record["source_manifest_sha256"])
    preflight = _choice_preflight(study, choice, manifest)
    if preflight != record["preflight"]:
        raise MultifactorError("FROZEN_PREFLIGHT_CHANGED")
    if preflight["required_acknowledgements"] and not record["acknowledged_cost"]:
        raise MultifactorError("COST_DRAG_CONFIRMATION_REQUIRED")
    _verify_market(record["market_files"])
    if record["portfolio_comparison_hash"] != _comparison_hash(manifest, choice, record["market_files"]):
        raise MultifactorError("COMPARISON_IDENTITY_MISMATCH")
    return record, choice, manifest


def build_reviewed_schedule(path: Path):
    record, choice, manifest = load_frozen_portfolio(path)
    study = Path(record["source_study"])
    return _schedule_from_choice(study, choice, manifest, sha256_file(path))


def _schedule_from_choice(study: Path, choice: PortfolioChoice, manifest: dict[str, object], parent_sha256: str):
    spec = MultifactorStudySpec.model_validate_json((study/"resolved_config.json").read_text())
    config = choice.execution
    start, end = config.run.start, config.run.end
    step = duration_seconds(config.schedule.rebalance_interval)
    delay = timedelta(seconds=spec.entry_delay_bars*duration_seconds(spec.base_interval))
    source = prediction_scan(study, manifest).filter((pl.col("set") == choice.feature_set) & (pl.col("method") == choice.method) & (pl.col("decision_time") >= start) & (pl.col("decision_time") < end))
    predictions = source.limit(choice.max_schedule_rows+1).collect(engine="streaming")
    if predictions.height > choice.max_schedule_rows:
        raise MultifactorError("HANDOFF_SCHEDULE_ROW_BUDGET")
    factor_version = f"{manifest['run_id']}/{choice.feature_set}/{choice.method}"
    times, targets = [], []
    time = start
    while time < end:
        if len(times) >= choice.max_schedule_rows:
            raise MultifactorError("HANDOFF_CLOCK_ROW_BUDGET")
        times.append(time+delay)
        part = predictions.filter(pl.col("decision_time") == time)
        valid = part.filter((pl.col("status") == "predicted") & (pl.col("available_at") <= time))
        enough = valid.height >= spec.min_cross_section
        if choice.rules.construction == "long_short_count":
            enough = enough and valid.height >= choice.rules.long_count+choice.rules.short_count
        if valid.height != part.height or not enough:
            if choice.signal_missing == "error":
                raise MultifactorError("MISSING_OR_INSUFFICIENT_PORTFOLIO_SIGNAL")
        else:
            scores = valid.select(pl.col("decision_time").alias("timestamp"), "symbol", pl.col("prediction").alias("value"),
                                 pl.lit(True).alias("is_valid"), pl.lit(factor_version).alias("factor_version"),
                                 pl.lit(spec.universe_version).alias("universe_version"))
            portfolio = construct_portfolio(scores.lazy(), choice.rules, factor_name="multifactor_prediction", factor_version=factor_version, universe_version=spec.universe_version)
            frame = portfolio.frame.collect().join(valid.select(pl.col("decision_time").alias("signal_time"), "symbol", pl.col("model_id").alias("source_signal_id")), on=["signal_time", "symbol"]).with_columns((pl.col("signal_time")+delay).alias("fill_time"))
            targets.append(frame.select(list(TARGET_SCHEDULE_SCHEMA)))
        time += timedelta(seconds=step)
    times.append(end+delay)  # Explicit full empty snapshot liquidates terminal holdings.
    frame = pl.concat(targets) if targets else pl.DataFrame(schema=TARGET_SCHEDULE_SCHEMA)
    return build_target_schedule(frame, rebalance_times=tuple(times), parent_manifest_sha256=parent_sha256)


def _comparison_hash(manifest: dict[str, object], choice: PortfolioChoice, market: dict[str, object]) -> str:
    return content_sha256({"source_run_id": manifest["run_id"], "rules": choice.rules.model_dump(mode="json"),
                           "execution": choice.execution.model_dump(mode="json"), "signal_missing": choice.signal_missing,
                           "terminal": choice.terminal,
                           "market": {key: {"sha256": part["sha256"], "bytes": part["bytes"]} for key,part in market.items()}})


def _target_readiness(study: Path, choice: PortfolioChoice, manifest: dict[str, object], market: dict[str, object]) -> dict[str, object]:
    schedule = _schedule_from_choice(study, choice, manifest, "0"*64)
    targets = schedule.frame.with_columns(pl.col("symbol").cast(pl.String))
    required, previous = [], set()
    for time in schedule.rebalance_times:
        current = set(targets.filter((pl.col("fill_time") == time) & (pl.col("target_weight") != 0))["symbol"].to_list())
        required.extend({"open_time": time, "symbol": symbol} for symbol in sorted(previous | current))
        previous = current
    missing = 0
    samples = []
    if required:
        from bfbt.engine.fast_matrix.missing_price import bounded_collect
        # Only a bounded group of required execution keys enters a join/sort.
        bars = pl.scan_parquet(market["trade"]["path"]).select("open_time", pl.col("symbol").cast(pl.String), "open", "close")
        for offset in range(0, len(required), 1024):
            batch = pl.DataFrame(required[offset:offset+1024]).with_columns(pl.col("open_time").cast(pl.Datetime("ms", "UTC")))
            lo, hi = batch["open_time"].min(), batch["open_time"].max()
            subset = bars.filter((pl.col("open_time") >= lo) & (pl.col("open_time") <= hi)).join(batch.lazy(), on=["open_time", "symbol"], how="semi")
            selected = bounded_collect(subset, choice.execution.performance.max_input_rows_per_chunk, "target readiness")
            if selected.filter(pl.any_horizontal(pl.col(c).is_null() | ~pl.col(c).is_finite() | (pl.col(c) <= 0) for c in ("open", "close"))).height:
                raise MultifactorError("MARKET_FILL_INVALID_PRICE")
            if selected.group_by(["open_time", "symbol"]).len().filter(pl.col("len") > 1).height:
                raise MultifactorError("MARKET_FILL_DUPLICATE")
            absent = batch.join(selected, on=["open_time", "symbol"], how="anti")
            missing += absent.height
            samples.extend(absent.head(max(0, 20-len(samples))).to_dicts())
        if missing and choice.execution.matrix_missing_price is None:
            raise MultifactorError("MARKET_FILL_COVERAGE_INCOMPLETE_OR_DUPLICATE")
    return {"target_rows": targets.height, "rebalance_count_including_terminal": len(schedule.rebalance_times),
            **({"missing_execution_keys": missing, "missing_key_sample": [{k:v.isoformat() if isinstance(v,datetime) else v for k,v in row.items()} for row in samples], "missing_handling": "matrix-local-missing-price/v1; skip additions, retain reductions; no synthetic fill"} if choice.execution.matrix_missing_price else {}),
            "max_symbol_weight": targets["target_weight"].abs().max() if targets.height else 0.,
            "schedule_content_hash": content_sha256({"rows": [{k:v.isoformat() if isinstance(v,datetime) else v for k,v in row.items()} for row in targets.to_dicts()], "times": [t.isoformat() for t in schedule.rebalance_times]})}


def run_reviewed_matrix(path: Path, output_root: Path, *, allow_research: bool = False, allow_write: bool = False):
    if not allow_research or not allow_write:
        raise MultifactorError("MATRIX_EXECUTION_AUTHORIZATION_REQUIRED")
    record, choice, manifest = load_frozen_portfolio(path)
    schedule = build_reviewed_schedule(path)
    _market_readiness(record["market_files"], choice, record["preflight"])
    start, end = choice.execution.run.start, datetime.fromisoformat(record["preflight"]["execution_end"])
    def scan(name: str):
        part = record["market_files"].get(name)
        if part is None:
            return None
        frame = pl.scan_parquet(part["path"])
        if name not in ("funding", "funding_schedule"):
            frame = frame.filter((pl.col("open_time") >= start) & (pl.col("close_time") <= end))
        else:
            frame = frame.filter((pl.col("funding_time") >= start) & (pl.col("funding_time") <= end))
        return frame
    market_identity = content_sha256({"snapshot": record["market_snapshot_sha256"], "files": record["market_files"], "start": start.isoformat(), "end": end.isoformat()})
    effective_execution = choice.execution
    if choice.execution.matrix_missing_price is not None:
        # The review already froze this execution tail. Expand it into the actual
        # account config, so the kernel never extends a run to find an exit.
        effective_execution = BacktestConfig.model_validate({**choice.execution.model_dump(mode="json"),
            "run": {**choice.execution.run.model_dump(mode="json"), "end": end.isoformat()}})
    kwargs = dict(config=effective_execution, market_identity=market_identity, mark_bars=scan("mark"), funding=scan("funding"))
    if choice.execution.matrix_missing_price:
        kwargs["funding_schedule"] = scan("funding_schedule")
    if choice.execution.performance.mode == "chunked":
        if choice.execution.matrix_missing_price is not None:
            kwargs.update(window_start=start, window_end=end, workspace_root=output_root.parent/"workspaces"/"matrix")
        result = run_fast_matrix_chunked(schedule, scan("trade"), **kwargs)
    else:
        if choice.execution.matrix_missing_price is not None:
            kwargs.update(window_start=start, window_end=end)
            if choice.execution.matrix_missing_price.audit_storage is not None:kwargs['workspace_root']=output_root.parent/'workspaces'/'matrix'
        result = run_fast_matrix(schedule, scan("trade"), max_market_rows=choice.execution.performance.max_input_rows_per_chunk, **kwargs)
    return MatrixResearchStore(output_root).publish(result, schedule, resolved_config=effective_execution.model_dump(mode="json"), market_identity=market_identity,
        research_context={"multifactor_source_run_id": manifest["run_id"], "portfolio_freeze_sha256": sha256_file(path),
                          "portfolio_freeze_hash": record["freeze_hash"], "feature_set": choice.feature_set, "method": choice.method,
                          "template_version": choice.template_version, "portfolio_rules": choice.rules.model_dump(mode="json"),
                          "selection_authority": "frozen_portfolio_rules_to_target_schedule",
                          "portfolio_comparison_hash": record["portfolio_comparison_hash"],
                          "review": record["review"], "source_models": record["preflight"]["models"], "terminal_policy": "explicit_flat_snapshot"})
