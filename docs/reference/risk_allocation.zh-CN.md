# 风险与成本约束仓位分配

风险分配是现有策略研究的可选分配方式，不是新账户引擎。研究员提出目标，外部 Agent 查询
`capabilities/schema`、解释取舍并生成策略单；冻结后由确定性模块估计风险、求目标，Event
负责实际成交、保证金、资金费和退出。没有内嵌语言模型，也不连接实盘。

研究员自然语言完整例子见[协作使用手册](../guides/risk_allocation_workflow.zh-CN.md)。
常规有限委托连续完成必要步骤，不逐命令要求确认；保留关键范围/成本、人工选择和最终检验决定。

## 第一版能力

只支持 `periodic_rank` 的 `long/short/long_short`。`risk_optimized` 降低估计风险及交易成本；
`risk_equal_weight` 为共用风险资格池的等权对照，只诊断、不强制优化器风险限制。
普通等权/分数权重、条件持有、排名缓冲、分批持有保持原合同。未知绑定失败关闭。

决策时间=UTC epoch+`decision_offset_seconds`，再按 `rebalance` 重复。每日北京时间08:05
对应 `rebalance: 1d, decision_offset_seconds: 300`。基础周期为1m、delay=1时，08:05
冻结目标，最早08:06成交。首个决策恰好在执行起点时，可使用已知的初始现金与历史风险，
不读取开盘价；后续使用决策收盘的实际持仓和因果估值。未来开盘只能阻止/缩减新增，不能
重新求解。延迟须短于调仓周期，偏移须对齐基础时钟。

冻结的是权重；成交时仍由原生Event依据当时权益和价格换算数量。因此计划与实际数量及成本
可以不同，报告分开记录；风险估计失效时连价格漂移造成的补仓也禁止。

## 风险输入

标准风险历史为不可变 `risk-history/v1` manifest，引用 `returns.parquet` 与来源 hash。
列为 UTC `return_time`、UTC `known_at`、`symbol`、`simple_return`。收益终点为UTC日界，
known_at不得早于收益终点；允许延迟可见。真实零合法，null/NaN/Inf/≤-100%和重复键拒绝。

`risk-from-bars` 从已准备的行情派生：要求单一明确版本/周期、完整bar、整日无缺口/重复、
合法收盘和相邻完整日，181个完整日价格才能构造180个日收益。不把缺日跨接成一天收益。
日界为UTC00:00，按原生bar合同假定收盘时可知；若有额外发布延迟，必须使用带真实known_at
的外部输入，不能冒充该适配器已证明的事实。`native_complete_days` 证明的是结构与该合同，
不证明交易所源永无遗漏、当时Universe完整或未来可成交。

`risk-publish` 接受显式外部收益，标注 `unverified_external`，仅可研究，独立确认拒绝。
所有来源须在任务/显式只读根下，数据与Universe身份必须与请求匹配。无自动下载。

每次决策仅取已知的最近N个共同完整日；Ledoit–Wolf年化协方差、带截距OLS基准Beta，
一年365日。基准方差为零使Beta不可用，不返回假零。缺窗币不新开；旧仓风险未知时保持
真实持仓及限定状态，不把它丢出风险计算。最多128标的（含基准，配置硬上限512）、
最多730日窗口；先过滤/投影和预算检查，再collect。

## 策略配置

下面是完整 ResearchRequest 中需要由Agent绑定的增量字段，非完整可执行请求：

```yaml
strategy:
  template: periodic_rank
  side: long_short
  rebalance: 1d
  decision_offset_seconds: 300
  allocation:
    mode: risk_optimized
    max_positions: 40
    optimizer:
      lookback_days: 180
      benchmark: BTCUSDT
      gross: 1.0
      min_weight: 0.01
      max_weight: 0.05
      max_beta: 0.10
      max_volatility: 0.15
      tiers: [1.0, 0.75, 0.5, 0.25]
      cost_weight: 1.0
      cost_scale: 0.0005
risk_history: {path: "<pinned manifest>", sha256: "<actual hash>", bytes: 1234}
```

数值为研究起点，不是投资建议或默认收益保证。所有权重均为名义金额/权益，不是保证金比例。
多空各占gross一半，单边策略使用整份gross。固定候选方向，无收益预测项：

`评分 = 年化方差 / 波动率预算² + cost_weight × 预计交易成本 / cost_scale`

预计成本按决策时实际漂移仓位计算，覆盖落选退出和换向，使用冻结的固定bp/零模型。
资金费不混入单次交易成本，继续由A54逐合约实际事件结算。
CLARABEL凸求解后独立检查方向、逐币界、各侧预算、Beta、方差及有限性。数值容差与迭代数
进入冻结身份，禁用warm-start、固定单线程求解；数值依赖版本由锁与环境身份固定。

求解还考虑当前权益、原生杠杆及费用预留：目标保证金加预计交易成本不能超过可用权益比例。
若成交顺序、缺价或价格变化使原生账户进一步限制成交，实际结果仍单独报告，不冒充达到目标。

