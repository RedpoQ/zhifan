# F-D07 桌面壳自身：窗口状态、诊断日志、设置页服务状态

只有桌面才有的行为：窗口尺寸记忆、磁盘诊断日志、后端进程状态与退出码在设置页的呈现、窗口失焦对比度衰减（`#335`）。
MyGo 宿主下这些仍由 Go 外壳提供（`desktop/main.go`、`desktop/service_stubs_desktop.go`），页面侧多了对应的绑定。

## Sub-features

- `F-D07-window-state`（`VERIFIED`）：调整窗口大小后写盘 `<舞台>\appdata\知返\window-state.json`，重启后按保存的几何恢复窗口。
- `F-D07-diagnostics`（`VERIFIED`）：应用把自己写下的诊断日志落到
  `<舞台>\appdata\知返\logs\desktop\zhifan-desktop.log`，正文含固定事件码（`process.start`）。
- `F-D07-service-panel`（`VERIFIED`）：设置 → 运行与诊断 → 本地服务状态与日志；页面经
  `Desktop.GetDiagnosticLogInfo` 读到的目录与磁盘同一处、文件数非零（#660 复核 `VERIFIED`）。
- `F-D07-clear-logs`（`VERIFIED`）：`Desktop.ClearDiagnosticLogs` 删掉磁盘文件并报 0 个残留（#660 复核 `VERIFIED`）。
- `F-D07-preview`（`VERIFIED`）：`Desktop.OpenGeneratedHtmlPreview` 写内容寻址的缓存文件、注入 shell 的 CSP、
  空/超限/外来文档按名拒绝（#660，`acceptance-preview-*`）。
- `F-D07-cancel`（`VERIFIED`）：未结束的 `ipcSend` 被 `ipcCancel` 撤回后，页面收到 `IPC_CANCELLED`（#660，
  `acceptance-cancel-*`）。
- `F-D07-backend-lifecycle`（`IMPLEMENTED`）：worker 退出后页面收到 `BACKEND_EXITED`；`StartBackend` 在
  `m.session.Done()` 后清槽并重新拉起（`desktop/backend.go`），回归判据是 `acceptance-backend-start-after-exit`
  与 `acceptance-backend-restart-healthy`（历史缺陷见 [`docs/DESKTOP_VERIFICATION.md`](../../../../docs/DESKTOP_VERIFICATION.md) §14）。
- `F-D07-focus-attenuation`（`VERIFIED`）：窗口失焦（`data-window-focused="false"`）只把壳层（侧栏 / 顶栏 `opacity=0.78`）衰减，正文区保持 `opacity=1`，恢复聚焦还原。
- `F-D07-tray`：系统托盘 —— **不适用**（已核实 `desktop/main.go` 未创建托盘图标与菜单：没有 `NewTray`）。

## How to get to it (user POV)

- 窗口：改大小 → 关掉 → 重开。
- 设置：侧栏「设置」（`Ctrl+,`）→「运行与诊断」区块 →「查看技术详情与诊断日志」。
- 失焦：切到其他窗口触发 `blur` / `focus`。

## Driving it（MyGo 宿主 / mygo-automation）

运行目录 `20261209-123533-29576`，候选 `6e2d1d34`，旅程 `shell`（11 项检查）：

```bash
bash desktop/scripts/verify-windows.sh shell
```

| 检查 | 断言 | 实测 |
| --- | --- | --- |
| `window-kind-is-page` | `windows --json` → `kind=page`、`url=mygo://localhost/`、`title` 非空 | `page` / `mygo://localhost/` |
| `window-geometry-real` | `bounds` 是真实几何，不是最小化哨兵 | `1200×800` |
| `window-resized` | Win32 `SetWindowPos(1024,700 @ 110,80)` 后 `bounds` 一致 | `1024×700 @ 110,80` |
| `window-state-persisted` | `<舞台>\appdata\知返\window-state.json` 写入同一尺寸 | 文件正文含 `1024×700` |
| `window-restored-after-restart` | `Stop-Host` → `Start-Host` 后 `bounds` 仍是保存值 | `1024×700` |
| `blur-attenuates-chrome-only` | `eval` 派发 `blur` → `data-window-focused=false`、侧栏/顶栏 `0.78`、正文 `1` | `sidebar=topbar=0.78, main=1` |
| `refocus-restores-full-opacity` | 派发 `focus` → 三区域 `1`、`data-window-focused=true` | 全部 `1` |
| `diagnostic-log-written-by-app` | 舞台内 `…\logs\desktop\zhifan-desktop.log` 存在且含 `process.start` | 文件存在，1 行事件码 |
| `diagnostic-log-binding-reads-it` | `Desktop.GetDiagnosticLogInfo` 的 `dir` 是舞台路径且 `files` 非空 | `VERIFIED`（#660 复核：读写已同源） |
| `diagnostic-log-clear-removes-it` | `Desktop.ClearDiagnosticLogs` 后磁盘文件消失 | `VERIFIED`（#660 复核：文件被删、报 0） |
| `repo-data-untouched` | 仓库 `data/` 指纹前后一致 | 一致 |

