"""Shared Event/Matrix report presentation; no economic calculations."""

WORKBENCH_CSS = """:root{--bg:#f3f5f2;--panel:#ffffff;--panel2:#f7f9f7;--panel3:#edf3ef;
--line:#d3ddd7;--line-soft:#e3e9e5;--text:#1b2722;--muted:#68776f;
--green:#238c72;--green-deep:#e0f1ea;--amber:#cb8930;--blue:#3f709f}
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:linear-gradient(180deg,#f8faf7 0,#f2f5f1 100%);
color:var(--text);font:14px/1.55 system-ui,-apple-system,"Segoe UI","Noto Sans SC",sans-serif}
button{font:inherit}main{overflow-wrap:anywhere;width:min(1660px,calc(100% - 32px));margin:0 auto;padding:22px 0 54px}
h1{font-size:clamp(26px,3vw,40px);line-height:1.08;margin:5px 0}h2{font-size:20px;margin:3px 0 14px}
h3{font-size:16px;margin:0}h4{font-size:14px;margin:0}.subtitle,.muted{color:var(--muted)}
.eyebrow{margin:0;color:var(--green);font-size:10px;font-weight:760;letter-spacing:.15em}
.run-id{font-family:ui-monospace,monospace;color:var(--blue)}.report-header{display:flex;
align-items:flex-end;justify-content:space-between;gap:24px;padding:6px 4px 13px}
.header-context{display:grid;grid-template-columns:repeat(2,minmax(170px,auto));gap:8px 22px;
color:var(--muted);font-size:12px}.header-context span{display:block;color:var(--text);font-size:13px}
.report-nav{position:sticky;top:0;z-index:20;display:grid;grid-template-columns:auto minmax(0,1fr);gap:14px;padding:8px;margin-bottom:10px;align-items:center;justify-content:space-between;
background:rgba(248,250,247,.94);border:1px solid var(--line);border-radius:13px;
backdrop-filter:blur(14px)}.report-nav button,.chart-toolbar button,.audit-tabs button{border:1px solid
transparent;background:transparent;color:var(--muted);border-radius:9px;padding:8px 13px;cursor:pointer}
.report-nav button:hover,.chart-toolbar button:hover,.audit-tabs button:hover{color:var(--text);background:var(--panel3)}
.report-nav button.active{color:#fff;background:var(--green);font-weight:720}
.report-tabs{display:flex;gap:5px;min-width:max-content}.nav-kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));min-width:0;font-variant-numeric:tabular-nums}
.nav-kpis .kpi{display:flex;flex-direction:column;justify-content:center;gap:1px;min-width:0;padding:2px 10px;background:transparent;border:0;border-left:1px solid var(--line-soft);border-radius:0}
.nav-kpis .kpi span{font-size:11px}.nav-kpis .kpi small{display:none}.nav-kpis .kpi strong{font-size:15px;margin:0;color:var(--text)}
.report-view{display:none}.report-view.active{display:block}
.local-nav{display:flex;overflow-x:auto;gap:5px;margin:0 0 10px;padding:5px;background:#fff;border:1px solid var(--line);border-radius:11px}
.local-nav button{flex:none;border:0;background:transparent;color:var(--muted);border-radius:8px;padding:8px 13px;cursor:pointer}
.local-nav button:hover{background:var(--panel3);color:var(--text)}.local-nav button.active{background:var(--green-deep);color:#276f5e;font-weight:700}
.local-panel{display:none}.local-panel.active{display:block}.local-panel.card{margin:0}.kpis{display:grid;
grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin:0 0 12px}
.kpi,.card{background:var(--panel);border:1px solid var(--line-soft);border-radius:14px}
.kpi{padding:15px 17px}.kpi span{display:block;color:var(--muted);font-size:12px}
.kpi small{display:block}.kpi strong{display:block;margin-top:6px;font-size:22px;font-weight:650}
pre{white-space:pre-wrap;overflow-wrap:anywhere;max-width:100%}.card{min-width:0;padding:20px;margin:12px 0;overflow:hidden}.section-heading,.chart-heading,.snapshot-heading,
.selected-heading{display:flex;justify-content:space-between;align-items:flex-start;gap:20px}
.pill,.status-chip{background:var(--green-deep);color:#276f5e;border:1px solid #b9dacf;
border-radius:999px;padding:5px 10px;height:max-content;font-size:11px;white-space:nowrap}
.description{font-size:15px;max-width:900px}.formula{background:var(--panel2);border-left:3px solid
var(--green);padding:13px 15px;margin:15px 0}.formula span{display:block;color:var(--muted);font-size:11px}
.formula code{display:block;margin-top:5px;color:#276f5e;white-space:normal;overflow-wrap:anywhere}
table{border-collapse:collapse;width:100%}th,td{padding:8px 10px;border-bottom:1px solid var(--line-soft);
text-align:left;vertical-align:top;overflow-wrap:anywhere}.definition th{color:var(--muted);width:38%}
.metric-groups{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
.metric-group{background:var(--panel2);border-radius:11px;padding:12px}.flow{display:grid;
grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin:15px 0}.flow div{background:var(--panel2);
border:1px solid var(--line-soft);border-radius:10px;padding:11px;display:flex;gap:9px}
.flow b{display:grid;place-items:center;flex:0 0 24px;height:24px;border-radius:50%;background:var(--green-deep);
color:#276f5e}.flow span{font-size:12px}.notice{border:1px solid #ead9b7;background:#fff8ea;
color:#795c28;border-radius:10px;padding:11px 13px}.table-wrap,.snapshot-table-host{width:100%;overflow:auto}
@media(min-width:681px){.data-table :is(th,td){overflow-wrap:normal;word-break:normal;min-width:6em}
.data-table td{white-space:nowrap}.data-table td:has(code){white-space:normal;overflow-wrap:anywhere}}
.data-table{width:100%;table-layout:auto}.data-table th{color:var(--muted);font-size:11px;white-space:normal}
.data-table td{font-variant-numeric:tabular-nums;font-size:12px}
.empty{color:var(--muted);font-style:italic}details.card{padding:0}details.card>summary{cursor:pointer;
padding:17px 19px;font-size:15px;font-weight:680;list-style:none}details.card>summary::-webkit-details-marker{display:none}
details.card>summary::after{content:"＋";float:right;color:var(--green)}details.card[open]>summary::after{content:"－"}
details.card[open]>summary{border-bottom:1px solid var(--line-soft)}.details-body{padding:18px 19px}
.subsection{margin-top:14px;padding-top:14px;border-top:1px solid var(--line-soft)}
.subsection>h3{margin-bottom:9px}.strategy-line{font-size:16px}
.parameter-grid .definition tbody,.overview-grid .definition tbody{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px}
.parameter-grid .definition tr,.overview-grid .definition tr{display:grid;grid-template-columns:minmax(150px,38%) minmax(0,1fr);background:var(--panel2);border:1px solid var(--line-soft);border-radius:8px}
.parameter-grid .definition th,.parameter-grid .definition td,.overview-grid .definition th,.overview-grid .definition td{width:auto;border:0;padding:7px 9px}
.content-divider{margin:18px 0 8px;padding-top:14px;border-top:1px solid var(--line-soft)}
.focus-card{padding:14px}.chart-heading{align-items:flex-end}.chart-heading h2{margin-bottom:0}
#interactive-equity [hidden]{display:none}
.chart-legend{display:flex;flex-wrap:wrap;gap:14px;color:var(--muted);font-size:12px;white-space:nowrap}
.chart-legend span{display:flex;align-items:center;gap:6px}.chart-legend i{display:inline-block}
.legend-line{width:20px;height:2px;background:var(--green)}.legend-event{width:7px;height:7px;border-radius:50%;
background:var(--amber)}.legend-selected{width:9px;height:9px;border:2px solid var(--amber);border-radius:50%}
.chart-workbench{display:grid;grid-template-columns:minmax(0,1fr) 460px;gap:10px;margin-top:8px;align-items:stretch}
.chart-main,.selection-panel,.snapshot-block{min-width:0;background:var(--panel2);border:1px solid var(--line-soft);
border-radius:12px}.chart-main{padding:8px}.chart-toolbar{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 8px}
.toolbar-group{display:flex;flex:0 0 auto;min-width:max-content;align-items:center;gap:3px;padding:3px;background:#fff;border:1px solid var(--line-soft);border-radius:9px}
.toolbar-group>span{padding:0 5px;color:var(--muted);font-size:10px;text-transform:uppercase;letter-spacing:.06em}
.chart-toolbar button{padding:6px 9px;font-size:11px;border-color:transparent;background:var(--panel2)}
.chart-toolbar button:disabled{opacity:.35;cursor:not-allowed}.chart-shell{position:relative;
min-width:0}svg{display:block;width:100%;height:auto}.chart-tooltip{position:absolute;
z-index:5;max-width:min(320px,calc(100% - 16px));background:#ffffff;border:1px solid #aebdb5;border-radius:8px;padding:7px 9px;
font-size:11px;pointer-events:none;box-shadow:0 8px 28px rgba(31,51,42,.14)}.chart-overlay{cursor:crosshair}
.selection-panel{display:flex;flex-direction:column;padding:14px;align-self:stretch}
.point-kpis{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:7px;margin:11px 0 0;
font-variant-numeric:tabular-nums}.point-kpis>div{display:flex;flex-direction:column;justify-content:space-between;min-width:0;background:var(--panel3);
border:1px solid var(--line-soft);border-radius:9px;padding:8px 11px}
.point-kpis .point-time-card,.point-kpis .point-wide{grid-column:1/-1}
.point-kpis span{display:block;color:var(--muted);font-size:11px;line-height:1.35}
.point-kpis strong{display:block;font-size:14px;margin-top:2px;overflow-wrap:anywhere}
.point-kpis .point-time-card strong{font-size:15px}.selected-heading h3{font-size:18px}
.snapshot-heading{align-items:flex-end;
margin:11px 2px 7px}.snapshot-heading p{margin:0}.snapshot-primary-grid{display:grid;
grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.snapshot-block{padding:10px}
.snapshot-block-title{display:flex;justify-content:space-between;gap:10px;margin-bottom:8px}
.snapshot-block-title span{color:var(--muted);font-size:10px}.snapshot-empty{margin:12px 2px}
.audit-tabs{display:flex;gap:5px;margin-top:12px;border-bottom:1px solid var(--line-soft)}
.audit-tabs button{border-radius:8px 8px 0 0;font-size:11px}.audit-tabs button.active{color:var(--text);
background:var(--panel3);border-color:var(--line-soft);border-bottom-color:var(--panel3)}
.audit-panel{display:none;padding:12px;background:var(--panel3);border:1px solid var(--line-soft);
border-top:0;border-radius:0 0 10px 10px}.audit-panel.active{display:block}.snapshot-marker{pointer-events:none}
.secondary-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.secondary-grid>.card{margin:0}footer{color:var(--muted);font-size:11px;margin-top:18px;padding:0 4px}
@media(min-width:1181px){.point-kpis{flex:1}.point-kpis>div{justify-content:center}}
@media(max-width:1180px){.chart-workbench{grid-template-columns:1fr}.selection-panel{width:100%;height:auto}}
@media(max-width:960px){.report-nav{grid-template-columns:minmax(0,1fr);gap:5px}
.nav-kpis .kpi{padding-top:5px;border-top:1px solid var(--line-soft)}.nav-kpis .kpi:first-child{border-left:0}}
@media(max-width:900px){main{width:min(100% - 20px,1660px);padding-top:12px}.report-header{display:block}
.header-context{margin-top:12px}.kpis,.metric-groups,.flow,.secondary-grid{grid-template-columns:1fr 1fr}
.parameter-grid .definition tbody,.overview-grid .definition tbody{grid-template-columns:1fr}
.snapshot-primary-grid{grid-template-columns:1fr}.chart-heading{display:block}.chart-legend{margin-top:10px}
.selection-panel{display:block}.selection-panel>.point-kpis{margin:11px 0}}
@media(max-width:680px){main{width:calc(100% - 20px)}h1{font-size:27px}.report-header{padding:8px 4px 14px}
.header-context,.kpis,.metric-groups,.flow,.secondary-grid{grid-template-columns:1fr}.report-nav{position:static;display:block;border-radius:10px}
.report-tabs{display:grid;grid-auto-columns:minmax(0,1fr);grid-auto-flow:column;min-width:0;gap:3px}
.report-tabs button{min-width:0;white-space:normal;padding:8px 3px;font-size:12px;overflow-wrap:anywhere}
.parameter-grid .definition tr,.overview-grid .definition tr{grid-template-columns:1fr}
.selected-heading{gap:6px;align-items:center;flex-wrap:wrap}.selection-panel{padding:10px}
.status-chip,.pill{white-space:normal;max-width:100%}
.report-tabs,.local-nav{overflow-x:auto}.local-nav button{flex:0 0 auto}.report-nav button{flex:0 0 auto}.nav-kpis{grid-template-columns:repeat(2,minmax(0,1fr));margin:7px 0 0}
.nav-kpis .kpi{border-top:1px solid var(--line-soft);border-left:0;padding:4px 8px}.card{padding:14px;border-radius:11px}
.focus-card{padding:10px}.toolbar-group{min-width:0;flex:1 1 260px;flex-wrap:wrap}
.chart-toolbar button{flex:1 1 auto;padding:6px}.point-kpis{gap:5px}
.point-kpis>div{padding:8px 5px}.point-kpis span{font-size:10px}
.point-kpis strong{font-size:clamp(11px,3.15vw,13px)}
.point-kpis .point-time-card,.point-kpis .point-wide{padding:8px}
.point-kpis .point-time-card strong,.point-kpis .point-wide strong{font-size:13px}
.audit-tabs{overflow-x:auto}
.audit-tabs button{flex:0 0 auto}.data-table thead{display:none}.data-table,.data-table tbody,
.data-table tr,.data-table td{display:block;width:100%}.data-table tr{padding:7px 0;border-bottom:1px solid var(--line)}
.data-table td{display:grid;grid-template-columns:minmax(0,39%) minmax(0,1fr);gap:8px;border:0;
padding:4px 3px;text-align:right}.data-table td::before{content:attr(data-label);color:var(--muted);
font-size:10px;text-align:left}.definition tr{display:grid;grid-template-columns:1fr}.definition th,
.definition td{display:block;width:100%}.definition th{padding-bottom:2px;border-bottom:0}.definition td{padding-top:2px}
.section-heading,.snapshot-heading{display:block}.pill{display:inline-block;margin-top:8px}}
@media print{body{background:#fff;color:#111}main{width:100%;padding:0}.report-nav{display:none}
.report-view,.local-panel{display:block!important}.card,.kpi{break-inside:avoid;background:#fff;border-color:#ccc}}
"""

