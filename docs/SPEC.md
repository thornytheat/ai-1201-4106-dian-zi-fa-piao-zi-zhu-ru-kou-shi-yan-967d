# 电子发票自助入口实验接口与数据

按流量层和访客做两级确定性散列。只有实际匹配的入口可以记录曝光，重复曝光只计一次。

## 请求与回复

`POST /api/invoice/entry` 传入 `query`、整数 Unix 秒 `at`、可选 `request_id`、`limit`、`revision`、`previous` 和 `options`。`channel` 选择查询区，示例用 `merchant`。`options.invoice_client_need` 可加边界条件。`client_family_filter` 只能选择发布配置登记的来源。完整可运行请求在 `sample_data/request.json`。

输出结果包含判定时刻、发布版、当前生效版、状态、候选脱落原因与结果凭据。每个 `receipt_entry` 都指向明确的行版本。业务测量字段可随记录携带 `receipt_success_pct`、`latency_budget_ms`、`minimum_app_build`、`support_wait_sec`。额外计算值 `estimated_latency_ms` 的单位是 `ms`，并注明规则版本和参与计算的观察批次。

搜索尽量使用发布版与请求时刻确定的输入。相同请求标识携带不同内容或跨当前版本重放时返回 409。分页游标随目录版本失效。问答引用以 Unicode 字符位置切取原文。

## 发布与查询状态

持久化采用SQLite WAL 事务与持久化倒排快照。`base` 控制预期版本，`operation_id` 使写入可重试。`upsert` 写入完整行，`remove` 从目录中撤下，`ban` 是不可由回滚恢复的撤销。`settings` 是合并进版本配置的完整顶层字段集合。普通有效窗口统一使用左闭右开区间。`POST /api/rollbacks` 需要 `base`、`to` 与 `operation_id`，回滚生成新版本。
`POST /api/exposures` 接收 `decision_id` 和 `shown_at`。该接口只接受记录时窗内、可记录的真实分派。


`GET /healthz` 返回就绪状态和版本。`GET /routes` 返回已启用接口。读取请求须用 `application/json`，变更通过环境变量配置的操作员凭据授权。成功为 200，校验错误包含 `error` 与 `message`，过期游标和状态冲突为 409。
