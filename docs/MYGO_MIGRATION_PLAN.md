# MyGo 桌面宿主迁移方案

> 状态：ACTIVE（2026-12-08）。分支 `migration/mygo`，基点 `origin/main@1d3800f8` + `1d3800f8`（#632）。
> 本文件是迁移的**执行方案**（依赖、顺序、并行、验收、回滚）。
> 宿主职责的**裁定**与绑定契约在 `docs/MYGO_HOST_CONTRACT.md`（M0 产出；该文件合并后本节改为链接）。
> 业务通信合同仍是 [`DESKTOP_IPC_PROTOCOL.md`](DESKTOP_IPC_PROTOCOL.md)（FROZEN）：本迁移不新造第二套协议。

## 1. 授权与约束

已授权：替换 Tauri/Rust 桌面宿主为 MyGo/Go；允许在 `migration/mygo` 内删除 Tauri 实现；允许自主合并子分支至 `migration/mygo`。

不授权：Python 后端重写、React 重写、替换 DSH、重构学习业务、永久双宿主兼容层、新建调度/治理/成本框架、**合并至 main**。

保留不动：`backend/`（Python/FastAPI）、DSH 运行体系、SQLite 与领域服务、学习事实/证据/判定/FSRS 所有权、浏览器 HTTP 开发路径、`app.ipc_worker` 与 NDJSON 语义、既有真实业务测试与验收资产。

## 2. 目标拓扑

```text
React / TypeScript  ──绑定调用（类型化，AbortSignal 取消）──┐
                                                          │
                                     MyGo / Go Host  ◀─────┘
                                            │ stdin/stdout NDJSON
                                     Python IPC Worker（app.ipc_worker）
                                            │ ASGITransport（不绑端口）
                                     FastAPI / 领域服务 / DSH / SQLite
```

- 浏览器开发路径不变：`frontend` 走 HTTP。
- 正式桌面：受控 IPC，不暴露业务 HTTP 端口。
- Go 宿主不持有学习事实、不做领域决策、不形成第二套业务状态。

## 3. 目录与包划分（写入者互不重叠）

```text
desktop/
  go.mod                  # module zhifan/desktop；依赖 github.com/egoist/mygo（版本以 go.mod 为准）
  main.go                 # 装配：App 元信息、单实例、窗口、退出链（≤200 行）
  internal/host/          # 窗口创建、页面加载、quit 链、dev/release 判定
  internal/bindings/      # 12 个绑定方法（薄适配，只做协议适配与错误码映射）
  internal/worker/        # Python worker 监护：spawn、Job Object/进程组、代次、重启、后代回收
  internal/ipc/           # NDJSON 分帧、请求关联、取消/超时、唯一终态、32MiB 上限
  internal/diag/          # 诊断事件与有界日志文件（移植 diagnostics.rs 的语义，不移植其体积）
  internal/preview/       # 生成式 HTML 预览：内容寻址写盘 + 系统浏览器打开（移植 explainer_artifact.rs/explainer_html.rs）
  scripts/smoke-windows.ps1
  scripts/probe-worker.go # 可复跑的 IPC 探针（原型 worker-probe.go 的收敛版）
```

前端只新增/修改两处：

- `frontend/src/lib/desktop-client/`（MyGo 生成的 TS 客户端，**生成物**，不手改）
- `frontend/src/lib/desktop-api.ts`（**唯一** Tauri 接触面，改为调用生成客户端；导出名与类型保持不变）

## 4. 绑定契约

见 `MYGO_HOST_CONTRACT.md` §绑定契约表。硬约束：

| 约束 | 判据 |
| --- | --- |
| 12 个能力一个不少 | `grep -c "tauri::command" frontend/src-tauri/src/lib.rs` 与 Go 绑定数量一致 |
| TS 类型语义不变 | `desktop-api.ts` 导出的 interface 不被修改，只改实现 |
| 取消语义 | `ipc_cancel(id)` 后该 id 必须收敛到唯一终态（`499` 或 `IPC_CANCELLED`），不得双回 |
| 错误分类 | 协议错误（`IPC_*` 代码）与业务错误（HTTP status + body）不得混用同一字段 |
| 页面信任边界 | 只信任 `mygo://localhost`（Windows `http://mygo.localhost`）与 dev server origin；图解预览走 `PageOptions.Untrusted` |