WORKBENCH_TABS = """<script>
(function () {
  "use strict";
  var buttons = document.querySelectorAll("[data-report-target]");
  var views = document.querySelectorAll("[data-report-view]");
  function activate(name, updateHash) {
    var exists = false;
    views.forEach(function (view) {
      var active = view.getAttribute("data-report-view") === name;
      view.classList.toggle("active", active);
      if (active) { exists = true; }
    });
    if (!exists) { name = "analysis"; return activate(name, updateHash); }
    buttons.forEach(function (button) {
      var active = button.getAttribute("data-report-target") === name;
      button.classList.toggle("active", active);
      button.setAttribute("aria-selected", active ? "true" : "false");
    });
    if (updateHash && window.history && window.history.replaceState) {
      window.history.replaceState(null, "", "#" + name);
    }
    window.scrollTo({ top: 0, behavior: "instant" });
  }
  buttons.forEach(function (button) {
    button.addEventListener("click", function () {
      activate(button.getAttribute("data-report-target"), true);
    });
  });
  document.querySelectorAll(".local-workspace").forEach(function (workspace) {
    var localButtons = workspace.querySelectorAll("[data-local-target]");
    var localPanels = workspace.querySelectorAll("[data-local-panel]");
    localButtons.forEach(function (button) {
      button.addEventListener("click", function () {
        var target = button.getAttribute("data-local-target");
        localButtons.forEach(function (item) {
          var active = item === button;
          item.classList.toggle("active", active);
          item.setAttribute("aria-selected", active ? "true" : "false");
        });
        localPanels.forEach(function (panel) {
          panel.classList.toggle(
            "active", panel.getAttribute("data-local-panel") === target
          );
        });
      });
    });
  });
  activate(window.location.hash.slice(1) || "analysis", false);
}());
</script>"""

