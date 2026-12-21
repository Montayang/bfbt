# BFBT 文档导航

[English](README.md)

文档按用途分类。第一次使用系统从“使用指南”开始；开发或审阅引擎时从“架构设计”与
“参考资料”开始。

[研究功能更新与兼容说明](reference/research_update.zh-CN.md)

## 先了解各组成如何连接

[架构概览](design/architecture.zh-CN.md)说明数据准备、时点因子输入、Quick Research、可选
多因子预测、组合人工审阅、Fast Matrix 和 Event 的关系，以及贯穿其中的意图/授权、治理、
不可变产物和报告。单因子可跳过建模，已有策略可使用直接执行入口。通用 Agent 记录式路线
与多因子独立入口各有当前合同，不代表自动挑选候选。

先看[与 Agent 对话示例](guides/prediction_market_workflow.zh-CN.md)。预测市场单独使用 [BTC 五分钟历史频率与卖价区间策略](reference/prediction_btc_5m.zh-CN.md)，后续范围见[预测市场研究路线](design/prediction_markets.zh-CN.md)。

## 维护与交接

- [`maintainer/START_HERE.md`](maintainer/START_HERE.md)：新维护任务与 Codex 会话入口。
- [`maintainer/CURRENT_STATE.md`](maintainer/CURRENT_STATE.md)：当前能力和验证基线。
- [`maintainer/ACTIVE_WORK.md`](maintainer/ACTIVE_WORK.md)：未完成或未合并工作。
- [`maintainer/DEVELOPMENT_BACKLOG.md`](maintainer/DEVELOPMENT_BACKLOG.md)：已经确认但尚未完成的
  研究与开发主线、待用户决定事项和条件性方向。
- [`maintainer/DATA_ENGINE_PLAN.md`](maintainer/DATA_ENGINE_PLAN.md)：面向个人研究者的数据处理
  子系统目标与下一阶段开发规划。
- [`maintainer/AI_AGENT_READINESS.md`](maintainer/AI_AGENT_READINESS.md)：自然语言研究工作流的
  当前基础、欠缺和实施顺序。
- [`maintainer/ARCHITECTURE_DECISIONS.md`](maintainer/ARCHITECTURE_DECISIONS.md)：跨会话架构决策。
- [`maintainer/OPERATIONS.md`](maintainer/OPERATIONS.md)：数据、run、报告和后台任务操作规则。

## 实际策略工作区

- [`../strategies/README.md`](../strategies/README.md)：用户实际策略的规格、配置与正式回测索引；不属于框架验收。

## 研究候选

- [`research/README.md`](research/README.md)：因子定义、快速研究、组合候选与 Event 策略的
  晋级对象、身份和目录入口。
- [`research/registry.md`](research/registry.md)：当前因子库、QR-v1 晋级信号及后续层状态。
- [`research/rules/QR-v1.md`](research/rules/QR-v1.md)：当前版本化快速研究筛选规则。
- [`research/gtja191_trend_momentum_candidates.md`](research/gtja191_trend_momentum_candidates.md)：
  国泰君安 Alpha191 中趋势、动量、量能确认与趋势强度候选的来源、实现分级和首轮选取依据。
- [`research/open_source_trend_momentum_candidates.md`](research/open_source_trend_momentum_candidates.md)：
  Qlib/`ta` 趋势动量公式、BFBT 适配、去重、参数和实现状态。

## 使用指南

- [Event 全仓与逐仓](design/event.md) · [逐仓配置](../configs/backtest_event.example.yaml)

- [`guides/ai_agent_guide.zh-CN.md`](guides/ai_agent_guide.zh-CN.md)：完全不会编程的用户如何
  准备 Ubuntu 服务器、安装 BFBT、接入 Agent，再通过自然语言和逐阶段授权完成研究。
- [`../showcase/README.zh-CN.md`](../showcase/README.zh-CN.md)：在线报告实例、本地多因子报告和
  组合决定记录的自助导览。
- [`guides/beginner_tutorial.zh-CN.md`](guides/beginner_tutorial.zh-CN.md)：从真实数据下载开始，按步骤跑出第一份回测报告。
- [`guides/custom_factor_tutorial.zh-CN.md`](guides/custom_factor_tutorial.zh-CN.md)：实现、注册、测试一个全新截面因子，并在入门教程数据集上回测。
- [`guides/user_manual.zh-CN.md`](guides/user_manual.zh-CN.md)：完整命令、配置、结果解读与排错手册。

## 参考资料

- [Fast Matrix 交互报告](reference/matrix_reports.zh-CN.md)：与 Event 共用的交互界面、
  完整调仓分页及两种保存格式的免重算报告重建。

- [多因子预测研究](reference/multifactor_research.zh-CN.md)：等权/OLS/Ridge 滚动预测，以及
  复用现有组合模块的人工审阅、冻结配置和 Fast Matrix 交接。

