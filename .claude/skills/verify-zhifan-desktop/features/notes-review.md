# F-D05 坑点笔记与今日复习

工作台视图 3 的自由笔记（静默自动保存）与今日学习台的复习卡（`#334`）。

## Sub-features

- `F-D05-note-save`：`[aria-label="坑点笔记正文"]` 输入 → `[data-testid="draft-save-status"]` 变「已自动保存」→ `note_revisions` 增长（`material-journey` / `practice-journey` `VERIFIED`）。
- `F-D05-note-restore`：重启后从继续卡片或线程列表回到同一线程，正文与保存前一致（`VERIFIED`）。
- `F-D05-review-card`：今日学习台的 `today-review-card`（复习会话 / 今日到期卡）；通过真实路径（能力目标错答 → FSRS-7 `Again` 到期）产生到期卡并进入 `/review/due/:cardId` 作答与反馈，越过 3 分钟 `REVIEW_WINDOW` 后推进 `review_count`、`counts_toward_daily_limit=1` 并清空今日队列（`VERIFIED`）。
- `F-D05-review-schedule`：线程工作台设置「3 天后复查 / 明天复查」写入 `review_schedules`，重启后重读 `schedule.dueAt` 与会话记录一致（`VERIFIED`）。
- `F-D05-cross-day-release`：跨 UTC 日自然到期并释放为 `released` —— `NOT RUN`（需要跨 UTC 日时间推进，单次隔离运行不伪造时间）。
- `F-D05-review-workspace-write`：学习地图单元「为这个单元开始复习」把 `resource_section` 复习会话开进中央工作区，打开即 `prepared → active`，保存一条回答写进 `review_session_responses` 并按 API 回读，草稿清空；结束这一轮后会话为 `completed` 且回答仍可见（`VERIFIED`，#120）。

## How to get to it (user POV)

- 线程页 → 视图 3「坑点笔记」→ 直接在正文里写，不点保存。
- 首页「今日 3 分钟复查」卡片 → 复习会话或到期卡（`/review/due/:cardId`）。
- 资料学习地图 → 单元「为这个单元开始复习」→ 中央工作区的「复习」标签（开始 / 作答 / 结束）。

## Driving it with WebKitWebDriver

笔记由 `material-journey` 与 `practice-journey` 覆盖；复习与排期由 `review-journey`（`scripts/drive/review-journey.mjs`）覆盖：

- 候选 SHA（工作区复习会话，2026-12-03）：`7a4595ace5932f3dbaba27f59c93dc862661c273`
- 状态：`VERIFIED`（今日到期卡闭环 + `review_schedules` 排期一致性 + 工作区复习会话开始/作答/回读/结束；跨 UTC 日释放仍 `NOT RUN`）
- 证据目录：`.logs/verify-desktop/20261203-142244-review/evidence/`（25 项检查全过，11 个 proof，含 `api-review-session-answered.json`、`db-review-responses.json`、`api-workspace-review-session-after-restart.json`、`provider_calls=0`、`review_tasks=0`）。
- 上一轮（仅到期复查与排期，`ReviewView` 写提交 `NOT RUN`）：候选 `b9b52dd2c97d66ea9af752637cd461183b8420bb`，证据 `.logs/verify-desktop/20261202-145210-review/evidence/`（17 项检查）。

## Gotchas

- 界面「已自动保存」是前端状态，服务端事实看 `note_revisions`；两者都要有，缺一不算通过。
- 笔记是单条共享笔记（视图 3 只有一个正文），不要在断言里假设「每个坑点一条 revision」。
- 隔离数据根为空时没有到期卡，这是正常空态，不是缺陷；禁止直写 `review_tasks` 或 `fsrs_cards` 造卡。
- 工作区复习会话的 `prepared → active` 是打开即激活：脚本用 `review-view[data-state="active"]` 与 `data-testid="review-answer-input"` 判断，不看按钮文案；已保存回答用 `data-testid="review-response-body"` 定位（可访问性快照只列出带 testid / role 的节点）。
- 后端 `REVIEW_WINDOW` 为 3 分钟（180 秒）：同一 3 分钟窗口内的 `/review/due/:cardId` 作答会记入 `Attempt` 与 `release_review_attempts`，但不会计入 `counts_toward_daily_limit` 或重算 `due_at`；`review_schedules` 为只追加表，投影取最早一条 `due_at`。
