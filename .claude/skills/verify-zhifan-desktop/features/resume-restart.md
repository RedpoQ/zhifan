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
- `F-D06-practice-draft`（#943）：重启/重开后恢复练习选项、简答草稿与已用提示事实 —— `NOT RUN`。
- `F-D06-due-continue`（#442）：从今日学习台点到期卡 → 同一 objective 版本、原线程未新建、原作答记录可读；
  再答一次后 `review_count` +1、`due_at` 前移，重开后仍只有一份记录。

## How to get to it (user POV)

- 写入一点内容（笔记/作答）→ 关闭应用 → 重新打开 → 首页「接着上次继续」。
- 或者用侧栏「导入或新建」进到学习线程列表，从列表里点回线程。
- 答错一道题 → 关闭应用 → 重新打开 → 首页「今日 3 分钟复习 / 今日到期卡」里点回那张卡。

## Driving it（MyGo 宿主 / mygo-automation）

状态：`PARTIAL`。

本轮 `VERIFIED` 的部分（`business` 旅程，传输层）：`Stop-Host`（`CloseMainWindow`）→ `Start-Host`
（新 WebView2 profile、同一 `ZHIFAN_IPC_DATA_DIR`）→ `Desktop.IpcSend` 读回资料与线程，`restart-keeps-documents-and-thread`
断言 document 数、线程 id 与标题都不变。`shell` 旅程另有 `window-restored-after-restart`：1024×700 的
几何在重启后原样回来。

`NOT RUN` 的部分：从首页「接着上次继续」卡片或 `/threads` 列表点回原线程、草稿与笔记正文恢复、
能力目标版本恢复、FSRS 到期卡的 `cardId`/`due_at` 跨重启保持。这些要页面自己点回原线程，
目前还没有人按 `eval` 重写。今天能证明的「重启后还在」是传输层与页面读出的事实
（资料/线程/复习队列），不是「从续学入口点回原线程」的事实。逐条对照见
[`driver-mapping.md`](./driver-mapping.md) §4。

本轮新增的跨重启证据（`acceptance` 旅程，`acceptance-review-due-after-restart`）：同一数据根、
新进程、页面重新加载后，昨日到期的复习项仍在 `today-check-list` 上并标着 `data-due-status=due`。

重启机制现在是：`Stop-Host` → `Start-Host`，同一舞台、同一数据根、每次启动新的 WebView2 profile
（旧 profile 会被上一轮的 WebView2 锁住，所以不复用）。

## #442 的历史运行（旧 WebDriver 通道，保留作记录）

下面这组数字来自已删除的 `restart-continue-journey`（38–40 项），**不是本轮结果**。其中 A2 的阻塞
（没有应用内退出控件、`window.close()` 被 ACL 拒）在新通道里不再是问题：`mygo-automation` 用 Win32
`CloseMainWindow` 关窗，等价于用户点标题栏的关闭按钮，`business` 与 `shell` 的重启都走这条路。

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
  （`desktop/service.go` 只绑定 `Desktop.SetWindowTitle`，没有 ACL 层）。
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
