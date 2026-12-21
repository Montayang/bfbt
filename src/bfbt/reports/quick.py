"""One offline, bilingual Quick Research table for native/library/batch results.

Saved values are views, not factor execution. Unit and metric-basis distinctions
are retained; missing numbers never become zero or a different kind of IC.
"""
from __future__ import annotations

import html
import json
import math
from pathlib import Path
from typing import Mapping

QUICK_REPORT_VERSION = 'quick-research-report/v2-unified'
MAX_ROWS = 100_000
MAX_PAYLOAD_BYTES = 96*1024**2
METRICS = {
    'mean_ic': ('mean_ic',),
    'mean_rank_ic': ('mean_rank_ic','rank_ic_mean'),
    'rank_ic_ir': ('rank_ic_ir',),
    'quantile_spread': ('quantile_spread','q5_minus_q1','mean_spread'),
    'factor_coverage': ('factor_coverage',),
    'mean_rank_turnover': ('mean_rank_turnover',),
    'rank_ic_positive_fraction': ('rank_ic_positive_fraction',),
    'timestamps': ('timestamps','rank_ic_count'),
    'direction_rank_ic': ('mean_rank_ic_direction_adjusted',),
    'direction_spread': ('expected_direction_quantile_spread',),
    'direction_positive_fraction': ('rank_ic_expected_sign_fraction',),
}
NUMERIC = set(METRICS)
PERCENT = {'quantile_spread','factor_coverage','mean_rank_turnover','rank_ic_positive_fraction','direction_spread','direction_positive_fraction'}
LABELS = {
'en': {
 'title':'Quick Research','search':'Search keys, ranges, bar intervals, factors or horizons…',
 'period':'Range','interval':'Bar interval','factor':'Factor','horizon':'Prediction horizon',
 'all':'All','unavailable':'Unavailable','id':'Index key','role':'Purpose / phase',
 'mean_ic':'IC','mean_rank_ic':'Rank IC','rank_ic_ir':'Rank IC IR',
 'quantile_spread':'Top − bottom (before costs)','factor_coverage':'Factor coverage',
 'mean_rank_turnover':'Rank turnover','rank_ic_positive_fraction':'Positive Rank IC dates',
 'timestamps':'Valid rank dates','direction_rank_ic':'Strategy-direction Rank IC',
 'direction_spread':'Strategy-direction spread','direction_positive_fraction':'Positive direction dates',
 'intro':'This report is Quick Research only: it does not simulate an account or charge fees and slippage.',
 'units':'Prediction horizons keep their recorded units: a duration is not a bar count. Group spread is the horizon label return before costs, not strategy equity or annualized return. Rank turnover is not account turnover.',
 'stats':'IC is linear association; Rank IC is rank association. IC IR is unannualized and is not a significance test. Positive Rank IC date fraction is not trade win rate. Overlapping labels and symbol-date rows are not independent samples.',
 'missing':'Unrecorded, non-finite and sealed metrics are unavailable, never zero. Numeric sorting uses raw precision and keeps unavailable values last in either direction.',
 'basis':'Raw and strategy-direction metrics are distinct columns. The report does not infer an unrecorded direction or choose candidates.',
 'status':'Showing','of':'of','total':'total results','prev':'Previous','next':'Next','page_size':'Rows per page',
 'download':'Download all normalized results (JSON)','audit':'Scope, recorded contract and source evidence',
 'sealed':'Not opened','blocked':'Blocked','dev':'Development','development':'Development','validation':'Validation','holdout':'Holdout',
 'nojs':'Enable JavaScript for filtering/sorting/paging. The first page remains visible without it.',
 'empty':'No matching results','unrecorded':'Not recorded','source':'Source hashes','contract':'Recorded contract',
},
'zh-CN': {
 'title':'Quick Research 快速研究','search':'搜索索引键、区间、K线、因子或预测期限…',
 'period':'区间','interval':'K线等级','factor':'因子','horizon':'预测期限','all':'全部','unavailable':'不可用',
 'id':'索引键','role':'用途 / 阶段','mean_ic':'IC','mean_rank_ic':'Rank IC','rank_ic_ir':'Rank IC IR',
 'quantile_spread':'最高组−最低组（未计费）','factor_coverage':'因子覆盖率','mean_rank_turnover':'Rank 换手',
 'rank_ic_positive_fraction':'Rank IC 为正日期比例','timestamps':'有效排序时点',
 'direction_rank_ic':'策略方向 Rank IC','direction_spread':'策略方向分组差','direction_positive_fraction':'策略方向为正日期比例',
 'intro':'本报告只做快速研究：不模拟账户、不扣手续费和滑点。',
 'units':'预测期限保留记录中的真实单位，时长不冒充K线根数。分组差是对应预测期限的未计费标签收益，不是策略净值或年化收益；Rank换手不是账户换手。',
 'stats':'IC看数值线性关系，Rank IC看排序。IC IR未年化，不是显著性检验；Rank IC为正日期比例不是交易胜率。重叠标签和币日行不等于独立样本。',
 'missing':'未记录、非有限值或封存指标显示不可用，不填0；数值排序按原始精度，两种方向都把不可用项放最后。',
 'basis':'原始指标与策略方向指标分列，不猜未记录的方向，不自动选择因子。',
 'status':'显示','of':'/','total':'条总结果','prev':'上一页','next':'下一页','page_size':'每页行数',
 'download':'下载全部规范结果（JSON）','audit':'区间、记录合同与来源证据','sealed':'未开启','blocked':'阻断',
 'dev':'开发','development':'开发','validation':'验证','holdout':'留出',
 'nojs':'启用JavaScript后可筛选、排序与分页；未启用时仍可读第一页。',
 'empty':'没有匹配结果','unrecorded':'未记录','source':'来源hash','contract':'记录合同',
}}


