# DESKTOP IPC PROTOCOL V1

> 状态：FROZEN（2026-11-03）。基线：`chore/r1-integration-v1` @ `436d803`。
> 本文件是 React ⇄ 宿主 ⇄ Python 的唯一通信合同。实现与测试以本文件为准。
> **宿主实现已由 Tauri/Rust 换成 MyGo/Go**（自 #663，`desktop/`）：**协议帧、超时、取消与终态语义
> 未变，`protocol: 1` 不变**；命令注册点见 §8.2。
> 修改它会改变放行条件与检查范围：新增或放宽命令面**先获准、再改实现**（获准的定义与位置只在 §8.2）；
> 所需审查按 `docs/REVIEW_POLICY.md` §2 的触发面（「权限、隔离、真实用户目录」与「改门禁或合并判定本身」
> 两行，派一次只读独立审查），授权按 `docs/GIT_WORKFLOW.md` 的「Task authorization」与
> 「Authority and enforcement」（`Approval is task-scoped`）取得——§2 只规定何时派审查，它本身不是授权；
> 与该节不一致的冲突按 `docs/README.md` §7 的冲突处置执行。

## 1. 范围

正式 Windows Desktop 的**业务通信**。浏览器开发环境不属于本协议，继续走 HTTP。
开发与测试工具（Vite 5173、验收端口 8010/3199）可以继续监听，但不得成为正式桌面业务依赖。

## 2. 拓扑

```
React  --(宿主命令)-->  Go 宿主(MyGo)  --stdio NDJSON-->  Python worker  --ASGITransport-->  FastAPI app
```

- 正式 Desktop 不启动 uvicorn，不绑定任何业务端口。
- **宿主（MyGo/Go 桌面壳）不实现业务规则**：它只负责进程、请求关联、超时、取消、大小限制、错误分类。
- **Python worker 不感知宿主**：它只读 stdin、写 stdout。
- **FastAPI 应用不感知传输**：路由、依赖注入、校验、错误映射原样复用。

## 3. 分帧

- 一行一个 JSON 对象，UTF-8，以 LF 结尾。对象内部不得出现裸换行（由 JSON 转义保证）。
- **stdout 只写协议帧。** 日志、告警、第三方库输出一律走 stderr。
- 单帧上限 32 MiB。超限：worker 以退出码 3 退出。
- 无法解析的行：worker 以退出码 4 退出。**不跳过、不猜边界、不缓存半帧。**
- worker 完成初始化后先发 `ready`，宿主收到 `ready` 之前不接受业务请求。

## 4. 消息

### 4.1 ready

```json
{"op":"ready","protocol":1,"pid":1234}
```

### 4.2 call

```json
{"op":"call","id":"<调用方生成>","method":"GET","path":"/api/documents",
 "query":{},"json":null,"form":null,"timeoutMs":30000}
```

| 字段 | 规则 |
| --- | --- |
| `id` | 唯一字符串，由宿主生成 |
| `method` | `GET` / `POST` / `PUT` / `DELETE` |
| `path` | **必须以 `/api/` 开头**；否则回 `IPC_INVALID_PATH` |
| `query` | 字符串键值对，可选 |
| `json` | JSON 请求体，可选；与 `form` 互斥 |
| `form` | `{"fields":{...},"file":{"name":"a.pdf","contentType":"application/pdf","base64":"..."}}`，可选 |
| `timeoutMs` | worker 侧软超时，可选 |

### 4.3 result

```json
{"op":"result","id":"...","status":200,"contentType":"application/json","body":"{...}"}
```

`status` / `body` 是 ASGI 应用的真实响应，**原样透传**。业务错误（4xx/5xx）也走
`result`，不走 `error`——这样前端错误映射与 HTTP 完全一致，不需要维护第二套错误码表。

`body` 为 UTF-8 文本；若响应不是 UTF-8，置 `"encoding":"base64"` 并把 body 换成 base64。

### 4.4 error（仅协议层）

