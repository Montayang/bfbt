"""Human allocation evidence, streamed from saved Event audits; no numerical model imports."""
import html
import json
import math
import shutil
from contextlib import ExitStack
from pathlib import Path
import pyarrow.parquet as pq
from bfbt.reports.research_study import _page as _base_page
from bfbt.strategy_research.runtime import write_json

VERSION="risk-allocation-report/v2-inline"


def _page(title,eyebrow,body,*,script="",language="zh-CN",language_stem="report"):
    navigation=f'<nav style="text-align:right"><a href="{esc(language_stem)}.en.html">English</a> · <a href="{esc(language_stem)}.zh-CN.html">中文</a></nav>'
    style='<style>pre{white-space:pre-wrap;overflow-wrap:anywhere;max-width:100%}.panel{min-width:0}input{min-width:0;max-width:100%}p{overflow-wrap:anywhere}</style>'
    return _base_page(title,eyebrow,style+navigation+body,script=script,language=language)
TEXT={"en":{"review":"Strategy review sheet","allocation":"Allocation and risk","decision":"Decision time","status":"Status",
    "tier":"Exposure tier","volatility":"Estimated annual volatility","beta":"Benchmark beta","cost":"Estimated transaction cost / equity",
    "actual":"Actual holdings versus frozen target","source":"Frozen rules and evidence","unknown":"Unavailable",
    "note":"Estimated risk is not a guarantee. Actual fills, fees, funding and pending exits belong to Event.",
    "search":"Search decision, status, symbol or reason","before":"Before","target":"Frozen target","after":"Actual close",
    "symbol":"Symbol","reason":"Reason","model":"Risk input and model","confirmation":"Independent confirmation",
    "condition":"Condition","passed":"Passed","value":"Observed","limit":"Frozen limit"},
"zh-CN":{"review":"策略审阅单","allocation":"仓位分配与风险","decision":"决策时间","status":"状态",
    "tier":"敞口档位","volatility":"预计年化波动率","beta":"基准 Beta","cost":"预计交易成本／权益",
    "actual":"实际持仓与冻结目标对照","source":"冻结规则与证据","unknown":"不可用",
    "note":"估计风险不构成保证；实际成交、费用、资金费及待退出事实以 Event 为准。",
    "search":"搜索决策、状态、币种或原因","before":"调仓前","target":"冻结目标","after":"实际收盘持仓",
    "symbol":"币种","reason":"原因","model":"风险输入与估计","confirmation":"独立确认",
    "condition":"验收条件","passed":"满足","value":"实际观测","limit":"冻结限制"}}


def esc(v):return html.escape(str(v),quote=True)


def number(v,*,percent=False,unknown="Unavailable / 不可用"):
    if v is None or not isinstance(v,(int,float)) or not math.isfinite(v):return unknown
    return f"{v*100:.4f}%" if percent else f"{v:.7g}"


def summary_labels(lang):
    if lang=="zh-CN":return {"decisions":"分配决策次数","actual_observations":"实际执行后观测次数","downgrades":"敞口降档次数",
        "failures":"分配失败次数","estimated_cost_total":"预计交易成本占权益比例之和","cost_known_decisions":"成本可估计的决策次数",
        "max_actual_weight_deviation":"实际与目标最大权重偏离","unknown_actual_risk":"实际风险无法估计次数",
        "mean_target_volatility":"平均预计年化目标波动率","mean_target_beta":"平均预计目标 Beta","mean_target_gross":"平均目标总敞口"}
    return {"decisions":"Allocation decisions","actual_observations":"Post-execution observations","downgrades":"Exposure downgrades",
        "failures":"Allocation failures","estimated_cost_total":"Sum of estimated cost/equity fractions","cost_known_decisions":"Decisions with cost estimates",
        "max_actual_weight_deviation":"Maximum actual/target weight deviation","unknown_actual_risk":"Unknown actual risk observations",
        "mean_target_volatility":"Mean estimated annual target volatility","mean_target_beta":"Mean estimated target beta","mean_target_gross":"Mean target gross exposure"}


