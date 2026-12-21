# Event 逐合约资金费

Event 按真实的 `symbol + funding_time` 消费资金费。A 在04:00结算，不意味着其他持仓也应在04:00结算；不同周期、历史周期变化、非整点和毫秒时刻都不需要人为对齐。账户、仓位、风险退出仍由原生 Event 引擎处理。

## 默认与配置

新版本所有启用资金费的 Event 入口默认采用真实事件模式；旧配置省略新增字段仍能读取、序列化保持不变，但错误的全市场结算推断已经修正，因此新运行身份与旧运行不同。

在完整 Event 配置中可显式冻结默认政策：

```yaml
execution:
  funding:
    enabled: true
    missing_policy: error
    event_policy:
      policy_version: event-symbol-funding/v1
      event_schedule: source_events
      rate_missing: error
      price_missing: causal_last
      max_evidence_symbols: 100000
```

真实事件模式只检查已提供的逐合约事件。其他合约没有事件不会生成假缺费警告，也不证明数据完整。一个合约完全没有记录、或最后一条记录之后仍有持仓，都不能据此宣称零费用。版本化资金费源仍是标准任务输入；空的、具有正确 schema 的数据集也必须如实保留完整性限制。

`funding_rate=0` 是合法真实零费率；`null` 是未知费率，由 `rate_missing` 决定报错或保留未确认费用。NaN、无穷、非数值、重复事件键和无效非空计费价格直接拒绝。未确认费用不伪造金额，暂不进入权益，报告明确保留限制。

省略 `event_policy` 时，原 `missing_policy=error` 映射为费率缺失报错；旧 `exclude_symbol` / `assume_zero` 映射为保留未确认费用，不新增删币、零费率记录或完整性证明。显式 `event_policy` 的费率政策优先。新任务应显式冻结语义；不以 `assume_zero` 或关闭资金费修复时钟问题。

## 独立应结算清单

只有具有独立、可信的逐合约义务证据时，才选择：

```yaml
execution:
  funding:
    enabled: true
    missing_policy: error
    event_policy:
      event_schedule: explicit_obligations
      rate_missing: retain_unconfirmed  # 或 error；必须审阅冻结
      price_missing: causal_last
      obligations:
        path: /ABSOLUTE/OWNED/data/backtest/evidence/funding-obligations.parquet
        sha256: REPLACE_WITH_64_LOWERCASE_HEX_DIGITS
        version: independent-calendar-v1
        evidence: 独立结算证据的来源和取得方式，须经研究审阅
        coverage_start: '2025-01-01T00:00:00Z'
        coverage_end: '2026-01-01T00:00:00Z'
        symbols: [BTCUSDT, ETHUSDT]
```

文件必须是不可变 Parquet，包含 `symbol`、`funding_time`、`known_at`，UTC时间、键唯一。`known_at <= funding_time` 记录该义务最早可知时间；引擎检查时间约束和文件 hash，不能替研究员证明证据真实独立。不得从未来费率事件倒推历史周期，或从同一有缺口的事件流自制清单再称作完整性验证。

声明的合约范围必须涵盖曾有持仓的合约，时间覆盖必须涵盖完整执行区间及成交尾部，包括结束边界的结算。所有已提供源事件须与清单一致，未知覆盖、未来可知证据、冲突或变更的文件明确拒绝。清单中的事件单独推进，所有合约同时漏掉某时刻也能检出；没有实际持仓则记录无持仓事件，不虚构费用。

该设计复用 Matrix 的逐合约义务理念，并增加冻结证据和可知时间检查；Event 不调用 Matrix 账户。Matrix 的 `matrix_missing_price.funding_event_schedule` 仍为独立合同。

## 持仓与价格时序

每个基础 bar 内，开盘成交后的实际数量用于其内部的资金费事件。收盘边界资金费先于该收盘的 `same_bar_trigger` 风险成交，也先于下一根同刻开盘的平仓、换向和开仓。首次执行开始边界则在初始开盘成交之前消费，因此初始空仓不付费。跨块边界属于前一块，恢复不会再次扣费。

