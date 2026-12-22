# Windows WebView2 验收矩阵（IU-07b #1179）

> 状态：**NOT RUN — 需 Windows 宿主**。
> 执行环境：纯 Linux Omarchy 主机没有 `pwsh.exe` / WebView2 / Windows 桌面会话；本票**没有**在 Linux 上调用 PowerShell 或用浏览器/dev 窗口冒充 WebView2，也没有伪造任何 Windows 运行结果。
> 候选绑定：本文件随交付提交；在 Windows 实际执行时，结果必须绑定当时的候选 SHA、runId、WebView2 版本与隔离数据根。

## 执行前置条件（Windows 宿主）

1. Windows 10/11 交互式桌面会话（不是服务会话）；真实 Edge WebView2 运行时。
2. 仓库候选（含本票提交）在 Windows 可达的检出；Go 工具链与 Node 24+（构建前端）；带 backend 依赖的 Windows Python（`ZHIFAN_WIN_PYTHON` 或 `C:\zf\app\python\python.exe`）。
3. 隔离舞台：独立 `%TEMP%\zdv-<run-id>\pkg`、独立 `%APPDATA%` / `%LOCALAPPDATA%`、独立 `WEBVIEW2_USER_DATA_FOLDER`、独立 `ZHIFAN_IPC_DATA_DIR`（不写仓库 `data/`），清除继承的 `*KEY*`/`*TOKEN*`/`*SECRET*`/`ZHIFAN_*` 环境变量。
4. 无 Provider（`ZHIFAN_LLM_ENABLED=0`）时 `provider_calls` 必须为 0；不得把网络模型调用或组件测试当成验收证据。
5. **关键产品前置缺口**：当前无模型产品路径不产出 Learning UI artifact（`artifact.create` 仅模型工具、受控电路模板无产品写入路径且缺 `stateSnapshotTemplate`、`openui-host.ts` 未注入 `resolveContract`）。若执行时这些能力仍未补齐，第 1–5、7 条在这些矩阵步骤下应如实记为 `NOT RUN` / 阻塞，并记录对应 503 或 `artifacts=0`，不得放宽断言。补齐确定性 artifact 写入路径或经授权配置 Provider 后，再按下面七条执行。

## 七条路径矩阵（全部 `NOT RUN — 需 Windows 宿主`）

