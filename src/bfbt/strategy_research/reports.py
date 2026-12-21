"""Offline experiment comparison views over saved facts, never model or factor execution."""
from __future__ import annotations
import html
import json
import os
import math
from pathlib import Path
from statistics import median
from bfbt.reports.quick import json_for_html
from bfbt.reports.research_study import _page
from bfbt.strategy_research.allocation_reports import number
from bfbt.strategy_research.runtime import read_metadata, reference, verify_manifest, verify_native, write_json, publish_manifest
from bfbt.strategy_research.contracts import FileRef

VERSION="strategy-comparison-report/v3-workbench"
COLUMNS=("candidate","phase","status","net_return","sharpe","max_drawdown","turnover","fee","slippage","funding","downgrades","allocation_failures","max_weight_deviation","mean_target_gross","mean_target_volatility","mean_target_beta","actual_average_gross")
NUMERIC=set(COLUMNS[3:])
LABELS={"en":{"title":"Event strategy experiments","candidate":"Candidate","phase":"Phase","status":"Status","net_return":"Net return","sharpe":"Sharpe","max_drawdown":"Max drawdown","turnover":"Total turnover","fee":"Fee contribution","slippage":"Slippage contribution","funding":"Funding contribution","search":"Search rules, parameters, candidates…","audit":"Complete trades, positions and risk audit","sensitivity":"Parameter sensitivity (descriptive, not causal)","unavailable":"Unavailable","sealed":"Holdout not opened","source":"Frozen experiment and recorded facts"},
"zh-CN":{"title":"Event 策略参数实验","candidate":"候选","phase":"阶段","status":"状态","net_return":"净收益","sharpe":"夏普比率","max_drawdown":"最大回撤","turnover":"总换手","fee":"费用贡献","slippage":"滑点贡献","funding":"资金费贡献","search":"搜索规则、参数或候选…","audit":"完整交易、持仓和风险审计","sensitivity":"参数敏感性（描述统计，不表示因果）","unavailable":"不可用","sealed":"留出区间尚未打开","source":"冻结实验与已记录事实"}}
LABELS["en"].update(downgrades="Exposure downgrades",allocation_failures="Allocation failures",max_weight_deviation="Maximum actual/target weight deviation")
LABELS["zh-CN"].update(downgrades="敞口降档次数",allocation_failures="分配失败次数",max_weight_deviation="实际与目标最大权重偏离")
LABELS["en"].update(mean_target_gross="Mean target gross",mean_target_volatility="Mean estimated annual target volatility",mean_target_beta="Mean estimated target beta")
LABELS["zh-CN"].update(mean_target_gross="平均目标总敞口",mean_target_volatility="平均预计年化目标波动率",mean_target_beta="平均预计目标 Beta")
LABELS["en"]["actual_average_gross"]="Actual average gross exposure"
LABELS["zh-CN"]["actual_average_gross"]="实际平均总敞口"

def comparison_rows(summary):
    rows=[]
    for raw in summary["rows"]:
        m=raw.get("metrics") or {}; p=m.get("performance",{}); r=m.get("risk",{}); a=m.get("attribution",{})
        rows.append({"candidate":raw["candidate_id"][:12],"candidate_id":raw["candidate_id"],"phase":raw["phase"],"status":raw["status"],"template":raw["strategy"]["template"],
            "net_return":p.get("total_return"),"sharpe":p.get("sharpe_ratio"),"max_drawdown":p.get("max_drawdown"),"turnover":r.get("total_turnover"),
            "fee":a.get("fee_contribution"),"slippage":a.get("slippage_contribution"),"funding":a.get("funding_contribution"),
            "strategy":raw["strategy"],"trial":raw.get("trial"),"error":raw.get("error"),
            "downgrades":raw.get("allocation",{}).get("downgrades"),"allocation_failures":raw.get("allocation",{}).get("failures"),
            "max_weight_deviation":raw.get("allocation",{}).get("max_actual_weight_deviation"),
            **{k:raw.get("allocation",{}).get(k) for k in ("mean_target_gross","mean_target_volatility","mean_target_beta")},
            "actual_average_gross":r.get("average_gross_exposure")})
    return rows

