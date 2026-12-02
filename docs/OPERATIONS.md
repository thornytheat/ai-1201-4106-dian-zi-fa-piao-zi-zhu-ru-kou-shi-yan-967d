# 电子发票自助入口实验运行演练

当电子票据产品运营验证一次变更时，先用命令行运行 `PYTHONPATH=src python3 -m invoice_entry demo`，核对初始回执和异常回执的 `release` 与 `state`。正常请求为 `e invoice channel:merchant`。入口暂停时给客服引导。真实曝光偏移达到阈值时，当前实验纪元持久化熔断。

随后启动容器并调用 `/api/invoice/entry`。用样例请求确认当前版本和 `receipt_entry`，再用管理员凭据发布 `sample_data/amendment.json`。正常场景返回 `invoice-routed`。样例事故后预期状态为 `invoice-support`，恢复请求预期为 `invoice-routed`。

完成时，检查正常与事故状态的原因和观测版本都能对账。重新启动同一数据目录，确认服务继续读取最后版本。遇到 409 时先读取 `/healthz`，审查操作的版本与标识再决定重试。

## 实验结项演练

结项只认真实链路：`/api/invoice/entry` 分派 → `/api/exposures` 确认曝光 → `/api/completions` 受理办结 → `/api/closures` 签发结项单，写接口均需操作员凭据。

1. 先在没有确认曝光时调用 `/api/completions`，预期 422 `no-confirmed-exposure`，并在 `completion_rejects` 看到留痕；补齐曝光后同一发票可正常计入。
2. 对同一 `invoice_id` 用不同 `entry_id` 重复申报，预期第二次 `counted:false`、`reason:duplicate-invoice`，确认一次开票不被重复计作办结。
3. 调用 `/api/closures` 签发结项单，核对 `facets` 中 `assigned`（ITT）与 `succeeded`（PP）两套口径的 `success_rate` 与 `challenger_minus_control`，以及 `crossover` 的跨入口办成清单。
4. 再补一条时刻更晚的办结，用相同 `closure_id` 重发结项申请，确认返回与首次完全一致（`frozen:true`、`eligible_completions` 不变），迟到数据没有改写原单。
5. 依据 `decision` 解读：`retain` 新入口可常驻，`retire` 下线，`hold` 因样本不足或落在无差别区需继续观察；阈值由 `closure_min_per_arm`、`closure_noninferiority_margin`、`closure_superiority_margin` 控制。

