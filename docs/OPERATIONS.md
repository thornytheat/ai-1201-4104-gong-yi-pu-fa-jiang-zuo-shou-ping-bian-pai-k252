# 公益普法讲座首屏编排运行演练

当社区课程排班员验证一次变更时，先用命令行运行 `PYTHONPATH=src python3 -m civic_talks demo`，核对初始回执和异常回执的 `release` 与 `state`。正常请求为 `renter workshop neighborhood:river`。批量更正中报名数超过容量，回执返回候选脱落原因。

随后启动容器并调用 `/api/talks/frontpage`。用样例请求确认当前版本和 `opening_session`，再用管理员凭据发布 `sample_data/amendment.json`。正常场景返回 `slate-programmed`。样例事故后预期状态为 `review-program`，恢复请求预期为 `slate-programmed`。

完成时，检查正常与事故状态的原因和观测版本都能对账。重新启动同一数据目录，确认服务继续读取最后版本。遇到 409 时先读取 `/healthz`，审查操作的版本与标识再决定重试。

## 翻译席位双路出单演练

先 `seed` 发布目录，再执行 `python -m civic_talks translation sample_data/translation_request.json`。请求在 `options.translation_booking` 里声明 `directed_requests` 与 `walkup_requests`。回执 `state` 为 `translation-slate-issued` 时，逐项核对 `directed_seats + walkup_seats` 不超过 `available_translation_seats`，并对照 `considered_observations` 的批次与 `as_of` 确认只采纳了不晚于查询时刻的读数；晚到读数只增加 `excluded_observations`。

当某场次预计到场超过 `seats` 或翻译容量不足时，整场返回 `translation-slate-refused` 且 `items` 为空，原因写入 `reasons`。已开讲或处于暂扣期的场次不上单。对距开讲在热窗口内的热门课，确认 `directed_reserved` 保护位未被 `walkup_seats` 占用；定向无需求时该场次带 `protected-block-awaiting-directed` 留在单上，对应爽约空座语义。两路实际供给汇总在 `translation_demand`，报名照出单结果办理。