def table(headers,rows):
    def display(v):
        return "Unavailable / 不可用" if v is None or isinstance(v,float) and not math.isfinite(v) else v
    return '<div class="table-wrap"><table><thead><tr>'+''.join('<th>'+esc(h)+'</th>' for h in headers)+'</tr></thead><tbody>'+''.join(
        '<tr>'+''.join('<td>'+esc(display(v))+'</td>' for v in row)+'</tr>' for row in rows)+'</tbody></table></div>'


def review(sheet,root,*,previous=None):
    root.mkdir(parents=True,exist_ok=False)
    write_json(root/"sheet.json",sheet,immutable=True)
    changes={k:{"before":previous.get(k),"after":v} for k,v in sheet.items() if previous is not None and previous.get(k)!=v}
    write_json(root/"changes.json",changes,immutable=True)
    for lang,t in TEXT.items():
        body=f'<section class="panel"><h2>{esc(sheet["title"])}</h2><p>{esc(sheet["user_text"])}</p><p>{t["note"]}</p>'
        body+='<p>Plan only; no backtest result. / 仅为计划，尚非回测结果。</p>'
        zh=lang=="zh-CN"
        clock=sheet.get("decision_offset_seconds",0)
        if sheet["rebalance"]=="1d":clock=f'UTC {clock//3600:02d}:{clock//60%60:02d}'
        else:clock=f'{sheet["rebalance"]}; UTC epoch + {clock}s'
        sides={"long":"只做多 / Long only","short":"只做空 / Short only","long_short":"多空 / Long-short"}
        rule=sheet["entry"]
        body+=table([t["condition"],t["limit"]],[
            ("交易方向" if zh else "Trading direction",sides[sheet["side"]]),
            ("入场范围" if zh else "Entry selection",f'{rule["operator"]}: {rule["threshold"]*100:g}%' if rule["unit"]=="quantile" else f'{rule["threshold"]} {rule["unit"]}'),
            ("最多持仓币数" if zh else "Position capacity",sheet["allocation"]["max_positions"]),
            ("决策时钟" if zh else "Decision clock",clock),
            ("最早执行" if zh else "Earliest execution",f'{sheet["signal_delay_bars"]} base bar(s) later / 基础K线后'),
            ("预测期限" if zh else "Signal horizon",sheet["horizon"]),
            ("单边手续费加滑点" if zh else "One-way fees and slippage",f'{sheet["cost_bps_one_way"]} bp'),
            ("每日换手保守上界" if zh else "Conservative daily turnover bound",number(sheet["turnover_upper_bound_per_day"])),
            ("每日成本保守上界／权益" if zh else "Conservative daily cost bound / equity",number(sheet["estimated_cost_upper_bound_per_day"],percent=True)),
            ("待澄清事项" if zh else "Unresolved choices",json.dumps(sheet["unresolved"],ensure_ascii=False))])
        risk=sheet.get("risk_allocation")
        if risk:
            p=risk["policy"]
            body+=f'<h2>{t["allocation"]}</h2><p>'+('分数用于选币；在硬约束内降低估计风险与交易成本。' if zh else 'Scores select symbols; allocation balances estimated risk and transaction costs within hard limits.')+'</p>'
            body+=table([t["condition"],t["limit"]],[
                ("风险历史窗口" if zh else "Risk history window",f'{p["lookback_days"]} days / 天'),
                ("市场基准" if zh else "Market benchmark",p["benchmark"]),
                ("正常总名义敞口" if zh else "Normal gross notional / equity",number(p["gross"],percent=True)),
                ("单币绝对仓位范围" if zh else "Absolute symbol weight bounds",f'{p["min_weight"]*100:g}%–{p["max_weight"]*100:g}%'),
                (t["volatility"],number(p["max_volatility"],percent=True)),(t["beta"],f'±{p["max_beta"]:g}'),
                ("敞口降档顺序" if zh else "Exposure tiers",' → '.join(f'{v*100:g}%' for v in p["tiers"])),
                ("成本偏好权重" if zh else "Cost preference",p["cost_weight"]),
                ("成本评分尺度／权益" if zh else "Cost score scale / equity",number(p["cost_scale"],percent=True)),
                ("风险数据资格" if zh else "Risk input qualification",risk.get("history_qualification")),
                ("历史覆盖范围（不等于逐币完整）" if zh else "History extent (not per-symbol completeness)",risk.get("history_coverage"))])
            body+='<p>'+('可以在调仓时重配；风险退出优先。仅证明无解时降档，其他错误禁止增加风险。未成交退出继续占用资金。等权对照共用资格池，但不强制风险约束。' if zh else 'Periodic reallocation; native exits take precedence. Only proven infeasibility changes tiers; other failures prohibit new risk. Unfilled exits remain held. Equal-weight control shares eligibility but does not enforce optimizer risk limits.')+'</p>'
        if previous is not None:
            body+='<h2>Changes / 修改对照</h2>'+table(["Field / 字段",t["before"],t["target"]],[(k,json.dumps(v["before"],ensure_ascii=False),json.dumps(v["after"],ensure_ascii=False)) for k,v in changes.items()])
        body+='<details><summary>'+t["source"]+'</summary><pre>'+esc(json.dumps(sheet,ensure_ascii=False,indent=2))+'</pre></details></section><a href="sheet.json">JSON</a>'
        (root/f'report.{lang}.html').write_text(_page(t["review"],"FROZEN RESEARCH PLAN",body,language=lang))
    (root/"report.html").write_text((root/"report.en.html").read_text())