def interactive_html(payload: str, *, profile: str = "event") -> str:
    document = (
        """
<section class="card chart-card focus-card">
<div class="chart-heading">
<div><p class="eyebrow">PRIMARY WORKSPACE</p>
<h2>净值走势与时点审计 / Equity & Point-in-time Audit</h2>
</div>
<div class="chart-legend" aria-label="图例 Chart legend">
<span><i class="legend-line"></i>账户权益 / Equity</span>
<span><i class="legend-event"></i>事件 / Event</span>
<span><i class="legend-selected"></i>已选择 / Selected</span>
</div></div>
<div class="chart-workbench">
<div class="chart-main">
<div class="chart-toolbar" aria-label="曲线与事件导航 Chart and event navigation">
<div class="toolbar-group"><span>曲线 / Curve</span>
<button type="button" data-chart-action="start">起点</button>
<button type="button" data-chart-action="worst">最大回撤</button>
<button type="button" data-chart-action="end">期末</button></div>
<div class="toolbar-group"><span>成交 / Trades</span>
<button type="button" data-chart-action="previous-trade">← 上一笔</button>
<button type="button" data-chart-action="next-trade">下一笔 →</button></div>
<div class="toolbar-group"><span>持仓 / Positions</span>
<button type="button" data-chart-action="previous-position">← 上一处</button>
<button type="button" data-chart-action="next-position">下一处 →</button></div>
<div class="toolbar-group"><span>审计点 / Audit</span>
<button type="button" data-chart-action="previous">← 上一个</button>
<button type="button" data-chart-action="next">下一个 →</button></div>
</div>
<div class="chart-shell">
<svg id="interactive-equity" viewBox="0 0 1280 650" role="img"
aria-label="账户权益曲线，纵轴单位 USDT / Equity curve in USDT"></svg>
<div id="chart-tooltip" class="chart-tooltip" hidden></div>
</div></div>
<aside class="selection-panel" aria-live="polite">
<div class="selected-heading"><div><p class="eyebrow">SELECTED POINT</p>
<h3>选中时点 / Selected Point</h3></div>
<span id="snapshot-note" class="status-chip"></span></div>
<div class="point-kpis">
<div class="point-primary point-time-card"><span>曲线时刻 / Curve Time</span><strong id="point-time">—</strong></div>
<div class="point-primary point-time-card"><span>关联审计时刻 / Audit Time</span><strong id="point-audit-time">—</strong></div>
<div class="point-primary point-equity-card"><span>账户权益（USDT） / Equity (USDT)</span><strong id="point-equity">—</strong></div>
<div><span>当期净收益 / Net Return</span><strong id="point-return">—</strong></div>
<div><span>回撤 / Drawdown</span><strong id="point-drawdown">—</strong></div>
<div><span>总敞口 / Gross Exposure</span><strong id="point-gross">—</strong></div>
<div><span>净敞口 / Net Exposure</span><strong id="point-net">—</strong></div>
<div><span>换手率 / Turnover</span><strong id="point-turnover">—</strong></div>
<div class="point-wide"><span>成本与资金费率 / Costs & Funding</span>
<strong id="point-costs">—</strong></div>
</div>

</aside></div>
<div class="snapshot-heading"><div><p class="eyebrow">SNAPSHOT</p>
<h3>事件与持仓记录 / Event & Position Record</h3></div>
<p class="muted">每笔成交均保留；成交点显示完整账本中真实相邻时点的受影响持仓状态。</p></div>
<div class="snapshot-primary-grid">
<section class="snapshot-block"><div class="snapshot-block-title">
<h4>持仓变化 / Position State</h4><span id="position-context">快照时点 / At snapshot</span></div>
<div id="snapshot-positions" class="snapshot-table-host"></div></section>
<section class="snapshot-block"><div class="snapshot-block-title">
<h4>关联成交 / Trades</h4><span>精确成交时刻</span></div>
<div id="snapshot-trades" class="snapshot-table-host"></div></section>
</div>
<div class="audit-tabs" role="tablist" aria-label="次级审计信息 Secondary audit">
<button type="button" class="active" data-snapshot-tab="rankings" role="tab"
aria-selected="true">Rank 来源 / Rank Sources</button>
<button type="button" data-snapshot-tab="instructions" role="tab"
aria-selected="false">仓位指令与抑制 / Position Instructions & Suppression</button>
<button type="button" data-snapshot-tab="risk-events" role="tab"
aria-selected="false">风险事件 / Risk Events</button>
</div>
<div class="audit-panel active" data-snapshot-panel="rankings" role="tabpanel">
<div id="snapshot-rankings" class="snapshot-table-host"></div></div>
<div class="audit-panel" data-snapshot-panel="instructions" role="tabpanel">
<div id="snapshot-instructions" class="snapshot-table-host"></div></div>
<div class="audit-panel" data-snapshot-panel="risk-events" role="tabpanel">
<div id="snapshot-risk-events" class="snapshot-table-host"></div>
<h3>缺价影响 / Missing Price Impact</h3><div id="snapshot-missing-price" class="snapshot-table-host"></div></div>
<script id="interactive-report-data" type="application/json">"""
        + payload
        + """</script>
<script>
(function () {
  "use strict";
  var payloadNode = document.getElementById("interactive-report-data");
  var data = JSON.parse(payloadNode.textContent);
  var points = data.points || [];
  var snapshotPoints = points.filter(function (point) { return point.snapshot; });
  var svg = document.getElementById("interactive-equity");
  var tooltip = document.getElementById("chart-tooltip");
  var namespace = "http://www.w3.org/2000/svg";
  var width = 1280, height = 650, left = 112, right = 32, top = 38, bottom = 54;
  var plotWidth = width - left - right, plotHeight = height - top - bottom;
  var selectedPoint = snapshotPoints[snapshotPoints.length - 1] || null;
  function snapshotFor(point) {
    return (point && data.snapshots[point.snapshot]) || {};
  }
  var tradePoints = snapshotPoints.filter(function (point) {
    return (snapshotFor(point).trades || []).length > 0;
  });
  var positionPoints = snapshotPoints.filter(function (point) {
    var value = snapshotFor(point);
    return (value.trades || []).length > 0
      || (value.positions || []).length > 0
      || (value.positions_before || []).length > 0
      || (value.positions_after || []).length > 0;
  });

  function node(name, attributes) {
    var value = document.createElementNS(namespace, name);
    Object.keys(attributes || {}).forEach(function (key) {
      value.setAttribute(key, String(attributes[key]));
    });
    return value;
  }
  function epoch(point) { return Date.parse(point.timestamp); }
  function percent(value) {
    if (value == null) { return "N/A"; }
    return Math.abs(value) < 0.000005 && value !== 0
      ? preciseCost(value, 100, "%") : (value * 100).toFixed(3) + "%";
  }
  function number(value, digits) {
    return value == null ? "N/A" : Number(value).toLocaleString(
      "zh-CN", { minimumFractionDigits: digits, maximumFractionDigits: digits }
    );
  }
  function preciseCost(value, scale, suffix) {
    if (value == null || !Number.isFinite(value)) { return "N/A"; }
    var amount = value * scale;
    if (!amount) { return "0" + suffix; }
    return (Math.abs(amount) < 0.000001 ? amount.toExponential(3)
      : amount.toLocaleString("en-US", {maximumFractionDigits: 6})) + suffix;
  }
  function fillSum(rows, field) {
    if (!rows.length || rows.some(function (row) { return row[field] == null; })) { return null; }
    return rows.reduce(function (sum, row) { return sum + row[field]; }, 0);
  }
  function timeLabel(value, spacing) {
    var utc = new Date(value).toISOString();
    if (maximumTime - minimumTime < 86400000) {
      return utc.slice(11, (spacing % 60000 || minimumTime % 60000) ? 19 : 16);
    }
    if (spacing < 86400000) { return utc.slice(5, 16).replace("T", " "); }
    return utc.slice(maximumTime - minimumTime >= 31536000000 ? 0 : 5, 10);
  }
  function setText(id, value) {
    document.getElementById(id).textContent = value;
  }
  function nearestByTime(values, target) {
    var low = 0, high = values.length - 1;
    while (low < high) {
      var middle = Math.floor((low + high) / 2);
      if (epoch(values[middle]) < target) { low = middle + 1; } else { high = middle; }
    }
    if (low > 0 && Math.abs(epoch(values[low - 1]) - target)
        <= Math.abs(epoch(values[low]) - target)) { return values[low - 1]; }
    return values[low];
  }
  function renderTable(containerId, headers, rows) {
    var container = document.getElementById(containerId);
    container.replaceChildren();
    if (!rows.length) {
      var empty = document.createElement("p");
      empty.className = "empty snapshot-empty";
      empty.textContent = "该快照无记录 / No records at this snapshot.";
      container.appendChild(empty);
      return;
    }
    var table = document.createElement("table");
    table.className = "data-table snapshot-table";
    var thead = document.createElement("thead");
    var headerRow = document.createElement("tr");
    headers.forEach(function (header) {
      var th = document.createElement("th");
      th.textContent = header;
      headerRow.appendChild(th);
    });
    thead.appendChild(headerRow);
    table.appendChild(thead);
    var tbody = document.createElement("tbody");
    rows.forEach(function (values) {
      var row = document.createElement("tr");
      values.forEach(function (value, index) {
        var td = document.createElement("td");
        td.setAttribute("data-label", headers[index]);
        td.textContent = value;
        row.appendChild(td);
      });
      tbody.appendChild(row);
    });
    table.appendChild(tbody);
    container.appendChild(table);
  }
  function snapshotRows(snapshot, key) {
    var rows = (snapshot && snapshot[key]) || [];
    var fields = (data.row_schemas || {})[key] || [];
    if (!fields.length || !rows.length || !Array.isArray(rows[0])) { return rows; }
    return rows.map(function (values) {
      var row = {};
      fields.forEach(function (field, index) { row[field] = values[index]; });
      return row;
    });
  }
  function positionSignature(rows) {
    return (rows || []).map(function (row) {
      return row.symbol + ":" + number(row.quantity, 8);
    }).sort().join("|");
  }
  function positionRows(rows, phase, timestamp) {
    return (rows || []).map(function (row) {
      return [
        phase, timestamp, row.symbol,
        row.quantity > 0 ? "多头 / LONG" : "空头 / SHORT",
        number(row.quantity, 8), percent(row.actual_weight),
        number(row.mark_price, 6), number(row.unrealized_pnl, 4)
      ].concat(row.maintenance_margin == null ? [] : [
        number(row.used_margin, 4), number(row.maintenance_margin, 4),
        row.liquidation_threshold > 0 ? number(row.liquidation_threshold, 6) : "—"
      ]);
    });
  }
  function renderSelection(point) {
    var snapshotPoint = nearestByTime(snapshotPoints, epoch(point));
    selectedPoint = point;
    var snapshot = data.snapshots[snapshotPoint.snapshot] || {
      positions: [], positions_before: [], positions_after: [],
      trades: [], rankings: [], instructions: [], risk_events: []
    };
    var trades = snapshotRows(snapshot, "trades");
    var rankings = snapshotRows(snapshot, "rankings");
    var instructions = snapshotRows(snapshot, "instructions");
    var riskEvents = snapshotRows(snapshot, "risk_events");
    var exact = point.timestamp === snapshotPoint.snapshot;
    var kind = "抽样 / Sample";
    if (rankings.length) { kind = "Rank / Rank"; }
    if (instructions.length) { kind = "指令 / Instruction"; }
    if (riskEvents.length) { kind = "风险 / Risk"; }
    if (trades.length) { kind = "成交 / Trade"; }
    if (trades.length) {
      exact = exact && trades.some(function (row) {
        return row.fill_time === point.timestamp;
      });
    }
    setText("point-time", point.timestamp);
    setText("point-audit-time", snapshotPoint.snapshot);
    setText("point-equity", number(point.equity, 2));
    setText("point-return", percent(point.net_return));
    setText("point-drawdown", percent(point.drawdown));
    setText("point-gross", percent(point.gross_exposure));
    setText("point-net", percent(point.net_exposure));
    setText("point-turnover", percent(point.turnover));
    var fillRows = trades;  // Same linked audit instant as the table below.
    var feeLabel = "手续费 / Fee";
    var slipLabel = "滑点 / Slippage";
    var fundingLabel = "资金费 / Funding";
    setText("point-costs", fillRows.length
      ? feeLabel + " " + preciseCost(fillSum(fillRows, "fee_amount"), 1, "")
        + " · " + slipLabel + " " + preciseCost(fillSum(fillRows, "slippage_amount"), 1, "")
      : "无关联成交 / No linked fills");
    setText("point-ledger-costs",
      feeLabel + " " + preciseCost(point.fee_cost, 100, "%")
      + " · " + slipLabel + " " + preciseCost(point.slippage_cost, 100, "%")
      + " · " + fundingLabel + " " + preciseCost(point.funding_return, 100, "%")
    );
    setText("snapshot-note", kind + " · " + (exact ? "精确时点 / Exact" : "邻近账本 / Nearest ledger"));
    var before = snapshotRows(snapshot, "positions_before");
    var after = snapshotRows(snapshot, "positions_after");
    var stateChanged = trades.length > 0
      || positionSignature(before) !== positionSignature(after);
    var displayedPositions;
    if (stateChanged) {
      displayedPositions = positionRows(
        before, "成交前 / Before", snapshot.position_before_time || "N/A"
      ).concat(positionRows(
        after, "成交后 / After", snapshot.position_after_time || "N/A"
      ));
      setText("position-context", "成交前后 / Before & After");
    } else {
      displayedPositions = positionRows(
        snapshotRows(snapshot, "positions"), "快照 / At", snapshotPoint.snapshot
      );
      setText("position-context", "快照时点 / At snapshot");
    }
    renderTable(
      "snapshot-positions",
      [
        "阶段 / Phase", "账本时间 / Ledger Time", "合约 / Symbol",
        "方向 / Side", "数量 / Quantity", "权重 / Weight",
        "Mark", "未实现盈亏 / Unrealized PnL"
      ].concat(displayedPositions.some(function (r) { return r.length > 8; }) ?
        ["逐仓余额 / Collateral", "维持保证金 / Maintenance", "强平线 / Liquidation"] : []),
      displayedPositions
    );
    renderTable(
      "snapshot-trades",
      [
        "成交时间 / Fill Time", "顺序 / Seq", "合约 / Symbol",
        "方向 / Side", "成交前权重 / Before", "目标权重 / Target",
        "成交后权重 / After", "成交价 / Fill", "名义价值 / Notional",
        "手续费 / Fee (USDT)", "滑点 / Slippage (USDT)", "成本入账时间 / Cost booking time"
      ],
      trades.map(function (row) {
        return [
          row.fill_time, row.sequence == null ? "N/A" : String(row.sequence), row.symbol,
          row.side === "BUY" ? "买入 / BUY" : "卖出 / SELL",
          percent(row.old_weight), percent(row.target_weight),
          percent(row.filled_weight), number(row.fill_price, 6),
          number(row.notional, 2), preciseCost(row.fee_amount, 1, ""),
          preciseCost(row.slippage_amount, 1, ""), row.cost_booking_time || "N/A"
        ];
      })
    );
    renderTable(
      "snapshot-rankings",
      [
        "Rank 时间 / Rank Time", "合约 / Symbol", "原始分数 / Raw Score",
        "名次 / Rank", "样本数 / Sample", "百分位 / Percentile"
      ],
      rankings.map(function (row) {
        return [
          row.timestamp, row.symbol, number(row.raw_score, 6),
          row.ordinal_rank == null ? "N/A" : String(row.ordinal_rank),
          row.sample_count == null ? "N/A" : String(row.sample_count),
          number(row.percentile_rank, 6)
        ];
      })
    );
    renderTable(
      "snapshot-instructions",
      [
        "决策时间 / Decision", "Rank 来源 / Rank Source", "合约 / Symbol",
        "方向 / Side", "请求名义 / Requested", "约束后 / Constrained",
        "原因 / Reason", "优先级 / Priority", "指令 ID / Instruction ID"
      ],
      instructions.map(function (row) {
        return [
          row.decision_time, row.rank_source_time || "N/A", row.symbol, row.side,
          number(row.requested_delta_notional, 2),
          number(row.constrained_delta_notional, 2),
          row.reason_code, String(row.priority), row.instruction_id
        ];
      })
    );
    renderTable(
      "snapshot-risk-events",
      [
        "检查时间 / Evaluation", "合约 / Symbol", "事件 / Event",
        "触发线 / Trigger", "观察值 / Observed", "动作 / Action",
        "成交时间 / Fill", "原因 / Reason"
      ].concat(riskEvents.some(function (r) { return r.liquidation_phase; }) ?
        ["触发阶段 / Phase", "接管价 / Transfer", "逐仓余额 / Collateral",
         "维持保证金 / Maintenance", "强平附加费 / Extra fee", "穿仓豁免 / Offset"] : []),
      riskEvents.map(function (row) {
        return [
          row.evaluation_time, row.symbol || "组合 / PORTFOLIO", row.event_type,
          number(row.trigger_level, 6), number(row.observed_price, 6),
          row.action, row.fill_time || "未成交 / UNFILLED", row.reason_code
        ].concat(!row.liquidation_phase ? [] : [
          row.liquidation_phase, number(row.liquidation_price, 6), number(row.isolated_collateral, 4),
          number(row.maintenance_margin, 4), number(row.liquidation_fee, 4), number(row.bankruptcy_offset, 4)
        ]);
      })
    );
    renderTable("snapshot-missing-price",
      ["时间 / Time", "合约 / Symbol", "类型 / Kind", "来源 / Source", "价格时间 / Price Time",
       "陈旧秒 / Stale Seconds", "敞口 / Exposure", "原计划 / Planned", "实际 / Actual", "延迟秒 / Delay", "原因 / Reason"],
      snapshotRows(snapshot, "missing_price_events").map(function (row) {
        return [row.timestamp, row.symbol, row.kind, row.source, row.price_time,
                number(row.stale_seconds, 0), number(row.exposure, 2), row.planned_fill_time,
                row.actual_fill_time, number(row.delay_seconds, 0), row.reason];
      }));
    updateSelectedMarker(point);
  }
  function updateSelectedMarker(point) {
    var marker = document.getElementById("selected-marker");
    marker.setAttribute("cx", xScale(epoch(point)));
    marker.setAttribute("cy", yScale(point.equity));
    marker.removeAttribute("hidden");
  }

  if (!points.length || !snapshotPoints.length) {
    svg.replaceWith(document.createTextNode("没有可交互数据 / No interactive data."));
    return;
  }
  var times = points.map(epoch);
  var equities = points.map(function (point) { return point.equity; });
  var minimumTime = Math.min.apply(null, times);
  var maximumTime = Math.max.apply(null, times);
  var minimumEquity = Math.min.apply(null, equities);
  var maximumEquity = Math.max.apply(null, equities);
  var equityPadding = (maximumEquity - minimumEquity || 1) * 0.06;
  minimumEquity -= equityPadding;
  maximumEquity += equityPadding;
  function xScale(value) {
    return left + (value - minimumTime) / (maximumTime - minimumTime || 1) * plotWidth;
  }
  function yScale(value) {
    return top + (maximumEquity - value) / (maximumEquity - minimumEquity) * plotHeight;
  }

  // Keep the SVG coordinate space proportional to its displayed width. Breakpoints
  // avoid redrawing every event marker for each pixel of a window drag.
  function drawChart() {
    var available = svg.clientWidth || 1280;
    var nextWidth = available < 500 ? 370 : available < 760 ? 620 : available < 1000 ? 920 : 1280;
    if (width === nextWidth && svg.firstChild) { return; }
    width = nextWidth;
    height = width === 370 ? 294 : width === 620 ? 390 : width === 920 ? 520 : 650;
    left = width <= 620 ? 86 : 112;
    right = width <= 620 ? 16 : 32;
    plotWidth = width - left - right;
    plotHeight = height - top - bottom;
    svg.setAttribute("viewBox", "0 0 " + width + " " + height);
    svg.replaceChildren();
    tooltip.hidden = true;
    var definitions = node("defs");
    var gradient = node("linearGradient", {
      id: "equity-area", x1: "0", x2: "0", y1: "0", y2: "1"
    });
    gradient.appendChild(node("stop", {
      offset: "0%", "stop-color": "#238c72", "stop-opacity": ".20"
    }));
    gradient.appendChild(node("stop", {
      offset: "100%", "stop-color": "#238c72", "stop-opacity": "0"
    }));
    definitions.appendChild(gradient);
    svg.appendChild(definitions);
    svg.appendChild(node("rect", {
      x: 0, y: 0, width: width, height: height, rx: 16, fill: "#ffffff"
    }));
    var axisTitle = node("text", {
      x: left, y: 18, fill: "#68776f", "font-size": 14
    });
    axisTitle.textContent = "账户权益 / Equity (USDT)";
    svg.appendChild(axisTitle);
    var decimals = Math.max(0, Math.min(6, Math.ceil(-Math.log10((maximumEquity - minimumEquity) / 4))));
    for (var grid = 0; grid <= 4; grid += 1) {
      var y = top + grid / 4 * plotHeight;
      svg.appendChild(node("line", {
        x1: left, y1: y, x2: width - right, y2: y,
        stroke: "#d9e2dd", "stroke-width": 1
      }));
      var label = node("text", {
        x: left - 14, y: y + 4, fill: "#68776f",
        "font-size": 14, "text-anchor": "end"
      });
      label.textContent = number(
        maximumEquity - grid / 4 * (maximumEquity - minimumEquity), decimals
      );
      svg.appendChild(label);
    }
    var intervals = minimumTime === maximumTime ? 0 : (width === 370 ? 2 : 4);
    for (var timeGrid = 0; timeGrid <= intervals; timeGrid += 1) {
      var tickTime = minimumTime + timeGrid / (intervals || 1) * (maximumTime - minimumTime);
      var tickX = xScale(tickTime);
      if (timeGrid > 0 && timeGrid < intervals) {
        svg.appendChild(node("line", {
          x1: tickX, y1: top, x2: tickX, y2: height - bottom,
          stroke: "#edf1ee", "stroke-width": 1
        }));
      }
      var tickLabel = node("text", {
        x: tickX, y: height - 22, fill: "#68776f", "font-size": 14,
        "text-anchor": timeGrid === 0 ? "start" : (timeGrid === intervals ? "end" : "middle")
      });
      tickLabel.textContent = timeLabel(tickTime, (maximumTime - minimumTime) / (intervals || 1));
      svg.appendChild(tickLabel);
    }
    var linePath = points.map(function (point, index) {
      return (index ? "L" : "M") + xScale(epoch(point)).toFixed(2)
        + "," + yScale(point.equity).toFixed(2);
    }).join(" ");
    var areaPath = linePath
      + " L" + xScale(maximumTime).toFixed(2) + "," + (height - bottom)
      + " L" + xScale(minimumTime).toFixed(2) + "," + (height - bottom) + " Z";
    svg.appendChild(node("path", { d: areaPath, fill: "url(#equity-area)" }));
    svg.appendChild(node("path", {
      d: linePath, fill: "none", stroke: "#238c72", "stroke-width": 2.25,
      "stroke-linecap": "round", "stroke-linejoin": "round"
    }));
    points.filter(function (point) { return point.trade_event; }).forEach(function (point) {
      svg.appendChild(node("circle", {
        cx: xScale(epoch(point)), cy: yScale(point.equity), r: 3.2,
        fill: "#cb8930", stroke: "#ffffff", "stroke-width": 1.5,
        class: "event-marker"
      }));
    });
    var crosshair = node("line", {
      x1: left, y1: top, x2: left, y2: height - bottom,
      stroke: "#75837c", "stroke-width": 1, "stroke-dasharray": "3 5", hidden: true
    });
    var hoverMarker = node("circle", {
      cx: left, cy: top, r: 4.5, fill: "#ffffff", stroke: "#238c72",
      "stroke-width": 2, hidden: true
    });
    var selectedMarker = node("circle", {
      id: "selected-marker", cx: left, cy: top, r: 7, fill: "#ffffff",
      stroke: "#cb8930", "stroke-width": 2.5, hidden: true
    });
    svg.appendChild(crosshair);
    svg.appendChild(hoverMarker);
    svg.appendChild(selectedMarker);
    var overlay = node("rect", {
      x: left, y: top, width: plotWidth, height: plotHeight,
      fill: "transparent", class: "chart-overlay"
    });
    svg.appendChild(overlay);

    function pointFromEvent(event) {
      var box = svg.getBoundingClientRect();
      var x = (event.clientX - box.left) / box.width * width;
      var target = minimumTime + (x - left) / plotWidth * (maximumTime - minimumTime);
      return nearestByTime(points, target);
    }
    overlay.addEventListener("mousemove", function (event) {
      var point = pointFromEvent(event);
      var x = xScale(epoch(point)), y = yScale(point.equity);
      crosshair.setAttribute("x1", x); crosshair.setAttribute("x2", x);
      crosshair.removeAttribute("hidden");
      hoverMarker.setAttribute("cx", x); hoverMarker.setAttribute("cy", y);
      hoverMarker.removeAttribute("hidden");
      tooltip.hidden = false;
      tooltip.textContent = point.timestamp + " · " + number(point.equity, 2)
        + " USDT · Return " + percent(point.net_return)
        + " · DD " + percent(point.drawdown);
      var shellWidth = svg.parentElement.clientWidth;
      tooltip.style.left = Math.max(8, Math.min(event.offsetX + 14, shellWidth - 330)) + "px";
      tooltip.style.top = Math.max(event.offsetY - 42, 8) + "px";
    });
    overlay.addEventListener("mouseleave", function () {
      crosshair.setAttribute("hidden", "true");
      hoverMarker.setAttribute("hidden", "true");
      tooltip.hidden = true;
    });
    overlay.addEventListener("click", function (event) {
      renderSelection(pointFromEvent(event));
    });
    if (selectedPoint) { updateSelectedMarker(selectedPoint); }
  }
  drawChart();
  if (typeof ResizeObserver !== "undefined") {
    new ResizeObserver(function () { if (svg.clientWidth) { drawChart(); } }).observe(svg);
  }
  function moveTo(values, direction) {
    if (!values.length) { return; }
    var current = epoch(selectedPoint || values[0]);
    var target = direction < 0 ? values[0] : values[values.length - 1];
    if (direction < 0) {
      for (var previousIndex = values.length - 1; previousIndex >= 0; previousIndex -= 1) {
        if (epoch(values[previousIndex]) < current) {
          target = values[previousIndex]; break;
        }
      }
    } else {
      for (var nextIndex = 0; nextIndex < values.length; nextIndex += 1) {
        if (epoch(values[nextIndex]) > current) {
          target = values[nextIndex]; break;
        }
      }
    }
    renderSelection(target);
  }
  document.querySelectorAll("[data-chart-action]").forEach(function (button) {
    var action = button.getAttribute("data-chart-action");
    if (action.indexOf("trade") >= 0 && !tradePoints.length) { button.disabled = true; }
    if (action.indexOf("position") >= 0 && !positionPoints.length) { button.disabled = true; }
    button.addEventListener("click", function () {
      if (action === "start") { renderSelection(points[0]); return; }
      if (action === "end") { renderSelection(points[points.length - 1]); return; }
      if (action === "previous") { moveTo(snapshotPoints, -1); return; }
      if (action === "next") { moveTo(snapshotPoints, 1); return; }
      if (action === "previous-trade") { moveTo(tradePoints, -1); return; }
      if (action === "next-trade") { moveTo(tradePoints, 1); return; }
      if (action === "previous-position") { moveTo(positionPoints, -1); return; }
      if (action === "next-position") { moveTo(positionPoints, 1); return; }
      if (action === "worst") {
        var worst = points.reduce(function (current, point) {
          return point.drawdown < current.drawdown ? point : current;
        }, points[0]);
        renderSelection(worst);
      }
    });
  });
  document.querySelectorAll("[data-snapshot-tab]").forEach(function (button) {
    button.addEventListener("click", function () {
      var target = button.getAttribute("data-snapshot-tab");
      document.querySelectorAll("[data-snapshot-tab]").forEach(function (item) {
        var active = item === button;
        item.classList.toggle("active", active);
        item.setAttribute("aria-selected", active ? "true" : "false");
      });
      document.querySelectorAll("[data-snapshot-panel]").forEach(function (panel) {
        panel.classList.toggle(
          "active", panel.getAttribute("data-snapshot-panel") === target
        );
      });
    });
  });
  renderSelection(snapshotPoints[snapshotPoints.length - 1]);
}());
</script></section>
"""
    )
    if profile == "matrix":
        from bfbt.reports.matrix_interaction import adapt_workbench

        return adapt_workbench(document)
    if profile != "event":
        raise ValueError("unknown report workbench profile")
    return document.replace(
        "成本与资金费率 / Costs & Funding", "关联成交合计（USDT） / Linked fill costs (USDT)"
    ).replace(
        '<strong id="point-costs">—</strong></div>',
        '<strong id="point-costs">—</strong></div>'
        '<div class="point-wide"><span>本期入账占期初权益 / Ledger period (% of opening equity)</span>'
        '<strong id="point-ledger-costs">—</strong></div>',
    )
