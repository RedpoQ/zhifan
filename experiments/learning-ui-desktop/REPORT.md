# Learning UI 桌面真实路径验收（IU-07b #1179）

> 证据等级：**Linux WebKitGTK 真实桌面实测（L1/L2 边界内）**；L3 真实模型 `NOT RUN`，L4 真人 `NOT RUN`；Windows WebView2 整块 `NOT RUN — 需 Windows 宿主`（矩阵见 [WINDOWS_WEBVIEW2_MATRIX.md](WINDOWS_WEBVIEW2_MATRIX.md)）。
> 候选基线：`ff5464e212c1da6e2f3a506a5cc902ed8766318c`（tree `4c349d24853407460504c6d67d9ac0f70ff85d07`，分支 `feat/1179-learning-ui-desktop-path`）。
> 本报告只记录真实窗口、真实宿主与真实 worker 的运行；源码测试与浏览器组件测试**不**作为桌面验收证据。证据目录为 [`docs/evidence/learning-ui-desktop/`](../../docs/evidence/learning-ui-desktop/)。

## 结论先行

- 在本机 Linux（Arch Omarchy + Hyprland Wayland + GTK 4.24.2 + WebKitGTK 2.54.3）上，用 `-tags e2e` 构建的 MyGo 宿主以 **release 形态**启动真实窗口（`kind=page`，`mygo://localhost/`，真实二进制）并拉起真实 Python worker（`backend/.venv/bin/python -u -m app.ipc_worker`，经 NDJSON IPC）；**没有启动 uvicorn，也没有在 8010 / 5173 / 3199 上监听**。`mygo-automation` 的 `windows` / `eval` / `screenshot` 可用。
- 本轮证据来自一次全新的隔离运行（`run_id=20261223-0119-review`）：首轮宿主 PID `3220392`（worker PID `3220456`）经真实刷新后停止，随后以同一隔离数据根但**新宿主进程** PID `3220880`（新 worker PID `3220943`）重开；两次启动均使用最小白名单环境（`ZHIFAN_LLM_ENABLED=0`，未继承 `ZHIFAN_*` / Provider 环境变量，`TMPDIR` 位于舞台内）。命令级日志分别落在 [`commands-first-run.txt`](../../docs/evidence/learning-ui-desktop/commands-first-run.txt)、[`commands-restart-run.txt`](../../docs/evidence/learning-ui-desktop/commands-restart-run.txt)，动作日志在 [`actions-first-run.jsonl`](../../docs/evidence/learning-ui-desktop/actions-first-run.jsonl)、[`actions-restart-run.jsonl`](../../docs/evidence/learning-ui-desktop/actions-restart-run.jsonl)。
- 隔离的无模型数据根里，**没有任何可创建 Learning UI artifact 的产品写入路径**：
  - 唯一产品 artifact 写入者是模型工具 `artifact.create`（`backend/app/services/agent/tools/artifacts.py`）与模型讲解生成 `interactive_explainer_service`（`backend/app/services/interactive_explainer_service.py`）。无模型时 `POST /api/artifacts/explainers` 在真实桌面返回 `503 MODEL_NOT_CONFIGURED`，且只读 SQLite 证实 `artifacts = 0`。
  - 受控电路模板 `controlled_circuit_template.build_controlled_circuit_document` 没有产品写入路径，且不产出 `stateSnapshotTemplate`（`explainer_document` 校验会要求它），无法持久化/通过既有读取路径呈现。
- 因此 #1179 的七条 Learning UI 路径中：**第 1、2、3、4、5、7 条 `NOT RUN`**；**第 6 条仅在通用 Activity / Observation 所有者路径上 `RUN`**，其 OpenUI 题卡提交→Observation 子路径仍 `NOT RUN`（原因同第 1 条）。
- 桌面壳、真实 worker、页面级 `Desktop.IpcSend`、资料导入、笔记/线程、刷新与重开后的数据恢复、通用 Activity / Observation 写入与只读 SQLite 回查均真实跑通；这些是**验收环境与可达路径的证据**，不冒充 Learning UI 七条通过。
- 刷新轮与重启轮各自独立取证：刷新后首页截图 [`02-after-reload.png`](../../docs/evidence/learning-ui-desktop/02-after-reload.png)（`mygo://localhost/`）与重启后重新打开已导入资料的独立截图 [`04-after-restart.png`](../../docs/evidence/learning-ui-desktop/04-after-restart.png)（`/analysis/{documentId}`）是不同的 blob；两次只读数据库快照均显式查询并记录 `notes`，字段集一致，`captured_at` 不同（见 §2 与 §5 哈希表）。

## 1. 运行环境、隔离与启动