def _detail_html(item,lang):
    t=TEXT[lang]
    decision=item["decision"];out=decision["outcome"];model=decision.get("risk_model") or {}
    actual=item.get("actual",{}).get("actual",{})
    target=decision["target"];before=decision["current"]
    body=f'<section class="allocation-detail-body"><h3>{esc(item["at"])}</h3>'
    body+=table([t["condition"],t["value"]],[(t["status"],out["status"]),(t["reason"],out.get("reason","")),
        (t["tier"],number(out.get("tier"),percent=True)),(t["volatility"],number(out.get("risk",{}).get("volatility"),percent=True)),
        (t["beta"],number(out.get("risk",{}).get("beta"))),(t["cost"],number(out.get("estimated_cost"),percent=True))])
    symbols=sorted(set(before)|set(target)|set(actual))
    body+=f'<h2>{t["actual"]}</h2>'+table([t["symbol"],t["before"],t["target"],t["after"],t["reason"]],
        [(s,number(before.get(s,0),percent=True),number(target.get(s,0),percent=True),
          number(actual.get(s,0) if "actual" in item else None,percent=True),
          "Requested exit / 请求退出" if target.get(s,0)==0 else "Frozen allocation / 冻结分配") for s in symbols])
    if out.get("attempts"):
        body+='<h3>Exposure tier decisions / 敞口档位决策</h3>'+table([t["tier"],t["status"],t["reason"]],
            [(number(a["tier"],percent=True),a["status"],a.get("reason","")) for a in out["attempts"]])
    if "margin_budget" in out:
        body+='<h3>Account budget / 账户预算</h3>'+table([t["condition"],t["value"]],
            [("Available margin fraction / 可用保证金比例",number(out["margin_budget"],percent=True)),
             ("Estimated target margin plus transaction cost / 预计目标保证金与交易成本",number(out["estimated_margin_and_cost"],percent=True))])
    if out.get("constraint_slack"):
        limits=decision.get("limits",{})
        body+='<h3>Constraint headroom / 距离约束上限的余量</h3>'+table([t["condition"],t["limit"],"Headroom / 余量"],
            [(t["volatility"],number(limits.get("max_volatility"),percent=True),number(out["constraint_slack"]["volatility"],percent=True)),
             (t["beta"],number(limits.get("max_beta")),number(out["constraint_slack"]["beta"]))])
    if "actual" in item:
        actual_info=item["actual"]
        body+='<h3>Estimated risk on actual holdings / 实际持仓对应的估计风险</h3>'+table([t["condition"],t["value"]],
            [(t["status"],actual_info["estimated_risk_on_actual"]["status"]),
             (t["volatility"],number(actual_info["estimated_risk_on_actual"]["volatility"],percent=True)),
             (t["beta"],number(actual_info["estimated_risk_on_actual"]["beta"])),
             ("Pending exits / 待退出",actual_info["pending_exits"])])
        if actual_info.get("fill_bar_costs") is not None:
            costs=actual_info["fill_bar_costs"]
            body+='<h3>Actual execution-bar costs / 实际执行K线成本</h3>'+table([t["condition"],t["value"]],
                [("Fee amount / 手续费金额",number(costs["fee"])),("Slippage amount / 滑点金额",number(costs["slippage"])),
                 ("Funding cashflow / 资金费现金流",number(costs["funding_cashflow"]))])
            body+='<p>Includes all native fills in this bar, including risk exits; funding is separate. / 包含本根K线所有原生成交及风险退出，资金费单独列示。</p>'
    body+=f'<h2>{t["model"]}</h2>'+table([t["condition"],t["value"]],[(k,v) for k,v in model.items() if k not in {"annual_covariance","beta","annual_volatility","symbols"}])
    if model.get("symbols"):
        body+=table([t["symbol"],t["volatility"],t["beta"]],[(s,number(v,percent=True),number(b)) for s,v,b in zip(model["symbols"],model["annual_volatility"],model["beta"])])
    body+=f'<details><summary>{t["source"]}</summary><pre>{esc(json.dumps(item,ensure_ascii=False,indent=2))}</pre></details></section>'
    return body