```json
{"op":"error","id":"...","error":{"code":"IPC_TIMEOUT","message":"..."}}
```

协议层错误码：`IPC_INVALID_PATH`、`IPC_INVALID_FRAME`、`IPC_TOO_LARGE`、
`IPC_CANCELLED`、`IPC_TIMEOUT`、`IPC_INTERNAL`。

### 4.5 cancel

```json
{"op":"cancel","id":"..."}
```

被取消的请求仍必须回一条 `result`（`status` 499）或 `error`。回答**不是**取消生效的全部内容：调用方收到
499 或 `IPC_TIMEOUT` 之后，这次调用的写入按下面两条结算（`docs/ARCHITECTURE_CONTRACT.md` §9.3）：

- **已经 COMMIT 的事务保持提交。** 不回滚、不补偿、不因此产生第二次写。调用方没看到成功通常会重试：带
  `idempotencyKey` 的路由重演那次提交并回原回执（`already_applied`）；不带幂等键的路由没有回执可查，
  重试就是第二次写（`POST /api/documents/upload`，`backend/app/api/documents.py:73`）。
- **尚未 COMMIT 的事务不得提交**，它的幂等回执一并不留。调用方的重试就是该请求的第一次生效。

分界是 COMMIT 本身，不是答案发出的时刻：`cancel` 与超时先置位该调用的 abandon 旗标，再回 499 /
`IPC_TIMEOUT`。旗标与提交边界只有一处所有者——`app/storage/write_scope.py` 持有旗标，
`app/storage/database.py` 的提交边界在 COMMIT 前读它，命中就回滚。因此取消不必中断正在执行的 `sync def`
线程（它们的工作线程收不到事件循环的取消），也不会碰已经提交的数据。

桌面路径上**先回答的是宿主**：`desktop/internal/ipc/bridge.go` 的 `Cancel` 先以 `IPC_CANCELLED` 完成该
请求再发 `cancel` 帧，硬超时同样先发 `cancel` 帧才返回 `IPC_TIMEOUT`，§5 也以宿主侧第一次完成为准
（Tauri 退役前的口径一字未改，只换了实现位置的引用，见 #653）。所以从「宿主已答」到「worker 读到
`cancel` 帧」之间还有管道与调度的几毫秒窗口：这段时间里已经 COMMIT 的写入保持提交，abandon 旗标只能管到
worker 读到 `cancel` 之后的未提交写入。这一段不可由 worker 单方收紧。

### 4.6 shutdown

```json
{"op":"shutdown"}
```

worker 正常退出（退出码 0），不等待进行中的请求。退出前先把**本进程在跑的 Agent run** 收敛，分两段：
1. **写终止状态**（每个 run 一条，正常是毫秒级）。这一步不受预算裁剪：退出后不该再有「看起来还在跑」的 run。
2. **停止 runtime 子进程**（`cancel` + `close`）。这两步共用**同一个总预算 8 s**（`SHUTDOWN_BUDGET_SECONDS`），`cancel` 需要至少 3 s 剩余（它按 runtime 自己的超时停进程），不够就整条跳过；`close` 超时取「剩余预算」与单次上限的较小值。跳过的 run 记 warning 列出。

桌面壳在 `shutdown` 之后等 **10 s**（`IPC_STOP_TIMEOUT`）才强杀本进程，因此预算严格小于该窗口。但**这是尽力而为，不保证零残留**：
- 写终止状态若撞上数据库写锁（单次等待上限 5 s），可能吃掉大半预算；
- 被跳过的 run 的 runtime 子进程（POSIX 与 Windows 都独立于本进程）要到下次启动的 `reconcile_after_restart` 才会被收敛，期间它可能仍在运行。

顺序固定：停止接收新 call → 收敛 run → 退出。

## 5. 关联、超时、取消

- 宿主维护 `id → pending`；每条请求**恰好完成一次**：result / error / 超时 / 进程退出 / 前端取消。
- 硬超时：默认 60 s；`POST /api/documents/upload` 为 180 s；调用方可覆盖。超时 → 回
  `IPC_TIMEOUT`，同时向 worker 发 `cancel`。
