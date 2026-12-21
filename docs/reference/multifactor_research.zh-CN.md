# 多因子预测研究第一版

[English](multifactor_research.md)

本模块比较等权、OLS 和固定 α 的 Ridge 在连续滚动样本外区间的预测能力，输出每块参数、
完整预测、指标和审计证据。组合构建、Fast Matrix 和 Event 继续承担原有职责。
模块不会下载数据，也不会自动晋级候选。

## 输入和时间规则

`bfbt research multifactor schema` 输出严格的研究及组合选择合同。研究配置是 JSON/YAML，
至少包含精确 Snapshot/hash、Universe/标签版本、因子列表及方向依据、因子集合、研究总
区间、基础/决策周期、入场延迟、标签 horizon、训练/测试/滚动长度和 Ridge α。
完整配置示例见[英文参考](multifactor_research.md)。

Snapshot 的 `dataset_version` 与 Bars 成员版本可能不同，后者用 `bars_dataset_version`
明确指定；省略时解析为前者，仍须与实际成员匹配。所有身份拒绝 `latest`。

原始宽面板包含以下列：

| 列 | 含义 |
|---|---|
| decision_time / symbol / is_eligible | 唯一决策键和当时 Universe 资格 |
| x_因子名 / available_因子名 | 原始 Float64 因子值和最早可用时间 |
| label / label_valid | 未来简单价格收益及有效性 |
| label_start / label_end / label_available_at | 真实标签区间及成熟时间 |

时间使用 UTC 毫秒。第一版定义入场为 `decision_time + entry_delay_bars × base`，退出为
入场加 horizon，均要求真实 trade open；标签最早在退出所在基础 bar 完成后成熟。
`panel_from_results` 可适配已有 FactorResult、LabelResult 和 Universe，要求确认原始因子
未被预处理。旧标签若使用不同成交时钟会明确拒绝，不移动旧标签伪装兼容。
外部提供的因子公式和原始发布时间是调用者提供的事实，面板校验不会独立证明公式正确。

预处理在每个时点、共同 X 完整截面内独立进行：1%/99% 线性分位数截断，再用总体标准差
做 z-score。常数列为 0，缺失/晚可用值有排除原因；不使用未来标签决定截面。
OLS/Ridge 合并时间和标的训练，每行等权；IC 汇总按有效决策时点等权。

滚动采用固定训练长度、连续不重叠测试块，step 必须等于 test_length。每块只用严格早于
cutoff 的成熟标签，按实际标签区间 purge；边界恰好成熟也排除。测试块内参数不变。
不足完整测试块的尾部单独列出；训练不足会保留 blocked 块并使研究为 incomplete，不切换模型。

Ridge 目标为平均平方误差加 α 倍系数平方和，截距不惩罚。数值实现为有界 Float64
QR/Jacobi-SVD，无新增依赖；OLS 秩亏时保留最小范数解和警告。最多 32 因子，并有窗口
行数、RSS、磁盘和块数预算。容量门不表示已经做过真实全市场容量验收。

## 使用流程

先准备现有精确 Snapshot、原始宽面板及研究配置，均存于 `data/backtest/`。

```bash
bfbt research multifactor panel-build \
  --spec data/backtest/workspaces/mf/study.yaml \
  --input-panel data/backtest/workspaces/mf/raw-panel.parquet \
  --snapshot-manifest data/backtest/workspaces/mf/snapshot.json \
  --output data/backtest/workspaces/mf/panel --allow-write

bfbt research multifactor plan \
  --spec data/backtest/workspaces/mf/study.yaml \
  --panel data/backtest/workspaces/mf/panel/manifest.json

bfbt research multifactor run \
  --spec data/backtest/workspaces/mf/study.yaml \
  --panel data/backtest/workspaces/mf/panel/manifest.json \
  --allow-research --allow-write

bfbt research multifactor inspect data/backtest/research_runs/mf-RUN_ID
```

plan 只读；run 分块写入 `data/backtest/workspaces/multifactor/`，通过固定 inode 的非阻塞锁
避免同工作区同时写入，并原子发布不可变 `mf-*`。中断后执行相同命令，仅复用身份和
校验和一致的完整块。配置、代码或数据变化形成新身份，不能复用旧块。
实际 RSS 观测单独存于 `workspaces/multifactor/runtime/<run_id>/`，不进入确定性结果 hash。

留出块默认封存。打开时同时要求 `--include-holdout` 和匹配配置 `freeze_hash` 属性的
`holdout_freeze_hash`。应在看留出结果前冻结研究方法；可按预先声明的滚动规则使用之前
已经成熟的标签训练后续块，但不能据留出表现重新选规则后继续声称未见样本。

## 输出与解释

报告包括逐块系数/截距、变化轨迹、训练相关性、数值诊断、训练排除明细、完整预测和
分组指标，并链接全部审计文件。英文为 report.html/report.en.html，独立中文为
report.zh-CN.html。