def allocation_views(events_path,root):
    """Stream complete evidence to inline fragments, one decision at a time.

    At most two outstanding decisions are held in Python. The final Event HTML embeds
    every decision as inert JSON; the browser parses/renders only its selected detail.
    No external fetch, decision HTML pages or navigation away from Event is required.
    """
    from bfbt.reports.quick import json_for_html
    root.mkdir(parents=True,exist_ok=False)
    pending={};count=0;stats={"decisions":0,"actual_observations":0,"downgrades":0,"failures":0,"estimated_cost_total":0.,"cost_known_decisions":0,"max_actual_weight_deviation":0.,"unknown_actual_risk":0}
    risk_sum={"volatility":0.,"beta":0.,"gross":0.};risk_count=0
    with ExitStack() as stack:
        streams={lang:stack.enter_context((root/f'decisions.{lang}.part').open('w')) for lang in TEXT}
        def finish(at,item):
            nonlocal count
            count+=1
            out=item['decision']['outcome'];risk=out.get('risk',{})
            meta={'at':at,'status':out['status'],'tier':out.get('tier'),'volatility':risk.get('volatility'),
                  'beta':risk.get('beta'),'cost':out.get('estimated_cost')}
            search=' '.join(decision_symbols(item))+' '+out.get('reason','')
            for lang,stream in streams.items():
                attrs=' '.join(f'data-{k}="{esc(v) if v is not None else ""}"' for k,v in meta.items())
                stream.write(f'<script type="application/json" class="allocation-record" {attrs} data-search="{esc(search)}">'
                             +json_for_html({'html':_detail_html(item,lang)})+'</script>\n')
        for batch in pq.ParquetFile(events_path).iter_batches(batch_size=1,columns=["decision_time","action","reason"]):
            row=batch.to_pylist()[0];action=row["action"]
            if action not in {"allocation_decision","allocation_execution","allocation_actual"}:continue
            at=row["decision_time"].isoformat();value=json.loads(row["reason"])
            if action=="allocation_decision":
                pending[at]={"at":at,"decision":value};out=value["outcome"]
                stats["decisions"]+=1;stats["downgrades"]+=int(out.get("tier",1)<1)
                stats["failures"]+=int(out["status"] not in {"optimal","baseline"})
                stats["estimated_cost_total"]+=out.get("estimated_cost",0.)
                stats["cost_known_decisions"]+=int("estimated_cost" in out)
                if "risk" in out:
                    risk_count+=1
                    for k in risk_sum:risk_sum[k]+=out.get("risk",{}).get(k,out.get(k,0.))
            elif at in pending:
                pending[at]["execution" if action=="allocation_execution" else "actual"]=value
                if action=="allocation_actual":
                    stats["actual_observations"]+=1
                    stats["max_actual_weight_deviation"]=max(stats["max_actual_weight_deviation"],value["max_weight_deviation"])
                    stats["unknown_actual_risk"]+=int(value["estimated_risk_on_actual"]["status"]!="estimated")
                    finish(at,pending.pop(at))
            if len(pending)>2:raise ValueError("allocation report outstanding decision budget exceeded")
        for at,item in pending.items():finish(at,item)
    if not stats["cost_known_decisions"]:stats["estimated_cost_total"]=None
    stats.update({"mean_target_"+k:v/risk_count if risk_count else None for k,v in risk_sum.items()})
    write_json(root/"summary.json",{"version":VERSION,**stats},immutable=True)
    for lang,t in TEXT.items():
        fragment=root/f'view.{lang}.fragment'
        with fragment.open('w') as output:
            output.write(_inline_header(stats,lang))
            with (root/f'decisions.{lang}.part').open() as source:shutil.copyfileobj(source,output,64*1024)
            output.write('<script>'+INLINE_SCRIPT+'</script>')
        (root/f'decisions.{lang}.part').unlink()
    return stats


