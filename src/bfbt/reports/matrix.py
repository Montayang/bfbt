"""Readable reports for immutable Fast Matrix research runs."""

from __future__ import annotations

from collections.abc import Mapping

import polars as pl

from bfbt.engine.fast_matrix.result import MatrixResult
from bfbt.engine.fast_matrix.target_schedule import TargetSchedule


from bfbt.reports.matrix_workbench import VERSION as MATRIX_REPORT_VERSION


def _nested(source: Mapping[str, object], *path: str, default: object = "—") -> object:
    value: object = source
    for key in path:
        if not isinstance(value, Mapping) or key not in value:
            return default
        value = value[key]
    return value


def matrix_report_metrics(
    result: MatrixResult,
    schedule: TargetSchedule,
    resolved_config: Mapping[str, object],
) -> dict[str, object]:
    """Derive compact, reproducible performance and execution metrics."""
    from bfbt.engine.fast_matrix.partitioned import PartitionedTable
    if isinstance(result.returns,PartitionedTable):
        from bfbt.reports.matrix_storage import metrics_for_disk
        return metrics_for_disk(result,schedule,resolved_config)
    returns = result.returns
    rebalances = result.rebalance_summary
    initial_equity = float(_nested(resolved_config, "capital", "initial_equity", default=0.0))
    total_return = (
        float(returns.select((pl.col("net_return") + 1.0).product()).item()) - 1.0
        if returns.height
        else 0.0
    )
    gross_price_return = (
        float(returns.select((pl.col("gross_price_return") + 1.0).product()).item()) - 1.0
        if returns.height
        else 0.0
    )
    fee_amount = float(rebalances["fee_amount"].sum()) if rebalances.height else 0.0
    slippage_amount = (
        float(rebalances["slippage_amount"].sum()) if rebalances.height else 0.0
    )
    if returns.height:
        previous_equity = returns.select(
            (pl.col("equity") / (pl.col("net_return") + 1.0)).alias("previous_equity")
        )
        funding_amount = float(
            returns.with_columns(previous_equity["previous_equity"])
            .select((pl.col("funding_return") * pl.col("previous_equity")).sum())
            .item()
        )
        start = returns["timestamp"].min()
        end = returns["timestamp"].max()
        max_drawdown = float(returns["drawdown"].min())
        cumulative_turnover = float(returns["turnover"].sum())
        average_turnover = float(returns["turnover"].mean())
        average_gross = float(returns["gross_exposure"].mean())
        maximum_gross = float(returns["gross_exposure"].max())
        average_net = float(returns["net_exposure"].mean())
    else:
        funding_amount = max_drawdown = cumulative_turnover = average_turnover = 0.0
        average_gross = maximum_gross = average_net = 0.0
        start = end = None
    schedule_frame = schedule.frame
    rebalance_count = len(schedule.rebalance_times)
    side_counts = schedule_frame.select(
        (pl.col("target_weight") > 0).sum().alias("long_rows"),
        (pl.col("target_weight") < 0).sum().alias("short_rows"),
        pl.col("symbol").n_unique().alias("symbols"),
    ).row(0, named=True)
    return {
        **({"missing_price":dict(result.missing_price_summary)} if result.missing_price_summary is not None else {}),
        "report_version": MATRIX_REPORT_VERSION,
        "run_id": result.run_id,
        "start": start,
        "end": end,
        "initial_equity": initial_equity,
        "terminal_equity": result.checkpoint.previous_equity,
        "total_return": total_return,
        "gross_price_return": gross_price_return,
        "max_drawdown": max_drawdown,
        "fee_amount": fee_amount,
        "slippage_amount": slippage_amount,
        "funding_amount": funding_amount,
        "cumulative_turnover": cumulative_turnover,
        "average_turnover": average_turnover,
        "average_gross_exposure": average_gross,
        "maximum_gross_exposure": maximum_gross,
        "average_net_exposure": average_net,
        "rows": returns.height,
        "valuation_rows": returns.height,
        "rebalance_count": rebalance_count,
        "adjustment_rows": rebalances.height,
        "target_rows": schedule_frame.height,
        "symbols": int(side_counts["symbols"]) if schedule_frame.height else 0,
        "average_long_count": int(side_counts["long_rows"]) / rebalance_count if rebalance_count else 0.0,
        "average_short_count": int(side_counts["short_rows"]) / rebalance_count if rebalance_count else 0.0,
    }



def render_matrix_research_report(
    result: MatrixResult, schedule: TargetSchedule, *, resolved_config: Mapping[str, object],
    market_identity: str, research_context: Mapping[str, object] | None = None,
    report_root=None, charge=lambda path: None,
) -> tuple[dict[str, object], str]:
    """Use the common interactive workspace; large outputs require paged publication."""
    from bfbt.reports.matrix_workbench import build_matrix_report
    metrics = matrix_report_metrics(result, schedule, resolved_config)
    return build_matrix_report(
        returns=result.returns, rebalances=result.rebalance_summary, metrics=metrics,
        config=resolved_config, context=research_context,
        identities={"market_identity": market_identity, "target_schedule_id": schedule.schedule_id,
                    "target_parent_sha256": schedule.parent_manifest_sha256},
        summary=result.missing_price_summary, gap_audit=result.gap_audit,
        checkpoint=result.checkpoint, root=report_root, charge=charge, warnings=result.warnings,
    )
