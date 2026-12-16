# MyGo 宿主契约（Tauri → Go/MyGo 重裁定）

> 状态：`ACTIVE`（迁移分支合同）。范围：`migration/mygo` 上的宿主职责裁决与绑定契约，供 M1..M6 实现使用。
> 本文件**不描述交付状态**：任何「已实现 / 已验收」结论只以 [CURRENT_PRODUCT_SCOPE.md](CURRENT_PRODUCT_SCOPE.md)
> 及其引用的证据为准。现状栏描述 `1d3800f8` 上真实存在的代码；目标栏是实现合同，不是交付声明。
>
> 证据绑定：`1d3800f8`（`origin/main`，核对日期 2026-12-08）。下文所有 `文件:行号` 取自该提交；
> 本文件自身的提交 SHA 见 PR。行号失效时以源码为准，并先修本文件再改实现。
>
> 上游合同（本文件不替代、不修改）：
> [DESKTOP_IPC_PROTOCOL.md](DESKTOP_IPC_PROTOCOL.md)（**FROZEN**，协议帧与不变量）、
> [ARCHITECTURE_CONTRACT.md](ARCHITECTURE_CONTRACT.md) §2.2 / §9、
> [DESKTOP_VERIFICATION.md](DESKTOP_VERIFICATION.md)（桌面真实运行验证）、
> [DIAGNOSTIC_LOGS.md](DIAGNOSTIC_LOGS.md)（诊断日志生命周期）、
> [EXPLAINER_HTML_EXPORT.md](EXPLAINER_HTML_EXPORT.md)（图解预览边界）。

## 1. 这份文档回答什么

迁移要拆掉 Tauri 壳，但「壳做了什么」散在 7905 行 Rust、4 个前端模块和三份文档里。搬之前必须先裁定：

1. 哪些职责**必须**在新宿主里存在（业务/安全不变量）；
2. 哪些是**发布能力**（用户体验，实现可换）；
3. 哪些只是 Tauri 特有管道（Go 有原生对应物）；
4. 哪些是**历史兼容**（可以不要）；
5. 哪些是**成本远高于收益的复杂实现**（只保不变量，不搬代码）；
6. 哪些**工程师无权单方决定**（产品负责人裁决）。

然后给出 12 条绑定契约（前端调用面不变），以及路径、退役与验收口径。

### 1.1 事实基线

```
$ grep -n "tauri::command" -A2 frontend/src-tauri/src/lib.rs | grep -c "tauri::command"
11
```

11 条自定义命令（`lib.rs:2668-2945`），加第 12 条窗口标题（不是自定义命令，走
`core:window:allow-set-title` 能力，`capabilities/default.json:7`；前端入口 `desktop-api.ts:98`），
共 **12** 条绑定。少一条即不完备；本文件 §5 逐条覆盖。

规模（`wc -l`，同一提交）：

| 单元 | 行数 | 职责 |
| --- | --- | --- |
| `frontend/src-tauri/src/lib.rs` | 3882 | 进程监护、IPC、窗口状态、命令面（含 679 行内联测试） |
| `frontend/src-tauri/src/diagnostics.rs` | 610 | 静态事件白名单、有界轮转/保留、清空 |
| `frontend/src-tauri/src/explainer_artifact.rs` | 333 | 内容定址预览文件、边界校验、OS 交付 |
| `frontend/src-tauri/src/explainer_html.rs` | 430 | 生成文档的静态白名单结构校验 |
| `frontend/src-tauri/src/main.rs` | 6 | `zhifan_desktop_lib::run()` |
| `frontend/src-tauri/src/tests/*` | 2644 | 6 个测试文件 + `fixtures/` 两份 HTML 夹具 |
| `frontend/src/lib/desktop-api.ts` | 356 | **前端唯一 Tauri 接触面**（G9） |

## 2. 现有宿主职责清单（逐项，带出处）

### 2.1 后端进程监护

| # | 职责 | 出处 |
| --- | --- | --- |
| P1 | 应用启动即后台拉起 worker（独立线程，不阻塞窗口） | `lib.rs:2983-2996` |
| P2 | 后端目录解析：`ZHIFAN_REPO_ROOT` → exe 祖先 → cwd 祖先，找 `backend/app/main.py` | `lib.rs:1422-1447` |
| P3 | 解释器解析：`ZHIFAN_PYTHON_PATH` → `.portable-python/python.exe` → 仅 debug 的 `.venv` / `python` | `lib.rs:1449-1482` |
| P4 | 启动命令固定 `<python> -u -m app.ipc_worker`，cwd = backend 目录，注入 `ZHIFAN_DESKTOP_MODE=1` | `lib.rs:2429-2434` |
| P5 | 窗口模式子进程：Windows `CREATE_NO_WINDOW` + `CREATE_SUSPENDED`；unix `process_group(0)` | `lib.rs:2230-2258` |
| P6 | Windows Job Object（`KILL_ON_JOB_CLOSE`）容纳整棵进程树；拿不到 job 就拒绝启动（fail closed） | `lib.rs:2100-2170`、`lib.rs:2145-2154` |
| P7 | 退出监护线程（50 ms 轮询 `try_wait`）+ 状态同步 + 退出码记录 | `lib.rs:2347-2360`、`lib.rs:2310-2345` |
| P8 | 停止：`shutdown` 帧 → 等 `IPC_STOP_TIMEOUT` 10 s → 强杀（job / 进程组） | `lib.rs:2503-2511`、`lib.rs:36`、`lib.rs:2459-2463` |
| P9 | 生命周期串行化：`lifecycle` 互斥锁覆盖整个 start/stop；状态查询用 `try_lock` 不排队 | `lib.rs:94`、`lib.rs:2514-2519`、`lib.rs:2720-2736` |
| P10 | 启动幂等：已有 child → `"Backend already running"`；正在启动 → `"Backend starting"` | `lib.rs:2522-2534` |
| P11 | 启动失败清理：`BACKEND_START_FAILED` 前缀 + 收敛进程 + 置 `exited`，不留半代 worker | `lib.rs:2572-2591` |
| P12 | 状态推导：`running` / `starting` / `stopped` / `error` + 可读文案 | `lib.rs:2374-2398` |
| P13 | 内存环形日志（最近 200 行，含启动命令与 CWD，退出即失） | `lib.rs:16`、`lib.rs:1488-1521` |
| P14 | 关闭链路：`CloseRequested` → 清理后端并退出；`Destroyed` → 只清理 | `lib.rs:137-143`、`lib.rs:3121-3160` |

### 2.2 IPC 桥

