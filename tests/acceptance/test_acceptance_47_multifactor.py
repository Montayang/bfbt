"""A47: offline multifactor prediction and reviewed portfolio hand-offs."""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import polars as pl
import pytest

from bfbt.application.multifactor import plan_multifactor, run_multifactor
from bfbt.artifacts.multifactor import load_study
from bfbt.config.multifactor import MultifactorStudySpec
from bfbt.research.multifactor.evaluation import correlation, ranks, score_cross_section
from bfbt.research.multifactor.numerics import fit_linear, predict
from bfbt.research.multifactor.panel import MultifactorError, panel_schema, publish_panel
from bfbt.research.multifactor.rolling import run_fold

START = datetime(2025, 4, 1, tzinfo=timezone.utc)


def spec(**updates) -> MultifactorStudySpec:
    data = dict(study_alias="synthetic-a47", dataset_id="synthetic", dataset_version="v1",
                snapshot_sha256="a"*64, universe_version="u1", label_version="label-v1",
                features=[dict(name="momentum", version="v1", direction=1, direction_evidence="fixture"),
                          dict(name="volume", version="v1", direction=1, direction_evidence="fixture")],
                feature_sets=[dict(name="base", features=["momentum"]), dict(name="full", features=["momentum", "volume"])],
                start=START, end=START+timedelta(days=3), base_interval="1h", decision_interval="6h",
                horizon="6h", train_length="4d", test_length="1d", step="1d", ridge_alpha=0.1,
                min_train_rows=40, min_train_times=4, min_cross_section=20,
                quantiles=5, min_quantile_size=4)
    data.update(updates)
    return MultifactorStudySpec.model_validate(data)


def panel_frame(config: MultifactorStudySpec) -> pl.DataFrame:
    rows = []
    time = config.start-timedelta(days=4)
    index = 0
    while time < config.end:
        a = [max(0.19, min(18.81, float(j))) for j in range(20)]
        ma = sum(a)/20
        sa = math.sqrt(sum((v-ma)**2 for v in a)/20)
        b = [math.sin(j*1.7+index*.4) for j in range(20)]
        order = sorted(b)
        lo = order[0]+.19*(order[1]-order[0])
        hi = order[-2]+.81*(order[-1]-order[-2])
        bclip = [min(hi, max(lo, v)) for v in b]
        mb = sum(bclip)/20
        sb = math.sqrt(sum((v-mb)**2 for v in bclip)/20)
        for j in range(20):
            entry = time+timedelta(hours=1)
            end = entry+timedelta(hours=6)
            rows.append(dict(decision_time=time, symbol=f"COIN{j:02d}", is_eligible=True,
                             x_momentum=float(j), available_momentum=time, x_volume=b[j], available_volume=time,
                             label=.0002+.003*(a[j]-ma)/sa-.001*(bclip[j]-mb)/sb,
                             label_start=entry, label_end=end, label_available_at=end+timedelta(hours=1), label_valid=True))
        index += 1
        time += timedelta(hours=6)
    return pl.DataFrame(rows).select(list(panel_schema(config))).cast(panel_schema(config))


def make_panel(tmp_path: Path, config: MultifactorStudySpec | None = None) -> tuple[MultifactorStudySpec, Path]:
    config = config or spec()
    path = publish_panel(panel_frame(config), config, tmp_path/"panel", allow_write=True)
    return config, path


def test_ols_recovers_known_coefficients_and_intercept():
    x = [[1.,0.], [0.,1.], [-1.,0.], [0.,-1.], [2.,3.]]
    y = [2+3*r[0]-4*r[1] for r in x]
    fit = fit_linear(x,y)
    assert fit.coefficients == pytest.approx([3,-4], abs=1e-10)
    assert fit.intercept == pytest.approx(2, abs=1e-10)
    assert fit.rank == 2
    assert predict(x[-1], fit.coefficients, fit.intercept) == pytest.approx(y[-1])