def _text(value):
    if value is None:return None
    if isinstance(value,(dict,list,tuple)):return json.dumps(value,ensure_ascii=False,sort_keys=True,default=str)
    return str(value).strip() or None


def _metric(value):
    if value is None or isinstance(value,bool):return None
    try:n=float(value)
    except (ValueError,TypeError):return None
    return n if math.isfinite(n) else None


def horizon_value(row: Mapping):
    """Preserve duration spelling or explicit bar units. Bare numbers have no unit."""
    for name in ('prediction_horizon','horizon','label_horizon'):
        value=row.get(name)
        if isinstance(value,str) and value.strip():
            raw=value.strip()
            try:float(raw)
            except ValueError:return raw,None
            return None,'HORIZON_UNIT_UNRECORDED'
        if isinstance(value,Mapping):
            amount,unit=value.get('value'),value.get('unit')
            if _metric(amount) is not None and _metric(amount)>0 and isinstance(unit,str) and unit.strip():
                return f'{amount} {unit.strip()}',None
    if row.get('horizon_bars') is not None:
        count=_metric(row['horizon_bars'])
        if count is not None and count>0 and count.is_integer():return f'{int(count)} bars',None
    return None,'HORIZON_UNIT_UNRECORDED'


def normalize_quick_row(row: Mapping, *, study_id: str, defaults: Mapping | None = None):
    source={**(defaults or {}),**row}
    if source.get('metrics') is not None and not isinstance(source['metrics'],Mapping):
        raise ValueError('QUICK_METRICS_MUST_BE_MAPPING')
    metrics={**source,**(source.get('metrics') or {})}
    factor=_text(source.get('factor_code') or source.get('factor_id') or source.get('factor_name') or source.get('factor'))
    period=_text(source.get('period') or source.get('window'))
    if period is None and source.get('period_start') and source.get('period_end'):
        period=f"[{source['period_start']}, {source['period_end']})"
    interval=_text(source.get('bar_interval') or source.get('compute_interval') or source.get('interval'))
    role=_text(source.get('role') or source.get('phase'))
    horizon,unit_reason=horizon_value(source)
    status=_text(source.get('status')) or 'recorded'
    sealed=status in ('sealed','not_opened') or source.get('opened') is False
    if sealed:status='sealed'
    key=_text(source.get('index_key') or source.get('id')) or '|'.join((study_id,period or '?',interval or '?',factor or '?',horizon or '?',_text(source.get('factor_version')) or '',_text(source.get('library_release') or source.get('factor_library_release')) or ''))
    result=dict(id=key,period=period,interval=interval,factor=factor,horizon=horizon,role=role,status=status,
                factor_name=_text(source.get('factor_name')),factor_version=_text(source.get('factor_version')),
                library_release=_text(source.get('library_release') or source.get('factor_library_release')),
                period_start=_text(source.get('period_start')),period_end=_text(source.get('period_end')),
                unavailable_reasons={},recorded_fields=[])
    for name,aliases in METRICS.items():
        found=next((key for key in (name,*aliases) if key in metrics),None)
        value=_metric(metrics.get(found)) if found and not sealed else None
        result[name]=value
        if found:result['recorded_fields'].append(name)
        if value is None:result['unavailable_reasons'][name]='SEALED_NOT_OPENED' if sealed else ('METRIC_UNRECORDED' if found is None or metrics.get(found) is None else 'NONFINITE_OR_INVALID_METRIC')
    if unit_reason:result['unavailable_reasons']['horizon']=unit_reason
    terms=[key,study_id,period,interval,factor,horizon,role,result['factor_name'],result['factor_version'],result['library_release'],_text(source.get('description'))]
    if role:terms.extend(t.get(role) for t in LABELS.values())
    result['search']=' '.join(str(v) for v in terms if v is not None).lower()
    return result