INLINE_STYLE="""
.allocation-workspace{min-width:0}.allocation-stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:16px 0}
.allocation-stat{background:var(--panel,#f5f9f7);border:1px solid var(--line,#d9e5df);border-radius:12px;padding:14px;min-width:0}
.allocation-stat span{display:block;color:var(--muted,#61736f);font-size:12px}.allocation-stat strong{font-size:22px}
.allocation-toolbar{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin:16px 0}.allocation-toolbar input{min-width:0;flex:1 1 220px}
.allocation-workspace button{cursor:pointer;border:1px solid var(--line,#d9e5df);border-radius:8px;background:var(--panel,#f5f9f7);color:inherit;padding:8px 12px}
.allocation-workspace button:disabled{opacity:.45;cursor:default}.allocation-workspace td button{white-space:nowrap}.allocation-workspace tr[aria-selected=true]{background:#dff2e9}
.allocation-workspace .table-wrap{overflow:auto;max-width:100%;border:1px solid var(--line,#d9e5df);border-radius:10px}
.allocation-workspace table{border-collapse:collapse;width:100%;white-space:nowrap}.allocation-workspace th,.allocation-workspace td{padding:10px 12px;border-bottom:1px solid var(--line,#d9e5df);text-align:left}
.allocation-workspace th{background:var(--panel,#f5f9f7)}.allocation-workspace th button{border:0;padding:0}.allocation-workspace td.num{font-variant-numeric:tabular-nums;text-align:right}
.allocation-workspace h3{margin:24px 0 12px}.allocation-workspace pre{white-space:pre-wrap;overflow-wrap:anywhere;max-width:100%}
.allocation-detail{border-top:1px solid var(--line,#d9e5df);margin-top:24px;padding-top:16px}.allocation-workspace details{margin:18px 0}.allocation-workspace summary{cursor:pointer}
@media(max-width:700px){.allocation-stats{grid-template-columns:repeat(2,minmax(0,1fr))}.allocation-workspace.card{padding:16px}.allocation-toolbar button{padding:8px}.allocation-stat strong{font-size:19px}}
"""


def _inline_header(stats,lang):
    t=TEXT[lang];zh=lang=='zh-CN';labels=summary_labels(lang)
    keys=('decisions','downgrades','failures','unknown_actual_risk')
    cards=''.join(f'<div class="allocation-stat"><span>{labels[k]}</span><strong>{number(stats[k])}</strong></div>' for k in keys)
    headers=''.join(f'<th><button type="button" data-allocation-sort="{k}" aria-sort="none">{t[label]}</button></th>'
                    for k,label in (('at','decision'),('status','status'),('tier','tier'),('volatility','volatility'),('beta','beta'),('cost','cost')))
    extra=table([t['condition'],t['value']],[(labels.get(k,k),number(v,percent=k in {'estimated_cost_total','max_actual_weight_deviation','mean_target_volatility','mean_target_gross'})) for k,v in stats.items()])
    return f"""<style>{INLINE_STYLE}</style><div class="card allocation-workspace" id="allocation-workspace" data-language="{lang}">
<p class="eyebrow">ALLOCATION &amp; RISK</p><h2>{t['allocation']}</h2><p class="muted">{t['note']}</p>
<div class="allocation-stats">{cards}</div><details><summary>{'全部分配统计' if zh else 'All allocation statistics'}</summary>{extra}</details>
<div class="allocation-toolbar"><input id="allocation-search" aria-label="{t['search']}" placeholder="{t['search']}"><span id="allocation-count" role="status" aria-live="polite"></span></div>
<div class="table-wrap"><table id="allocation-decisions"><thead><tr>{headers}</tr></thead><tbody></tbody></table></div>
<div class="allocation-toolbar"><button type="button" id="allocation-previous">{'上一页' if zh else 'Previous page'}</button><span id="allocation-page"></span><button type="button" id="allocation-next">{'下一页' if zh else 'Next page'}</button></div>
<section class="allocation-detail"><div class="allocation-toolbar"><h2>{'分配决策详情' if zh else 'Allocation decision detail'}</h2><button type="button" id="allocation-prev-decision">← {'上一处' if zh else 'Previous'}</button><button type="button" id="allocation-next-decision">{'下一处' if zh else 'Next'} →</button></div><div id="allocation-selected"></div></section></div>
<noscript>{'启用 JavaScript 可在本报告内检索全部决策和展开明细。' if zh else 'Enable JavaScript to browse all decisions and inspect details within this report.'}</noscript>
"""


