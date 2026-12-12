# 旧 WebDriver 断言 → 新 `eval` / 绑定断言

`#652` 把桌面通道从 Tauri + WebKitWebDriver（Linux）/ `msedgedriver` + `cua-driver`（Windows）换成
MyGo 宿主 + `mygo-automation`。旧场景脚本已从仓库移除（详见 §4），本文件是逐条对照：旧句柄/选择器
在新通道里靠什么拿，拿不到的一律 `NOT RUN`，不降级成「页面打开了就算过」。

状态列只用 `features/*.md` 的固定词表：

- `VERIFIED`：新通道有对应检查，本轮真跑过并通过（候选 `6e2d1d34`，运行 `20261209-123533-29576`）。
- `NOT RUN`：没有等价物，或本轮没跑。缺等价物的原因写在「新断言」列。
- `BLOCKED`：等价物存在，但本轮被真实缺陷或环境挡住，证据在
  [`../../../../docs/DESKTOP_VERIFICATION.md`](../../../../docs/DESKTOP_VERIFICATION.md) §13。

## 1. 原语对照

| 旧（W3C WebDriver / `act.mjs`） | 新（`mygo-automation`） | 差别 |
| --- | --- | --- |
| `session.getUrl()`（`GET /session/{id}/url`） | `windows --json` 的 `url`，或 `eval` 取 `location.href` | 判断从 `tauri://localhost/` 变 `mygo://localhost/` |
| `waitForSelector(selector)` | 轮询 `eval '!!document.querySelector("<sel>")'` 直到 `true` | 驱动侧轮询，不是浏览器内建等待 |
| `session.click(selector)` | `eval '(document.querySelector("<sel>").click(), true)'` | React 合成事件照常触发；不是 OS 点击 |
| `session.findElements(selector)` | `eval 'document.querySelectorAll("<sel>").length'`；逐项属性用 `Array.from(...).map(e => e.getAttribute("…"))` | 没有元素句柄，只有一次性的表达式结果；要跨步复用就重查 |
| `session.getAttribute(el, name)` | `eval 'document.querySelector("<sel>").getAttribute("<name>")'` | 同上 |
| `textOf(el)` | `eval 'document.querySelector("<sel>").innerText.trim()'` | 同上 |
| `session.sendKeys(el, text)` + `clear` | `eval`：原生 `value` setter 写值，再派发 `input` / `change` | 无输入法、无 Tab 顺序、无焦点争夺 |
| `session.executeSync(script)` | `eval <script>`（`mygo-automation eval -` 从 stdin 读脚本） | 语义等价 |
| `apiGet(path)`（`__TAURI__.core.invoke('ipc_send')`） | `eval 'window.mygo.call("Desktop.IpcSend", "<id>", { method: "GET", path: "<path>" })'` | 绑定名 `ipc_send` → `IpcSend`，回答 `{ status, body }` |
| 写请求（旧：点控件或 `ipc_send`） | 点控件；需要精确载荷时同一绑定传 `json` / `form` | 载荷语义不变 |
| `session.getWindowRect()`（`GET /session/{id}/window/rect`） | `windows --json` 的 `bounds` / `contentBounds` | 不再有 Viewport 换算 |
| `POST /session/{id}/window/rect`（改尺寸） | Win32 `SetWindowPos`（用户拖窗口边缘的等价物） | 无 WebDriver 会话状态 |
| `restartApp()`（删会话 → 新会话） | `Stop-Host`（`CloseMainWindow`，6 s 后强杀）+ `Start-Host`（新 WebView2 profile、同一 data root、同一舞台） | 重启前后仍是同一个 `ZHIFAN_IPC_DATA_DIR` |
| 只读 SQLite（`sqlite3 file:…?mode=ro`） | 不变（Windows venv 的 `sqlite3`，URI 只读） | 无 |
| 文件输入：`input[type=file]` + W3C `sendKeys(path)` | `NOT RUN`：page 窗口没有原生文件对话框，`input` 对 page 窗口 `unsupported`；`DataTransfer` 构造 `File` 可以做到但没有旅程用到 | 导入改由绑定的 multipart 载荷完成 |
| `--record` 录像（定时帧 + mp4） | `NOT RUN`：只留关键动作后的 `NN-<name>.png` | 没有连续帧 |
| `explore.mjs` 交互 REPL | `NOT RUN`：随 WebDriver 通道退役，尚未在 `eval` 上重建 | 探索性通道本轮缺位 |

**永远不可用**：`snapshot`（元素树）、`press`、原生 `input`。官方原文：page 窗口「have no tree」、
「`snapshot` and input fail with `unsupported`」。所以下面凡是旧断言本质是「读 UIA 元素」的，都没有等价物。