def sensitivity(summary):
    output={}
    for key in summary["spec"]["grid"]:
        grouped={}
        for row in comparison_rows(summary):
            if row["phase"]!="validation" or row["net_return"] is None: continue
            value=row["strategy"]
            for field in key.split("."): value=value[field]
            grouped.setdefault(str(value),[]).append(row["net_return"])
        output[key]={key:{"n":len(values),"median":median(values),"min":min(values),"max":max(values)} for key,values in grouped.items()}
    return output

PERCENT={'net_return','max_drawdown','fee','slippage','funding','max_weight_deviation','mean_target_gross','mean_target_volatility','actual_average_gross','delta_return','delta_drawdown','delta_fee'}
GROUPS={'performance':('candidate','phase','status','net_return','sharpe','max_drawdown','turnover'),
        'risk':('candidate','phase','status','mean_target_gross','actual_average_gross','mean_target_volatility','mean_target_beta','downgrades','allocation_failures','max_weight_deviation'),
        'cost':('candidate','phase','status','net_return','fee','slippage','funding','turnover'),
        'increment':('candidate','phase','status','delta_return','delta_drawdown','delta_fee','delta_turnover')}
LABELS['zh-CN'].update(title='Event 策略方案对比',candidate='方案',template='策略模板',allocation='仓位分配',all='全部',
    performance='收益与回撤',risk='风险与敞口',cost='成本与换手',increment='相对等权',
    equal='同资格池等权',risk_only='风险分配',risk_cost='风险加成本分配',
    development='开发期',validation='验证期',succeeded='成功',failed='失败',blocked='阻断',
    delta_return='净收益变化',delta_drawdown='回撤变化',delta_fee='手续费贡献变化',delta_turnover='换手变化',
    previous='上一页',next='下一页',rows_per_page='每页行数',recorded='实验记录',candidates='候选方案',succeeded_count='成功记录',failed_count='未成功记录',
    scope='开发期与验证期分别比较；本页不打开留出区间，也不自动选出优胜方案。',
    missing='点击表头按原始数值排序；缺失指标显示不可用，并始终排在最后。',
    risk_note='目标风险与实际平均敞口分开显示；等权对照不强制优化器风险上限。',
    delta_note='同阶段相对等权变化＝本方案−等权。回撤使用带符号值；费用为带符号收益贡献，正差表示拖累减轻。敞口可能不同，请结合风险页查看。',
    audit='查看 Event 报告',evidence='实验设置与完整身份',no_baseline='该阶段没有成功的等权对照，增量指标不可用。')
LABELS['zh-CN'].update(periodic_rank='周期排名',conditional_fixed='条件入场与固定退出',conditional_trailing='条件入场与跟踪退出',buffered_rank='排名缓冲',cohort_rank='交错分组',equal_weight='等权',score_weight='分数加权',fixed_notional='固定名义金额',equity_fraction='权益比例')
LABELS['en'].update(title='Event strategy comparison',candidate='Allocation / candidate',template='Strategy template',allocation='Allocation',all='All',
    performance='Return & drawdown',risk='Risk & exposure',cost='Cost & turnover',increment='Versus equal weight',
    equal='Same-eligibility equal weight',risk_only='Risk allocation',risk_cost='Risk + cost allocation',
    development='Development',validation='Validation',succeeded='Succeeded',failed='Failed',blocked='Blocked',
    delta_return='Return change',delta_drawdown='Drawdown change',delta_fee='Fee contribution change',delta_turnover='Turnover change',
    previous='Previous',next='Next',rows_per_page='Rows per page',recorded='Experiment records',candidates='Candidates',succeeded_count='Succeeded records',failed_count='Other records',
    scope='Compare development and validation separately. This view does not open holdout or automatically select a winner.',
    missing='Click headers to sort using recorded precision. Missing metrics are unavailable and always sort last.',
    risk_note='Target risk and actual average exposure are separate. Equal weight does not enforce optimizer risk limits.',
    delta_note='Within-phase change = candidate minus equal weight. Drawdown and cost contributions are signed; a positive fee delta means less drag. Exposure may differ: inspect the risk view.',
    audit='Open Event report',evidence='Experiment settings and exact identities',no_baseline='No successful equal-weight control in this phase; changes are unavailable.')