- 默认值只作用于**没有显式声明** `timeoutMs` 的调用，它是傅底而不是任何一条路由的预算。
  后端预算比它长的慢路由（解释器生成 120 s、练习包生成 2 × 120 s、`POST /api/agent/runs`
  的 launch 握手 30 s）由各自 client 传 `timeoutMs`。模型动作的数字出自
  `frontend/src/lib/model-budgets.generated.ts`（由 `backend/app/services/model_budget.py`
  生成），`request-timeouts.ts` 只做「超时 × 尝试次数 + 固定余量」的推导（#527）；
  agent run 那一项不是模型动作，仍在前端按 launch 握手 30 s 推导。传输上限与后端预算等宽
  时必然误判死（#149 R-02）。
- 前端 `AbortSignal` → `ipc_cancel` → 宿主立即以 `IPC_CANCELLED` 完成该请求，并尽力通知 worker。
- **竞争**：以宿主侧第一次完成为准，之后的重复完成忽略。worker 侧若请求已经正常完成，取消是空操作。
- 不可取消：进程退出、shutdown。

## 6. 进程生命周期

- 启动：`<python> -u -m app.ipc_worker`，cwd 为 backend 目录，env 与现状一致并加
  `ZHIFAN_DESKTOP_MODE=1`。
- `ready` 超时 30 s → 结束进程，报 `BACKEND_START_FAILED`。
- 运行中退出 → 所有 pending 以 `BACKEND_EXITED` 失败，后端状态置 `stopped`，附带退出码。
- 应用关闭 → `shutdown` → 最多等 10 s（`IPC_STOP_TIMEOUT`）→ 结束进程树。
- 全程不绑定端口。

## 7. 上传与文件

- 文件内容以 base64 进入 `form.file`，**不传路径**，因此不存在路径穿越与任意文件读取面。
- 解码后单请求上限 24 MiB；超过 → 宿主在发送前拒绝并回 `IPC_TOO_LARGE`，前端给出可读文案。
- worker 解码后交给既有的上传处理，临时文件生命周期不变。

## 8. 权限

本节分三层：**不变量**（真正的冻结对象）、**权威枚举**（当前实现注册的命令）、**变更记录**。
只有第一层是规范；第二层是实现的事实，对不上就是缺陷，按 §10 与 `docs/REVIEW_POLICY.md` 处理。

### 8.1 不变量

- **不提供任意命令执行入口**：渲染进程不能指定可执行文件、shell 命令或任意目标。
- **可转发的 `/api/` 路径只有 `ipc_send` 一条**：`path` 必须 `/api/` 开头且不含 `.` / `..` 段，
  由宿主与 worker **双方各自**校验；宿主不因为 worker 会查就跳过，worker 也不因为宿主查过就跳过。
  唯一能到达 `/api/` 之外的路径是固定 `/health`，它属于生命周期探测，**不接受调用方传入的 path**。
- **命令集合是封闭白名单**：渲染进程可调用的命令就是 §8.2 枚举的那些；多出一条即协议变更。
- **窗口权限**：MyGo 的权限模型取代了 Tauri capability，「只对 `main` 窗口开放」不再由 capability
  文件表达——但**不变量本身不变**：不得因为宿主迁移出现「可被渲染进程传入目标的通用执行/打开入口」。
  迁移前后的对应关系见 [MYGO_HOST_CONTRACT](MYGO_HOST_CONTRACT.md) 的 N12。
- 取消本地端口不等于获得安全性：文件访问与状态规则仍由 Python 侧既有实现裁决。

### 8.2 权威枚举（注册点用来核对，不授予权限）

注册点：`desktop/main.go:79` 的 `mygo.BindAs("Desktop", &DesktopService{})`，绑定的是
`DesktopService` 的**导出方法**——所以在语法上，「新增一个导出方法」就等于「新增一条命令」。

