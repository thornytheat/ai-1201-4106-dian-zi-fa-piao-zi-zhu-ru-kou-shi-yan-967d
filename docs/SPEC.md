# 电子发票自助入口实验接口与数据

按流量层和访客做两级确定性散列。只有实际匹配的入口可以记录曝光，重复曝光只计一次。

## 请求与回复

`POST /api/invoice/entry` 传入 `query`、整数 Unix 秒 `at`、可选 `request_id`、`limit`、`revision`、`previous` 和 `options`。`channel` 选择查询区，示例用 `merchant`。`options.invoice_client_need` 可加边界条件。`client_family_filter` 只能选择发布配置登记的来源。完整可运行请求在 `sample_data/request.json`。

输出结果包含判定时刻、发布版、当前生效版、状态、候选脱落原因与结果凭据。每个 `receipt_entry` 都指向明确的行版本。业务测量字段可随记录携带 `receipt_success_pct`、`latency_budget_ms`、`minimum_app_build`、`support_wait_sec`。额外计算值 `estimated_latency_ms` 的单位是 `ms`，并注明规则版本和参与计算的观察批次。

搜索尽量使用发布版与请求时刻确定的输入。相同请求标识携带不同内容或跨当前版本重放时返回 409。分页游标随目录版本失效。问答引用以 Unicode 字符位置切取原文。

## 发布与查询状态

持久化采用SQLite WAL 事务与持久化倒排快照。`base` 控制预期版本，`operation_id` 使写入可重试。`upsert` 写入完整行，`remove` 从目录中撤下，`ban` 是不可由回滚恢复的撤销。`settings` 是合并进版本配置的完整顶层字段集合。普通有效窗口统一使用左闭右开区间。`POST /api/rollbacks` 需要 `base`、`to` 与 `operation_id`，回滚生成新版本。
`POST /api/exposures` 接收 `decision_id` 和 `shown_at`。该接口只接受记录时窗内、可记录的真实分派。

### 办结与结项

`POST /api/completions` 接收 `decision_id`、`invoice_id`、实际开成的 `entry_id` 与整数 Unix 秒 `recorded_at`，受理一张发票的开票办结。它只计入能关联到**已确认实验曝光**的可记录分派：找不到确认曝光返回 `no-confirmed-exposure`，决策不存在返回 `unknown-decision`，非实验保护路径返回 `decision-not-experimental`，实际入口未登记返回 `unknown-entry`。同一张 `invoice_id` 只认第一次有效办结，换入口重试返回 `counted:false` 与 `duplicate-invoice`，不重复计作办结。所有拒收都在 `completion_rejects` 留痕以便对账。

`POST /api/closures` 接收实验 `experiment`（分派回执里的完整 `experiment.key`）、`closure_id` 与可选 `cutoff_at`、`issued_at`（`issued_at` 不得早于 `cutoff_at`）。结项单按 `cutoff_at` 截断办结，签发后写入 `closure_documents` 即冻结：同一 `closure_id` 重放原样返回，迟到的办结记录不能改写原单。

结项单同时保留两种归因口径，避免单一口径偏差：

- `assigned`（首次分派，ITT）：按访客首次被分到的变体统计，衡量改版带来的整体增量；访客被分到新入口却转回旧入口才开成时，功劳仍记在新入口，因此可能高估新入口独自办成的能力。
- `succeeded`（实际开成入口，PP）：按发票真正开成的入口统计，反映入口自身办成能力；但新入口引导后到旧入口完成的部分不计入新入口，可能漏掉引导价值。
- `crossover` 给出「分到新入口、最终在对照入口办成」的数量与具体入口，用于两口径对账。

常驻判定 `decision` 取首次分派口径：单臂确认曝光低于 `closure_min_per_arm` 为 `hold`（`insufficient-sample`）；新入口办成率差值低于负的 `closure_noninferiority_margin` 为 `retire`；差值达到 `closure_superiority_margin` 为 `retain`；落在无差别区间为 `hold`。三项阈值均可在发布 `settings` 中覆盖，默认分别为 30、0.02、0.05。两个写接口与发布、回滚、曝光一样需要操作员凭据。


`GET /healthz` 返回就绪状态和版本。`GET /routes` 返回已启用接口。读取请求须用 `application/json`，变更通过环境变量配置的操作员凭据授权。成功为 200，校验错误包含 `error` 与 `message`，过期游标和状态冲突为 409。
