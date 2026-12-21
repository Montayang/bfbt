# 从预测信号到 Event 策略研究

周期排名现可选[风险与成本约束分配](risk_allocation.zh-CN.md)，共用估计与求解器，由模板限制
可调整范围；提供风险输入、审阅单、三方案对照及逐次决策报告。其他模板保持原持有合同。

第一版入口：`bfbt research strategy`；`bfbt agent strategy` 提供相同命令和合同。
外部 Agent 负责理解自然语言、集中澄清关键选择、调用确定性接口。研究员不需要编写 Python
或手改 JSON；BFBT 没有内置大模型，也不会自行发明策略或替用户选择赢家。

## 研究员如何使用

可以这样提出需求：

> 使用已有 Ridge 样本外预测，只做多，排名进入前 10% 才买；最多 5 个币，
> 每币开仓时使用权益 10% 的名义仓位。固定止盈止损，最长持有一天，退出后冷却一小时。
> 比较我给定的三种止损和三种止盈，最后一段先封存。先把完整策略和成本估计列给我。

Agent 应依次执行：

1. 查询能力目录，解析准确的已保存信号、数据快照及只读来源；确认信号单位、方向、预测期限、
   截面资格、成本、调仓／风险时钟、资金和实验区间。明确“进入”是排名水平还是跨越。
2. 用 `draft` 展示完整策略单和假设。重要选择不清楚时集中询问；未知算子给出开发缺口，
   不近似成另一种策略。默认参数也必须显示在策略单中。
3. 冻结单次策略或有限网格计划，记录当前任务中用户的授权。高换手成本上界需要明确确认。
4. 用 `start` 启动记录式后台任务并立即返回；用户询问后再用 `status` 查看。
5. 展示开发与验证阶段的全量候选、成本、换手和参数敏感性，不只展示赢家。
6. 用户明确选择一个候选，登记理由；冻结独立区间和净收益／最大回撤验收条件，另行记录
   最终 Event 检验的授权。最后区间只在真正开始最终检验时登记为已打开。
7. 解释实际证据、适用范围与失败条件。最终检验通过不表示已获实盘许可。

预测研究可以止于 Quick、多因子或固定 Matrix 基线。已有具体策略仍可使用原来的直接 Event
入口，不强制先跑回归、Matrix 或参数实验。A43 的旧 Matrix 晋级路线继续保留。

## 合同和能力

| 对象 | 内容 |
|---|---|
| SignalSpec／SignalBundle | 单位、真实 horizon、方向依据、可见时点、数据／Universe、逐模型／fold、准确来源及无效原因 |
| StrategySpec | 五种模板、方向、入场、退出、冷却、仓位上限和有界状态；所有参数共同决定策略版本 |
| ResearchRequest | 用户原文、策略、信号和市场 FileRef、原生 Event 配置、区间、假设／决定／未决问题 |
| ExperimentSpec | 有限网格、开发／验证／留出区间、候选预算与总 Event 次数预算；失败默认停止队列 |
| RecipeDefinition | 策略、经济假设、输入条件、示例、作者和来源；发布在本任务，公共发布由管理方处理 |
| RuntimeContext | 唯一任务根、显式只读根、信号预算、可选现有租约／任务 writer；核心不管理成员或槽位 |

模板 `periodic_rank` 使用等权／按分数权重和冻结周期；`conditional_fixed` 与
`conditional_trailing` 使用固定名义金额或开仓时权益比例。后者把条件持有、风险退出交给
Event，不使用预计算交易替代账户状态。

入场算子为 `rank_level`、`rank_cross`、`score_level`、`score_cross`。排名使用完整可用截面，
同分按 symbol；前部数量为 `max(1,floor(n*q))`。两侧重叠时 LONG 优先，候选按方向分数再按
symbol 排序；原生账户约束按既有确定性顺序执行。跨越需要相邻两次有效观察，首次或缺失后的
首次观察不触发。周期锚定 UTC epoch，周期必须是 base interval 的整数倍。