## 2. `shell-journey`（13 项 → 11 项）

| 旧检查 | 旧句柄/选择器 | 新断言 | 状态 |
| --- | --- | --- | --- |
| `app-url-is-tauri` | `session.getUrl()` 以 `tauri://` 开头 | `windows --json` → `kind=page`、`url=mygo://localhost/`（`window-kind-is-page`） | `VERIFIED` |
| `window-state-updated-on-resize` | `POST /window/rect` + 读 `window-state.json` | `SetWindowPos(1024,700 @ 110,80)` → `windows` 读回 `bounds` 且 `appdata\知返\window-state.json` 同步（`window-resized`、`window-state-persisted`） | `VERIFIED` |
| `window-restored-from-persisted-state` | 重启后 `GET /window/rect` 与保存值比对 | `Stop-Host` + `Start-Host` → `windows` 的 `bounds` == 保存值（`window-restored-after-restart`） | `VERIFIED` |
| `window-state-after-restart-valid` | 读 `window-state.json` 的 `version` 与尺寸 | 并入 `window-restored-after-restart`：保存值 `1024x700`、重启后 `bounds` 一致 | `VERIFIED` |
| `diagnostic-log-exists-on-disk` | 舞台内 `<data>/logs/zhifan-desktop.log` | 舞台内 `APPDATA\知返\logs\desktop\zhifan-desktop.log` 存在（`diagnostic-log-written-by-app`） | `VERIFIED` |
| `diagnostic-log-has-real-events` | 读文件正文找事件码 | 并入 `diagnostic-log-written-by-app`：正文含 `process.start` | `VERIFIED` |
| `diagnostics-ui-shows-isolated-dir-and-files` | 设置页文本含目录与文件数 | `eval` 调 `Desktop.GetDiagnosticLogInfo`，断言 `dir` 是舞台路径且 `files` 非空（`diagnostic-log-binding-reads-it`） | `BLOCKED` |
| `diagnostic-log-files-deleted-from-disk` | 点「清除诊断日志」后查磁盘 | `eval` 调 `Desktop.ClearDiagnosticLogs` 后断言文件消失（`diagnostic-log-clear-removes-it`） | `BLOCKED` |
| `window-focused-initial-full-opacity` | `data-window-focused` + 三个区域的 `opacity` | 并入 `blur-attenuates-chrome-only` 的前置读（`focused=true`、三区域 `opacity=1`） | `VERIFIED` |
| `window-blur-attenuates-chrome-only` | 同上 | 发 `blur` → 侧栏/顶栏 `0.78`、正文 `1`（`blur-attenuates-chrome-only`） | `VERIFIED` |
| `window-refocus-restores-full-opacity` | 同上 | 发 `focus` → 三区域回到 `1`、`data-window-focused=true`（`refocus-restores-full-opacity`） | `VERIFIED` |
| `repo-data-untouched` | 仓库 `data/` 前后指纹 | 同名（`repo-data-untouched`） | `VERIFIED` |
| `no-provider-calls-in-run` | 读 `provider_calls` 计数 | `NOT RUN`：`shell` 不启动后端、不建库；同一运行里由 `business` 的 `provider-calls-zero` 覆盖 | `NOT RUN` |

## 3. `windows-surface`（12 项）

旧文件 `windows-surface.mjs`（已随本轮删除）是 cua/UIA 通道，证明的是「便携包在 WebView2 里跑起来」。新通道不读 UIA。