COMPARISON_STYLE='''<style>
pre{white-space:pre-wrap;overflow-wrap:anywhere}p{overflow-wrap:anywhere}.panel{min-width:0}input{min-width:0;max-width:100%}
.comparison-kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:16px}.comparison-kpis div{padding:16px;border:1px solid var(--line);border-radius:12px;background:var(--panel)}.comparison-kpis span{display:block;color:var(--muted);font-size:12px}.comparison-kpis strong{font-size:25px}
.comparison-filters{display:flex;flex-wrap:wrap;gap:12px;align-items:end;margin:18px 0}.comparison-filters label{display:grid;gap:5px;flex:1 1 145px;color:var(--muted);font-size:12px}.comparison-filters input{width:100%}.comparison-filters .search{flex:2 1 260px}.comparison-filters select{width:100%;min-width:0}
.metric-tabs{display:flex;flex-wrap:wrap;gap:8px;padding:8px 0 16px}.metric-tabs button,.comparison-pager button{border:1px solid var(--line);border-radius:8px;background:var(--panel);padding:9px 14px;color:var(--ink);cursor:pointer}.metric-tabs button[aria-selected=true]{background:var(--accent);color:white;border-color:var(--accent)}.comparison-pager{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-top:16px}.comparison-pager button:disabled{opacity:.45;cursor:default}
#trials th{font-weight:600}#trials th button{border:0;background:none;color:inherit;font:inherit;padding:0;cursor:pointer}#trials td:first-child{font-weight:650}#trials td .candidate-id{display:block;font:11px monospace;color:var(--muted);margin-top:3px}.status-badge{display:inline-block;border-radius:6px;padding:3px 8px;background:#edf4f0;color:#23614b}.status-badge.failed,.status-badge.blocked{background:#fff0e2;color:#975317}.comparison-facts{margin-top:12px}.comparison-lang{text-align:right;margin-bottom:12px}
@media(max-width:650px){main{padding:0 12px;margin:12px auto}.panel,header{padding:16px}.comparison-kpis{grid-template-columns:repeat(2,minmax(0,1fr))}.comparison-kpis strong{font-size:22px}.comparison-filters .search{flex-basis:100%}.metric-tabs button{flex:1 1 40%;padding:9px}.comparison-filters label{flex-basis:120px}}
</style>'''