| # | 职责 | 出处 |
| --- | --- | --- |
| I1 | 帧编解码：一行一个 JSON，`\n` 结尾 | `lib.rs:1634-1638`、`lib.rs:1640-1727` |
| I2 | `ready` 握手：30 s 预算 + `protocol == 1` 校验 | `lib.rs:1914-1932`、`lib.rs:1861-1877`、`lib.rs:18` |
| I3 | `path` 校验：必须以 `/api/` 开头且无 `.` / `..` 段 | `lib.rs:1610-1622` |
| I4 | 超时预算：显式 `timeoutMs` 优先；否则上传 180 s、其余 60 s；**解析后的预算随帧下发** | `lib.rs:1624-1632`、`lib.rs:2004-2016` |
| I5 | 挂起表：`id → PendingRequest`；重复 id 拒绝 | `lib.rs:60-91`、`lib.rs:1986-1996` |
| I6 | 唯一终态：`slot` 只写一次，之后重复完成忽略 | `lib.rs:1779-1791` |
| I7 | 取消：先以 `IPC_CANCELLED` 完成，再发 `cancel` 帧；先到的取消记墓碑（上限 256） | `lib.rs:2056-2068`、`lib.rs:1982-2003`、`lib.rs:2063-2067` |
| I8 | 硬超时：先发 `cancel` 帧，再返回 `IPC_TIMEOUT`；并发取消的归属判定 | `lib.rs:2032-2050` |
| I9 | 代次隔离：每次 start 新建一个 `IpcBridge`；stdout EOF 只作用于本代 | `lib.rs:2536-2555`、`lib.rs:1892-1912` |
| I10 | 进程退出：所有 pending 以 `BACKEND_EXITED` 失败，`ready` 槽位也失败 | `lib.rs:1807-1832` |
| I11 | 单帧上限 32 MiB，本地先拒（不让 worker 以退出码 3 自杀） | `lib.rs:29`、`lib.rs:1850-1857` |
| I12 | 上传上限 24 MiB（base64 解码长度校验）+ `json`/`form` 互斥 | `lib.rs:1934-1950`、`lib.rs:28` |
| I13 | 健康探测：内部 `/health` 请求（1.5 s 预算）+ 响应身份校验（`status=ok`、`service=zhifan-backend`） | `lib.rs:2070-2091`、`lib.rs:1746-1773` |

### 2.3 窗口状态与生命周期

| # | 职责 | 出处 |
| --- | --- | --- |
| W1 | 状态文件 `~/.zhifan/window-state.json`（与 `config.json` 同目录，不新增第二套约定） | `lib.rs:196-203`、`lib.rs:419-421` |
| W2 | 记录格式 v2：`x/y` 为设备像素，`width/height` 为逻辑像素；无版本标签的旧文件按设备像素读 | `lib.rs:204-211`、`lib.rs:242-262`、`lib.rs:1038-1039` |
| W3 | 尺寸/坐标合法性、monitor 可见性、标题栏可点（32 px 条带 / 120 px 宽） | `lib.rs:446-493` |
| W4 | 窗口创建：1200×800、最小 760×560、背景 `#F8F8F7`、`visible:false` 到几何恢复后才显示 | `lib.rs:3031-3080`、`tauri.conf.json:12-27` |
| W5 | 恢复流程：monitor 枚举 → 工作区扣除非客户区 → 落点 → 显示（panic 也要显示） | `lib.rs:1289-1416`、`lib.rs:3091-3100` |
| W6 | 显示/聚焦失败重试一次，失败落诊断事件 | `lib.rs:3102-3117` |
| W7 | 变化记录：400 ms 防抖 + 关闭时立即写；temp 文件 + rename，写锁串行化 | `lib.rs:236-240`、`lib.rs:663-731`、`lib.rs:895-908` |
| W8 | 原生窗口标题随路由同步（失败静默） | `desktop-api.ts:98`、`window-title.ts:33-43` |

### 2.4 诊断

| # | 职责 | 出处 |
| --- | --- | --- |
| D1 | 目录由 `app_log_dir()` 解析（`com.zhifan.desktop`），不再写 exe 目录 | `lib.rs:2810-2814`、`DIAGNOSTIC_LOGS.md §2` |
| D2 | 静态事件白名单（23 个事件变体；`ALL_EVENTS` 30 条含各 payload 的最坏取值，字段只有 `usize` / `bool` / 静态枚举），类型层面无法写入路径/凭据/原文 | `diagnostics.rs:105-133`、`diagnostics.rs:137-184` |
| D3 | 有界：单文件 512 KiB、3 个归档、总 2 MiB、单行 512 字节、行上限 64 缓冲 | `diagnostics.rs:49-59` |
| D4 | 轮转失败即放弃写入（不写超上限）；写入加文件锁 | `diagnostics.rs:421-455` |
| D5 | 清空只删本模块命名的文件 | `diagnostics.rs:456-464`、`diagnostics.rs:522-541` |
| D6 | 启动前的缓冲：`app_log_dir()` 解析前的事件先入队，`init` 时落盘 | `diagnostics.rs:543-582` |
| D7 | 两个前端启动事件命令：`workspace_visible`（首帧）/ `settled`（首屏数据） | `lib.rs:2840-2860`、`DIAGNOSTIC_LOGS.md §7` |
| D8 | 退出链路事件在 run 循环内记录（`run()` 不返回，之后不可达） | `lib.rs:145-190`、`lib.rs:3192-3198` |

### 2.5 生成 HTML 预览

| # | 职责 | 出处 |
| --- | --- | --- |
| E1 | 渲染进程只传 HTML 文本，无 path/URL/文件名参数 | `lib.rs:2862-2871`、`lib.rs:2932-2945` |
| E2 | 落盘位置由壳决定：`app_cache_dir()/explainer-preview` | `lib.rs:2903-2908`、`explainer_artifact.rs:16-17` |
| E3 | 文件名内容定址：`zhifan-explainer-<sha256 前 32 hex>.html` | `explainer_artifact.rs:44-56`、`explainer_artifact.rs:125-148` |
| E4 | 有界：单文件 4 MiB、只留最近 8 个受管文件、staging 宽限 600 s | `explainer_artifact.rs:52-56`、`explainer_artifact.rs:216-284` |
| E5 | 结构白名单校验（标签/属性/CSS/实体），拒绝内联处理器、远程资源、`meta refresh` | `explainer_html.rs:49-108`、`explainer_html.rs:110-248` |
| E6 | 注入预览 CSP，不改应用 CSP | `explainer_artifact.rs:58-73`、`explainer_artifact.rs:193-214` |
| E7 | OS 交付前二次校验：`canonicalize` 后要求父目录一致 + 受管文件名 | `explainer_artifact.rs:262-284`、`lib.rs:2937-2940` |
| E8 | 交付：壳侧 `open`（非渲染进程可传参的通用打开器），detached | `lib.rs:2910-2928` |
| E9 | 稳定错误码 + 有界文案（`{code,message}`） | `lib.rs:2875-2901`、`desktop-api.ts:247-271` |

### 2.6 前端接触面（唯一出口）

| # | 职责 | 出处 |
| --- | --- | --- |
| F1 | 桌面模式探测 `'__TAURI__' in window` | `desktop-api.ts:14` |
| F2 | `invoke` 薄封装 + 动态 import（浏览器构建永不解析） | `desktop-api.ts:60-67` |
| F3 | 请求 id 由前端生成（取消要先于响应可用） | `desktop-api.ts:69-86` |
| F4 | 业务调用走 `transport.ts` 的 IPC adapter；`AbortSignal → ipc_cancel` | `transport.ts:224-264` |
| F5 | 浏览器后备分支（`/health` 直探、状态合成、下载退路） | `desktop-api.ts:115-141`、`desktop-api.ts:342-356`、`explainer-export.ts:94-102` |
| F6 | 开发后端旁路 `VITE_DEV_BACKEND_URL`（正式构建不设） | `dev-backend.ts:13-29`、`desktop-api.ts:104-113` |
| F7 | 启动事件只记一次 | `workspace-visible.ts:20-27` |

