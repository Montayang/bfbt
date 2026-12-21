"""Deterministic bilingual HTML report rebuilt only from run artifacts."""

from __future__ import annotations

import html
import json
from bisect import bisect_left
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

import polars as pl

from bfbt.factors.registry import FACTOR_REGISTRY
from bfbt.reports.locales import write_html_variants
from bfbt.reports.workbench import WORKBENCH_CSS, WORKBENCH_TABS, interactive_html as _interactive_html

REPORT_VERSION = "a60-event-v22-fill-costs"
NA = "暂无 / N/A"


class ReportError(ValueError):
    """A report cannot be reconstructed from the run directory."""


def _map(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, dict) else {}


def _get(value: object, *keys: str, default: Any = None) -> Any:
    current = value
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return default
        current = current[key]
    return current


def _text(value: object) -> str:
    if value is None or value == "":
        return NA
    if isinstance(value, bool):
        return "是 / Yes" if value else "否 / No"
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    return str(value)


def _number(value: object, digits: int = 4) -> str:
    return NA if value is None else f"{float(value):,.{digits}f}"


def _percent(value: object, digits: int = 2) -> str:
    return NA if value is None else f"{float(value) * 100:,.{digits}f}%"


def _currency(value: object, currency: str) -> str:
    return NA if value is None else f"{float(value):,.4f} {currency}"


def _table(rows: list[tuple[str, str]]) -> str:
    body = "".join(
        f"<tr><th>{html.escape(label)}</th><td>{html.escape(value)}</td></tr>"
        for label, value in rows
    )
    return f'<table class="definition"><tbody>{body}</tbody></table>'


def _data_table(headers: list[str], rows: list[list[str]]) -> str:
    head = "".join(f"<th>{html.escape(value)}</th>" for value in headers)
    body = "".join(
        "<tr>"
        + "".join(
            f'<td data-label="{html.escape(headers[index])}">'
            f"{html.escape(value)}</td>"
            for index, value in enumerate(row)
        )
        + "</tr>"
        for row in rows
    )
    return (
        '<div class="table-wrap"><table class="data-table">'
        f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"
    )


def _equity_svg(
    equities: list[float],
    drawdowns: list[float],
    timestamps: list[object],
) -> str:
    width, height, padding = 960, 300, 30
    if not equities:
        raise ReportError("returns artifact is empty")
    minimum, maximum = min(equities), max(equities)
    span = maximum - minimum or 1.0
    denominator = max(1, len(equities) - 1)
    indexes = list(range(len(equities)))
    if len(indexes) > 1_600:
        step = (len(indexes) - 1) / 1_599
        indexes = sorted({round(index * step) for index in range(1_600)})
    points = []
    for index in indexes:
        x = padding + index / denominator * (width - 2 * padding)
        y = padding + (maximum - equities[index]) / span * (height - 2 * padding)
        points.append(f"{x:.2f},{y:.2f}")
    worst = min(drawdowns) if drawdowns else 0.0
    return (
        f'<svg viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="Equity curve; maximum drawdown {worst:.4%}">'
        '<rect width="100%" height="100%" fill="#0d1722" rx="14"/>'
        '<line x1="30" y1="270" x2="930" y2="270" stroke="#263849"/>'
        f'<polyline points="{" ".join(points)}" fill="none" '
        'stroke="#36c9a6" stroke-width="3"/>'
        f'<text x="30" y="292" fill="#8ba1b4" font-size="12">'
        f'{html.escape(_text(timestamps[0]))}</text>'
        f'<text x="930" y="292" text-anchor="end" fill="#8ba1b4" '
        f'font-size="12">{html.escape(_text(timestamps[-1]))}</text>'
        f'<text x="30" y="20" fill="#8ba1b4" font-size="12">'
        f'最大回撤 / Max drawdown {worst:.2%}</text>'
        f'<text x="930" y="20" text-anchor="end" fill="#8ba1b4" '
        f'font-size="12">期末净值 / Ending equity {equities[-1]:.4f}</text>'
        "</svg>"
    )



def _sample_indexes(length: int, limit: int) -> list[int]:
    if length <= 0:
        return []
    if length <= limit:
        return list(range(length))
    step = (length - 1) / (limit - 1)
    return sorted({round(index * step) for index in range(limit)})


def _bounded_lazy_sample(
    frame: pl.LazyFrame,
    *,
    limit: int,
    extra_index: int | None = None,
) -> pl.DataFrame:
    count = int(frame.select(pl.len()).collect(engine="streaming").item())
    if count == 0:
        return frame.limit(0).collect(engine="streaming")
    indexes = set(_sample_indexes(count, limit - (extra_index is not None)))
    if extra_index is not None:
        indexes.add(extra_index)
    return (
        frame.with_row_index("_sample_row")
        .filter(pl.col("_sample_row").is_in(sorted(indexes)))
        .drop("_sample_row")
        .collect(engine="streaming")
    )


def _bounded_returns(root: Path, *, limit: int = 1_360) -> tuple[pl.DataFrame, int]:
    lazy = pl.scan_parquet(
        root / "tables" / "returns.parquet", hive_partitioning=False
    ).sort("timestamp")
    summary = lazy.select(
        pl.len().alias("rows"),
        pl.col("drawdown").arg_min().alias("worst_index"),
    ).collect(engine="streaming").row(0, named=True)
    rows = int(summary["rows"])
    if rows == 0:
        raise ReportError("returns artifact is empty")
    sample = _bounded_lazy_sample(
        lazy,
        limit=limit,
        extra_index=int(summary["worst_index"]),
    )
    return sample.sort("timestamp"), rows


def _bounded_event_times(frame: pl.LazyFrame, *, limit: int) -> list[datetime]:
    sampled = _bounded_lazy_sample(
        frame.sort("event_time"), limit=limit
    )
    return sampled["event_time"].to_list() if sampled.height else []


def _fill_cost(execution: Mapping[str, Any], model: str, bps_key: str, notional: object) -> float | None:
    """Recover fixed costs for historical Event trades only when the model is known."""
    cost = _map(execution.get(model))
    if cost.get("model") == "zero":
        return 0.0
    if (cost.get("model") not in {"fixed_bps", "constant", "constant_bps"}
            or cost.get(bps_key) is None or notional is None):
        return None
    return abs(float(notional)) * float(cost[bps_key]) / 10_000.0