- 候选身份：`ff5464e212c1da6e2f3a506a5cc902ed8766318c`，tree `4c349d24853407460504c6d67d9ac0f70ff85d07`（本轮运行前 `git status --porcelain` 为空）。
- 系统：Arch Omarchy Linux，Wayland `wayland-1` / `DISPLAY=:0`，Go 1.27.3（linux/amd64），WebKitGTK 2.54.3，GTK 4.24.2。
- 构建产物：`frontend` 经 `bash scripts/frontend-node.sh npm run build` 产出 `frontend/dist`；宿主用 `go build -tags e2e` 构建为 Linux 二进制；`mygo-automation` 从同一 MyGo pin 构建。
- 启动方式（release 形态，最小白名单环境，首轮与重启轮相同环境，仅 socket/session 不同）：

  ```bash
  # 工作树根目录；R 为本次隔离运行目录（.logs 下，不入库）
  env -i PATH=/usr/local/bin:/usr/bin:/bin \
    HOME="$R/stage/home" \
    XDG_CACHE_HOME="$R/stage/cache" \
    XDG_DATA_HOME="$R/stage/data-home" \
    XDG_CONFIG_HOME="$R/stage/config" \
    TMPDIR="$R/stage/tmp" \
    DISPLAY=:0 WAYLAND_DISPLAY=wayland-1 XDG_RUNTIME_DIR=/run/user/1000 \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/1000/bus" \
    ZHIFAN_IPC_DATA_DIR="$R/stage/data" \
    ZHIFAN_HOST_MODE=release \
    ZHIFAN_DESKTOP_DIST="$PWD/frontend/dist" \
    ZHIFAN_BACKEND_DIR="$PWD/backend" \
    ZHIFAN_PYTHON="$PWD/backend/.venv/bin/python" \
    ZHIFAN_LLM_ENABLED=0 \
    MYGO_AUTOMATION="$R/app.sock" \
    MYGO_AUTOMATION_SESSION=iu07b-20261223-0119-review-a \
    "$R/zhifan-desktop" > "$R/host-first-run.log.txt" 2>&1 &
  ```

  重启轮使用同一命令行，仅改为 `MYGO_AUTOMATION="$R/app2.sock"`、`MYGO_AUTOMATION_SESSION=iu07b-20261223-0119-review-b` 并输出到 `host-restart-run.log.txt`。启动、attach、每次 `mygo-automation` 调用、停止与只读快照都写入 [`commands-first-run.txt`](../../docs/evidence/learning-ui-desktop/commands-first-run.txt) / [`commands-restart-run.txt`](../../docs/evidence/learning-ui-desktop/commands-restart-run.txt)，完整 stdin/stdout/stderr 写入对应的 `actions-*.jsonl`。
- 实测窗口：`w1 [page] "今日学习台 · 知返" url=mygo://localhost/`（重启后同一窗口形态）；页面存在 `workspace-shell` 与 `today-quick-start`，CSP meta 为生产策略；宿主日志显示 `serving .../frontend/dist at mygo://localhost/` 与 `diag frontend.settled ok=true requests=...`。
- 实测进程与端口：宿主子进程为 `backend/.venv/bin/python -u -m app.ipc_worker`；`ss -ltnp` 在 8010 / 5173 / 3199 上无监听。`GetBackendStatus` 输出里的 `port:8010` / `port_in_use:true` 是合同字段（`desktop/internal/host/backend_status.go` 明确 `port_in_use = healthy`），不代表有 TCP 监听；真实监听以 `ss` 为准。`pids.json` 记录首轮/重启轮宿主与 worker PID，停止后 `remaining_pids=[]`。
- 探针方式：全部经 `mygo-automation eval` 在真实页面里调用 `window.mygo.call("Desktop.IpcSend", id, request)`，或读窗口几何/截图；持久化事实同时用只读 SQLite（`mode=ro`）与重启后回读核对。证据见 [`run-facts.json`](../../docs/evidence/learning-ui-desktop/run-facts.json)、[`01-page-facts.txt`](../../docs/evidence/learning-ui-desktop/01-page-facts.txt)、[`windows.txt`](../../docs/evidence/learning-ui-desktop/windows.txt)、[`windows-restart.txt`](../../docs/evidence/learning-ui-desktop/windows-restart.txt)、[`02-backend-status.txt`](../../docs/evidence/learning-ui-desktop/02-backend-status.txt)、[`01-workspace.png`](../../docs/evidence/learning-ui-desktop/01-workspace.png)、[`pids.json`](../../docs/evidence/learning-ui-desktop/pids.json)。

## 2. 真实桌面探针（做了什么、看到了什么）

以下命令均在真实窗口的页面里通过 `mygo-automation eval` 执行；每次动作与返回均可在 `actions-*.jsonl` 与 `commands-*.txt` 中逐条核对。