### 2.7 真实调用点（决定「谁还在用」）

| 命令 | 非测试调用点 |
| --- | --- |
| `ipc_send` / `ipc_cancel` | `transport.ts:239`、`transport.ts:242` |
| `start_backend` | `AppStartupGate.tsx:311`、`AppStartupGate.tsx:437` |
| `stop_backend` | **无**（只有定义与测试） |
| `get_backend_status` | `AppStartupGate.tsx:327`、`LocalServiceDiagnostics.tsx:94` |
| `check_backend_health` | 仅 `desktop-api.ts` 内部后备分支 |
| `get_diagnostic_log_info` | `LocalServiceDiagnostics.tsx:136`、`:168` |
| `clear_diagnostic_logs` | `LocalServiceDiagnostics.tsx:194` |
| `record_frontend_workspace_visible` | `workspace-visible.ts:23` ← `DesktopWorkspaceFrame.tsx:42` |
| `record_frontend_settled` | `AppStartupGate.tsx:249` |
| `open_generated_html_preview` | `explainer-export.ts:95`（**该函数无页面调用点**，仅单测） |
| 窗口标题 | `window-title.ts:39` |

这张表是 §7 退役顺序的依据：`stop_backend` 与 `open_generated_html_preview` 目前没有产品调用链，
但它们仍在契约里（前者是发布能力的一部分，后者由 `EXPLAINER_HTML_EXPORT.md` 定义）。

## 3. 六分类裁定

判据先于条目。任一条目只能落一类；跨类的，按「更严格的判据」归类并注明。

| 类 | 判据 |
| --- | --- |
| A 必须保留的业务/安全不变量 | [DESKTOP_IPC_PROTOCOL.md](DESKTOP_IPC_PROTOCOL.md) 或 [ARCHITECTURE_CONTRACT.md](ARCHITECTURE_CONTRACT.md) §9 有强制条款；或违反会产生安全面、数据丢失、孤儿进程。**不得以「实现更简单」为由放弃。** |
| B 正式发布需要的桌面能力 | 用户能感知的发布能力；违反只造成体验退化，不产生安全/数据问题。**必须有等价实现，实现方式可换。** |
| C 可用 MyGo 原生替代 | Tauri/Rust 特有管道，MyGo 或 Go 标准库有对应物。**行为等价即可，不要求同名同形。** |
| D 无需保留的历史兼容 | 只为跨实现过渡存在；目标实现稳定后无消费者。**不实现；但 TS 类型仍声明该字段时，响应必须带键。** |
| E 无产品价值的复杂实现 | 正确但成本远高于用户可见收益，或只为规避宿主框架缺陷。**只保不变量，不搬实现。** |
| F 需产品负责人裁决 | 影响已发布给用户的事实（路径、支持文档、发布矩阵）或产品取舍。 |

### 3.1 A 类：必须保留的业务/安全不变量

| # | 不变量 | 现状锚点 | 目标要求 |
| --- | --- | --- | --- |
| A1 | `path` 必须 `/api/` 前缀且无点段；**宿主与 worker 双方**校验 | `lib.rs:1610-1622` | Go 侧保留宿主那一次，不得只依赖 worker |
| A2 | 单帧 32 MiB，宿主本地先拒 | `lib.rs:29`、`lib.rs:1850-1857` | 同值同位置 |
| A3 | 上传解码后 24 MiB；`json` 与 `form` 互斥 | `lib.rs:1934-1950` | 同值 |
| A4 | 每个请求**恰好完成一次**；重复完成忽略；未知 id 静默丢弃 | `lib.rs:1779-1791` | Go：`map[id]*call` + 单次写入 |
| A5 | 取消先于注册到达时不得丢失（墓碑，上限 256） | `lib.rs:1982-2003`、`lib.rs:2062-2067` | 同语义、同上限 |
| A6 | `ready` 握手先于业务帧；`protocol` 不匹配即失败；30 s 预算 | `lib.rs:1914-1932`、`lib.rs:1869-1874`、`lib.rs:18` | 同值 |
| A7 | 超时预算：显式覆盖 > 上传 180 s > 默认 60 s；**解析后的预算随帧下发** | `lib.rs:1624-1632`、`lib.rs:2015` | 同值；下发不得省略 |
| A8 | 退出窗口 10 s 必须严格大于 worker 侧 8 s 收敛总预算 | `lib.rs:30-36`、`ipc_worker.py:44` | 同关系（数值可随 worker 改，关系不可破） |
| A9 | 进程树整体终止（Windows job / unix 进程组）；拿不到 job 就拒绝启动 | `lib.rs:2096-2298`、`lib.rs:2145-2154` | Go 必须自带 job/进程组；`os/exec` 默认不提供 |
| A10 | 健康探测校验响应身份（`status=ok` + `service=zhifan-backend`） | `lib.rs:1746-1773` | 保留；避免把外来监听者当成本后端 |
| A11 | 代次隔离：新 worker 一代一个桥，旧代 EOF 不得影响新代 | `lib.rs:2536-2555`、`lib.rs:1892-1912` | 结构上保证，不靠时序 |
| A12 | 预览命令只收 HTML 文本；内容定址；4 MiB / 8 个；白名单校验；交付前二次校验 | `lib.rs:2862-2945`、`explainer_artifact.rs:1-33`、`explainer_html.rs:110` | 全部保留（见 §3.5 E3 的实现自由度） |
| A13 | 诊断只落静态事件代码，类型层面无法写路径/凭据/原文；单行 512 字节 | `diagnostics.rs:105-133`、`diagnostics.rs:59` | 保留（这是「日志可安全分享」的前提） |
| A14 | 清空诊断日志只删受管文件 | `diagnostics.rs:522-541` | 保留 |
| A15 | `desktop-api.ts` 是前端唯一壳接触面（G9） | `desktop-api.ts:1-8`、`ARCHITECTURE_GATE.md:15` | 保留；G9 的禁止对象从 `@tauri-apps/api*` 换成 MyGo 绑定包名 |
| A16 | 宿主不实现业务规则；权限/生命周期/错误/取消各有 owner | `ARCHITECTURE_CONTRACT.md §9.1`、`§9.3` | 原样继承；「Rust」改读「宿主」 |
| A17 | 窗口标题失败必须静默，不得影响导航 | `window-title.ts:40-42` | 保留 |
| A18 | 启动必须注入 `ZHIFAN_DESKTOP_MODE=1` | `lib.rs:2431`、`main.py:75-79` | 见 §6.3：漏掉就等于关掉空库防线 |

### 3.2 B 类：正式发布需要的桌面能力