## 5. 前端适配层与门禁

`desktop-api.ts` 的改动是三件事，不重写：

1. `isTauri` → 桌面能力检测（生成客户端存在即桌面模式）。
2. `invoke(cmd, args)` → 生成客户端的同名方法调用；`window.setTitle` → 绑定方法 `set_window_title`。
3. 其余导出（`getBackendStatus` 的浏览器回退、`MAX_GENERATED_HTML_BYTES` 等）保持不变。

门禁 `G9`（`backend/tests/test_architecture_gate_frontend.py`）当前把 `lib/desktop-api.ts` 作为唯一允许接触 `@tauri-apps/api` 的文件。迁移后改为：

- 禁止任何 `@tauri-apps/*` 引用（含运行时拼接）；
- 允许 `lib/desktop-api.ts` 引用 `./desktop-client`，其余文件不得直接引用生成客户端（保持单一传输边界）。

门禁改动与前端改动同一个 PR 交付，避免出现「门禁放行但无人守」的窗口。

## 6. 里程碑、依赖与并行

```text
M0 契约 ──┬─→ M1 骨架 ──→ M2 IPC ──→ M3 生命周期 ──┬─→ M7 业务验收 ──→ M9 门禁
          │                        │              │
          └─→ M4 桌面与安全 ───────┤              │
                                   └─→ M5 DX ─────┘
                     M6 构建/CI（依赖 M1；验收依赖 M3）
                     M8 收益对照（依赖 M3 + M6）
```

关键路径：**M1 → M2 → M3 → M7 → M9**（约 13h）。
可并行挂载：M4（1h）、M5（2h）、M6（2h）、M8（2h）。

并发纪律：同时最多 2 个写者；同一目录同一时刻只有一个写者（`internal/worker` 只归 M3，`internal/ipc` 只归 M2，`internal/host`+`internal/bindings` 归 M1 之后由 Root 或 M4 接手）。

## 7. 每个里程碑的实现要点与验收

证据分级沿用 `docs/DESKTOP_VERIFICATION.md`：**L1 确定性 / L2 受控接线 / L3 真实模型 / W Windows 真机 / P 发布产物**。

### M1 最小宿主（Issue #635）

要点：`mygo.config.ts` 用 `devUrl` + `devCommand: "npm run dev"` + `buildCommand: "npm run build"` + `frontendDist: "dist"`；窗口 `URL: "/"`，`StateKey: "main"`；`PageOptions.TrustedOrigins` 只放 dev origin。加载失败要有明确错误与退出码。

验收：`go vet`/`go build`（linux + windows）；Windows 真窗口加载真实工作台（W）；HMR 生效（W）；发布态无 5173 依赖（W）；12 绑定对照表（L1）。

### M2 IPC（Issue TBD）

要点：从 `frontend/src-tauri/src/lib.rs` 的 IPC 部分移植**语义**，不移植结构：单写者 goroutine 持有 worker stdin；每请求 `id` → 结果通道；`cancel` 与 `timeout` 只产生一次终态；worker 代次（generation）随重启递增，旧代次的迟到帧必须丢弃并计数；单帧 32MiB 上限；不可解析帧按协议错误处理，不猜边界。

验收：Go 单测覆盖 ready 握手、8 路并发乱序、取消先于响应、超时、迟到响应、代次隔离、超限帧、唯一终态（L1）；Windows + Linux 探针实跑同一组断言（L1/W）；业务路径 `GET /api/documents` 与 `POST` 写入经真实 Python worker（L2）。

### M3 生命周期（Issue TBD）