def test_ridge_matches_orthogonal_closed_form_and_row_duplication():
    x = [[1.,0.], [-1.,0.], [0.,1.], [0.,-1.]]
    y = [8., 2., 9., 1.]
    fit = fit_linear(x,y,alpha=.5)
    assert fit.intercept == pytest.approx(5)
    assert fit.coefficients == pytest.approx([1.5,2.])
    duplicate = fit_linear(x+x,y+y,alpha=.5)
    assert duplicate.coefficients == pytest.approx(fit.coefficients)


def test_rank_deficient_ols_minimum_norm_and_constant_column():
    x = [[v,v,4.] for v in (-2.,-1.,0.,1.,2.)]
    y = [1+6*r[0] for r in x]
    fit = fit_linear(x,y)
    assert fit.coefficients == pytest.approx([3,3,0],abs=1e-10)
    assert fit.intercept == pytest.approx(1)
    assert fit.warning == "RANK_DEFICIENT"
    assert fit.rank == 1 and fit.condition_number is None
    assert all(math.isfinite(v) for v in fit_linear(x,y,alpha=.1).coefficients)


@pytest.mark.parametrize("changes", [dict(step="6h"),dict(ridge_alpha=0),dict(dataset_version="latest"),
                                           dict(start=START.replace(tzinfo=None)),dict(validation_start=START+timedelta(hours=6))])
def test_rejects_ambiguous_or_unsupported_input(changes):
    with pytest.raises(ValueError):
        spec(**changes)


def test_plan_is_read_only_and_bounded(tmp_path):
    config, path = make_panel(tmp_path)
    before = sorted(str(p) for p in tmp_path.rglob("*"))
    plan = plan_multifactor(config,path)
    assert len(plan["folds"]) == 3 and plan["routes"] == 6
    assert plan == plan_multifactor(config,path)
    assert sorted(str(p) for p in tmp_path.rglob("*")) == before
    with pytest.raises(MultifactorError,match="ROW_BUDGET"):
        plan_multifactor(spec(max_train_rows=100),path)


def test_full_study_rolling_parameters_metrics_and_audit(tmp_path):
    config, path = make_panel(tmp_path)
    manifest = run_multifactor(config,path,tmp_path/"runs",allow_research=True,allow_write=True)
    root = tmp_path/"runs"/manifest["run_id"]
    assert manifest["status"] == "succeeded"
    assert load_study(root) == manifest
    fold = json.loads((root/"fold-0000/fold.json").read_text())
    assert fold["purged_rows"] > 0
    model = next(m for m in fold["models"] if m["method"] == "ols" and m["set"] == "full")
    assert model["coefficients"] == pytest.approx([.003,-.001],abs=1e-10)
    assert model["intercept"] == pytest.approx(.0002,abs=1e-10)
    params = pl.read_parquet(root/"fold-0000/coefficients.parquet")
    assert params.height == 9
    metrics = pl.read_parquet(root/"metrics_summary.parquet")
    equal = metrics.filter(pl.col("method") == "equal_weight")
    assert equal["mse"].null_count() == equal.height
    assert metrics.filter((pl.col("set") == "full") & (pl.col("method") == "ols"))["mse"].item() < 1e-25
    for language in ("en","zh-CN"):
        report=(root/f"report.{language}.html").read_text()
        assert "coefficients.parquet" in report and "predictions.parquet" in report
    assert (root/"report.html").read_bytes() == (root/"report.en.html").read_bytes()
    # Reuse verifies evidence rather than overwriting it.
    assert run_multifactor(config,path,tmp_path/"runs",allow_research=True,allow_write=True) == manifest
    (root/"fold-0000/coefficients.parquet").write_bytes(b"tampered")
    with pytest.raises(MultifactorError,match="TAMPERED"):
        load_study(root)