- 三条路线共同比较 IC、Rank IC、分组差、覆盖率和区间稳定性。
- OLS/Ridge 另比较 MSE、MAE、测试均值 R²，以及对冻结训练均值基线的预测 skill。
- 等权为无量纲分数，数值误差明确不适用；ICIR 未年化，仅描述稳定性，不作显著性判断。
- 因子集合比较使用共同训练/评估样本；后列集合分别与第一个集合比较，保留配对数和缺失原因。
- 分组标签收益不含费用、滑点、funding 或仓位状态，不能直接当作策略净值。

## 组合人工交接

流程为 **基础组合规则 → 人工审阅或微调 → 冻结配置 → Fast Matrix**。仅做预测研究时
可以不进入此阶段。现有子命令如下，各自的完整参数用 `--help` 查看：

1. `portfolio-template`：根据研究配置打印基础组合，显式提供因子集合、模型、手续费、滑点
   和预估换手。模板为多空各取 20%、组内等权；funding 明确关闭，审阅时可启用并绑定数据。
2. `portfolio-draft`：绑定选定研究、组合 choice 文档、真实行情文件和 Snapshot hash，打印
   模型映射、目标预览及成本要求，不写入或执行研究。
3. `portfolio-freeze`：提供原草案、最终 choice、审阅人、理由及明确 UTC 审阅时间；
   `--allow-write` 记录直接接受或修改后的差异。高成本时必须额外 `--acknowledge-cost`。
4. `portfolio-schedule`：用 `--allow-write` 可导出冻结规则生成的 TargetSchedule，不运行 Matrix。
5. `portfolio-matrix-run`：在独立的 `--allow-research --allow-write` 后运行现有 Matrix，
   发布带审阅和上游来源链的普通 `fm-*`。

审阅记录是独立派生产物，不回写旧研究。可以直接接受基础规则，不要求每次改参数。
每轮运行前审阅，运行内的每次调仓自动执行。任何后续改动重新生成版本和冻结记录；
Matrix 之后进入 Event 仍需人工晋级。

`choice.rules` 复用既有无状态 PortfolioConfig，是实际选币规则来源；支持排名前后按数量/
分位选择、等权/按分数、敞口和静态单币截断。`choice.execution` 为 Matrix 账户配置，
重叠的仓位字段须一致。后者的 rank 元数据不替代已生成的 TargetSchedule。
单币截断不重新分配剩余资金；状态性换手限制和未绑定波动率输入明确拒绝。
不会调用 V1 账户引擎或新增组合优化器。

信号缺失时按明确政策报错或将整个该时点截面置空平仓；所有出入场仍需真实 open。
末尾在 `end + delay × base` 添加空的完整调仓快照以平仓，行情须覆盖此成交 bar。
人工审阅不等于研究执行授权。

纯模型比较应保持组合与成本一致，冻结记录和 Matrix context 的
`portfolio_comparison_hash` 可校验这一点。各模型分别优化组合后只能称为策略方案比较。

详细合同见[设计](../design/multifactor_research_v1.md)，实际证据见[A47](../acceptance/A47.md)。

## 优先解释预测效果的报告与旧结果重建（A49）

首页说明预测期限、决策/入场时钟、已开放阶段和有效样本，再依次展示总体样本外、开发/
验证对照、逐滚动块、共同样本基线增量和误差诊断。系数放后并折叠。样本外R²使用本范围
测试标签事后均值作分母；误差改善使用每块冻结训练均值。MAE/RMSE为收益百分点，MSE为
收益小数平方，误差改善百分比不是策略收益；等权只有分数，不展示收益误差/R²/skill。
日期数和币日行数不是独立样本数。

已有样本外预测可生成完整残差分箱、极端标签误差贡献，以及确定性有界散点（每组/模型
最多256点，带单位和y=x）。只有散点抽样，完整指标与分箱不采样、不裁尾。训练拟合仍为
“未记录”，不会悄悄重训。封存留出不打开。单份HTML包含主要指标、分段/逐块图表与解释，
离线可读；完整审计链接需保留邻接文件，原始数值可按原精度下载。

```bash
bfbt research multifactor report-rebuild data/backtest/research_runs/mf-EXACT_ID \
  --output-root data/backtest/reports/multifactor --allow-write
```

实际使用本人任务内的报告根。命令先校验旧清单，再写全新的 `mfr-*` 目录，记录来源hash与
渲染版本；不需要重跑回归，不准备行情或运行Matrix，不改旧run/manifest。可用
`--matrix-run <已校验fm目录>` 关联同研究的真实Matrix结果；没有该身份则显示未运行/未关联，
不伪造链接或净值。历史缺失字段或过大诊断明确降级，不补造数值。

新组合模板可用 `portfolio-template --local-missing-price` 显式启用独立Matrix局部缺价政策，
见[使用说明](fast_matrix_missing_price.zh-CN.md)。变更政策需新草稿、新审阅与冻结，不能热改旧配置。
