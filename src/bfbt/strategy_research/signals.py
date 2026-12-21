"""Immutable, unit-preserving signal adapters. Sealed data is never opened implicitly."""
from __future__ import annotations
from pathlib import Path
import json
from datetime import datetime
import polars as pl
import pyarrow.parquet as pq
from bfbt.strategy_research.contracts import SignalSpec
from bfbt.strategy_research.runtime import read_metadata, RuntimeContext, reference, publish_manifest, verify_manifest
from bfbt.data.hashing import content_sha256

UTC = pl.Datetime("ms", "UTC")
SCHEMA = {"decision_time": UTC, "available_at": UTC, "symbol": pl.String,
          "score": pl.Float64, "model_id": pl.String, "fold": pl.Int64,
          "phase": pl.String, "unit": pl.String, "valid": pl.Boolean, "reason": pl.String}

def _bounded(frame, ctx):
    lazy = frame.lazy() if isinstance(frame, pl.DataFrame) else frame
    n = lazy.select(pl.len()).collect(engine="streaming").item()
    if n > ctx.max_signal_rows: raise ValueError("signal row budget exceeded")
    result = lazy.collect(engine="streaming")
    if result.estimated_size() > ctx.max_signal_bytes: raise ValueError("signal byte budget exceeded")
    return result

def publish_signal(frame, spec: SignalSpec, ctx: RuntimeContext, *, allow_write=False):
    if not allow_write: raise PermissionError("signal publication requires write authorization")
    for ref in (*spec.source_refs,*spec.model_evidence): ctx.verify(ref)
    lazy=frame.lazy() if isinstance(frame,pl.DataFrame) else frame
    names=lazy.collect_schema().names()
    selected=[name for name in SCHEMA if name in names]
    lazy=lazy.select(selected)
    string_names=[name for name,dtype in lazy.collect_schema().items() if dtype==pl.String]
    if string_names:
        string_bytes=lazy.select(pl.sum_horizontal(pl.col(name).str.len_bytes().cast(pl.UInt64) for name in string_names).sum()).collect(engine="streaming").item() or 0
        if string_bytes>ctx.max_signal_bytes:raise ValueError("signal string byte budget exceeded before collect")
    data = _bounded(lazy, ctx)
    if not {"decision_time", "available_at", "symbol", "score"} <= set(data.columns):
        raise ValueError("signals require decision_time, available_at, symbol, score")
    for col in ("decision_time", "available_at"):
        dtype = data.schema[col]
        if not isinstance(dtype, pl.Datetime) or dtype.time_zone != "UTC": raise ValueError("signal times must be aware UTC")
    if data.filter(pl.col("available_at")>pl.col("decision_time")).height:raise ValueError("future-available signal cannot be used at a decision")
    if any(data.filter(pl.col(c).dt.epoch("ns")%1_000_000!=0).height for c in ("decision_time","available_at")):
        raise ValueError("signal times must have exact millisecond precision")
    if data.filter((pl.col("symbol").str.strip_chars()!=pl.col("symbol"))|(pl.col("symbol").str.len_bytes()==0)|(pl.col("symbol").str.len_bytes()>128)).height:
        raise ValueError("signal symbol must be nonempty, unpadded and bounded")
    defaults = {"model_id": None, "fold": None, "phase": "factor", "unit": spec.unit, "valid": True, "reason": ""}
    data = data.with_columns(*(pl.lit(v, dtype=SCHEMA[k]).alias(k) for k,v in defaults.items() if k not in data.columns)).select(list(SCHEMA)).cast(SCHEMA)
    if data.filter(pl.col("decision_time").is_null() | pl.col("available_at").is_null() | pl.col("symbol").is_null()).height:
        raise ValueError("signal keys/times cannot be null")
    if data.filter(pl.col("available_at") > pl.col("decision_time")).height:
        raise ValueError("future-available signal cannot be used at a decision")
    if data.select(pl.struct("decision_time", "symbol").is_duplicated().any()).item(): raise ValueError("duplicate signal keys; choose a single method/model set")
    if data.filter(pl.col("unit") != spec.unit).height: raise ValueError("mixed signal units")
    if spec.source_kind == "oos_prediction":
        if data.filter(~pl.col("phase").is_in(["dev", "development", "validation", "oos", "test", "holdout"]) | pl.col("model_id").is_null() | pl.col("fold").is_null()).height:
            raise ValueError("predictions must have OOS phase, model and fold identities")
        if spec.training_cutoff is None or data.filter(pl.col("decision_time") < spec.training_cutoff).height:
            raise ValueError("prediction decisions must follow the declared training cutoff")
    if spec.source_kind=="oos_prediction": _verify_models(data,spec,ctx)
    data = data.with_columns((pl.col("valid").fill_null(False) & pl.col("score").is_finite().fill_null(False)).alias("valid"))
    data = data.with_columns(pl.when(~pl.col("valid") & (pl.col("reason").fill_null("") == "")).then(pl.lit("unavailable_signal")).otherwise(pl.col("reason")).alias("reason"))
    data = data.with_columns(pl.when(pl.col("valid")).then(pl.col("score")).otherwise(None).alias("score")).sort(["decision_time", "symbol"])
    identity = content_sha256({"spec": spec.model_dump(mode="json"), "rows": data.write_json()})
    root = ctx.output(f"signals/sig-{identity[:24]}")
    with ctx.writer():
        if (root / "manifest.json").exists():
            verify_manifest(ctx, reference(root / "manifest.json")); return reference(root / "manifest.json")
        root.mkdir(parents=True, exist_ok=False)
        data.write_parquet(root / "signals.parquet")
        publish_manifest(root, {"version": "signal-bundle/v1", "identity": identity, "spec": spec.model_dump(mode="json"),
                                "rows": data.height, "valid_rows": data.filter(pl.col("valid")).height})
    return reference(root / "manifest.json")

