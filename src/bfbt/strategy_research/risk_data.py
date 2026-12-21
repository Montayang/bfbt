"""Immutable, causal daily risk inputs, shared across candidates without account state."""
from datetime import timedelta
from pathlib import Path
import polars as pl
from bfbt.data.hashing import content_sha256
from bfbt.strategy_research.runtime import reference, publish_manifest, verify_manifest
from bfbt.strategy_research.contracts import FileRef

VERSION = "risk-history/v1"
SCHEMA = {"return_time": pl.Datetime("ms", "UTC"), "known_at": pl.Datetime("ms", "UTC"),
          "symbol": pl.String, "simple_return": pl.Float64}


def publish_history(ctx, frame, *, name, dataset_identity, universe_identity, sources,
                    qualification="unverified_external", allow_write=False, _native=False):
    if not allow_write:
        raise PermissionError("risk history publication requires write authorization")
    if qualification not in {"native_complete_days", "unverified_external"}:
        raise ValueError("unknown risk history qualification")
    if qualification=="native_complete_days" and not _native:
        raise ValueError("native qualification requires the complete-day bars adapter")
    if not sources or not name or not dataset_identity or not universe_identity:
        raise ValueError("risk history needs explicit identities and sources")
    for ref in sources:
        ctx.verify(ref)
    frame = frame.lazy() if isinstance(frame, pl.DataFrame) else frame
    frame = frame.select([pl.col(k).cast(v, strict=True) for k, v in SCHEMA.items()])
    count = frame.select(pl.len()).collect(engine="streaming").item()
    if count == 0 or count > ctx.max_signal_rows or count*48 > ctx.max_signal_bytes:
        raise ValueError("risk history row/decode budget exceeded or empty input")
    bad = frame.filter(pl.any_horizontal(pl.all().is_null()) | ~pl.col("simple_return").is_finite()
        | (pl.col("simple_return") <= -1) | (pl.col("known_at") < pl.col("return_time"))
        | (pl.col("return_time").dt.epoch("ms") % 86_400_000 != 0)
        | (pl.col("symbol").str.len_chars() == 0)).select(pl.len()).collect(engine="streaming").item()
    if bad or frame.group_by("return_time", "symbol").len().filter(pl.col("len") > 1).select(pl.len()).collect(engine="streaming").item():
        raise ValueError("risk history has invalid returns/times or duplicate keys")
    coverage=frame.select(pl.col("return_time").min().alias("start"),pl.col("return_time").max().alias("end"),
        pl.col("symbol").n_unique().alias("symbols")).collect(engine="streaming").row(0,named=True)
    coverage={k:v.isoformat() if hasattr(v,"isoformat") else v for k,v in coverage.items()}
    source_id = content_sha256({"name":name,"dataset":dataset_identity,"universe":universe_identity,
        "sources":[r.model_dump(mode="json") for r in sources],"qualification":qualification})
    # Content identity includes every normalized row, not a mutable display alias.
    from bfbt.data.hashing import sha256_file
    with ctx.writer():
        import tempfile
        tempdir = ctx.output("risk-inputs")
        tempdir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".publish-", dir=tempdir) as temporary:
            path=Path(temporary)/"returns.parquet"
            frame.sort("return_time", "symbol").sink_parquet(path)
            identity=content_sha256({"source":source_id,"returns":sha256_file(path)})
            root=tempdir/identity
            if (root/"manifest.json").exists():
                verify_manifest(ctx, reference(root/"manifest.json"))
                return reference(root/"manifest.json")
            root.mkdir(exist_ok=False)
            path.rename(root/"returns.parquet")
            publish_manifest(root,{"version":VERSION,"identity":identity,"name":name,
                "dataset_identity":dataset_identity,"universe_identity":universe_identity,
                "qualification":qualification,"day_boundary":"UTC00:00","return_unit":"simple_return",
                "sources":[r.model_dump(mode="json") for r in sources],"rows":count,"coverage":coverage})
            # Coverage is descriptive metadata, not proof of every symbol/day being complete.
    return reference(root/"manifest.json")


def from_bars(ctx, bars_ref, *, name, dataset_identity, universe_identity, base_interval, allow_write=False):
    from bfbt.config.durations import duration_seconds
    delta=duration_seconds(base_interval)
    if delta > 86400 or 86400 % delta:
        raise ValueError("risk bars must divide a UTC day")
    bars=pl.scan_parquet(ctx.verify(bars_ref))
    required={"symbol","open_time","close_time","close","is_complete","dataset_version","interval"}
    if not required<=set(bars.collect_schema().names()):
        raise ValueError("native risk bars require complete/version/interval evidence")
    versions=bars.select("dataset_version","interval").unique().collect(engine="streaming")
    if versions.height!=1 or versions.item(0,"interval")!=base_interval or not versions.item(0,"dataset_version"):
        raise ValueError("native risk bars require one exact dataset version and interval")
    bars=bars.select(*required)
    # Incomplete/duplicate days never manufacture daily returns. A final close alone is insufficient.
    daily=bars.with_columns(pl.col("open_time").dt.truncate("1d").alias("day")).group_by("symbol","day").agg(
        pl.len().alias("n"),pl.col("open_time").n_unique().alias("unique"),
        pl.col("open_time").min().alias("first"),pl.col("close_time").max().alias("end"),
        ((pl.col("close_time")-pl.col("open_time")).dt.total_seconds()==delta).all().alias("durations"),
        ((pl.col("open_time").dt.epoch("ms") % (delta*1000))==0).all().alias("aligned"),
        (pl.col("close").is_finite() & (pl.col("close") > 0)).all().alias("valid"),
        pl.col("is_complete").fill_null(False).all().alias("complete"),
        pl.col("close").sort_by("open_time").last().alias("price"))
    daily=daily.filter((pl.col("n")==86400//delta)&(pl.col("unique")==pl.col("n"))
        &(pl.col("first")==pl.col("day"))&(pl.col("end")==pl.col("day")+timedelta(days=1))
        &pl.col("durations")&pl.col("aligned")&pl.col("valid")&pl.col("complete")).sort("symbol","day")
    daily=daily.with_columns(pl.col("price").shift(1).over("symbol").alias("previous"),
        pl.col("day").shift(1).over("symbol").alias("previous_day"))
    returns=daily.filter(pl.col("previous_day")==pl.col("day")-timedelta(days=1)).select(
        pl.col("end").alias("return_time"),pl.col("end").alias("known_at"),"symbol",
        (pl.col("price")/pl.col("previous")-1).alias("simple_return"))
    return publish_history(ctx,returns,name=name,dataset_identity=dataset_identity,universe_identity=universe_identity,
        sources=(bars_ref,),qualification="native_complete_days",allow_write=allow_write,_native=True)


def load_history(ctx, ref, request=None):
    value=verify_manifest(ctx,ref)
    if value.get("version") != VERSION:
        raise ValueError("versioned daily risk history required")
    if request and (value["dataset_identity"],value["universe_identity"]) != (request.dataset_identity,request.universe_identity):
        raise ValueError("risk input data/universe identity mismatch")
    if value["rows"] > ctx.max_signal_rows:
        raise ValueError("risk history exceeds row budget")
    for raw in value["sources"]:
        ctx.verify(FileRef.model_validate(raw))
    path=Path(ref.path).parent/"returns.parquet"
    return value, path