| # | 能力 | 现状锚点 | 目标要求 |
| --- | --- | --- | --- |
| B1 | 应用启动自动拉起后端 | `lib.rs:2983-2996` | 必须有；是否后台线程由 Go 决定 |
| B2 | 启动门可查询后端状态并驱动就绪/失败界面 | `AppStartupGate.tsx:311-327` | 必须有 |
| B3 | 设置页可读后端状态与内存日志 | `LocalServiceDiagnostics.tsx:94` | 必须有 |
| B4 | 窗口按发布尺寸/最小尺寸/背景色创建，首帧前不闪 | `tauri.conf.json:12-27`、`lib.rs:3031-3080` | 必须有等价效果 |
| B5 | 显示/聚焦失败重试一次并落诊断 | `lib.rs:3102-3117` | 必须有 |
| B6 | 关闭窗口 → 收敛后端 → 退出；进程被外部销毁 → 只收敛 | `lib.rs:137-143`、`lib.rs:3121-3160` | 必须有 |
| B7 | 退出链路诊断事件（`app.exit_requested` / `process.exit`） | `lib.rs:145-190` | 必须有；**去重机制不必保留**（见 E2） |
| B8 | 诊断日志目录、占用与清空能力 | `lib.rs:2817-2838` | 必须有 |
| B9 | 生成 HTML 在系统默认浏览器打开 | `lib.rs:2932-2945` | 必须有（桌面构建） |
| B10 | 原生窗口标题随路由同步 | `window-title.ts` | 必须有 |
| B11 | 浏览器构建的后备行为不变（无壳时不崩、`null`/下载） | `desktop-api.ts:170-179`、`:181-186`、`explainer-export.ts:99-101` | 必须有；这是「同一份前端两处运行」的前提 |

### 3.3 C 类：可用 MyGo 原生替代

| # | Tauri/Rust 管道 | 现状锚点 | Go 侧替代 |
| --- | --- | --- | --- |
| C1 | 命令注册与 `invoke_handler` | `lib.rs:3161-3173` | MyGo 绑定表；命令名不变（§5） |
| C2 | capability / ACL（`core:window:allow-set-title`） | `capabilities/default.json:7` | MyGo 权限模型；宿主内部调用不需要 ACL |
| C3 | `tauri_plugin_shell` 的 Rust 侧 `open` | `lib.rs:2910-2928` | `os/exec` detached + 平台 opener（Windows `rundll32`/`ShellExecute`，macOS `open`，Linux `xdg-open`）；**仍然只传已校验路径** |
| C4 | `tauri_plugin_process` | `lib.rs:3011` | 无消费者，删除（§7 R0） |
| C5 | `app_log_dir()` / `app_cache_dir()` | `lib.rs:2810-2814`、`:2903-2908` | Go 平台目录解析；日志目录标识须保持 `com.zhifan.desktop`（见 F3） |
| C6 | `WebviewWindowBuilder` 的尺寸/显示/聚焦 | `lib.rs:3031-3117` | MyGo 窗口 API |
| C7 | `Condvar` + `Mutex` 挂起表 | `lib.rs:60-91` | goroutine + channel；不变量见 A4/A5 |
| C8 | 手写 base64 长度与帧解析 | `lib.rs:1640-1744` | `encoding/base64`、`encoding/json` |
| C9 | `sha2` 内容摘要 | `explainer_artifact.rs:39`、`:135-148` | `crypto/sha256` |
| C10 | 手写 UTC 时间戳 / `civil_from_days` | `diagnostics.rs:307-353` | `time.Now().UTC().Format(...)`，格式与 `DIAGNOSTIC_LOGS.md` 的行格式对齐 |
| C11 | `winapi` Job Object 绑定 | `lib.rs:2100-2170` | `golang.org/x/sys/windows`（能力必须存在，见 A9） |
| C12 | WebDriver 驱动通道（`tauri-driver` 已排除，自有 W3C 客户端） | `DESKTOP_VERIFICATION.md §3` | 取决于 MyGo 是否暴露 WebDriver 兼容端口；见 §8 R2 风险 |

### 3.4 D 类：无需保留的历史兼容

| # | 兼容物 | 现状锚点 | 裁定 |
| --- | --- | --- | --- |
| D1 | `BackendStatus` 里 `port` / `port_in_use` / `command` / `cwd` / `last_health_error` 的**真实语义** | `lib.rs:2771-2773`（注释明写「仅为前端字段兼容」） | 语义不实现；**键必须仍输出**（TS 声明了它们，`LocalServiceDiagnostics.tsx` 会读）。固定值见 §5.3 |
| D2 | `check_backend_health(port)` 的 `port` 参数 | `lib.rs:2679-2685`（`let _ = port`） | 参数保留、必须忽略（TS 传了它） |
| D3 | `~/.zhifan/window-state.json` v1（无版本标签、四字段皆为设备像素） | `lib.rs:204-211`、`lib.rs:1038-1039` | 见 F1；若裁决为「必须跨版本」，则保留读取分支，否则不实现 |
| D4 | 旧版遗留在 exe 同目录的 `desktop-startup.log` | `DIAGNOSTIC_LOGS.md §5` | 不处理（已声明为非目标） |
| D5 | `APPDATA/zhifan` 旧数据根探测 | `database.py:88-93` | 属后端，不动；宿主不得据它改路径 |
| D6 | 启动前诊断事件缓冲（`app_log_dir()` 之前） | `diagnostics.rs:543-582` | Go 可在第一条事件前解析目录，因此不需要该缓冲 |
| D7 | `VITE_DEV_BACKEND_URL` 开发旁路 | `dev-backend.ts:13-29` | 开发专用，不是宿主职责；MyGo 开发循环定了再决定去留 |
| D8 | 浏览器构建的后备分支 | `desktop-api.ts:115-141`、`:342-356` | **不是**历史兼容，是 B11；不得顺手删除 |

### 3.5 E 类：无产品价值的复杂实现（只保不变量）

| # | 实现 | 规模/锚点 | 裁定 |
| --- | --- | --- | --- |
| E1 | 窗口几何持久化子系统：v2 混合单位、monitor 枚举、工作区扣除非客户区、标题栏可见性、防抖 + temp+rename、panic 兜底 | `lib.rs:192-1417`（**1226 行**）、`lib.rs:3284-3882`（**599 行**测试） | 不搬算法。保 B4/B5 的效果 + 「读取永不创建文件」。用 MyGo 自带窗口状态；没有则最小实现（尺寸 + 最大化 + 单屏落点）。跨版本保留见 F1 |
| E2 | 退出链路去重（`AtomicBool` + 两处 `ExitRequested` 归并） | `lib.rs:177-190` | 不搬。该机制只为绕开 Tauri 报告两次；Go 的退出路径是自己写的 |
| E3 | `explainer_html.rs` 手写 HTML 词法器（430 行） | `explainer_html.rs:39-409` | 不逐行搬。可用 `golang.org/x/net/html` 词法器 + 同一份白名单规则，但**规则集与拒绝集必须由同一批断言钉住**（现锚点 `tests/explainer_html_guard.rs`、`tests/real_template_fixture.rs`） |
| E4 | Windows 挂起-恢复竞态处理（`CREATE_SUSPENDED` → 分配 job → `ResumeThread`） | `lib.rs:2173-2258` | 不搬实现。A9 的不变量不变；Go 用 `SysProcAttr` + job 分配，必须验证「spawn 到 assign 之间」不产生孤儿 |
| E5 | 手写帧解析与 base64 长度数学 | `lib.rs:1640-1744` | 不搬，用标准库（C8） |
| E6 | `reqwest` 依赖 | `Cargo.toml:21`，全仓 0 处引用 | 直接删除，无替代 |