def _interactive_payload(
    root: Path,
    returns: pl.DataFrame,
    *,
    source_return_rows: int,
    execution: Mapping[str, Any] | None = None,
) -> str:
    """Build a compact curve without dropping any execution audit point."""

    full_returns = (
        pl.scan_parquet(
            root / "tables" / "returns.parquet", hive_partitioning=False
        )
        .sort("timestamp")
        .collect(engine="streaming")
    )
    timestamps = full_returns["timestamp"].to_list()
    if not timestamps:
        raise ReportError("returns artifact is empty")
    uniform_snapshots = set(_sample_indexes(len(timestamps), 180))
    uniform_snapshots.add(int(full_returns["drawdown"].arg_min()))
    timestamp_type = pl.Datetime("ms", "UTC")
    table_specs = (
        ("trades", "fill_time", None),
        ("rankings", "timestamp", 80),
        ("position_instructions", "decision_time", 240),
        ("risk_events", "evaluation_time", None),
        ("missing_price_events", "timestamp", None),
    )
    event_times: list[datetime] = []
    for table, column, event_limit in table_specs:
        path = root / "tables" / f"{table}.parquet"
        if path.is_file() and column in pl.scan_parquet(path).collect_schema().names():
            events = (
                pl.scan_parquet(path)
                .select(pl.col(column).cast(timestamp_type).alias("event_time"))
                .filter(pl.col("event_time").is_not_null())
            )
            if event_limit is None:
                event_times.extend(
                    events.unique().sort("event_time").collect(engine="streaming")[
                        "event_time"
                    ].to_list()
                )
            else:
                event_times.extend(
                    _bounded_event_times(events, limit=event_limit)
                )
    event_times = sorted(set(event_times))
    selected_event_times = event_times
    event_to_index: dict[str, int] = {}
    for event in selected_event_times:
        index = min(bisect_left(timestamps, event), len(timestamps) - 1)
        uniform_snapshots.add(index)
        event_to_index[_text(event)] = index
    snapshot_indexes = sorted(uniform_snapshots)
    snapshot_times = [timestamps[index] for index in snapshot_indexes]
    snapshot_keys = {_text(value) for value in snapshot_times}
    position_context_times = sorted(
        {
            timestamps[neighbor]
            for index in snapshot_indexes
            for neighbor in (
                max(0, index - 1),
                index,
                min(len(timestamps) - 1, index + 1),
            )
        }
    )
    position_context_values = pl.Series(
        "timestamp", position_context_times, dtype=timestamp_type
    )
    event_values = pl.Series(
        "event_time", selected_event_times, dtype=timestamp_type
    )
    snapshots: dict[str, dict[str, object]] = {
        _text(value): {
            "positions": [],
            "positions_before": [],
            "positions_after": [],
            "position_before_time": None,
            "position_after_time": None,
            "trades": [],
            "rankings": [],
            "instructions": [],
            "risk_events": [],
            "missing_price_events": [],
        }
        for value in snapshot_times
    }

    affected_symbols_by_index: dict[int, set[str]] = {}
    trades_path = root / "tables" / "trades.parquet"
    if trades_path.is_file():
        trade_keys = (
            pl.scan_parquet(trades_path)
            .select(
                pl.col("fill_time").cast(timestamp_type),
                pl.col("symbol").cast(pl.String),
            )
            .filter(pl.col("fill_time").is_not_null())
            .collect(engine="streaming")
        )
        for fill_time, symbol in trade_keys.iter_rows():
            index = min(bisect_left(timestamps, fill_time), len(timestamps) - 1)
            affected_symbols_by_index.setdefault(index, set()).add(str(symbol))

    positions_path = root / "tables" / "positions.parquet"
    if positions_path.is_file():
        lazy = pl.scan_parquet(positions_path).with_columns(
            pl.col("timestamp").cast(timestamp_type)
        )
        available = set(lazy.collect_schema().names())
        columns = [
            column
            for column in (
                "timestamp",
                "symbol",
                "quantity",
                "actual_weight",
                "mark_price",
                "signed_notional",
                "unrealized_pnl",
                "average_entry_price",
                "used_margin",
                "available_margin",
                "maintenance_margin",
                "liquidation_threshold",
                "stop_loss_level",
                "take_profit_level",
                "trailing_stop_level",
                "consecutive_adds",
            )
            if column in available
        ]
        position_rows_per_time = max(
            1, min(80, 4_000 // max(1, len(position_context_times)))
        )
        positions = (
            lazy.filter(
                pl.col("timestamp")
                .cast(timestamp_type)
                .is_in(position_context_values.implode())
            )
            .select(columns)
            .sort(["timestamp", "symbol"])
            .group_by("timestamp", maintain_order=True)
            .head(position_rows_per_time)
            .collect()
        )
        positions_by_time: dict[str, list[dict[str, object]]] = {}
        for row in positions.iter_rows(named=True):
            key = _text(row.pop("timestamp"))
            bucket = positions_by_time.setdefault(key, [])
            if len(bucket) < position_rows_per_time:
                bucket.append(row)
        precise_positions: dict[tuple[str, str], dict[str, object]] = {}
        requested_pairs = {
            (timestamps[neighbor], symbol)
            for index, symbols in affected_symbols_by_index.items()
            for neighbor in (
                max(0, index - 1),
                min(len(timestamps) - 1, index + 1),
            )
            for symbol in symbols
        }
        if requested_pairs:
            requested = pl.DataFrame(
                {
                    "timestamp": [value[0] for value in requested_pairs],
                    "symbol": [value[1] for value in requested_pairs],
                },
                schema_overrides={"timestamp": timestamp_type},
            )
            precise = (
                lazy.select(columns)
                .join(requested.lazy(), on=["timestamp", "symbol"], how="inner")
                .sort(["timestamp", "symbol"])
                .collect(engine="streaming")
            )
            for row in precise.iter_rows(named=True):
                timestamp = _text(row.pop("timestamp"))
                precise_positions[(timestamp, str(row["symbol"]))] = row
        for index in snapshot_indexes:
            key = _text(timestamps[index])
            before_key = _text(timestamps[max(0, index - 1)])
            after_key = _text(timestamps[min(len(timestamps) - 1, index + 1)])
            affected = sorted(affected_symbols_by_index.get(index, ()))
            if affected:
                snapshots[key]["positions"] = positions_by_time.get(key, [])
                snapshots[key]["positions_before"] = [
                    precise_positions[(before_key, symbol)]
                    for symbol in affected
                    if (before_key, symbol) in precise_positions
                ]
                snapshots[key]["positions_after"] = [
                    precise_positions[(after_key, symbol)]
                    for symbol in affected
                    if (after_key, symbol) in precise_positions
                ]
            else:
                snapshots[key]["positions"] = positions_by_time.get(key, [])
                snapshots[key]["positions_before"] = positions_by_time.get(
                    before_key, []
                )
                snapshots[key]["positions_after"] = positions_by_time.get(
                    after_key, []
                )
            snapshots[key]["position_before_time"] = before_key
            snapshots[key]["position_after_time"] = after_key

    def attach(
        *,
        table: str,
        time_column: str,
        payload_key: str,
        fields: tuple[str, ...],
        preserve_all_rows: bool = False,
    ) -> None:
        path = root / "tables" / f"{table}.parquet"
        if not path.is_file() or not selected_event_times:
            return
        lazy = pl.scan_parquet(path)
        available = set(lazy.collect_schema().names())
        if time_column not in available:
            return
        selected = [time_column] + [
            field for field in fields if field in available and field != time_column
        ]
        sort_columns = [time_column]
        if "sequence" in available:
            sort_columns.append("sequence")
        elif "symbol" in available:
            sort_columns.append("symbol")
        event_rows_per_time = (
            None
            if preserve_all_rows
            else max(1, min(80, 4_000 // max(1, len(selected_event_times))))
        )
        selected_rows = (
            lazy.filter(
                pl.col(time_column)
                .cast(timestamp_type)
                .is_in(event_values.implode())
            )
            .select(selected)
            .sort(sort_columns)
        )
        if event_rows_per_time is not None:
            selected_rows = selected_rows.group_by(
                time_column, maintain_order=True
            ).head(event_rows_per_time)
        rows = selected_rows.collect(engine="streaming")
        for row in rows.iter_rows(named=True):
            event_key = _text(row.pop(time_column))
            row = {
                key: _text(value) if isinstance(value, datetime) else value
                for key, value in row.items()
            }
            index = event_to_index.get(event_key)
            if index is None:
                continue
            snapshot_key = _text(timestamps[index])
            row[time_column] = event_key
            if table == "trades" and "fee_amount" not in row and execution:
                if row.get("instruction_reason_code") != "ISOLATED_LIQUIDATION":
                    row["fee_amount"] = _fill_cost(execution, "fee", "taker_bps", row.get("notional"))
                    row["slippage_amount"] = _fill_cost(execution, "slippage", "bps", row.get("notional"))
            if event_rows_per_time is None or len(
                snapshots[snapshot_key][payload_key]
            ) < event_rows_per_time:
                snapshots[snapshot_key][payload_key].append(row)

    attach(
        table="trades",
        time_column="fill_time",
        payload_key="trades",
        fields=(
            "symbol",
            "sequence",
            "side",
            "old_weight",
            "target_weight",
            "filled_weight",
            "fill_price",
            "notional",
            "instruction_reason_code",
            "cost_booking_time",
            "fee_amount",
            "slippage_amount",
            "liquidation_fee_amount",
        ),
        preserve_all_rows=True,
    )
    attach(
        table="rankings",
        time_column="timestamp",
        payload_key="rankings",
        fields=(
            "symbol",
            "factor_name",
            "raw_score",
            "ordinal_rank",
            "percentile_rank",
            "sample_count",
        ),
    )
    attach(
        table="position_instructions",
        time_column="decision_time",
        payload_key="instructions",
        fields=(
            "instruction_id",
            "rank_source_time",
            "symbol",
            "side",
            "instruction_mode",
            "requested_delta_notional",
            "constrained_delta_notional",
            "requested_target_weight",
            "source_event_id",
            "reason_code",
            "priority",
        ),
    )
    attach(
        table="risk_events",
        time_column="evaluation_time",
        payload_key="risk_events",
        fields=(
            "event_id",
            "trigger_time",
            "fill_time",
            "symbol",
            "event_type",
            "direction",
            "entry_price",
            "trigger_level",
            "observed_price",
            "liquidation_phase",
            "liquidation_price",
            "isolated_collateral",
            "maintenance_margin",
            "liquidation_fee",
            "bankruptcy_offset",
            "action",
            "reason_code",
        ),
        preserve_all_rows=True,
    )

    attach(table="missing_price_events", time_column="timestamp", payload_key="missing_price_events",
           fields=("symbol", "kind", "source", "price_time", "price", "stale_seconds", "exposure",
                   "equity_fraction", "event_id", "trigger_time", "planned_fill_time", "actual_fill_time",
                   "delay_seconds", "reason"), preserve_all_rows=True)

    curve_indexes = set(_sample_indexes(len(timestamps), 1_000))
    curve_indexes.update(snapshot_indexes)
    points = []
    fields = (
        "equity",
        "drawdown",
        "gross_price_return",
        "fee_cost",
        "slippage_cost",
        "funding_return",
        "net_return",
        "gross_exposure",
        "net_exposure",
        "turnover",
    )
    for index in sorted(curve_indexes):
        row = full_returns.row(index, named=True)
        timestamp = _text(row["timestamp"])
        snapshot = snapshots.get(timestamp, {})
        point: dict[str, object] = {
            "timestamp": timestamp,
            "snapshot": timestamp if timestamp in snapshot_keys else None,
            "trade_event": bool(
                snapshot.get("trades")
                or snapshot.get("instructions")
                or snapshot.get("risk_events")
                or snapshot.get("missing_price_events")
            ),
        }
        for field in fields:
            value = row.get(field)
            point[field] = None if value is None else float(value)
        points.append(point)
    preserved_trade_rows = sum(
        len(snapshot["trades"]) for snapshot in snapshots.values()
    )
    row_schemas: dict[str, list[str]] = {}
    for payload_key in (
        "positions",
        "positions_before",
        "positions_after",
        "trades",
        "rankings",
        "instructions",
        "risk_events",
        "missing_price_events",
    ):
        schema = next(
            (
                list(rows[0])
                for snapshot in snapshots.values()
                if (rows := snapshot[payload_key])
            ),
            [],
        )
        row_schemas[payload_key] = schema
        if not schema:
            continue
        for snapshot in snapshots.values():
            snapshot[payload_key] = [
                [row.get(field) for field in schema]
                for row in snapshot[payload_key]
            ]

    payload = {
        "limits": {
            "curve_points": 1_000,
            "event_times": None,
            "rows_per_snapshot_table": 80,
            "return_sample_rows": len(returns),
            "source_return_rows": source_return_rows,
            "preserved_event_times": len(selected_event_times),
            "preserved_trade_rows": preserved_trade_rows,
            "interactive_points": len(points),
        },
        "points": points,
        "row_schemas": row_schemas,
        "snapshots": snapshots,
    }
    return json.dumps(
        payload,
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).replace("</", "<\\/")



def _factor_context(
    root: Path,
    config: Mapping[str, Any],
    metadata: Mapping[str, Any],
) -> tuple[str, Mapping[str, Any]]:
    names = metadata.get("factor_names")
    name = str(names[0]) if isinstance(names, list) and names else ""
    factor_path = root / "tables" / "factor_values.parquet"
    if not name and factor_path.is_file():
        frame = (
            pl.scan_parquet(factor_path)
            .select("factor_name")
            .unique()
            .sort("factor_name")
            .collect()
        )
        if frame.height:
            name = str(frame.item(0, "factor_name"))
    definitions = _get(config, "factor", "factors", default=[])
    definitions = definitions if isinstance(definitions, list) else []
    if not name and len(definitions) == 1:
        name = str(_map(definitions[0]).get("name", ""))
    definition = next(
        (
            _map(item)
            for item in definitions
            if str(_map(item).get("name", "")) == name
        ),
        {},
    )
    return name, definition


def _factor_html(name: str, definition: Mapping[str, Any]) -> str:
    registered = FACTOR_REGISTRY.get(name)
    zh = registered.display_name_zh if registered else name or "未登记因子"
    en = registered.display_name_en if registered else name or "Unregistered factor"
    formula = (
        registered.formula
        if registered and registered.formula
        else "未在因子注册表中提供 / Not documented in factor registry"
    )
    description = (
        registered.description_zh
        if registered and registered.description_zh
        else "该因子尚未提供中文说明，请在因子注册信息中补充。"
    )
    labels = {
        "lookback": "回看窗口 / Lookback",
        "skip_recent": "跳过近期 / Skip Recent",
        "window": "滚动窗口 / Rolling Window",
        "horizon": "预测周期 / Horizon",
        "source_interval": "EMA K线周期 / EMA Candle Interval",
        "fast_span": "快速 EMA 周期 / Fast EMA Span",
        "slow_span": "慢速 EMA 周期 / Slow EMA Span",
    }
    parameters = _map(definition.get("parameters"))
    if name == "momentum":
        lookback = _text(parameters.get("lookback"))
        skip = parameters.get("skip_recent")
        formula = (
            f"close(t) / close(t-{lookback}) - 1"
            if skip is None
            else (
                f"close(t-{_text(skip)}) / "
                f"close(t-{_text(skip)}-{lookback}) - 1"
            )
        )
    elif name == "intrabar_ema_ratio":
        fast = _text(parameters.get("fast_span"))
        slow = _text(parameters.get("slow_span"))
        source = _text(parameters.get("source_interval"))
        formula = (
            f"EMA{fast}_{source}_live(t) / "
            f"EMA{slow}_{source}_live(t) - 1"
        )
    rows = [
        ("因子标识 / Factor ID", name or NA),
        ("因子版本 / Factor Version", _text(definition.get("version"))),
        ("计算频率 / Compute Interval", _text(definition.get("compute_interval"))),
    ]
    rows.extend(
        (labels.get(key, f"{key} / Parameter"), _text(parameters[key]))
        for key in sorted(parameters)
    )
    preprocess = definition.get("preprocess")
    preprocess = preprocess if isinstance(preprocess, list) else []
    names = [
        str(_map(item).get("name"))
        for item in preprocess
        if _map(item).get("name")
    ]
    translations = {
        "rank": "截面排名到 0–1 / Cross-sectional rank to 0–1",
        "zscore": "截面标准化 / Cross-sectional z-score",
        "winsorize": "截面缩尾 / Cross-sectional winsorization",
    }
    rows.append(
        (
            "截面预处理 / Preprocess",
            "；".join(translations.get(item, item) for item in names)
            if names
            else "无 / None",
        )
    )
    return f"""
<section class="card">
<div class="section-heading"><div><p class="eyebrow">FACTOR</p>
<h2>因子说明 / Factor Definition</h2></div>
<span class="pill">{html.escape(zh)} / {html.escape(en)}</span></div>
<p class="description">{html.escape(description)}</p>
<div class="formula"><span>因子公式 / Factor Formula</span>
<code>{html.escape(formula)}</code></div>
<section class="subsection parameter-grid"><h3>因子参数 / Factor Parameters</h3>
{_table(rows)}</section>
</section>"""


def _portfolio_rule(config: Mapping[str, Any]) -> str:
    portfolio = _map(_get(config, "backtest", "portfolio", default={}))
    rank_selection = _map(portfolio.get("selection"))
    if rank_selection.get("mode") == "factor_crossover":
        crossover = _map(rank_selection.get("crossover"))
        return (
            f"逐合约独立跟踪因子穿越：从不高于 "
            f"{_text(crossover.get('entry_threshold'))} 穿越到其上方时开多，"
            f"从不低于 {_text(crossover.get('exit_threshold'))} 穿越到其下方时平多；"
            "首次有效值不触发，数据缺口重置。"
        )
    if rank_selection.get("mode") == "rank_descent":
        descent = _map(rank_selection.get("descent"))
        return (
            f"跟踪每个合约从 Rank ≥ {_text(descent.get('start_rank_at_least'))} "
            f"开始的非上升路径（持平保留、Rank 数字变大重置）；首次到达 "
            f"Rank {_text(descent.get('entry_rank'))} 时做多。"
            "全账户仅持有一个合约，新信号先平旧仓再开新仓。"
        )
    if portfolio.get("construction") == "long_short_count":
        selection = (
            f"做多得分最高的 {_text(portfolio.get('long_count'))} 个合约，"
            f"做空得分最低的 {_text(portfolio.get('short_count'))} 个合约"
        )
    elif portfolio.get("construction") == "long_short_quantile":
        selection = (
            f"做多最高 {_percent(portfolio.get('long_quantile'))} 分位，"
            f"做空最低 {_percent(portfolio.get('short_quantile'))} 分位"
        )
    else:
        selection = "按照配置选择多空合约"
    weighting = {
        "equal": "等权 / Equal weight",
        "score": "按得分加权 / Score weighted",
        "inverse_volatility": "波动率倒数加权 / Inverse volatility",
    }.get(str(portfolio.get("weighting")), _text(portfolio.get("weighting")))
    return f"{selection}；{weighting}。"


def _rank_factor_label(config: Mapping[str, Any]) -> str:
    factors = _get(config, "factor", "factors", default=[])
    first = factors[0] if isinstance(factors, list) and factors else {}
    name = str(_map(first).get("name") or "factor")
    registered = FACTOR_REGISTRY.get(name)
    display = (
        registered.display_name_zh
        if registered is not None and registered.display_name_zh
        else name
    )
    return f"{display}（{name}）"


def _execution_html(config: Mapping[str, Any], actual_end: object) -> str:
    backtest = _map(config.get("backtest"))
    schedule = _map(backtest.get("schedule"))
    portfolio = _map(backtest.get("portfolio"))
    execution = _map(backtest.get("execution"))
    fee = _map(execution.get("fee"))
    slippage = _map(execution.get("slippage"))
    funding = _map(execution.get("funding"))
    valuation = _map(backtest.get("valuation"))
    risk = _map(backtest.get("risk"))
    selection_mode = _get(
        config, "backtest", "portfolio", "selection", "mode", default=""
    )
    fill = {
        "next_bar_open": "信号后下一根基础 K 线开盘价 / Next base-bar open"
    }.get(str(execution.get("fill_price")), _text(execution.get("fill_price")))
    mark = {
        "mark_close": "标记价格收盘价 / Mark-price close",
        "trade_close": "成交价格收盘价 / Trade-price close",
    }.get(str(valuation.get("price")), _text(valuation.get("price")))
    funding_text = (
        f"启用；缺失策略：{_text(funding.get('missing_policy'))} / "
        f"Enabled; missing policy: {_text(funding.get('missing_policy'))}"
        if funding.get("enabled")
        else "关闭 / Disabled"
    )
    rows = [
        ("组合与下单规则 / Portfolio Rule", _portfolio_rule(config)),
        ("因子计算频率 / Factor Interval", _text(schedule.get("factor_interval"))),
        ("调仓频率 / Rebalance Interval", _text(schedule.get("rebalance_interval"))),
        ("基础 K 线 / Base Bar", _text(_get(config, "data", "time", "base_interval"))),
        (
            "信号延迟 / Signal Delay",
            f"{_text(schedule.get('signal_delay_bars'))} 根基础 K 线 / base bar(s)",
        ),
        ("成交位置 / Fill Location", fill),
        ("目标总敞口 / Gross Exposure", _percent(portfolio.get("gross_exposure"))),
        ("目标净敞口 / Net Exposure", _percent(portfolio.get("net_exposure"))),
        ("杠杆上限 / Leverage Limit", _text(risk.get("leverage"))),
        (
            "手续费 / Fee",
            f"{_text(fee.get('model'))}；taker "
            f"{NA if fee.get('taker_bps') is None else _number(fee.get('taker_bps'), 2) + ' bps'}",
        ),
        (
            "滑点 / Slippage",
            f"{_text(slippage.get('model'))}；"
            f"{NA if slippage.get('bps') is None else _number(slippage.get('bps'), 2) + ' bps'}",
        ),
        ("资金费率 / Funding", funding_text),
        ("持仓估值 / Position Valuation", mark),
        ("账本结束时间 / Ledger End", _text(actual_end)),
    ]
    return f"""
<section class="card"><p class="eyebrow">EXECUTION</p>
<h2>信号、下单与持仓 / Signal, Orders & Positions</h2>
<p class="strategy-line">{html.escape(_portfolio_rule(config))}</p>
<div class="flow">
<div><b>1</b><span>仅用已收盘数据计算因子<br>Closed bars only</span></div>
<div><b>2</b><span>{"逐合约检测因子穿越<br>Detect per-symbol crossings" if selection_mode == "factor_crossover" else "在合格合约中截面排序<br>Rank eligible symbols"}</span></div>
<div><b>3</b><span>下一根开盘执行调仓<br>Fill at next bar open</span></div>
<div><b>4</b><span>标记估值并计入全部成本<br>Mark and charge costs</span></div>
</div>
<section class="subsection parameter-grid"><h3>完整执行参数 / Execution Parameters</h3>
{_table(rows)}</section>
<p class="notice">持仓会持续到后续调仓将目标权重改为零或反向。当前引擎在回测边界不会
额外生成强制平仓交易；期末持仓是最后估值时刻仍在账面的持仓。 /
Positions remain until a later rebalance changes the target. No synthetic
forced-close trade is added at the backtest boundary.</p></section>"""


def _v2_audit_html(config: Mapping[str, Any]) -> str:
    """Render direct Event semantics while keeping detailed limits collapsible."""

    backtest = _map(config.get("backtest"))
    if backtest.get("config_version") != "v2":
        return ""
    schedule = _map(backtest.get("schedule"))
    portfolio = _map(backtest.get("portfolio"))
    selection = _map(portfolio.get("selection"))
    sizing = _map(portfolio.get("sizing"))
    constraints = _map(portfolio.get("constraints"))
    risk = _map(backtest.get("risk"))
    capital = _map(backtest.get("capital"))
    long_rule = _map(selection.get("long"))
    short_rule = _map(selection.get("short"))
    descent = _map(selection.get("descent"))
    crossover = _map(selection.get("crossover"))
    holding = _map(portfolio.get("holding"))
    symbol_exits = _map(risk.get("symbol_exits"))
    enabled_risks_zh: list[str] = []
    enabled_risks_en: list[str] = []
    for key, label_zh, label_en in (
        ("stop_loss", "止损", "Stop Loss"),
        ("take_profit", "止盈", "Take Profit"),
        ("trailing_stop", "移动止损", "Trailing Stop"),
    ):
        rule = _map(symbol_exits.get(key))
        if rule.get("enabled"):
            detail_zh = f"{label_zh} {_percent(rule.get('distance'))}"
            detail_en = f"{label_en} {_percent(rule.get('distance'))}"
            if (
                key == "trailing_stop"
                and rule.get("activation_distance") is not None
            ):
                activation = _percent(rule.get("activation_distance"))
                detail_zh += f"（盈利 {activation} 后激活）"
                detail_en += f" (activated after a {activation} gain)"
            enabled_risks_zh.append(detail_zh)
            enabled_risks_en.append(detail_en)
    risk_fill = {
        "next_bar_open": "下一根 K 线开盘 / Next bar open",
        "same_bar_trigger": "触发 K 线内按保守触发价 / Same-bar conservative trigger",
    }.get(str(risk.get("fill_model")), _text(risk.get("fill_model")))
    if selection.get("mode") == "factor_crossover":
        natural = (
            f"每分钟更新{_rank_factor_label(config)}；上一分钟因子值不高于 "
            f"{_text(crossover.get('entry_threshold'))}、当前分钟升至其上方时开多，"
            f"上一分钟不低于 {_text(crossover.get('exit_threshold'))}、当前分钟降至其下方时平多。"
            "首次有效值不触发，缺口重置；各合约独立持仓，信号在下一分钟开盘执行。"
        )
        rank_rows = [
            ("选择模式 / Selection Mode", "逐合约因子穿越 / Per-symbol factor crossover"),
            ("开仓阈值 / Entry Threshold", _text(crossover.get("entry_threshold"))),
            ("平仓阈值 / Exit Threshold", _text(crossover.get("exit_threshold"))),
            ("开仓方向 / Entry Crossing", _text(crossover.get("entry_when"))),
            ("平仓方向 / Exit Crossing", _text(crossover.get("exit_when"))),
            ("初始状态 / Initial State", _text(crossover.get("initial_policy"))),
            ("缺口政策 / Gap Policy", _text(crossover.get("gap_policy"))),
        ]
    elif selection.get("mode") == "rank_descent":
        natural = (
            f"每分钟按{_rank_factor_label(config)}原始分数降序排名；合约先到 Rank ≥ "
            f"{_text(descent.get('start_rank_at_least'))}，随后 Rank 非上升并首次到达 "
            f"{_text(descent.get('entry_rank'))} 时做多。持平保留、上升重置。"
            f"仓位采用 {_text(sizing.get('mode'))}，全账户单持仓并先平后开；"
            f"风险退出采用 {risk_fill}。"
        )
        rank_rows = [
            ("序列起点 / Sequence Start", f"Rank ≥ {_text(descent.get('start_rank_at_least'))}"),
            ("触发 Rank / Entry Rank", _text(descent.get("entry_rank"))),
            ("持平处理 / Equal Rank", _text(descent.get("equal_policy"))),
            ("上升处理 / Rank Increase", _text(descent.get("increase_policy"))),
            ("发布 Rank / Published Rank", f"Top {_text(selection.get('audit_top_n'))}"),
        ]
    else:
        natural = (
            f"按 {selection.get('clock', NA)} 时钟引用 lag={selection.get('lag', 0)} "
            f"的 Rank；做多 Rank {_text(long_rule.get('ranks'))}，"
            f"做空 Rank {_text(short_rule.get('ranks'))}。"
            f"仓位采用 {_text(sizing.get('mode'))}；风险成交为 {risk_fill}。"
        )
        rank_rows = [
            ("历史 Rank 延迟 / Rank Lag", _text(selection.get("lag"))),
            ("多头 Rank / Long Ranks", _text(long_rule.get("ranks"))),
            ("空头 Rank / Short Ranks", _text(short_rule.get("ranks"))),
        ]
    selection_rows = (
        [("因子时钟 / Factor Clock", _text(selection.get("clock")))]
        if selection.get("mode") == "factor_crossover"
        else [
            ("Rank 排序 / Rank Order", "原始分数降序，最高分为 Rank 1 / Raw score DESC"),
            ("Rank 时钟 / Rank Clock", _text(selection.get("clock"))),
        ]
    )
    rows = [
        *selection_rows,
        *rank_rows,
        ("仓位模式 / Position Sizing", _text(sizing.get("mode"))),
        ("仓位比例 / Sizing Fraction", _text(sizing.get("fraction"))),
        ("固定保证金 / Fixed Margin", _text(sizing.get("margin_amount"))),
        (
            "滚仓初始保证金 / Rolling Initial Margin",
            _text(sizing.get("rolling_initial_margin")),
        ),
        (
            "滚仓重置保证金 / Rolling Reset Margin",
            _text(sizing.get("rolling_reset_margin")),
        ),
        (
            "滚仓保留区间 / Rolling Retention Range",
            f"[{_text(sizing.get('rolling_min_margin'))}, {_text(sizing.get('rolling_max_margin'))}]",
        ),
        ("持仓政策 / Holding Policy", _text(holding)),
        ("初始资金 / Initial Equity", _text(capital.get("initial_equity"))),
        ("保证金模型 / Margin Model", _text(capital.get("margin_model"))),
        *([
            ("维持保证金率 / Maintenance rate", _percent(capital["isolated"]["maintenance_margin_rate"])),
            ("强平附加费率 / Liquidation fee rate", _percent(capital["isolated"]["liquidation_fee_rate"])),
            ("强平监测 / Liquidation checks", "每根基础标记价格 K 线 / Every base mark bar"),
        ] if capital.get("isolated") else []),
        ("杠杆 / Leverage", _text(risk.get("leverage"))),
        (
            "风险规则 / Risk Rules",
            (
                f"{'；'.join(enabled_risks_zh)} / {'; '.join(enabled_risks_en)}"
                if enabled_risks_zh
                else "未启用 / Disabled"
            ),
        ),
        ("风险触发价格 / Risk Trigger Price", _text(risk.get("trigger_price"))),
        ("风险成交 / Risk Fill", risk_fill),
        ("跳空政策 / Gap Policy", _text(risk.get("gap_policy"))),
        ("盘中冲突 / Intrabar Conflict", _text(risk.get("intrabar_conflict"))),
        ("重新入场 / Re-entry", _text(risk.get("reentry_policy"))),
        ("敞口与资金约束 / Exposure & Capital Limits", _text(constraints)),
    ]
    return f"""
<section class="card"><p class="eyebrow">EVENT AUDIT</p>
<h2>Event 策略与风险执行 / Event Strategy &amp; Risk Execution</h2>
<p class="strategy-line">{html.escape(natural)}</p>
<div class="flow">
<div><b>F</b><span>因子频率 / Factor<br>{html.escape(_text(schedule.get("factor_interval")))}</span></div>
<div><b>R</b><span>{"交叉状态 / Crossing State" if selection.get("mode") == "factor_crossover" else "Rank 时钟 / Rank"}<br>{html.escape(_text(selection.get("clock")))}</span></div>
<div><b>B</b><span>调仓频率 / Rebalance<br>{html.escape(_text(schedule.get("rebalance_interval")))}</span></div>
<div><b>S</b><span>风险检查 / Risk<br>{html.escape(_text(risk.get("evaluation_interval")))}</span></div>
</div>
<p class="notice">同一成交时刻先执行风险退出，再执行 universe 强制退出，最后处理定时
策略；被高优先级抑制的请求保留为零成交指令。 /
Risk exits precede universe exits and scheduled strategy intents at the same fill time;
suppressed requests remain auditable as zero-delta instructions.</p>
<section class="subsection parameter-grid"><h3>选择、仓位、保证金与风险参数 /
Selection, Sizing, Margin & Risk Parameters</h3>{_table(rows)}</section>
</section>"""



METRICS = {
    "performance": (
        "表现指标 / Performance",
        [
            ("total_return", "总收益率 / Total Return", "percent"),
            ("ending_equity", "期末净值 / Ending Equity", "number"),
            ("max_drawdown", "最大回撤 / Maximum Drawdown", "percent"),
            ("annualized_return", "年化收益率 / Annualized Return", "percent"),
            ("annualized_volatility", "年化波动率 / Annualized Volatility", "percent"),
            ("sharpe_ratio", "夏普比率 / Sharpe Ratio", "number"),
            ("sortino_ratio", "索提诺比率 / Sortino Ratio", "number"),
            ("calmar_ratio", "卡玛比率 / Calmar Ratio", "number"),
            ("hit_rate", "正收益周期占比 / Positive-period Rate", "percent"),
            ("observations", "观测数量 / Observations", "integer"),
            ("start_time", "结果开始时间 / Result Start", "text"),
            ("end_time", "结果结束时间 / Result End", "text"),
        ],
    ),
    "risk": (
        "风险与敞口 / Risk & Exposure",
        [
            ("average_gross_exposure", "平均总敞口 / Average Gross Exposure", "percent"),
            ("maximum_gross_exposure", "最大总敞口 / Maximum Gross Exposure", "percent"),
            ("average_absolute_net_exposure", "平均绝对净敞口 / Average Absolute Net Exposure", "percent"),
            ("maximum_absolute_net_exposure", "最大绝对净敞口 / Maximum Absolute Net Exposure", "percent"),
            ("average_turnover", "平均换手率 / Average Turnover", "percent"),
            ("maximum_turnover", "最大换手率 / Maximum Turnover", "percent"),
            ("total_turnover", "累计换手 / Total Turnover", "number"),
        ],
    ),
    "attribution": (
        "收益归因 / Return Attribution",
        [
            ("gross_price_contribution", "价格收益贡献 / Gross Price Contribution", "percent"),
            ("fee_contribution", "手续费拖累 / Fee Contribution", "percent"),
            ("fee_cost_amount", "手续费实际扣除 / Actual Fee Deduction", "currency"),
            ("slippage_contribution", "滑点拖累 / Slippage Contribution", "percent"),
            (
                "slippage_cost_amount",
                "滑点实际扣除 / Actual Slippage Deduction",
                "currency",
            ),
            ("funding_contribution", "资金费率贡献 / Funding Contribution", "percent"),
            ("net_contribution", "净收益贡献 / Net Contribution", "percent"),
            ("net_profit_loss_amount", "总盈利/亏损 / Total Profit & Loss", "currency"),
            ("maximum_identity_error", "收益恒等式最大误差 / Maximum Identity Error", "scientific"),
        ],
    ),
}


def _metrics_html(metrics: Mapping[str, Any], *, currency: str) -> str:
    groups = []
    for group, (title, specifications) in METRICS.items():
        values = _map(metrics.get(group))
        rows = []
        for key, label, kind in specifications:
            value = values.get(key)
            if kind == "percent":
                display = _percent(value)
            elif kind == "number":
                display = _number(value)
            elif kind == "integer":
                display = NA if value is None else f"{int(value):,}"
            elif kind == "scientific":
                display = NA if value is None else f"{float(value):.3e}"
            elif kind == "currency":
                display = _currency(value, currency)
            else:
                display = _text(value)
            rows.append((label, display))
        groups.append(f"<div class='metric-group'><h3>{title}</h3>{_table(rows)}</div>")
    return "".join(groups)


def _report_metrics(
    metrics: Mapping[str, Any],
    config: Mapping[str, Any],
    trade_stats: Mapping[str, Any],
) -> dict[str, Any]:
    """Add display-only currency amounts derived from immutable artifacts."""

    enriched = {
        group: dict(_map(values)) for group, values in metrics.items()
    }
    performance = enriched.setdefault("performance", {})
    attribution = enriched.setdefault("attribution", {})
    initial = performance.get("initial_equity")
    ending = performance.get("ending_equity")
    attribution["net_profit_loss_amount"] = (
        None
        if initial is None or ending is None
        else float(ending) - float(initial)
    )

    total_notional = trade_stats.get("total_notional")
    execution = _map(_get(config, "backtest", "execution", default={}))
    for model, key in (("fee", "taker_bps"), ("slippage", "bps")):
        field = model + "_amount"
        attribution[model + "_cost_amount"] = (
            trade_stats[field] if field in trade_stats
            else _fill_cost(execution, model, key, total_notional)
        )
    return enriched


def _trade_data(root: Path) -> tuple[Mapping[str, Any], str]:
    path = root / "tables" / "trades.parquet"
    if not path.is_file():
        return {}, "<p class='empty'>未保存成交表 / Trades table was not saved.</p>"
    trades = pl.scan_parquet(path)
    amounts = [c for c in ("fee_amount", "slippage_amount") if c in trades.collect_schema()]
    stats = trades.select(
        *[pl.when(pl.col(c).is_not_null().all()).then(pl.col(c).sum()).otherwise(None).alias(c)
          for c in amounts],
        pl.len().alias("count"),
        (pl.col("side") == "BUY").sum().alias("buys"),
        (pl.col("side") == "SELL").sum().alias("sells"),
        pl.col("symbol").n_unique().alias("symbols"),
        pl.col("fill_time").min().alias("first_fill"),
        pl.col("fill_time").max().alias("last_fill"),
        pl.col("notional").abs().sum().alias("total_notional"),
    ).collect().row(0, named=True)
    recent = (
        trades.sort(["fill_time", "sequence"], descending=[True, True])
        .limit(10)
        .collect()
    )
    rows = []
    for row in recent.iter_rows(named=True):
        side = {"BUY": "买入 / BUY", "SELL": "卖出 / SELL"}.get(
            str(row["side"]), _text(row["side"])
        )
        rows.append(
            [
                _text(row["fill_time"]),
                _text(row["symbol"]),
                side,
                _percent(row["old_weight"]),
                _percent(row["filled_weight"]),
                _number(row["reference_price"]),
                _number(row["fill_price"]),
                _number(row["notional"]),
            ]
        )
    return stats, _data_table(
        [
            "成交时间 / Fill Time",
            "合约 / Symbol",
            "方向 / Side",
            "原权重 / Old Weight",
            "成交后权重 / Filled Weight",
            "参考价 / Reference",
            "成交价 / Fill",
            "标准化名义价值 / Normalized Notional",
        ],
        rows,
    )


def _position_data(root: Path) -> tuple[object, int, str]:
    path = root / "tables" / "positions.parquet"
    if not path.is_file():
        return None, 0, "<p class='empty'>未保存持仓表 / Positions table was not saved.</p>"
    positions = pl.scan_parquet(path)
    returns_path = root / "tables" / "returns.parquet"
    ledger = pl.scan_parquet(returns_path) if returns_path.is_file() else positions
    timestamp = ledger.select(pl.col("timestamp").max()).collect().item()
    if timestamp is None:
        return None, 0, "<p class='empty'>期末没有持仓 / No ending positions.</p>"
    ending = (
        positions.filter(pl.col("timestamp") == timestamp)
        .with_columns(pl.col("actual_weight").abs().alias("_absolute_weight"))
        .sort("_absolute_weight", descending=True)
        .collect()
    )
    if ending.is_empty():
        return timestamp, 0, "<p class='empty'>期末没有持仓 / No ending positions.</p>"
    rows = []
    for row in ending.iter_rows(named=True):
        rows.append(
            [
                _text(row["symbol"]),
                "多头 / LONG" if float(row["quantity"]) > 0 else "空头 / SHORT",
                _number(row["quantity"], 8),
                _percent(row["actual_weight"]),
                _number(row["mark_price"]),
                _number(row["signed_notional"]),
                _number(row["unrealized_pnl"], 6),
            ]
        )
    return timestamp, ending.height, _data_table(
        [
            "合约 / Symbol",
            "方向 / Position",
            "数量 / Quantity",
            "实际权重 / Actual Weight",
            "标记价格 / Mark Price",
            "标准化名义价值 / Normalized Notional",
            "未实现盈亏 / Unrealized PnL",
        ],
        rows,
    )


def _panel_stats(root: Path) -> Mapping[str, Any]:
    result: dict[str, Any] = {}
    path = root / "tables" / "universe.parquet"
    if path.is_file():
        result.update(
            pl.scan_parquet(path)
            .select(
                pl.col("symbol").n_unique().alias("symbols"),
                pl.col("symbol")
                .filter(pl.col("is_eligible"))
                .n_unique()
                .alias("eligible"),
            )
            .collect()
            .row(0, named=True)
        )
    path = root / "tables" / "factor_values.parquet"
    if path.is_file():
        result.update(
            pl.scan_parquet(path)
            .select(
                pl.len().alias("factor_rows"),
                pl.col("is_valid").sum().alias("valid_rows"),
            )
            .collect()
            .row(0, named=True)
        )
    if "symbols" not in result:
        path = root / "tables" / "rankings.parquet"
        if path.is_file():
            result.update(
                pl.scan_parquet(path)
                .select(
                    pl.col("sample_count").min().alias("ranked_min"),
                    pl.col("sample_count").max().alias("ranked_max"),
                )
                .collect()
                .row(0, named=True)
            )
    return result





def render_report_from_artifacts(
    run_directory: Path,
    *,
    output_path: Path | None = None,
    confirmation_outcome: dict | None = None,
) -> Path:
    """Read immutable run artifacts and write deterministic standalone HTML."""

    root = run_directory.resolve()
    try:
        metrics = _map(json.loads((root / "metrics.json").read_text("utf-8")))
        metadata = _map(
            json.loads((root / "run_metadata.json").read_text("utf-8"))
        )
        config = _map(
            json.loads((root / "resolved_config.json").read_text("utf-8"))
        )
        returns, source_return_rows = _bounded_returns(root)
        trade_stats, trade_table = _trade_data(root)
        report_metrics = _report_metrics(metrics, config, trade_stats)
        ending_time, position_count, position_table = _position_data(root)
        panel = _panel_stats(root)
        interactive_payload = _interactive_payload(
            root,
            returns,
            source_return_rows=source_return_rows,
            execution=_map(_get(config, "backtest", "execution", default={})),
        )
    except (OSError, json.JSONDecodeError, pl.exceptions.PolarsError) as exc:
        raise ReportError(f"cannot read report artifacts: {exc}") from exc
    run_id = str(metadata.get("run_id", ""))
    if not run_id:
        raise ReportError("run_metadata.json is missing run_id")
    if returns.is_empty():
        raise ReportError("returns artifact is empty")

    timestamps = returns["timestamp"].to_list()
    factor_name, definition = _factor_context(root, config, metadata)
    run = _map(_get(config, "backtest", "run", default={}))
    market = _map(_get(config, "data", "market", default={}))
    data_time = _map(_get(config, "data", "time", default={}))
    performance = _map(metrics.get("performance"))
    capital = _map(_get(config, "backtest", "capital", default={}))
    engine = _map(_get(config, "backtest", "engine", default={}))
    account_currency = str(capital.get("currency") or "USDT")
    warnings = []
    warning_path = root / "warnings.json"
    if warning_path.is_file():
        try:
            value = json.loads(warning_path.read_text("utf-8"))
            warnings = value if isinstance(value, list) else []
        except (OSError, json.JSONDecodeError) as exc:
            raise ReportError(f"cannot read report warnings: {exc}") from exc

    configured_range = f"[{_text(run.get('start'))}, {_text(run.get('end'))})"
    actual_range = f"{_text(timestamps[0])} → {_text(timestamps[-1])}"
    coverage = (
        _percent(float(panel["valid_rows"]) / float(panel["factor_rows"]))
        if panel.get("factor_rows")
        else NA
    )
    symbol_summary = (
        f"{_text(panel.get('eligible'))} eligible / "
        f"{_text(panel.get('symbols'))} total"
        if panel.get("symbols") is not None
        else (
            f"{_text(panel.get('ranked_min'))}–"
            f"{_text(panel.get('ranked_max'))} ranked per minute / "
            f"{_text(panel.get('ranked_max'))} maximum"
            if panel.get("ranked_max") is not None
            else f"{NA} eligible / {NA} total"
        )
    )
    overview = [
        ("运行名称 / Run Name", _text(run.get("name"))),
        ("正式运行 ID / Run ID", run_id),
        ("数据集 / Dataset", _text(metadata.get("dataset_id"))),
        ("数据版本 / Dataset Version", _text(metadata.get("dataset_version"))),
        (
            "市场 / Market",
            f"{_text(market.get('venue'))} / {_text(market.get('segment'))} / "
            f"{_text(market.get('contract_type'))}",
        ),
        (
            "计价与保证金 / Quote & Margin",
            f"{_text(market.get('quote_asset'))} / {_text(market.get('margin_asset'))}",
        ),
        ("配置回测区间 / Configured Range", configured_range),
        ("实际账本区间 / Actual Ledger Range", actual_range),
        ("区间语义 / Range Semantics", _text(data_time.get("range_semantics"))),
        ("时区 / Timezone", _text(data_time.get("timezone"))),
        ("执行模式 / Execution Mode", _text(metadata.get("execution_mode"))),
        (
            "来源矩阵研究 / Source Matrix Research",
            _text(engine.get("source_matrix_run_id")),
        ),
        (
            "逐时点等价审计 / Equivalence Audit",
            "required" if engine.get("equivalence_audit") else "not requested",
        ),
        (
            "合约数量 / Symbols",
            symbol_summary,
        ),
        ("有效因子覆盖 / Valid Factor Coverage", coverage),
    ]
    summary = [
        ("总收益率", "Total Return", _percent(performance.get("total_return"))),
        ("最大回撤", "Maximum Drawdown", _percent(performance.get("max_drawdown"))),
        ("夏普比率", "Sharpe Ratio", _number(performance.get("sharpe_ratio"))),
        ("成交笔数", "Trades", _text(trade_stats.get("count"))),
    ]
    cards = "".join(
        f"<div class='kpi'><span>{zh}<small>{en}</small></span>"
        f"<strong>{html.escape(value)}</strong></div>"
        for zh, en, value in summary
    )
    trade_summary = [
        ("成交总数 / Total Trades", _text(trade_stats.get("count"))),
        ("买入 / Buy Trades", _text(trade_stats.get("buys"))),
        ("卖出 / Sell Trades", _text(trade_stats.get("sells"))),
        ("交易合约数 / Traded Symbols", _text(trade_stats.get("symbols"))),
        ("第一笔成交 / First Fill", _text(trade_stats.get("first_fill"))),
        ("最后一笔成交 / Last Fill", _text(trade_stats.get("last_fill"))),
        ("期末持仓数 / Ending Positions", str(position_count)),
        ("期末估值时刻 / Ending Position Time", _text(ending_time)),
    ]
    warning_html = (
        "<ul>"
        + "".join(f"<li>{html.escape(_text(item))}</li>" for item in warnings)
        + "</ul>"
        if warnings
        else "<p class='empty'>无警告 / No warnings.</p>"
    )

    margin_html = ""
    diagnostics_path = root / "performance.json"
    if diagnostics_path.is_file():
        margin = json.loads(diagnostics_path.read_text(encoding="utf-8")).get("isolated_margin")
        if margin:
            margin_html = "<h3>逐仓强平 / Isolated Liquidations</h3>" + _table([
                ("强平次数 / Forced transfers", _text(margin["liquidations"])),
                ("强平附加费 / Additional fees (USDT)", _number(margin["liquidation_fees"])),
                ("穿仓豁免 / Bankruptcy offsets (USDT)", _number(margin["bankruptcy_offsets"])),
            ]) + ("<p>按标记价格模拟整仓接管，穿仓差额不扣其他仓位。附加费已计入手续费。"
                  " / Simulated full transfer at mark. Losses are capped per position. "
                  "Additional charges are included in fees.</p>")
    funding_html = ""
    funding_path = root / "funding.json"
    if funding_path.is_file():
        evidence = json.loads(funding_path.read_text(encoding="utf-8"))
        funding_html = "<h3>资金费证据 / Funding Evidence</h3>" + _table([
            ("已结算现金流 / Settled Cashflow", _number(evidence.get("settled_cashflow"))),
            ("已结算事件 / Settled Events", _text(evidence.get("settled_events"))),
            ("未确认义务 / Unconfirmed Obligations", _text(evidence.get("unconfirmed_events"))),
            ("独立清单的缺失事件 / Missing Obligated Events", _text(evidence.get("missing_obligations"))),
            ("已提供事件但费率未知 / Provided Events With Unknown Rate", _text(evidence.get("unknown_rates"))),
            ("源完整性 / Source Completeness", _text(evidence.get("source_completeness"))),
            ("费率缺失政策 / Missing Rate Policy", _text(evidence.get("rate_missing"))),
            ("计费缺价政策 / Missing Price Policy", _text(evidence.get("price_missing"))),
            ("曾持仓但未观察到资金费源事件 / Held Without Observed Source Events", _text(evidence.get("held_without_observed_source_events"))),
            ("计费估价事件 / Estimated-price Events", _text(evidence.get("estimated_price_events"))),
            ("处理顺序 / Ordering", _text(evidence.get("ordering"))),
            ("限制 / Limitations", _text(evidence.get("limitations"))),
        ]) + '<p><a href="funding.json">Funding summary / 资金费汇总</a> · <a href="tables/funding_events.parquet">Every exact event / 全部精确事件</a></p>'
    gap_html = ""
    gap_path = root / "missing_price.json"
    if gap_path.is_file():
        gap_summary = json.loads(gap_path.read_text(encoding="utf-8"))
        counts = gap_summary.get("counts", {})
        gap_rows = [
            ("政策 / Policy", _text(gap_summary.get("policy_version"))),
            ("影响分级 / Impact Classification", _text(gap_summary.get("classification"))),
            ("研究状态 / Research Status", _text(gap_summary.get("research_status"))),
            ("最大陈旧敞口 / Maximum Stale Exposure", _number(gap_summary.get("max_stale_exposure"))),
            ("最大陈旧敞口/净值 / Maximum Stale Exposure/Equity", _percent(gap_summary.get("max_stale_equity_fraction"))),
            ("最长不可观察秒 / Maximum Unobservable Seconds", _text(gap_summary.get("max_unobservable_seconds"))),
            ("最长退出延迟秒 / Maximum Exit Delay Seconds", _text(gap_summary.get("max_exit_delay_seconds"))),
            ("受影响持仓时点比例 / Affected Position Observation Fraction", _percent(gap_summary.get("affected_position_observation_fraction"))),
            ("待退出 / Pending Exits", _text(gap_summary.get("pending_exits"))),
        ]
        for key, label in (
            ("skipped_instruction", "跳过指令 / Skipped Instructions"),
            ("delayed_exit", "延迟退出 / Delayed Exits"),
            ("protection_exit", "保护退出 / Protective Exits"),
            ("exit_escalation", "退出升级 / Escalated Exits"),
            ("valuation_fallback", "估值替代 / Valuation Fallbacks"),
            ("risk_unobservable", "不可观察风险时点 / Unobservable Risk Observations"),
            ("unconfirmed_funding", "未确认资金费 / Unconfirmed Funding"),
            ("terminal_open_position", "缺价期末持仓 / Terminal Gap Holdings"),
        ):
            gap_rows.append((label, _text(counts.get(key, 0))))
        gap_html = (
            "<h3>缺价影响 / Missing Price Impact</h3>" + _table(gap_rows)
            + "<p>估值替代不代表真实成交；陈旧平线不代表无风险。 / "
            "Valuation fallback is not a real fill; a stale flat curve does not imply absence of risk.</p>"
        )
    allocation_nav = allocation_html = allocation_css = allocation_class = ""
    recipe = config.get("strategy") or {}
    if isinstance(recipe, dict) and recipe.get("allocation", {}).get("optimizer") is not None:
        from bfbt.strategy_research.allocation_reports import allocation_views
        allocation_root = (output_path or root / "report.html").resolve().parent / "allocation"
        if not (allocation_root / "summary.json").exists():
            allocation_views(root / "tables/strategy_events.parquet", allocation_root)
        allocation_nav = '<button type="button" data-report-target="allocation" aria-selected="false">仓位分配与风险 / Allocation and risk</button>'
        allocation_class = ' class="risk-allocation-report"'
        allocation_css = '.risk-allocation-report .report-tabs{min-width:0;max-width:100%;overflow-x:auto}.risk-allocation-report .report-tabs button{flex:0 0 auto}'
        allocation_html = '<section class="report-view" data-report-view="allocation"><!-- ALLOCATION_INLINE --></section>'
    confirmation_context=config.get('confirmation')
    if confirmation_outcome is None and confirmation_context:
        from bfbt.strategy_research.allocation_reports import confirmation_result
        allocation_stats=json.loads((allocation_root/'summary.json').read_text()) if allocation_nav else {}
        confirmation_outcome=confirmation_result(confirmation_context,metrics['performance'],allocation_stats,run_id)
    confirmation_marker='<!-- CONFIRMATION_INLINE -->' if confirmation_outcome is not None else ''
    document = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>bfbt 回测报告 / Backtest Report {html.escape(run_id)}</title>
<style>
{WORKBENCH_CSS}{allocation_css}</style></head><body{allocation_class}><main>
<header class="report-header"><div><p class="eyebrow">BFBT · {REPORT_VERSION}</p>
<h1>回测报告 / Backtest Report</h1>
<p class="subtitle">运行编号 / Run ID <span class="run-id">{html.escape(run_id)}</span></p></div>
<div class="header-context"><div>配置区间 / Range<span>{html.escape(configured_range)}</span></div>
<div>数据集 / Dataset<span>{html.escape(_text(metadata.get('dataset_id')))}</span></div></div></header>
<nav class="report-nav" aria-label="报告页面 / Report pages">
<div class="report-tabs"><button type="button" class="active" data-report-target="analysis" aria-selected="true">走势与交易 / Analysis</button>
<button type="button" data-report-target="strategy" aria-selected="false">策略说明 / Strategy</button>
<button type="button" data-report-target="details" aria-selected="false">完整记录 / Details</button>{allocation_nav}</div>
<div class="nav-kpis">{cards}</div>
</nav>
<section class="report-view active" data-report-view="analysis">
{confirmation_marker}{_interactive_html(interactive_payload)}
</section>
{allocation_html}
<section class="report-view" data-report-view="strategy">
<div class="local-workspace">
<nav class="local-nav" aria-label="策略说明分类 / Strategy sections">
<button type="button" class="active" data-local-target="factor" aria-selected="true">因子定义 / Factor</button>
<button type="button" data-local-target="execution" aria-selected="false">执行规则 / Execution</button>
<button type="button" data-local-target="risk" aria-selected="false">仓位与风险 / Position & Risk</button>
</nav>
<div class="local-panel active" data-local-panel="factor">{_factor_html(factor_name, definition)}</div>
<div class="local-panel" data-local-panel="execution">{_execution_html(config, timestamps[-1])}{_strategy_recipe_html(config)}</div>
<div class="local-panel" data-local-panel="risk">{_v2_audit_html(config)}</div>
</div></section>
<section class="report-view" data-report-view="details">
<div class="local-workspace">
<nav class="local-nav" aria-label="完整记录分类 / Detail sections">
<button type="button" class="active" data-local-target="overview" aria-selected="true">运行概览 / Overview</button>
<button type="button" data-local-target="metrics" aria-selected="false">表现指标 / Metrics</button>
<button type="button" data-local-target="trades" aria-selected="false">成交记录 / Trades</button>
<button type="button" data-local-target="positions" aria-selected="false">期末持仓 / Positions</button>
<button type="button" data-local-target="warnings" aria-selected="false">运行警告 / Warnings</button>
</nav>
<section class="local-panel active card overview-grid" data-local-panel="overview">
<p class="eyebrow">OVERVIEW</p><h2>数据与运行概览 / Data & Run Overview</h2>{_table(overview)}</section>
<section class="local-panel card" data-local-panel="metrics">
<p class="eyebrow">METRICS</p><h2>全部表现指标 / All Performance Metrics</h2>
<div class="metric-groups">{_metrics_html(report_metrics, currency=account_currency)}</div></section>
<section class="local-panel card" data-local-panel="trades">
<p class="eyebrow">TRADES</p><h2>成交详情 / Trade Details</h2>{_table(trade_summary)}
<h3 class="content-divider">最近十笔成交 / Latest 10 Trades</h3>{trade_table}</section>
<section class="local-panel card" data-local-panel="positions">
<p class="eyebrow">POSITIONS</p><h2>期末持仓 / Ending Positions</h2>
<p class="muted">最后估值时刻仍在账面的持仓；没有额外执行强制平仓。 /
Positions remaining at the final valuation timestamp; no forced close is implied.</p>
{position_table}</section>
<section class="local-panel card" data-local-panel="warnings">
<p class="eyebrow">WARNINGS</p><h2>运行警告 / Run Warnings</h2>{warning_html}{margin_html}{gap_html}{funding_html}</section>
</div></section>
<footer>由不可变运行产物确定性生成。收益不构成投资建议。 /
Deterministically generated from immutable run artifacts. Not investment advice.</footer>
{WORKBENCH_TABS}</main></body></html>
"""
    destination = (output_path or root / "report.html").resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    write_html_variants(destination, document)
    if allocation_nav or confirmation_outcome is not None:
        import shutil
        from bfbt.reports.locales import variant_path
        from bfbt.strategy_research.allocation_reports import embed_fragment, confirmation_html
        for locale in ('en','zh-CN'):
            variant=variant_path(destination,locale)
            if confirmation_outcome is not None:
                variant.write_text(variant.read_text().replace('<!-- CONFIRMATION_INLINE -->',confirmation_html(confirmation_outcome,locale)))
            if allocation_nav:
                embed_fragment(variant,allocation_root/f'view.{locale}.fragment')
        if destination not in {variant_path(destination,'en'),variant_path(destination,'zh-CN')}:
            shutil.copyfile(variant_path(destination,'en'),destination)
    return destination


def _strategy_recipe_html(config):
    strategy = config.get("strategy")
    if not isinstance(strategy, dict): return ""
    value = html.escape(json.dumps(strategy,ensure_ascii=False,sort_keys=True,indent=2))
    return ('<section class="panel"><h2>策略规则 / Strategy recipe</h2>'
            '<p>规则依据可用信号及实际账户状态产生请求；成交、费用和风险仲裁由 Event 执行。 / '
            'Rules request actions from causal signals and actual account state; native Event owns fills, costs and risk arbitration.</p>'
            '<a href="tables/strategy_events.parquet">完整规则审计 / Complete rule audit</a>'
            '<pre style="white-space:pre-wrap">'+value+'</pre></section>')
