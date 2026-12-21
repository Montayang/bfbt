"""Bounded Matrix adapters for the shared Event report workspace.

Only saved economic rows are displayed. No account replay or market read occurs here.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import json
import math
from pathlib import Path
from typing import Callable, Mapping
import html

import polars as pl
import pyarrow.parquet as pq

from bfbt.reports.locales import write_html_variants
from bfbt.reports.workbench import WORKBENCH_CSS, WORKBENCH_TABS, interactive_html
from bfbt.reports.matrix_layout import MATRIX_LAYOUT_CSS, navigation_links

VERSION = "matrix-report/v5-compact-workbench"
PAGE_ROWS = 200
PAGE_BYTES = 128 * 1024
CURVE_POINTS = 600
SUMMARY_FIELDS = (
    "technical_status", "research_status", "skipped_additions", "skipped_notional",
    "delayed_reductions", "executed_delayed_reductions", "unconfirmed_funding_events",
    "unconfirmed_funding_notional", "funding_completeness", "all_positions_really_closed",
    "max_stale_seconds", "max_affected_equity_fraction", "affected_holding_fraction",
)
SUMMARY_LABELS = (
    "技术状态 / Technical Status", "研究资格 / Research Qualification",
    "跳过新增次数 / Skipped Additions", "跳过新增金额 / Skipped Notional",
    "延迟减仓次数 / Delayed Reductions", "恢复减仓次数 / Executed Delayed Reductions",
    "未确认资金费事件 / Unconfirmed Funding Events", "未确认费用对应敞口 / Unconfirmed Funding Notional",
    "资金费完整性 / Funding Completeness", "真实完全平仓 / All Positions Really Closed",
    "最大陈旧秒数 / Maximum Staleness", "最大受影响敞口占权益 / Maximum Affected Exposure",
    "受影响持仓观测比例 / Affected Holding Fraction",
)

LANGUAGE_LINKS = """
<script>(function () {
  var lang = document.documentElement.lang;
  function localized(href) {
    return href.replace(/(?:\\.en|\\.zh-CN)?\\.html(?=#|$)/, "." + lang + ".html");
  }
  document.querySelectorAll("a[href]").forEach(function (link) {
    var href = link.getAttribute("href");
    if (href && !/^[a-z]+:|^\\/\\//i.test(href)) { link.setAttribute("href", localized(href)); }
  });
}());</script>
"""


def renderer_identity():
    """Changing shared presentation must create a new derived-view identity."""
    from bfbt.data.hashing import sha256_file
    directory = Path(__file__).parent
    return {"version": VERSION, "sources": {
        name: sha256_file(directory / name) for name in
        ("matrix_workbench.py", "matrix_interaction.py", "matrix_layout.py", "workbench.py", "locales.py")
    }}


@dataclass(frozen=True)
class ParquetRows:
    """Read historical single-file tables without collecting their complete history."""

    path: Path

    @property
    def height(self):
        with pq.ParquetFile(self.path) as source:
            return source.metadata.num_rows

    def iter_rows(self):
        with pq.ParquetFile(self.path) as source:
            for batch in source.iter_batches(batch_size=256):
                yield from batch.to_pylist()


def rows(table):
    if table is None:
        return iter(())
    return table.iter_rows(named=True) if isinstance(table, pl.DataFrame) else table.iter_rows()


def plain(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [plain(v) for v in value]
    return value


def json_text(value):
    return json.dumps(plain(value), ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def escaped(value):
    return html.escape(str(value), quote=True)


def display(value):
    if value is None or isinstance(value, float) and not math.isfinite(value):
        return "N/A"
    if isinstance(value, (dict, list, tuple)):
        return escaped(json_text(value))
    return escaped(plain(value))


def definition(values):
    return '<table class="definition"><tbody>' + "".join(
        f"<tr><th>{escaped(k)}</th><td><code>{display(v)}</code></td></tr>" for k, v in values
    ) + "</tbody></table>"


def _pages(source, *, max_record_bytes=PAGE_BYTES):
    page, size = [], 0
    for row in source:
        row = plain(row)
        encoded_size = len(json_text(row).encode())
        if encoded_size > max_record_bytes:
            raise ValueError("Matrix report record exceeds the bounded page byte budget")
        if page and (len(page) >= PAGE_ROWS or size + encoded_size > PAGE_BYTES):
            yield page
            page, size = [], 0
        page.append(row)
        size += encoded_size
    if page:
        yield page


def _curve(table):
    """One scan; keep first, last and true worst drawdown, with bounded samples."""
    stride = max(1, math.ceil(table.height / CURVE_POINTS))
    sample, last, worst = [], None, None
    previous = None
    for index, row in enumerate(rows(table)):
        point = plain(row)
        if point.get("equity") is None:
            raise ValueError("Matrix curve has an unavailable equity value")
        if previous is not None and point["timestamp"] <= previous:
            raise ValueError("Matrix returns must have strictly increasing UTC timestamps")
        previous = point["timestamp"]
        if index % stride == 0:
            sample.append(point)
        last = point
        if worst is None or (point.get("drawdown") is not None and
                             point["drawdown"] < (worst.get("drawdown") or 0)):
            worst = point
    if last is not None:
        sample.extend([last, worst])
    return {point["timestamp"]: point for point in sample}


def _record_pages(rebalances, returns):
    """Sparse merge join, never all fills x all curve points, never full collection."""
    return_rows = iter(rows(returns))
    current = next(return_rows, None)
    previous_fill = None
    for page in _pages(rows(rebalances)):
        mapped = {}
        for record in page:
            fill = record["fill_time"]
            if previous_fill is not None and fill < previous_fill:
                raise ValueError("Matrix fill ledger must be chronological")
            previous_fill = fill
            while current is not None and plain(current["timestamp"]) < fill:
                following = next(return_rows, None)
                if following is None:
                    break
                current = following
            if current is not None:
                point = plain(current)
                entry = mapped.setdefault(point["timestamp"], {"point": point, "trades": []})
                entry["trades"].append(record)
        yield page, mapped


def _payload(curve, mapped, links=None):
    points = dict(curve)
    points.update({key: value["point"] for key, value in mapped.items()})
    snapshots = {}
    for timestamp in sorted(points):
        trades = mapped.get(timestamp, {}).get("trades", [])
        times = [row["fill_time"] for row in trades]
        snapshots[timestamp] = {
            "trades": trades,
            "fill_time_range": " → ".join((min(times), max(times))) if times else None,
        }
    return json_text({
        "profile": "matrix",
        "points": [{**points[key], "snapshot": key, "trade_event": bool(snapshots[key]["trades"])}
                   for key in sorted(points)],
        "snapshots": snapshots,
        "page_links": links or {},
        "limits": {"curve_points": CURVE_POINTS + 2, "records_per_page": PAGE_ROWS,
                   "record_bytes_per_page": PAGE_BYTES, "curve_is_sampled": True},
    }).replace("<", "\\u003c")


def _raw_table(page):
    if not page:
        return '<p class="empty">无记录 / No records.</p>'
    keys = list(page[0])
    return '<div class="snapshot-table-host"><table class="data-table"><thead><tr>' + "".join(
        f"<th>{escaped(k)}</th>" for k in keys
    ) + "</tr></thead><tbody>" + "".join(
        "<tr>" + "".join(f'<td data-label="{escaped(k)}"><code>{display(row.get(k))}</code></td>' for k in keys)
        + "</tr>" for row in page
    ) + "</tbody></table></div>"


def _raw_pages(table, root, name, title, charge):
    """Complete physical records including all interval/context fields, no expansion."""
    directory = root / name
    directory.mkdir()
    # A large physical interval is one indivisible record. Keep it complete, with
    # a separate finite single-record gate rather than silently dropping context.
    source = iter(_pages(rows(table), max_record_bytes=32 * 1024**2))
    current = next(source, None)
    index = 0
    with (directory / "pages.jsonl").open("w", encoding="utf-8") as ranges:
        while current is not None:
            following = next(source, None)
            index += 1
            navigation = f'<a href="../report.html#details">报告 / Report</a>'
            if index > 1:
                navigation += f' · <a href="page-{index-1:06d}.html">上一页 / Previous</a>'
            if following is not None:
                navigation += f' · <a href="page-{index+1:06d}.html">下一页 / Next</a>'
            document = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<style>{WORKBENCH_CSS}</style></head><body><main><h1>{title}</h1><nav>{navigation}</nav>
<p>当前页 / Page {index} · {len(current)} records</p>{_raw_table(current)}
<nav>{navigation}</nav>{LANGUAGE_LINKS}</main></body></html>'''
            base = directory / f"page-{index:06d}.html"
            variants = write_html_variants(base, document)
            for path in {base, *variants.values()}:
                charge(path)
            ranges.write(json_text({"page": index, "physical_records": len(current),
                                   "first": current[0].get("timestamp", current[0].get("fill_time")),
                                   "last": current[-1].get("timestamp", current[-1].get("fill_time"))}) + "\n")
            current = following
    charge(directory / "pages.jsonl")
    return index


def _shell(payload, metrics, config, context, identities, *, navigation="", links="", ledger="",
           summary=None, terminal="", record_count=0, audit=""):
    cards = []
    for label, key, percent in (
        ("总收益 / Total Return", "total_return", True),
        ("最大回撤 / Max Drawdown", "max_drawdown", True),
        ("期末权益 / Terminal Equity", "terminal_equity", False),
        ("累计换手 / Turnover", "cumulative_turnover", False),
    ):
        value = metrics.get(key)
        text = "不可用 / N/A" if value is None or not math.isfinite(value) else f"{value * 100:.3f}%" if percent else f"{value:,.3f}"
        cards.append(f'<div class="kpi" title="{escaped(text)}"><span>{label}</span><strong>{text}</strong></div>')
    all_links = navigation_links(links)
    primary_link = navigation_links(links, first_only=True)
    pagination = navigation_links(navigation)
    factor = definition([(key, context.get(key)) for key in (
        "factor_code", "factor_name", "factor_description", "factor_parameters", "factor_direction", "study_id"
    )])
    execution = definition([(key, config.get(key)) for key in ("schedule", "portfolio", "execution", "valuation")])
    execution += definition([("成交模型 / Fill Model", config.get("risk", {}).get("fill_model")),
                             ("杠杆 / Leverage", config.get("risk", {}).get("leverage"))])
    qualification = definition([(label, summary[key]) for key, label in zip(SUMMARY_FIELDS, SUMMARY_LABELS)
                                if key in (summary or {})])
    if summary and "recorded_warnings" in summary:
        qualification += definition([("源记录警告 / Recorded Warnings", summary["recorded_warnings"])])
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Fast Matrix · {escaped(context.get("factor_code", metrics["run_id"]))}</title>
<style>{WORKBENCH_CSS}{MATRIX_LAYOUT_CSS}
</style></head><body class="matrix-report"><main>
<header class="report-header"><div><p class="eyebrow">BFBT · FAST MATRIX</p>
<h1>Fast Matrix 预测研究 / Prediction Research</h1>
<p class="subtitle">Run ID <span class="run-id">{escaped(metrics["run_id"])}</span></p></div>
<div class="header-context"><div>账本区间 / Ledger Range<span>{display(metrics.get("start"))}</span>
<span>{display(metrics.get("end"))}</span></div><div>标的数量 / Symbols<span>{display(metrics.get("symbols"))}</span></div></div></header>
<p class="matrix-notice matrix-warning">研究结果 · 未获 Event 正式确认 / Research only · Event confirmation pending</p>
<nav class="report-nav"><div class="report-tabs">
<button type="button" class="active" data-report-target="analysis" aria-selected="true">走势与交易 / Analysis</button>
<button type="button" data-report-target="strategy" aria-selected="false">策略说明 / Strategy</button>
<button type="button" data-report-target="details" aria-selected="false">完整记录 / Details</button></div>
<div class="nav-kpis">{"".join(cards)}</div></nav>
<section class="report-view active" data-report-view="analysis">
<div class="matrix-view-context"><div><p>曲线仅抽样显示，完整调仓与审计可在完整记录中查看。
/ Curve display is sampled; complete rebalances and audit remain in Details.</p>
<p><span>抽样曲线 · 当前页调仓 / Sampled curve · Page rebalances</span>: {record_count}</p></div>
<nav class="matrix-links">{primary_link}</nav></div>
<nav class="matrix-pagination">{pagination}</nav>
{interactive_html(payload, profile="matrix")}
<nav class="matrix-pagination">{pagination}</nav></section>
<section class="report-view" data-report-view="strategy"><div class="local-workspace">
<nav class="local-nav">
<button class="active" data-local-target="factor">因子定义 / Factor</button>
<button data-local-target="execution">执行规则 / Execution</button>
<button data-local-target="sizing">仓位分配 / Allocation</button></nav>
<section class="local-panel active card" data-local-panel="factor">{factor}</section>
<section class="local-panel card" data-local-panel="execution">{execution}</section>
<section class="local-panel card" data-local-panel="sizing">{definition([("portfolio", config.get("portfolio"))])}
<p>Matrix 只显示冻结的目标权重与真实调仓。止盈止损、风险仲裁和状态化规则使用 Event。
/ Matrix displays frozen target weights and recorded rebalances. Stateful risk exits and arbitration use Event.</p></section>
</div></section>
<section class="report-view" data-report-view="details"><div class="local-workspace">
<nav class="local-nav"><button class="active" data-local-target="overview">运行概览 / Overview</button>
<button data-local-target="metrics">表现指标 / Metrics</button><button data-local-target="trades">调仓记录 / Rebalances</button>
<button data-local-target="positions">期末持仓 / Ending Positions</button>
<button data-local-target="warnings">运行警告 / Warnings</button></nav>
<section class="local-panel active card" data-local-panel="overview">{definition(list(identities.items()))}
<div class="matrix-evidence"><h3>资料与审计入口 / Evidence & Audit</h3><nav class="matrix-links">{all_links}</nav></div></section>
<section class="local-panel card" data-local-panel="metrics">{definition([(k, v) for k, v in metrics.items() if not isinstance(v, (dict, list))])}</section>
<section class="local-panel card" data-local-panel="trades"><nav class="matrix-pagination">{pagination}</nav>
<nav class="matrix-links">{all_links}</nav>
<div class="matrix-records">{ledger}</div></section>
<section class="local-panel card" data-local-panel="positions"><h3>期末未平仓 / Terminal Open Positions</h3>{terminal}</section>
<section class="local-panel card" data-local-panel="warnings">
<p class="matrix-notice">这是研究结果，尚未经过 Event 引擎的正式回测确认。</p>{qualification}
<p>没有独立完整性证据时不能把未知资金费当成零。技术成功不等于研究结论可靠。
/ Unknown funding is not zero; technical completion alone does not establish research qualification.</p>
<p>估值不允许真实成交，受影响敞口不是损失上界，陈旧曲线不代表没有风险。
/ Valuation does not permit a fill; affected notional is not a loss bound and stale curves are not risk-free.</p>{audit}</section>
</div></section><footer>由不可变运行产物确定性生成。收益不构成投资建议。</footer>
{WORKBENCH_TABS}{LANGUAGE_LINKS}</main></body></html>'''


def build_matrix_report(*, returns, rebalances, metrics, config, context=None, identities=None,
                        summary=None, gap_audit=None, checkpoint=None, root: Path | None = None,
                        charge: Callable = lambda path: None, warnings=None):
    """Return the overview and optionally publish bounded complete record sidecars."""
    metrics = {**metrics, "report_version": VERSION}
    context, identities = dict(context or {}), dict(identities or {})
    identities.setdefault("run_id", metrics["run_id"])
    summary = dict(summary or {})
    if warnings is not None:
        summary["recorded_warnings"] = warnings
    curve = _curve(returns)
    if not curve:
        raise ValueError("cannot render an empty Matrix returns table")
    page_source = iter(_record_pages(rebalances, returns))
    first = next(page_source, ([], {}))
    links = ""
    audit_html = ""
    if root is None:
        if next(page_source, None) is not None:
            raise ValueError("large Matrix reports require standard publication with a report_root")
        if gap_audit is not None:
            audit_source = iter(_pages(rows(gap_audit)))
            first_audit = next(audit_source, [])
            if next(audit_source, None) is not None:
                raise ValueError("large Matrix audit requires standard publication with a report_root")
            audit_html = '<h3>完整缺价审计 / Complete Gap Audit</h3>' + _raw_table(first_audit)
    else:
        root = Path(root)
        directory = root / "rebalance-pages"
        directory.mkdir()
        current, index = first, 0
        with (directory / "pages.jsonl").open("w", encoding="utf-8") as index_file:
            while current is not None:
                following = next(page_source, None)
                index += 1
                records, mapped = current
                previous_link = f"page-{index-1:06d}.html" if index > 1 else "../report.html"
                next_link = f"page-{index+1:06d}.html" if following is not None else None
                navigation = f'<a href="../report.html">报告 / Report</a> · <a href="{previous_link}">上一页 / Previous</a>'
                if next_link:
                    navigation += f' · <a href="{next_link}">下一页 / Next</a>'
                page = _shell(_payload(curve, mapped, {"previous": previous_link if index > 1 else None, "next": next_link}),
                              metrics, config, context, identities, navigation=navigation,
                              ledger=_raw_table(records), summary=summary,
                              terminal="请返回主报告查看 / See the main report.", record_count=len(records))
                base = directory / f"page-{index:06d}.html"
                variants = write_html_variants(base, page)
                for path in {base, *variants.values()}:
                    charge(path)
                index_file.write(json_text({"page": index, "rows": len(records),
                                            "first_fill_time": records[0]["fill_time"] if records else None,
                                            "last_fill_time": records[-1]["fill_time"] if records else None}) + "\n")
                current = following
        charge(directory / "pages.jsonl")
        links += '<a href="rebalance-pages/page-000001.html">完整调仓与持仓变化 / Complete Rebalance Ledger</a>'
        links += ' · <a href="resolved_config.json">冻结配置 / Frozen Configuration</a>'
        links += ' · <a href="manifest.json">身份清单 / Identity Manifest</a>'
        if gap_audit is not None:
            pages = _raw_pages(gap_audit, root, "audit-pages", "完整审计区间与事件 / Complete Audit", charge)
            if pages:
                links += ' · <a href="audit-pages/page-000001.html">完整缺价与资金费审计 / Complete Gap & Funding Audit</a>'
    terminal_rows = []
    if checkpoint is not None:
        raw = checkpoint if isinstance(checkpoint, dict) else checkpoint.__dict__
        def positions():
            for symbol, quantity, entry in zip(raw.get("symbols", ()), raw.get("quantities", ()),
                                               raw.get("average_entry_prices", ())):
                if quantity:
                    yield {"symbol": symbol, "quantity": quantity, "average_entry_price": entry}
        source = iter(_pages(positions()))
        terminal_rows = next(source, [])
        if root is not None:
            class PositionRows:
                def iter_rows(self):
                    return positions()
            if terminal_rows:
                _raw_pages(PositionRows(), root, "position-pages", "期末持仓 / Ending Positions", charge)
                links += ' · <a href="position-pages/page-000001.html">完整期末持仓 / Complete Ending Positions</a>'
        elif next(source, None) is not None:
            raise ValueError("large ending positions require standard publication with a report_root")
    terminal = _raw_table(terminal_rows) if checkpoint is not None else (
        '<p class="empty">旧产物未保存完整期末持仓快照，不能从目标权重冒充实际持仓。 / '
        'Ending position snapshot was not recorded in this artifact; targets are not actual holdings.</p>')
    terminal += '<p>未额外假设强制平仓；缺价、待退出和未知费用限制仍然有效。 / No additional forced close is implied.</p>'
    if root is not None and terminal_rows:
        terminal += '<a href="position-pages/page-000001.html">完整期末持仓 / Complete Ending Positions</a>'
    if root is not None and gap_audit is not None:
        links += ' · <a href="missing_price.json">完整限制与未完成退出 / Complete Qualifications & Pending Exits</a>'
    overview_links = {}
    if root is not None and rebalances.height > len(first[0]):
        # The first bounded page is embedded in the overview; continue into page two.
        overview_links["next"] = "rebalance-pages/page-000002.html"
    return metrics, _shell(_payload(curve, first[1], overview_links), metrics, config, context, identities,
                           links=links, ledger=_raw_table(first[0]), summary=summary, terminal=terminal,
                           record_count=len(first[0]), audit=audit_html)