def summary_rows(summary: Mapping):
    """Two historical summary shapes share exactly the same presentation model."""
    study_id=_text(summary.get('study_id') or summary.get('batch_id')) or 'quick-research'
    rows=[]
    if isinstance(summary.get('results'),list):
        defaults={k:v for k,v in summary.items() if k not in ('results','months','factors')}
        for item in summary['results']:
            if not isinstance(item,Mapping):raise ValueError('QUICK_RESULT_MUST_BE_MAPPING')
            legacy=dict(item)
            if not legacy.get('index_key') and legacy.get('horizon_bars') is not None and not any(legacy.get(k) or defaults.get(k) for k in ('factor_version','library_release','factor_library_release')):
                legacy['index_key']=f"{study_id}|{legacy.get('period','?')}|{legacy.get('bar_interval','?')}|{legacy.get('factor_code') or legacy.get('factor_id','?')}|{legacy['horizon_bars']}"
            rows.append(normalize_quick_row(legacy,study_id=study_id,defaults=defaults))
    elif isinstance(summary.get('months'),Mapping):
        policy=summary.get('policy') or {}
        for period,month in sorted(summary['months'].items()):
            for factor,values in sorted(month.get('factors',{}).items()):
                definition=(summary.get('factors') or {}).get(factor,{})
                for horizon,metrics in sorted(values.get('quick_research',{}).items()):
                    item=dict(period=period,factor_code=factor,factor_name=definition.get('name'),bar_interval=values.get('bar_interval') or definition.get('compute_interval') or policy.get('factor_interval'),prediction_horizon=str(horizon),metrics=metrics,index_key=f'{study_id}|{period}|{factor}|{horizon}',role=month.get('role'))
                    rows.append(normalize_quick_row(item,study_id=study_id))
    else:raise ValueError('QUICK_SUMMARY_REQUIRES_RESULTS_OR_MONTHS')
    validate_rows(rows)
    return rows


def validate_rows(rows):
    if len(rows)>MAX_ROWS:raise ValueError('QUICK_REPORT_ROW_BUDGET')
    keys=[r['id'] for r in rows]
    if len(keys)!=len(set(keys)):raise ValueError('DUPLICATE_QUICK_RESULT_ID; bind factor versions or distinct index_key')


def json_for_html(payload):
    text=json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    if len(text.encode())>MAX_PAYLOAD_BYTES:raise ValueError('QUICK_REPORT_PAYLOAD_BYTE_BUDGET')
    return text.replace('&','\\u0026').replace('<','\\u003c').replace('>','\\u003e').replace('\u2028','\\u2028').replace('\u2029','\\u2029')


def columns_for(rows):
    base=['factor','period','role','interval','horizon','mean_rank_ic','rank_ic_ir','quantile_spread','factor_coverage','mean_rank_turnover','rank_ic_positive_fraction','timestamps']
    for extra in ('mean_ic','direction_rank_ic','direction_spread','direction_positive_fraction'):
        if any(extra in r['recorded_fields'] for r in rows):base.append(extra)
    return base