| 动作 | 命令 / IPC 请求 | 实测结果 | 证据 |
| --- | --- | --- | --- |
| 读窗口与页面 | `mygo-automation windows` / `eval` | `w1 [page] "今日学习台 · 知返" url=mygo://localhost/`；`window.mygo.call` 为 function；`workspace-shell`、`today-quick-start` 存在 | [windows.txt](../../docs/evidence/learning-ui-desktop/windows.txt)、[01-page-facts.txt](../../docs/evidence/learning-ui-desktop/01-page-facts.txt)、[01-workspace.png](../../docs/evidence/learning-ui-desktop/01-workspace.png) |
| 读后端状态 | `Desktop.GetBackendStatus` | `running=true, healthy=true, has_child=true, controlled_by_desktop=true, status=running` | [02-backend-status.txt](../../docs/evidence/learning-ui-desktop/02-backend-status.txt) |
| 导入 Markdown 资料 | `Desktop.IpcSend` `POST /api/documents/upload`（multipart） | `200`；`documentId=doc_ae22b6601cc9496f946da9becd72dd1c`，`status=ready`，`pageCount=1`，`chunkCount=1` | [03-upload-document.result.json](../../docs/evidence/learning-ui-desktop/03-upload-document.result.json)、[04-documents-list.result.json](../../docs/evidence/learning-ui-desktop/04-documents-list.result.json) |
| 组织学习单元 | `POST /api/documents/{id}/generate-learning-units` → `GET /teaching-outline` | `200`；1 个 unit（`Active recall`），outline 1 段已组织 | [05-generate-units.result.json](../../docs/evidence/learning-ui-desktop/05-generate-units.result.json)、[06-outline.result.json](../../docs/evidence/learning-ui-desktop/06-outline.result.json) |
| 建学习线程 | `POST /api/study-threads` | `201`；`thread-92e4af3341284246a56c0ef0c5d7f2fc`，并建出 note | [07-create-thread.result.json](../../docs/evidence/learning-ui-desktop/07-create-thread.result.json)、[09-thread-bundle.result.json](../../docs/evidence/learning-ui-desktop/09-thread-bundle.result.json) |
| 尝试生成讲解 / 进入 artifact 读取路径 | `POST /api/artifacts/explainers`（thread 与 unit 各一次） | 两次均 `503 MODEL_NOT_CONFIGURED`（`reason=no_profile`），未写 artifact | [08-explainer-generate-thread.result.json](../../docs/evidence/learning-ui-desktop/08-explainer-generate-thread.result.json)、[16c-explainer-generate-unit.result.json](../../docs/evidence/learning-ui-desktop/16c-explainer-generate-unit.result.json) |
| 读取/提交不存在的 artifact | `GET /api/artifacts/art_000...`、`POST /api/artifacts/art_000.../submissions` | 均 `404 RESOURCE_NOT_FOUND`「交互内容不存在。」 | [10-artifact-get-missing.result.json](../../docs/evidence/learning-ui-desktop/10-artifact-get-missing.result.json)、[11-artifact-submit-missing.result.json](../../docs/evidence/learning-ui-desktop/11-artifact-submit-missing.result.json) |
| 真实页面打开线程工作台 | 页面导航 `/threads/thread-92e4...` + DOM 取证 | `explainer-failure`（`role=alert`、`data-failure-kind=model`）；`model-guidance` 1 个（`data-model-reason=no_profile`）；`explainer-model-blocked-local`；`workbench-view-model` `role=tab` / `aria-selected=true` / `title="1. 讲解（Ctrl+1） · 失败"`；`workbench-view-body` `data-view=model` | [03-thread-page-facts.txt](../../docs/evidence/learning-ui-desktop/03-thread-page-facts.txt)、[03-thread-page.png](../../docs/evidence/learning-ui-desktop/03-thread-page.png) |
| 通用 Activity 提交 | `POST /api/activities` | `200`；`activity-613129a6108e451dbbe11842b3d64ac4`（`activityKind=practice`，`status=active`） | [12-start-activity.result.json](../../docs/evidence/learning-ui-desktop/12-start-activity.result.json) |
| 写 Observation | `POST /api/activities/{id}/observations` | `200`；`status=applied`，`observation-5d086855b34e44589693f8c39ebfeaeb`（`sourceType=app_observed`，`method=iu07b.desktop_probe`） | [13-record-observation.result.json](../../docs/evidence/learning-ui-desktop/13-record-observation.result.json) |
| 读 Observation 并完成 Activity | `GET /api/activities/{id}/observations` → `GET /api/activities/{id}` → `POST /complete` | 读回 1 条 observation（正文、`details`、`dedupeKey` 与写入一致）；Activity `status=completed` | [14-read-observations.result.json](../../docs/evidence/learning-ui-desktop/14-read-observations.result.json)、[15-get-activity.result.json](../../docs/evidence/learning-ui-desktop/15-get-activity.result.json)、[16-complete-activity.result.json](../../docs/evidence/learning-ui-desktop/16-complete-activity.result.json) |
| 页面刷新恢复 | 先回到首页 `/`，再 `location.reload()`；`capturedAt=2026-12-22T17:14:04.900Z` | 页面仍渲染 `workspace-shell`，首页显示「最近在学 · IU-07b review desktop acceptance probe」与「继续『IU-07b review desktop acceptance probe』」；`GET /api/documents` 仍 1 条；`GET /observations` 仍 1 条；Activity 仍 completed | [17-reload.txt](../../docs/evidence/learning-ui-desktop/17-reload.txt)、[18-after-reload.txt](../../docs/evidence/learning-ui-desktop/18-after-reload.txt)、[19-documents-after-reload.result.json](../../docs/evidence/learning-ui-desktop/19-documents-after-reload.result.json)、[20-observations-after-reload.result.json](../../docs/evidence/learning-ui-desktop/20-observations-after-reload.result.json)、[20b-activity-after-reload.result.json](../../docs/evidence/learning-ui-desktop/20b-activity-after-reload.result.json)、[02-after-reload.png](../../docs/evidence/learning-ui-desktop/02-after-reload.png) |
| 宿主关闭重开恢复 | 停止首轮宿主（PID `3220392`）与 worker（PID `3220456`），以新进程 PID `3220880` / worker `3220943` 重开同一隔离数据根；`page-after-restart.txt` 独立 `capturedAt=2026-12-22T17:14:10.026306+00:00`，包含 home `17:14:07.364Z`、thread `17:14:08.841Z`、read/analysis `17:14:09.961Z` | 新窗口重新加载；`Desktop.GetBackendStatus` `running+healthy`；首页显示最近在学线程；重开线程页后 `explainer-failure`/`model-guidance` 在 `no_profile` 下再次出现；重开资料页（重定向到 `/analysis/{docId}`）显示已持久化资料与 1 个学习单元；`GET /api/documents`、`GET /observations`、`GET /activities/{id}` 仍为 1 条；再次 `POST /api/artifacts/explainers` 仍 `503 MODEL_NOT_CONFIGURED`、`GET .../explainers` 仍 `404` | [commands-restart-run.txt](../../docs/evidence/learning-ui-desktop/commands-restart-run.txt)、[actions-restart-run.jsonl](../../docs/evidence/learning-ui-desktop/actions-restart-run.jsonl)、[pids.json](../../docs/evidence/learning-ui-desktop/pids.json)、[windows-restart.txt](../../docs/evidence/learning-ui-desktop/windows-restart.txt)、[28-restart-home-facts.txt](../../docs/evidence/learning-ui-desktop/28-restart-home-facts.txt)、[29-restart-backend-status.txt](../../docs/evidence/learning-ui-desktop/29-restart-backend-status.txt)、[31-restart-thread-facts.txt](../../docs/evidence/learning-ui-desktop/31-restart-thread-facts.txt)、[page-after-restart.txt](../../docs/evidence/learning-ui-desktop/page-after-restart.txt)、[04-after-restart.png](../../docs/evidence/learning-ui-desktop/04-after-restart.png)、[24-documents-after-restart.result.json](../../docs/evidence/learning-ui-desktop/24-documents-after-restart.result.json)、[25-observations-after-restart.result.json](../../docs/evidence/learning-ui-desktop/25-observations-after-restart.result.json)、[26-activity-after-restart.result.json](../../docs/evidence/learning-ui-desktop/26-activity-after-restart.result.json)、[27-explainer-generate-thread-after-restart.result.json](../../docs/evidence/learning-ui-desktop/27-explainer-generate-thread-after-restart.result.json)、[27b-artifacts-explainers-get-after-restart.result.json](../../docs/evidence/learning-ui-desktop/27b-artifacts-explainers-get-after-restart.result.json) |
| 只读数据库核对 | 以 `mode=ro` 打开隔离数据根 `index/zhifan.sqlite3`；刷新轮 `captured_at=2026-12-22T17:14:04.977816+00:00`，重启轮 `captured_at=2026-12-22T17:14:10.028482+00:00` | 两次快照 `tables_queried` 相同且都显式查询 `notes`：`documents=1, pages=1, chunks=1, learning_units=1, study_threads=1, notes=1, note_revisions=1, artifacts=0, learning_activities=1, learning_observations=1, activity_resources=1, provider_calls=0, agent_runs=0`；两份都包含 `notes` 行、Activity/Observation 行与 `activity_resources` 行 | [db-readonly-after-reload.json](../../docs/evidence/learning-ui-desktop/db-readonly-after-reload.json)、[db-readonly-after-restart.json](../../docs/evidence/learning-ui-desktop/db-readonly-after-restart.json) |

