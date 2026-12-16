# MyGo 桌面宿主迁移：当前状态

分支 `migration/mygo`，基线 `origin/main`。本文只记**已经发生的事实**与其证据位置；
目标与契约见 `docs/MYGO_MIGRATION_PLAN.md`、`docs/MYGO_HOST_CONTRACT.md`。
证据分级：`L1` 确定性单测 / `L2` 受控接线 / `L3` 真实模型 / `W` Windows 真机 / `P` 发布产物。

## 一句话

Tauri/Rust 宿主已在 `migration/mygo` 内被 Go（MyGo）宿主替换并删除；
Windows 真机上一轮完整验证 **27/27 通过、`host_exit 0`**；业务验收路径仍在补齐，`main` 未合并。

## 里程碑

| 里程碑 | 状态 | 事实锚点 |
| --- | --- | --- |
| M0 契约 | 完成 | `docs/MYGO_HOST_CONTRACT.md`；Issue #634 |
| M1 最小宿主 | 完成 | `desktop/`（Go module，12 条绑定），PR #642 → `91c57458` |
| M2 IPC | 完成 | `desktop/internal/{ipc,worker}`，49 例；PR #646 → `221aa1cd` |
| M3 生命周期/进程树 | 完成 | `desktop/internal/proctree`（Job Object / 进程组），`desktop/backend.go`；PR #649 → `97453ae6` |
| M4 桌面与安全 | 完成 | `desktop/internal/{diag,preview,host}`；PR #645 → `96d6250f` |
| M5 开发回路 | 完成 | `mygo dev` / `mygo generate` 零差异 / 自动化隔离到 `e2e`；PR #650 → `1f55a38e` |
| M6 构建与交付 | 部分 | NSIS 安装包已出并真机装机；CI Go 轨道已接（`desktop` job）；剩余见下 |
| M7 业务验收 | 进行中 | 驱动已换成 `mygo-automation`（PR #657）；11 条路径已证 3 条，其余在 #660 |
| M8 长期收益对照 | 未开始 | 有意后置：切换未完成时对照数字不可信 |
| M9 切换门禁 | 部分 | Tauri 退役完成（PR #654）；剩全量 CI、独立审查、再合 `main` |

## 真机证据（Windows，release 构建）

`bash desktop/scripts/verify-windows.sh all` → **45 条检查全通过，exit 0**（11 条验收路径并入后从 27 条增至 45 条）。
每轮自带隔离：临时舞台、带时间戳的 session、独立 socket 与 `ZHIFAN_IPC_DATA_DIR`、
后端私有副本；证据落在 `.logs/verify-desktop/<run-id>/evidence/`（`checks.json`、
`facts.json`、`actions.jsonl`、截图、`api-*.json`、`app-diagnostics.log`）。

| 组 | 条数 | 覆盖 |
| --- | --- | --- |
| acceptance | 18 | 11 条产品路径：导入资料、自由学习、关闭重启续学、教练连续对话、出题判定点评、图解工件、笔记、复习跨天（时钟代理）、取消模型任务、后端异常恢复、无模型已有能力；每条给判据与实测值，需模型处标 `L3 = NOT RUN` |
| shell | 11 | 窗口 `kind=page`/`url=mygo://localhost/`、真实几何 1200×800、resize 到 1024×700@110,80 并持久化、重启恢复、失焦只衰减壳层（0.78/1）、诊断日志写入/读取/清除 |
| business | 10 | `StartBackend` → `running+healthy`、`IpcSend` 读库、Markdown 导入 1 doc 1 chunk、自由学习线程、`provider_calls=0`、重启后实体不变、**页面自己经绑定到达后端** |
| release | 2 | 无 `e2e` tag 的二进制不开 socket，驱动以原因失败 |
| parallel | 4 | 两实例 socket/数据/session 隔离且都响应 |

安装包（`P`，head `5a908c1f`）：`go tool mygo build` 出 `知返.exe` 15.3MB 与 NSIS `zhifan-setup-0.2.0-alpha.1-amd64.exe` 6.4MB；
静默安装到 `%LOCALAPPDATA%\Programs\知返`、启动标题与尺寸正确、关闭退出码 0、卸载退出码 0、无残留 python。