SCRIPT=r"""
(function(){
'use strict';const D=JSON.parse(document.getElementById('experiment-data').textContent),text=D.text,numeric=new Set(D.numeric),percent=new Set(D.percent);
let view='performance',order=null,asc=false,page=0;const table=document.getElementById('trials'),body=table.tBodies[0],q=document.getElementById('q');let filtered=[];
const $=id=>document.getElementById(id),label=r=>text[r.allocation_label]||r.allocation_label;
function format(v,k){if(v==null||typeof v==='number'&&!Number.isFinite(v))return text.unavailable;if(percent.has(k))return (v*100).toFixed(3)+'%';return typeof v==='number'?Number(v.toPrecision(5)).toString():(text[v]||String(v))}
function draw(){const columns=D.groups[view];const head=table.tHead.rows[0];head.replaceChildren();for(const k of columns){const th=document.createElement('th'),b=document.createElement('button');b.type='button';b.dataset.column=k;b.textContent=text[k];th.setAttribute('aria-sort',order===k?(asc?'ascending':'descending'):'none');if(numeric.has(k))th.dataset.type='number';b.onclick=()=>{asc=order===k?!asc:true;order=k;apply(false)};th.append(b);head.append(th)}const size=Number($('page-size').value),pages=Math.max(1,Math.ceil(filtered.length/size));page=Math.max(0,Math.min(page,pages-1));body.replaceChildren();for(const r of filtered.slice(page*size,(page+1)*size)){const tr=document.createElement('tr');tr.dataset.candidate=r.candidate_id;for(const k of columns){const td=document.createElement('td');if(k==='candidate'){const title=document.createElement(r.native_report?'a':'span');title.textContent=label(r);title.title=r.candidate_id;if(r.native_report)title.href=r.native_report;td.append(title);const id=document.createElement('span');id.className='candidate-id';id.textContent=r.candidate;td.append(id)}else if(k==='status'){const badge=document.createElement('span');badge.className='status-badge '+r.status;badge.textContent=format(r[k],k);td.append(badge)}else{td.textContent=format(r[k],k);if(numeric.has(k))td.className='num';td.title=r[k]==null?text.unavailable:String(r[k])}tr.append(td)}if(r.error)tr.title=typeof r.error==='string'?r.error:JSON.stringify(r.error);body.append(tr)}$('count').textContent=filtered.length+' / '+D.rows.length;$('page-number').textContent=(page+1)+' / '+pages;$('previous').disabled=page===0;$('next').disabled=page===pages-1;for(const b of document.querySelectorAll('[data-metric-view]'))b.setAttribute('aria-selected',String(b.dataset.metricView===view));$('metric-note').textContent=view==='increment'?text.delta_note:view==='risk'?text.risk_note:text.missing;}
function apply(reset=true){const words=q.value.toLowerCase().trim().split(/\s+/).filter(Boolean);filtered=D.rows.filter(r=>words.every(w=>(JSON.stringify(r)+' '+label(r)+' '+format(r.phase,'phase')+' '+format(r.status,'status')).toLowerCase().includes(w))&&['phase','status','template','allocation'].every(k=>!$(k).value||(k==='allocation'?r.allocation_label:r[k])===$(k).value)&&[...document.querySelectorAll('[data-parameter]')].every(e=>{if(!e.value)return true;let v=r.strategy;for(const p of e.dataset.parameter.split('.'))v=v[p];return typeof v==='number'?v===Number(e.value):JSON.stringify(v)===e.value}));if(order)filtered.sort((a,b)=>{const x=a[order],y=b[order],mx=x==null||typeof x==='number'&&!Number.isFinite(x),my=y==null||typeof y==='number'&&!Number.isFinite(y);if(mx!==my)return mx?1:-1;if(mx)return 0;const d=numeric.has(order)?x-y:(order==='candidate'?label(a).localeCompare(label(b)):String(x).localeCompare(String(y)));return asc?d:-d});if(reset)page=0;draw()}
q.oninput=()=>apply();for(const k of ['phase','status','template','allocation'])$(k).onchange=()=>apply();for(const e of document.querySelectorAll('[data-parameter]'))e.onchange=()=>apply();for(const b of document.querySelectorAll('[data-metric-view]'))b.onclick=()=>{view=b.dataset.metricView;draw()};$('previous').onclick=()=>{page--;draw()};$('next').onclick=()=>{page++;draw()};$('page-size').onchange=()=>{page=0;draw()};apply();
}());
"""


