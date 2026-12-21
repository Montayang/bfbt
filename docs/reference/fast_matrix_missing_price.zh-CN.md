# Fast Matrix 局部缺价

新组合研究需在完整配置中显式冻结独立的 Matrix 政策：

```yaml
config_version: v2
engine: {backend: fast_matrix, purpose: research}
run: {start: '2026-01-01T00:00:00Z', end: '2026-02-01T00:00:00Z'}
matrix_missing_price:
  audit_storage: {}
```

省略字段仍为历史严格模式。不要把 Event 的 `missing_price` 塞进 Matrix。
`portfolio-template --local-missing-price` 可生成明确启用该政策的基础规则，仍需人工审阅、
接受或微调后重新冻结。不得修改旧冻结文件来开启新能力。

缺真实开盘的新增风险只跳过当次，资金留在现金；不补选、不放大其他币或追开旧信号。
减仓保留到期意图，首个真实开盘恢复时正常成交、计费。持仓数量/成本保留，因果估值只供
记账，不能冒充可成交价格。被冻结的持仓继续占资金和敞口；期末无真实价保留未平仓并出
限定报告，不延长区间假平仓。多个待减仓合并为最强减仓目标并保留最早身份；后来的增仓
不取消逾期减仓。恢复当时有新的有效目标时，先完成旧减仓，再处理新目标。

资金费按真实 symbol/time 事件独立处理，不假设统一1/4/8小时周期。若需要揭示“应结算但
原始费率行缺失”，冻结 `matrix_missing_price.funding_event_schedule: explicit_obligations`，
通过 `matrix-run` 或 `portfolio-draft` 的 `--funding-schedule` 绑定独立版本的应付事件
Parquet（`symbol,funding_time`）。不能凭空造应付时钟。缺失费率默认保留未确认费用；
可显式冻结 `funding_rate_missing: error`。仅用 `source_events` 时，只接纳已提供行，
完整性没有独立验证，报告会保留该限制。全部输入都必须进入精确行情身份/文件hash。

使用分块模式和本人任务路径。Matrix CLI/组合交接将新政策检查点放在研究输出旁的
`workspaces/matrix/`；相同配置、源码、环境及输入可恢复校验成功的块。旧严格模式或
Event 检查点不迁移，新旧政策、依赖或源码不同不得混续。

新模板默认显式启用[有界磁盘审计 v2](matrix_audit_storage.zh-CN.md)：4 MiB 共用写缓冲、
独立受限的未结束区间状态和 10 GiB 实际磁盘预算，仍保留输入块、状态、RSS 硬门。
多候选串行共用整批磁盘上限。省略 `audit_storage` 仍使用旧格式及其累计上限：结果/
成交25万行、审计50万行且64MiB估算字节；这些旧累计限制不约束 v2 的逻辑观测数。
容量不足不裁掉经济历史、不偷偷缩区间。合成验收不承诺真实全市场容量。

读报告时同时检查 `missing_price.json`、完整缺价审计和期末持仓。净值不包含未知费用，
不能将其当作费用已为零；受影响敞口占权益也不是实际损失上界。Event 晋级保留来源，
但必须另外冻结 Event 经济政策。

详见[执行合同](../design/matrix_local_missing_price.md)与[A48验收](../acceptance/A48.md)。
