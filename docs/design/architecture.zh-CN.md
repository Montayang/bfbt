# BFBT 架构概览

[English](architecture.md)

BFBT 将数据准备、因子研究、可选的预测建模、组合规则、人工决策和回测执行，通过不可变
证据连接起来。Quick Research、Fast Matrix 和 Event 在完整系统中继续承担不同职责。

![BFBT 主要组成与研究工作流](../assets/research-workflow.zh-CN.svg)

## 组成和职责

| 组成 | 负责什么 | 输出或交接 |
|---|---|---|
| 数据准备 | 规划本地覆盖，按授权获取公开历史数据，标准化、质量校验并保留血缘 | 精确 DatasetSnapshot 与就绪证据 |
| 合约池、因子和标签 | 重建历史资格，计算因果因子与明确时序的未来收益标签 | 有版本的因子/标签结果 |
| Quick Research | 诊断单因子覆盖率、IC/Rank IC、分层收益和换手 | 因子证据及保留候选，不模拟账户 |
| 可选的多因子研究 | 合并历史成熟样本，滚动比较等权/OLS/Ridge 的样本外预测 | 每块模型参数、预测、配对增量与报告 |
| 组合规则和人工审阅 | 复用选币、权重、约束模块，把选定分数转换为目标仓位；记录接受/微调并冻结 | 审阅记录、配置、模型块映射与 TargetSchedule |
| Fast Matrix | 用固定简单映射计算预测的成本、资金费和估值 | 预测基线证据；保留旧组合接口 |
| 规则库与基础仓位 | 版本化配方、周期／条件动作与原生有界分配 | 人工审阅的冻结实验 |
| Event 引擎 | 执行策略实验和独立最终检验，追踪实际账户、成交与风险 | Event 研究／最终 run 和完整成交/持仓/风险证据 |
| Agent、CLI 和应用编排 | 将经过审阅的意图转为计划、分别授权、执行及记录式交接 | 与具体动作绑定的执行和证据记录 |
| 治理、产物和报告 | 保留因果时钟、成本、身份、研究资格说明与不可变结果 | 可校验 manifest、checkpoint、指标及双语视图 |

组合模块实现规则，不承担另一套账户回测。因子系数决定不同信息如何合成，标的权重决定
资金如何分配。现有无状态组合合同可以为 Fast Matrix 生成目标，不调用 V1 账户引擎。

## 按问题选择路线

典型的多因子策略开发路径是：

```text
研究意图与数据需求
  -> 本地覆盖计划 -> 按授权准备数据 -> 精确快照
  -> 时点合约池 / 因子输入 -> Quick Research
  -> 可选的多因子滚动预测与评估
  -> 可选固定 Matrix 预测基线
  -> 规则库 / 基础仓位 -> 人工审阅 -> 冻结实验
  -> Event 策略与参数试验 -> 人工选择
  -> 独立 Event 最终检验
```

因子诊断可以在 Quick Research 后停止；多因子评估可以停在预测证据；单因子信号可以
直接进入组合规则。复现已经明确的策略，可以使用已有 Event 入口，无需重新筛选因子。
这些路线始终区分预测能力、组合经济性与正式模拟。

多因子组合路线在研究轮次之间审阅，运行中的各次调仓自动执行冻结规则。任何后续改动
产生新审阅/冻结记录和新候选；直接接受基础规则也是有效决定。进入 Event 前选择候选是
另一个人工决定。


A51 新增[信号策略工作流](../reference/strategy_research.zh-CN.md)。Matrix 是可选的固定预测基线，
具体交易实验使用 Event。旧组合审阅／冻结、A43 Matrix 晋级和直接 Event 保持可用。
核心提供 RuntimeContext，成员、入场政策和调度由管理方负责。

## 贯穿流程的控制、治理和证据

通用受监督 Agent 控制面已有严格意图、语义/数据/后端/成本预检、计划绑定授权、阶段证据
和 Matrix 到 Event 的人工晋级。外部 Agent 理解自然语言，BFBT 负责确定性校验和计算。

A47 多因子已有独立应用/CLI 操作和组合审阅/冻结记录，尚未自动插入 A43 的记录式阶段
序列。Agent 可以辅助这些明确操作，但不能据此声称已经有自动完成全部建模的通用流程。
精确合同见 [Agent 工作流](agent_workflow.md)。

多因子研究内已实现标签成熟/purge、共同训练/评估样本和封存留出期的冻结开启。旧 Quick
Research 项目统一治理迁移仍未全部完成，也没有自动挑选因子或候选。

各条路线都记录精确的数据、因子、配置、源码和依赖身份。报告读取可校验产物，不改写经济
结果。成功和失败的终态产物不可变；研究/正式状态及警告必须保留在展示中。

可复用分析/信号快照和有界参数研究用于依赖完全匹配的重复计算。复用不能改变时钟、成本
或结果，参数扫描也不自动替用户选择候选。见[分析复用与回放](v4_reusable_analysis_and_fast_replay.md)。

数据准备、多因子、Fast Matrix 和 Event 各自保留有界执行和恢复合同。Event 的连续与恢复
经济等价仍是强约束；这些能力不等于已经有通用常驻任务服务、托管平台或统一安全取消系统。

## 主要实现位置

以下路径相对于 `src/bfbt/`，用于定位组成，不是完整文件树：

| 组成 | 位置 |
|---|---|
| 数据准备与数据源 | `application/data_prepare.py`、`data/preparation.py`、`data/` |
| 合约池/因子/标签 | `universe/`、`factors/`、`labels/` |
| 单因子研究 | `research/evaluator.py`、`research/ic.py`、`research/quantiles.py` |
| 多因子合同与计算 | `config/multifactor.py`、`research/multifactor/` |
| 多因子运行与组合交接 | `application/multifactor.py`、`application/multifactor_portfolio.py`、`multifactor_cli.py` |
| 组合规则 | `portfolio/selection.py`、`portfolio/weighting.py`、`portfolio/constraints.py` |
| Matrix 执行与晋级 | `engine/fast_matrix/`、`application/matrix.py` |
| Event 执行与恢复 | `engine/event.py`、`engine/isolated.py`、`application/run.py`、`application/chunked.py` |
| 意图、授权和证据控制 | `agent/`、`cli.py` |
| 不可变输出与展示 | `artifacts/`、`metrics/`、`reports/` |
| 分析/信号复用及参数研究 | `application/reuse.py`、`artifacts/reuse.py`、`research/replay_sweep.py` |

Catalog 用于发现和索引版本；Parquet 与不可变 manifest 保留事实。数据获取与执行分离，
引擎不会临时下载或修补输入。V1 保留为兼容与历史复现入口。

## 深入阅读

- [数据准备](data_prepare_de_v1.md)：覆盖、就绪、精确快照和本地血缘。
- [多因子使用说明](../reference/multifactor_research.zh-CN.md)和[设计](multifactor_research_v1.md)：
  输入、滚动、指标、人工组合审阅和具体限制。
- [Fast Matrix](v5_fast_matrix_engine.md)与 [Event](event.md)：执行语义和能力边界。
- [接口](../reference/interfaces.md)：模块合同及早期接口草图。
- [当前状态](../maintainer/CURRENT_STATE.md)：实际源码、完成状态与验证资格。

系统只使用公开历史市场数据，不包含账户 Client、凭据访问或实盘下单。正式回测不代表
实盘准备完成，也不构成实盘操作授权。