开发态辅助（**不作为本票桌面验收结论**）：`bash scripts/verify-linux.sh --desktop` 退出码 0，Node 判据 144 pass / 0 fail，Playwright primary 85/0/0、restart 35/0/0，`PASS: Linux MyGo history readback (WebKitGTK, dev HTTP)`；日志摘录 [`verify-linux-desktop-excerpt.txt`](../../docs/evidence/learning-ui-desktop/verify-linux-desktop-excerpt.txt)。它只覆盖开发 HTTP 档，不能替代上表的 release 桌面探针。

## 3. 七条验收逐条结论

统一前置事实：隔离工作区无模型（`MODEL_NOT_CONFIGURED`），只读 SQLite 的 `artifacts` 表始终为 0；产品源码中 `artifact_service.create_artifact` 只有两个调用方：`agent/tools/artifacts.py`（模型工具 `artifact.create`）与 `interactive_explainer_service.py`（模型讲解生成）。

| # | 验收项 | 本轮档位 | 做了什么 / 看到了什么 / 证据 | 走不到的原因与所需前置能力 |
| --- | --- | --- | --- | --- |
| 1 | OpenUI 参数交互 | `NOT RUN` | 真窗口可驱动；真实桌面尝试 `POST /api/artifacts/explainers`（thread 与 unit）得 `503 MODEL_NOT_CONFIGURED`，`GET/POST /api/artifacts/...` 得 `404 RESOURCE_NOT_FOUND`，页面线程工作台 `03-thread-page-facts.txt` 显示 `explainer-failure`（`data-failure-kind=model`）与 `model-guidance`（`data-model-reason=no_profile`），数据库 `artifacts=0`（见 §2 与 [03-thread-page-facts.txt](../../docs/evidence/learning-ui-desktop/03-thread-page-facts.txt)、[03-thread-page.png](../../docs/evidence/learning-ui-desktop/03-thread-page.png)）。 | 无模型隔离工作区**没有 OpenUI artifact 的产品写入路径**：`artifact.create` 只由模型触发，讲解生成也需模型；此外产品宿主 `frontend/src/components/layout/openui-host.ts` 未注入 `resolveContract`，即使已有 artifact，Learning UI 契约条件规则也不会进入 `OpenUIView`。所需前置：确定性 artifact 写入/重放入口或授权模型运行。 |
| 2 | 受控 HTML 电路 sandbox | `NOT RUN` | 没有可打开的 `interactive_html` 讲解 artifact；真桌面 `POST /api/artifacts/explainers` 503、读取 404，只读快照 `artifacts=0`（[db-readonly-after-reload.json](../../docs/evidence/learning-ui-desktop/db-readonly-after-reload.json)）。 | `controlled_circuit_template.build_controlled_circuit_document` 当前**没有产品调用点/生成入口**（架构合同登记为无产品调用点），且产物不含 `stateSnapshotTemplate`，`explainer_document` 校验会拒绝直接持久化。所需前置：受控电路模板的产品写入路径 + 补齐 `stateSnapshotTemplate` 的持久化合同（#1177 已登记）。 |
| 3 | 非法电路安全降级 | `NOT RUN` | 同上；桌面里连合法/非法电路 artifact 都没有进入路径（`artifacts=0`），无法在真实窗口观察降级卡、原因码或文字替代。 | 同第 2 条：受控电路模板没有产品写入/读取可达入口，非法状态降级卡也无从在真实 artifact 上挂载。 |
| 4 | renderer fallback | `NOT RUN` | `ExplainerView` 的真实调用点存在（`selectArtifactRenderer` 在 `ExplainerView.tsx`），但真实桌面在无模型工作区拿不到 `explainer` artifact；线程页 `03-thread-page-facts.txt` 停在 `explainer-failure` / `workbench-view-body data-view=model`，未进入 `ExplainerView` 的 renderer 链。 | 缺 artifact 写入路径（同第 1 条）；且 #1175 登记的选择结果未写入 artifact 文档，后端侧选择只有测试驱动。所需前置：真实 artifact 生成入口，之后才能在真实窗口观察 `data-renderer*`、降级链与文字回退。 |
| 5 | 刷新和重开恢复 | `NOT RUN`（Learning UI 交互状态恢复） | 已做真实桌面刷新与宿主关闭重开：首轮宿主 PID `3220392` 与重启轮宿主 PID `3220880` 为不同进程；刷新后首页 `18-after-reload.txt`（`capturedAt=17:14:04.900Z`）和重启后 `page-after-restart.txt`（独立 `capturedAt=17:14:10.026306+00:00`，含 home/thread/read 三次独立采集）均显示最近在学线程与持久化资料；`workspace-shell` 恢复、资料 1 条、Activity/Observation 1 条、线程「最近在学」重新出现；两份只读快照都记录 `notes=1` 且 `captured_at` 不同（见 §2 与 [18-after-reload.txt](../../docs/evidence/learning-ui-desktop/18-after-reload.txt)、[page-after-restart.txt](../../docs/evidence/learning-ui-desktop/page-after-restart.txt)、[02-after-reload.png](../../docs/evidence/learning-ui-desktop/02-after-reload.png)、[04-after-restart.png](../../docs/evidence/learning-ui-desktop/04-after-restart.png)、[db-readonly-after-reload.json](../../docs/evidence/learning-ui-desktop/db-readonly-after-reload.json)、[db-readonly-after-restart.json](../../docs/evidence/learning-ui-desktop/db-readonly-after-restart.json)）。 | 上述是**桌面壳/持久数据**恢复，不冒充 Learning UI 交互状态恢复：没有 OpenUI/电路 artifact 就无 `serializeState`/`restoreState` 可验证，也无 fixed revision mismatch 恢复可验证。Learning UI 交互状态恢复所需前置同第 1 条。 |
| 6 | Activity 提交与 Observation 读取 | `RUN`（通用 owner 路径）；OpenUI 题卡提交→Observation `NOT RUN` | 通过真实桌面页面 `Desktop.IpcSend` 调 `POST /api/activities` → `POST /api/activities/{id}/observations` → `GET /api/activities/{id}/observations` → `POST .../complete`；得到 applied 的 observation（`observation-5d086855b34e44589693f8c39ebfeaeb`），读回一致，刷新与宿主重开后仍可读；只读 SQLite `learning_activities=1`、`learning_observations=1`、`activity_resources=1`，详见 §2 与 [12-start-activity.result.json](../../docs/evidence/learning-ui-desktop/12-start-activity.result.json)、[13-record-observation.result.json](../../docs/evidence/learning-ui-desktop/13-record-observation.result.json)、[14-read-observations.result.json](../../docs/evidence/learning-ui-desktop/14-read-observations.result.json)、[20-observations-after-reload.result.json](../../docs/evidence/learning-ui-desktop/20-observations-after-reload.result.json)、[25-observations-after-restart.result.json](../../docs/evidence/learning-ui-desktop/25-observations-after-restart.result.json)、[db-readonly-after-reload.json](../../docs/evidence/learning-ui-desktop/db-readonly-after-reload.json)、[db-readonly-after-restart.json](../../docs/evidence/learning-ui-desktop/db-readonly-after-restart.json)。 | 通用 Activity/Observation 所有者路径已实测；但 Learning UI 的 **OpenUI 题卡提交 → observation**（`submit_artifact_answer`）仍走不到，因为无 artifact（`POST /api/artifacts/.../submissions` 404）。所需前置同第 1 条。 |
| 7 | artifact revision mismatch | `NOT RUN` | 真桌面没有 artifact，无法创建修订/提交旧修订；`POST /api/artifacts/explainers` 503、`GET /api/artifacts/.../revisions` 路径需已有 artifact，只读数据库 `artifacts=0`。 | 缺 artifact 写入路径（同第 1 条）；无已有 artifact 则修订编辑/恢复与过期 revision 拒绝在真实桌面不可达。所需前置：先有可控 artifact 及其修订。 |