def write_experiment_report(summary,root,*,native_reports=None):
    rows=comparison_rows(summary)
    for r in rows:
        a=r['strategy']['allocation'];mode=a['mode']
        r['allocation_label']='equal' if mode=='risk_equal_weight' else ('risk_cost' if a['optimizer']['cost_weight'] else 'risk_only') if mode=='risk_optimized' else mode
        for k in NUMERIC:
            if isinstance(r.get(k),(int,float)) and not math.isfinite(r[k]):r[k]=None
    # A non-unique control is ambiguous: do not silently pick one of several baselines.
    controls={phase:[r for r in rows if r['phase']==phase and r['strategy']['allocation']['mode']=='risk_equal_weight' and r['status']=='succeeded'] for phase in {r['phase'] for r in rows}}
    baselines={phase:values[0] for phase,values in controls.items() if len(values)==1}
    deltas=[]
    for r in rows:
        base=baselines.get(r['phase'])
        diff={k:r[k]-base[k] if base and r[k] is not None and base[k] is not None else None for k in ('net_return','max_drawdown','fee','slippage','turnover')}
        r.update(delta_return=diff['net_return'],delta_drawdown=diff['max_drawdown'],delta_fee=diff['fee'],delta_turnover=diff['turnover'])
        if base:deltas.append({'candidate':r['candidate_id'],'phase':r['phase'],'baseline':base['candidate_id'],**diff})
    write_json(root/'comparison.json',{'version':VERSION,'rows':rows,'sensitivity':sensitivity(summary),'baseline_deltas':deltas},immutable=True)
    for lang,text in LABELS.items():
        local_rows=[]
        for r in rows:
            row=dict(r);row['native_report']=None
            if r.get('trial'):
                trial=read_metadata(Path(r['trial']['path']))
                report_root=(native_reports or {}).get(r['trial']['path'],Path(trial['native_manifest']['path']).parent)
                row['native_report']=os.path.relpath(report_root/f'report.{lang}.html',root)
            local_rows.append(row)
        controls=f'<label class="search">{text["search"]}<input id="q" aria-label="{text["search"]}" placeholder="{text["search"]}"></label>'
        for key in ('phase','status','template','allocation'):
            values={r['allocation_label'] if key=='allocation' else r[key] for r in rows}
            options=''.join(f'<option value="{html.escape(v,quote=True)}">{html.escape(text.get(v,v))}</option>' for v in sorted(values))
            controls+=f'<label>{text[key]}<select id="{key}"><option value="">{text["all"]}</option>{options}</select></label>'
        for key,values in sorted(summary['spec']['grid'].items()):
            options=''.join(f'<option value="{html.escape(json.dumps(v),quote=True)}">{html.escape(str(v))}</option>' for v in values)
            controls+=f'<label>{html.escape(key)}<select data-parameter="{html.escape(key,quote=True)}"><option value="">{text["all"]}</option>{options}</select></label>'
        groups=dict(GROUPS)
        if not any(r['strategy']['allocation'].get('optimizer') is not None for r in rows):groups.pop('risk');groups.pop('increment')
        tabs=''.join(f'<button type="button" role="tab" aria-selected="{str(k=="performance").lower()}" data-metric-view="{k}">{text[k]}</button>' for k in groups)
        cards=''.join(f'<div><span>{text[k]}</span><strong>{v}</strong></div>' for k,v in [('candidates',len({r['candidate_id'] for r in rows})),('recorded',len(rows)),('succeeded_count',sum(r['status']=='succeeded' for r in rows)),('failed_count',sum(r['status']!='succeeded' for r in rows))])
        headers=''.join(f'<th>{text[k]}</th>' for k in groups['performance'])
        initial=''.join('<tr>'+''.join('<td>'+html.escape(text.get(r[k],str(r[k])) if isinstance(r[k],str) else number(r[k],percent=k in PERCENT,unknown=text['unavailable']))+'</td>' for k in groups['performance'])+'</tr>' for r in rows[:100])
        contract=html.escape(json.dumps({k:v for k,v in summary.items() if k!='rows'},ensure_ascii=False,sort_keys=True,indent=2))
        audit_links=''.join('<p><a href="'+html.escape(os.path.relpath(Path(r['trial']['path']).parent/'rule_events.parquet',root),quote=True)+'">'+html.escape(r['candidate']+' / '+r['phase'])+' · Rule events / 规则审计</a></p>' for r in rows if r.get('trial'))
        identities=html.escape(json.dumps([{'candidate_id':r['candidate_id'],'strategy':r['strategy'],'error':r['error']} for r in rows],ensure_ascii=False,indent=2))
        sensitivity_view=''
        if sensitivity(summary):
            from bfbt.strategy_research.allocation_reports import table
            sensitivity_view='<h2>'+text['sensitivity']+'</h2>'+table(['Parameter / 参数','Value / 值','n','Median / 中位数','Min / 最小','Max / 最大'],[(k,v,stats['n'],number(stats['median'],percent=True),number(stats['min'],percent=True),number(stats['max'],percent=True)) for k,values in sensitivity(summary).items() for v,stats in values.items()])
        nav='<nav class="comparison-lang"><a href="report.en.html">English</a> · <a href="report.zh-CN.html">中文</a></nav>'
        body=COMPARISON_STYLE+nav+f'''<section class="panel"><div class="comparison-kpis">{cards}</div><p class="legend">{text['scope']}</p><div class="comparison-filters">{controls}</div><nav class="metric-tabs" role="tablist">{tabs}</nav><p id="metric-note" class="muted">{text['missing']}</p><p id="count" role="status" aria-live="polite"></p><div class="table-wrap"><table id="trials"><thead><tr>{headers}</tr></thead><tbody>{initial}</tbody></table></div><div class="comparison-pager"><button id="previous" type="button">{text['previous']}</button><span id="page-number"></span><button id="next" type="button">{text['next']}</button><label>{text['rows_per_page']} <select id="page-size"><option>25</option><option selected>100</option><option>250</option></select></label></div></section><section class="panel comparison-facts">{sensitivity_view}<details><summary>{text['evidence']}</summary><pre>{contract}</pre><pre>{identities}</pre>{audit_links}</details><p>{VERSION}</p></section>'''
        numeric=NUMERIC|{'delta_return','delta_drawdown','delta_fee','delta_turnover'}
        payload=json_for_html({'rows':local_rows,'groups':groups,'numeric':sorted(numeric),'percent':sorted(PERCENT),'text':text})
        script=f'<script id="experiment-data" type="application/json">{payload}</script><script>{SCRIPT}</script>'
        (root/f'report.{lang}.html').write_text(_page(text['title'],'BFBT · EVENT RESEARCH',body,script=script,language=lang))
    (root/'report.html').write_text((root/'report.en.html').read_text())