| 旧检查 | 旧句柄/选择器 | 新断言 | 状态 |
| --- | --- | --- | --- |
| `package: 便携包带自己的解释器` | 便携目录 `.portable-python` | `NOT RUN`：打包产物不在本 Skill 范围 | `NOT RUN` |
| `package: 主程序在位` | 便携目录主 exe | `NOT RUN`：同上；本轮跑的是 `desktop/build` 的交叉编译产物 | `NOT RUN` |
| `window: 有标题` | UIA `Name` | `windows --json` 的 `title`（`window-kind-is-page`） | `VERIFIED` |
| `window: 真实几何而非最小化哨兵` | UIA `BoundingRectangle` | `windows --json` 的 `bounds` = `1200x800`（`window-geometry-real`） | `VERIFIED` |
| `window: 结构完整读出` | UIA 树节点数 | `NOT RUN`：page 窗口没有元素树（`snapshot` `unsupported`） | `NOT RUN` |
| `render: 截图像素有真实内容` | 截图像素直方图 | `NOT RUN`：驱动留 `NN-*.png` 但不判像素 | `NOT RUN` |
| `render: 打包前端进了 WebView2` | UIA 里出现产品控件 | `eval` 读可见文本含「开始新学习」「我的学习」+ `url=mygo://localhost/`（`window-kind-is-page`） | `VERIFIED` |
| `render: 导航树来自 DOM` | UIA 里导航项 | `NOT RUN`：无 UIA；`eval` 的 DOM 读取不做导航树断言 | `NOT RUN` |
| `input: 中文落进输入框` | UIA `ValuePattern` | `NOT RUN`：page 窗口无原生 `input`；本轮没有 DOM 输入旅程 | `NOT RUN` |
| `input: 产品状态跟着变（开始学习解除禁用）` | UIA 读按钮 `IsEnabled` | `NOT RUN`：同上 | `NOT RUN` |
| `isolation: 仓库 data/ 未被这条通道改动` | 仓库 `data/` 指纹 | 同名（`repo-data-untouched`） | `VERIFIED` |
| `shutdown: 进程干净退出` | 关闭控件 + 进程表 | `Stop-Host` 记录 `closed by CloseMainWindow`（写 `actions.jsonl`，不是独立检查名） | `NOT RUN` |

## 4. 页面级业务旅程：没有移植，标 `NOT RUN`

`material-journey`（20 项）、`free-journey`（14 项）、`practice-journey`（22 项）、
`review-journey`（26 项）、`restart-continue-journey`（38 项）依赖「页面自己把请求送到后端」。
MyGo 窗口里这条传输**当前没接通**（`frontend/src/lib/transport.ts` 依据 `isDesktopMode`，
定义在 `frontend/src/lib/desktop-api.ts`，证据见
[`../../../../docs/DESKTOP_VERIFICATION.md`](../../../../docs/DESKTOP_VERIFICATION.md) §13.1），
页面显示「无法连接本地后端服务」，点击不产生请求。因此：

- 五条旧旅程的 120 项断言在本轮全部 `NOT RUN`，原断言名与所属场景保留在下面，供迁移时逐条补回。
- 其中 9 项由 `business` 旅程在**传输层**覆盖（不经页面，直接调页面用的同一个绑定）：
  `starts-empty`（`transport-get-documents`）、`upload-created-document` / `one-document-in-api` /
  `units-exist`（`import-markdown-through-shell`、`import-read-back-through-transport`）、
  `thread-created` / `thread-bound-to-unit`（`free-thread-created`）、
  `wrong-attempt-persisted`、`due-at-advanced`（`readback-both-entities`）、
  `restart-kept-thread` / `note-restored-after-restart`（`restart-keeps-documents-and-thread`）。
  传输层的 `VERIFIED` 不等于页面可用：`page-reaches-backend` 就是这条边界上的红项。
- 页面可见性与交互（`*-on-screen`、`*-is-idempotent`、`workspace-*`）没有传输层等价物。

**#660 之后的现状**：传输已经接通（本轮 `page-reaches-backend` `VERIFIED`），所以「页面打开就报错」不再是
理由；剩下的缺口是这些断言还没有人按 `eval` 重写。同时 `acceptance` 旅程按路径补了 8 条具名检查
（笔记建改读、跨天复习与重开后的今日队列、教练两轮经过、手动题面判定、图解工件、取消请求、
后端退出与恢复、无模型入口按名失败），逐条见
[`README.md`](./README.md) 与 [`../../../docs/DESKTOP_VERIFICATION.md`](../../../../docs/DESKTOP_VERIFICATION.md) §8.1。