## 4. 本轮确认的产品缺口（本票不修，另开票）

1. **无模型工作区没有 Learning UI artifact 写入路径**：`artifact_service.create_artifact` 仅被 `artifact_service` 之外的 `agent/tools/artifacts.py`（模型工具）与 `interactive_explainer_service.py`（需模型）调用。结果：隔离无模型桌面无法生成 OpenUI 或 `interactive_html` artifact（真实桌面实测 503 + `artifacts=0`）。
2. **受控电路模板无产品调用点且产物缺 `stateSnapshotTemplate`**：`controlled_circuit_template.build_controlled_circuit_document` 只被测试使用；`explainer_document` 的 `stateSnapshotTemplate` 校验（#1177）会拒绝直接持久化。结果：第 2、3 条在真实桌面不可达。
3. **OpenUI 产品宿主未注入 Learning UI 契约**：`openui-host.ts` 与 `ThreadOpenUICard.tsx` 未向 `createOpenUIAdapter` 传 `resolveContract`；`openui-adapter.ts` 在缺省时把契约置空，条件显示/禁用不会在真实卡片上生效。
4. **renderer 选择结果未进 artifact 文档**（#1175 登记）：前端 `renderer-fallback.ts` 是 `learning_ui_renderer*.py` 的真实消费者，真实桌面验证 renderer fallback 需要先有 artifact 且选择可被读取核对。
5. **Windows 固定 VM 旅程未覆盖 Learning UI 七条**：现有 `acceptance` / `business` 只覆盖无模型阅读、笔记、复习、教练两轮、图解预览、取消、worker 恢复等；本票的七条需 Windows 宿主单独执行（见矩阵）。