只有明确infeasible才顺序降档；每档预算和单币上下限同比缩放，波动与Beta上限保持。
因此缺少足够币数造成的结构性无解不会因降档神奇消失。全档无解请求退出；数值异常、
输入失效、未通过独立复核则禁止新增风险，只执行已成立的退出要求。缺信号本身不自动清仓。
风险退出优先，未完成退出不释放实际预算；不能成交仍由Event缺价政策保留义务。

## Agent标准流程

```text
bfbt agent strategy --task-root T capabilities
bfbt agent strategy --task-root T schema --kind risk-allocation
bfbt agent strategy --task-root T --read-root R risk-from-bars R/daily.parquet --name risk-v1 --dataset-identity DATA --universe-identity UNIVERSE --base-interval 1d --allow-write
bfbt agent strategy --task-root T draft request.json
bfbt agent strategy --task-root T review request.json --name review-v1 --allow-write
bfbt agent strategy --task-root T allocation-comparison-plan request.json experiment.json --allow-write
```

比较计划固定三个明确variant：同资格等权、风险且成本权重0、风险且成本权重为审阅值。
每个候选开发/验证各一个独立Event账户，预算含6次；留出封存，之后人工select和
confirmation-plan。也可以通过ExperimentSpec.variants显式冻结其他有界对照，不能与grid混用。
允许搜索cost_weight/max_beta/max_volatility；不自动寻找无限候选或替用户选赢家。

同一实验的候选必须与请求使用相同的风险输入合同；普通无风险输入策略与风险策略需要分别
冻结请求。内部候选复制与直接Policy入口同样校验，不能把风险模式静默当作等权执行。

随后沿用authorize/start/status/resume/select/confirmation-plan/run，见[策略研究入口](strategy_research.zh-CN.md)。
新确认的默认技术验收条件为分配失败0次、未知实际风险0次，可在开封前通过
`--max-allocation-failures`/`--max-unknown-actual-risk`冻结非负次数；净收益和回撤仍需显式指定。
确认通过不构成实盘授权。现有writer、真实继承租约、资源限制与管理职责保持。

风险分配独立确认还必须实际观察到分配决策和执行，不能用空区间冒充验证。

## 三个报告入口

1. 审阅单：人读规则、时钟、风险/成本取舍、覆盖资格、异常政策、未决问题与版本差异。
   review支持`--previous T/reviews/old/sheet.json`。风险计划freeze也自动生成保存审阅单。
2. 原生 Event 内的“仓位分配与风险”页签：概览、全部决策列表和选中详情都在同一份 HTML，
   不再跳转分配子页。支持时间/状态/币种/原因搜索、原始数值排序、每页 25 条、前后决策导航，
   保留逐次目标/实际持仓、降档尝试、约束余量、未知风险和完整模型证据。
   实际费用来自执行K线所有原生成交（含风险退出），明确不作优化器独占因果归因。
3. 实验比较：沿用 Quick Research 的紧凑工具栏与表格设计，按收益、风险、成本、相对等权
   切换指标；支持阶段/状态/模板/分配方式/参数筛选、关键词搜索、数值排序与分页。全部候选
   和失败保留。相对等权只使用该阶段唯一成功的等权对照，否则显示不可用。费用差异采用
   带符号收益贡献；方案名称直接进入对应 Event。

独立确认仍是冻结且只开启一次的研究步骤，保留机器判定 JSON 和原授权限制，**不另生成
确认 HTML**。事先验收条件、人工选择理由、开发/验证对照和确认结论并入最终 Event。

预计目标风险、实际持仓对应的冻结模型风险、事后实现波动是三个不同对象。目标约束不保证
实际成交后、收盘漂移后或未来行情仍满足限制。缺失指标显示不可用，不填零，不保证回撤。

```text
bfbt agent strategy --task-root T allocation-decision T/trials/TRIAL/manifest.json --at 2025-01-08T00:01:00+00:00
bfbt agent strategy --task-root T explain T/trials/TRIAL/manifest.json
bfbt agent strategy --task-root T report SAVED_MANIFEST --name new-view --allow-write
```

report 支持实验、风险 trial、保存审阅单和历史确认报告 manifest。风险 trial 重建完整同页 Event；
实验重建也重建其关联 Event 视图；历史确认报告重建为带确认结论的完整 Event。验证来源后
生成新目录，不重算
因子、估计器、优化器或账户，旧产物不覆盖。新风险策略checkpoint为v7（含资金费状态），
待执行目标和最后决策时点有界保存；旧省略字段的配置/身份保持。旧环境检查点不硬迁移续算。

本版本不实现条件持有策略的优化分配、预期收益优化、行业/多因子暴露模型、非线性冲击、
自动调参晋级、在线账户或另一套调度。具体测试事实见[A57](../acceptance/A57.md)。

同页报告逐批读取保存的决策证据，流式拼接到 HTML，不 collect 全时段模型。浏览器以惰性
JSON 保存全部明细，每次只解析/展示选中决策，列表每页 25 条。HTML 总大小仍随完整证据
线性增长；这不是对任意时长的浏览器内存保证。旧 HTML、manifest 和 run 不改写。