要点：Windows 用 `x/sys/windows` 的 Job Object（`CREATE_SUSPENDED` → 分配 → 恢复，`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`）绑定 worker，保证 DSH/Node 后代一起回收；Linux 用 `Setpgid` + 组信号；关闭链：`OnBeforeQuit` 停 worker（优雅 `shutdown` 帧等待上限）→ 超时强杀 → 回收 Job/进程组；崩溃后重启 worker 并让前端状态可恢复；禁止重复启动后端。

验收：Windows 关窗后 `Get-Process` 无残留后代（L1/W）；强杀 worker 后宿主恢复到可服务状态且不产生第二份 DSH（L1/W）；Linux 进程组回收（L1，无 GTK 时用 worker-only 探针）。

### M4 桌面体验与安全（Issue TBD）

要点：窗口状态用 `StateKey` + `window-state.json`（框架已含多屏/DPI 校验），不移植 Rust 的 monitor 计算；诊断事件与有界日志用 `App.Path(PathLogs)`；图解预览用 `LoadHTML` + `PageOptions.Untrusted` + 内容寻址写盘 + 4MiB 上限 + 保留 8 份；数据目录：**沿用现有 `ZHIFAN_IPC_DATA_DIR` 与 Python 侧库路径，不得因宿主切换静默建空库**。

验收：多屏/DPI 恢复（W）；日志上限与轮转（L1）；预览页不可调用 Go、无导航逃逸（L1/W）；旧数据目录升级后库文件与行数不变（L1）。

### M5 开发与 Agent 体验（Issue TBD）

要点：`mygo dev` 承担 Go 增量重启 + Vite HMR；Python 侧继续 `uvicorn --reload` 托管（dev 后端不归宿主拉起）；自动化改用 `mygo-automation`（`tree/act/input/capture/eval/idle`），React 页面只能 `eval`——**不得把原生 elements 覆盖率算作 React 自动化覆盖率**。

验收：改 CSS/TS 到页面更新（上界毫秒）；`scripts/verify-desktop-cua.py` 的判定逻辑迁到 automation 驱动后，同一批场景仍能跑（L1/W）；一次 Agent 取窗口状态+截图+页面信息的往返耗时（W）。

### M6 构建、CI 与交付（Issue TBD）

要点：本地入口 `desktop/scripts/dev.ps1` + `mygo build`；Windows 产物 = `-setup-amd64.exe` + 便携目录；Python/DSH/Node 运行时走 resources（`App.Path(PathResources)`）+ `Helper executables`；PR CI 增加 Go 构建与 `go vet`；`desktop-nightly` 的渲染/驱动步骤从 Cargo/WebKitWebDriver 换成 `mygo-automation`。

验收：Windows 安装包在本机装/卸（P）；便携包启动（P）；PR CI 全绿且归属候选 head；Linux 构建产出 exe/二进制（若 GTK 4.14/WebKitGTK 6.0 缺失则标 `BLOCKED`，不得记通过）。

### M7 业务验收（Issue TBD）

按最新产品契约的 DDIA 系统学习与 SQL 限时备考场景，跑 11 条路径（自由学习、导入资料、教练连续对话、出题判定点评、图解工件、笔记、复习跨天、关闭重启续学、取消模型任务、后端异常恢复、无模型已有能力）。每条标 L1/L2/L3/W/P，禁止用「窗口打开 + IPC 通 + 单测绿」替代。

### M8 长期收益（Issue TBD）

同机、同业务代码对照 Tauri：冷/增量构建、工具链依赖、前端与后端改动反馈、真窗口启动与后端就绪、Agent 完成任务耗时与人工干预次数、完整进程树内存、自动化准备与执行时间、发布成本、宿主代码量与维护成本。

### M9 切换门禁（Issue TBD）

集成最新 `origin/main`、独立审查（新上下文）、CI 全绿、Tauri 退役完成、回滚方式可执行。**不自行合并 main**。

## 8. 退役顺序（在 `migration/mygo` 内）