def load_signal(ctx, ref):
    manifest = verify_manifest(ctx, ref)
    if manifest.get("version") != "signal-bundle/v1": raise ValueError("unsupported signal bundle")
    spec = SignalSpec.model_validate(manifest["spec"])
    path = Path(ref.path).parent / "signals.parquet"
    metadata = pq.ParquetFile(path).metadata
    size = sum(metadata.row_group(i).total_byte_size for i in range(metadata.num_row_groups))
    if metadata.num_rows > ctx.max_signal_rows or size > ctx.max_signal_bytes: raise ValueError("saved signal exceeds bounded decode budget")
    return manifest, spec, pl.scan_parquet(path)

def from_factor(result, spec, ctx, *, allow_write=False):
    if result.bars_dataset_version != (spec.bars_dataset_version or spec.dataset_identity) or result.universe_version != spec.universe_identity:
        raise ValueError("FactorResult data/universe identity mismatch")
    if spec.source_kind not in {"factor", "external"}: raise ValueError("factor adapter requires factor provenance")
    frame = result.frame
    names = set(frame.collect_schema().names())
    time = "timestamp" if "timestamp" in names else "decision_time"
    value = "value" if "value" in names else "raw_value"
    if "is_valid" in names: frame = frame.with_columns(pl.col("is_valid").alias("valid"), pl.col("invalid_reason").alias("reason"))
    frame = frame.with_columns(pl.col(time).alias("decision_time"), pl.col(time).alias("available_at"), pl.col(value).alias("score"), pl.lit(result.factor_version).alias("model_id"))
    return publish_signal(frame, spec, ctx, allow_write=allow_write)

def from_predictions(frame, spec, ctx, *, allow_write=False):
    if spec.source_kind != "oos_prediction": raise ValueError("prediction source kind required")
    names = set(frame.collect_schema().names())
    if "status" in names: frame = frame.with_columns((pl.col("status").is_in(["ok", "predicted"])).alias("valid"))
    return publish_signal(frame.with_columns(pl.col("prediction").alias("score")), spec, ctx, allow_write=allow_write)

def equal_weight(frames, spec, ctx, *, allow_write=False):
    if spec.source_kind != "equal_weight" or not frames: raise ValueError("explicit equal-weight provenance and factors required")
    # Caller supplies already comparable causal factor scores, never raw heterogeneous units.
    for frame in frames:
        if frame.select(pl.struct("decision_time","symbol").is_duplicated().any()).collect(engine="streaming").item():raise ValueError("duplicate input factor keys")
    data = pl.concat([f.select("decision_time", "available_at", "symbol", "score") for f in frames], how="vertical")
    data = data.group_by("decision_time", "symbol").agg(pl.col("available_at").max(), pl.col("score").mean(), pl.len().alias("n"))
    data = data.filter(pl.col("n") == len(frames)).drop("n")
    return publish_signal(data, spec, ctx, allow_write=allow_write)


