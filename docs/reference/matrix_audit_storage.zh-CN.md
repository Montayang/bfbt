# Matrix 缺价审计：有界存储与恢复

本功能改变证据的存储与读取，不改变 Matrix 的价格、交易、费用、资金费、缺价严重性或期末处理。Fast Matrix 仍用于固定预测基线；具体策略和参数实验使用 Event。

## 新任务的标准入口

在完整、经过审阅的 Fast Matrix/research 配置中使用：

```yaml
matrix_missing_price:
  audit_storage: {}
```

`portfolio-template --local-missing-price` 为新组合生成上述默认存储（基础规则版本 `top-bottom-20pct-equal/v3-disk-audit`）。组合仍须人工审阅或微调、冻结后执行。直接 `matrix-run`、已冻结组合执行、批量候选和策略研究中的可选 Matrix 基线共用原生实现。没有新增调度器或成员专用补丁。

三个省略规则不同：省略整个 `matrix_missing_price` 保持历史严格模式；`matrix_missing_price: {}` 保持旧缺价政策及旧内存审计；显式 `audit_storage: {}` 才启用新磁盘格式。旧配置省略新字段时，序列化与身份保持不变。不得改写已冻结任务以启用新格式。

可以从旧配置生成**新草稿**，命令只向终端输出展开后的 JSON，不修改输入文件：

```bash
bfbt research matrix-storage schema
bfbt research matrix-storage template configs/research.yaml
```

## 默认资源与进度

| 对象 | 默认预算与行为 |
|---|---|
| 三张输出表共用的写入缓冲 | 4 MiB 估算编码字节；每类最多 4,096 行，先到先刷新 |
| 未结束区间状态 | 16 MiB / 20,000 个；达到限制时切段落盘，不丢观测 |
| 内部工作窗口 | 最多 1,024 个基础时钟，并受原 chunk、输入行数和原生内存门限制，必要时自动缩小 |
| 实际磁盘预算 | 10,240 MiB；执行计入已提交块、孤儿块、当前写入；发布计入源 workspace 和新产物；串行候选共用整批上限 |
| 磁盘安全线 | 保留至少 128 MiB 可用空间 |
| 元数据 | 每个受检 checkpoint/索引最多 32 MiB；每块最多 4,096 个分片 |

这些是各类工作集边界，不是整个 Python 进程恰好只占 4 MiB 的保证。原输入、账户状态与进程 RSS 限制保留。旧 `max_audit_mb`、`max_audit_rows`、`max_output_rows` 只约束旧物化路径；新路径不再拿累计逻辑审计估算字节当作实际磁盘用量。

后台计算自身在 workspace 的 `resources.json` 写入已完成时钟、逻辑观测、闭合记录、未结束区间、缓冲峰值估算、RSS、磁盘与估计范围。最多使用最近 16 块的速度和实际增长率，给出低/峰值及安全系数；标的状态突变可能超出范围。发布另有 `publication-resources.json`，中间阶段记录实际写入与 RSS；无法可靠估计的 ETA 明示为空。无需 Agent 持续轮询。

```bash
bfbt research matrix-storage status data/backtest/owned/workspaces/RUN_ID
```

`capacity_paused` 是资源暂停；`research_status` 是原有经济/数据资格。计算完成但尚未发布显示 `execution_completed_unpublished`。不把资源暂停当作成功研究结果，不靠重置统计继续。

## 查看与导出

新报告已统一到 [Event 风格交互界面](matrix_reports.zh-CN.md)，支持曲线选点、
调仓/持仓导航和分类页签；下面的静态审计分页仍作为完整证据入口保留。
两种保存格式的标准重建入口为 research matrix-report-rebuild。

标准发布自动生成中英文离线报告。首屏摘要与净值图有界；全部精确事件及区间位于 `audit-pages/`，通过静态上一页/下一页、游标索引 `pages.jsonl` 和 Parquet 索引访问，不依赖网络或浏览器读取本地 JSON。每笔成交、仓位变化和资金费义务保留；显示曲线抽样不删除审计导航。

缺价名单属于覆盖诊断；缺价持仓属于账户影响。逻辑次数、物理记录数、Parquet 字节和旧估算字节分别披露。受影响敞口不是损失上界，比例必须关联逐时钟权益，不能冻结为一段常数。完整期末持仓、待退出与资金费限制链接到 `missing_price.json`。

从保存的 v2 结果重建新报告，不重算因子、模型或账户，不改旧结果：

```bash
bfbt research matrix-storage report-rebuild data/backtest/owned/runs/RUN_ID \
  data/backtest/owned/reports/NEW_VIEW --allow-write
```

逐时钟 CSV 展开可能远大于压缩结果，必须显式给出观测与磁盘上限；输出目录必须是新的：

```bash
bfbt research matrix-storage export data/backtest/owned/runs/RUN_ID \
  data/backtest/owned/exports/NEW_EXPORT \
  --max-observations 1000000 --max-disk-mb 2048 --allow-write
```

展开使用磁盘排序索引、有限活动区间堆和流式 CSV，校验旧逐条字段及补充上下文的逻辑 hash。导出包括真实待退出/持仓上下文，成功才写成功 manifest；预算不足留下未完成状态，不能当作完整导出。展开权限不代表运行策略权限。

## 恢复与升级

新路径使用 `matrix-gap-checkpoint/v2`；旧 v1 checkpoint 不迁移。新源码、新存储政策或新输入需要新冻结任务，保留原任务、日志、失败状态、checkpoint 和已发布结果。可以复用独立验证过的原始数据/已保存预测，但不能把旧失败块塞进新运行。

同身份恢复会验证所有已提交块的大小与 hash。未提交暂存块和孤儿块保留并计入空间，不自动删掉、不复用；损坏的已提交块明确拒绝。容量或写入故障只回到最后有效提交边界，不覆盖旧块。若连暂停文件也写不下，仍向调用者报告类型明确的失败。

磁盘预算与剩余空间安全线可在获得当前资源批准后修订，保留原配置身份与单独的审批历史；其余资源/经济字段不能借此改变：

```bash
bfbt research matrix-storage revise-budget data/backtest/owned/workspaces/RUN_ID \
  --disk-budget-mb 20480 --approved-by reviewer --reason 'approved owned disk allocation' \
  --allow-write
```

这不是无限扩容，也不绕过整批预算或现有团队准入。恢复执行、报告写入和部署仍遵守当前任务权限。成员、槽位、真实租约、默认整批内存和线程政策由管理方接入，开发交付不更改现场规则。

格式、调用方迁移见[存储合同](../design/matrix_audit_storage.md)；合成容量与故障证据见 [A53](../acceptance/A53.md)。
