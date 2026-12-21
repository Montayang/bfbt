"""A single offline Chinese report using the shared presentation stylesheet."""

from __future__ import annotations

import json

from bfbt.reports.workbench import WORKBENCH_CSS

from .contracts import PriceBandStudy

LABELS = {
    "filled": "已成交", "below_edge": "价差不足", "unpublished": "历史结果未公布",
    "outside_band": "卖一未进入区间", "missing_side": "缺指定方向卖一",
    "no_book": "全场缺盘口", "no_window_quote": "窗口内缺盘口",
    "no_usable_quote": "窗口报价不可用", "insufficient_cash": "可用余额不足",
    "too_late": "延迟后已截止", "no_fill_quote": "缺后续盘口", "stale_fill": "成交报价超时",
    "unavailable": "暂停或无卖盘", "price_moved": "价格超过上限", "insufficient_depth": "首档数量不足",
}

_STYLE = """
.pm{font-variant-numeric:tabular-nums}.pm .kpi strong{font-size:21px;overflow-wrap:anywhere}
@media(max-width:680px){.pm .kpis{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
.pm .kpi{padding:10px}.pm .kpi strong{font-size:18px}.pm .controls>*{max-width:100%}}
.controls{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:12px 0}
.controls>*{font:inherit;color:inherit;border:1px solid var(--line);border-radius:8px;background:white;padding:7px}
.controls button{cursor:pointer}.controls button:disabled{opacity:.35}
.pm .scroll{overflow:auto}.pm td,.pm th{white-space:nowrap;padding:9px 12px}
.pm th{color:var(--muted);font-size:12px}.pm td:not(:first-child){text-align:right}
.pm tbody tr:hover{background:var(--panel2)}.pm .pos{color:#138265}.pm .neg{color:#b94a39}
.pm th:not(:first-child){text-align:right}.pm td button{border:0;color:#15745f;cursor:pointer;
background:var(--green-deep);padding:5px 10px;border-radius:6px}
.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:8px;margin:0}
.facts div{background:var(--panel2);padding:9px;border-radius:7px}
.facts dt{color:var(--muted);font-size:12px}.facts dd{margin:3px 0;overflow-wrap:anywhere}
.pm .detail{white-space:normal;background:var(--panel)}
.pm canvas{display:block;width:100%;height:160px}.pm .pill{display:inline-block;margin:3px}
"""
_SCRIPT = """
const el=id=>document.getElementById(id), read=id=>JSON.parse(el(id).textContent);
const rows=read('rounds'), credits=read('credits'), labels=read('labels');
const fmt=(x,d=4)=>x==null?'—':Number(x).toFixed(d);
const band=r=>'['+r.price_min+', '+r.price_max+']';
const filledPrice=r=>r.status==='filled'?r.offer:'—';
const dt=x=>x==null?'—':new Date(x).toISOString().replace('T',' ').slice(0,23);
let page=0, filtered=rows;
for(const [key,label] of Object.entries(labels)){
 if(rows.some(r=>r.status===key)) el('status').add(new Option(label,key));
}
function draw(){
 const canvas=el('curve'), ctx=canvas.getContext('2d'), ratio=window.devicePixelRatio||1;
 const w=canvas.clientWidth,h=canvas.clientHeight;
 canvas.width=w*ratio; canvas.height=h*ratio;ctx.scale(ratio,ratio);
 const initial=Number(canvas.dataset.start);
 let lo=initial,hi=initial;
 for(const r of credits){const y=Number(r.realized_balance);lo=Math.min(lo,y);hi=Math.max(hi,y)}
 const y=v=>hi===lo?h/2:h-15-(v-lo)*(h-30)/(hi-lo);
 ctx.lineWidth=1;ctx.strokeStyle='#b8c9c3';ctx.beginPath();ctx.moveTo(0,y(initial));ctx.lineTo(w,y(initial));ctx.stroke();
 ctx.strokeStyle='#238c72';ctx.lineWidth=2;ctx.beginPath();ctx.moveTo(0,y(initial));
 credits.forEach((r,i)=>ctx.lineTo(w*(i+1)/credits.length,y(Number(r.realized_balance))));
 ctx.stroke();el('range').textContent=credits.length?'最低 '+fmt(lo,2)+' · 最高 '+fmt(hi,2):'无成交';
}
function details(tr,r,button){
 if(button.getAttribute('aria-expanded')==='true'){
   tr.nextElementSibling.remove();button.setAttribute('aria-expanded','false');button.textContent='展开';return;
 }
 button.setAttribute('aria-expanded','true');button.textContent='收起';
 const extra=document.createElement('tr');tr.after(extra);
 const cell=extra.insertCell();cell.colSpan=tr.cells.length;cell.className='detail';
 const dl=document.createElement('dl');dl.className='facts';cell.append(dl);
 for(const [name,value] of [
   ['场次 ID',r.market_id],['处理结果',labels[r.status]],
   ...(r.rule_side?[
     ['指定方向',r.rule_side],['触发闭区间',band(r)],['历史概率','不适用'],['毛价差','不适用'],
     ['信号卖一 / 限价',r.limit??'—'],['后续卖一',r.offer??'—'],['成交价',filledPrice(r)],
     ['后续可交易',r.fill_trading==null?'—':r.fill_trading?'是':'否'],
     ['后续报价超龄',r.fill_stale==null?'—':r.fill_stale?'是':'否'],
     ['执行等待超时',r.wait_expired==null?'—':r.wait_expired?'是':'否'],
     ['检查到的超龄报价数',r.stale],['检查到的窗口报价数',r.window_quotes],
   ]:[
     ['累计上涨次数（平局各半）',r.up_halves==null?'—':r.up_halves/2],
     ['历史全部可知',dt(r.history_known_ms)],
   ]),
   ['可用决策报价数',r.usable],
   ['信号行情时间',dt(r.signal_source_ms)],['信号接收时间',dt(r.decision_ms)],
   ['信号首档数量',r.signal_size??'—'],['信号时余额',fmt(r.cash_at_signal,2)],
   ['场内延迟（毫秒）',r.delay_ms],['最早执行',dt(r.eligible_ms)],
   ['后续行情时间',dt(r.fill_source_ms)],['后续接收时间',dt(r.fill_check_ms)],
   ['后续首档数量',r.offer_size??'—'],['截止交易',dt(r.close_ms)],
   ['支出（USDT）',fmt(r.paid)],['费率（bp）',r.fee_bps],
   ['手续费份额',fmt(r.fee_shares,6)],['净份额',fmt(r.net_shares,6)],
   ['结算结果',r.outcome],['结果可知',dt(r.known_ms)],['场次资金可用',dt(r.credited_ms)],
   ['兑付（USDT）',fmt(r.payout)]
 ]){
   const item=document.createElement('div'),key=document.createElement('dt'),val=document.createElement('dd');
   key.textContent=name;val.textContent=value;item.append(key,val);dl.append(item);
 }
}
function show(){
 const body=el('audit');body.replaceChildren();
 for(const r of filtered.slice(page*25,page*25+25)){
   const tr=body.insertRow();
   const signal=r.rule_side?[r.rule_side,band(r),r.limit??'—',r.offer??'—',filledPrice(r)]:
    [fmt(r.p_up),r.side||'—',fmt(r.limit),fmt(r.edge),fmt(r.offer)];
   const fields=[dt(r.start_ms).slice(0,16),labels[r.status],...signal,r.outcome,fmt(r.pnl)];
   for(const v of fields)tr.insertCell().textContent=v;
   tr.lastElementChild.className=Number(r.pnl)>0?'pos':Number(r.pnl)<0?'neg':'';
   const button=document.createElement('button');button.textContent='展开';
   button.setAttribute('aria-expanded','false');button.onclick=()=>details(tr,r,button);
   tr.insertCell().append(button);
 }
 el('count').textContent=filtered.length+' 场 · '+(page+1)+' / '+Math.max(1,Math.ceil(filtered.length/25));
 el('prev').disabled=page===0;el('next').disabled=(page+1)*25>=filtered.length;
}
function filter(){
 const status=el('status').value,side=el('side').value,q=el('query').value.trim();
 filtered=rows.filter(r=>(!status||status===r.status)&&(!side||(r.rule_side||r.side)===side)&&
     (!q||dt(r.start_ms).includes(q)||String(r.market_id).includes(q)));
 page=0;show();
}
el('prev').onclick=()=>{page--;show()};el('next').onclick=()=>{page++;show()};
el('status').onchange=el('side').onchange=el('query').oninput=filter;
window.addEventListener('resize',draw);draw();show();
"""


