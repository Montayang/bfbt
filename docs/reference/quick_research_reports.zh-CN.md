# Quick Research 统一报告

内置因子、原生因子库和批量研究共用一个离线报告器。默认提供区间、K线等级、因子、预测期限
四项筛选、多个关键词联合搜索，以及按原始数值精度排序。不可用指标在升序和降序中均放最后。
分页只减少当前显示的行数，筛选、排序和JSON导出覆盖全部接纳的结果。
首列直接显示简短因子名，不再单列很长的索引键；完整索引键仍保留在搜索和JSON导出中。

## 统一入口

研究生产端保存计算结果时调用
`bfbt.application.quick_reports.publish_quick_results(summary, output_root, allow_write=True)`，
自动保存结果并生成报告。因子库已有原生诊断Parquet时，调用
`publish_saved_quick_diagnostics(tables, metadata, output_root, allow_write=True)`。
返回 `report_id`、`directory`、`report` 和 `reused`。各会话复用这些入口，不再自行拼静态HTML。
纯计算的 evaluator 和有界 `research preview` 保留原职责，不把少量预览冒充完整研究。

已有结果直接发布或重建：

```bash
bfbt research quick-publish data/backtest/research_studies/example/summary.json \
  --output-root data/backtest/reports/quick-research --allow-write
bfbt research quick-report-rebuild data/backtest/research_studies/example \
  --output-root data/backtest/reports/quick-research --allow-write
```

两个命令均只读已保存结果，不重算因子/标签，不启动Matrix或Event，写入需明确授权。多人运行库
使用本人任务的输出根。旧 `research study-report` 和 `render_quick_only_study_report` 也复用统一
报告器；研究合集重建会生成新的派生目录，分别链接Quick和Matrix，不覆盖原报告。

新 `qrr-*` 目录保留原始 `input.json`、规范 `summary.json`、来源 `source.json`、hash/大小manifest，
以及英文、中文独立HTML和默认英文别名。相同来源和报告器复用同一已校验目录，来源或报告器变化
则生成新身份。规范summary也能再次重建。历史报告、诊断表、run、manifest及封存留出均不改写。

## 输入及指标

兼容旧 `results` 数组和 `months -> factors -> quick_research` 汇总。生产端示例与批量bundle合同
见[英文完整参考](quick_research_reports.md)。每行提供区间、实际K线等级、因子code/version/
library_release、实际预测期限及已有指标；重复规格须提供不同 `index_key`。元数据必须描述真实
数据，报告器不会替来源认证公式、时点正确性或统计有效性。

`quick-research-batch/v1` 使用 `defaults` 和 `entries`；每项包含 `metadata`，以及已保存的
`results`、聚合Parquet的 `result_table`，或四类原生诊断的 `tables`。
诊断名为 `ic`、`quantile_returns`、`coverage`、`turnover`。描述符绑定相对 `path` 与 `sha256`，
可提供 `bytes`；原生诊断还可用精确列 `filters` 隔离单个因子/K线/期限。显式 `period_start` /
`period_end` 必须带时区，按 `[start,end)` 过滤；区间标签本身不裁数据。路径不能越过bundle根。
封存项只展示不可用，不打开诊断文件。原生生产端接口可自动生成这些bundle。

原生IC、Rank IC、未年化IR、为正日期比例、Rank换手按有限有效时点统计，IR使用样本标准差；
覆盖率为有效因子数总和/合资格数总和。分组差只统计最高组和最低组均有效的日期，需显式给定
`quantiles`（2–20），重复时点/分组键拒绝。未记录、缺列、无定义标准差、非有限数值均为不可用。
原始指标和策略方向指标分列，不相互冒充。

`1d`、`6h` 保留时长；明确 `horizon_bars: 24` 才显示 `24 bars`；无单位数字期限显示不可用。
分组差是对应期限未计费标签收益，不是策略收益；Rank换手不是账户换手；Rank IC为正日期比例
不是胜率。报告不自动挑因子或晋级策略。

上限：10万结果行、64MiB输入JSON、96MiB嵌入数据、16GiB显式来源文件、10万来源文件、每类原生
诊断过滤后200万行；超限明确拒绝，不悄悄截断或扩容。每页最多显示1000行，无远程脚本或资源。
来源与报告器hash用于识别派生视图，不能替旧研究补造未记录的合同。

验收见 [A50](../acceptance/A50.md)。
