# BFBT

[![离线测试](https://github.com/Montayang/bfbt/actions/workflows/tests.yml/badge.svg)](https://github.com/Montayang/bfbt/actions/workflows/tests.yml)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
[![许可证：MIT](https://img.shields.io/badge/License-MIT-2ea44f.svg)](LICENSE)

**面向加密资产永续合约的可审计研究与回测框架。**

BFBT 当前支持使用 Binance USDⓈ-M 永续合约的公开历史市场数据开展截面研究。

[English](README.md) · [文档导航](docs/README.zh-CN.md) · [探索报告](showcase/README.zh-CN.md) ·
[贡献指南](CONTRIBUTING.zh-CN.md)

> BFBT 是独立的开源研究项目，与 Binance 不存在隶属、背书、赞助或任何利益关系。项目只
> 使用公开历史市场数据，不包含账户 Client 或实盘下单路径，也不构成投资建议。

BFBT 将数据准备、因子诊断、多因子建模、组合规则与人工决策、组合研究和正式回测连接起来，
让输入、设置、模型、成交和报告可以相互追溯。

另有独立的 [BTC 五分钟预测市场研究](docs/reference/prediction_btc_5m.zh-CN.md)，使用本地场次结果与 Share 盘口，单独处理成交与兑付。

## 从研究输入到可审计策略

![BFBT 从研究意图到不可变证据的工作流](docs/assets/research-workflow.zh-CN.svg)

Quick Research、Fast Matrix 和 Event 分别承担因子诊断、预测经济基线和策略模拟，周围还包括
数据、建模、组合规则、人工审阅和共享的证据设施：

| 组成 | 负责什么 |
|---|---|
| 数据准备 | 规划本地覆盖、按授权准备公开历史数据、校验质量，发布精确数据快照 |
| 合约池、因子与标签 | 确定历史时点资格、因子可用时间和未来收益口径 |
| Quick Research | 不模拟账户，诊断 IC/Rank IC、分层收益、覆盖率和排名换手 |
| 可选的多因子研究 | 比较等权、OLS、Ridge 的滚动样本外预测，保留逐块参数、预测和增量证据 |
| 组合规则与人工审阅 | 复用选币/权重规则，把分数变成仓位：基础规则 → 人工接受或微调 → 冻结配置 |
| Fast Matrix | 用固定简单映射检验预测的经济性，计入费用、资金费和换手；不搜索具体交易策略 |
| 规则库与基础仓位 | 周期排名、排名缓冲、交错分组、条件入场配固定或追踪退出，共五种模板。周期排名可选风险与成本约束配仓 |
| Event 引擎 | 执行具体策略、参数研究和独立最终检验，追踪模拟账户、成交、风险及恢复 |
| Agent 与研究控制 | 处理意图、歧义、成本预检和分别授权；多因子研究另有标签成熟隔离与留出冻结 |
| 产物与报告 | 记录输入/配置/源码身份、不可变结果、恢复证据及可追溯报告 |

典型流程是：**数据 → 因子诊断／可选多因子预测 → 可选固定 Fast Matrix 基线 →
规则与基础仓位 → 人工审阅并冻结 → Event 参数实验 → 人工选择 → 独立 Event 最终检验**。
已有策略可直接使用 Event；既有组合人工审阅／冻结到 Matrix 的入口继续保留。
[策略研究使用说明](docs/reference/strategy_research.zh-CN.md)包含自然语言示例和标准 Agent 入口。

模型系数表示因子的贡献，组合规则决定每个标的的仓位。

多因子已有[独立命令与审阅记录](docs/reference/multifactor_research.zh-CN.md)，尚未自动插入
通用 Agent 的记录式阶段序列。完整组成和边界见[架构概览](docs/design/architecture.zh-CN.md)。

## 已有研究如何升级

参见[未发布变更](CHANGELOG.zh-CN.md#unreleased)和[升级指南](docs/reference/research_update.zh-CN.md)。
先按锁文件更新环境。已有完整结果可以单独重建报告，保留原始目录和证据链接。
继续计算前请核对引擎、配置与数据身份以及检查点兼容性。

## 探索已发布的报告实例

理解 BFBT 最直接的方式是查看它产生的报告：Quick Research 判断因子是否值得继续研究，
Fast Matrix 提供固定映射计入成本后的预测基线，Event 引擎执行策略实验与可追溯到逐笔成交的
正式回测。这三类在线实例展示了部分工作流，不代表系统只有三个组成；多因子会另行生成
本地参数/预测报告，组合审阅还会产生冻结决定记录。各类证据不能互相替代。

![Quick Research、Fast Matrix 和 Event 引擎报告](docs/assets/three-layer-reports.zh-CN.svg)

直接打开真实的交互报告实例：

- [Quick Research：12 个因子、13 组评估序列](https://montayang.github.io/bfbt/reports/quick-research.zh-CN.html)
- [Fast Matrix：一个选定的组合研究 run](https://montayang.github.io/bfbt/reports/fast-matrix.zh-CN.html)
- [Event 引擎：一个可追溯到逐笔成交的正式回测](https://montayang.github.io/bfbt/reports/event-engine.zh-CN.html)

[报告自助导览](showcase/README.zh-CN.md)说明每类报告回答什么、应该查看哪些内容，以及
全新下载仓库后如何继续探索。这些在线页面是历史研究实例，不构成投资建议或未来收益承诺。

## 当前能力

- Binance USD-M、USDT 保证金、永续合约；1m trade/mark bars、funding 与合约元数据。
- 不可变原始数据、标准化 Parquet、质量报告、DuckDB Catalog 和版本化数据快照。
- 时点化合约池、无前视因子/标签、预处理、IC/Rank IC、分层收益和 turnover。
- 内建 momentum、reversal、波动率、成交量、主动买入、Amihud、EMA、采样均值比、已登记
  GTJA191 因子及来源固定的 Qlib/`ta` 趋势动量因子；精确清单由
  `bfbt research list-factors` 输出。
- 本地优先的数据需求规划、记录式准备与恢复、精确 Snapshot 就绪证明。
- 等权/OLS/Ridge 的滚动样本外研究、成熟标签隔离、公平配对比较、逐块模型、恢复与双语报告。
- 组合基础规则、人工审阅和配置冻结，复用现有组合模块交接 Fast Matrix；直接接受基础规则
  也是有效决定。
- Fast Matrix 组合研究、资金费与标记价格估值、成本、checkpoint 和可比较的研究结果。
- Event 引擎下一根 K 线成交、显式手续费/滑点/资金费率、增量仓位、杠杆/敞口限制、固定与
  移动风险退出、滚仓保证金和统一事件优先级。
- Event 可选择简化全仓或[逐仓强平](docs/design/event.md)。逐仓按合约锁定保证金并独立结算，
  [配置示例](configs/backtest_event.example.yaml)列出需要冻结的费率和标记价格。
- 全市场分钟级 bounded-memory chunk、原子 checkpoint、失败恢复和连续/恢复经济等价。
- 不可变成功/失败 artifact、源码与依赖指纹、双语交互报告，以及完整成交、持仓变化和风险
  事件导航。
- 通用受监督 Agent 控制面提供严格自然语言意图、语义/数据/成本预检、计划绑定授权、安全
  因果表达式、Fast Matrix 人工晋级和逐条证据解释；保持模型厂商中立与本地优先。
- 自动化离线验证覆盖研究、执行、恢复、报告和不可变证据，并在支持的 Python 版本上运行。

## 安装

需要 Python 3.10 或更高版本：

在全新的 Ubuntu 22.04/24.04 服务器上，可以复制下面几行完成基础安装：

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/Montayang/bfbt.git
cd bfbt
bash scripts/install_ubuntu.sh
```

[`scripts/install_ubuntu.sh`](scripts/install_ubuntu.sh) 只安装本地运行依赖并创建被 Git
忽略的工作目录，不会下载行情或启动回测。运行依赖使用固定版本和 hash 的锁文件；无法精确
安装时会停止，不会静默解析另一套依赖。完全不会编程的用户请阅读完整的
[Linux 服务器与 AI Agent 指南](docs/guides/ai_agent_guide.zh-CN.md)。

在其他受支持环境中手工安装时：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements/runtime.lock
python -m pip install --no-deps --no-build-isolation -e .
bfbt --help
bfbt doctor
```

真实数据首次使用需要访问 Binance 公共市场数据服务，但不需要 API key。服务器部署完成后，
完全不会编程的用户可以从
[`ai_agent_guide.zh-CN.md`](docs/guides/ai_agent_guide.zh-CN.md) 开始，只用自然语言完成受监督
研究。需要亲自操作终端时，安装、数据准备和第一份真实小样本回测见
[`beginner_tutorial.zh-CN.md`](docs/guides/beginner_tutorial.zh-CN.md)；完整配置与故障排查见
[`user_manual.zh-CN.md`](docs/guides/user_manual.zh-CN.md)。
外部 Agent 会把对话整理成经过审阅的意图；运维者可以查看底层
[`agent_intent.example.json`](configs/agent_intent.example.json)。自然语言不会直接变成未经
审阅的执行。

## 可复现与可审计

- 所有时间区间采用 UTC 左闭右开 `[start, end)`；因子、Rank、决策、成交、风险、funding
  和估值拥有显式时钟。
- 正式运行拒绝 `latest`，必须固定数据集 ID/版本、完整配置、因子版本、源码和依赖环境。
- 成功和失败的终态 artifact 都不可变；修改策略或重跑使用新 alias/revision 和新 run ID。
- 曲线可以压缩展示点，但每笔成交、每次持仓变化和风险事件必须留在审计导航中。
- 路径依赖策略使用 Event 引擎；Fast Matrix 研究结果不会被包装成已经完成的正式回测。

## 明确不支持

- 实盘账户、余额、订单、API key 或 `.env` 访问。
- 交易所完整强平阶梯、ADL、订单簿排队和 tick 级成交。
- Agent 自动替用户选择 Fast Matrix 候选。
- 任意 LLM 生成 Python、shell 或白名单之外表达式的直接执行。

## 从这里开始

- [AI Agent 零代码使用指南](docs/guides/ai_agent_guide.zh-CN.md)：准备 Ubuntu 服务器、接入
  Agent，再用自然语言描述研究、逐阶段授权并阅读证据化结果。
- [入门教程](docs/guides/beginner_tutorial.zh-CN.md)：准备公开数据并生成第一份回测报告。
- [用户手册](docs/guides/user_manual.zh-CN.md)：命令、配置、输出解读和故障排查。
- [自定义因子教程](docs/guides/custom_factor_tutorial.zh-CN.md)：添加并研究新的截面因子。
- [多因子研究](docs/reference/multifactor_research.zh-CN.md)：滚动预测、模型比较与组合人工交接。
- [架构概览](docs/design/architecture.zh-CN.md)：主要组成、职责与边界。
- [报告自助导览](showcase/README.zh-CN.md)：探索在线实例及其他研究输出。
- [文档导航](docs/README.zh-CN.md)：架构、数据合同、研究记录和开发者资料。
- [发布与依赖政策](docs/reference/open_source_release.zh-CN.md)：锁定安装、依赖更新、版本 tag
  和 GitHub Release 产物。
- [扩展兼容政策](docs/reference/extension_policy.zh-CN.md)：受支持的因子与 Agent 集成面、
  稳定性边界和不受支持的插件行为。

## 参与和安全

开发约定见 [`CONTRIBUTING.md`](CONTRIBUTING.md)，安全边界与漏洞报告见
[`SECURITY.md`](SECURITY.md)，版本变化见 [`CHANGELOG.md`](CHANGELOG.md)。项目采用
[`MIT License`](LICENSE)。

统一Quick离线报告与已保存结果重建：[使用说明](docs/reference/quick_research_reports.zh-CN.md)。