def rebuild_report(ctx,experiment_ref,*,name,allow_write=False):
    if not allow_write: raise PermissionError("report rebuild requires write authorization")
    summary=verify_manifest(ctx,experiment_ref)
    if summary.get("version") in {"strategy-trial/v1","strategy-review/v1","strategy-confirmation-report/v1"}:
        return _rebuild_allocation(ctx,experiment_ref,summary,name)
    if summary.get("version")!="strategy-experiment/v1": raise ValueError("saved experiment required")
    for row in summary["rows"]:
        if row.get("trial"):
            trial=verify_manifest(ctx,FileRef.model_validate(row["trial"]))
            verify_native(ctx,FileRef.model_validate(trial["native_manifest"]))
    root=ctx.output("reports/"+name)
    with ctx.writer():
        root.mkdir(parents=True,exist_ok=False)
        from bfbt.reports.renderer import render_report_from_artifacts
        native_reports={}
        for row in summary['rows']:
            if not row.get('trial') or row['trial']['path'] in native_reports:continue
            trial=read_metadata(Path(row['trial']['path']))
            output=root/'events'/trial['native_run_id']
            if not output.exists():
                render_report_from_artifacts(Path(trial['native_manifest']['path']).parent,output_path=output/'report.html')
            native_reports[row['trial']['path']]=output
        write_experiment_report(summary,root,native_reports=native_reports)
        publish_manifest(root,{"version":"strategy-derived-report/v1","source":experiment_ref.model_dump(mode="json"),"report_version":VERSION})
    return reference(root/"manifest.json")