def test_rank_ties_and_metrics_have_explicit_units_and_undefined_values():
    assert ranks([1.,1.,3.]) == [1.5,1.5,3.]
    assert correlation([1.,1.],[2.,3.]) is None
    rows = [dict(symbol=str(i),status="predicted",features_valid=True,label_valid=True,prediction=float(i),label=float(2*i)) for i in range(4)]
    result, groups = score_cross_section(rows,min_cross_section=2,quantiles=2,min_quantile_size=2,method="ols",reference_mean=0)
    assert result["ic"] == pytest.approx(1)
    assert result["rank_ic"] == pytest.approx(1)
    assert result["sse"] == 14 and result["spread"] == 4
    assert [r["sample_count"] for r in groups] == [2,2]
    for row in rows:
        row["prediction"] = 1.
    result, groups = score_cross_section(rows,min_cross_section=2,quantiles=2,min_quantile_size=2,method="equal_weight",reference_mean=0)
    assert result["ic"] is None and result["sse"] is None and not groups


def test_future_facts_and_unmatured_training_labels_cannot_change_earlier_predictions():
    config = spec()
    original = panel_frame(config)
    tables, info = run_fold(original.lazy(),config,config.folds()[0])
    # Some of these labels have decision keys BEFORE the first prediction.
    changed = original.with_columns(
        pl.when(pl.col("label_available_at") >= START).then(pl.col("label")+100).otherwise(pl.col("label")).alias("label"),
        pl.when(pl.col("decision_time") > START).then(pl.col("x_momentum")*-100).otherwise(pl.col("x_momentum")).alias("x_momentum"))
    altered, info2 = run_fold(changed.lazy(),config,config.folds()[0])
    assert tables["coefficients"].equals(altered["coefficients"])
    assert tables["predictions"].filter(pl.col("decision_time") == START).equals(altered["predictions"].filter(pl.col("decision_time") == START))
    assert info["models"] == info2["models"]


def test_missing_future_targets_do_not_change_transforms_or_predictions():
    config = spec()
    original = panel_frame(config)
    a, _ = run_fold(original.lazy(),config,config.folds()[0])
    missing = original.with_columns(pl.when(pl.col("decision_time") >= START).then(False).otherwise(pl.col("label_valid")).alias("label_valid"))
    b, _ = run_fold(missing.lazy(),config,config.folds()[0])
    assert a["predictions"].equals(b["predictions"])
    assert a["transform_stats"].equals(b["transform_stats"])
    assert b["metrics_by_time"]["rank_ic"].null_count() == b["metrics_by_time"].height


def test_common_cohort_and_late_features_are_audited():
    config = spec(min_cross_section=10,min_quantile_size=2)
    data = panel_frame(config).with_columns(pl.when(pl.col("symbol") == "COIN00").then(None).otherwise(pl.col("x_volume")).alias("x_volume"))
    tables, info = run_fold(data.lazy(),config,config.folds()[0])
    assert len({m["training_rows"] for m in info["models"]}) == 1
    assert set(tables["metrics_by_time"]["predicted"]) == {19}
    bad = tables["predictions"].filter(pl.col("symbol") == "COIN00")
    assert set(bad["reason"]) == {"MISSING_OR_NONFINITE_FEATURE"}
    assert set(bad["status"]) == {"unavailable"}
    late = panel_frame(config).with_columns(pl.when(pl.col("symbol") == "COIN00").then(pl.col("decision_time")+timedelta(hours=1)).otherwise(pl.col("available_volume")).alias("available_volume"))
    tables, _ = run_fold(late.lazy(),config,config.folds()[0])
    assert set(tables["predictions"].filter(pl.col("symbol") == "COIN00")["reason"]) == {"FEATURE_NOT_AVAILABLE"}


def test_cutoff_equality_is_excluded_and_safety_gap_is_additional():
    config = spec()
    data = panel_frame(config)
    _, base = run_fold(data.lazy(),config,config.folds()[0])
    changed = data.with_columns(pl.when(pl.col("decision_time") == START-timedelta(hours=12)).then(pl.lit(START)).otherwise(pl.col("label_available_at")).alias("label_available_at"))
    _, boundary = run_fold(changed.lazy(),config,config.folds()[0])
    assert boundary["train_rows"] == base["train_rows"]-20
    gap = spec(safety_gap_seconds=6*3600)
    _, extra = run_fold(data.lazy(),gap,gap.folds()[0])
    assert extra["train_rows"] < base["train_rows"]