| # | 验收项 | Windows 宿主执行步骤（同既有 `mygo-automation` 页面级路径） | 期望可观察断言 / 证据 | 本轮档位 |
| --- | --- | --- | --- | --- |
| 1 | OpenUI 参数交互 | 以 e2e 宿主 + 真实 WebView2 启动隔离舞台；打开含 `slider` / `bindSliderId` / 条件规则的 OpenUI artifact；在页面经 DOM 原生 setter + `input` 事件拖动滑杆、点示例、触发条件显示/禁用。 | `window.mygo.call` 往返成功；`data-testid=openui-view` 出现；滑杆读数、绑定组件状态更新；条件规则隐藏/禁用与契约一致；截图 + `eval` 结果 + 只读 SQLite 无多余写入；`provider_calls=0`。 | `NOT RUN — 需 Windows 宿主` |
| 2 | 受控 HTML 电路 sandbox | 在真实成品里经产品写入路径得到 `interactive_html` 电路讲解 artifact（当前缺写入路径，先记录阻塞）；打开真实讲解视图，检查 `iframe` 的 `sandbox` 只有 `allow-scripts`（无 `allow-same-origin`），滑杆切换预解帧不求解、读数来自帧数据。 | `screenshot` 显示电路模板与读数；`eval` 读 `iframe[sandbox]` 属性、`srcdoc` 含冻结 CSP 与 `explainer-data`；非合法状态不显示读数；无跨源/导航能力。 | `NOT RUN — 需 Windows 宿主` |
| 3 | 非法电路安全降级 | 用非法/未知电路载荷产物（或先经产品写入路径生成降级文档）；在真实窗口打开，核对降级说明、原因码与文字替代、无读数卡。 | 页面无交互 iframe/无读数；可见降级原因（如 `OPEN_CIRCUIT`）与修复步骤；只读库无虚构学习事实；截图 + `eval` 文本 + 拒绝码。 | `NOT RUN — 需 Windows 宿主` |
| 4 | renderer fallback | 准备可降级 artifact（或注入宿主可读的既有受控内容），在真实窗口打开 `ExplainerView`，核对 `data-renderer` / `data-renderer-chain` / `data-renderer-reason` 与回退块。 | DOM `data-renderer*` 值与选择链一致；降级后仍可读关键内容；无整页崩溃；截图 + `eval` + 回放 NDJSON。 | `NOT RUN — 需 Windows 宿主` |
| 5 | 刷新和重开恢复 | 在真实 WebView2 页面打开 Learning UI 并做本地交互/提交；刷新页面一次，再关闭宿主（`CloseMainWindow`）重开同一隔离数据根；读页面状态与只读 SQLite。 | 刷新后交互状态按 artifact revision 恢复或明确失效提示；重开后 artifact、提交状态、Activity/Observation 仍在；`window-state.json`、`checks.json`、截图与数据库行一致。 | `NOT RUN — 需 Windows 宿主` |
| 6 | Activity 提交与 Observation 读取 | 通过真实页面/绑定走 OpenUI 题卡提交（`POST /api/artifacts/{id}/submissions`）或通用 Activity/Observation 路径；提交后读回 observation，核对库表。 | 提交状态与 observation 落库一致；二次重复提交幂等/冲突码符合契约；只读 SQLite `learning_observations` 行与 API 一致；`provider_calls=0`。 | `NOT RUN — 需 Windows 宿主` |
| 7 | artifact revision mismatch | 创建 artifact 并提交 v1；编辑得到 v2；用旧 revision 提交过期答案；打开旧修订只读回看。 | 过期提交返回 `409` 冲突码且不写第二条；v1/v2 均只读可回查；界面显示修订失效/只读提示；只读库行数与修订一致。 | `NOT RUN — 需 Windows 宿主` |

## Windows 专属注意事项

- **宿主/桥接**：桌面链路是 `React → window.mygo.call → Go 绑定（Desktop.*）→ NDJSON → Python worker → FastAPI`，不启动 uvicorn、不绑业务端口；不得用普通浏览器或 Linux dev 窗口结果替代真实 WebView2。
- **窗口与自动化**：知返窗口为 `kind=page`，`snapshot`/`input` 在 page 窗口为 `unsupported`；一切断言用 `mygo-automation eval` 的 DOM 脚本 + 绑定响应 + 只读 SQLite。`Open`/`windows` 读 `mygo://localhost/` 与几何；截图作动作后证据，不替代断言。
- **WebView2 特性**：确认 `window.mygo` 注入时机（页面加载早期可能尚未注入，路由与传输需运行时求值）；确认真实 WebView2 的 CSP meta 与 `sandbox="allow-scripts"` iframe 行为（无 `allow-same-origin`、无外部导航/弹窗）；记录 WebView2 版本。
- **隔离**：每次启动新 `WEBVIEW2_USER_DATA_FOLDER` 与 `%TEMP%\zdv-<run-id>\pkg`（目录名不以 `zhifan-` 开头，避免空库守卫误判）；`APPDATA`/`LOCALAPPDATA`/`XDG_CACHE_HOME`/`MYGO_AUTOMATION` 均隔离；独立 `ZHIFAN_IPC_DATA_DIR`；仓库 `data/` 前后指纹相同。
- **进程与清理**：关闭走 `CloseMainWindow`（或等价窗口关闭），6 秒后强杀只杀本轮 PID；核对无残留 `msedgewebview2.exe` 与 `python.exe` worker；结果按 `PASS` / `FAIL` / `BLOCKED` / `NOT RUN` 如实分列。
- **现有固定 VM 旅程与补充入口**：`bash scripts/verify-windows-vm.sh --doctor` 与 `--journey smoke|business|acceptance` 可复查既有 Windows 未打包宿主能力，但这些固定旅程**不包含**本矩阵的 Learning UI 七条；不要用既有 18 项 `acceptance` 结果冒充本矩阵通过。
