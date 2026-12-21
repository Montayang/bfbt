# 探索 BFBT

[English](README.md)

这是一份面向全新下载用户的自助导览，不是现场演示讲稿。先查看在线报告，再了解完整
工作流：数据准备、因子输入、可选的多因子预测、组合人工审阅、Matrix 研究和 Event 正式
模拟。不同输出回答不同问题。

> BFBT 只使用公开历史市场数据，不连接交易账户，也不会执行真实订单。回测结果不构成
> 投资建议或未来收益承诺。

## 已发布的报告实例

| 组成 | 报告实例 | 回答的问题 |
|---|---|---|
| Quick Research | [打开真实报告](https://montayang.github.io/bfbt/reports/quick-research.zh-CN.html) | 因子的截面排序是否包含值得继续研究的信息？ |
| Fast Matrix | [打开真实报告](https://montayang.github.io/bfbt/reports/fast-matrix.zh-CN.html) | 选定组合在换手、手续费、滑点、资金费和估值之后表现如何？ |
| Event 引擎 | [打开真实报告](https://montayang.github.io/bfbt/reports/event-engine.zh-CN.html) | 账户、仓位、成交、保证金和风险事件如何随时间发生？ |

![Quick Research、Fast Matrix 与 Event 的在线报告预览](../docs/assets/three-layer-reports.zh-CN.svg)

这三类历史实例不代表完整架构。[本地多因子研究](../docs/reference/multifactor_research.zh-CN.md)
另有逐块参数、预测、模型比较和独立报告；其组合交接记录“基础规则 → 人工接受或微调 →
冻结配置”，再复用现有组合模块与 Matrix。这里没有发布或链接多因子在线样例。
数据、控制及审计组成见[架构概览](../docs/design/architecture.zh-CN.md)。

### 1. Quick Research

研究因子时从这里开始。报告关注 Rank IC、分层收益、覆盖率和换手，不模拟账户。它适合低成本
比较候选，并尽早淘汰薄弱或不稳定的想法。

在线实例比较了 12 个已登记因子、13 组评估序列和 1,638 条研究结果，其中 7 月结果单独标记
为 holdout。

重点查看：

- 当前交易方向是否与 Rank IC 一致；
- 分层表现是否有序，而不是只靠单个分组；
- 因子在合约和时间上的覆盖是否足够；
- 换手是否高到令信号缺乏实际可行性。

### 2. Fast Matrix

当前新生成报告已支持与 Event 共用的曲线交互、调仓导航和分类页签。
在线实例保留历史原样；保存结果可通过[统一入口](../docs/reference/matrix_reports.zh-CN.md)生成新报告。

将保留的信号送入组合研究，由组合规则生成目标仓位；Fast Matrix 评估这些目标的调仓、
手续费、滑点、资金费、标记价格估值、敞口和净值。可搜索索引用于比较研究 run，每个详情页
解释一组精确设置。

这些仍是研究结果，由用户决定哪些候选值得进入正式回测。

在线实例是一个选定的研究 run。它保留了负的净收益，目的是如实展示计入成本后的研究过程，
而不是挑选一条盈利曲线作为宣传。

### 3. Event 引擎

Event 引擎负责正式回测，尤其适合移动止损、风险优先级、滚仓保证金或中断恢复等依赖时序状态
的策略。报告把收益和回撤连接到精确成交、持仓变化、风险事件、设置、数据版本与源码指纹。

仓库保存的在线实例对应不可变的 5 月 run `a17-ca0c6d168e37c07b06239452`，独立中文报告
可从曲线追溯完整成交、持仓和风险证据。

## 推荐探索路径

1. 安装 BFBT，确认本机可以运行 `bfbt --help` 和 `bfbt doctor`。
2. 按照[入门教程](../docs/guides/beginner_tutorial.zh-CN.md)下载一份小型公开数据并生成第一份正式
   回测报告；不需要 API key。
3. 在浏览器中打开报告，从净值曲线选择一笔成交，再追溯到对应持仓和风险证据。
4. 按照[用户手册](../docs/guides/user_manual.zh-CN.md#13-fast-matrix-常规截面研究)继续体验 Quick
   Research 和 Fast Matrix。
5. 需要联合信号时，使用[多因子研究](../docs/reference/multifactor_research.zh-CN.md)，审阅
   样本外预测，再审阅/冻结组合规则，之后才授权 Matrix。
6. 分别理解预测能力、组合经济性与正式执行证据；通用 Agent 的记录式路线尚未自动插入
   多因子阶段。

用于了解入口的命令：

```bash
bfbt research list-factors
bfbt research preview --help
bfbt data plan --help
bfbt research multifactor --help
bfbt research matrix-run --help
bfbt research study-report --help
bfbt run --help
bfbt report --help
```

所有生成数据和报告均保存在 `data/backtest/` 下，不提交到 Git。

## 可选的已验证案例

[`r5_t4_h2_rolling_202605_202607.json`](r5_t4_h2_rolling_202605_202607.json) 定义了一个额外的
三个月证据案例。它可以验证并比较本机已经完成的三次回测，但大体积行情与 run 产物按设计不
存放在仓库里，因此它不是新用户的默认入口。

如果本机已经保存这三个精确 run，可以只读检查：

```bash
bfbt showcase inspect \
  --spec showcase/r5_t4_h2_rolling_202605_202607.json
```

也可以验证产物并生成独立中英文对比页面：

```bash
bfbt showcase prepare \
  --spec showcase/r5_t4_h2_rolling_202605_202607.json
```

生成页面位于 `data/backtest/showcases/` 下，只展示已有证据，不生成新预测，也不替代完整
研究流程。