def _verify_models(data,spec,ctx):
    models={}
    for ref in spec.model_evidence:
        info=read_metadata(ctx.verify(ref))
        for model in info.get("models",[]):
            if model["model_id"]!="model-"+content_sha256({k:v for k,v in model.items() if k!="model_id"})[:24]:raise ValueError("model identity does not match its recorded coefficients/training sample")
            models[model["model_id"]]=(model,info)
    for row in data.filter(pl.col("score").is_finite().fill_null(False) & pl.col("valid")).to_dicts():
        if row["model_id"] not in models:raise ValueError("prediction model is missing from verified fold evidence")
        model,info=models[row["model_id"]]
        if row["fold"]!=info["fold"] or row["phase"]!=info["phase"]:raise ValueError("prediction fold/phase mismatch")
        if not datetime.fromisoformat(info["test_start"])<=row["decision_time"]<datetime.fromisoformat(info["test_end"]):raise ValueError("prediction outside model OOS block")
        if datetime.fromisoformat(model["cutoff"])>row["decision_time"]:raise ValueError("model uses future training cutoff")
        expected="score" if model["method"]=="equal_weight" else "simple_return"
        if row["unit"]!=expected:raise ValueError("native prediction unit must be preserved")


def from_saved_study(ctx,manifest_ref,*,feature_set,method,name,direction_reason,phases=("dev","validation"),allow_write=False):
    from bfbt.artifacts.multifactor import load_study
    from bfbt.config.multifactor import MultifactorStudySpec
    path=ctx.verify(manifest_ref);root=path.parent
    manifest=load_study(root,expected_manifest_sha256=manifest_ref.sha256)
    study=MultifactorStudySpec.model_validate(read_metadata(root/"resolved_config.json"))
    if method not in {"equal_weight","ols","ridge"} or feature_set not in {f.name for f in study.feature_sets}:raise ValueError("unknown saved method or feature set")
    if not set(phases)<={"dev","validation","holdout"}:raise ValueError("invalid requested source phases")
    files=[];evidence=[];cutoffs=[]
    for fold in study.folds():
        if fold["phase"] not in phases:continue
        rel=f"fold-{fold['fold']:04d}"
        prediction=root/rel/"predictions.parquet"
        if not prediction.exists():
            if fold["phase"]=="holdout":raise ValueError("source holdout is sealed; adapter cannot open or recompute it")
            continue
        for file in (prediction,root/rel/"fold.json"):
            if str(file.relative_to(root)) not in manifest["files"]:raise ValueError("unverified saved fold")
            ctx.verify(reference(file))
        files.append(prediction);evidence.append(reference(root/rel/"fold.json"));cutoffs.append(fold["cutoff"])
    if not files:raise ValueError("no saved OOS predictions in requested phases")
    spec=SignalSpec(name=name,unit="score" if method=="equal_weight" else "simple_return",horizon=study.horizon,direction_reason=direction_reason,
        dataset_identity=study.dataset_version,universe_identity=study.universe_version,source_kind="oos_prediction",qualification="verified_oos",
        source_refs=(manifest_ref,),model_evidence=tuple(evidence),source_exposure=tuple(phases),training_cutoff=min(cutoffs))
    frame=pl.scan_parquet(files).filter((pl.col("set")==feature_set)&(pl.col("method")==method))
    return from_predictions(frame,spec,ctx,allow_write=allow_write)


def resolve_signal(ctx,refs,*,name,identity=None):
    if name.lower()=="latest" or identity=="latest":raise ValueError("floating signal references are not executable")
    matches=[]
    for ref in refs:
        bundle,spec,_=load_signal(ctx,ref)
        if spec.name==name and (identity is None or bundle["identity"]==identity):matches.append(ref)
    if len(matches)!=1:raise ValueError("signal name is missing or ambiguous; specify an exact identity")
    return matches[0]
