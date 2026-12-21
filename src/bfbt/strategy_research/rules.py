"""Discoverable recipes; new economic operators require reviewed source development."""
from bfbt.strategy_research.contracts import StrategySpec

RULES = {
    "rank_level": {"version": "1", "zh": "进入截面前部排名", "en": "Top eligible cross-section", "unit": "quantile"},
    "rank_cross": {"version": "1", "zh": "从阈值外进入前部排名；首次观察不触发", "en": "Cross into top ranks; first observation does not trigger", "unit": "quantile"},
    "score_level": {"version": "1", "zh": "方向调整后分数达到阈值", "en": "Directional score reaches threshold", "unit": "explicit signal unit"},
    "score_cross": {"version": "1", "zh": "分数向上穿越阈值；首次观察不触发", "en": "Score crosses threshold; first observation does not trigger", "unit": "explicit signal unit"},
    "timeout": {"version": "1", "zh": "从实际开仓成交起计算最长持有", "en": "Maximum holding time since actual entry fill", "unit": "seconds"},
    "fade": {"version": "1", "zh": "可用信号衰减退出；缺信号保持风险管理", "en": "Available directional score fades; missing scores do not liquidate", "unit": "signal unit"},
    "risk_exits": {"version": "native-v2", "zh": "原生固定止盈止损和追踪退出", "en": "Native fixed and trailing risk exits", "unit": "return fraction"},
}

def capabilities():
    return {"version": "strategy-capabilities/v1", "backend": "event", "matrix_role": "fixed prediction benchmark only",
            "margin_models": {
                "simple_cross": {"default": True, "enforce_liquidation": False},
                "isolated": {
                    "version": "isolated/v1",
                    "zh": "逐合约隔离保证金，每根基础标记 K 线强平检查。费率为研究假设。",
                    "en": "Per-symbol collateral, liquidation on each base mark bar, frozen scenario rates.",
                    "required": ["capital.isolated.maintenance_margin_rate",
                                 "capital.isolated.liquidation_fee_rate", "risk.leverage",
                                 "market.mark_bars", "mark_version"],
                    "settings": {"capital.margin_model": "isolated", "valuation.price": "mark_close",
                                 "risk.enforce_liquidation": True},
                    "example": "configs/backtest_event.example.yaml",
                    "documentation": "docs/design/event.md",
                },
            },
            "rules": RULES, "templates": ["periodic_rank", "conditional_fixed", "conditional_trailing", "buffered_rank", "cohort_rank"],
            "schema": StrategySpec.model_json_schema(),
            "template_details": {
                "buffered_rank": {"zh":"排名缓冲轮换","en":"Buffered rank rotation","parameters":["entry.threshold","buffer_exit_quantile","rebalance","allocation.max_positions"],
                    "example":{"name":"排名缓冲示例","template":"buffered_rank","side":"long","entry":{"operator":"rank_level","threshold":0.1,"unit":"quantile"},"buffer_exit_quantile":0.25,"allocation":{"mode":"equal_weight","max_positions":10},"rebalance":"1d"},
                    "semantics":"Retain actual holdings inside exit band, then fill vacancies from entry band; missing signals retain holdings; no automatic reversal."},
                "cohort_rank": {"zh":"分批到期持有","en":"Staggered fixed-horizon cohorts","parameters":["entry.threshold","rebalance","cohort_count","cohort_positions","allocation.max_positions"],
                    "example":{"name":"每日一批持有五天示例","template":"cohort_rank","side":"long","entry":{"operator":"rank_level","threshold":0.1,"unit":"quantile"},"allocation":{"mode":"equal_weight","max_positions":60},"rebalance":"1d","cohort_count":5,"cohort_positions":10},
                    "semantics":"Gross/count budget per new batch; actual quantities held to fill-clock expiry; native net fills and costs; conflicting-side new lots skipped; overdue exits pause new batches; native risk exits apply to aggregate symbol holdings."}},
            "composition": "validated recipes of registered operators; no arbitrary Python",
            "allocators": ["fixed_notional", "equity_fraction", "equal_weight", "score_weight", "risk_optimized", "risk_equal_weight"],
            "risk_allocation":{"version":"risk-allocation/v1","templates":["periodic_rank"],
                "zh":"共用风险估计与仓位求解，模板限制可调整范围；在决策收盘冻结目标，后续开盘仅执行",
                "en":"Shared causal risk/cost allocator; decision-close targets, later native execution",
                "history_commands":["risk-from-bars","risk-publish"],"reports":["review","allocation","comparison","confirmation"],
                "fallback":"only proven infeasible changes tier; invalid input or numerical failure is reduce-only",
                "objective":"risk and transaction costs; score ranks symbols, not expected-return optimization"}}


def validate_binding(strategy, signal, backtest):
    if not strategy.entry.operator.startswith("rank") and strategy.entry.unit != signal.unit:
        raise ValueError("absolute score threshold unit must match the bound signal")
    if strategy.template == "conditional_fixed":
        exits = backtest.risk.symbol_exits
        if exits.trailing_stop.enabled: raise ValueError("use conditional_trailing for trailing exits")
        if not (exits.stop_loss.enabled or exits.take_profit.enabled or strategy.max_hold_seconds or strategy.fade_threshold is not None):
            raise ValueError("conditional strategy must declare an exit")
    if strategy.template == "conditional_trailing" and not backtest.risk.symbol_exits.trailing_stop.enabled:
        raise ValueError("trailing template requires a native trailing-stop rule")
    if strategy.template in {"conditional_fixed", "conditional_trailing"} and backtest.portfolio.holding.existing_signal != "ignore":
        raise ValueError("v1 conditional templates require existing_signal=ignore")
