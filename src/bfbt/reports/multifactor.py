"""Offline bilingual prediction evidence; rendering never fits or backtests.

All metric summaries are read at their recorded scope. Diagnostics stream prediction
batches against one bounded fold of labels. Only descriptive figures are sampled.
"""
from __future__ import annotations

import base64
from collections import Counter
import hashlib
import heapq
import html
import json
import math
import os
from pathlib import Path
from urllib.parse import quote

import polars as pl
import pyarrow.parquet as pq

REPORT_VERSION = 'multifactor-report/v2-prediction-first'
MAX_TABLE_ROWS = 200_000
MAX_LABEL_ROWS = 200_000
MAX_COEFFICIENT_ROWS = 100_000
SAMPLE_PER_MODEL = 256
BATCH_ROWS = 4096

LABELS = {
'en': {
 'title':'Multifactor prediction research','scope':'Research scope and status',
 'overall':'Opened out-of-sample overview','phase':'Development / validation comparison',
 'folds':'Rolling blocks and stability','comparison':'Paired baseline increments',
 'diagnostic':'Prediction errors and extreme labels','coef':'Coefficients and trajectories',
 'correlation':'Training feature correlations','audit':'Audit and raw precision',
 'set':'Feature set','method':'Method','phase_name':'Phase','fold':'Block',
 'mean_ic':'Mean IC','mean_rank_ic':'Mean Rank IC','r2_test_mean':'OOS R²',
 'skill_vs_train_mean':'Error improvement vs training mean (%)','mae':'MAE (return pp)',
 'rmse':'RMSE (return pp)','mse':'MSE (decimal return²)','mean_spread':'Top minus bottom (return pp, before costs)',
 'time_points':'Planned decision times','ic_count':'Valid IC dates','rank_ic_count':'Valid rank dates',
 'evaluated':'Prediction/label paired rows','numeric_count':'Rows scored for numeric errors','coverage':'Prediction/label pairing coverage (%)','eligible':'Eligible rows',
 'purged_rows':'Purged training rows','train_rows':'Mature training rows','train_times':'Training decision dates','observation_scope':'Count scope','decision_times':'Decision-time diagnostics','training_rows':'Training rows','oos_predictions':'OOS prediction rows','evaluation_labels':'Evaluation labels','start':'Test start (UTC)','end':'Test end (UTC)','status':'Technical status','reason':'Reason',
 'candidate':'Candidate','reference':'Reference','mean_delta_ic':'Paired ΔIC','mean_delta_rank_ic':'Paired ΔRank IC',
 'mean_delta_spread':'Paired spread difference (pp)','mean_mse_reduction':'MSE reduction (decimal return²)',
 'paired_delta_ic_count':'Paired IC dates','paired_delta_rank_ic_count':'Paired rank dates','paired_mse_reduction_count':'Paired error dates',
 'feature':'Feature','coefficient':'Standardized coefficient / fixed score weight','intercept':'Intercept',
 'alpha':'Ridge α','training_mean':'Training mean','a':'Feature A','b':'Feature B','correlation_value':'Correlation',
 'not_recorded':'Not recorded','na':'Not applicable','sealed':'Not opened','purged':'Purged',
 'blocked':'Blocked','incomplete':'Incomplete','succeeded':'Completed technically','dev':'Development',
 'validation':'Validation','holdout':'Holdout','equal_weight':'Equal-weight score','ols':'OLS','ridge':'Ridge',
 'disclaimer':'Technical completion does not establish predictive usefulness or strategy profit. IC describes linear association; Rank IC describes ordering. IC is averaged equally over decision times; errors are pooled over scored rows.',
 'r2_help':'OOS R² may be negative. Its denominator uses the AFTER-THE-FACT mean of all valid test labels in the displayed scope, not training fit or a tradable baseline. Error skill uses each block’s frozen training mean; +1% means 1% lower squared error, not strategy return.',
 'unit_help':'MAE/RMSE are return percentage points (decimal return × 100); RMSE is sqrt of pooled MSE, never an average of block RMSE. MSE retains decimal-return-squared units. Group spread is the horizon label return before costs, not daily equity or an annualized return.',
 'dependence':'Positive Rank IC date fraction is not trade win rate. ICIR is unannualized, not a significance test. Overlapping forward labels are dependent: symbol-date rows and decision dates are not independent samples; no iid significance is inferred.',
 'sealed_help':'Sealed holdout is not opened. Its predictions/labels are never read to fill charts; missing historical diagnostics stay not recorded.',
 'train_help':'Training R² / training error: not recorded. No model is retrained by this renderer. Factor coefficients are not asset position weights. Low correlation does not establish independence or incremental returns.',
 'sample_help':'Scatter: deterministic lowest SHA-256 keys, at most 256 points per set/model over opened folds; y=x shown, axes in decimal returns. Residual bins and label-tail squared-error contributions use ALL valid scored rows, without clipping. These figures never replace recorded full-sample metrics. Equal-weight scores have ranking diagnostics only.',
 'missing':'An audit attachment may be absent after copying this HTML. All core summaries and plots are embedded below.',
 'matrix':'Matrix: not run or not linked by verified run identity in this study. Next review portfolio rules, accept/adjust, freeze costs and configuration, then run Fast Matrix separately.',
 'decay':'Overall ranking is positive for a regression model but weaker in validation; inspect block stability and small error improvements before portfolio research.',
 'raw':'Download raw values (JSON)','mapping':'Machine-key mapping and raw recorded evidence',
 'source':'Source manifest SHA-256','renderer':'Renderer version','prediction':'Prediction','actual':'Actual forward return',
 'residual':'Residual = prediction − actual','count':'Full-sample count','share':'Squared-error share (%)',
 'bin':'Bin (decimal return)','sample':'Scatter sample / scored rows','exclusions':'Coverage and exclusion reasons',
 },
'zh-CN': {
 'title':'多因子预测研究','scope':'研究范围和状态','overall':'已开放样本外效果概览',
 'phase':'开发 / 验证对照','folds':'逐滚动块表现与稳定性','comparison':'共同样本的基线增益',
 'diagnostic':'预测误差与极端标签','coef':'参数与变化轨迹','correlation':'训练因子相关性',
 'audit':'审计与原始精度','set':'因子组','method':'方法','phase_name':'阶段','fold':'滚动块',
 'mean_ic':'平均 IC','mean_rank_ic':'平均 Rank IC','r2_test_mean':'样本外 R²',
 'skill_vs_train_mean':'相对训练均值的误差改善（%）','mae':'MAE（收益百分点）',
 'rmse':'RMSE（收益百分点）','mse':'MSE（收益小数平方）','mean_spread':'最高组减最低组（收益百分点，未计费）',
 'time_points':'计划决策时点','ic_count':'有效 IC 日期数','rank_ic_count':'有效排序日期数',
 'evaluated':'预测/标签配对的标的×日期行数','numeric_count':'数值误差实际评分行数','coverage':'预测/标签配对覆盖率（%）','eligible':'应评分行数',
 'purged_rows':'因标签成熟/边界隔离剔除的训练行','train_rows':'成熟训练行数','train_times':'训练决策日期数','observation_scope':'计数范围','decision_times':'决策时点评分','training_rows':'训练行','oos_predictions':'样本外预测行','evaluation_labels':'评分标签行','start':'测试开始（UTC）','end':'测试结束（UTC）','status':'技术状态','reason':'原因',
 'candidate':'比较对象','reference':'基准对象','mean_delta_ic':'配对 IC 增量','mean_delta_rank_ic':'配对 Rank IC 增量',
 'mean_delta_spread':'配对分组差增量（百分点）','mean_mse_reduction':'MSE 降低（收益小数平方）',
 'paired_delta_ic_count':'有效 IC 配对日期数','paired_delta_rank_ic_count':'有效排序配对日期数','paired_mse_reduction_count':'有效误差配对日期数',
 'feature':'因子','coefficient':'标准化系数 / 固定分数权重','intercept':'截距','alpha':'Ridge 惩罚系数',
 'training_mean':'冻结训练均值','a':'因子甲','b':'因子乙','correlation_value':'相关系数',
 'not_recorded':'未记录','na':'不适用','sealed':'未开启','purged':'已隔离剔除',
 'blocked':'阻断','incomplete':'未完成','succeeded':'技术完成','dev':'开发','validation':'验证','holdout':'留出',
 'equal_weight':'等权分数','ols':'OLS','ridge':'Ridge',
 'disclaimer':'技术完成不表示因子有效或策略盈利。IC 看数值线性关系，Rank IC 看排序；IC 按决策时点等权，误差按有效评分行聚合。',
 'r2_help':'样本外 R² 可以为负：基准是所展示同一范围全部有效测试标签的事后均值，不是训练拟合，也不是当时可交易的基准。预测误差改善使用每块冻结训练均值；+1% 表示平方误差降低 1%，不是策略收益。',
 'unit_help':'MAE/RMSE 显示收益百分点（收益小数乘 100）；RMSE 为同一范围整体 MSE 的平方根，不能平均逐块 RMSE。MSE 保留收益小数平方单位。分组差是预测期限内未计费标签收益，不是每日调仓净值或年化收益。',
 'dependence':'Rank IC 为正的日期比例不是交易胜率。ICIR 未年化，不是显著性检验。滚动未来标签高度重叠，标的×日期行数和决策日期数均不等于独立样本数；不推断 iid 显著性。',
 'sealed_help':'封存留出仅显示“未开启”，不会为补图读取其预测或标签；历史未记录的诊断保持未记录。',
 'train_help':'训练集 R² / 训练误差：未记录。报告器不会重新训练。因子系数不是币种持仓权重；相关性低不代表因子独立或有增量收益。',
 'sample_help':'散点按稳定键 SHA-256 从已开放区间确定性选取，每个因子组/模型最多 256 点；带 y=x 参考线，坐标是收益小数。残差分箱和极端标签平方误差贡献使用全部有效评分行，不裁尾；不能用抽样图替代完整指标。等权分数只做排序诊断，不画成收益误差图。',
 'missing':'复制单份 HTML 后，审计附件可能缺失；主要汇总、图表和解释均已内嵌，可离线阅读。',
 'matrix':'Matrix：本研究未运行或未绑定可校验的结果身份。下一步审阅或微调组合规则，冻结成本与配置，再单独运行 Fast Matrix。',
 'decay':'回归模型总体排序为正，但验证阶段减弱；应结合逐块稳定性与有限的误差改善，再审阅组合研究。',
 'raw':'下载原始数值（JSON）','mapping':'机器字段映射与原始证据','source':'来源清单 SHA-256',
 'renderer':'报告渲染版本','prediction':'预测收益','actual':'真实未来收益','residual':'残差＝预测减真实',
 'count':'完整样本数','share':'平方误差占比（%）','bin':'分箱（收益小数）',
 'sample':'散点抽样数 / 有效评分行数','exclusions':'覆盖率与排除原因',
}}
REASONS = {
 'INSUFFICIENT_TRAINING':('Insufficient training','训练样本不足'),
 'INSUFFICIENT_FEATURE_CROSS_SECTION':('Insufficient feature cross-section','因子有效截面不足'),
 'INSUFFICIENT_EVALUATION_CROSS_SECTION':('Insufficient evaluation cross-section','评分有效截面不足'),
 'CONSTANT_PREDICTION_OR_TARGET':('Constant prediction or target','预测或标签为常数'),
 'CONSTANT_PREDICTION':('Constant prediction','预测为常数'),
 'INSUFFICIENT_QUANTILE_SAMPLE':('Insufficient group samples','分组样本不足'),
 'MISSING_OR_NONFINITE_FEATURE':('Missing/nonfinite feature','因子缺失或非有限值'),
 'FEATURE_NOT_AVAILABLE':('Feature not yet available','因子尚未可用'),
 'INVALID_OR_MISSING_LABEL':('Invalid/missing label','标签缺失或无效'),
 'ZERO_DENOMINATOR_OR_NO_SCORED_ROWS':('Zero denominator or no scored rows','分母为零或没有有效评分行'),
 'UNPAIRED_OR_UNDEFINED_METRIC':('Unpaired or undefined metric','未配对或指标未定义'),
 'HOLDOUT_NOT_OPENED':('Holdout not opened','留出未开启'),
 'NOT_APPLICABLE':('Not applicable','不适用'),
 'DECISION_AFTER_INFORMATION_CUTOFF':('Decision at/after information cutoff','决策达到或晚于信息截止'),
 'LABEL_INTERVAL_CROSSES_CUTOFF':('Label interval crosses cutoff (purged)','标签区间越过截止点，已隔离'),
 'LABEL_NOT_MATURE':('Label not mature at cutoff (purged)','截止时标签尚未成熟，已隔离'),
 'HISTORICAL_FOLD_METADATA_NOT_RECORDED':('Historical block metadata not recorded','历史滚动块元数据未记录'),
}