- [`reference/configuration.md`](reference/configuration.md)：配置字段、默认值和校验规则。
- [`reference/data_contract.md`](reference/data_contract.md)：事实表、派生表和运行产物 schema。
- [`reference/data_management.md`](reference/data_management.md)：本地目录、分区、版本和 Catalog 管理。
- [`reference/interfaces.md`](reference/interfaces.md)：模块接口和职责边界。
- [`reference/dependencies_and_sources.md`](reference/dependencies_and_sources.md)：依赖包、Binance 数据源和公开接口。
- [`reference/open_source_release.zh-CN.md`](reference/open_source_release.zh-CN.md)：依赖锁、更新
  政策、版本、tag、构建门和 GitHub Release 流程。
- [`reference/extension_policy.zh-CN.md`](reference/extension_policy.zh-CN.md)：当前支持的扩展
  路线、兼容面、安全边界和暂不提供通用插件加载器的决定。

## 架构设计

- [`design/system_design.md`](design/system_design.md)：系统目标、输入输出、时序和正确性约束。
- [架构概览](design/architecture.zh-CN.md)：主要组成、可选路线及贯穿流程的控制/证据设施。
- [`design/event.md`](design/event.md)：Event 引擎的功能语义、事件模型、状态边界和配置草案。
- [`design/v3_low_memory_design.md`](design/v3_low_memory_design.md)：第三阶段全市场分钟回测的时间分块、恢复和 6 GiB 内存设计。
- [`design/v4_reusable_analysis_and_fast_replay.md`](design/v4_reusable_analysis_and_fast_replay.md)：第四阶段可复用分析、分层失效、稀疏交易回放和参数扫描设计。
- [`design/v5_fast_matrix_engine.md`](design/v5_fast_matrix_engine.md)：第五阶段 Fast Matrix
  常规截面回测后端、能力边界、经济等价、研究产物和目录设计。
- [`design/fast_matrix_phase2.md`](design/fast_matrix_phase2.md)：Fast Matrix 第二阶段的多候选
  联合区间、稀疏持仓、复杂度与可复现基准合同。
- [`design/data_prepare_de_v1.md`](design/data_prepare_de_v1.md)：DE-v1 无副作用规划、记录式
  准备、精确快照、就绪证明和本地优先边界。
- [`design/agent_workflow.md`](design/agent_workflow.md)：通用 Agent 意图、语义确认、授权、
  安全表达式、人工晋级与证据交接。

## 验收记录

- [A60](acceptance/A60.md) 记录逐仓、强平、信号回放及分块恢复验收。

- [A55](acceptance/A55.md)：Matrix/Event 共享报告界面、有界完整记录和保存结果重建。

- [`acceptance/real_e2e.md`](acceptance/real_e2e.md)：真实联网全链路验收记录。
- [`acceptance/A01.md`](acceptance/A01.md) 至 [`acceptance/A10.md`](acceptance/A10.md)：各阶段环境、步骤、预期结果与故障定位。
- [`acceptance/A10_live.md`](acceptance/A10_live.md)：一年全市场容量测试补充手册。
- [`acceptance/A11.md`](acceptance/A11.md)：双语交互报告的离线与真实 run 重建验收。
- [`acceptance/A12.md`](acceptance/A12.md)：Event 配置分派、artifact schema、事件契约和 manifest 验收。
- [`acceptance/A13.md`](acceptance/A13.md)：当前快照精确 Rank、V1 兼容适配和 rankings 产物验收。
- [`acceptance/A14.md`](acceptance/A14.md)：跨快照 Rank、双时钟、有界状态和 chunk 恢复验收。
- [`acceptance/A15.md`](acceptance/A15.md)：四种增量仓位、反向政策、simple-cross 资金与敞口约束验收。
- [`acceptance/A16.md`](acceptance/A16.md)：止盈止损、移动止损、组合回撤、next-open 与冷却状态验收。
- [`acceptance/A17.md`](acceptance/A17.md)：统一事件仲裁、三表原子发布和交互审计报告验收。
- [`acceptance/A18.md`](acceptance/A18.md)：Event 正式 CLI、四场景代表性真实联网和兼容回归验收。
- [`acceptance/A19.md`](acceptance/A19.md)：Event 可恢复分块工作区、检查点完整性和绝对 RSS 门验收。
- [`acceptance/A20.md`](acceptance/A20.md)：Event 独立时间块 worker、跨块经济状态、宕机恢复和 in-memory 等价验收。
- [`acceptance/A21.md`](acceptance/A21.md)：Event 惰性审计归并、流式指标、有界交互报告和正式原子发布验收。
- [`acceptance/A22.md`](acceptance/A22.md)：可配置 Rank 递减路径、O(合约数) 状态和 Top N 审计裁剪验收。
- [`acceptance/A23.md`](acceptance/A23.md)：单持仓替换、权益保证金 5 倍名义和同 K 线硬退出验收。
- [`acceptance/A24.md`](acceptance/A24.md)：598 合约真实一个月全链路、正式报告和 6 GiB 实测验收。
- [`acceptance/A25.md`](acceptance/A25.md)：明亮报告工作台、事件导航、内部页签和响应式排版验收。
- [`acceptance/A26.md`](acceptance/A26.md)：15 分钟 EMA7/25 分钟盘中状态和正式 R3/R4 回测。
- [`acceptance/A27.md`](acceptance/A27.md)：不可变 AnalysisSnapshot/SignalSnapshot、身份、父 hash 和失效边界。
- [`acceptance/A28.md`](acceptance/A28.md)：缓存热回放、稀疏行情依赖闭包与经济等价。
- [`acceptance/A29.md`](acceptance/A29.md)：共享输入的内存/逐块多参数回放 sweep。
- [`acceptance/A30.md`](acceptance/A30.md)：逐合约因子真正穿越、策略 FLAT 和独立多仓。
- [`acceptance/A31.md`](acceptance/A31.md)：执行后端合同、能力规划器与 TargetSchedule。
- [`acceptance/A32.md`](acceptance/A32.md)：Fast Matrix 列式经济内核与 Event 引擎等价。
- [`acceptance/A33.md`](acceptance/A33.md)：funding、mark 估值、chunked checkpoint 与硬门。
- [`acceptance/A34.md`](acceptance/A34.md)：共享行情 batch、不可变 `fm-*` 产物和正式提升。
- [`acceptance/A35.md`](acceptance/A35.md)：全量回归、真实数据性能与发布证据。
- [`acceptance/A36.md`](acceptance/A36.md)：相位采样正反因子、Event 风险 profiles 与多 sheets
  父子报告。