def _rebuild_allocation(ctx,ref,value,name):
    from bfbt.strategy_research.allocation_reports import review
    from bfbt.reports.renderer import render_report_from_artifacts
    root=ctx.output("reports/"+name)
    kind=value["version"]
    if kind=="strategy-trial/v1":
        if "risk_history" not in value:raise ValueError("trial has no saved risk allocation evidence")
        native=FileRef.model_validate(value["native_manifest"]);verify_native(ctx,native)
    elif kind=="strategy-confirmation-report/v1":
        trial=verify_manifest(ctx,FileRef.model_validate(value["trial"]))
        native=FileRef.model_validate(trial["native_manifest"]);verify_native(ctx,native)
    with ctx.writer():
        if kind=='strategy-review/v1':review(read_metadata(Path(ref.path).parent/'sheet.json'),root)
        else:
            root.mkdir(parents=True,exist_ok=False)
            render_report_from_artifacts(Path(native.path).parent,output_path=root/'report.html',
                confirmation_outcome=value['outcome'] if kind=='strategy-confirmation-report/v1' else None)
        publish_manifest(root,{"version":"allocation-derived-report/v1","source":ref.model_dump(mode="json"),"report_version":VERSION})
    return reference(root/"manifest.json")


def explain(ctx,ref):
    value=verify_manifest(ctx,ref)
    kind=value["version"]
    if kind=="strategy-experiment/v1":
        return {"version":kind,"status":value["status"],"rows":comparison_rows(value),"sensitivity":sensitivity(value),
            "holdout_status":value["holdout_status"],"basis":"Development and validation Event evidence; no automatic candidate selection or independent confirmation"}
    if kind=="strategy-confirmation-report/v1":return {"version":kind,"outcome":value["outcome"],"source":ref.model_dump(mode="json")}
    if kind=="strategy-review/v1":return {"version":kind,"sheet":read_metadata(Path(ref.path).parent/"sheet.json"),"basis":"Frozen plan; no performance claim"}
    if kind!="strategy-trial/v1":raise ValueError("explanation requires a saved strategy trial or experiment")
    import polars as pl
    native=FileRef.model_validate(value["native_manifest"]);verify_native(ctx,native)
    tables=Path(native.path).parent/"tables"
    def counts(file,key):
        frame=pl.scan_parquet(file)
        if key=="reason" and "risk_history" in value:
            frame=frame.filter(~pl.col("action").str.starts_with("allocation_"))
        return frame.group_by(key).len().sort(key).collect(engine="streaming").to_dicts()
    return {"version":kind,"status":value["status"],"purpose":value["purpose"],"strategy":value["strategy"],"metrics":value["metrics"],
        "allocation":value.get("allocation"),"allocation_report":value.get("allocation_report"),
        "rule_reasons":counts(Path(ref.path).parent/"rule_events.parquet","reason"),
        "instruction_reasons":counts(tables/"position_instructions.parquet","reason_code"),
        "risk_events":counts(tables/"risk_events.parquet","event_type"),
        "native_run_id":value["native_run_id"],"basis":"Actual rule requests, native instruction constraints and risk events; frequencies explain recorded mechanics, not causal profitability; no live permission"}


def allocation_decision(ctx,trial_ref,at):
    from bfbt.config.common import as_utc
    import polars as pl
    at=as_utc(at)
    trial=verify_manifest(ctx,trial_ref)
    if trial.get("version")!="strategy-trial/v1" or "risk_history" not in trial:
        raise ValueError("saved allocation trial required")
    native=FileRef.model_validate(trial["native_manifest"]);verify_native(ctx,native)
    path=Path(native.path).parent/"tables/strategy_events.parquet"
    frame=pl.scan_parquet(path).filter((pl.col("decision_time")==at)&pl.col("action").is_in(
        ["allocation_decision","allocation_execution","allocation_actual"])).select("timestamp","action","reason").limit(4).collect(engine="streaming")
    if frame.height>3:raise ValueError("allocation decision evidence row bound exceeded")
    if not frame.height:raise ValueError("no allocation decision at the exact requested time")
    return {"version":"allocation-decision-evidence/v1","decision_time":at.isoformat(),"native_run_id":trial["native_run_id"],
        "events":[{"timestamp":r["timestamp"].isoformat(),"action":r["action"],"details":json.loads(r["reason"])} for r in frame.to_dicts()],
        "source":reference(path).model_dump(mode="json"),"limitation":"Recorded mechanics explain allocation, not causal profitability"}