def _e(value):
    return html.escape(str(value),quote=True)


def _rows(path, maximum=MAX_TABLE_ROWS):
    if not path.is_file():return []
    parquet=pq.ParquetFile(path)
    if sum(parquet.metadata.row_group(i).total_byte_size for i in range(parquet.metadata.num_row_groups))>64*1024**2:
        raise ValueError(f'REPORT_TABLE_BYTE_BUDGET:{path.name}')
    n=parquet.metadata.num_rows
    if n>maximum:raise ValueError(f'REPORT_TABLE_ROW_BUDGET:{path.name}:{n}')
    return pl.read_parquet(path).to_dicts()


def _label(value, text, language):
    if value is None:return text['not_recorded']
    if isinstance(value,str) and value in text:return text[value]
    if isinstance(value,str) and value in REASONS:return REASONS[value][language=='zh-CN']
    return value


def _value(row, key, text, language):
    method=row.get('method')
    if method=='equal_weight' and key in ('r2_test_mean','skill_vs_train_mean','mae','rmse','mse'):
        return text['na']
    if key=='reason' and isinstance(row.get(key),str) and row[key].startswith('FIT_FAILED:'):
        return '拟合失败，详见原始审计' if language=='zh-CN' else 'Fit failed; see raw audit'
    if key=='rmse':value=math.sqrt(row['mse']) if row.get('mse') is not None and row['mse']>=0 else None
    elif key=='coverage':value=row.get('evaluated',0)/row['eligible'] if row.get('eligible') else None
    else:value=row.get(key)
    if value is None and key in ('mse','mae','rmse','r2_test_mean','skill_vs_train_mean') and row.get('numeric_reason'):
        return str(_label(row['numeric_reason'],text,language))
    if isinstance(value,(int,float)) and not isinstance(value,bool):
        if not math.isfinite(value):return text['not_recorded']
        if key in ('mae','rmse','mean_spread','mean_delta_spread','coverage','skill_vs_train_mean'):value*=100
        if key in ('time_points','ic_count','rank_ic_count','evaluated','eligible','numeric_count','train_rows','train_times','purged_rows','fold','count') or key.endswith('_count'):return str(int(value))
        return f'{value:.4g}'
    return str(_label(value,text,language))