## 5. 复现入口与证据清单

- 真实桌面驱动只使用 `mygo-automation`（`open` / `windows` / `eval` / `screenshot`）与只读 SQLite；不使用 WebDriver、`msedgedriver`、UIA，也不在 Linux 上调用 `pwsh.exe`/`wslpath`。
- 关键 IPC 探针示例（在真实页面中执行）：

  ```js
  const r = await window.mygo.call("Desktop.IpcSend", "iu07b-explainer", {
    method: "POST", path: "/api/artifacts/explainers",
    json: { studyThreadId: "thread-92e4af3341284246a56c0ef0c5d7f2fc", forceInteractive: true },
  });
  return JSON.stringify(r);
  ```

- 完整原始运行日志（含驱动脚本 `run_acceptance.py`）留在工作树 `.logs/`（git 忽略）；可复核的原始证据已复制到 [`docs/evidence/learning-ui-desktop/`](../../docs/evidence/learning-ui-desktop/)：
  - 身份与环境：[run-facts.json](../../docs/evidence/learning-ui-desktop/run-facts.json)、[pids.json](../../docs/evidence/learning-ui-desktop/pids.json)、[01-page-facts.txt](../../docs/evidence/learning-ui-desktop/01-page-facts.txt)、[windows.txt](../../docs/evidence/learning-ui-desktop/windows.txt)、[windows-restart.txt](../../docs/evidence/learning-ui-desktop/windows-restart.txt)
  - 命令级日志与动作日志：[commands-first-run.txt](../../docs/evidence/learning-ui-desktop/commands-first-run.txt)、[actions-first-run.jsonl](../../docs/evidence/learning-ui-desktop/actions-first-run.jsonl)、[commands-restart-run.txt](../../docs/evidence/learning-ui-desktop/commands-restart-run.txt)、[actions-restart-run.jsonl](../../docs/evidence/learning-ui-desktop/actions-restart-run.jsonl)、[host-first-run.log.txt](../../docs/evidence/learning-ui-desktop/host-first-run.log.txt)、[host-restart-run.log.txt](../../docs/evidence/learning-ui-desktop/host-restart-run.log.txt)
  - 桌面路径与拦截： [03-upload-document.result.json](../../docs/evidence/learning-ui-desktop/03-upload-document.result.json)、[08-explainer-generate-thread.result.json](../../docs/evidence/learning-ui-desktop/08-explainer-generate-thread.result.json)、[09-thread-bundle.result.json](../../docs/evidence/learning-ui-desktop/09-thread-bundle.result.json)、[10-artifact-get-missing.result.json](../../docs/evidence/learning-ui-desktop/10-artifact-get-missing.result.json)、[11-artifact-submit-missing.result.json](../../docs/evidence/learning-ui-desktop/11-artifact-submit-missing.result.json)、[12-start-activity.result.json](../../docs/evidence/learning-ui-desktop/12-start-activity.result.json)、[13-record-observation.result.json](../../docs/evidence/learning-ui-desktop/13-record-observation.result.json)、[14-read-observations.result.json](../../docs/evidence/learning-ui-desktop/14-read-observations.result.json)、[16-complete-activity.result.json](../../docs/evidence/learning-ui-desktop/16-complete-activity.result.json)、[03-thread-page-facts.txt](../../docs/evidence/learning-ui-desktop/03-thread-page-facts.txt)、[03-thread-page.png](../../docs/evidence/learning-ui-desktop/03-thread-page.png)
  - 刷新/重开与数据库：[17-reload.txt](../../docs/evidence/learning-ui-desktop/17-reload.txt)、[18-after-reload.txt](../../docs/evidence/learning-ui-desktop/18-after-reload.txt)、[19-documents-after-reload.result.json](../../docs/evidence/learning-ui-desktop/19-documents-after-reload.result.json)、[20-observations-after-reload.result.json](../../docs/evidence/learning-ui-desktop/20-observations-after-reload.result.json)、[20b-activity-after-reload.result.json](../../docs/evidence/learning-ui-desktop/20b-activity-after-reload.result.json)、[28-restart-home-facts.txt](../../docs/evidence/learning-ui-desktop/28-restart-home-facts.txt)、[29-restart-backend-status.txt](../../docs/evidence/learning-ui-desktop/29-restart-backend-status.txt)、[31-restart-thread-facts.txt](../../docs/evidence/learning-ui-desktop/31-restart-thread-facts.txt)、[33-restart-read-facts.txt](../../docs/evidence/learning-ui-desktop/33-restart-read-facts.txt)、[page-after-restart.txt](../../docs/evidence/learning-ui-desktop/page-after-restart.txt)、[24-documents-after-restart.result.json](../../docs/evidence/learning-ui-desktop/24-documents-after-restart.result.json)、[25-observations-after-restart.result.json](../../docs/evidence/learning-ui-desktop/25-observations-after-restart.result.json)、[26-activity-after-restart.result.json](../../docs/evidence/learning-ui-desktop/26-activity-after-restart.result.json)、[27-explainer-generate-thread-after-restart.result.json](../../docs/evidence/learning-ui-desktop/27-explainer-generate-thread-after-restart.result.json)、[27b-artifacts-explainers-get-after-restart.result.json](../../docs/evidence/learning-ui-desktop/27b-artifacts-explainers-get-after-restart.result.json)、[db-readonly-after-reload.json](../../docs/evidence/learning-ui-desktop/db-readonly-after-reload.json)、[db-readonly-after-restart.json](../../docs/evidence/learning-ui-desktop/db-readonly-after-restart.json)
  - 截图（四张图分别对应不同页面/轮次，blob 互不相同）：[01-workspace.png](../../docs/evidence/learning-ui-desktop/01-workspace.png)、[02-after-reload.png](../../docs/evidence/learning-ui-desktop/02-after-reload.png)、[03-thread-page.png](../../docs/evidence/learning-ui-desktop/03-thread-page.png)、[04-after-restart.png](../../docs/evidence/learning-ui-desktop/04-after-restart.png)
  - 开发态辅助（非本票桌面验收结论）：[verify-linux-desktop-excerpt.txt](../../docs/evidence/learning-ui-desktop/verify-linux-desktop-excerpt.txt)