| 场景 | 旧断言（逐条） | 新断言 | 状态 |
| --- | --- | --- | --- |
| material | `app-url-is-tauri` `starts-empty` `upload-created-document` `one-document-in-api` `import-does-not-teach` `units-exist` `organize-writes-units` `reading-creates-no-thread` `thread-bound-to-unit` `thread-title-on-screen` `start-study-is-idempotent` `second-start-creates-no-thread` `note-written-to-server` `no-model-call-without-provider` `restart-kept-thread` `continue-card-reopens-thread` `threads-list-reopens-thread` `note-restored-after-restart` `repo-data-untouched` `no-provider-calls-in-run` | 见上：9 项有传输层对应，其余无 | `NOT RUN` |
| free | `thread-has-no-source` `thread-has-no-objective-yet` `parallel-criteria-objective-sealed` `refusal-code` `refusal-explained-on-screen` `refusal-is-recorded-in-claim-profile` `no-model-and-no-material` `precise-objective-sealed` `objective-is-groundless` `ledger-holds-both-answers` `answers-are-persisted` `still-no-model-calls` `restart-resumes-last-sealed-version` `restart-keeps-the-ledger` | `thread-has-no-source` → `free-thread-created` 的 `source` 字段；`answers-are-persisted` → `readback-both-entities`；其余 `NOT RUN` | `NOT RUN` |
| practice | `app-url-is-tauri` `starts-empty` `upload-created-document` `units-exist` `pack-ungenerated-state-copy` `practice-pack-requires-provider` `pack-stays-ungenerated-after-failure` `pack-attempt-no-provider-call` `pack-attempt-writes-no-attempt` `pack-attempt-writes-no-learning-observation` `challenge-hint-visible-on-screen` `challenge-facts-rendered-on-screen` `challenge-feedback-refused-without-provider` `submission-records-hint-used-and-answer` `db-hint-persisted` `db-response-persisted-with-hint-used` `db-checkpoint-links-response` `note-contains-source-and-takeaway` `resumed-quiz-keeps-hint-status` `restored-note-keeps-source-provenance` `repo-data-untouched` `no-provider-calls-in-run` | 无等价物（练习面依赖页面交互与 Provider 拒绝路径） | `NOT RUN` |
| review | `app-url-is-tauri` `starts-with-no-review-tasks` `objective-sealed` `fsrs-card-created-via-wrong-answer` `thread-schedule-persisted` `db-schedule-matches-thread` `due-review-verdict-correct` `due-review-remaining-zero` `due-queue-cleared-after-review` `fsrs-card-advanced-after-review` `release-review-attempt-recorded` `workspace-session-active` `workspace-answer-bound-to-prompt` `workspace-answer-in-db` `workspace-answer-visible-after-save` `workspace-draft-cleared-after-save` `workspace-answer-visible-after-close` `workspace-session-completed-keeps-answer` `today-queue-stays-empty-after-restart` `thread-schedule-consistent-after-restart` `workspace-review-session-after-restart` `review-session-reloaded` `resumed-ui-shows-scheduled-date` `repo-data-untouched` `no-provider-calls-in-run` `legacy-review-tasks-untouched` | 无等价物（复习面没有传输层替身；只读 SQLite 可迁移，但页面驱动部分没有） | `NOT RUN` |
| restart-continue | `app-url-is-tauri` `starts-with-no-threads` `starts-with-no-fsrs-cards` `starts-with-no-review-tasks` `thread-created` `objective-sealed` `wrong-answer-judged-wrong` `wrong-answer-recorded-in-ledger` `wrong-answer-queues-the-card` `wrong-attempt-persisted` `today-desk-shows-queued-card` `reopened-app-is-tauri` `queued-card-survives-restart` `due-at-identical-across-close` `today-desk-shows-card-after-restart` `single-card-not-rebuilt` `card-identity-and-due-at-unchanged` `no-duplicate-thread-after-restart` `due-card-targets-the-original-objective` `due-card-keeps-its-due-at` `resumed-thread-keeps-objective-version` `original-answer-visible-after-reopen` `thread-id-unchanged-after-reopen` `second-answer-judged-correct` `review-count-increased` `due-at-advanced` `fsrs-history-has-both-ratings` `second-attempt-recorded-once` `queue-cleared-after-answer` `due-link-gone-after-answer` `still-one-thread-after-second-restart` `attempt-count-unchanged-after-second-restart` `due-at-stays-advanced-after-second-restart` `card-not-queued-again-after-restart` `both-attempts-visible-in-one-ledger` `repo-data-untouched` `no-provider-calls-in-run` `legacy-review-tasks-untouched` | `wrong-attempt-persisted` → `readback-both-entities`（传输层）；`no-duplicate-thread-after-restart` / `thread-id-unchanged-after-reopen` → `restart-keeps-documents-and-thread` 的线程 id 比对；其余 `NOT RUN` | `NOT RUN` |

## 5. 新通道独有的断言（旧通道没有）

| 新检查 | 为什么旧通道做不到 |
| --- | --- |
| `release-socket-absent`、`release-driver-refuses-with-reason` | 旧通道没有「无 `e2e` tag 就必须失败」的构建对比；Tauri 构建里 WebDriver 只要能连上就算过 |
| `parallel-two-sockets`、`parallel-data-isolated`、`parallel-sessions-isolated`、`parallel-both-responsive` | WebDriver 会话是全局的（一个端口一个会话池），两份应用并行时无法证明隔离 |
| `transport-get-documents`、`import-*-through-transport` | 旧断言只能经页面；新通道可以在页面之外直接验证页面用的同一个绑定 |
| `page-reaches-backend` | 旧通道把「页面 URL 是 tauri://」当成传输可用；新通道直接问页面自己有没有拿到数据 |