def _table(rows, keys, text, language):
    if not rows:return f"<p>{text['not_recorded']}</p>"
    head=''.join(f'<th>{_e(text.get(k,k))}</th>' for k in keys)
    body=''.join('<tr>'+''.join(f'<td>{_e(_value(r,k,text,language))}</td>' for k in keys)+'</tr>' for r in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def _metric_tables(rows, prefix, text, language):
    """Keep the first screen readable instead of one very wide machine table."""
    groups=(('排序与预测增益' if language=='zh-CN' else 'Ranking and prediction skill',
             ['mean_ic','mean_rank_ic','r2_test_mean','skill_vs_train_mean','mean_spread']),
            ('完整样本误差' if language=='zh-CN' else 'Full-sample errors',
             ['mae','rmse','mse']),
            ('样本与覆盖率' if language=='zh-CN' else 'Samples and coverage',
             ['ic_count','rank_ic_count','evaluated','numeric_count','coverage']))
    return ''.join(f'<h3>{heading}</h3>'+_table(rows,prefix+['set','method']+keys,text,language) for heading,keys in groups)


def _chart(series, ylabel, *, scatter=False, xlabel='UTC / block', reference=False):
    finite=[(x,y) for _,points in series for x,y in points if math.isfinite(x) and math.isfinite(y)]
    if not finite:return ''
    xs,ys=zip(*finite);lo,hi=min(xs),max(xs);low,high=min(ys),max(ys)
    if reference:lo=low=min(lo,low);hi=high=max(hi,high)
    if hi==lo:hi=lo+1
    if high==low:high=low+1
    px=lambda x:65+(x-lo)/(hi-lo)*650
    py=lambda y:250-(y-low)/(high-low)*200
    content=[]
    for i,(name,points) in enumerate(series):
        color=('#245bb0','#b24c18','#148060')[i%3]
        finitepoints=[(x,y) for x,y in points if math.isfinite(x) and math.isfinite(y)]
        if scatter:content.extend(f'<circle cx="{px(x):.2f}" cy="{py(y):.2f}" r="2" fill="{color}"><title>{_e(name)}: {x:.5g}, {y:.5g}</title></circle>' for x,y in finitepoints)
        else:
            segments=[];segment=[]
            for x,y in points:
                if math.isfinite(x) and math.isfinite(y):segment.append((x,y))
                elif segment:segments.append(segment);segment=[]
            if segment:segments.append(segment)
            for segment in segments:
                points_text=' '.join(f'{px(x):.2f},{py(y):.2f}' for x,y in segment)
                content.append(f'<polyline fill="none" stroke="{color}" points="{points_text}"/>')
                if len(segment)==1:
                    x,y=segment[0];content.append(f'<circle cx="{px(x):.2f}" cy="{py(y):.2f}" r="3" fill="{color}"/>')
        content.append(f'<text x="{70+i*210}" y="20" fill="{color}">{_e(name)}</text>')
    if reference:content.append(f'<line x1="{px(lo):.2f}" y1="{py(lo):.2f}" x2="{px(hi):.2f}" y2="{py(hi):.2f}" stroke="#777" stroke-dasharray="4"/>')
    ticks=''.join(f'<text x="{px(x):.2f}" y="270">{x:.3g}</text>' for x in (lo,(lo+hi)/2,hi))
    ticks+=''.join(f'<text x="4" y="{py(y):.2f}">{y:.3g}</text>' for y in (low,(low+high)/2,high))
    return f'<figure><figcaption>{_e(ylabel)}</figcaption><svg viewBox="0 0 800 305" role="img" aria-label="{_e(ylabel)}"><path d="M65 45V250H730" stroke="#777" fill="none"/>{ticks}{"".join(content)}<text x="300" y="300">{_e(xlabel)}</text></svg></figure>'


def _diagnostics(root, folds, admitted):
    """Complete residual bins + bounded deterministic scatter; no whole-run join."""
    heaps={};stats={};excluded={}
    residual_edges=(-math.inf,-1.,-.5,-.25,-.1,-.05,0.,.05,.1,.25,.5,1.,math.inf)
    tail_edges=(0.,.1,.25,.5,1.,2.,math.inf)
    for fold in folds:
        if fold.get('status')=='sealed':continue
        prefix=f"fold-{fold['fold']:04d}/"
        names=[prefix+n+'.parquet' for n in ('predictions','evaluation_labels','metrics_by_time')]
        if any(n not in admitted for n in names):continue
        labelpath=root/names[1]
        required_columns=(('set','method','decision_time','symbol','prediction','status'),
                          ('decision_time','symbol','label','label_valid'),
                          ('set','method','decision_time','sse'))
        if any(not set(columns)<=set(pq.ParquetFile(root/name).schema_arrow.names)
               for name,columns in zip(names,required_columns)):
            excluded[str(fold['fold'])]='HISTORICAL_DIAGNOSTIC_SCHEMA_NOT_RECORDED'
            continue
        if pq.ParquetFile(labelpath).metadata.num_rows>MAX_LABEL_ROWS:
            # Historical runs outside this renderer budget retain metrics; no
            # unbounded fallback join or silent sample presented as full bins.
            excluded[str(fold['fold'])]='REPORT_LABEL_ROW_BUDGET'
            continue
        labels={}
        for batch in pq.ParquetFile(labelpath).iter_batches(batch_size=BATCH_ROWS):
            for r in batch.to_pylist():
                if r.get('label_valid') and r.get('label') is not None and math.isfinite(r['label']):
                    labels[(r['decision_time'],r['symbol'])]=float(r['label'])
        scored={(r['set'],r['method'],r['decision_time']) for r in _rows(root/names[2]) if r.get('sse') is not None}
        for batch in pq.ParquetFile(root/names[0]).iter_batches(batch_size=BATCH_ROWS):
            for r in batch.to_pylist():
                if r.get('method') not in ('ols','ridge') or r.get('status')!='predicted' or (r['set'],r['method'],r['decision_time']) not in scored:continue
                y=labels.get((r['decision_time'],r['symbol']));p=r.get('prediction')
                if y is None or p is None or not math.isfinite(p):continue
                key=(str(r['set']),str(r['method']));error=p-y;sq=error*error
                if not math.isfinite(sq):raise ValueError('NONFINITE_REPORT_RESIDUAL')
                stat=stats.setdefault(key,{'n':0,'sse':0.,'residual':[0]*(len(residual_edges)-1),'tail_n':[0]*(len(tail_edges)-1),'tail_sse':[0.]*(len(tail_edges)-1)})
                stat['n']+=1;stat['sse']+=sq
                for i,(a,b) in enumerate(zip(residual_edges,residual_edges[1:])):
                    if a<=error<b:stat['residual'][i]+=1;break
                for i,(a,b) in enumerate(zip(tail_edges,tail_edges[1:])):
                    if a<=abs(y)<b:stat['tail_n'][i]+=1;stat['tail_sse'][i]+=sq;break
                h=int(hashlib.sha256(f"{fold['fold']}|{r['set']}|{r['method']}|{r['decision_time'].isoformat()}|{r['symbol']}".encode()).hexdigest(),16)
                heap=heaps.setdefault(key,[]);point=(-h,p,y)
                if len(heap)<SAMPLE_PER_MODEL:heapq.heappush(heap,point)
                elif point>heap[0]:heapq.heapreplace(heap,point)
    result=[]
    fmt=lambda x: '-∞' if x==-math.inf else '∞' if x==math.inf else f'{x:g}'
    for key,stat in sorted(stats.items()):
        result.append({'set':key[0],'method':key[1],'count':stat['n'],'sample':[(p,y) for _,p,y in sorted(heaps[key],reverse=True)],
            'residual_bins':[{'bin':f'[{fmt(a)}, {fmt(b)})','count':n} for (a,b),n in zip(zip(residual_edges,residual_edges[1:]),stat['residual'])],
            'tail_bins':[{'bin':f'[{fmt(a)}, {fmt(b)})','count':n,'share':100*s/stat['sse'] if stat['sse'] else None} for (a,b),n,s in zip(zip(tail_edges,tail_edges[1:]),stat['tail_n'],stat['tail_sse'])]})
    return result,excluded


def write_multifactor_reports(root: Path, summary: dict[str, object], folds: list[dict[str, object]], *,
                              output_root: Path | None = None, verified_files=None, provenance=None, matrix_reference=None):
    destination=output_root or root
    admitted=set(verified_files) if verified_files is not None else {p.relative_to(root).as_posix() for p in root.rglob('*.parquet')}
    def tablefile(name, maximum=MAX_TABLE_ROWS):return _rows(root/name,maximum) if name in admitted else []
    spec=json.loads((root/'resolved_config.json').read_text()) if (root/'resolved_config.json').is_file() else {}
    overall=tablefile('metrics_summary.parquet') or summary.get('metrics',[])
    phases=tablefile('metrics_by_phase.parquet');byfold=tablefile('metrics_by_fold.parquet')
    byfold=[r for r in byfold if {'set','method','fold'}<=set(r)]
    comparisons=tablefile('comparison_summary.parquet');pairfold=tablefile('comparisons_by_fold.parquet')
    coefficients=[];correlations=[];counts=Counter()
    for fold in folds:
        if fold.get('status')=='sealed':continue
        prefix=f"fold-{fold['fold']:04d}/"
        if len(correlations)+len(fold.get('correlations',[]))>MAX_TABLE_ROWS:
            raise ValueError('REPORT_CORRELATION_ROW_BUDGET')
        coefficients.extend(tablefile(prefix+'coefficients.parquet',MAX_COEFFICIENT_ROWS-len(coefficients)))
        correlations.extend({'fold':fold['fold'],**r,'correlation_value':r.get('correlation')} for r in fold.get('correlations',[]))
        metricfile=prefix+'metrics_by_time.parquet'
        if metricfile in admitted:
            for r in tablefile(metricfile):
                if r.get('reason') or r.get('spread_reason'):
                    counts[(fold['fold'],r['set'],r['method'],r.get('reason') or r.get('spread_reason'))]+=1
                    if len(counts)>MAX_TABLE_ROWS:raise ValueError('REPORT_EXCLUSION_ROW_BUDGET')
    exclusions=[dict(fold=f,set=s,method=m,reason=r,count=n,observation_scope='decision_times') for (f,s,m,r),n in sorted(counts.items())]
    # Row exclusions are separate from time-point metric reasons. Stream them;
    # counting a label once does not multiply it by the number of models.
    row_counts=Counter()
    for fold in folds:
        if fold.get('status')=='sealed':continue
        for filename,scope in (('training_exclusions','training_rows'),('predictions','oos_predictions'),('evaluation_labels','evaluation_labels')):
            name=f"fold-{fold['fold']:04d}/{filename}.parquet"
            if name not in admitted:continue
            parquet=pq.ParquetFile(root/name)
            if 'reason' not in parquet.schema_arrow.names:continue
            columns=['reason']+([c for c in ('set','method') if c in parquet.schema_arrow.names])
            for batch in parquet.iter_batches(batch_size=BATCH_ROWS,columns=columns):
                for row in batch.to_pylist():
                    if row['reason']:row_counts[(fold['fold'],row.get('set','—'),row.get('method','—'),row['reason'],scope)]+=1
                    if len(row_counts)+len(counts)>MAX_TABLE_ROWS:raise ValueError('REPORT_EXCLUSION_ROW_BUDGET')
    exclusions.extend(dict(fold=f,set=s,method=m,reason=r,count=n,observation_scope=scope) for (f,s,m,r,scope),n in sorted(row_counts.items()))
    diagnostics,diagnostic_limits=_diagnostics(root,folds,admitted)
    raw={'renderer_version':REPORT_VERSION,'summary':summary,'spec':spec,'metrics':overall,'phases':phases,
         'fold_metrics':byfold,'comparisons':comparisons,'comparisons_by_fold':pairfold,'folds':[{k:v for k,v in f.items() if k not in ('models','correlations')} for f in folds],
         'coefficients':coefficients,'exclusions':exclusions,'diagnostics':diagnostics,'diagnostic_limits':diagnostic_limits,
         'provenance':provenance,'matrix_reference':matrix_reference,'training_metrics':'not_recorded'}
    payload=json.dumps(raw,ensure_ascii=False,sort_keys=True,default=str,allow_nan=False)
    if len(payload.encode())>128*1024**2:
        raise ValueError('REPORT_EMBEDDED_EVIDENCE_BYTE_BUDGET')
    download=base64.b64encode(payload.encode()).decode()
    core=['set','method','mean_ic','mean_rank_ic','r2_test_mean','skill_vs_train_mean','mae','rmse','mse','mean_spread','ic_count','rank_ic_count','evaluated','numeric_count','coverage']
    fold_bounds={f['fold']:f for f in folds}
    rendered_folds=[{**r,'start':fold_bounds.get(r['fold'],{}).get('test_start'),'end':fold_bounds.get(r['fold'],{}).get('test_end'),'phase_name':r.get('phase')} for r in byfold]
    for language,text in LABELS.items():
        sections=[]
        def section(key,body):sections.append(f'<section id="{key}"><h2>{text[key]}</h2>{body}</section>')
        scope_keys=('horizon','train_length','test_length','step','base_interval','decision_interval','entry_delay_bars','start','end','validation_start','holdout_start')
        scope_zh=('预测未来期限','训练长度','测试块长度','滚动步长','基础周期','决策周期','入场延迟（基础 bar 数）','总开始（UTC）','总结束（UTC）','验证开始（UTC）','封存留出开始（UTC）')
        scope_en=('Forward horizon','Training length','Test length','Rolling step','Base interval','Decision interval','Entry delay (base bars)','Start (UTC)','End (UTC)','Validation start (UTC)','Sealed holdout start (UTC)')
        scope='<dl>'+''.join(f'<dt>{_e(label)}</dt><dd>{_e(spec.get(k) if spec.get(k) is not None else text["not_recorded"])}</dd>' for k,label in zip(scope_keys,scope_zh if language=='zh-CN' else scope_en))+'</dl>'
        scope+=f'<p>{text["status"]}: {_e(_label(summary.get("status"),text,language))} · {_e(summary.get("run_id",""))}</p><p>{text["disclaimer"]}</p><p>{text["sealed_help"]}</p>'
        scope+=_table([{'fold':f['fold'],'phase_name':f.get('phase'),'start':f.get('test_start'),'end':f.get('test_end'),'status':f.get('status'),'reason':f.get('reason'),'purged_rows':f.get('purged_rows'),'train_rows':f.get('train_rows'),'train_times':f.get('train_times')} for f in folds],['fold','phase_name','start','end','status','purged_rows','train_rows','train_times','reason'],text,language)
        section('scope',scope)
        section('overall',_metric_tables(overall,[],text,language)+f'<p>{text["r2_help"]}</p><p>{text["unit_help"]}</p>')
        phasebody=_metric_tables([{**r,'phase_name':r.get('phase')} for r in phases],['phase_name'],text,language)
        decay=any(r.get('method') in ('ols','ridge') and r.get('mean_rank_ic') is not None and r['mean_rank_ic']>0 and any(p.get('set')==r.get('set') and p.get('method')==r.get('method') and p.get('phase')=='validation' and p.get('mean_rank_ic') is not None and p['mean_rank_ic']<r['mean_rank_ic'] for p in phases) for r in overall)
        if decay:phasebody+=f'<p class="notice">{text["decay"]}</p>'
        section('phase',phasebody)
        charts=[]
        for feature_set in sorted({r['set'] for r in byfold}):
            for metric in ('mean_rank_ic','mean_ic','r2_test_mean','mae','rmse','skill_vs_train_mean'):
                series=[]
                for method in ('equal_weight','ols','ridge'):
                    if method=='equal_weight' and metric in ('r2_test_mean','mae','rmse','skill_vs_train_mean'):continue
                    pts=[]
                    for r in byfold:
                        if r['set']!=feature_set or r['method']!=method:continue
                        v=math.sqrt(r['mse']) if metric=='rmse' and r.get('mse') is not None else r.get(metric)
                        pts.append((float(r['fold']),float(v)*(100 if metric in ('mae','rmse','skill_vs_train_mean') else 1) if v is not None else float('nan')))
                    series.append((text[method],sorted(pts)))
                charts.append(_chart(series,feature_set+' · '+text[metric],xlabel=text['fold']))
        section('folds',''.join(charts)+_table(rendered_folds,['fold','phase_name','start','end']+core,text,language))
        compkeys=['candidate','reference','mean_delta_ic','mean_delta_rank_ic','paired_delta_ic_count','paired_delta_rank_ic_count','mean_delta_spread','mean_mse_reduction','paired_mse_reduction_count']
        def paired(rows):
            return [{**r,**{k:str(r.get(k,'')).replace('/equal_weight','/'+text['equal_weight']) for k in ('candidate','reference')}} for r in rows]
        section('comparison',_table(paired(comparisons),compkeys,text,language)+_table(paired(pairfold),['fold']+compkeys,text,language)+f'<p>{text["dependence"]}</p>')
        diagbody=f'<p>{text["sample_help"]}</p><p>{text["train_help"]}</p>'
        if not diagnostics:diagbody+=f'<p>{text["not_recorded"]}</p>'
        for d in diagnostics:
            title=d['set']+' / '+text[d['method']]
            diagbody+=f'<h3>{_e(title)}</h3><p>{text["sample"]}: {len(d["sample"])} / {d["count"]}</p>'
            diagbody+=_chart([(title,d['sample'])],text['actual'],scatter=True,xlabel=text['prediction'],reference=True)
            diagbody+=f'<h4>{text["residual"]}</h4>'+_table(d['residual_bins'],['bin','count'],text,language)
            diagbody+=_table(d['tail_bins'],['bin','count','share'],text,language)
        if diagnostic_limits:
            diagbody+=('<p>以下滚动块的诊断未记录、旧字段不兼容或超过每块20万标签行的读取上限：' if language=='zh-CN' else '<p>Diagnostics unrecorded, historical schema unsupported, or above 200000 label rows per block: ')+_e(', '.join(diagnostic_limits))+'</p>'
        section('diagnostic',diagbody)
        coefcharts=[]
        groups={}
        for row in coefficients:
            if not {'set','method','feature','fold','coefficient'}<=set(row) or row['coefficient'] is None:continue
            groups.setdefault((row['set'],row['feature']),{}).setdefault(row['method'],[]).append((float(row['fold']),float(row['coefficient'])))
        for (feature_set,feature),methods in sorted(groups.items()):
            coefcharts.append(_chart([(text[m],sorted(v)) for m,v in sorted(methods.items()) if m in ('ols','ridge')],feature_set+' / '+feature,xlabel=text['fold']))
        section('coef',f'<p>{text["train_help"]}</p><details><summary>{text["coef"]}</summary>'+''.join(coefcharts)+_table([{**r,'phase_name':r.get('phase')} for r in coefficients],['fold','phase_name','set','method','feature','coefficient','intercept','alpha','training_mean'],text,language)+'</details>')
        section('correlation',_table(correlations,['fold','a','b','correlation_value'],text,language))
        section('exclusions',_table(exclusions,['fold','observation_scope','set','method','reason','count'],text,language))
        audit_names=set(admitted)|{n for n in ('summary.json','resolved_config.json','plan.json','input_manifest.json','signal_manifest.json') if (root/n).is_file()}|{'manifest.json'}
        audit_names.update(f"fold-{f['fold']:04d}/fold.json" for f in folds if (root/f"fold-{f['fold']:04d}/fold.json").is_file())
        links=''.join(f'<li><a href="{_e(quote(os.path.relpath(root/name,destination)))}">{_e(name)}</a></li>' for name in sorted(audit_names))
        mapping={k:text.get(k,k) for k in core+compkeys}
        matrix_text=text['matrix']
        if matrix_reference:
            matrix_link=quote(os.path.relpath(Path(matrix_reference['path'])/f'report.{language}.html',destination))
            matrix_text=('已校验并关联 Matrix 研究结果：' if language=='zh-CN' else 'Verified linked Matrix research result: ')+f'<a href="{_e(matrix_link)}">{_e(matrix_reference["run_id"])}</a>'
        section('audit',f'<p>{matrix_text}</p><p>{text["missing"]}</p><p>{text["renderer"]}: {REPORT_VERSION}</p><p>{text["source"]}: {_e((provenance or {}).get("source_manifest_sha256",text["not_recorded"]))}</p><a download="prediction-evidence.json" href="data:application/json;base64,{download}">{text["raw"]}</a><details><summary>{text["mapping"]}</summary><pre>{_e(json.dumps(mapping,ensure_ascii=False,indent=2))}</pre></details><ul>{links}</ul>')
        page=f'''<!doctype html><html lang="{language}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{text['title']}</title><style>body{{font:15px/1.6 system-ui;color:#18243a;max-width:1400px;margin:2rem auto;padding:1rem;background:#f5f7fa}}section{{background:white;padding:1.5rem;margin:1rem 0;border-radius:10px}}h1,h2{{color:#183a65}}table{{border-collapse:collapse}}td,th{{border:1px solid #dce2eb;padding:.5rem;white-space:nowrap}}th{{background:#edf3fb;position:sticky;top:0;white-space:normal;min-width:95px;max-width:200px}}.scroll{{overflow:auto;max-height:620px}}dl{{display:grid;grid-template-columns:1fr 2fr}}dt{{font-weight:bold}}dd{{margin:0}}figure{{display:inline-block;width:min(100%,650px);margin:1rem 0}}svg{{width:100%;height:auto}}svg text{{font-size:12px}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;max-height:650px;overflow:auto}}.notice{{background:#fff3dc;padding:1rem}}a{{color:#245bb0}}</style></head><body><nav><a href="report.en.html">English</a> · <a href="report.zh-CN.html">简体中文</a></nav><h1>{text['title']}</h1>{''.join(sections)}</body></html>'''
        (destination/f'report.{language}.html').write_text(page,encoding='utf-8')
    (destination/'report.html').write_bytes((destination/'report.en.html').read_bytes())
