"""Matrix record panels inside the common chronological report workbench."""

SNAPSHOT_HTML = """
<div class="snapshot-heading"><div><p class="eyebrow">SNAPSHOT</p>
<h3>调仓与持仓变化 / Rebalances & Position Changes</h3></div></div>
<p class="muted">这里只展示当前页实际记录的变动合约。调仓时间与关联估值时间分别保留；
参考价是 Matrix 原生计费与数量换算口径，不冒充 Event 逐笔撮合价。
/ Only changed symbols recorded on this page are shown. Fill time and associated valuation
time are distinct. Reference prices use native Matrix accounting semantics.</p>
<p id="matrix-record-note" class="muted"></p>
<div class="snapshot-primary-grid">
<section class="snapshot-block"><div class="snapshot-block-title"><h4>持仓变化 / Position State</h4></div>
<div id="snapshot-matrix-positions" class="snapshot-table-host"></div></section>
<section class="snapshot-block"><div class="snapshot-block-title"><h4>调仓与成本 / Rebalances & Costs</h4></div>
<div id="snapshot-matrix-trades" class="snapshot-table-host"></div></section>
</div>
"""

SELECTION_SCRIPT = """
  function renderMatrixSelection(point) {
    selectedPoint = point;
    var snapshot = snapshotFor(point);
    var rows = snapshot.trades || [];
    setText("point-time", point.timestamp);
    var auditTime = rows.length ? snapshot.fill_time_range : "N/A";
    var endpoints = (auditTime || "").split(" → ");
    if (endpoints.length === 2 && endpoints[0] === endpoints[1]) { auditTime = endpoints[0]; }
    setText("point-audit-time", auditTime);
    setText("point-equity", number(point.equity, 2));
    setText("point-return", percent(point.net_return));
    setText("point-drawdown", percent(point.drawdown));
    setText("point-gross", percent(point.gross_exposure));
    setText("point-net", percent(point.net_exposure));
    setText("point-turnover", percent(point.turnover));
    setText("point-costs", "手续费 / fee " + percent(point.fee_cost)
      + " · " + "滑点 / slip " + percent(point.slippage_cost)
      + " · " + "资金费 / funding " + percent(point.funding_return));
    setText("snapshot-note", rows.length ? "调仓 / Rebalance" : "估值点 / Valuation");
    setText("matrix-record-note", rows.length
      ? "当前页关联记录 / Associated records on this page: " + rows.length
      : "该估值点没有加载调仓记录；这不代表当时没有持仓。请使用完整调仓入口。 / "
        + "No rebalance records loaded at this valuation; this does not imply zero holdings. Use the complete ledger.");
    renderTable("snapshot-matrix-positions",
      ["调仓时间 / Fill Time", "合约 / Symbol", "调仓前名义 / Before Notional",
       "调仓后名义 / After Notional", "目标权重 / Target Weight", "参考价 / Reference"],
      rows.map(function (row) { return [row.fill_time, row.symbol, number(row.old_notional, 4),
        number(row.target_notional, 4), percent(row.target_weight), number(row.reference_price, 6)]; }));
    renderTable("snapshot-matrix-trades",
      ["信号时间 / Signal Time", "顺序 / Seq", "合约 / Symbol", "方向 / Side",
       "变动名义 / Delta Notional", "手续费 / Fee", "滑点 / Slippage"],
      rows.map(function (row) { return [row.signal_time, String(row.sequence), row.symbol,
        row.delta_notional == null ? "N/A" : row.delta_notional > 0 ? "买入 / BUY" : "卖出 / SELL", number(row.delta_notional, 4),
        number(row.fee_amount, 6), number(row.slippage_amount, 6)]; }));
    updateSelectedMarker(point);
  }
"""

PAGE_NAVIGATION = """
      if (data.profile === "matrix") {
        var previousAction = action === "previous-trade" || action === "previous-position";
        var nextAction = action === "next-trade" || action === "next-position";
        var links = data.page_links || {};
        var currentTime = epoch(selectedPoint || points[0]);
        if (previousAction && links.previous
            && (!tradePoints.length || currentTime <= epoch(tradePoints[0]))) {
          window.location.href = matrixPageLink(links.previous); return;
        }
        if (nextAction && links.next
            && (!tradePoints.length || currentTime >= epoch(tradePoints[tradePoints.length - 1]))) {
          window.location.href = matrixPageLink(links.next); return;
        }
      }
"""


def adapt_workbench(document: str) -> str:
    """Replace Event-only audit panels; chart and navigation code remain shared."""
    start = document.index('<div class="snapshot-heading">')
    end = document.index('<script id="interactive-report-data"', start)
    document = document[:start] + SNAPSHOT_HTML + document[end:]
    document = document.replace(
        "  function renderSelection(point) {",
        '  function matrixPageLink(href) {\n'
        '    return href.replace(/(?:\\.en|\\.zh-CN)?\\.html$/, "." + document.documentElement.lang + ".html");\n'
        '  }\n' + SELECTION_SCRIPT + '\n  function renderSelection(point) {\n'
        '    if (data.profile === "matrix") { renderMatrixSelection(point); return; }',
        1,
    )
    document = document.replace(
        "  renderSelection(snapshotPoints[snapshotPoints.length - 1]);",
        "  renderSelection(tradePoints[0] || snapshotPoints[snapshotPoints.length - 1]);",
        1,
    )
    document = document.replace(
        '    button.addEventListener("click", function () {\n      if (action === "start")',
        '    button.addEventListener("click", function () {\n' + PAGE_NAVIGATION
        + '      if (action === "start")',
        1,
    )
    return document.replace(
        "每笔成交均保留；成交点显示完整账本中真实相邻时点的受影响持仓状态。",
        "完整调仓按页保留；曲线抽样不会删除调仓记录。",
    )
