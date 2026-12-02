# 电子发票自助入口实验运行演练

当电子票据产品运营验证一次变更时，先用命令行运行 `PYTHONPATH=src python3 -m invoice_entry demo`，核对初始回执和异常回执的 `release` 与 `state`。正常请求为 `e invoice channel:merchant`。入口暂停时给客服引导。真实曝光偏移达到阈值时，当前实验纪元持久化熔断。

随后启动容器并调用 `/api/invoice/entry`。用样例请求确认当前版本和 `receipt_entry`，再用管理员凭据发布 `sample_data/amendment.json`。正常场景返回 `invoice-routed`。样例事故后预期状态为 `invoice-support`，恢复请求预期为 `invoice-routed`。

完成时，检查正常与事故状态的原因和观测版本都能对账。重新启动同一数据目录，确认服务继续读取最后版本。遇到 409 时先读取 `/healthz`，审查操作的版本与标识再决定重试。