可搜索字段为 `entry.threshold`、`allocation.notional/fraction/max_positions`、
`max_hold_seconds`、`fade_threshold`、`cooldown_seconds` 和
`exits.stop_loss/take_profit/trailing_stop/trailing_activation`。风险距离单位是收益比例，例如
0.02 表示 2%；不能把无量纲 score 当收益比例。固定退出模板拒绝追踪参数。
原生 Event 的成交冲突、触发价格、费用、资金费、敞口、保证金及缺价配置全部冻结保留。

缺信号阻止新开仓，不自行清仓。显式 fade 是可用方向分数低于门槛；timeout 从实际入场成交
开始计算，在达到条件的决策之后下一根 K 线执行。请求退出但尚未成交仍占用名额和资金。
风险退出优先；实际完整平仓后才登记冷却，部分减仓保留原入场时间。期末按真实价格估值，
保留未平仓和待退出事实，不虚构强制成交。

每个候选、每个阶段均从相同初始资金独立开始，不跨阶段搬运仓位。源预测可包含因果训练的
历史预热；实际交易和估值只扫描对应执行区间。留出暴露按任务内准确市场来源和区间登记，
修改策略／信号别名不能重置；不声称已经证明其他任务或其他成员从未看过该区间。

## 信号与固定预测基线

Python 标准适配器位于 `bfbt.strategy_research.signals`：

- `from_factor` 接收原生 FactorResult，包括已接受外部因子桥返回的结果；不动态导入任意 Python。
  保留实际 factor_version，来源须钉住相应定义／运行时发布及输入条件。Snapshot 级 identity 与
  bars 级版本不同时显式填写 `bars_dataset_version`。
- `equal_weight` 接收已具有可比口径的因果分数，拒绝重复键；不把原始异单位因子直接平均。
- `from_saved_study` 校验 A47 不可变 study 和逐 fold 模型，选择一个 set/method；保留原生
  `score` 或 `simple_return`，模型训练 cutoff、fold、phase 和单位必须匹配。默认只读 dev／validation，
  不会开封源 study 的留出或重算因子／回归。
- `publish_signal` 接收显式分数表；每个 decision_time/symbol 唯一，available_at 不能晚于决策。
  `resolve_signal` 遇到重名要求精确版本，执行不接受 `latest`。

基线使用 `BenchmarkRequest`，只需要信号和市场来源，无需先定义具体交易策略。
`BenchmarkSpec` 提供固定的前后 20% 等权、前 20% 只做多和反向对照。先冻结映射、周期、
成本、资金费、期末和样本，再比较信号；相同 comparison_group 才是同口径比较。
输出是真实 `fm-*` 产物，保存在 `prediction-benchmarks/`。不为每个信号搜索最赚钱映射，
也不把基线当最终策略或 Event 的强制门槛。

## Agent 的标准操作

以下命令由 Agent 操作。所有写操作需要当前任务范围的授权与 `--allow-write`；执行还需要
与计划 hash、动作类型及有效期匹配的 AuthorizationGrant，沿用 A43 授权合同。

```text
bfbt agent strategy --task-root T --read-root R capabilities
bfbt agent strategy --task-root T schema --kind request
bfbt agent strategy --task-root T signal-list
bfbt agent strategy --task-root T --read-root R signal-from-study --help
bfbt agent strategy --task-root T draft request.json
bfbt agent strategy --task-root T freeze request.json --allow-write
bfbt agent strategy --task-root T experiment-plan request.json experiment.json --allow-write
bfbt agent strategy --task-root T authorize PLAN --approved-by ACTOR --note APPROVAL --acknowledge-costs --allow-write
bfbt agent strategy --task-root T start PLAN GRANT --allow-write
bfbt agent strategy --task-root T status JOB_ID
bfbt agent strategy --task-root T cancel JOB_ID --allow-write
bfbt agent strategy --task-root T resume JOB_ID NEW_GRANT --allow-write
bfbt agent strategy --task-root T select EXPERIMENT CANDIDATE --reason REASON --approved-by ACTOR --allow-write
bfbt agent strategy --task-root T confirmation-plan CHOICE --min-net-return VALUE --max-drawdown VALUE --allow-write
bfbt agent strategy --task-root T authorize FINAL_PLAN --approved-by ACTOR --note APPROVAL --formal --allow-write
bfbt agent strategy --task-root T report EXPERIMENT --name new-view --allow-write
bfbt agent strategy --task-root T explain ARTIFACT_MANIFEST
```