### 5.1 关键证据哈希（字节 sha256 与 Git blob，用于核对刷新/重启不是同一 blob）

| 证据 | 文档 | 字节 sha256 | Git blob |
| --- | --- | --- | --- |
| 刷新后首页截图 | [02-after-reload.png](../../docs/evidence/learning-ui-desktop/02-after-reload.png) | `23036ac9feac87f490666f0def3c6b45c7813be6da5ba18f76db547efd2a048b` | `30c52f5509b6abbdbb2fe81de6cac31f06fa8c4f` |
| 刷新前线程页截图 | [03-thread-page.png](../../docs/evidence/learning-ui-desktop/03-thread-page.png) | `6831e400d20742e5a1bd080b5a1260bdf2af7f6377ed7e00a4d8b27f6cba98d4` | `d58f39d5c99c287763d37e9a54404c216b995431` |
| 重启后资料分析页截图 | [04-after-restart.png](../../docs/evidence/learning-ui-desktop/04-after-restart.png) | `ca8f1fc21b924d8d255138a68f1c02b9a0281b0a893701ed36fe58c8a693e8b3` | `7bb86919c264839c52ea4c71397f70501560215c` |
| 刷新后页面文本 | [18-after-reload.txt](../../docs/evidence/learning-ui-desktop/18-after-reload.txt) | `f5dac57023cb808eb564a8bac693b7c49a455af0f7be43b1419749ee2dab824b` | `bdbd08df42d717b54635a85e9dfe2f02dfaa11c6` |
| 重启后页面文本（home+thread+read） | [page-after-restart.txt](../../docs/evidence/learning-ui-desktop/page-after-restart.txt) | `4224ad9179caa52d00523cb6aebbbe036d36798513094e699955fd4ccd946353` | `aa220c0278edafc52ca26f7bd0e53159d092f2e2` |
| 刷新后只读数据库快照 | [db-readonly-after-reload.json](../../docs/evidence/learning-ui-desktop/db-readonly-after-reload.json) | `4e435a25242507c1bdf2f8b32560fd52f26a57f6da03a3da2ae4bf96361ca165` | `972bbacbe37bc9ffdfd7bab02a48dde31f3854e0` |
| 重启后只读数据库快照 | [db-readonly-after-restart.json](../../docs/evidence/learning-ui-desktop/db-readonly-after-restart.json) | `44e603a1bd760148911fe2b85ddf0871f4e203129c95c5199c9083e3fc234671` | `f78bd10a069216ca03f53fc534f292f50a6d7c07` |

刷新与重启的截图、页面文本、数据库快照都是分别采集的不同文件（不同 blob），且 `pids.json` 记录两次宿主/worker PID 不同、`captured_at`/`capturedAt` 不同；关闭两次宿主后均 `remaining_pids=[]`，本轮未残留进程或保留端口监听。

## 6. 未执行与边界

- Windows WebView2 本机无法执行：全部七条 `NOT RUN — 需 Windows 宿主`，见 [WINDOWS_WEBVIEW2_MATRIX.md](WINDOWS_WEBVIEW2_MATRIX.md)。
- L3 真实模型评测（#1178）与 L4 真人验收（#1180）不在本票：`NOT RUN`，未调用任何 Provider，`provider_calls=0`。
- 本报告不构成任何 Learning UI 路径的 `PASS`：第 1–5、7 条 `NOT RUN`，第 6 条仅通用 owner 路径 `RUN`（并明示题卡提交子路径 `NOT RUN`）。
