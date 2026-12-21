# Event 缺价处理

[English](missing_price_policy.md)

新建 Event 任务时，将自动政策显式冻结进完整配置：

```yaml
backtest:
  config_version: v2
  missing_price:
    policy_version: automatic-missing-price/v1
    protection_after_seconds: 300
    significant_stale_equity_fraction: 0.2
    significant_unobservable_seconds: 86400
```

这只是完整配置的一部分，不是可单独运行的配置。省略该字段保留历史遇错停止语义；不要
为启用新行为而修改旧 run 或历史配置。本文不授予执行权限，Fast Matrix 不支持此政策。

缺真实开盘时跳过新增风险，保留减仓和平仓意图，在恢复后的首个真实可执行开盘成交。
估值替代不会产生真实成交。连续不可观察超过阈值后，发出独立数据保护退出并暂停账户
新增风险；有效阈值至少为一个基础执行周期。资金费继续按单独冻结的费率政策处理。

查看报告的“缺价影响”和 `missing_price.json`。期末无法成交的仓位仍在账面，技术发布
成功可以同时带有研究限制；审计导航保留全部缺价事件。陈旧平线不能证明低风险；保护
退出可能改变经济路径，也不保证偏差方向保守。受影响持仓比例按持仓时点样本统计，
不是不同币种的占比。

完整合同见[设计文档](../design/missing_price_recovery.md)。