**安装包只装壳，不装后端**：安装版自己的诊断日志写着 `backend.autostart.begin` →
`backend.autostart.finished ok=false`，装完的目录里只有 exe 与卸载器。这与 Tauri 时代一致
（`tauri.conf.json` 的 `bundle.resources` 为空），完整分发件是便携包，它才带 Python 与 DSH 运行时。
便携包（完整分发件）已在 `main@ba835a57` + 标签 `v0.2-alpha.1` 上打包并真机运行通过：

| 项 | 实测 |
| --- | --- |
| 产物 | `zhifan-v0.2-alpha.1-windows-x64-portable.zip` 400,203,763 B，SHA256 `4F5F32AF…D011F` |
| 内容 | `backend/`（含 `.portable-python\python.exe`）、`runtime\dsh\node_modules\@deepseek-ai\dsh\lib\bin.js`、`dist/`、`data/`、`VERSION.json`、`zhifan-desktop.exe` |
| 启动 | `backend.autostart.finished ok=true` —— 解释器来自包内 `.portable-python`（`worker.findPython` 的 P3 顺序在真实产物上生效） |
| 页面 | `frontend.workspace_visible` → `frontend.settled ok=true requests=7` —— 页面经绑定发出 7 个请求并完成首屏 |
| 关闭 | `window.close_requested` → `app.exit_requested` → `process.exit`，`exit 0`，事后 `python 0 / zhifan-desktop 0` |

### 写入路径（便携包阶段，e2e 构建驱动）

发布件本身不带自动化插件，所以这一条用**同一棵树的 `-tags e2e` 宿主可执行文件**放进便携包舞台后驱动，其余（`backend/`、`.portable-python`、`dist/`、`runtime/dsh`）都是包内原件：

| 步骤 | 实测 |
| --- | --- |
| `Desktop.StartBackend` | 答「后端已在运行」——发布版自启动已经拉起了 worker |
| `POST /api/notes`（经 `Desktop.IpcSend`） | `200`、`status=applied`、`note-36ddcee1871d4a2483d437f58f13ebd1`、`revision=1` |
| `GET /api/notes` | 同一 id，标题与正文一致，`total=1` |
| 落盘 | `data/index/zhifan.sqlite3`（含 `-wal`/`-shm`），84 张表，`notes` / `note_revisions` / `note_search_fts` 均有对应行 |
| 重启后 | 新进程、同一数据根，`GET /api/notes` 仍返回同一 id |
| 收尾 | 结束后 `python 0` / 宿主 0，无残留 |

两处必须说清的口径：

- 这两轮 e2e 是以**结束进程**收尾的（`mygo-automation` 的 `close` 只解除会话，关窗要 `CloseMainWindow`）；**优雅退出链**由发布件那一轮证明（`window.close_requested → app.exit_requested → process.exit`，`exit 0`）。
- `data/` 里的 `documents/`、`index/` 是后端自建；空库首次写入时才建表，`GET` 不建库。

注意：worker 是 stdio 传输（`backend/app/ipc_worker.py` 只做传输，不起 HTTP 服务），所以**进程不监听任何端口**；
`BackendStatus.port=8010` 是契约 D1 的固定兼容键，不是可探测的监听端口。用 `http://127.0.0.1:8010/health` 探测会失败，这是预期行为。

## 真机跑出来、随后修掉的缺陷

这些是「窗口打开 + 单测绿」看不见、只有真机全链路才会暴露的问题，都留了提交：