- [`acceptance/A37.md`](acceptance/A37.md)：R5-T4 激活式移动止盈、净盈亏滚仓保证金与
  固定/滚仓两次正式结果。
- [`acceptance/A38.md`](acceptance/A38.md)：所有曲线报告的完整成交时点、持仓变化导航与
  真实相邻账本状态。
- [`acceptance/A39.md`](acceptance/A39.md)：受控 ResearchIntent、只读 doctor、不可变证据
  验证与离线 Showcase 页面。
- [`acceptance/A40.md`](acceptance/A40.md)：BFBT 公开身份、英文主入口与独立中英文 HTML
  产物合同。
- [`acceptance/A41.md`](acceptance/A41.md)：Fast Matrix 联合执行、稀疏状态、经济等价与离线
  性能证据。
- [`acceptance/A42.md`](acceptance/A42.md)：DE-v1 确定性计划、可恢复准备、就绪、血缘与
  授权门。
- [`acceptance/A43.md`](acceptance/A43.md)：安全因子表达式、统一预检、计划绑定授权、
  可恢复阶段、人工晋级和证据引用。
- [`acceptance/A44.md`](acceptance/A44.md)：锁文件完整性、tag/版本一致性、分发包内容、校验和、
  依赖更新与 Release 自动化。
- [多因子验收 A47](acceptance/A47.md)：滚动模型、样本外比较、恢复和组合人工交接，含明确的
  本机运行环境资格说明。

## 研究功能与验收索引

| 研究环节 | 用法与设计 | 合成验收 |
|---|---|---|
| 因子诊断与预测 | [Quick 报告](reference/quick_research_reports.zh-CN.md)、[滚动多因子模型](reference/multifactor_research.zh-CN.md) | [A47](acceptance/A47.md)、[A49](acceptance/A49.md)、[A50](acceptance/A50.md) |
| 组合基准 | [局部缺价](reference/fast_matrix_missing_price.zh-CN.md)、[执行规则](design/matrix_local_missing_price.md)、[审计存储](reference/matrix_audit_storage.zh-CN.md)、[恢复](design/matrix_audit_storage.md) | [A48](acceptance/A48.md)、[A53](acceptance/A53.md) |
| Event 执行 | [缺价](reference/missing_price_policy.zh-CN.md)、[资金费](reference/event_funding.zh-CN.md)、[保证金与强平](design/event.md) | [A46](acceptance/A46.md)、[A54](acceptance/A54.md)、[A60](acceptance/A60.md) |
| 策略实验 | [信号策略](reference/strategy_research.zh-CN.md)、[排名模板](reference/rank_templates.zh-CN.md)、[风险配仓](reference/risk_allocation.zh-CN.md)、[操作示例](guides/risk_allocation_workflow.zh-CN.md) | [A51](acceptance/A51.md)、[A52](acceptance/A52.md)、[A57](acceptance/A57.md) |
| 交互报告 | [Matrix 与 Event 报告导航](reference/matrix_reports.zh-CN.md) | [A55](acceptance/A55.md)、[A56](acceptance/A56.md) |
| 预测市场 | [BTC 五分钟规则](reference/prediction_btc_5m.zh-CN.md)、[Agent 工作流](guides/prediction_market_workflow.zh-CN.md) | [A58](acceptance/A58.md)、[A59](acceptance/A59.md) |

多人环境的任务隔离与资源控制见[策略研究设计](design/signal_strategy_research_v1.zh-CN.md)和[运行接入方案](design/signal_strategy_runtime_integration.zh-CN.md)。