### 3.6 F 类：需产品负责人裁决

只列真正需要产品判断的三项。其余技术选择已在本文件定下（§3.7）。

| # | 问题 | 为什么必须裁决 | 建议 |
| --- | --- | --- | --- |
| F1 | 窗口几何是否必须**跨版本保留**（含读 v1 无版本标签文件）？ | 决定 E1 要不要写等价实现：保留 = 需要 monitor/DPI/工作区全套；不保留 = 只需「重开时尺寸合理」。用户能感知 | 保留「尺寸 + 最大化」，放弃跨屏精确落点与 v1 文件读取；升版本时一次性重置几何可接受 |
| F2 | Linux / macOS 是否进入**发布**矩阵？ | 现状：Windows 是发布目标；Linux 已可本机原生 dev 验证（`go tool mygo dev` + `mygo-automation`，`DEVELOPMENT_ENVIRONMENT.md`；历史 Windows-first 验证见 `DESKTOP_VERIFICATION.md §3`），macOS 未验证。若 Linux 要发布，A9（进程组）、C5（日志目录）、C3（OS 打开）都要有 Linux 实现与真机验收 | 发布矩阵仍只有 Windows；Linux 保持「可构建 + 原生 dev 可验证」档，不作为发布承诺 |
| F3 | 用户可见的诊断日志目录是否保持 `com.zhifan.desktop` 标识？ | `DIAGNOSTIC_LOGS.md §2` 已把三个平台的绝对路径写给用户与支持人员；改标识 = 已发布的支持说明失效 | 保持标识不变（`%LOCALAPPDATA%\com.zhifan.desktop\logs`），即使宿主改名 |

### 3.7 本文件已定下的技术选择（不推给用户）

| 选择 | 结论 | 依据 |
| --- | --- | --- |
| 命令名是否改 | 不改。12 个名字就是绑定键 | 前端调用面不变（§5） |
| 键名大小写 | 逐命令按**现有实际输出**，不统一（§5.3） | 不得改 TS 类型语义 |
| 错误形态 | 三形态：结构化 `{code,message}` / 字符串 / 无错误（§5.4） | `transport.ts:200-221`、`desktop-api.ts:295-306` 的读取方式 |
| 挂起表实现 | channel，不用 condvar | A4/A5 只需语义 |
| 预览校验器 | 允许换 `x/net/html`，规则集不变 | A12 是不变量，词法器不是 |
| 是否保留 `stop_backend` | 保留。当前无产品调用点，但它是「用户可停后端」的发布能力入口 | B 类 + `DESKTOP_IPC_PROTOCOL.md §8` 白名单 |
| 诊断事件缓冲 | 不实现 | D6 |

## 4. IPC 不变量清单（引自 FROZEN 协议，逐条裁定）

来源：[DESKTOP_IPC_PROTOCOL.md](DESKTOP_IPC_PROTOCOL.md)。**本文件不修改协议**；下表只记录 Go 宿主是否沿用，
以及「变化」项为什么不是协议变更。下表「协议出处」列的 `§N` **均指该文件的小节**，不是本文件的小节。

| # | 不变量 | 协议出处 | 裁定 | Go 侧落实 |
| --- | --- | --- | --- | --- |
| N1 | `ready` 握手：worker 初始化完成后先发 `ready`，收到前不接受业务请求 | §3、§4.1 | **沿用** | 同一 30 s 预算（`lib.rs:18`），同一 `protocol == 1` 校验 |
| N2 | `id` 关联：唯一字符串，由调用方（前端）生成 | §4.2 表 | **沿用** | 生成者仍是 `desktop-api.ts:69-86`；宿主只消费，不重编号 |
| N3 | 并发乱序：多条请求可同时在飞，结果按 `id` 配对 | §5 | **沿用** | 每请求一个 channel，`id` 索引 |
| N4 | 取消与超时：`AbortSignal` → `ipc_cancel` → 立即以 `IPC_CANCELLED` 完成；硬超时回 `IPC_TIMEOUT` 并尽力通知 worker | §4.5、§5 | **沿用** | 顺序不变：先完成本侧，再发 `cancel` 帧（`lib.rs:2058-2059`、`:2035-2049`） |
| N5 | 代次隔离：一个 worker 一代一套桥；旧代 EOF 不影响新代 | §5（隐含于「恰好完成一次」） | **沿用** | 每代独立实例（A11） |
| N6 | 迟到响应：请求已完成后再到的 `result`/`error` 必须丢弃 | §5「以第一次完成为准」 | **沿用** | `complete_pending` 的单次写入语义（`lib.rs:1784-1790`） |
| N7 | 协议错误 vs 业务错误：4xx/5xx 走 `result`，`error` 只用于协议层 | §4.3、§4.4 | **沿用** | 业务状态码原样透传，不得在宿主侧改写为协议错误 |
| N8 | 单帧 32 MiB；超限由 worker 以退出码 3 退出（宿主本地先拒，避免触发它） | §3 | **沿用** | A2 |
| N9 | 唯一终态：result / error / 超时 / 进程退出 / 前端取消，五者恰一 | §5 | **沿用** | A4 |
| N10 | 写提交与取消语义：已 COMMIT 的保持提交，未 COMMIT 的不得提交；abandon 旗标与提交边界**唯一所有者是 Python** | §4.5、`ARCHITECTURE_CONTRACT.md §9.3` | **沿用，且宿主侧范围收窄** | 宿主只保证 N4 的顺序；**不得**在宿主加补偿写、回滚或第二次写。「Rust 已答 → worker 读到 cancel」之间那几毫秒窗口不可由宿主收紧（`DESKTOP_IPC_PROTOCOL.md §4.5` 末段） |
| N11 | `path` 前缀由宿主与 worker 双方校验 | §8 | **沿用** | A1 |
| N12 | capability 只对 `main` 窗口开放；不提供任意命令执行入口 | §8 | **变化** | MyGo 的权限模型取代 Tauri capability（C2）。**不变量**：不得因为迁移而出现可被渲染进程传入目标的通用执行/打开入口 |

**该协议治理变更已由 #638 完成**（2026-12-10）：§8 已按实现同步，改成三层——不变量（§8.1）、
权威枚举（§8.2，11 条命令 + 第 12 条 `set_window_title` 豁免）、变更记录（§8.3）；新增的 5 条
（诊断 2 + 前端事件 2 + 预览 1）由 `DIAGNOSTIC_LOGS.md` 与 `EXPLAINER_HTML_EXPORT.md` 定义，现已收录。
现行注册点是 `desktop/main.go:79` 的 `mygo.BindAs("Desktop", &DesktopService{})`，绑定的是
`desktop/service.go`、`desktop/service_stubs_desktop.go`、`desktop/service_stubs_worker.go` 的导出方法。
**N11/N12 的不变量不变**：`path` 仍由宿主与 worker 双方各自校验，仍不提供可被渲染进程
传入目标的通用执行/打开入口。

## 5. 绑定契约表

### 5.1 通则

- **B1** 绑定键 = 现有命令名，共 12 条（§1.1）。改名即破坏 `desktop-api.ts`，禁止。
- **B2** 参数对象的键名沿用 Tauri 的形态（`id` / `request` / `port` / `ok` / `requests` / `html`），
  映射在绑定层做一次，`desktop-api.ts` 不改。