| 现象 | 根因 | 提交 |
| --- | --- | --- |
| 安装版启动即退出（码 2） | 未设 `ZHIFAN_HOST_MODE` 时按 dev 启动，去找 Vite | `6e2d1d34` |
| 状态回包序列化失败 | worker stderr 非 UTF-8 | `5f502fd7` |
| 设置页诊断日志为空 | 写入目录比读取目录多一层 | `3271d28b` |
| 日志落到 `zhifan-desktop\` 而非 `知返\` | `App.Path` 在 `SetName` 之前解析 | `0f0a7e8a` |
| 页面报「无法连接本地后端服务」 | 「是否在桌面壳内」做成模块常量，壳内首屏恒 false → 走了浏览器 HTTP 传输 | `a9c2e9d7` |
| 桌面窗口从未挂载启动门 | 路由表用 `'__TAURI__' in window` 判定 | `9b8a256a` |
| 便携包找不到解释器 | `Resolve` 不认 `.portable-python` | `cccfc028` |
| 关闭链无诊断事件 | 四条事件定义了但从未接线 | `cccfc028` |

## 独立审查（luna 6，新上下文，只读）

结论 `FAIL`：1 个阻断项 + 2 个应修项，已全部修复并补测试（`5a908c1f`）。

| 发现 | 修法 |
| --- | --- |
| 关闭窗口时若 worker 正在启动，`Stop` 看到 `session == nil` 直接返回，POSIX 上没有 Job Object 收尸，spawned worker 会活下来 | `Stop` 先 `cancelStartInFlight()`：取消启动、等它收敛；迟到 session 由 `stopLateStart` 停掉。`TestStopAbortsAnInFlightStart` |
| `getTransport()` 把第一次问到的「不在壳里」永久缓存，bridge 晚到后业务请求一直走 HTTP | 按 kind 各缓存一个包装器，每次调用重新判定。`switches to IPC once the shell appears` |
| 预览清理把「本次保留的那个」算在 8 个之外，重复打开旧内容会出现 9 个文件 | `keep` 计入预算（预算减一）。`TestRewritingAnEvictedArtifactKeepsTheDirectoryBounded` |

同轮还修了上一轮审查线索暴露的三处：并发 `Start` 单飞、迟到启动收敛、outbox 入队尊重截止时间。

## 未完成，且不得当成已完成

1. **11 条验收路径只证了 3 条**（导入资料、自由学习、关闭重启续学）。其余 8 条在 Issue #660，未合并即未发生。
2. **`L3` 全部 `NOT RUN`**：用户裁决不消耗真实模型额度。凡需要模型的路径，只能到 `L2`，验收表必须如此标注。
3. **React 面的元素级覆盖为 0**：`mygo-automation` 对 page 窗口只支持 `eval`，`snapshot` 不可用；旧 WebDriver 的 120 项页面级断言整段标 `NOT RUN`（`features/driver-mapping.md`）。
4. **NSIS 安装包仍然只装壳**：它的 `P` 证据在 `5a908c1f` 上重做（装/启动/关闭/卸载 exit 0），但装完的目录里没有后端与 DSH；完整分发件是便携包（上一节已通过）。这沿用 Tauri 时代的分发形态（`bundle.resources` 为空）。
5. **`.portable-python` 只有单元测试**：`worker.findPython` 顺序被 2 个测试钉住，但便携包端到端未跑。
6. **M8 对照未做**：Tauri 已删除，事后只能与历史数据比，结论要标清来源。
7. **Linux 桌面运行时（历史记录 `BLOCKED`，现状已变化）**：迁移当时本机无 GTK 4.14 / WebKitGTK 6.0，记录为 `BLOCKED`，用户裁决 v1 只做 Windows 发布。当前 Omarchy 已装 GTK4 4.24.2 / `webkitgtk-6.0` 2.54.3，`go tool mygo doctor` 通过，本机原生 `go tool mygo dev` 开发窗口与 `mygo-automation` 可用（`docs/DEVELOPMENT_ENVIRONMENT.md`、`desktop/README.md`）；Windows 发布与既有 Windows 验收记录不变。

## 门禁与回退

- 门禁：`bash scripts/verify.sh`（池 `desktop` 走 `go vet` + `go test` + Windows 交叉编译）、
  `backend/tests/test_architecture_gate_frontend.py`（G9：全仓禁止 `@tauri-apps/*`）、
  `python3 scripts/check_docs_links.py`、`scripts/pr-preflight.sh`。
- 退役可按笔回退：`3c9c1a99`（前端依赖）→ `1a511384`（删 `frontend/src-tauri`）→
  `b5c538cf`（脚本 Rust 轨道）→ `e1c36402`（CI job）→ `b3cc8fc4`（G9）→ `a32eda49`（文档）。
  `b5c538cf` 与 `e1c36402` 必须一起回退。
- `main` 未合并；领先笔数以 `git rev-list --count origin/main..origin/migration/mygo` 为准（合并前核对，不在文档里写死）。
- 回退单元：`3c9c1a99`、`1a511384`、`a32eda49` 可各自单独回退；`b5c538cf` + `e1c36402` 是一个单元（脚本轨道与 CI job 必须同时改），`b3cc8fc4`（G9）依赖它们已生效。

## 怎么自己验一遍

```bash
# 1. 机器门禁（无窗口）
cd backend && ./.venv/bin/python -m pytest -q -n auto
cd ../desktop && go vet ./... && go test ./...

# 2. 真机（Windows，release 构建，27 条检查）
bash desktop/scripts/verify-windows.sh all

# 3. 安装包
cd desktop && go tool mygo build -platform windows/amd64 -skip-build-command
```