此顺序保留原实现；旧设计概述曾把收盘风险成交写在资金费之前，现已更正。粗粒度 bar 的风险触发成交仍使用原有标记时刻，不能从日级 high/low 推断真实盘中持仓路径。

计费优先使用真实事件携带的正有限 `mark_price`。缺该价格时，`price_missing=error` 明确报计费缺价；`causal_last` 使用当时可见的标记/成交开盘价或此前真实估值，保存来源、可见时间和估计标志。只有事件恰在收盘时才能使用本 bar 收盘价；内部事件不能提前读取它。估值替代不等于可成交价格。

小时、日级回放仍逐个消费内部事件，不日聚合。仓位变化时，日聚合现金流一般不等价；若要表达更细的实际成交路径，需要更细基础时钟与相应输入。

## API、资源和证据

```python
result = run_v2_backtest(
    strategy, targets, rankings, trade_bars, mark_bars, funding,
    config=config, base_interval="1h", portfolio_version=portfolio_version,
    bars_dataset_version=bars_version, mark_dataset_version=mark_version,
    funding_dataset_version=funding_version,
    execution_start=start, execution_end=end,
)
# config.execution.funding.event_policy 同样传入 chunked、回放、参数实验和 A51/A52。
# 独立清单由冻结配置绑定，不靠某个会话额外拼接调用参数。
summary = result.result.diagnostics["funding"]
exact_events = result.funding_events  # 连续为 DataFrame；分块为 LazyFrame
```

新增政策、清单路径/hash/版本/范围/来源全部进入配置和运行身份；资金费语义版本也进入启用资金费的 Event 运行身份。清单按块过滤、投影、行数门后读取；源输入同样受块行数门控制，没有“全市场×统一时钟”稠密表。逐事件推进游标，证据状态按 `max_evidence_symbols` 有界保留，独立于实际持仓上限。分块执行继续使用原资源监督、租约和原子提交机制，不新增调度器。

显式 Event 资金费政策使 `backend: auto` 路由到 Event，不会被 Matrix 静默忽略。未显式提供执行边界的非缺价原生切片，资金费跟随其实际行情执行时钟；指定边界时必须覆盖该时钟，不能剪掉实际执行尾部的事件。缺价空行情切片应明确提供执行起止；标准应用已传递这些边界。

标准直接 Event、信号回放、共享参数回放和 A51/A52 发布都接通原生资金费审计。标准 Event 数据扫描显式保留结束边界的事件；其他数据扫描默认右开语义不变。

发布新增 `funding.json` 和 `tables/funding_events.parquet`，进入不可变文件清单和审计身份；遗漏新审计的消费者被拒绝。中英文报告显示已结算现金流、已知缺失义务、事件未知费率、计价估计与完整性资格，并链接全部精确事件。每合约的首次/末次已观察源事件只表示已提供事实，不代表推定源覆盖终点或预期周期。无结算义务的普通时刻不会堆成缺失警告。

审计格式为 `event-funding-events/v1`，`source_event_present` 明确区分真实源记录与仅由清单揭示的缺失事件。清单事件即使无持仓，仍计入数据缺口并保留审计；没有实际费用敞口则不生成未确认费用。数据缺口计数和有持仓的未确认费用计数分别披露。

## 升级与旧任务

有资金费的新检查点使用 `event-funding-v2-state/v6`，内部资金费状态 `event-funding-state/v1` 保留结算边界、计价证据及累计统计，同时保存原有缺价和 A51/A52 策略状态。旧检查点仍可读取，资金费关闭时旧 codec 输出不变；旧有资金费检查点不得在新合同下续算。

历史 run、报告、冻结配置和检查点不改写。旧失败任务须获得新的研究执行授权，创建新任务、重新审阅冻结；经验证且身份匹配的原始数据、因子和信号可复用。曾做过日聚合、零填充等变换的资金费不能直接冒充原始事件源。退市无法退出、行情消失和资金费完整性限制仍保留，消除假缺费不等于策略通过。

见 [A54 验收](../acceptance/A54.md)、[部署检查](../maintainer/OPERATIONS.md#fixed-release-adoption)。本次开发不部署、不管理成员、不启动真实研究。