INLINE_SCRIPT=r"""
(function(){
'use strict';const host=document.getElementById('allocation-workspace');if(!host)return;
const zh=host.dataset.language==='zh-CN',unknown=zh?'不可用':'Unavailable',records=[...document.querySelectorAll('script.allocation-record')];
let filtered=records.slice(),page=0,selected=null,order=null,asc=true;const size=25,keys=['at','status','tier','volatility','beta','cost'];
const $=id=>document.getElementById('allocation-'+id),body=$('decisions').tBodies[0];
function format(v,key){if(v==null||v==='')return unknown;if(['at','status'].includes(key))return v;return ['tier','volatility','cost'].includes(key)?(Number(v)*100).toFixed(4)+'%':Number(v).toPrecision(6)}
function choose(record){selected=record;$('selected').innerHTML=record?JSON.parse(record.textContent).html:(zh?'没有匹配决策':'No matching decisions');const i=filtered.indexOf(selected);$('prev-decision').disabled=i<=0;$('next-decision').disabled=i<0||i>=filtered.length-1;for(const row of body.rows)row.setAttribute('aria-selected',String(row.dataset.at===record?.dataset.at))}
function draw(){const pages=Math.max(1,Math.ceil(filtered.length/size));page=Math.min(Math.max(0,page),pages-1);body.replaceChildren();for(const record of filtered.slice(page*size,(page+1)*size)){const tr=document.createElement('tr');tr.dataset.at=record.dataset.at;for(const key of keys){const td=document.createElement('td');if(key==='at'){const b=document.createElement('button');b.type='button';b.textContent=record.dataset.at;b.onclick=()=>choose(record);td.append(b)}else{td.textContent=format(record.dataset[key],key);if(key!=='status')td.className='num'}tr.append(td)}body.append(tr)}$('count').textContent=filtered.length+' / '+records.length;$('page').textContent=(page+1)+' / '+pages;$('previous').disabled=page===0;$('next').disabled=page===pages-1;choose(filtered.includes(selected)?selected:filtered[page*size]||null)}
function apply(){const words=$('search').value.toLowerCase().trim().split(/\s+/).filter(Boolean);filtered=records.filter(r=>words.every(w=>(r.dataset.at+' '+r.dataset.status+' '+r.dataset.search).toLowerCase().includes(w)));if(order)filtered.sort((a,b)=>{const x=a.dataset[order],y=b.dataset[order];if(!x||!y)return !x?(!y?0:1):-1;const d=order==='at'||order==='status'?x.localeCompare(y):Number(x)-Number(y);return asc?d:-d});page=0;draw()}
$('search').oninput=apply;for(const b of host.querySelectorAll('[data-allocation-sort]'))b.onclick=()=>{asc=order===b.dataset.allocationSort?!asc:true;order=b.dataset.allocationSort;for(const x of host.querySelectorAll('[data-allocation-sort]'))x.setAttribute('aria-sort',x===b?(asc?'ascending':'descending'):'none');apply()};
$('previous').onclick=()=>{page--;selected=null;draw()};$('next').onclick=()=>{page++;selected=null;draw()};for(const [id,delta] of [['prev-decision',-1],['next-decision',1]])$(id).onclick=()=>{const i=filtered.indexOf(selected)+delta;if(i>=0&&i<filtered.length){page=Math.floor(i/size);selected=filtered[i];draw()}};draw();
}());
"""


