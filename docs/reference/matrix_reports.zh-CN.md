# Fast Matrix 交互报告

[English](matrix_reports.md)

新生成的 Matrix 报告与 Event 共用页面样式、曲线交互和页签组件。
两种 Matrix 存储格式、直接执行、批量候选、冻结组合及策略研究中的固定 Matrix 基线，
都通过标准发布器自动生成，无需 Agent 自行编写 HTML。

A56 进一步采用紧凑页头、标签与数值分行的指标卡，以及可实际点击的窄屏工具栏。
主视图只保留主要调仓入口；冻结配置、身份清单及完整审计集中在“完整记录”的资料入口。
手机首屏省略的区间元信息仍可从完整指标和配置中查到，未删除原始证据。

## 阅读方式

- **走势与交易**：悬停和点击净值曲线，定位起点、期末、真实最大回撤，前后浏览调仓与持仓变化。
  展示选中估值点的收益、敞口、换手、手续费、滑点和资金费。
- **策略说明**：查看已有因子说明、冻结的执行规则、目标权重及基础仓位分配。
- **完整记录**：查看身份、表现指标、当前页原始调仓、完整期末持仓及运行限制。
- **完整调仓入口**：逐页访问每条原生调仓记录；当前页达到边界时，调仓/持仓导航连接相邻页。
  同一时刻超过一页的合约不会截掉，页面明确只展示当前页记录。
- **缺价与资金费审计**：保留全部物理事件、无损区间和上下文，不将长区间展开成稠密表。

调仓的真实 fill_time 和关联曲线估值时刻分别显示，毫秒精度保留。
调仓面板显示变动合约的原始前后名义金额、目标权重、参考价和成本。
参考价遵循 Matrix 原生会计口径，不冒充 Event 的逐笔撮合价格。
曲线点没有加载调仓记录，不代表没有持仓。

Matrix 没有记录的逐币时点估值、未实现盈亏、历史 Rank 和 Event 风险仲裁不会虚构。
不展示无意义的止盈止损或风险仲裁页签。旧产物未保存期末快照时明确标为不可用，
不从目标权重假造实际持仓。新发布的内存格式额外保存原生 checkpoint 及 warnings，
只用于展示真实状态，不改变引擎 checkpoint 编码或经济结果。

## 从已保存结果重建

两种格式均使用标准入口；RUN 和 NEW_VIEW 均为完整路径，输出必须在 data/backtest 内：

    bfbt research matrix-report-rebuild RUN NEW_VIEW --allow-write --max-output-mb 1024

Python API：

    from pathlib import Path
    from bfbt.application.matrix_reports import rebuild_matrix_report

    manifest = rebuild_matrix_report(
        Path("data/backtest/owned/research_runs/fm-XXXXXXXXXXXXXXXXXXXXXXXX"),
        Path("data/backtest/owned/reports/NEW_VIEW"),
        allow_write=True,
        max_output_mb=1024,
    )
    report = manifest.parent / "report.zh-CN.html"

原有 research matrix-storage report-rebuild RUN OUTPUT --allow-write 委托同一入口。
study-report 子结果也使用保存结果重建，兼容两种格式和旧平面子链接。
输入先校验 manifest、表文件和配置身份，完成前再次校验源证据与报告器指纹。
不会重算因子、模型、目标或账户，不使用历史 checkpoint 续算。

输出必须是新目录；旧 run、报告、manifest 和冻结配置不改写。失败只留下未完成暂存证据，
不会发布成功目录。已存在的相同 run ID 仍返回原不可变报告；需要新版显示时显式重建新目录。新派生报告使用 matrix-derived-report/v2，保存来源 manifest SHA、
报告器源码 SHA 和流式 files.jsonl 校验索引。

## 离线与资源

报告版本为 matrix-report/v5-compact-workbench。兼容 report.html 是英文，
另有独立 report.en.html 和 report.zh-CN.html。页面与交互导航保留所选语言。
浏览器直接打开即可，不依赖网络、外部脚本、服务或本地 JSON fetch。

曲线保留至多 600 个均匀抽样点，另保留终点、真实最差回撤及本页关联估值点。
每页最多 200 条调仓记录及约 128 KiB 编码记录；全部调仓和期末非零持仓按页保留，
不会因曲线抽样消失。物理审计允许单条完整区间超过普通页目标，但设有 32 MiB 单记录硬门。
单文件 Parquet 用有限批次读取，磁盘表只逐行/逐批扫描，不调用全量 collect。

重建默认新输出预算 1 GiB，可显式设置 1–10,240 MiB。磁盘格式还保留原发布预算和可用空间门。
完整可读调仓/审计/持仓页面在新目录内；大原始 Parquet 和分片索引下载链接相对指向
已验证的源 run，移动报告时应保留这一相对关系，无需为更新显示复制整段经济历史。
离线分享全部交互入口时，应保留报告侧目录，而非只发主 HTML。

单独调用 render_matrix_research_report 可返回小结果的自包含页面；大结果须提供
report_root 或使用标准发布/重建入口，超限明确报错，不静默裁掉调仓记录。

技术完成、数据/资金费限制、期末未退出和经济有效性仍须分别判断。
共享格式不表示 Matrix 具有 Event 策略能力或已获正式确认。
本改造不改变 A51/A52 策略、A53 存储与恢复、A54 资金费及现有执行身份/检查点。

验收：[A55](../acceptance/A55.md)。

排版与真实浏览器验收：[A56](../acceptance/A56.md)。

报告升级不豁免源码/环境身份校验；不得跨不兼容身份硬续旧 checkpoint。运行库接入、固定版本部署和成员任务仍由管理方负责。

同次追加修复也覆盖 Event 手机工具栏按钮遮挡；两类报告共用修复后的按钮组布局，Event 报告标识为 a56-report/v20-responsive-toolbar。
