"""Read-only planning and atomic, content-addressed offline publication."""

from __future__ import annotations

from dataclasses import asdict
from decimal import Decimal
import json
from pathlib import Path
import tempfile
from typing import TYPE_CHECKING

from bfbt.artifacts.environment import capture_environment
from bfbt.config.loader import project_root
from bfbt.data.hashing import content_sha256, sha256_file

from .contracts import STUDY_ADAPTER, PriceBandStudy
from .data import books, decode, load_rounds, shards
from .replay import replay
from .report import render

if TYPE_CHECKING:
    from bfbt.strategy_research.runtime import RuntimeContext


def _json(value):
    def encode(obj):
        if isinstance(obj, Decimal):
            return format(obj, "f")
        raise TypeError(type(obj))
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, default=encode)


def _managed_root(runtime: RuntimeContext, paths) -> Path:
    if not runtime.managed or not runtime.borrowed_writer:
        raise PermissionError("managed prediction requires an admitted controller and borrowed writer")
    runtime.admit()
    task = runtime.task_root
    for path in paths:
        if (not path.is_absolute() or path.resolve(strict=True) != path
                or not path.is_relative_to(task)
                or any(p in {".aws", ".ssh", "credentials", "RESEARCHER_ACCESS.md"}
                       or p.startswith(".env") for p in path.parts)):
            raise PermissionError("managed prediction inputs must be inside the owning task")
    root = task / "research_runs"
    if root.resolve() != root:
        raise PermissionError("managed output cannot be redirected")
    return root


def _prepare(spec_path, rounds_path, books_path, runtime):
    if runtime is not None:
        _managed_root(runtime, (spec_path, rounds_path, books_path))
    with spec_path.open("rb") as stream:
        raw = stream.read(65_537)
    if len(raw) > 65_536:
        raise ValueError("study config exceeds 64 KiB")
    spec = STUDY_ADAPTER.validate_python(decode(raw))
    rounds, quotes = shards(rounds_path), shards(books_path)
    if runtime is not None:
        _managed_root(runtime, rounds + quotes)
    inputs = {name: [sha256_file(f) for f in files]
              for name, files in (("rounds", rounds), ("books", quotes))}
    frozen = {"strategy": spec.version, "config": spec.model_dump(mode="json"),
              "inputs": inputs, "environment": asdict(capture_environment(project_root()))}
    if runtime is not None:
        frozen["task_root"] = str(runtime.task_root)
    return spec, rounds, quotes, frozen


def plan(spec_path: Path, rounds_path: Path, books_path: Path, *,
         runtime: RuntimeContext | None = None) -> dict:
    spec, rounds, quotes, frozen = _prepare(spec_path, rounds_path, books_path, runtime)
    markets = load_rounds(rounds, spec)
    covered = set()
    usable = set()
    count = 0
    for book in books(quotes, markets, spec):
        count += 1
        covered.add(book.marketId)
        if book.usable_signal_quote(markets[book.marketId], spec):
            usable.add(book.marketId)
    if not count:
        raise ValueError("no book snapshots")
    total = len(markets) - spec.warmup_rounds
    max_fee = max(m.fee_bps for m in markets.values() if m.start_ms >= spec.start_ms)
    result = {
        "plan_id": content_sha256(frozen), "config": frozen["config"],
        "rounds": total, "snapshots": count, "rounds_without_book": total - len(covered),
        "rounds_without_usable_window_quote": total - len(usable),
        "max_spend_usdt": str(total * spec.stake),
        "max_fee_value_usdt": str(total * spec.stake * max_fee / 10_000),
        "warning": "每场最多一次。上限按每场满额估算，价差、等待和深度可能抵消优势。"
                   "输入的费率、可知时间、到账时间和盘口覆盖需独立核对。",
    }
    if isinstance(spec, PriceBandStudy):
        # Plan reports coverage, not signals or simulated trades. Exact costs and
        # release times are already pinned by the round-file digests in frozen.
        result.update(
            warmup_rounds=0,
            fee_bps_range=[min(m.fee_bps for m in markets.values()), max_fee],
            delay_ms_range=[min(m.delay_ms for m in markets.values()),
                            max(m.delay_ms for m in markets.values())],
            credit_lag_ms_range=[op(m.credited_ms - m.known_ms for m in markets.values())
                                 for op in (min, max)],
            warning="单方向卖一闭区间仅约束触发，延迟后限价按触发价。无历史预热。"
                    "请核对逐场费率、强制延迟、到账假设和盘口覆盖。成本上限按每场满额估算。",
        )
    return result


def run(spec_path: Path, rounds_path: Path, books_path: Path, *, plan_id: str,
        allow_research: bool = False, allow_write: bool = False,
        runtime: RuntimeContext | None = None) -> dict:
    if not allow_research or not allow_write:
        raise ValueError("both --allow-research and --allow-write required")
    if runtime is not None:
        root = _managed_root(runtime, (spec_path, rounds_path, books_path))
        with runtime.writer():
            return _publish(spec_path, rounds_path, books_path, plan_id, root, runtime)
    root = project_root() / "data" / "backtest" / "research_runs"
    return _publish(spec_path, rounds_path, books_path, plan_id, root, None)


def _publish(spec_path, rounds_path, books_path, plan_id, root, runtime):
    spec, rounds, quotes, frozen = _prepare(spec_path, rounds_path, books_path, runtime)
    if plan_id != content_sha256(frozen):
        raise ValueError("plan mismatch: check configuration, data and source environment")
    markets = load_rounds(rounds, spec)
    run_id = "pm-" + plan_id[:24]
    target = root / run_id
    if target.exists():
        raise ValueError(f"immutable study already exists: {target}")
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root, prefix=".pm-") as tmp:
        stage = Path(tmp)
        with (stage / "rounds.jsonl").open("w", encoding="utf-8") as ledger, (
            stage / "credits.jsonl"
        ).open("w", encoding="utf-8") as credits:
            summary = replay(
                spec, markets, books(quotes, markets, spec),
                lambda row: ledger.write(_json(row) + "\n"),
                lambda row: credits.write(_json(row) + "\n"),
            )
        if summary["status_counts"].get("no_book") == summary["rounds"]:
            raise ValueError("no book snapshots")
        (stage / "summary.json").write_text(_json(summary) + "\n", encoding="utf-8")
        render(stage, run_id, spec, summary)
        if content_sha256(_prepare(spec_path, rounds_path, books_path, runtime)[-1]) != plan_id:
            raise ValueError("inputs or environment changed during replay")
        inventory = {p.name: sha256_file(p) for p in stage.iterdir()}
        manifest = {**frozen, "plan_id": plan_id, "run_id": run_id,
                    "schema": "prediction-study/v1", "files": inventory}
        (stage / "manifest.json").write_text(_json(manifest) + "\n", encoding="utf-8")
        stage.rename(target)
    return {"run_id": run_id, "report": str(target / "report.zh-CN.html"),
            "summary": json.loads(_json(summary))}