1. 前端：`desktop-api.ts` 切到生成客户端 → 删除 `@tauri-apps/api`、`@tauri-apps/plugin-shell`、`@tauri-apps/cli` 依赖与 `"tauri"` script。
2. 宿主：`frontend/src-tauri/`（`Cargo.toml`、`tauri.conf.json`、`capabilities/`、`src/**`、`build.rs`）。
3. 脚本：`scripts/dev-desktop.ps1`、`scripts/cargo-windows-msvc.ps1`、`scripts/package_windows_portable.ps1` 的 Cargo 分支、`scripts/verify-desktop-cua.py` 的 WebKitWebDriver/msedgedriver 路径。
4. CI：`.github/workflows/architecture-gate.yml` 的 Rust 步骤、`desktop-nightly.yml` 的 Cargo/驱动步骤。
5. 文档：`docs/DESKTOP_VERIFICATION.md`、`docs/TEST_GATE.md` 的「Rust or Tauri」行改为 Go 宿主行；`docs/DEVELOPMENT_ENVIRONMENT.md` 工具链。

每步单独提交，保证任一步可回退。

## 9. 回滚

- 迁移全程不触碰 `main`，main 的 Tauri 宿主始终可用 → 主线回滚 = 不合并。
- 合并后回滚 = `git revert -m 1 <merge-commit>`，因为第 8 节按步提交，回滚不牵动 `backend/` 与 `frontend/src` 的业务代码。
- 数据侧无迁移：SQLite 与数据目录路径保持不变，回滚不需要回迁数据。

## 10. 风险与停止条件

| 风险 | 影响 | 缓解 | 停止条件 |
| --- | --- | --- | --- |
| MyGo 为 beta，接口变动 | 返工 | 锁 `desktop/go.mod` 的 pin（计划编制时为 `v1.0.0-beta.6`；当前以 `desktop/go.mod` 为准）；升级单独 PR | 两个里程碑内被同一接口破坏 |
| 无进程监护原语 | M3 自研 | `x/sys/windows` JobObject + `Setpgid`；原型已证明 worker spawn 可用 | M3 超过 12h 仍无法保证无孤儿进程 |
| React 页面只能 `eval` | 自动化覆盖率下降 | 如实标注覆盖边界；关键断言走业务 API + 页面断言组合 | 无法复现任一 P0 场景 |
| Linux GTK 4.14/WebKitGTK 6.0 缺失（历史风险） | Linux 验收不可得 | 只做 worker-only 与构建验证，标 `BLOCKED`；当前 Omarchy 已装 GTK4 4.24.2 + webkitgtk-6.0 2.54.3，开发窗口可用（`DEVELOPMENT_ENVIRONMENT.md`） | 目标平台若包含 Linux 则必须在此停下请示 |
| 真实模型额度 | M7 L3 不可得 | 先用 L2 受控接线，L3 待额度 | 额度不足则范围外，报请裁决 |

## 11. 预算

| 项 | 值 |
| --- | --- |
| 总工作量 | ≈ 23h（M7 最长尾） |
| 关键路径 | ≈ 13h（M1→M2→M3→M7） |
| 写者并发 | ≤ 2 |
| 模型 | L1（sonnet）实现，审查新上下文同模型；高风险项（M3 并发/进程）换模型审查 |
| 单任务返工上限 | 1 次；两轮不过即改方案或上报 |

## 12. 事实来源

- 宿主职责与绑定契约：`docs/MYGO_HOST_CONTRACT.md`
- 业务通信：`DESKTOP_IPC_PROTOCOL.md`（FROZEN）
- 桌面验收：`docs/DESKTOP_VERIFICATION.md`
- 改动面 → 验证：`docs/TEST_GATE.md`
- 架构约束：`docs/ARCHITECTURE_CONTRACT.md`、`docs/ARCHITECTURE_GATE.md`
- Git/派发/合并：`docs/GIT_WORKFLOW.md`
- MyGo：`mygo.run/docs`（`architecture`、`app`、`windows`、`bindings`、`frontend`、`distribution`、`plugins/automation`）
- 既有研究产物（只读）：`C:\Users\20634\mygo-zhifan-probe-20261208\`（真窗口、automation、worker 探针、交叉构建与启动计时）