def embed_fragment(destination,fragment,marker='<!-- ALLOCATION_INLINE -->'):
    """Splice a streamed fragment into the small base document without collecting it."""
    document=destination.read_text();before,found,after=document.partition(marker)
    if not found:raise ValueError('allocation inline marker missing')
    with destination.open('w') as output:
        output.write(before)
        with fragment.open() as source:shutil.copyfileobj(source,output,64*1024)
        output.write(after)


def decision_symbols(item):
    return sorted(set(item["decision"]["current"])|set(item["decision"]["target"])|set(item["decision"].get("selected",{})))


def confirmation_result(context,metrics,allocation,run_id):
    """One interpretation shared by the Event view and immutable machine outcome."""
    criteria=context['acceptance']
    outcome={'version':'strategy-confirmation/v1','plan_hash':context['plan_hash'],'native_run_id':run_id,
        'passed':metrics['total_return']>=criteria['min_net_return'] and abs(metrics['max_drawdown'])<=criteria['max_drawdown'],
        'acceptance':criteria,'metrics':metrics,'scope':context['scope'],'live_permission':False,
        'selection_reason':context.get('selection_reason',''),'prior_evidence':context.get('prior_evidence',[])}
    if 'max_allocation_failures' in criteria:
        outcome['allocation']=allocation
        checks={key:allocation.get(metric) is not None and allocation[metric]<=criteria[key]
                for key,metric in (('max_allocation_failures','failures'),('max_unknown_actual_risk','unknown_actual_risk'))}
        checks.update(allocation_decisions_observed=allocation.get('decisions',0)>0,
                      allocation_execution_observed=allocation.get('actual_observations',0)>0)
        outcome['allocation_checks']=checks;outcome['passed']=outcome['passed'] and all(checks.values())
    return outcome


def confirmation_html(outcome,lang):
    t=TEXT[lang]
    perf=outcome["metrics"];criteria=outcome["acceptance"]
    rows=[("net_return",perf["total_return"],criteria["min_net_return"],perf["total_return"]>=criteria["min_net_return"]),
          ("max_drawdown",abs(perf["max_drawdown"]),criteria["max_drawdown"],abs(perf["max_drawdown"])<=criteria["max_drawdown"])]
    for key,metric in (("max_allocation_failures","failures"),("max_unknown_actual_risk","unknown_actual_risk")):
        if key in criteria:rows.append((key,outcome.get("allocation",{}).get(metric),criteria[key],outcome.get("allocation_checks",{}).get(key,False)))
    for key,metric in (("allocation_decisions_observed","decisions"),("allocation_execution_observed","actual_observations")):
        if "allocation_checks" in outcome:rows.append((key,outcome["allocation"].get(metric),"> 0",outcome["allocation_checks"].get(key,False)))
    title=t["confirmation"]
    body=f'<section class="card confirmation-summary" id="confirmation-summary"><h2>{title}</h2><p>No live permission. / 不构成实盘许可。</p><p>'+esc(t["passed"])+': '+esc(outcome["passed"])+'</p>'+table([t["condition"],t["value"],t["limit"],t["passed"]],rows)
    if outcome.get("prior_evidence"):
        body+='<h2>Selected evidence versus independent interval / 已选方案与独立区间对照</h2><p>'+esc(outcome.get("selection_reason",""))+'</p>'
        comparisons=[(json.dumps(v["period"]),number(v["performance"]["total_return"],percent=True),number(v["performance"]["max_drawdown"],percent=True),v["native_run_id"]) for v in outcome["prior_evidence"]]
        comparisons.append((t["confirmation"],number(perf["total_return"],percent=True),number(perf["max_drawdown"],percent=True),outcome["native_run_id"]))
        body+=table(["Period / 区间","Net return / 净收益","Drawdown / 回撤","Run ID"],comparisons)
    body+=f'<p>{esc(outcome["scope"])}</p><pre>{esc(json.dumps(outcome.get("allocation",{}),ensure_ascii=False,indent=2))}</pre></section>'
    return body