def test_resume_and_fresh_execution_have_identical_artifacts(tmp_path):
    config,path = make_panel(tmp_path)
    partial = run_multifactor(config,path,tmp_path/"resumed",allow_research=True,allow_write=True,stop_after_folds=1)
    assert partial["status"] == "running" and partial["completed_folds"] == 1
    resumed = run_multifactor(config,path,tmp_path/"resumed",allow_research=True,allow_write=True)
    fresh = run_multifactor(config,path,tmp_path/"fresh",allow_research=True,allow_write=True)
    assert resumed == fresh
    assert resumed["result_hash"] == fresh["result_hash"]
    telemetry = list((tmp_path/"workspaces/multifactor/runtime"/resumed["run_id"]).glob("*.json"))
    assert telemetry


def test_resume_rejects_completed_fold_tampering(tmp_path):
    config,path = make_panel(tmp_path)
    partial = run_multifactor(config,path,tmp_path/"runs",allow_research=True,allow_write=True,stop_after_folds=1)
    (Path(partial["workspace"])/"fold-0000/predictions.parquet").write_bytes(b"tamper")
    with pytest.raises(MultifactorError,match="TAMPERED"):
        run_multifactor(config,path,tmp_path/"runs",allow_research=True,allow_write=True)


def test_holdout_requires_frozen_recipe_and_explicit_open(tmp_path):
    config,path = make_panel(tmp_path,spec(holdout_start=START+timedelta(days=2)))
    sealed = run_multifactor(config,path,tmp_path/"sealed",allow_research=True,allow_write=True)
    summary = json.loads((tmp_path/"sealed"/sealed["run_id"]/"summary.json").read_text())
    assert summary["sealed_folds"] == 1
    with pytest.raises(MultifactorError,match="HOLDOUT_FREEZE"):
        run_multifactor(config,path,tmp_path/"open",allow_research=True,allow_write=True,include_holdout=True)
    data = config.model_dump(mode="json")
    data["holdout_freeze_hash"] = config.freeze_hash
    frozen = MultifactorStudySpec.model_validate(data)
    opened = run_multifactor(frozen,path,tmp_path/"open",allow_research=True,allow_write=True,include_holdout=True)
    assert opened["status"] == "succeeded"
    data["ridge_alpha"] = .2
    with pytest.raises(MultifactorError,match="HOLDOUT_FREEZE"):
        run_multifactor(MultifactorStudySpec.model_validate(data),path,tmp_path/"bad",allow_research=True,allow_write=True,include_holdout=True)


def test_incomplete_blocks_are_retained_without_fallback(tmp_path):
    config,path = make_panel(tmp_path,spec(min_train_rows=2000))
    result = run_multifactor(config,path,tmp_path/"runs",allow_research=True,allow_write=True)
    assert result["status"] == "incomplete"
    predictions = pl.read_parquet(tmp_path/"runs"/result["run_id"]/"fold-0000/predictions.parquet")
    assert predictions.height > 0 and set(predictions["reason"]) == {"INSUFFICIENT_TRAINING"}


def _market_file(tmp_path):
    rows = []
    t = START
    while t < START+timedelta(days=3,hours=2):
        for j in range(20):
            rows.append(dict(open_time=t, close_time=t+timedelta(hours=1), symbol=f"COIN{j:02d}",
                             open=100.+j+(t-START).total_seconds()/360000,
                             close=100.+j+(t-START).total_seconds()/360000+.01))
        t += timedelta(hours=1)
    path = tmp_path/"market.parquet"
    pl.DataFrame(rows).with_columns(pl.col("open_time").cast(pl.Datetime("ms","UTC")),pl.col("close_time").cast(pl.Datetime("ms","UTC"))).write_parquet(path)
    return path