证据：`.logs/verify-desktop/20261209-123533-29576/evidence/` 的 `01-window-initial.png`、
`02-window-resized.png`、`03-window-restored.png`、`04-window-blurred.png`、`window-*.json`、
`window-state-before-restart.json`、`app-diagnostics.log`、`diagnostic-log-info.json`、
`diagnostic-log-after-clear.json`、`focus-metrics.json`、`checks.json`。

## #660 轮复核：诊断日志读写已同源

`diagnostic-log-binding-reads-it` 与 `diagnostic-log-clear-removes-it` 在本轮 `all` 运行里都 `VERIFIED`，
两条检查保留为回归判据。下文是 #652 轮发现时的测量，作为历史保留。

## 历史缺陷：诊断日志读写不同源（已修）

`desktop/main.go` 调 `diag.Init(filepath.Join(dir, "desktop"))`，把日志写进 `<APPDATA>\<应用名>\logs\desktop\`；
`desktop/service_stubs_desktop.go` 的 `GetDiagnosticLogInfo` 读的是 `<APPDATA>\<应用名>\logs\`（少一层），
所以设置页永远报 0 个文件，`ClearDiagnosticLogs` 也删不到东西。两处路径合成一处即可，判定用本页
`diagnostic-log-binding-reads-it` 与 `diagnostic-log-clear-removes-it` 两条检查——本轮已按这个判据转绿。

## #660 新增的三组检查

| 检查 | 判据 | 实测（`20261209-135930-34504`） |
| --- | --- | --- |
| `acceptance-preview-artifact` | 返回的 `fileName` 是受管名、且等于落盘字节 sha256 的前 32 位；`bytes` 与文件长度一致；缓存目录只有一个受管文件 | `zhifan-explainer-d0e44467….html`、443 B、摘与文件摘要一致 |
| `acceptance-preview-untrusted` | `<head>` 后第一个子节点是 shell 注入的 CSP meta；正文无 `<script`、无 `http(s)://` | 三条都为真 |
| `acceptance-preview-bounds` | 空 / 超 4 MiB / 外来文档分别得到三个 `EXPLAINER_HTML_*` 码且不写文件；保留上限 8 | 三个码齐、计数不变、预置 8 个 + 1 写仍 8 |
| `acceptance-cancel-inflight-code` | 未结束的 `ipcSend` 被 `ipcCancel` 撤回，rejection 前缀是 `IPC_CANCELLED`，不是 `IPC_INTERNAL`/`BACKEND_EXITED` | 第一次尝试（delay 0，1 ms）就命中 |
| `acceptance-cancel-no-residue` | 撤回之后业务调用仍 200，worker 仍在，`provider_calls=0` | 200 / 1 个 worker / 0 |
| `acceptance-backend-exit-observed` | 杀 worker → `status=stopped`、`has_child=false`、业务调用 `BACKEND_EXITED` | 三项都成立 |
| `acceptance-backend-start-after-exit` | `StartBackend` 自己就能把后端拉起来 | **红**：答「后端已在运行（pid …）」，25 s 后仍 `stopped`（§14） |
| `acceptance-backend-restart-healthy` | `StopBackend` → `StartBackend` 回到 `running+healthy`，新 pid，业务 200 | 成立（pid `29496→648`） |

上表是 #660 轮实测快照；`acceptance-backend-start-after-exit` 的缺陷随后已修（`desktop/backend.go`），最新全量记录见 `docs/DESKTOP_VERIFICATION.md` §16。

## Gotchas

- 窗口状态文件在 `%APPDATA%`（`appdata\知返\window-state.json`），不是数据根；数据根只有 `zhifan.sqlite3`（`<舞台>\pkg\data\index\` 下）。
- 舞台目录名不以 `zhifan-` 开头是必须的：后端空库守卫会扫描父目录里的 `zhifan-*` 兄弟，遇到旧数据就拒绝建库。
- 失焦断言读的是三个区域的实际 `opacity`，不是某个 class 名；`data-window-focused` 只是入口标记。
- 诊断日志是白名单事件，不含自由文本；不要用日志正文推断业务流程是否走通。
- `snapshot` 在 page 窗口 `unsupported`（官方原文见 [`../SKILL.md`](../SKILL.md) §1），所以窗口元素级断言只能靠 `eval`。