- **注册点是核对的位置，不是授权的来源。** 它只回答「渲染进程现在能调到什么」。本表与注册点逐条
  对上，只说明本节没有漏记；对上了**不等于**这条命令已获准，对不上就是缺陷（§8.1 第三条）。
- **新增绑定先获准，再更新本节。** 新增或放宽一条绑定，必须在 §10 的版本判定与
  `docs/REVIEW_POLICY.md` §2 触发面派出的只读独立审查里**先**获准（授权按文首指向的
  `docs/GIT_WORKFLOW.md` 两节取得），然后才更新本节。**实现先行、文档追认不算获准**：只加了导出方法、
  本节没动，就是把这 11 条悄悄变成 12 条，属 §8.1 第三条的违规，不属「文档滞后」。

| # | 命令 | 分类 | 用途 | 现行注册点 |
| --- | --- | --- | --- | --- |
| 1 | `ipc_send` | 业务转发 | 唯一的 `/api/` 转发入口；`path` 由宿主与 worker 双方校验 | `desktop/service_stubs_worker.go:46` |
| 2 | `ipc_cancel` | 业务转发（取消） | 以 `IPC_CANCELLED` 立即完成该请求，并尽力通知 worker（§4.5） | `desktop/service_stubs_worker.go:68` |
| 3 | `start_backend` | 生命周期 | 启动 worker 进程 | `desktop/service_stubs_worker.go:151` |
| 4 | `stop_backend` | 生命周期 | 结束 worker；无产品调用点，但它是「用户可停后端」的发布能力入口 | `desktop/service_stubs_worker.go:156` |
| 5 | `get_backend_status` | 生命周期 | 后端状态快照 | `desktop/service_stubs_worker.go:161` |
| 6 | `check_backend_health` | 生命周期 | 固定 `/health` 探测；唯一能到达 `/api/` 之外的路径（`desktop/internal/ipc/bridge.go:186`） | `desktop/service_stubs_worker.go:168` |
| 7 | `get_diagnostic_log_info` | 诊断 | 报告诊断日志的绝对目录、文件名、配额与占用 | `desktop/service_stubs_desktop.go:32` |
| 8 | `clear_diagnostic_logs` | 诊断（有副作用：删除；不经 `ValidatePath`，见 §8.2.1） | 删除本应用自己写的诊断日志文件并返回条数；只删 `diag` 写过的名字 | `desktop/service_stubs_desktop.go:58` |
| 9 | `record_frontend_workspace_visible` | 前端事件 | 记录工作区首次可见；无载荷、不拒绝 | `desktop/service.go:47` |
| 10 | `record_frontend_settled` | 前端事件 | 记录首屏数据安定（`ok` + 请求数）；无载荷、不拒绝 | `desktop/service.go:59` |
| 11 | `open_generated_html_preview` | 预览（有副作用：落盘 + 交系统 handler；不经 `ValidatePath`，见 §8.2.1） | 把渲染进程提供的 HTML 交 `desktop/internal/preview` 校验、注入 CSP、落盘，再交系统默认 handler 打开 | `desktop/service_stubs_desktop.go:78` |

绑定集合实际是 12 条：第 12 条 `set_window_title`（`desktop/service.go:31`）是窗口标题，
不含可转发目标或路径，对应 Tauri 时期由窗口核心 API 提供的能力而不是应用命令，故不参与本节判定。

#### 8.2.1 不经 `ValidatePath` 的条目：按副作用单独审查

`ValidatePath`（`desktop/internal/ipc/ipc.go:174`）只管 `/api/` 转发的 `path`，判据见 §8.1 第二条。
下面两条没有 `path` 参数，**不经过它**：白名单对它们的约束只剩「命令名 + 参数形状 + 副作用边界」。
所以审查者不能只对照路径校验与上表的「用途」列就放行，必须各自按副作用审一遍。