def _draft(tmp_path, *, fee_bps=0):
    from bfbt.application.multifactor_portfolio import baseline_choice, draft_portfolio
    config,path = make_panel(tmp_path)
    result = run_multifactor(config,path,tmp_path/"runs",allow_research=True,allow_write=True)
    study = tmp_path/"runs"/result["run_id"]
    choice = baseline_choice(config,feature_set="full",method="ols",fee_bps=fee_bps,slippage_bps=0,expected_turnover_per_rebalance=1)
    return choice,draft_portfolio(study,choice,{"trade":str(_market_file(tmp_path))},market_snapshot_sha256=config.snapshot_sha256)


def test_human_acceptance_freeze_existing_portfolio_and_matrix(tmp_path):
    from bfbt.application.multifactor_portfolio import freeze_portfolio, build_reviewed_schedule, run_reviewed_matrix
    choice,draft = _draft(tmp_path)
    assert draft["state"] == "awaiting_review"
    draft_path = tmp_path/"draft.json"
    draft_path.write_text(json.dumps(draft))
    with pytest.raises(MultifactorError,match="FROZEN_REVIEW"):
        build_reviewed_schedule(draft_path)
    frozen = freeze_portfolio(draft,choice,tmp_path/"reviews",reviewer="synthetic reviewer",rationale="accept baseline",reviewed_at=START,allow_write=True)
    record = json.loads(frozen.read_text())
    assert record["review"]["decision"] == "accept_baseline" and not record["differences"]
    assert record["execution_authorized"] is False
    schedule = build_reviewed_schedule(frozen)
    assert schedule.frame.height == 12*8
    assert len(set(schedule.frame["source_signal_id"])) == 3
    assert len(schedule.rebalance_times) == 13
    assert schedule.frame["target_weight"].abs().sum() == pytest.approx(12)
    with pytest.raises(MultifactorError,match="AUTHORIZATION"):
        run_reviewed_matrix(frozen,tmp_path/"matrix")
    result = run_reviewed_matrix(frozen,tmp_path/"matrix",allow_research=True,allow_write=True)
    assert result.run_id.startswith("fm-")
    assert result.research_context["source_models"] == record["preflight"]["models"]
    assert result.research_context["terminal_policy"] == "explicit_flat_snapshot"
    # Mutation invalidates the record, rather than changing an old candidate.
    record["final"]["rules"]["long_quantile"] = .1
    frozen.write_text(json.dumps(record))
    with pytest.raises(MultifactorError,match="FROZEN_CONFIGURATION_CHANGED"):
        build_reviewed_schedule(frozen)


def test_adjusted_review_retains_diff_and_cost_requires_acknowledgement(tmp_path):
    from bfbt.application.multifactor_portfolio import freeze_portfolio, PortfolioChoice
    choice,draft = _draft(tmp_path,fee_bps=10)
    data = choice.model_dump(mode="json")
    data["rules"]["long_quantile"] = .1
    adjusted = PortfolioChoice.model_validate(data)
    with pytest.raises(MultifactorError,match="COST_DRAG"):
        freeze_portfolio(draft,adjusted,tmp_path/"reviews",reviewer="reviewer",rationale="reduce selections",reviewed_at=START,allow_write=True)
    path = freeze_portfolio(draft,adjusted,tmp_path/"reviews",reviewer="reviewer",rationale="reduce selections",reviewed_at=START,allow_write=True,acknowledged_cost=True)
    record = json.loads(path.read_text())
    assert record["review"]["decision"] == "accept_adjusted"
    assert record["differences"] == [dict(field="rules.long_quantile",before=.2,after=.1)]


def test_cli_help_plan_and_denied_mutation_are_explicit(tmp_path):
    from typer.testing import CliRunner
    from bfbt.cli import app
    config,path = make_panel(tmp_path)
    spec_path = tmp_path/"study.json"
    spec_path.write_text(config.model_dump_json())
    cli = CliRunner()
    help_result = cli.invoke(app,["research","multifactor","--help"])
    assert help_result.exit_code == 0 and "portfolio-freeze" in help_result.output
    result = cli.invoke(app,["research","multifactor","plan","--spec",str(spec_path),"--panel",str(path)])
    assert result.exit_code == 0,result.output
    assert json.loads(result.output)["routes"] == 6
    denied = cli.invoke(app,["research","multifactor","run","--spec",str(spec_path),"--panel",str(path)])
    assert denied.exit_code == 2 and "AUTHORIZATION" in denied.output