def _display(row,key,text):
    value=row.get(key)
    if value is None:return text['unavailable']
    if key in NUMERIC:
        if key=='timestamps':return f'{value:,.0f}'
        if key in PERCENT:return f'{value*100:.2f}%'
        return f'{value:.4g}'
    return text.get(str(value),str(value)) if key=='role' else str(value)


def render_quick_report(summary: Mapping, *, rows=None, language='en', provenance=None):
    from bfbt.reports.research_study import _page
    text=LABELS[language];rows=summary_rows(summary) if rows is None else rows;validate_rows(rows)
    columns=columns_for(rows);filters=('period','interval','factor','horizon')
    controls=[]
    for key in filters:
        values=sorted({r.get(key) for r in rows if r.get(key) is not None})
        if any(r.get(key) is None for r in rows):values.append(None)
        options=''.join(f'<option value="{html.escape(json.dumps(v,ensure_ascii=False),quote=True)}">{html.escape(str(v) if v is not None else text["unavailable"])}</option>' for v in values)
        controls.append(f'<label>{text[key]} <select id="{key}"><option value="">{text["all"]}</option>{options}</select></label>')
    headers=''.join(f'<th tabindex="0" role="button" aria-sort="none" data-key="{key}" data-type="{"number" if key in NUMERIC else "text"}">{text[key]}</th>' for key in columns)
    initial=[]
    for row in rows[:100]:
        cells=[]
        for key in columns:
            value=row.get(key);display=_display(row,key,text)
            cells.append(f'<td data-value="{html.escape(str(value) if value is not None else "",quote=True)}" title="{html.escape(str(value) if value is not None else text["unavailable"],quote=True)}">{html.escape(display)}</td>')
        initial.append('<tr>'+''.join(cells)+'</tr>')
    data={'rows':rows,'columns':columns,'numeric':sorted(NUMERIC),'percent':sorted(PERCENT),'text':text}
    payload=json_for_html(data)
    contract=html.escape(json.dumps(summary.get('contract',summary.get('scope',{})),ensure_ascii=False,sort_keys=True,default=str))
    audit=html.escape(json.dumps(provenance or {},ensure_ascii=False,sort_keys=True,indent=2))
    title=str(summary.get('title') or summary.get('study_id') or text['title'])
    body=f'''<section class="panel"><p>{text['intro']}</p><p>{text['units']}</p><p>{text['stats']}</p><p>{text['missing']}</p><p>{text['basis']}</p>
<div class="toolbar"><input id="q" aria-label="{html.escape(text['search'],quote=True)}" placeholder="{html.escape(text['search'],quote=True)}">{''.join(controls)}</div>
<p id="result-count" role="status" aria-live="polite">{len(rows)} {text['total']}</p>
<div class="table-wrap"><table id="results"><thead><tr>{headers}</tr></thead><tbody>{''.join(initial)}</tbody></table></div>
<div class="toolbar"><button id="previous" type="button">{text['prev']}</button><span id="page-number">1</span><button id="next" type="button">{text['next']}</button><label>{text['page_size']} <select id="page-size"><option>50</option><option selected>100</option><option>250</option><option>1000</option></select></label><button id="download" type="button">{text['download']}</button></div>
<noscript>{text['nojs']}</noscript></section><section class="panel"><details><summary>{text['audit']}</summary><h2>{text['contract']}</h2><pre style="white-space:pre-wrap;overflow-wrap:anywhere">{contract}</pre><h2>{text['source']}</h2><pre style="white-space:pre-wrap;overflow-wrap:anywhere">{audit}</pre></details><p>{QUICK_REPORT_VERSION}</p></section>'''
    nav=f'<nav style="text-align:right;padding:1rem"><a href="quick_research.en.html" lang="en">English</a> · <a href="quick_research.zh-CN.html" lang="zh-CN">简体中文</a></nav>'
    script='<script id="qr-data" type="application/json">'+payload+'</script><script>'+INTERACTION_SCRIPT+'</script>'
    page=_page(title,'QUICK RESEARCH',nav+body,script=script,language=language)
    return page


def write_quick_report_variants(destination: Path, summary, *, rows=None, provenance=None):
    pages={}
    for language in LABELS:
        path=destination/f'quick_research.{language}.html';path.write_text(render_quick_report(summary,rows=rows,language=language,provenance=provenance),encoding='utf-8');pages[language]=path
    default=destination/'quick_research.html';default.write_bytes(pages['en'].read_bytes())
    return {'quick_research':default,'quick_research_en':pages['en'],'quick_research_zh_cn':pages['zh-CN']}