- **B3** 返回值键名**逐命令**沿用现有实际 JSON 形态（`ipc_send` 是 camelCase，`get_backend_status` 与
  `get_diagnostic_log_info` 是 snake_case）。TS 类型是权威；现状与 TS 不一致的按 §5.3 修正。
- **B4** 错误形态三选一，见 §5.4。宿主不得把字符串错误改成对象错误（反之亦然）：前端按形态解析。
- **B5** 数组字段必须输出 `[]` 而非 `null`（Go 的 nil slice 会 marshal 成 `null`，TS 侧 `.length` / `.map`
  会抛）。涉及 `recent_logs`、`files`。

### 5.2 12 条绑定

| # | 命令 | TS 入口 | Go 方法 | 入参 | 出参 | 错误 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `ipc_send` | `desktop-api.ts:83-86` | `(*Host) IPCSend` | `id string`, `req IPCRequest` | `IPCResponse` | 对象 `{code,message}` |
| 2 | `ipc_cancel` | `desktop-api.ts:88-90` | `(*Host) IPCCancel` | `id string` | — | 恒成功（`lib.rs:2698-2701`） |
| 3 | `start_backend` | `desktop-api.ts:104-113` | `(*Host) StartBackend` | — | `string`（`"Backend started"` / `"Backend already running"` / `"Backend starting"`） | 字符串 |
| 4 | `stop_backend` | `desktop-api.ts`（定义无调用点） | `(*Host) StopBackend` | — | `string`（`"Backend stopped"` / `"Backend already stopped"`） | 字符串 |
| 5 | `get_backend_status` | `desktop-api.ts:115-141` | `(*Host) BackendStatus` | — | `BackendStatus` | 字符串 |
| 6 | `check_backend_health` | `desktop-api.ts:342-356` | `(*Host) CheckBackendHealth` | `port uint16`（**忽略**，D2） | `bool` | 字符串（现状只返回 `Ok`） |
| 7 | `get_diagnostic_log_info` | `desktop-api.ts:170-179` | `(*Host) DiagnosticLogInfo` | — | `DiagnosticLogInfo` | 字符串 |
| 8 | `clear_diagnostic_logs` | `desktop-api.ts:181-186` | `(*Host) ClearDiagnosticLogs` | — | `int`（删除的文件数） | 字符串 |
| 9 | `record_frontend_workspace_visible` | `desktop-api.ts:200-204` | `(*Host) RecordFrontendWorkspaceVisible` | — | — | 无（永不失败，`lib.rs:2845-2848`） |
| 10 | `record_frontend_settled` | `desktop-api.ts:217-229` | `(*Host) RecordFrontendSettled` | `ok bool`, `requests int` | — | 无（永不失败，`lib.rs:2857-2860`） |
| 11 | `open_generated_html_preview` | `desktop-api.ts:323-338` | `(*Host) OpenGeneratedHTMLPreview` | `html string` | `GeneratedHTMLPreview` | 对象 `{code,message}` |
| 12 | 窗口标题（`core:window:allow-set-title`） | `desktop-api.ts:98-102` | `(*Host) SetWindowTitle` | `title string` | — | 字符串（调用方吞掉，`window-title.ts:40-42`） |

### 5.3 Go 类型与 TS 类型一一对应

```go
package host

// 1. ipc_send —— 键名 camelCase（Rust 侧 #[serde(rename_all="camelCase")]，lib.rs:1528/1535/1547）
type IPCRequest struct {
	Method    string            `json:"method"`
	Path      string            `json:"path"`
	Query     map[string]string `json:"query,omitempty"`
	JSON      json.RawMessage   `json:"json,omitempty"`
	Form      *IPCForm          `json:"form,omitempty"`
	TimeoutMS *uint64           `json:"timeoutMs,omitempty"`
}

type IPCForm struct {
	Fields map[string]string `json:"fields,omitempty"`
	File   *IPCFile          `json:"file,omitempty"`
}

type IPCFile struct {
	Name        string  `json:"name"`
	ContentType *string `json:"contentType,omitempty"`
	Base64      string  `json:"base64"`
}

type IPCResponse struct {
	Status      uint16 `json:"status"`
	ContentType string `json:"contentType"`
	Body        string `json:"body"`
	Encoding    string `json:"encoding,omitempty"` // 仅 "base64"
}

// 5. get_backend_status —— 键名 snake_case（现状为手写 json! 字面量，lib.rs:2775-2790）
type BackendStatus struct {
	Running             bool     `json:"running"`
	Healthy             bool     `json:"healthy"`
	HasChild            bool     `json:"has_child"`
	ControlledByDesktop bool     `json:"controlled_by_desktop"`
	Port                uint16   `json:"port"`       // D1：仅为字段兼容
	PortInUse           bool     `json:"port_in_use"` // D1：等于 healthy
	Status              string   `json:"status"`     // running|starting|stopped|error
	Message             *string  `json:"message"`
	RecentLogs          []string `json:"recent_logs"` // B5：必须 [] 不是 null
	LastError           *string  `json:"last_error"`
	LastHealthError     *string  `json:"last_health_error"` // D1
	LastExitCode        *int32   `json:"last_exit_code"`
	Command             *string  `json:"command"` // D1
	Cwd                 *string  `json:"cwd"`     // D1
}

// 7/8. 诊断 —— 键名 snake_case（Rust 结构无 rename，lib.rs:2798-2808）
type DiagnosticLogFile struct {
	Name  string `json:"name"`
	Bytes uint64 `json:"bytes"`
}

type DiagnosticLogInfo struct {
	Directory       string              `json:"directory"`
	FileName        string              `json:"file_name"`
	MaxFileBytes    uint64              `json:"max_file_bytes"`
	MaxRotatedFiles int                 `json:"max_rotated_files"`
	MaxTotalBytes   uint64              `json:"max_total_bytes"`
	Files           []DiagnosticLogFile `json:"files"` // B5
	TotalBytes      uint64              `json:"total_bytes"`
}

// 11. 预览 —— 键名 camelCase（以 TS 为权威，见下方偏差）
type GeneratedHTMLPreview struct {
	FileName string `json:"fileName"`
	Bytes    int    `json:"bytes"`
}
```

