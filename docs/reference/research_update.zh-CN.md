# 研究功能更新与兼容说明

[English](research_update.md) · [变更记录](../../CHANGELOG.zh-CN.md#unreleased)

本说明覆盖截至 [A60](../acceptance/A60.md) 的未发布变更。Python 包版本仍为 0.1.0。
复现实验时要记录 Git 提交与依赖锁。请按[安装说明](../../README.zh-CN.md)准备环境。
运行依赖已加入 NumPy、scikit-learn 和 CVXPY。

## 按研究问题选择入口

| 研究问题 | 使用入口 | 重点检查 |
|---|---|---|
| 因子能否给未来收益排序？ | [Quick Research](quick_research_reports.zh-CN.md) | 对齐标的、区间、K 线和预测期限，区分缺失与零值。 |
| 模型比等权更有用吗？ | [多因子研究](multifactor_research.zh-CN.md) | 比较等权、OLS、Ridge 的滚动样本外预测。每轮训练只用截止时已知的标签。 |
| 固定配仓后能否覆盖成本？ | [Fast Matrix](matrix_reports.zh-CN.md) | 审阅并冻结基准组合，检查费用、换手与敞口。这一步可选。 |
| 策略实际会怎样成交？ | [Event 策略研究](strategy_research.zh-CN.md) | 审阅成交时点、仓位和退出规则。先冻结有限组参数，人工选定候选后再开启独立检验。 |

已有策略可以直接用 Event。复用保存的信号时，用 `bfbt agent strategy` 或 `bfbt research strategy`。
周期调仓选 `periodic_rank`，保留原持仓或分批到期见[排名模板](rank_templates.zh-CN.md)中的
`buffered_rank` 和 `cohort_rank`。按条件入场可选固定退出 `conditional_fixed` 或追踪退出
`conditional_trailing`。当前[风险与成本约束配仓](risk_allocation.zh-CN.md)只支持周期排名，
按决策时已知的历史数据估计风险，并记录约束、降级和实际持仓。回归系数不能直接当作持仓比例。

## 保留旧结果，按需升级

- 从已验证产物向新目录重建 [Quick](quick_research_reports.zh-CN.md)、
  [多因子](multifactor_research.zh-CN.md) 或 [Matrix](matrix_reports.zh-CN.md) 报告。
  离线分享时保留分页目录和原始证据链接的相对位置。
- 新 Matrix 局部缺价方案在冻结前审阅 `matrix_missing_price.audit_storage: {}`。
  省略该字段保留旧格式。旧检查点留在原环境，不跨格式续算。
  [容量暂停](matrix_audit_storage.zh-CN.md)与策略经济资格分别判断。
- Event 按每份合约的实际时点[结算资金费](event_funding.zh-CN.md)。仅凭源事件无法证明记录完整。
  旧版启用资金费的检查点不能跨此变更恢复。缺失费率可能产生待确认费用。
- 默认仍为简化全仓。[逐仓模式](../../configs/backtest_event.example.yaml)须开启强平并提供完整基础标记价格。
  提前冻结杠杆、维持保证金率和强平附加费率。该情景没有模拟交易所完整阶梯和自动减仓机制。

## 独立的预测市场研究

用 `bfbt agent prediction schema` 查看 [BTC 五分钟涨跌研究](prediction_btc_5m.zh-CN.md)的输入要求。
本地场次和份额盘口可用于频率规则与单方向卖价区间规则。中文报告分别列出成交、手续费与延迟兑付，
回撤按已实现损益计算。该模块不提供实时行情、下单或自动上线功能。