INTERACTION_SCRIPT = r'''
(function(){
'use strict';
const payload=JSON.parse(document.getElementById('qr-data').textContent);
const rows=payload.rows, columns=payload.columns, numeric=new Set(payload.numeric), percent=new Set(payload.percent), text=payload.text;
const table=document.getElementById('results'), body=table.tBodies[0], filters=['period','interval','factor','horizon'];
const controls=Object.fromEntries(filters.map(k=>[k,document.getElementById(k)]));
let page=0, sortKey=null, ascending=true, selectedRows=rows.map((row,index)=>({row,index}));
function finite(v){return typeof v==='number'&&Number.isFinite(v)}
function compare(a,b,key,asc){const x=a.row[key],y=b.row[key];const missingX=numeric.has(key)?!finite(x):x===null||x===undefined;const missingY=numeric.has(key)?!finite(y):y===null||y===undefined;if(missingX!==missingY)return missingX?1:-1;if(missingX)return a.index-b.index;const delta=numeric.has(key)?x-y:String(x).localeCompare(String(y));return delta===0?a.index-b.index:(asc?delta:-delta)}
function format(value,key){if(value===null||value===undefined)return text.unavailable;if(numeric.has(key)){if(!finite(value))return text.unavailable;if(percent.has(key))return (value*100).toFixed(2)+'%';if(key==='timestamps')return value.toLocaleString('en-US',{maximumFractionDigits:0});return Number(value.toPrecision(4)).toString()}return key==='role'?(text[value]||String(value)):String(value)}
function draw(){const size=Number(document.getElementById('page-size').value)||100;const pages=Math.max(1,Math.ceil(selectedRows.length/size));page=Math.max(0,Math.min(page,pages-1));body.replaceChildren();for(const {row} of selectedRows.slice(page*size,(page+1)*size)){const tr=document.createElement('tr');tr.dataset.id=row.id;for(const key of columns){const td=document.createElement('td');td.textContent=format(row[key],key);td.dataset.value=row[key]===null||row[key]===undefined?'':String(row[key]);td.title=row[key]===null||row[key]===undefined?text.unavailable:String(row[key]);if(numeric.has(key))td.className='num';tr.appendChild(td)}body.appendChild(tr)}document.getElementById('result-count').textContent=text.status+' '+selectedRows.length+' '+text.of+' '+rows.length+' '+text.total;document.getElementById('page-number').textContent=(page+1)+' / '+pages;document.getElementById('previous').disabled=page===0;document.getElementById('next').disabled=page>=pages-1;}
function apply(){const words=document.getElementById('q').value.trim().toLowerCase().split(/\s+/u).filter(Boolean);selectedRows=rows.map((row,index)=>({row,index})).filter(({row})=>words.every(word=>row.search.includes(word))&&filters.every(key=>controls[key].value===''||JSON.stringify(row[key]??null)===controls[key].value));if(sortKey)selectedRows.sort((a,b)=>compare(a,b,sortKey,ascending));page=0;draw()}
document.getElementById('q').addEventListener('input',apply);for(const key of filters)controls[key].addEventListener('change',apply);
for(const th of table.tHead.rows[0].cells){const sort=()=>{const key=th.dataset.key;ascending=sortKey===key?!ascending:true;sortKey=key;for(const other of table.tHead.rows[0].cells)other.setAttribute('aria-sort','none');th.setAttribute('aria-sort',ascending?'ascending':'descending');selectedRows.sort((a,b)=>compare(a,b,key,ascending));page=0;draw()};th.addEventListener('click',sort);th.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();sort()}})}
document.getElementById('previous').addEventListener('click',()=>{page--;draw()});document.getElementById('next').addEventListener('click',()=>{page++;draw()});document.getElementById('page-size').addEventListener('change',()=>{page=0;draw()});
document.getElementById('download').addEventListener('click',()=>{const blob=new Blob([JSON.stringify({schema_version:'quick-research-view/v1',results:rows},null,2)],{type:'application/json;charset=utf-8'});const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;link.download='quick-research-results.json';link.click();URL.revokeObjectURL(url)});draw();
}());
'''