- **`clear_diagnostic_logs`（#8，删除）。** 副作用边界：删除范围只限 `mygo.App.Path(PathLogs)` 目录下、
  由 `desktop/internal/diag` 自己的命名函数生成的 `zhifan-desktop.log` 与 `zhifan-desktop.log.1..3`
  （`diag.ManagedFiles` / `diag.Clear`，`files.go:264`）；带受管名字的**目录**不删，用户自己放进该目录
  的文件不删；返回值是删除条数，不回带路径。边界细节见 `docs/DIAGNOSTIC_LOGS.md` §3、§5。
  审查要点：删除集合是否仍由 `diag` 的命名函数生成（改成「清空目录」即越界）；新增可删名字算放宽命令面，
  要先按 §8.2 获准；失败信息不得回带路径。
- **`open_generated_html_preview`（#11，落盘 + 交系统 handler）。** 内容来源与检查位置：调用方只提供 HTML
  文本，没有 path / URL / 文件名。落盘**前**由 `desktop/internal/preview` 校验：是否仍是前端模板能产生的
  形状（静态白名单标签/属性/样式/实体，`validate.go`）、≤ 4 MiB、只保留 8 个受管文件、按内容寻址命名
  （`zhifan-explainer-<sha256 前 32 hex>.html`），落点固定 `<PathCache>/explainer-preview`，CSP meta 由
  宿主注入、不接受渲染进程提供。交系统 handler **前**还有一次二次校验 `preview.EnsureOpenTarget`：
  目录与目标都 `EvalSymlinks`，要求父目录一致且基名仍是受管名；opener 的命令行只带这一个已校验路径，
  不经 shell。边界细节见 `docs/EXPLAINER_HTML_EXPORT.md` §1、§3。
  审查要点：静态白名单是否仍只放行模板形状（放宽一处即两侧改动）；CSP 是否仍只由宿主注入；
  `EnsureOpenTarget` 是否仍在 `OpenInDefaultBrowser` 之前且不可绕过；不得出现 URL、参数串或通用 opener。

### 8.3 变更记录

- **2026-12-10（#686，措辞修正，不改命令面）**：§8.2 不再写「以实现注册为准」这种可被读成授权的句子，
  改为「注册点是核对位置、不是授权来源」+「新增绑定先获准再更新本节」；补 §8.2.1 把两条不经 `ValidatePath`
  的绑定（`clear_diagnostic_logs`、`open_generated_html_preview`）按副作用单独列出。命令仍是 11 条 + 1 条豁免，
  不变量、枚举、注册点与 `protocol: 1` 均未动。
- **2026-12-10（#638，治理元变更）**：以实现为准补入 5 条——诊断 2（`get_diagnostic_log_info`、
  `clear_diagnostic_logs`）、前端事件 2（`record_frontend_workspace_visible`、`record_frontend_settled`）、
  预览 1（`open_generated_html_preview`），并把本节从「6 条名单」改成不变量 + 枚举 + 变更记录三层。
  白名单目的未削弱：5 条都不接受调用方传入的 `path` 或目标，可转发的 `/api/` 路径面仍只有 `ipc_send`，
  判据是宿主的 `ValidatePath`（`desktop/internal/ipc/ipc.go:174`）与 worker 的 `_valid_path`
  （`backend/app/ipc_worker.py:162`）。其中 3 条带副作用：`open_generated_html_preview`（渲染进程提供的内容
  落盘后交系统 handler）、`clear_diagnostic_logs`（删除，范围限诊断自有文件）、`get_diagnostic_log_info`
  （把绝对日志目录与文件名交给渲染进程）。`protocol: 1` 不变：帧、超时、取消与终态语义都没有动。

## 9. 与 HTTP 的关系

- 浏览器开发：`VITE_API_BASE_URL` + HTTP adapter，行为不变。
- Windows Desktop：无 HTTP 监听，业务调用全部走 IPC。
- 两者的**业务语义必须一致**：同一 path/method/body 产生同一 status/body。

## 10. 版本

`protocol: 1`。不兼容变更必须递增版本号并同时更新两侧（宿主与 worker）。