| TS 类型 | 出处 | Go 类型 | 对应说明 |
| --- | --- | --- | --- |
| `BackendStatus` | `desktop-api.ts:16-31` | `host.BackendStatus` | 14 字段逐一对齐，键名同 snake_case |
| `IpcFilePayload` | `desktop-api.ts:33-37` | `host.IPCFile` | `contentType` 可空 |
| `IpcRequestPayload` | `desktop-api.ts:39-46` | `host.IPCRequest` | `method` 是 5 值联合；**PATCH 必须保留**（worker 接受，`ipc_worker.py:45-46`；协议 §4.2 表格未列，按实现不按表格缺项删） |
| `IpcResult` | `desktop-api.ts:48-53` | `host.IPCResponse` | `encoding?: 'base64'` |
| `IpcCall` | `desktop-api.ts:55-58` | 绑定层产物 | `id` 由前端生成，Go 不返回 |
| `DiagnosticLogFile` | `desktop-api.ts:143-146` | `host.DiagnosticLogFile` | — |
| `DiagnosticLogInfo` | `desktop-api.ts:154-162` | `host.DiagnosticLogInfo` | 键名同 snake_case（与 Rust 一致） |
| `GeneratedHtmlPreview` | `desktop-api.ts:235-238` | `host.GeneratedHTMLPreview` | **见偏差 1** |
| `GeneratedHtmlPreviewErrorCode` | `desktop-api.ts:247-254` | `host.PreviewErrorCode` 常量集 | 5 个码逐字相同 |
| `GeneratedHtmlPreviewFailure` | `desktop-api.ts:263-271` | 错误对象 `{code,message}` | `toPreviewFailure` 按此解析（`:295-306`） |
| `MAX_GENERATED_HTML_BYTES` | `desktop-api.ts:278` | `host.MaxArtifactBytes` | 4 MiB；Rust 仍是权威（`explainer_artifact.rs:52`） |

**偏差 1（必须在 M2 修正，不得改 TS）**：`GeneratedHtmlPreview` 在 Rust 侧没有
`#[serde(rename_all = "camelCase")]`（`lib.rs:2875-2879`），实际输出 `file_name`；TS 声明 `fileName`
（`desktop-api.ts:235-238`）并被 `explainer-export.ts:96` 读取。桌面构建下 `fileName` 目前是
`undefined`——因为 `exportExplainerHtml` 尚无页面调用点（§2.7），这个缺陷没被暴露。
Go 宿主必须输出 `fileName`（TS 是权威），并把这条作为 M2 的验收点。

### 5.4 错误语义

| 形态 | 命令 | 前端如何读 | 要求 |
| --- | --- | --- | --- |
| 结构化对象 `{code,message}` | `ipc_send` | `transport.ts:206-219`：`code === 'IPC_CANCELLED'` → 取消；否则按 `IPC_ERROR_MESSAGES` 映射 | 可能到达前端的码共 8 个：协议层 6 个（`DESKTOP_IPC_PROTOCOL.md §4.4`）+ 宿主 2 个（`BACKEND_EXITED`、`BACKEND_START_FAILED`）。其中 6 个有文案映射（`transport.ts:182-189`），`IPC_CANCELLED` 单独转取消（`:206-210`），`IPC_INVALID_FRAME` 无映射、回落 `message`（`:211-215`）。宿主**不得新增码**：未知码只会原样显示 message（`lib.rs:1618`、`:1837`、`:1854`、`:1938`、`:1946`、`:1963-1980`） |
| 结构化对象 `{code,message}` | `open_generated_html_preview` | `desktop-api.ts:295-306` | 5 个码（E9）；未知码回落 `EXPLAINER_PREVIEW_UNAVAILABLE` |
| 字符串 | `start_backend` / `stop_backend` / `get_backend_status` / `check_backend_health` / `get_diagnostic_log_info` / `clear_diagnostic_logs` / 窗口标题 | `transport.ts:200-202`（字符串直接变 `Error`） | 文案沿用现有中文/英文文案，不新增泄漏路径的错误细节 |
| 无错误 | `record_frontend_workspace_visible` / `record_frontend_settled` / `ipc_cancel` | 直接 `void` | 命令不得失败；前端也做了 `.catch(() => undefined)`（`desktop-api.ts:200-204`、`:217-229`） |

## 6. 数据目录与 SQLite 路径

### 6.1 现状（Rust 侧持有的路径事实）

| 事实 | 现状 | 出处 |
| --- | --- | --- |
| 业务数据根 | `<repo>/data`，**由 Python 计算**，Rust 从不参与 | `database.py:18-38` |
| SQLite | `<data>/index/zhifan.sqlite3` | `database.py:41-42` |
| 空库防线 | `guard_missing_database_startup`，**只在 `ZHIFAN_DESKTOP_MODE=1` 时执行** | `main.py:75-79`、`database.py:253-291` |
| 该 env 由谁设 | 宿主（`lib.rs:2431`） | — |
| 测试数据根覆盖 | `ZHIFAN_IPC_DATA_DIR` 必须绝对路径且不得指向仓库 `data/` | `database.py:26-37` |
| 后端目录解析 | 沿 exe / cwd 祖先找 `backend/app/main.py` | `lib.rs:1422-1447` |
| Python 解释器 | `ZHIFAN_PYTHON_PATH` → `.portable-python` → debug 的 `.venv` | `lib.rs:1449-1482` |
| 窗口状态 | `~/.zhifan/window-state.json` | `lib.rs:202-203`、`:419-421` |
| 桌面配置 | `~/.zhifan/config.json`（Python 拥有） | `lib.rs:196-198` |
| 诊断日志 | `app_log_dir()` = `%LOCALAPPDATA%\com.zhifan.desktop\logs` | `lib.rs:2810-2814`、`DIAGNOSTIC_LOGS.md §2` |
| 图解预览 | `app_cache_dir()/explainer-preview` | `lib.rs:2903-2908`、`explainer_artifact.rs:44` |

### 6.2 目标（Go/MyGo 侧）

| 事实 | 目标 | 理由 |
| --- | --- | --- |
| 业务数据根 | **仍由 Python 计算，宿主不计算、不覆盖、不预创建** | `database.py:25` 用 `__file__`，与 cwd 无关；宿主一旦自行推导就会与后端分叉 |
| `ZHIFAN_DESKTOP_MODE=1` | 必须继续注入 | A18：漏掉即关闭空库防线 |
| `ZHIFAN_IPC_DATA_DIR` | 除测试外不得设置 | `database.py:26-37` |
| worker cwd | backend 目录（协议 §6） | `-m app.ipc_worker` 的模块解析需要 |
| `<data>/index`、`<data>/documents` 等 | 宿主**不得** `mkdir`；由 `ensure_storage_dirs`（`database.py:45-51`）在启动路径创建 | 宿主预创建会绕过「缺库检测」的判定前提 |
| 诊断日志 | 目录标识保持 `com.zhifan.desktop`（F3 待裁决） | 已发布的支持说明 |
| 窗口状态 | MyGo 自己的位置；若 F1 裁决为「保留」，读 `~/.zhifan/window-state.json` | E1 |

### 6.3 「不得因路径变化静默创建空库」的落实办法

这是本文件最容易被绕过的一条，所以拆成可检查的四条：

1. **后端目录相对深度是不变量。** 数据根 = `backend/app/storage/database.py` 的 `parents[3]`
   （`database.py:25`）。把后端目录搬到别处（内嵌、解包到临时目录、换安装层级）会**静默换掉数据根**。
   M2 若要改后端目录，必须同时改这条推导规则并给出迁移路径，不能只改 cwd。
2. **空库防线必须真的跑。** 它挂在 `init_app_state → _initialize_startup_database`（`main.py:82-86`），
   而 `init_app_state` 由 worker 直接调用（`ipc_worker.py:477`，因为 ASGITransport 不跑 lifespan）。
   宿主的责任只有一件事：注入 `ZHIFAN_DESKTOP_MODE=1`。**验收方式**：删掉 `data/index/zhifan.sqlite3`
   后启动，必须失败并给出「拒绝新建空库」的文案，而不是出现一个新库。
