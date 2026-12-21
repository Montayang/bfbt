"""Complete offline Matrix gap audit, with explicit data qualifications."""
import html
import json


def render_gap_section(result):
    s=result.missing_price_summary
    def e(value):return html.escape(str(value),quote=True)
    fields=(('技术状态 / Technical status',s['technical_status']),
            ('研究可信度 / Research qualification',s['research_status']),
            ('跳过新增次数 / Skipped additions',s['skipped_additions']),
            ('跳过新增金额 / Skipped notional (USDT)',s['skipped_notional']),
            ('待减仓次数 / Delayed reductions',s['delayed_reductions']),
            ('恢复成交次数 / Delayed fills',s['executed_delayed_reductions']),
            ('延迟成交成本 / Delayed fill costs (USDT)',s['delayed_fees']),
            ('最大陈旧秒数 / Maximum staleness (seconds)',s['max_stale_seconds']),
            ('最大受影响敞口占权益 / Maximum affected exposure/equity',s['max_affected_equity_fraction']),
            ('受影响持仓观测比例 / Affected holding observations',s['affected_holding_fraction']),
            ('未确认资金费事件 / Unconfirmed funding events',s['unconfirmed_funding_events']),
            ('未确认费用对应名义敞口 / Unconfirmed fee notional (USDT)',s['unconfirmed_funding_notional']),
            ('真实完全平仓 / All positions really closed',s['all_positions_really_closed']))
    rows=''.join(f'<tr><th>{e(k)}</th><td>{e(v)}</td></tr>' for k,v in fields)
    # Every audit event is retained, not downsampled with the equity display.
    audit=result.gap_audit
    keys=['cursor','timestamp','symbol','event','signal_time','due_time','quantity','amount','price','price_time','price_source','stale_seconds','detail']
    body=''.join('<tr>'+''.join(f'<td>{e(r.get(k))}</td>' for k in keys)+'</tr>' for r in audit.iter_rows(named=True))
    return f'''<section><h2>缺价与执行限制 / Missing prices and execution limits</h2>
<p>估值不是成交价格；受影响敞口不是实际损失上界。 / Valuation does not permit a fill; affected exposure is not a loss bound.</p>
<p>费用未确认时，净值不包含未知费用；不能把技术完成理解为结论可靠。 / Unknown fees are excluded from provisional equity; technical completion does not establish reliable conclusions.</p>
<table>{rows}</table><h3>期末未平仓 / Terminal open positions</h3><pre>{e(json.dumps(s['terminal_open_positions'],ensure_ascii=False,sort_keys=True,indent=2))}</pre>
<h3>未完成减仓 / Pending reductions</h3><pre>{e(json.dumps(s['pending_reductions'],ensure_ascii=False,sort_keys=True,indent=2))}</pre>
<details><summary>完整缺价审计 / Complete gap audit</summary><div style="overflow:auto;max-height:650px"><table><thead><tr>{''.join(f'<th>{e(k)}</th>' for k in keys)}</tr></thead><tbody>{body}</tbody></table></div></details></section>'''