def test_existing_factor_label_and_universe_results_adapt_without_clock_relabeling(tmp_path):
    from bfbt.factors.base import FactorResult
    from bfbt.labels.forward_returns import LabelResult
    from bfbt.research.multifactor.panel import panel_from_results
    config = spec(bars_dataset_version="bars-v2")
    data = panel_frame(config)
    factors = {}
    for feature in config.features:
        frame = data.select(pl.col("decision_time").alias("timestamp"), "symbol",
                            pl.col(f"x_{feature.name}").alias("value"), pl.lit(True).alias("is_valid"))
        factors[feature.name] = FactorResult(frame.lazy(),feature.name,feature.version,"bars-v2","u1","1h")
    labels = data.select(pl.col("decision_time").alias("timestamp"),"symbol",pl.col("label").alias("forward_return"),
                         pl.col("label_start").alias("entry_time"),pl.col("label_end").alias("exit_time"),pl.col("label_valid").alias("is_valid"))
    result = LabelResult(labels.lazy(),"returns","label-v1","bars-v2","u1","1h")
    universe = data.select(pl.col("decision_time").alias("timestamp"),"symbol","is_eligible",pl.lit("u1").alias("universe_version"))
    adapted = panel_from_results(config,factors,result,universe.lazy(),raw_preprocessing_confirmed=True).collect()
    assert adapted.sort(["decision_time","symbol"]).equals(data)
    with pytest.raises(MultifactorError,match="RAW_FACTOR"):
        panel_from_results(config,factors,result,universe.lazy(),raw_preprocessing_confirmed=False)
    shifted = LabelResult(labels.with_columns((pl.col("entry_time")-timedelta(hours=1)).alias("entry_time")).lazy(),"returns","label-v1","bars-v2","u1","1h")
    wrong = panel_from_results(config,factors,shifted,universe.lazy(),raw_preprocessing_confirmed=True)
    with pytest.raises(MultifactorError,match="CLOCK_MISMATCH"):
        publish_panel(wrong,config,tmp_path/"bad-panel",allow_write=True)


def test_panel_duplicate_unknown_availability_and_tampering_are_rejected(tmp_path):
    from bfbt.research.multifactor.panel import load_panel
    config=spec()
    data=panel_frame(config)
    with pytest.raises(MultifactorError,match="DUPLICATE"):
        publish_panel(pl.concat([data,data.head(1)]),config,tmp_path/"duplicate",allow_write=True)
    unknown = data.with_columns(pl.lit(None,dtype=pl.Datetime("ms","UTC")).alias("available_volume"))
    with pytest.raises(MultifactorError,match="UNKNOWN_FEATURE_AVAILABILITY"):
        publish_panel(unknown,config,tmp_path/"unknown",allow_write=True)
    path = publish_panel(data,config,tmp_path/"good",allow_write=True)
    manifest = json.loads(path.read_text())
    part = path.parent/manifest["parts"][0]["path"]
    part.write_bytes(part.read_bytes()+b"tampered")
    with pytest.raises(MultifactorError,match="TAMPERED"):
        load_panel(path,config)


def test_budget_guards_and_workspace_lock_fail_before_execution(tmp_path,monkeypatch):
    import fcntl
    from bfbt.research.multifactor import rolling
    config,path=make_panel(tmp_path)
    with pytest.raises(MultifactorError,match="RSS_BUDGET"):
        plan_multifactor(spec(max_rss_mb=129),path)
    with pytest.raises(MultifactorError,match="RSS_BUDGET"):
        monkeypatch.setattr(rolling,"rss_mb",lambda: config.max_rss_mb+1)
        rolling.check_memory(config)
    monkeypatch.undo()
    work=tmp_path/"work"
    work.mkdir()
    with (work/".execution.lock").open("a+b") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with pytest.raises(MultifactorError,match="WORKSPACE_BUSY"):
            run_multifactor(config,path,tmp_path/"runs",workspace_root=work,allow_research=True,allow_write=True)