3. **宿主不得预创建数据目录**（见 §6.2）。预创建会让第 2 条的扫描前提失效。
4. **宿主不得设置 `ZHIFAN_IPC_DATA_DIR`**（测试轨道除外，且由测试自己设）。

M2 的验收脚本必须覆盖第 2 条：这是唯一能区分「路径错了」与「用户是新用户」的机制。

## 7. 退役清单（按删除顺序分组）

前提：**Go 侧同名命令已接线并通过真机验证**，才允许删该组的 Rust 实现。顺序即依赖顺序。

### R0 可立即删除（零风险）

| 目标 | 出处 | 风险 |
| --- | --- | --- |
| `reqwest` 依赖 | `Cargo.toml:21`（全仓 0 处引用） | 无 |
| `tauri-plugin-process` | `Cargo.toml:18`、`lib.rs:3011`（TS 从不 import） | 低：若 M2 想用它的 exit 语义，先别删 |

### R1 宿主实现（M2 绑定完成后）

按此顺序，前一项验证通过再动下一项：

| 序 | 目标 | 规模 | 风险与前置 |
| --- | --- | --- | --- |
| 1 | `src/tests/explainer_html_guard.rs`、`src/tests/real_template_fixture.rs`、`src/tests/fixtures/` | 219 + 夹具 | 中：这是 A12 白名单规则的唯一可执行规范，**先在 Go 侧重建同批断言** |
| 2 | `explainer_html.rs` + `explainer_artifact.rs` | 763 | 中：A12 全部不变量在此；先跑通 Go 版本的正/负例 |
| 3 | `src/tests/generated_html_preview.rs`、`src/tests/log_lifecycle.rs`、`src/tests/ipc_generation.rs`、`src/tests/cases.rs` | 2425 | 高：进程生命周期/日志轮转/代次隔离的可执行规范全在这里，删前必须在 Go 侧等价重建 |
| 4 | `diagnostics.rs` | 610 | 中：A13/A14 |
| 5 | `lib.rs`（含 679 行内联测试）、`main.rs`、`build.rs` | 3891 | 高：删到这里说明 12 条命令全部迁完 |
| 6 | `Cargo.toml`、`Cargo.lock`、`tauri.conf.json`、`capabilities/`、`icons/` | — | 中：`tauri.conf.json` 里的窗口配置要已被 MyGo 等价配置替代（B4） |

**不要提前删**：R1 第 3 组是唯一覆盖「代次隔离 / 恰好一次 / 日志轮转」的测试。删早一天，M3 就没有
回归网。

### R2 CI 与脚本（随 R1 同步）

| 目标 | 出处 | 风险 |
| --- | --- | --- |
| `architecture-gate.yml` 的 `tauri` job | `.github/workflows/architecture-gate.yml:289-385` | 中：删掉即少一条 Rust 门禁；Go 侧必须有替代的 heavy 轨道 |
| `scripts/verify.sh` 的 tauri 轨道 | `scripts/verify.sh:455-458`、`:528`、`:566`、`:595`、`:622`、`:659`、`:747`、`:868-870`、`:905` | 中：`tauri_checks` 是唯一跑 Rust 测试的入口 |
| `scripts/plan-verification.py` 的 Tauri 改动面 | `scripts/plan-verification.py:285-297` | 低：换成 Go 路径前缀 |
| `scripts/check_version_consistency.py` 的 Cargo/tauri.conf 校验 | `scripts/check_version_consistency.py:21-23`、`:151-170` | 低 |
| `scripts/package_windows_portable.ps1` 的 cargo/tauri 构建段 | `scripts/package_windows_portable.ps1:357-361`、`:385`、`:435-437` | 高：这是正式发布包的唯一构建入口 |
| `scripts/dev-desktop.ps1` | 全文（`tauri dev` 封装） | 低 |
| `scripts/verification-evidence.py` 的 `tauri_checks` | `scripts/verification-evidence.py:28` | 低 |
| `scripts/verify-desktop-cua.py` 的 `tauri.localhost` URL 判定 | `scripts/verify-desktop-cua.py:1077` | 中：Windows 真机验收会失效（见 C12） |

### R3 文档（随 R1 同步，需要治理流程）

| 目标 | 状态 | 处理 |
| --- | --- | --- |
| `DESKTOP_IPC_PROTOCOL.md` | FROZEN | §8 已按 #638 治理元变更（2026-12-10）同步：不变量 + 11 条权属枚举 + 变更记录；§3–§7、§9、§10 与 `protocol: 1` 未动。随后又做一次措辞同步：§2/§3/§4.2/§5/§7/§10 叙述里的「Rust/Tauri」改为「宿主（MyGo/Go 桌面壳）」，帧格式、超时、取消语义与 `protocol: 1` 仍未动 |
| `DESKTOP_VERIFICATION.md` | ACTIVE | §3/§4 的驱动通道整章重写；§10 已知限制重列 |
| `DIAGNOSTIC_LOGS.md` | ACTIVE | §2 路径表按 F3 裁决更新；§6 的实现位置改指 Go |
| `EXPLAINER_HTML_EXPORT.md` | ACTIVE | 边界不变；实现位置改指 Go |
| `ARCHITECTURE_CONTRACT.md` | ACTIVE | `:92`、`:112`、`:113`、`:384`、`:394`、§9.1/§9.3 的「Rust」改「宿主」 |
| `ARCHITECTURE_GATE.md` | ACTIVE | G9 的禁止对象改为 MyGo 绑定包名 |
| `docs/README.md` | ACTIVE | 映射表两行（桌面验证、IPC 协议） |
| 本文件 | — | 退役完成后转 `ARCHIVED`，或并入 ARCHITECTURE_CONTRACT §9 |

### R4 前端（最后）

| 目标 | 出处 | 风险 |
| --- | --- | --- |
| `isTauri` 探测 | `desktop-api.ts:14` | 低：G9 保证只改一个文件 |
| `invoke` 薄封装 + `@tauri-apps/api/core` 动态 import | `desktop-api.ts:60-67` | 低 |
| `setWindowTitle` + `@tauri-apps/api/window` | `desktop-api.ts:98-102` | 低 |
| `@tauri-apps/*` 依赖、`tauri` devDependency、`npm run tauri` 脚本 | `frontend/package.json` | 中：`beforeBuildCommand`/`beforeDevCommand` 的等价物要在 MyGo 侧存在 |

## 8. 验收口径（本文件自身）

| 检查 | 命令 | 通过标准 |
| --- | --- | --- |
| 命令计数与覆盖 | `grep -n "tauri::command" -A2 frontend/src-tauri/src/lib.rs \| grep -c "tauri::command"` | 输出 `11`；§5.2 覆盖 11 + 窗口标题 = 12 |
| 文档链接/引用 | `python3 scripts/check_docs_links.py` | 退出码 0 |
| 引用行号仍有效 | 抽查 §2 每张表的 `文件:行号` | 指向的符号与描述一致 |

本文件不跑产品测试套件：它只裁定宿主职责与绑定形状，不改代码。任何「行为已等价」的结论必须在
M 阶段用 [DESKTOP_VERIFICATION.md](DESKTOP_VERIFICATION.md) 的真实运行证明，不能用本文件的表格代替。
