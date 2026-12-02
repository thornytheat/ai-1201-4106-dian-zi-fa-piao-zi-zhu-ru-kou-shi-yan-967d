# 电子发票自助入口实验业务模块和回归

- 领域为 AI/ML - 搜索与推荐。
- 电子票据产品运营由开电子发票入口曝光请求生成同层实验中可用的自助开票分流单。
- 状态路径为 入口发布版 → 人群纳入 → 流量互斥与曝光统计 → 开票入口分流。

## 功能模块

| 模块 | 工作内容 | 入口 | 核心文件 | 测试 |
| --- | --- | --- | --- | --- |
| M1 开票发布簿 | 开票发布簿 | `/api/invoice/entry` | `src/invoice_entry/invoice_rollouts/contracts.py` `src/invoice_entry/invoice_rollouts/index_storage.py` `src/invoice_entry/invoice_rollouts/service.py` | `tests/test_invoice_rollouts.py` |
| M2 渠道筛选 | 渠道筛选 | `/api/invoice/entry` | `src/invoice_entry/journey_facets/contracts.py` `src/invoice_entry/journey_facets/formulation.py` `src/invoice_entry/journey_facets/service.py` | `tests/test_journey_facets.py` |
| M3 开票入口检索 | 开票入口检索 | `/api/invoice/entry` | `src/invoice_entry/channel_register/contracts.py` `src/invoice_entry/channel_register/matching.py` `src/invoice_entry/channel_register/service.py` | `tests/test_channel_register.py` |
| M4 参与人群判定 | 参与人群判定 | `/api/invoice/entry` | `src/invoice_entry/billing_cohorts/contracts.py` `src/invoice_entry/billing_cohorts/conditions.py` `src/invoice_entry/billing_cohorts/service.py` | `tests/test_billing_cohorts.py` |
| M5 实验分桶及熔断 | 实验分桶及熔断 | `/api/invoice/entry` | `src/invoice_entry/exposure_breaker/contracts.py` `src/invoice_entry/exposure_breaker/observations.py` `src/invoice_entry/exposure_breaker/service.py` | `tests/test_exposure_breaker.py` |
| M6 入口选择 | 入口选择 | `/api/invoice/entry` | `src/invoice_entry/entry_selection/contracts.py` `src/invoice_entry/entry_selection/selection.py` `src/invoice_entry/entry_selection/service.py` | `tests/test_entry_selection.py` |
| M7 开票分流回执 | 开票分流回执 | `/api/invoice/entry` | `src/invoice_entry/invoice_assignment/contracts.py` `src/invoice_entry/invoice_assignment/receipt.py` `src/invoice_entry/invoice_assignment/service.py` | `tests/test_invoice_assignment.py` |
| M8 实验结项 | 办结受理、双口径归因与常驻判定 | `/api/completions` `/api/closures` | `src/invoice_entry/experiment_closure/contracts.py` `src/invoice_entry/experiment_closure/service.py` | `tests/test_experiment_closure.py` `tests/test_live_workflow.py` |

## 边界条件与证据

| 类型 | 触发 | 影响 | 处理 | 处理位置 | 测试 |
| --- | --- | --- | --- | --- | --- |
| TRAP-54 | 发布版本与倒排错配 | 变更后历史版误用新倒排 | 按历史版本读取索引并验证回滚 | `src/invoice_entry/invoice_rollouts/index_storage.py` | `tests/test_invoice_rollouts.py::TestReleaseLedger::test_release_restores_previous_postings` |
| TRAP-45 | Unicode 展开偏移 | 用归一化字符位置切原文 | 保留原始字符区间 | `src/invoice_entry/journey_facets/formulation.py` | `tests/test_journey_facets.py::TestQueryIntake::test_offsets_point_back_to_original_input` |
| TRAP-53 | 批次内输入顺序变化 | 同一个检索被同批其他记录影响 | 按独立查询评分并确定性打破并列 | `src/invoice_entry/channel_register/matching.py` | `tests/test_channel_register.py::TestRetrieval::test_permuting_visible_records_keeps_same_order` |
| TRAP-44 | 异常行污染候选 | 无效时钟越过资格筛选 | 逐条掩码和记录原因 | `src/invoice_entry/billing_cohorts/conditions.py` | `tests/test_billing_cohorts.py::TestEligibility::test_malformed_dates_are_masked_independently` |
| TRAP-42 | 观察数据发生在请求以后 | 未来记录抬高线上值 | 观测和接收时间同时对齐 | `src/invoice_entry/exposure_breaker/observations.py` | `tests/test_exposure_breaker.py::TestOperationalSignals::test_invalid_source_clock_is_excluded` |
| TRAP-32 | 无效排序数值 | NaN 破坏顺序和 JSON | 在排序前拦截非有限值 | `src/invoice_entry/entry_selection/selection.py` | `tests/test_entry_selection.py::TestLiveSelection::test_irrelevant_numeric_outlier_does_not_propagate` |
| TRAP-19 | 异常发布中的业务前置条件 | 按正常流程继续下发项目 | 输出领域兜底或对应经核验的备用估算 | `src/invoice_entry/invoice_assignment/receipt.py` | `tests/test_invoice_assignment.py::TestIssuedResult::test_malformed_input_yields_an_auditable_fallback` |
| TRAP-61 | 未确认曝光的办结混入结项 | 找不到实验曝光仍计入，抬高改版成效 | 办结必须关联已确认曝光，否则拒收并留痕 `no-confirmed-exposure` | `src/invoice_entry/experiment_closure/service.py` | `tests/test_experiment_closure.py::TestCompletionIntake::test_completion_without_confirmed_exposure_is_excluded` |
| TRAP-62 | 同发票换入口重复报办结 | 一次开票被重复计作多次办结 | 以 `invoice_id` 唯一约束只认首次有效办结，重试返回 `duplicate-invoice` | `src/invoice_entry/experiment_closure/service.py` | `tests/test_experiment_closure.py::TestCompletionIntake::test_same_invoice_retrying_another_entry_counts_once` |
| TRAP-63 | 迟到办结改写已签发结项单 | 结项结论随数据漂移、无法对账 | 结项单签发即冻结落盘，同 `closure_id` 重放原样返回 | `src/invoice_entry/experiment_closure/service.py` | `tests/test_experiment_closure.py::TestClosureIssuance::test_late_completion_cannot_rewrite_an_issued_closure` |
| TRAP-64 | 单一归因口径偏差 | 只看首次分派会高估新入口，只看实际入口会漏掉引导 | 同时输出 assigned(ITT) 与 succeeded(PP) 双口径及 crossover 对账 | `src/invoice_entry/experiment_closure/service.py` | `tests/test_experiment_closure.py::TestClosureIssuance::test_crossover_is_attributed_differently_by_the_two_bases` |