def test_target_caps_and_model_routes_share_comparable_frozen_rules(tmp_path):
    from bfbt.application.multifactor_portfolio import freeze_portfolio, PortfolioChoice, build_reviewed_schedule
    choice,draft=_draft(tmp_path)
    records=[]
    for method in ("equal_weight","ols","ridge"):
        payload=choice.model_dump(mode="json")
        payload["method"]=method
        payload["rules"]["max_symbol_weight"]=.05
        selected=PortfolioChoice.model_validate(payload)
        path=freeze_portfolio(draft,selected,tmp_path/"reviews",reviewer="fixture",rationale="shared capped rules",reviewed_at=START,allow_write=True)
        records.append(json.loads(path.read_text()))
        schedule=build_reviewed_schedule(path)
        assert schedule.frame["target_weight"].abs().max() == pytest.approx(.05)
    assert len({r["portfolio_comparison_hash"] for r in records}) == 1
    assert len({r["freeze_hash"] for r in records}) == 3


def test_missing_actual_trade_opens_block_draft(tmp_path):
    from bfbt.application.multifactor_portfolio import draft_portfolio
    choice,draft=_draft(tmp_path)
    market=Path(draft["market_files"]["trade"]["path"])
    data=pl.read_parquet(market)
    data.filter(pl.col("open_time") != START+timedelta(hours=1)).write_parquet(market)
    with pytest.raises(MultifactorError,match="FILL_COVERAGE"):
        draft_portfolio(Path(draft["source_study"]),choice,{"trade":str(market)},market_snapshot_sha256="a"*64)


def test_no_intercept_and_nearly_collinear_predictions_are_well_defined():
    x=[[float(i),float(i)+1e-7*(i%2)] for i in range(-10,11)]
    y=[3*r[0]+2*r[1] for r in x]
    fit=fit_linear(x,y,fit_intercept=False)
    assert fit.intercept == 0
    assert fit.coefficients == pytest.approx([3,2],rel=1e-6,abs=1e-6)
    assert [predict(r,fit.coefficients,fit.intercept) for r in x] == pytest.approx(y,abs=1e-10)


def test_explicit_tail_and_missing_clock_points_are_preserved(tmp_path):
    config=spec(end=START+timedelta(days=3,hours=6))
    data=panel_frame(config).filter(pl.col("decision_time") != START+timedelta(hours=6))
    path=publish_panel(data,config,tmp_path/"panel",allow_write=True)
    plan=plan_multifactor(config,path)
    assert plan["uncovered_tail"] == [(START+timedelta(days=3)).isoformat(),config.end.isoformat()]
    assert plan["folds"][0]["missing_test_times"] == 1
    result=run_multifactor(config,path,tmp_path/"runs",allow_research=True,allow_write=True)
    times=pl.read_parquet(tmp_path/"runs"/result["run_id"]/"fold-0000/metrics_by_time.parquet")
    absent=times.filter(pl.col("decision_time") == START+timedelta(hours=6))
    assert absent.height == 6 and set(absent["evaluated"]) == {0}


def test_qr_svd_recovers_dense_design_at_maximum_feature_count():
    p=32
    mixing=[[1.0 if j == k else .3/(1+abs(j-k)) for j in range(p)] for k in range(p)]
    x=[]
    for i in range(64):
        orthogonal=[float(1 if (i&(k+1)).bit_count()%2 else -1) for k in range(p)]
        x.append([math.fsum(orthogonal[k]*mixing[k][j] for k in range(p)) for j in range(p)])
    beta=[(-1 if j%2 else 1)*(j+1)*.001 for j in range(p)]
    y=[.01+math.fsum(a*b for a,b in zip(row,beta)) for row in x]
    fit=fit_linear(x,y)
    assert fit.rank == p
    assert fit.coefficients == pytest.approx(beta,abs=1e-10,rel=1e-8)
    assert fit.intercept == pytest.approx(.01,abs=1e-10)
    reordered=fit_linear(list(reversed(x)),list(reversed(y)))
    assert reordered.coefficients == pytest.approx(beta,abs=1e-10,rel=1e-8)


