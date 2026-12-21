# 为 BFBT 贡献代码

[English](CONTRIBUTING.md)

感谢参与。当前项目优先保证因果时序、经济语义、有限内存和不可变审计，而不是扩大命令或
因子数量。

## 开发流程

1. 从同步且已验证的 `main` 创建短期功能分支。
2. 在 issue 或变更说明中冻结行为、数据/配置身份和兼容边界。
3. 通用能力进入 `src/bfbt/`；真实策略规格与 run 映射进入 `strategies/`。
4. 同时更新聚焦测试、验收文档和维护状态。
5. 先安装仓库提交的 hash 锁定开发环境，再运行相关测试和完整离线 suite：

```bash
python -m pip install --require-hashes -r requirements/dev.lock
python -m pip install --no-deps --no-build-isolation -e .
python scripts/release_tools.py check-lock
python -B -m pytest -q
```

6. 提交前运行 `git diff --check`，确认没有数据、凭据、绝对本机路径或生成 run 被跟踪。

依赖变化必须遵循[发布与依赖政策](docs/reference/open_source_release.zh-CN.md)，不得手工修改
锁文件或自动合并依赖更新。公共扩展与兼容声明遵循
[扩展兼容政策](docs/reference/extension_policy.zh-CN.md)。

## 不可破坏的合同

- 保持 `Quick Research -> Fast Matrix -> Event 引擎` 的职责分离。
- 区分可选多因子预测、标的权重和账户执行，复用组合模块，保留组合审阅/冻结与后续 Event
  人工晋级。[组成概览](docs/design/architecture.zh-CN.md)同时说明数据、控制和审计设施。
- 保持时点化数据、下一根 K 线成交、显式成本和 UTC `[start, end)` 语义。
- Event 引擎的正式全市场运行必须分块、有限内存、可 checkpoint/恢复，并与连续执行经济等价。
- 不覆盖成功或失败的终态 run；修订必须获得新身份。
- 报告压缩曲线时仍须保留每笔成交、持仓变化和风险事件。
- 不加入账户 Client、API 凭据、下单入口或依赖 `.env` 的行为。

## 数据与联网测试

`data/backtest/`、数据集、catalog、checkpoint、workspace、run 和派生报告均不提交 Git。
默认测试必须离线且使用小型确定性 fixture。需要下载公开市场数据或执行长回测的验收，应在
变更说明中单独列出，并保存精确数据版本和产物身份。

## 新因子

新因子必须声明依赖列、窗口/warmup、可用时点、缺口政策、有限值政策和版本；必须有无前视、
跨 chunk 及边界 fixture。不要把任意 `eval`/`exec` 或 Agent 生成代码作为公共因子接口。