`PLAN`／`GRANT` 是前一步返回的文件，不是会话自己拼装的阶段证据。小型合成验证可使用
同步 `run`；长研究用 `start`，启动后不自动轮询。`recipe-publish/list`、`signal-publish/resolve`
与 `benchmark-plan` 的参数和 JSON Schema 均可通过 `--help`／`schema` 查询。

Agent 应据用户已授予的任务范围记录一个实验授权，不逐候选重复请示。过期或换计划需要
当前授权。`unresolved` 非空时计划冻结被阻止。源码或依赖与冻结环境冲突时拒绝执行／恢复。
没有内嵌自然语言模型，故“Agent 自然语言可用”指外部 Agent 使用这些正式接口，不是一个
无需外部 Agent 的自由文本解析器。

## 产物和报告

所有新输出在 T 下：`signals/`、`strategy-library/`、`plans/`、`authorizations/`、`cache/`、
`workspaces/`、`runs/`、`trials/`、`experiments/`、`decisions/`、`confirmations/`、`jobs/`、
`reports/` 和独立的 `state/strategy-*` 记录。不会改写旧任务的 task.json。

Event 成功 run 由原生 V2RunArtifactStore 发布，包含完整策略、信号来源和规则事件表；
每个 trial 引用真实 native manifest。实验报告自动生成中英文 HTML、完整候选 JSON、
参数敏感性、阶段／状态筛选、规则参数搜索和原始数值排序。缺失指标显示“不可用”，
排序时始终放在末尾。交易、持仓变化、风险与约束原因通过原生审计导航访问。

`report` 验证保存的实验、trial 和 native run，生成新的派生目录；不调用因子、训练或回测。
失败／取消 attempt 保留，全量候选及未运行原因可见。显式恢复复用匹配的信号切片和已提交
native chunks；持仓、冷却、风险待执行状态在策略之间不共享。默认不自动增加资源或重试，
更改内存／执行配置需重新冻结。已有原生 analysis 缓存和 Catalog 可在上游复用；本模块不
创建公共 Catalog、不自行迁移成员缓存。

## 团队运行接入

RuntimeContext 是可移植接口，不包含机器路径、成员数或现场资源政策。管理方使用既有
入场器取得并持有任务 writer、成员和全局槽的实际租约后，传入 `InheritedAdmission`；
核心只校验真实独占 flock 描述符与 canonical inode，不获取或释放管理槽。

当控制器已经持有 T writer 时使用 `borrowed_writer=True`，并传入对应真实描述符；
默认 canonical 为 T/state/writer.lock，可显式指定 T 内现有 writer_lock。禁止重复取锁。
后台父进程与原生 Event chunk 子进程保留实际租约描述符。管理适配器负责额外的成员身份、
父进程／入场政策和整批资源校验；核心不把任意环境变量当授权。

开发方只交付源码、离线验收和[部署检查](../maintainer/OPERATIONS.md#fixed-release-adoption)。
现场接入、成员文档、公共规则、资源调度及实际部署由管理方负责。


## 排名缓冲与分批持有

现另提供`buffered_rank`（排名缓冲轮换）和`cohort_rank`（分批到期持有），与原三模板并存。研究员使用自然语言，由Agent从capabilities读取中文说明、字段和示例，按标准流程执行。见[配置与结果教程](rank_templates.zh-CN.md)。旧模板身份与旧结果不变。
