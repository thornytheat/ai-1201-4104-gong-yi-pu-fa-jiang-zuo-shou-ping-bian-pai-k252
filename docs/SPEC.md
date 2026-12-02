# 公益普法讲座首屏编排接口与数据

以文本相关度、发布时间和报名紧迫度为基础，按讲师限制首屏重复并为新场次保留机会。

## 请求与回复

`POST /api/talks/frontpage` 传入 `query`、整数 Unix 秒 `at`、可选 `request_id`、`limit`、`revision`、`previous` 和 `options`。`neighborhood` 选择查询区，示例用 `river`。`options.attendance_need` 可加边界条件。`audience_track_filter` 只能选择发布配置登记的来源。完整可运行请求在 `sample_data/request.json`。

输出结果包含判定时刻、发布版、当前生效版、状态、候选脱落原因与结果凭据。每个 `opening_session` 都指向明确的行版本。业务测量字段可随记录携带 `expected_turnout`、`booking_lead_minutes`、`translation_capacity`、`seating_delay_minutes`。额外计算值 `available_supported_seats` 的单位是 `seats`，并注明规则版本和参与计算的观察批次。

搜索尽量使用发布版与请求时刻确定的输入。相同请求标识携带不同内容或跨当前版本重放时返回 409。分页游标随目录版本失效。问答引用以 Unicode 字符位置切取原文。

## 翻译席位双路编排

`python -m civic_talks translation <request.json>` 读取当前发布快照，为需要翻译的居民生成首屏席位单。请求在 `options.translation_booking` 内给出两路整数需求：`directed_requests`（定向预约，已联系居民）与 `walkup_requests`（临时报名）。`options.neighborhood` 选择查询区，`at` 是判定时刻，可选 `revision` 固定到指定发布版。

逐场次先做资格判定，命中以下任一情况的场次不上单并计入 `reasons`：非开放状态、有效窗口外、跨区、`suspended`、`administrative-hold`、生效中的人工暂扣（左闭右开），以及 `starts_at <= at` 的已开讲场次。随后做容量拒绝：`expected_turnout > seats`（预计到场超限）或翻译容量/当前余席为 0（翻译容量不足）时，整场安排拒绝，`state` 为 `translation-slate-refused` 且 `items` 为空。

余席只采纳观测时间不晚于 `at` 的记录：`plan_attendance_updated_at > at` 的晚到读数计入 `excluded_observations`，不参与 `available_translation_seats`；多条及时观测取最保守的最小余席。距开讲不超过 `translation_hot_window_seconds`（默认 3600 秒）的热门场次，保留 `translation_hot_reserved_seats`（默认 2）个翻译位给定向预约；保护块不向临时报名开放，定向爽约时空座，并标记 `protected-block-awaiting-directed`。非热门场次的临时报名路由受 `translation_walkup_share_limit`（默认 0.5）限制。出单前守恒校验两路席位之和不超过余席与容量。

回执 `state` 取 `translation-slate-issued` 或 `translation-slate-refused`，`translation_demand` 汇总两路需求与实际供给，每个 item 带 `row_version`、余席、保护位数、两路分配席位数、采纳的观测批次与脱落检查项，供报名交接照单办理。

## 发布与查询状态

持久化采用SQLite WAL 增量链和逐记录倒排变更。`base` 控制预期版本，`operation_id` 使写入可重试。`upsert` 写入完整行，`remove` 从目录中撤下，`ban` 是不可由回滚恢复的撤销。`settings` 是合并进版本配置的完整顶层字段集合。普通有效窗口统一使用左闭右开区间。`POST /api/rollbacks` 需要 `base`、`to` 与 `operation_id`，回滚生成新版本。

`GET /healthz` 返回就绪状态和版本。`GET /routes` 返回已启用接口。读取请求须用 `application/json`，变更通过环境变量配置的操作员凭据授权。成功为 200，校验错误包含 `error` 与 `message`，过期游标和状态冲突为 409。
