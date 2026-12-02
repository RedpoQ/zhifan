# F-D05 坑点笔记与今日复习

工作台视图 3 的自由笔记（静默自动保存）与今日学习台的复习卡。

## Sub-features

- `F-D05-note-save`：`[aria-label="坑点笔记正文"]` 输入 → `[data-testid="draft-save-status"]` 变「已自动保存」→ `note_revisions` 增长。
- `F-D05-note-restore`：重启后从继续卡片或线程列表回到同一线程，正文与保存前一致。
- `F-D05-review-card`：今日学习台的 `today-review-card`（复习会话 / 今日到期卡）；有到期卡时进入复习会话作答。
- `F-D05-review-session`：复习会话里的作答与反馈 —— `NOT RUN`。

## How to get to it (user POV)

- 线程页 → 视图 3「坑点笔记」→ 直接在正文里写，不点保存。
- 首页「今日 3 分钟复查」卡片 → 复习会话或到期卡。

## Driving it with WebKitWebDriver

笔记部分由 `material-journey` 第 7 与第 9 步覆盖：输入 → 等「已自动保存」→ `db-note-revisions.json` →
重启 → 继续卡片 → 视图 3 → 读 textarea 的 `value` 断言正文一致。

复习部分：`NOT RUN`。新建 `review-session` 场景时，先用真实路径造到期卡（完成一次作答并等到期），
再进复习会话，断言作答与反馈；不要直接写 `review_tasks` 造数据。

## Gotchas

- 界面「已自动保存」是前端状态，服务端事实看 `note_revisions`；两者都要有，缺一不算通过。
- 笔记是单条共享笔记（视图 3 只有一个正文），不要在断言里假设「每个坑点一条 revision」。
- 隔离数据根为空时没有到期卡，这是正常空态，不是缺陷。