def render(stage, run_id, spec, stats):
    source = {"synthetic": "合成测试", "scenario": "假设场景",
              "observed": "外部观测数据，未独立核实"}[spec.evidence]
    win = stats["win_rate_ex_flat"]
    cards = [
        ("最终现金 · USDT", f"{stats['final_cash']:,.2f}"),
        ("总收益率", f"{stats['return']:.3%}"),
        ("已实现最大回撤", f"{stats['realized_drawdown']:.3%}"),
        ("胜率 · 不含平局", "不可用" if win is None else f"{win:.2%}"),
        ("信号 / 场次", f"{stats['signals']} / {stats['rounds']}"),
        ("成交 · UP / DOWN", f"{stats['by_side'].get('UP', 0)} / {stats['by_side'].get('DOWN', 0)}"),
        ("费用折值 · USDT", f"{stats['fee_value']:,.4f}"),
        ("报价受限场次", str(stats["quote_limited_rounds"])),
    ]
    kpis = "".join(f'<div class="kpi"><span>{k}</span><strong>{v}</strong></div>' for k,v in cards)
    counts = "".join(f'<span class="pill">{LABELS[k]} {v}</span>'
                     for k, v in sorted(stats["status_counts"].items()))
    if isinstance(spec, PriceBandStudy):
        rule = (f"只买 {spec.side} · 卖一首次落在 [{spec.price_min:f}, {spec.price_max:f}]<br>"
                "区间只约束触发，成交不超过信号卖价。历史概率和毛价差不适用。")
        headers = "开始（UTC） 处理结果 方向 触发闭区间 信号卖价 后续卖价 成交价 结果 损益 详情"
    else:
        rule = f"最近 {spec.n} 场 · 平局各半 · 毛价差 ≥ {spec.min_edge}"
        headers = "开始（UTC） 处理结果 P(UP) 方向 信号卖价 毛价差 后续卖价 结果 损益 详情"
    columns = "".join(f"<th>{name}</th>" for name in headers.split())
    with (stage / "report.zh-CN.html").open("w", encoding="utf-8") as out:
        out.write(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BTC 5 分钟涨跌 · BFBT</title><style>{WORKBENCH_CSS}{_STYLE}</style>
<body class="pm"><main><header class="report-header"><div>
<p class="eyebrow">BFBT · PREDICTION MARKETS · {source}</p><h1>BTC 5 分钟涨跌</h1>
<div class="run-id">{run_id} · {spec.version}</div></div><div>{rule}<br>
初始 {spec.initial_cash} USDT · 每场预算 {spec.stake} USDT · 持有至结算</div></header>
<section class="kpis">{kpis}</section>
<section class="card"><div class="section-heading"><h2>已实现余额 · 按到账顺序</h2>
<span id="range"></span></div><canvas id="curve" data-start="{spec.initial_cash}"></canvas>
<p class="muted">回撤按每笔到账后的累计已实现盈亏计算，未计持有期间浮动。费用已从份额中扣除。
盘口快照只能估算成交。数据缺口可能改变首次触发点，缺失场次不作为输单。</p></section>
<section class="card"><h2>逐场决策与结算</h2>{counts}
<p class="muted">入场窗口为开场后 [{spec.window_start_ms}, {spec.window_end_ms}) 毫秒。
执行延迟为场内延迟加 {spec.latency_ms} 毫秒。报价最多滞后 {spec.max_age_ms} 毫秒，
从最早执行时刻起最多等待 {spec.max_wait_ms} 毫秒。展开单场查看报价、结算和全部 UTC 时间。</p>
<div class="controls"><select aria-label="结果" id="status"><option value="">全部状态</option></select>
<select aria-label="方向" id="side"><option value="">全部方向</option><option>UP</option><option>DOWN</option></select>
<input id="query" aria-label="查找场次" placeholder="场次 ID 或 UTC 时间"><span id="count"></span>
<button id="prev">上一页</button><button id="next">下一页</button></div>
<div class="scroll"><table><thead><tr>{columns}</tr></thead><tbody id="audit"></tbody></table></div>
</section></main><script type="application/json" id="labels">{json.dumps(LABELS)}</script>""")
        for name in ("rounds", "credits"):
            out.write(f'<script type="application/json" id="{name}">[')
            with (stage / f"{name}.jsonl").open(encoding="utf-8") as stream:
                for i, line in enumerate(stream):
                    if i:
                        out.write(",")
                    # Retain integer IDs above the browser's safe integer range.
                    row = json.loads(line)
                    row["market_id"] = str(row["market_id"])
                    out.write(json.dumps(row).replace("<", "\\u003c"))
            out.write("]</script>")
        out.write(f"<script>{_SCRIPT}</script></body></html>")