def test_cli_authorized_run_and_snapshot_panel_build(tmp_path,monkeypatch):
    from typer.testing import CliRunner
    from bfbt.cli import app
    from bfbt.data.hashing import sha256_file
    from bfbt.data.schemas import get_schema_definition
    from bfbt import multifactor_cli
    monkeypatch.setattr(multifactor_cli,"project_root",lambda:tmp_path)
    snapshot={"manifest_version":"dataset-snapshot/v1","dataset_id":"synthetic","dataset_version":"v1",
              "created_at":START.isoformat(),"source_manifest_hash":"b"*64,"normalizer_code_version":"fixture",
              "normalizer_parameters_hash":"c"*64,
              "datasets":[{"dataset_name":"bars","dataset_version":"bars-v2","schema_version":"v1",
                           "schema_fingerprint":get_schema_definition("bars","v1").fingerprint,
                           "available_from":(START-timedelta(days=4)).isoformat(),"available_to":(START+timedelta(days=4)).isoformat(),
                           "partition_manifest_ids":["synthetic"],"quality_report_ids":["synthetic"]}]}
    snap=tmp_path/"snapshot.json"
    snap.write_text(json.dumps(snapshot))
    config=spec(snapshot_sha256=sha256_file(snap),bars_dataset_version="bars-v2")
    spec_path=tmp_path/"study.json"
    spec_path.write_text(config.model_dump_json())
    raw=tmp_path/"input.parquet"
    panel_frame(config).write_parquet(raw)
    panel=tmp_path/"data/backtest/workspaces/test/panel"
    cli=CliRunner()
    built=cli.invoke(app,["research","multifactor","panel-build","--spec",str(spec_path),"--input-panel",str(raw),
                          "--snapshot-manifest",str(snap),"--output",str(panel),"--allow-write"])
    assert built.exit_code == 0,built.output
    result=cli.invoke(app,["research","multifactor","run","--spec",str(spec_path),"--panel",str(panel/"manifest.json"),"--allow-research","--allow-write"])
    assert result.exit_code == 0,result.output
    manifest=json.loads(result.output)
    assert manifest["status"] == "succeeded"
    root=tmp_path/"data/backtest/research_runs"/manifest["run_id"]
    inspected=cli.invoke(app,["research","multifactor","inspect",str(root)])
    assert inspected.exit_code == 0 and json.loads(inspected.output) == manifest


def test_combined_event_gap_policy_is_explicit_and_preserves_matrix_boundary():
    from bfbt.application.matrix import prepare_event_promotion
    from bfbt.application.multifactor_portfolio import PortfolioChoice, baseline_choice
    from bfbt.config.backtest import BacktestConfig
    from bfbt.engine.fast_matrix.capabilities import plan_backend

    choice = baseline_choice(
        spec(), feature_set="full", method="ridge", fee_bps=4,
        slippage_bps=2, expected_turnover_per_rebalance=.5,
    )
    baseline = choice.execution.model_dump(mode="json")
    assert "missing_price" not in baseline
    assert plan_backend(choice.execution).selected_backend == "fast_matrix"

    # Event policy cannot be silently approximated in a Matrix portfolio choice.
    incompatible = choice.model_dump(mode="json")
    incompatible["execution"]["missing_price"] = {}
    with pytest.raises(ValueError, match="UNSUPPORTED_MISSING_PRICE_POLICY"):
        PortfolioChoice.model_validate(incompatible)

    # A reviewed Matrix candidate can subsequently enable it explicitly in Event.
    source = "fm-" + "a" * 24
    promotion = prepare_event_promotion(source, choice.execution)
    event_payload = promotion.event_config.model_dump(mode="json")
    event_payload["missing_price"] = {}
    event = BacktestConfig.model_validate(event_payload)
    assert event.missing_price.policy_version == "automatic-missing-price/v1"
    assert event.engine.source_matrix_run_id == source
    assert plan_backend(event).selected_backend == "event"
    assert "missing_price" not in choice.execution.model_dump(mode="json")
