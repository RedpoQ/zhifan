# F-D06 断点恢复：重启后从两个入口续学

关掉应用再打开，用户应该能从首页「接着上次继续」或线程列表回到同一条线程、同一份草稿、
同一版能力目标，而不是重新开始一份。

## Sub-features

- `F-D06-continue-card`：首页 `[data-testid="today-continue-list"]` 里出现该线程，点进去回到同一 `threadId`。
- `F-D06-list`：`全部记录` → `/threads` → `a[href="/threads/<id>"]` → 同一 `threadId`。
- `F-D06-draft`：草稿与坑点笔记正文恢复。
- `F-D06-objective`：无来源线程回到最后密封的能力目标版本与同一批 Attempt。
- `F-D06-no-duplicate`：恢复过程不新增线程、不新增单元。
- `F-D06-due-queue`（#442）：答错入队的 FSRS 卡跨关闭仍在今日到期队列里，`cardId` 与 `due_at` 与关闭前一致。
- `F-D06-due-continue`（#442）：从今日学习台点到期卡 → 同一 objective 版本、原线程未新建、原作答记录可读；
  再答一次后 `review_count` +1、`due_at` 前移，重开后仍只有一份记录。

## How to get to it (user POV)

- 写入一点内容（笔记/作答）→ 关闭应用 → 重新打开 → 首页「接着上次继续」。
- 或者用侧栏「导入或新建」进到学习线程列表，从列表里点回线程。
- 答错一道题 → 关闭应用 → 重新打开 → 首页「今日 3 分钟复习 / 今日到期卡」里点回那张卡。

## Driving it with WebKitWebDriver

三个场景都包含重启：`material-journey` 第 9 步、`free-journey` 第 7 步、
`restart-continue-journey` 场景 A 第 4 步与场景 B 第 5 步。机制是删会话 → 同一运行目录新建会话
（`restartApp()`；`restart-continue-journey` 用同路径的 `closeAndReopen()`，只为在两步之间多读一次诊断日志）。

结束状态：`api-thread.json` 与重启后重读的线程 id 一致；`note-restored-after-restart` 的 textarea `value`
包含原文本；`resumed-after-restart` 的能力目标版本与重启前相同、`objective-evidence-record` 仍是 2 条。

## #442 的真实运行（两个验收项）

场景 `restart-continue-journey`，运行目录
`.logs/verify-desktop/20261205-172845-442-restart/`，候选 `3c903929`（`origin/main` 已并入本分支、工作区干净），
未打包 release 二进制由本 worktree 构建（`build ok in 26s`），`provider_calls=0`。断言 38/40 通过，
两个未通过项都指向同一件事：关闭动作不是应用自己的控件。同一场景在并入 `origin/main` 之前的
`20261205-171637-442-restart` 上是同样结果（38/40）。

| 验收项 | 结论 | 证据（`evidence/` 下） |
| --- | --- | --- |
| A1 答错一题拿到 `cardId`/`due_at` | 通过 | 场景 A 的 `01-wrong-answer-receipt.*`、`db-answer-attempts-before-close.json` |
| A2 用应用自己的关闭控件退出 | `BLOCKED`（通道能力，不是应用缺陷） | 场景 A 目录的 `close-paths.json`、`diagnostics-on-close.log` |
| A3 重开后队列里仍有这张卡 | 通过 | 场景 A 的 `03-today-desk-after-restart.*`、`api-review-today-after-restart.json` |
| A4 `due_at` 与关闭前一致、没有被重建成新卡 | 通过 | `db-fsrs-cards-after-restart.json`（`due_at=2026-12-05T17:28:50.307016+00:00`，`review_count=1`，`created_at` 未变） |
| B1 点卡回到原 objective 版本、原作答可读 | 通过 | 场景 B 的 `01-due-card-opened.*`、`02-original-answer-in-original-thread.*`、`api-due-target.json` |
| B2 再答一次 `review_count` +1、`due_at` 前移 | 通过 | `db-fsrs-cards-after-answer.json`（`review_count=2`，`due_at=2026-12-05T18:18:09.557311+00:00`）、`db-fsrs-review-history.json`（rating 1 → 3，间隔 `2026-12-05T17:28:47` → `17:31:52`） |
| B3 重开后只有一份记录 | 通过 | 场景 B 的 `db-study-threads-after-second-restart.json`（1 条）、`db-answer-attempts-after-second-restart.json`（2 条） |
| B4 线程 id 不变、作答条数不增、`due_at` 已推进 | 通过 | `06-original-thread-after-second-restart.*`、`due-at-advance.json` |

### A2 为什么是 `BLOCKED` 而不是通过

三条子路径都真的执行了，结果在场景 A 目录的 `close-paths.json`：

- 页面上 28 个可交互控件里没有任何「退出 / 关闭应用」按钮或菜单项——产品没有应用内退出控件。
- `window.__TAURI__.window.getCurrentWindow().close()` → `rejected: Command plugin:window|close not allowed by ACL`
  （`frontend/src-tauri/capabilities/default.json` 只放行 `core:window:allow-set-title`）。
- 窗口标题栏由 WSLg 的 Weston 合成；本机 X 树里没有知返窗口（GTK 走 Wayland），WebDriver 只能操作页面内容。

删会话关掉应用后，诊断日志在关闭窗口期写了 0 行：`window.close_requested` / `app.exit_requested` /
`process.exit` 一个都没有，说明这次关闭走的是驱动而不是应用自己的关闭路径（`close-aftermath.json`）。
关掉后、重开前扫描本运行数据根的进程，没有残留 IPC worker，所以后续读库不是旧进程的视图。

要把 A2 变成 `VERIFIED`，需要其中一条：产品露出应用内退出控件（例如设置页「退出知返」，并放开对应的
ACL 权限），或改在 Windows cua 通道点窗口自身的关闭按钮（§5.1 已验过点应用自己的「关闭」后进程干净退出）。
两条都动产品或换通道，不在验证脚本里能补的范围。

## Gotchas

- 不能用 URL 直接跳 `/threads/<id>` 冒充恢复；必须从继续卡片或列表点进去。
- 侧栏「开始新学习」去的是首页（`/`），不是线程列表；找列表要「全部记录」或「导入或新建」。
- 重启后立刻读侧栏可能还在加载；等目标元素出现，不要用固定 sleep。
- 到期卡入口 `/review/due/<cardId>` 打开的是复查页，不是线程页：判断「回到原线程」要核对该卡目标仍是
  同一个 `objectiveVersionId`、`study_threads` 仍只有一条，再在线程的证据账本里看到原 Attempt。
- 再答一次要越过 `REVIEW_WINDOW`（3 分钟）才会记评分，否则只写 Attempt、`review_count` 不动。
  这段等待按第一条 Attempt 的 `created_at` 计算，不改库、不注入时钟。
