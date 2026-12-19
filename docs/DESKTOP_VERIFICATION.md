# 桌面应用验证

状态：`ACTIVE`。本文件是「桌面真实应用验证」的唯一权威：能力边界、产物分档、隔离与证据标准、
三类测试的界线、CI 策略与已知限制。操作步骤在
[`.claude/skills/verify-zhifan-desktop/SKILL.md`](../.claude/skills/verify-zhifan-desktop/SKILL.md)，
旅程清单在其 [功能地图](../.claude/skills/verify-zhifan-desktop/features/README.md)。
门禁选择规则仍只在 [TEST_GATE](TEST_GATE.md)。

## 1. 为什么需要它

产品只有在桌面壳里才算交付：桌面走
`React → window.mygo.call → Go 绑定（Desktop.*）→ NDJSON → Python worker → FastAPI`，
不启动 uvicorn、不绑业务端口。浏览器验收（[`.claude/skills/verify/SKILL.md`](../.claude/skills/verify/SKILL.md)）
证明的是 HTTP 传输下的同一套行为，它看不到壳、绑定与 IPC 这一段。

本文件要回答的三个问题：

1. 代码测试与 CI 全绿，桌面应用点下去对不对？
2. 手动打包 + 安装 + 点一遍的成本高到没人愿意每次做，怎么降到分钟级？
3. 用户报「装好的应用里不对」时，有没有可复现的证据？

## 2. 现有能力审计

2026-12-09 在 `migration/mygo@6e2d1d34` 上盘点（只描述覆盖范围，不重复门禁规则）：

| 层 | 位置 | 证明什么 | 不证明什么 |
| --- | --- | --- | --- |
| 后端单测/契约 | `backend/tests/` | 服务、存储、迁移、错误映射 | 用户能不能在界面上做到 |
| IPC 协议 | `backend/tests/test_ipc_worker.py`、`test_ipc_journey.py` | 真子进程、真 stdin/stdout 帧、上传、重启后读回 | 窗口、渲染、Go 绑定接线、用户动作 |
| 前端单测 | `frontend/src/**/*.test.tsx` | 组件契约、页面状态机（jsdom） | 真实 WebView 渲染、绑定往返 |
| 桌面 Go 层 | `desktop/**/` 的 `_test.go`、`scripts/verify.sh` 的 desktop 轨道 | 窗口状态读写、诊断日志、worker 解析、端口与退出 | 窗口里的用户路径 |
| 浏览器旅程 | `.claude/skills/verify/scripts/drive-browser.mjs` 等 | HTTP 传输下的真实用户路径 | 桌面壳、绑定、打包 |
| 构建 | `scripts/verify.sh` 的 desktop 构建 | 二进制能产出、`go vet` 干净 | 二进制跑起来对不对 |
| 教练评测脚手架 | `scripts/run_coach_evals.py` | 语料与指标契约、运行计划 | 默认不产生真实调用 |
| LLM smoke | [`LLM_SMOKE_TEST.md`](LLM_SMOKE_TEST.md) | 手动真实 Provider 路径 | 不在 CI，不给质量结论 |

盘出来的缺口与本轮处置：

| 缺口 | 影响 | 处置 |
| --- | --- | --- |
| 旧驱动绑在 Tauri 宿主上（WebKitWebDriver / msedgedriver / UIA） | 宿主换成 MyGo 后整条通道失效，且都没有「页面在真实宿主里能不能拿到数据」的判据 | 换成 `mygo-automation`（§3） |
| 多次运行共用 HOME/数据根 | 两次运行互相污染，无法并行 | 每轮一个舞台 + 每轮 session/socket/profile（§5） |
| 「构建产出但没跑起来」无法在交付前发现 | 测试通过 ≠ 可用 | 发布档必须显式失败（§4、§8） |
| 真实模型教学质量无自动化评估 | 质量只能人工抽样 | 与确定性验证分开（§6） |

## 3. 结论：怎么驱动桌面应用

**采用 `mygo-automation`**：宿主链接 MyGo 的自动化插件（`desktop/automation_e2e.go`，build tag `e2e`），
在 `MYGO_AUTOMATION` 命名的 Unix domain socket 上监听；`mygo-automation` 客户端一条请求一行 JSON。

它给的三件事正好覆盖桌面这一段：

| 方法 | 用途 | 边界 |
| --- | --- | --- |
| `windows` | 窗口 `kind`/`title`/`url`/`bounds`/`contentBounds`/`visible`/`focused` | 不读页面内部结构 |
| `eval` | 页面里执行脚本：读 DOM、点控件、填字段、调绑定 | 不读原生元素 |
| `capture` | 截图 | 不是断言 |

官方原文（`go tool mygo-automation skills`）。版本不在这里抄写，以 `desktop/go.mod` 的 pin 为准：
`grep -m1 'egoist/mygo ' desktop/go.mod`。

> A window showing a web page has no tree: `tree` answers `unsupported`, and clients read the page with `eval`.
>
> Native UI windows have elements: `snapshot`, selectors, `press`, input. Page windows have none: `snapshot` and input fail with `unsupported`.

知返的窗口是 `kind=page`（§9 实测），所以 `snapshot` 在本项目永远 `unsupported`：**React 面的元素级覆盖率为 0**，
所有页面断言都是 `eval` 表达式 + 绑定响应 + 只读 SQLite。

旧入口 `scripts/verify-desktop-cua.py` 现在只做两件事：打印「已替换」并以退出码 2 结束（防止陈旧调用静默跑旧通道），
以及保留两条纯判定函数 —— 卡片身份的双形式匹配（`release:unit-1` 与 `release%3Aunit-1`）与今日队列的双向判据
（`_queue_verdict`）。那两条是产品规则，`backend/tests/test_verify_desktop_cua_script.py` 钉着它们；
下一次移植复习旅程时要复用，不能重写。

为什么不用别的：

| 方案 | 结论 | 原因 |
| --- | --- | --- |
| `WebKitWebDriver` + Tauri | **已退役** | 依赖 Tauri 的 `tauri:options` 会话；宿主换成 MyGo 后接不上。历史实测见 §3.1 |
| `msedgedriver` + WebView2 DevTools | **已排除**（2026-12-03 实测） | WebView2 从不打开调试端口（§3.1） |
| `cua-driver` 经 UIA | **已退役** | 只能在 Windows 跑、设不了隔离数据根、没有页内 JS、文本输入要借前台；换成插件后不再需要 |
| Playwright / WebdriverIO | 不采用 | 只认浏览器内核的调试协议，接不到宿主自带的 WebView |
| `mygo dev` + 浏览器 | 只作开发档 | `devUrl` 是 HTTP，资源不内嵌，证明不了发布路径 |

### 3.1 已退役通道的实测事实（历史，保留以免重复踩坑）

这一节记录 2026-12-02 至 12-06 在 Tauri 宿主上的实测结论。它是历史证据，**不再是本项目可执行的通道**。

- `WebKitWebDriver` 可由 `webkitgtk-webdriver` 包提供，无需 root（`apt-get download` + `dpkg -x`）；
  会话创建后 URL 是 `tauri://localhost`，`GET /api/version` 经 IPC 返回 200。
- WSLg 下必须关掉 DMABUF 渲染（`WEBKIT_DISABLE_DMABUF_RENDERER=1`、`LIBGL_ALWAYS_SOFTWARE=1`），否则首帧前退出。
- WebKitGTK 的 `GET /element/{id}/text` 对部分嵌套标题返回空串。
- 一个 `WebKitWebDriver` 进程同一时间只允许一个自动化上下文（所以当时用单实例锁）。
- `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9333` 能让参数进到
  `msedgewebview2.exe` 命令行，**但端口从不 bind**；加强制开关
  `--enable-features=msEdgeDevToolsWdpRemoteDebugging` 结果相同。同版本 Edge 用同一开关 bind 了
  `127.0.0.1:9444`，另一厂商的 Tauri + WebView2 应用也同样不开端口 —— 原因在 WebView2 宿主，不是本仓库。
- UIA 通道能读到真实窗口（2560×1392）、截图像素（256 个不同字节值）、DOM 自己的 `id` 出现在 UIA 行上；
  但 `launch_app` 没有 env 参数，`ZHIFAN_IPC_DATA_DIR` 设不了；`LOCALAPPDATA`/`APPDATA` 覆盖不搬日志也不搬
  WebView2 profile（两者走 known-folder API）；文本输入必须借一次前台。
- 旧通道的关闭判据是四条日志 `window.close_requested` → `app.exit_requested` → `window.destroyed` →
  `process.exit` 齐全。`process.exit` 曾因写在 `App::run` 之后永不可达（`#485` 修）。这套判据属于 Tauri 生命周期，
  换成 MyGo 宿主后**不再适用**：现在的关闭判据是进程退出、没有残留 worker、数据在重启后可读（§8）。


### 3.2 Go 宿主：页内 eval 与启动三段等待口径（#658）

迁移后的宿主（`desktop/`，MyGo + WebView2）窗口是一个 **page 窗口**：`mygo-automation` 没有原生元素可读
（`snapshot` 答 `unsupported`），所有读取与断言都是 `mygo-automation eval` 在页面里执行脚本。因此「怎么等」
就是验证口径本身，写在这里，`desktop/scripts/smoke-windows.ps1` 是它的执行者。

先前的缺陷（#658）：路由表用 `'__TAURI__' in window` 判定宿主形态，而 Go 宿主不注入这个全局，于是桌面窗口
实际跑的是**浏览器路由**，`DesktopPage` / `AppStartupGate` 根本没挂载。这种情况下「工作台出现了」仍然成立
（业务页面照常渲染），却完全没有启动门。所以判据不能是「工作台出现」，必须是**三段按序**：

宿主形态的判定还有第二个坑（#657）：`window.mygo` 由 WebView2 的 document-created 脚本注入，但**不保证**
早于 bundle 的模块求值。真机见过它在模块求值那一刻还是 `undefined`，于是「只算一次的模块常量」把壳固定成
浏览器——`isTauri` 因此改成了调用时求值的 `isDesktopMode()`（`desktop-api.ts`）。路由表同一个道理：现在只有
一个顶层 catch-all，`AppRouteEntry`（`frontend/src/routes/AppRouteEntry.tsx`）在**渲染时**问
`isDesktopMode()`，并在首帧后按 0/16/50/100/250/500 ms 有限重问几次——壳里注入一到就切到桌面路由，浏览器里
答案永远是 `false`（树不变）。不无限轮询：那会在每个浏览器页面上留一个常驻定时器。

| 段 | 判据（页面里的 DOM / 事实） |
| --- | --- |
| 1 启动门 | `[data-testid=desktop-startup-gate][data-state=initializing]` 存在，正文是 `正在准备本地学习空间…` |
| 2 就绪 | 门消失（`[data-testid=workspace-shell]` 出现）且后端真的在答：release 读 `Desktop.GetBackendStatus` 的 `running+healthy`；dev 读窗口自己那条 `GET http://127.0.0.1:8010/health` 返回 200 |
| 3 工作台 | `[data-testid=today-quick-start]` 存在 |

等待方式的三条硬要求：

1. **不要在 shell 里 sleep 轮询。** 一次 `mygo-automation eval` 就是一个新进程，粒度粗到会漏掉门的出现与消失。
   正确做法是在页面里装一个只记状态变化的采样器（`window.__smokeTrace`），等目标出现后一次读回轨迹；轨迹里
   `gate@i -> workbench@j`（`i < j`）就是本次运行真的走过两段，而不是三次独立采样碰巧都对。
2. **只在应用的文档里装。** 窗口先创建、页面后提交，早期 eval 落在 `about:blank` 上，导航一来全部丢失。
   安装前要确认 `location.href` 已经是 `http://127.0.0.1:<devPort>/`（dev）或 `http://mygo.localhost/`（release）；
   轨迹为空说明中途 reload 过，重装再读。
3. **启动门自己有 15s 预算**（`frontend/src/lib/desktop-startup.ts` 的 `START_TIMEOUT_MS`）。dev 档要看见
   「门在等」，就必须在后端**不在**的时候先看到门，再拉起后端，所以 `smoke-windows.ps1 -Mode dev` 自起
   Python（uvicorn，`VITE_DEV_BACKEND_URL` 指向它），失败路径也自停；有别的进程占着 8010 时它直接拒绝运行，
   不拿别人的后端冒充本次序列。

实测（2026-12-09，本机 WSL 后端 + Windows WebView2，两份都是 `host_exit 0`、事后 `workers_after_close 0`）：

```
# -Mode dev
dev_server            started by this run (systemd-run)
sampler               installed at 610ms, page: loading http://127.0.0.1:5173/
stage_gate            {"t":783,"gate":"initializing","shell":false,"desk":false,"text":"正在准备本地学习空间…"}
stage_ready           dev backend /health from the window: 200 {"status":"ok","service":"zhifan-backend","version":"v0.2-alpha.1"}
ready_ms              3880
stage_workspace       {"t":3844,"gate":null,"shell":true,"desk":true,"text":"跳到主要内容 知返 …"}
stage_order           gate@1 -> workbench@2 of 3 recorded states

# -Mode release（宿主自拉起 worker）
stage_gate            {"t":771,"gate":"initializing","shell":false,"desk":false,"text":"正在准备本地学习空间…"}
stage_ready           {"running":true,"healthy":true,"has_child":true,"controlled_by_desktop":true,"port":8010,…}
stage_workspace       {"t":3812,"gate":null,"shell":true,"desk":true,…}
stage_order           gate@1 -> workbench@2 of 3 recorded states
```

### 3.3 发布产物的 CSP：只有 meta，且要在真窗口里证明它拦得住

宿主没有窗口级 CSP 载体（既没有响应头可写，也没有 webview 配置项），所以策略由页面自己带：
`frontend/vite.config.ts` 的 `zhifan-production-csp` 插件**只在 `vite build`** 往 `index.html` 的 head 最前面插
`<meta http-equiv="Content-Security-Policy">`；dev server 一个字节都不注入（HMR 的 inline 引导脚本与 WebSocket
会被同一条策略打断）。限制与「为什么本应用不需要 meta 表达不了的那几条」写在
[KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md) 的「数据与安全」。

证据分两层，都由 `smoke-windows.ps1` 打印：

| 层 | 判据 | 实测 |
| --- | --- | --- |
| 产物 | `dist/index.html` 解 HTML 实体后含全部 8 条指令 | `dist_csp  all 8 directives in dist/index.html` |
| 真窗口 | 在窗口里插入 `<script src="https://example.com/x.js">`，读 `securitypolicyviolation` | `csp_remote_script {"violations":["script-src-elem https://example.com/x.js"],"errored":true,"ran":false,"workspaceAfter":true}` |

断言的是 **`securitypolicyviolation` 事件**（只有策略拦下才会有），不是 onerror：断网时远程脚本同样 `onerror`，
那样证明不了策略在。`ran:false` 与 `workspaceAfter:true` 一起说明「远程脚本没跑，应用还在」。

探针自己能在受策略约束的页面里跑，是因为宿主的 `eval` 走 WebView2 的脚本注入，不受页面 CSP 管
（`mygo` 的 `Page.eval`，与页面内的 `eval()` 不是一回事）；页面里**新建**的 `<script src>` 受，这正是这条证据的边界。

## 4. 三档产物

| 档 | 产物 | 怎么来 | 证明了什么 | 边界 |
| --- | --- | --- | --- | --- |
| 开发模式 | `go tool mygo dev`（Go 增量重启 + Vite HMR） | 纯 Linux：`cd desktop && ZHIFAN_HOST_MODE=dev go tool mygo dev`；WSL：`pwsh.exe -File desktop/scripts/dev.ps1` | 前端改动在真实 WebView 里的手感 | 不证明发布路径（`devUrl` 是 HTTP、资源不内嵌） |
| **未打包构建（默认）** | `desktop/build/zhifan-desktop.exe`（`-tags e2e`） | 驱动自己交叉编译（`go build`，见 `desktop/scripts/verify-windows.ps1`） | 与发布包同一个 host 代码路径、同一条绑定链路、真实 WebView2、可自动化的 socket | 不含 `mygo build` 的内嵌资源、安装器、便携 Python |
| 打包产物 | `mygo build` 的 `-setup-amd64.exe` + 便携目录 | `go tool mygo build`（M6 范围） | 用户实际拿到的东西 | 本 Skill 不跑这一档 |

未打包构建是默认验证对象：它不需要出安装包，却跑同一条 host 代码路径。正式包不由本 Skill 验证。

### 4.1 各层用多久（实测）

2026-12-09 在 WSL（`/home/redpoq/code/wt-mygo-m7`）上单次实测，产物在 `.logs/verify-desktop/`（git 忽略）。

| 用途 | 用哪层 | 命令 | 实测耗时 | 证明了什么 |
| --- | --- | --- | --- | --- |
| 改样式/文案 | Vite dev + 浏览器 | `cd frontend && npm run dev` | 亚秒级 HMR | 页面在真实浏览器里的样子 |
| 前端交互全链路 | 浏览器旅程 | `bash scripts/verify-backend-flow.sh` | 十秒级 | HTTP 传输下的用户路径 |
| 后端判定 | 定向 pytest | `cd backend && .venv/bin/python -m pytest tests/<file>::<test>` | 单函数秒级 | 领域逻辑 |
| **桌面四条旅程全跑** | 未打包构建 + `mygo-automation` | `bash desktop/scripts/verify-windows.sh all` | **49 s**（`go vet` + 交叉编译 1.3 s 热缓存；冷构建另计，单次约 60–90 s） | 真实窗口 + 真实 worker + 隔离数据根 |
| 只跑一条旅程 | 同上，`-ReuseBuild` | `bash desktop/scripts/verify-windows.sh shell -ReuseBuild` | **8–14 s** | 只付场景时间 |
| 发布候选 | 完整打包 | `go tool mygo build` | 分钟级（M6 范围） | 用户实际拿到的东西 |

结论：日常最短闭环仍是前端 dev 与后端 pytest；桌面这一段从「打包 + 手动点」降到「一条命令 10–50 秒」，
首次运行要付一次交叉编译。

### 4.2 Omarchy Windows VM 验收（纯 Linux 主机）

纯 Linux Omarchy 主机不安装 `pwsh.exe`，Windows WebView2 验收通过现有 Omarchy Windows 11 VM（Docker 容器 `omarchy-windows`，`dockurr/windows`，4G / 2 核 / 64G，镜像 `win11`）完成。

| 项 | 事实与边界 |
| --- | --- |
| 生命周期 | 由 `/usr/bin/omarchy-windows-vm` 管理；数据在宿主 `~/.windows`、共享目录 `~/Windows`，经 root 拥有的挂载锚点绑定到容器 `/storage`、`/shared`。不要绕过脚本直接 `docker start`，否则数据会写进锚点并让官方脚本拒绝启动（本轮已修复并保留旧 `~/.windows` 备份） |
| 通道 | Windows 内 `\\host.lan\Data`（即 `\\172.30.0.1\Data`）指向共享目录。`C:\zf\verify\launcher.ps1` 是固定用户级 launcher，只接受 `zhifan-verify/requests/<runId>.json` 中白名单 `journey`、合法 timeoutSeconds、manifest 与请求一致的 nonce，以及 SHA256 匹配的候选包；解压到 `C:\zf\verify\work\<runId>` 后只运行 `C:\zf\verify\verify-windows-vm-journey.ps1`（由 bootstrap 从仓库固定安装，共享包里的同名脚本不会被执行），不执行请求携带的命令行或脚本，不开放新端口，不需要管理员权限。共享目录本身仍属于宿主当前用户信任边界，不用于防御同用户恶意写入。固定 launcher 每轮在 `requests` 目录创建并删除唯一临时文件，刷新 Windows 的 SMB3 目录租约缓存，避免 Linux 侧写入的请求被缓存数分钟 |
| 一次性安装 | 先在 Linux 仓库根执行 `bash scripts/prepare-windows-vm-bootstrap.sh`，把 `bootstrap.ps1`、`launcher.ps1`、`verify-windows-vm-journey.ps1` 复制到共享目录的 `zhifan-verify/bootstrap/`；再登录一次 Windows 桌面执行 `powershell -NoProfile -ExecutionPolicy Bypass -File \\host.lan\Data\zhifan-verify\bootstrap\bootstrap.ps1`（或 `\\172.30.0.1\Data\...`）；它把 launcher 与固定旅程脚本放到 `C:\zf\verify` 并注册当前用户登录启动项。更新 launcher 或旅程脚本后重新执行 bootstrap。`launcher.ready` 是带 Python / WebView2 探测结果的心跳 |
| 登录 | Windows 每次启动停在登录界面，没有修改登录策略或自动登录配置。`verify-windows-vm.sh` 仅在本次启动 VM 时调用本地 noVNC 控制台自动登录（凭据来自 `~/.config/windows/credentials`，不打印、不落日志）；用户已在操作运行中的 VM 时不抢占会话 |
| 入口 | `bash scripts/verify-windows-vm.sh --doctor`（只读检查）、`--dry-run --journey smoke`（只打印计划）、`--journey smoke|business|acceptance`（真实执行） |
| 安全与恢复 | 本地 flock 互斥；仅支持 originally `running` 或 `exited`，其他状态在 preflight 以 `BLOCKED` 结束；运行中但 bind mounts 失效同样 `BLOCKED`；本次启动的 VM 在失败路径也会尝试停止并核对回到 `exited`，原本 running 时不抢占；`--session` 与 `--timeout` 在进入路径/清理前校验；结果必须匹配同一 `runId`、候选 SHA、`journey` 与随机 `nonce`，旧 PASS 不会被复用；只清理本次请求与 stage 目录；`PASS` / `FAIL` / `BLOCKED` / `NOT RUN` 分开 |
| 已覆盖 | `smoke`：release 构建真实 WebView2 窗口、workspace 可见、后端自动启动、**无自动化 socket**、精确停止；`business`：e2e 宿主 + `mygo-automation` 页面与桥、隔离数据目录、`import-batch` 导入 Markdown、笔记创建回读、只读 SQLite 核对、宿主重启后笔记与资料仍在、`provider_calls=0`；`acceptance`：18 项确定性检查（无模型阅读、笔记建改读、跨天复习与重开、教练两轮经过、手动题判定、图解工件/CSP/边界与保留、取消请求、worker 退出与恢复、无模型入口按名 503、`provider_calls=0`、隔离数据根、无残留 worker），路径与判据同 §8.1 |
| 未覆盖 | 固定旅程本身不覆盖安装包/便携 Python/正式发布首次启动（W3 增量结果见 §4.3：W3-1/W3-2/W3-3 PASS，DPI/输入法 `NOT RUN`、真实模型冒烟 `BLOCKED`）；原生文件选择器属 CUA 后续范围；不能用交叉编译成功或 Linux dev 窗口结果冒充 |
| 证据 | `.logs/verify-windows-vm/<runId>/result.json`、`run-meta.json`、`windows/` 下的检查、日志与截图；`--doctor` 不修改 VM、容器或共享目录状态。结果中的 `exitCode` 由固定旅程脚本写入，launcher 不再覆盖为进程退出码空值 |

VM 内 Python 运行时当前来自 `C:\zf\app\python\python.exe`（可用 `ZHIFAN_WIN_PYTHON` 指定），WebView2 来自系统 EdgeWebView 运行时（本机实际检测到 159.0.4402.55）。

### 4.2.1 本轮实跑记录（2026-12-18，候选 8af9d67c）

环境：Omarchy Windows 11 VM（容器 `omarchy-windows` 运行中），WebView2 `159.0.4402.55`，
Windows Python `C:\zf\app\python\python.exe`，无 Provider；候选
`d9db22b9b51222939cfd0ec13d8633d42e2cc6bb`，三份 `run-meta.json` 均为 `dirty=false`。

| 旅程 | 运行 ID | 结果 | 证据 |
| --- | --- | --- | --- |
| `acceptance` | `20261218-220252-2580610` | 18/18 PASS | `.logs/verify-windows-vm/`（`result.json`：无模型阅读/笔记/跨天复习与重启、教练两轮、手动题判定、预览工件与 CSP/边界/保留、取消、worker 退出与 `StartBackend` 恢复、模型门禁 503、`provider_calls=0`、隔离数据根、无残留 worker） |
| `business` | `20261218-222104-2645250` | 15/15 PASS | `.logs/verify-windows-vm/`（页面/桥、Markdown 导入、笔记建读、重启后资料与笔记仍在、`provider_calls=0`、隔离数据） |
| `smoke` | `20261218-222042-2644390` | 7/7 PASS | `.logs/verify-windows-vm/`（release 构建启动、WebView2 窗口与 workspace 可见、后端自动启动、无自动化 socket、干净退出） |

Linux 本机 `bash scripts/verify-linux.sh --desktop`（运行 ID `20261218-222245-2649921`，证据目录
`.logs/verify-backend-flow/`）同时通过：Playwright primary 85/0/0、restart 35/0/0，WebKitGTK
Linux MyGo 历史回读 PASS（开发态 HTTP，不是 Windows 发布路径）。`verify-linux.sh` 另运行 8 组定向
前后端测试并全部通过。

本轮未把早期 VM 瞬态失败算作通过：`acceptance` 曾在杀 worker 后 host socket 拒绝连接
（`20261218-214930-2515753`），也曾在检查 18/18 PASS 时因 VM 时钟回拨导致 `finishedAt < startedAt`
被外层校验拒绝（`20261218-215039-2519857`）；`smoke`/`business` 曾出现宿主启动后退出或 launcher
心跳失活。恢复/重跑后得到上表三份有效 PASS 运行；失败运行保留在 `.logs/verify-windows-vm/` 未删除。
同步最新 main 到 `d9db22b9` 后，三旅程与 Linux 桌面已按上表重新跑过。

边界：W2 固定 VM 旅程仍未覆盖 W3 发布清单；W3 已另在修复后候选 `440908d9` 上增量补跑安装、首次启动、卸载与便携运行时（§4.3：W3-1/W3-2/W3-3 PASS；W3-4/W3-5 `NOT RUN`、W3-6 `BLOCKED`）；12-13 后新增的功能面（定时自测、笔记草稿求助、线程疑问/收尾、换版回看、开放自评、
教练纠错、教练卡、Agent 动作与目标工具、12-16~18 UX 改版）不在固定 VM 旅程检查中，仍为
`PENDING ACCEPTANCE`；L3 真实模型在 Windows 安装版上仍未执行，保持 `NOT RUN`。只验证 Markdown 导入。

### 4.3 W3 人工发布验收清单（2026-12-19 增量：修复后候选 `440908d9`）

W2 固定 VM 旅程证据沿用 §4.2.1 / PR #974，本轮未重跑；本节只记录 W3 增量。环境：Omarchy Windows VM（Windows 11 Pro `10.0.26200` build `26200`，WebView2 `159.0.4402.55`，`1280x800`，100% 缩放，仅 `en-US` 输入法，无 Provider）。此前候选 `8c7940c5` 的增量验证暴露两个发布缺陷（后端 Python 启动出现可见控制台窗口、release 缺内置运行时仍回落 PATH 的 Python），分别由 `b069b0da`、`440908d9` 修复；本节数据来自含这两个修复的 Windows 安装包 `zhifan-setup-w3fix.exe`（`zhifan-setup-0.2.0-alpha.2-amd64.exe` 副本，161,968,122 B，sha256 `2a4a213cd4bc3c7aa3ae6e69a1af41ba6b0bb196a8efb8a5b525a5edb9175a24`），由 Linux 主机按 `desktop/scripts/package-installer.ps1` 的目录契约交叉组装（NSIS 3.13、python-build-standalone 20250409、Node `v24.14.1` win-x64、`@deepseek-ai/dsh@0.2.1-rc.5`）；未在 Windows 上运行 `package-installer.ps1` 本身。证据在宿主 `~/Windows/zhifan-verify/`（W3 安装/启动/运行时日志、旧缺陷截图与 OS 状态文件；安装/启动/运行时于 `w3/` 子目录，VM 共享 `\\host.lan\Data\zhifan-verify\w3`）。

| # | 检查项 | 本轮实测与证据 | 状态 |
| --- | --- | --- | --- |
| W3-1 | 安装包安装/卸载 | `zhifan-setup-w3fix.exe`；`/S /D=C:\zf\w3-fix` 退出码 0（`out-install-fix.log`），装出 `知返.exe`（17,549,312 B，sha256 `292e56358576ecdb2a6a8676dc35567cdc0b288afde31c265b5094a1aa3482d4`）、`Uninstall.exe`、`VERSION.json`（`0.2.0-alpha.2` / `v0.2-alpha.2`）、`backend/portable-python/python.exe`、`runtime/dsh/node.exe`；开始菜单创建 `知返.lnk`，静默安装未创建桌面快捷方式；`Uninstall.exe /S` 退出码 0（`out-uninstall-fix.log`），安装目录、exe、卸载器、开始菜单快捷方式和 `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\com.redpoq.zhifan` 均移除；`%APPDATA%\知返`、`%LOCALAPPDATA%\知返` 保留（用户数据/WebView2）。证据：`out-install-fix.log`、`out-uninstall-fix.log` | `PASS` |
| W3-2 | 正式发布首次启动 | release `知返.exe` 首次启动（清空测试用 `%APPDATA%\知返`、`%LOCALAPPDATA%\知返`）：窗口标题 `今日学习台 · 知返`；WebView2 `159.0.4402.55`；子进程 `msedgewebview2.exe` 与 `backend\portable-python\python.exe -u -m app.ipc_worker`；`windowed_processes` 仅 `知返` 与测试脚本自身的 PowerShell，未见旧包出现的 `WindowsTerminal\|...portable-python\python.exe` 控制台窗口；日志 `process.start → setup.window.shown ok=true → backend.autostart.finished ok=true（约 4.4 s）→ frontend.settled ok=true requests=5`；`%TEMP%` 无自动化 socket；关闭主窗口后 `exited=True python_after=0`。修复：`desktop/internal/worker/spawn_windows.go` 与 `tree_spawner.go` 为子树子进程设置 `CREATE_NO_WINDOW`（符合 `MYGO_HOST_CONTRACT` P5）。证据：`out-first-launch-fix.log`、`w3-first-launch-fix.png`。冷启动观察：安装完成约 25 s 后立即启动曾在 15 s 前端启动预算内未完成就绪（该轮日志被后续重跑覆盖）；等待约 2 分钟后按同一路径重跑通过，疑为首次解压/Defender 扫描，未归因为代码缺陷 | `PASS`（带冷启动观察） |
| W3-3 | 便携 Python / 运行时策略 | 发布包自带 `backend/portable-python`（Python `3.12.10`）与 `runtime/dsh`（Node `v24.14.1`，`node_modules` 存在）；实测 `deps-ok`、`worker-import-ok`；缺内置运行时（改名 `backend\portable-python`，系统 PATH 有 WindowsApps 的 `python.exe` 别名）时 `backend.autostart.finished ok=false` 立即失败、无 python 子进程；首屏「本地服务启动超时」，点「查看诊断」显示 `服务状态：error`、`最近错误：python executable not found: set ZHIFAN_PYTHON_PATH`。修复：`desktop/internal/worker/worker.go:findPython` 在 release（`ZHIFAN_HOST_MODE` 缺省/`release`）只解析显式 `ZHIFAN_PYTHON_PATH` 与内置 runtime，禁止回落 `.venv`/PATH；显式 `ZHIFAN_PYTHON`/`ZHIFAN_PYTHON_PATH` 仍生效；仅 `ZHIFAN_HOST_MODE=dev` 保留 `.venv`/PATH 回退。证据：`out-runtime-check-fix.log`、`out-runtime-missing-fix.log`、`out-diag-fix.log`、`w3-missing-runtime-fix.png`、`w3-diagnostic-fix.png` | `PASS` |
| W3-4 | DPI 缩放 | VM 当前 `1280x800`、无 `LogPixels`/PerMonitor 覆盖（100%）；未切换 125%/150%：修改显示缩放需交互式系统设置/注销并可能中断 noVNC 会话，按用户同意的安全边界不改变 VM 系统设置，故本轮 `NOT RUN`。证据：`w3-os.txt`、`w3-state.txt` | `NOT RUN` |
| W3-5 | 中文输入法 | VM 仅安装 `en-US\|0409:00000409`，`keyboard_layouts=` 为空；未安装中文输入法（需系统设置/注销），未做中文输入提交与回读，保持 `NOT RUN`。证据：`w3-os.txt` | `NOT RUN` |
| W3-6 | 最小真实模型冒烟（可选） | 用户批准后尝试在 Docker/VM 专用网桥地址做临时转发：宿主 relay 仅监听 `172.18.0.1:3426`、容器侧仅监听 `172.30.0.1:3426` 并转发到宿主，但容器到宿主桥接地址 TCP 连接超时，Windows 无法访问 Magpie `127.0.0.1:3425`，未发起任何真实模型调用；已关闭并核实宿主与容器均无 `3426` 残余监听。Windows 安装版 `L3 = NOT RUN`；本机 Linux 真实模型流证据仍为 #970（11/11）。 | `BLOCKED` |

本轮发现与处置：

- **W3-2 控制台窗口（已修复）**：候选 `8c7940c5` 的首次启动出现可见 Windows Terminal 控制台窗口（`WindowsTerminal\|2188\|C:\zf\w3-install-d\backend\portable-python\python.exe`），违反 [MYGO_HOST_CONTRACT](MYGO_HOST_CONTRACT.md) P5。根因是 `TreeSpawner` 子进程创建标志缺少 `CREATE_NO_WINDOW`；`b069b0da` 在 `desktop/internal/worker/spawn_windows.go`、`tree_spawner.go` 设置该标志并加 `spawn_windows_test.go`（Windows 测试已交叉编译通过）；修复包在 VM 复测无控制台窗口（W3-2 PASS）。
- **W3-3 缺运行时回落（已修复）**：候选 `8c7940c5` 在 VM PATH 存在 `C:\zf\app\python` 时会回落到外部 Python 并报 `BACKEND_EXITED: backend worker exited`；`440908d9` 在 `desktop/internal/worker/worker.go` 按 `ZHIFAN_HOST_MODE` 限制开发回退（仅显式 `dev` 保留 `.venv`/PATH），release/缺省只接受显式变量或内置 runtime；`worker_test.go` 覆盖 release 禁回退与 dev 回退；修复包在 VM 复测按名失败并显示 `python executable not found: set ZHIFAN_PYTHON_PATH`（W3-3 PASS）。
- **冷启动观察（未归因）**：安装后约 25 s 立即启动的一次运行在 15 s 前端预算内显示「本地服务启动超时」（该轮日志后来被重跑覆盖，未保留）；等待约 2 分钟后按同一路径重跑得到上表 PASS。未修改启动预算；后续可在新解压/Defender 扫描场景复核。
- **卸载残留**：卸载器保留 `%APPDATA%\知返`、`%LOCALAPPDATA%\知返`（学习数据/WebView2）；测试机另有早期中断安装的 `%LOCALAPPDATA%\Programs\知返` 残留，与本轮安装器无关。
- 以上 W3 证据与 W2 的 §4.2.1 / PR #974 证据分开；W2 未重跑，旧行引用 #974。

以下项目必须由用户在真实交互式 Windows 桌面验收；不自动调用付费模型，不改 Windows 安全策略/登录策略/UAC/Defender/防火墙。本轮 W3-1/W3-2/W3-3 在 Omarchy VM 桌面完成；W3-4/W3-5 未执行，W3-6 因网桥隔离未执行。

清单结果写回发布交付报告：每项写 `PASS`/`FAIL`/`BLOCKED`/`NOT RUN`、Windows 版本、候选 SHA、截图/日志路径与操作者。W1（`smoke`/`business`）与 W2（`acceptance` 确定性路径）已在 VM 自动化覆盖（§4.2.1，PR #974）；W3 本轮结果如上；W3 不阻塞日常 PR，但正式发布前必须逐项处置。

## 5. 隔离与生命周期

一次运行一个舞台：`%TEMP%\zdv-<run-id>\pkg`（包、数据、profile、socket）+ `.logs/verify-desktop/<run-id>/evidence/`。

| 隔离项 | 手段 | 判据 |
| --- | --- | --- |
| 会话 | session 名 `zhifan-verify-<时间戳>-<pid>[-旅程]` | 两个实例的 session 文件都在舞台内且名字不同（`parallel-sessions-isolated`） |
| 自动化 socket | `%TEMP%\zdv-<run-id>\pkg\app.sock` | 两个 socket 同时存在且不同（`parallel-two-sockets`） |
| 客户端缓存 | `LOCALAPPDATA`、`XDG_CACHE_HOME`、`MYGO_AUTOMATION_DIR` 指向舞台 | 会话文件落在舞台，不动用户 `%LOCALAPPDATA%\mygo` |
| 应用数据 | `APPDATA`、`LOCALAPPDATA` 指向舞台 | 诊断日志、窗口状态都在舞台内 |
| WebView2 profile | `WEBVIEW2_USER_DATA_FOLDER` 每次启动一个新目录 | 不与上一轮抢目录，重启不受锁影响 |
| 学习数据 | `ZHIFAN_IPC_DATA_DIR=<pkg>\data` | 唯一落库点 `<pkg>\data\index\zhifan.sqlite3`（含 `-wal`/`-shm`）；仓库 `data/` 指纹不变 |
| 后端 | 私有 `backend/app` 副本 + `ZHIFAN_PYTHON` 指向 Windows venv | `running+healthy`；仓库 checkout 不被写 |
| 进程 | 记录 PID；关闭走 `CloseMainWindow`，6 s 后强杀 | 不按进程名杀别人；重启用新 profile |
| 仓库数据 | 运行前后对仓库 `data/` 取指纹 | `repo-data-untouched` |

舞台目录名不以 `zhifan-` 开头是必须的：后端空库守卫会扫描包父目录里的 `zhifan-*` 兄弟
（`backend/app/storage/database.py` 的 `_known_data_root_candidates`），遇到旧数据会拒绝建库。

生命周期：构建 → 舞台 → 启动 → 检查 → 证据 → 关闭 → 删舞台（`-KeepStage` 保留）。失败也走完关闭与拷证据，
不留后台宿主。

## 6. 三类测试，不许混报

| 类别 | 入口 | 可以断言 | 不可以 |
| --- | --- | --- | --- |
| 确定性业务 | 本 Skill 的四条旅程、`scripts/verify.sh` | 窗口几何、资源 ID、计数、revision、理由码、路由、可见文案 | 用模型输出当断言 |
| Mock / Replay | [`LLM_SMOKE_TEST.md`](LLM_SMOKE_TEST.md)、假 Provider 脚本 | 请求形状、回退、错误映射、回放内容 | 声称教学质量 |
| 真实模型教学质量 | `scripts/run_coach_evals.py --run --allow-real-model-cost`（需授权） | 样本 + 人工评分 | 给 `PASS` |

`provider_calls` 是分界线：前两类跑完必须为 0。不为 0 说明隔离失效，先修隔离再谈结论。

## 7. 探索性通道与系统级 CUA 边界

旧的探索性 REPL（`explore.mjs` + `explore-to-issue.mjs`，九个动词、障碍五分类、issue 草稿只打印不提交）
随 WebDriver 通道一起删除：它每一步都建立在「有元素句柄 + 有元素树」上，而 page 窗口没有元素树。

现在有两层可选补充，都不替代 `eval` 旅程的确定性断言：

- **OpenCode Browse**：用于首次使用者视角的探索式体验任务。只读体检入口 `python3 scripts/check_browse.py --json`。2026-12-18 本机实测：`browse` CLI 未安装、Chrome 扩展 `mfnicocicmmlkpjnaffgihfjhdgjkdjg` 未安装、Magpie 未注册 `browse` MCP，结论 `BLOCKED`；探索式任务尚未执行。安装与接入只能走官方来源和 `magpie library mcp add browse ...`，且扩展只装在专用隔离 profile，人工完成配对，不读取日常 Chrome profile。
- **CUA 系统级验收（cua-driver 0.73.7 实测）**：在 Hyprland Wayland 下需设置 `CUA_DRIVER_RS_ENABLE_WAYLAND=1` 才列出原生窗口；逐窗口截图返回 `surface_identity_unproven`，AT-SPI 退化，`bring_to_front` 返回 `foreground_unavailable`，桌面级键盘输入只能落到当前焦点且 `effect:"unverifiable"`。因此当前主机不能把 CUA 作为判定通道或无人值守驱动原生文件选择器；原生文件选择器场景 `NOT RUN`。Windows 侧 CUA 保留为未来可选层，不恢复 UIA/WebDriver 驱动，也不绕过 VM 固定 launcher 的安全边界。

## 8. 旅程与验收

旅程、检查名与句柄在
[功能地图](../.claude/skills/verify-zhifan-desktop/features/README.md) 与
[断言映射](../.claude/skills/verify-zhifan-desktop/features/driver-mapping.md)。当前五条：

| 旅程 | 覆盖的用户目标 | 检查数 |
| --- | --- | --- |
| `shell` | 窗口是 `kind=page`；真实几何；改尺寸写入并重启恢复；失焦只衰减壳层；应用写诊断日志；设置侧读/清诊断日志 | 11 |
| `business` | 启动后端到 `running+healthy`；`Desktop.IpcSend` 上的空库、Markdown 导入、自由学习线程、回读、`provider_calls=0`、重启后仍在；页面自己是否走通同一传输 | 10 |
| `release` | 无 `e2e` tag 的构建没有 socket，驱动以「没有 e2e tag」明确失败 | 2 |
| `acceptance` | #660 的八条路径，每条一个具名检查（`acceptance-*`）：教练两轮经过与上下文、无冻结标准的判定、图解工件（缓存文件/内容寻址/CSP/上限）、笔记建改读、时钟代理的跨天复习与重开后的今日队列、取消请求的 `IPC_CANCELLED`、worker 被杀后的 `BACKEND_EXITED` 与恢复、无模型能力可用而需模型入口按名失败 | 18 |
| `parallel` | 两个实例各自 socket/session/data 互不可见且都能回答 | 4 |

判定标准（不放宽）：

- 每条检查都要有实测值（写进 `checks.json`），不接受「没有报错」。
- 持久化结论要第二入口或重启后重读，并核对数据库行。
- 页面级用户路径必须由页面自己发起请求；传输层的通过不能替代 `page-reaches-backend`。
- 发布档必须显式失败：没有 `e2e` tag 的二进制不允许出现 socket，出现了就是构建配置漏了 tag。
- 需要真实模型的路径标 `L3 = NOT RUN`（用户裁决不消耗真实额度），不得用 mock 冒充 L3。

### 8.1 十一条路径 × 证据档位

档位沿用 [`MYGO_MIGRATION_PLAN.md`](MYGO_MIGRATION_PLAN.md) §7：
**L1 确定性 / L2 受控接线 / L3 真实模型 / W Windows 真机 / P 发布产物**。
「本轮」指 `acceptance` 与 `business` 旅程在 Windows 真机上的运行（§15），不是契约层测试的替代。

| # | 路径 | 检查（旅程） | L1 | L2 | L3 | W | P |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 导入资料 | `import-markdown-through-shell`、`import-read-back-through-transport`（`business`） | 有（后端 pytest） | **PASS** | 不需要 | **PASS** | `NOT RUN` |
| 2 | 自由学习 | `free-thread-created`、`readback-both-entities`（`business`） | 有 | **PASS** | 不需要 | **PASS** | `NOT RUN` |
| 3 | 关闭重启续学 | `restart-keeps-documents-and-thread`、`page-reaches-backend`（`business`）+ `window-restored-after-restart`（`shell`） | 有 | **PASS** | 不需要 | **PASS** | `NOT RUN` |
| 4 | 教练连续对话 | `acceptance-coach-two-turn-context` | 有（`test_study_threads_*`） | **PASS**：两轮经过落 `study_thread_checkpoints`，第二轮的断点带着第一轮的原话，bundle 与库两边都读到 | `NOT RUN`：教练回复要 `POST /api/agent/runs`，本进程未装 runtime（`acceptance-nomodel-model-gate` 实测 `503 MODEL_NOT_CONFIGURED`） | **PASS** | `NOT RUN` |
| 5 | 出题判定点评 | `acceptance-practice-manual-verdict` + `acceptance-nomodel-model-gate` 的 `model-challenge` | 有 | **PASS**：手动题面 → 作答 → 判定按规则给 `not_judged`／`no_frozen_rubric`，作答与 `challenge_result` 经过同时落库 | `NOT RUN`：冻结标准的规则判分要已有 `questions` 行，`NOT RUN`：模型点评返回 `503 MODEL_COMMENTARY_FAILED` | **PASS** | `NOT RUN` |
| 6 | 图解工件 | `acceptance-preview-artifact`、`acceptance-preview-untrusted`、`acceptance-preview-bounds` | 有（`desktop/internal/preview` 单测） | **PASS**：文件名 = 落盘字节的 sha256 前 32 位；空/超 4 MiB/外来文档分别按名拒绝且不写文件；保留上限 8 | 不需要 | **PASS** | `NOT RUN` |
| 7 | 笔记 | `acceptance-note-create-edit-readback` | 有 | **PASS**：建（rev 1）→改（rev 2）→读回正文一致，`note_revisions` 两行 | 不需要 | **PASS** | `NOT RUN` |
| 8 | 复习跨天 | `acceptance-review-clock-proxy-scheduled`、`acceptance-review-due-after-restart` | 有 | **PASS**：`dueAt` 写成昨天（时钟代理，不改系统时间）→ 今日检查项为 `due`；重开宿主后 API 与页面（`today-check-status[data-due-status=due]`）都还在 | 不需要 | **PASS** | `NOT RUN` |
| 9 | 取消模型任务 | `acceptance-cancel-inflight-code`、`acceptance-cancel-no-residue` | 有（`desktop/internal/ipc` 取消单测） | **PASS**：未结束的 `IpcSend` 被 `IpcCancel` 撤回，页面收到 `IPC_CANCELLED`（非 `DESKTOP_INTERNAL`），下一次调用 200 | `NOT RUN`：取消的是一条确定性 `reprocess`，不是真模型长跑 | **PASS** | `NOT RUN` |
| 10 | 后端异常恢复 | `acceptance-backend-exit-observed`、`acceptance-backend-start-after-exit`、`acceptance-backend-restart-healthy` | 有（`desktop/backend_test.go`） | **PASS**：杀 worker → `has_child=false`/`running=false`/`status=stopped`，业务调用 `BACKEND_EXITED`；`StartBackend` 单独可恢复（回归判据 `acceptance-backend-start-after-exit`），`StopBackend`+`StartBackend` 恢复 healthy 且业务 200 | 不需要 | **PASS** | `NOT RUN` |
| 11 | 无模型已有能力 | `acceptance-nomodel-reading-available`、`acceptance-note-create-edit-readback`、`acceptance-review-clock-proxy-scheduled`、`acceptance-nomodel-model-gate`、`acceptance-provider-calls-zero` | 有 | **PASS**：资料/大纲/阅读、笔记、复习调度都不需要模型；`agent/runs`、模型出题、模型点评三个入口都按名 503；`provider_calls=0` | `NOT RUN`（本路径就是无模型档） | **PASS** | `NOT RUN` |

`P`（发布产物）整列仍按固定 VM 旅程口径记 `NOT RUN`：安装器与便携运行时不在本 Skill 范围；W3 人工发布清单增量另见 §4.3（2026-12-19 修复后候选 `440908d9`：W3-1/W3-2/W3-3 PASS，W3-4/W3-5 `NOT RUN`，W3-6 `BLOCKED`）。
2026-12-18 在候选 `d9db22b9` 上重跑 Windows VM `acceptance`/`business`/`smoke` 全部 PASS，记录见 §4.2.1。
`L3` 整列按用户裁决不消耗真实额度：凡是 L3 缺口都在上面写明缺哪个入口、实测到什么码，
不写成「已验证」。

## 9. 本轮执行记录（#652）

环境：Windows 11（WSL2 内构建与驱动，窗口在 Windows）；宿主为未打包 `-tags e2e` 交叉编译产物；
Windows venv Python 3.12.10；无 Provider；候选 `6e2d1d34`（工作树有未提交改动，`facts.json` 记 `dirty=true`）。

运行目录 `.logs/verify-desktop/20261209-123533-29576/`，一次 `all` 跑完四条旅程，**27 条检查：24 通过、3 未通过**，
退出码 1（未通过项是真实缺陷，见 §13）。

| 旅程 | 结论 | 实测 |
| --- | --- | --- |
| `release` | 通过 | 无 tag 的 exe 从未监听 socket；驱动报「never listened … no e2e tag」并以非零退出 |
| `shell` | 9/11 | 窗口 `kind=page`、`url=mygo://localhost/`；`1200×800` → `SetWindowPos` → `1024×700 @ 110,80`；`window-state.json` 写入并在重启后恢复；失焦 侧栏/顶栏 `0.78`、正文 `1`；应用写出 `zhifan-desktop.log` 含 `process.start`。未通过：`diagnostic-log-binding-reads-it`（报 0 个文件）、`diagnostic-log-clear-removes-it`（返回 0） |
| `business` | 9/10 | `running+healthy`；`GET /api/documents` 空库；导入 `limit-continuity.md` 得 1 document / 1 chunk 并回读；自由学习线程 `thread-…`（标题「极限与连续」）回读；`provider_calls=0`；重启后两条事实仍在。未通过：`page-reaches-backend`（页面显示「无法连接本地后端服务」，继续学列表为空） |
| `parallel` | 4/4 | 两个 socket 同时存在；A 有本轮线程、B 为 0；session 文件各自独立；两侧都能回答 |

证据：`summary.txt`、`facts.json`、`checks.json`、`actions.jsonl`、`01`–`07-*.png`、`window-*.json`、
`window-state-before-restart.json`、`app-diagnostics.log`、`diagnostic-log-*.json`、`api-*.json`、
`db-counts.json`、`repo-data-before/after.txt`、`*-host-stderr.log`、`release-driver-failure.txt`。

引用时必须连候选 SHA、档位、旅程、运行目录一起引；不要写成「桌面已验证」。

## 10. 已知限制

- **React 面无元素级覆盖**：`snapshot`/`input` 对 page 窗口 `unsupported`（§3 官方原文）。页面断言只有 `eval`。
- **无 OS 输入**：输入法、Tab 顺序、真实指针拖拽不在覆盖内；页面输入是 DOM 事件。
- **打包产物**：安装器、便携运行时、`mygo build` 的内嵌资源不在本 Skill 的固定 VM 旅程范围；W3 人工发布清单增量见 §4.3（修复后候选 `440908d9`：W3-1/W3-2/W3-3 PASS、W3-4/W3-5 `NOT RUN`、W3-6 `BLOCKED`）。
- **无 Provider**：模型讲解、教练回复、AI 出题不跑，`provider_calls` 必须为 0。
- **导入格式**：只验证 Markdown；PDF/DOCX/PPTX `NOT RUN`。
- **Windows 发布路径与 Linux 开发窗口分开**：当前 Omarchy Linux 已装 GTK4 与 `webkitgtk-6.0`，
  `cd desktop && ZHIFAN_HOST_MODE=dev go tool mygo dev` 可启动本机原生 MyGo 窗口，并用
  `mygo-automation` 做 `eval`/`screenshot`（开发态视觉与观测，不证明发布路径）。Windows WebView2
  内核差异、DPAPI、原生对话框、便携包/安装器与既有 Windows 旅程仍需 Windows 验收（§11、§12）。
  缺少 GTK4/`webkitgtk-6.0` 或显示服务时才标 `BLOCKED`，不降级成浏览器验证冒充桌面。
- **页面级业务旅程未移植**：`material` / `free` / `practice` / `review` / `restart-continue` 五条旧旅程
  共 120 项断言当前 `NOT RUN`，原因与逐条对照见
  [断言映射](../.claude/skills/verify-zhifan-desktop/features/driver-mapping.md) §4。
  #660 用 `acceptance` 旅程按**路径**补了 8 条具名检查（§8.1），它们不是那 120 项的替代：
  逐项对照还在 §4，缺的是「断言按 `eval` 重写」这件事本身。

### 10.1 为什么没有帧序列与录像

旧通道的 `--record` 在每 1.2 秒和每次 `proof()` 抓一帧，`PASS` 只留首尾两帧、`FAIL` 全留，上限 600 帧。
新驱动不抓定时帧：`mygo-automation` 的 `screenshot` 是一次请求一张，代价在 socket 往返而不是本地合成。
现在的证据是**动作后的关键截图**（`01-window-initial.png` … `07-parallel-a.png`）加 `actions.jsonl`
（每次启动/attach/eval/截图的时间与内容），从一个动作仍能回到它产生的那张图。
要连续帧就在 `eval` 后按需多点几次 `screenshot`，不设默认录制。

### 10.2 页面级旅程为什么停在 `NOT RUN`

#652 时是因为页面自己的请求没发出去（§13.1），`eval` 点下去 `Desktop.IpcSend` 收不到调用。
这个原因已经消失：本轮 `page-reaches-backend` `VERIFIED`，#660 的 `acceptance` 旅程也能读到页面自己
取回来的今日队列（`today-check-list`）。现在的缺口换成了另一件事：那 120 项断言还没有人逐条改写成
`eval` + 只读 SQLite 的形态。改的时候不要放宽成「页面打开了就算过」：每条仍要有「判据 → 实测值」。

## 11. CI 策略

- PR 与 `main` 推送**不**跑本 Skill：仍是 [TEST_GATE](TEST_GATE.md) 的定向门禁。
- 桌面旅程需要 Windows 交互桌面（WebView2 + PowerShell 7 + Windows 侧的 Python）。当前 CI 只有
  Linux 自托管 runner，所以桌面旅程**不进任何自动批次**，由操作者在 Windows 上按需执行，结论写进 Issue/PR。
- `ipc-journey`（`backend/tests/test_ipc_journey.py`）仍可在 Linux runner 上跑：它只驱动 Python worker，
  不需要窗口。nightly 保留它（§12）。
- 要恢复自动桌面批次，需要一台注册为 self-hosted 的 Windows runner（见 §12.2 的要求清单）。

## 12. Nightly

入口：`.github/workflows/desktop-nightly.yml`，每日 18:43 UTC 一次（避开 `architecture-gate.yml` 19:17 UTC
的全量 Tier 2），另加 `workflow_dispatch`。

**跑什么**：

| 任务 | 证明什么 | 需要窗口 |
| --- | --- | --- |
| `ipc-journey`（`backend/tests/test_ipc_journey.py`） | Python worker 单独走完一条学习路径：上传、组织教学、作答、重启读回 | 否 |

**不跑什么，为什么**：

| 不跑 | 原因 |
| --- | --- |
| `shell` / `business` / `release` / `parallel` | 需要 Windows 交互桌面与 WebView2（§3）；现有 Linux CI runner 不跑真实桌面窗口，不能拿开发窗口替代 Windows 发布路径证据 |
| 任何需要 Provider 的路径、`run_coach_evals.py --run` | 有成本且不可重复 |
| 旧 `restart-continue-journey` 等五条页面级旅程 | 已随通道退役删除；替代与缺口见 §10.2 |
| 探索性通道 | 当前不存在（§7） |

### 12.1 现在的批次规模

`ipc-journey` 一个 job，`timeout-minutes: 10`。历史实测（旧通道，仅作参照）：五场景批次 488 秒，
其中构建 159 秒、场景合计 261 秒（`review-journey` 的 199 秒里 180 秒是 `REVIEW_WINDOW` 等待）。
新通道的 `all` 一次 49 秒（§4.1），但要 Windows runner 才有意义。

### 12.2 恢复自动桌面批次的要求

1. 一台 self-hosted Windows runner，带 **交互式桌面**（WebView2 需要真实的桌面会话，服务会话里渲染会失败）。
2. PowerShell 7（`pwsh`）、Node 24（构建前端）、Go 1.25（交叉编译与 `go vet`）。
3. 一个带 backend 依赖的 Windows Python，路径由 `-Python` 或 `ZHIFAN_PYTHON` 指定。
4. 仓库 checkout 在 runner 本地盘（drvfs/网络盘会让 `go build` 与 WebView2 profile 慢一个量级）。
5. 结论按目录上传：`.logs/verify-desktop/<run-id>/evidence/`（截图、`checks.json`、`actions.jsonl`、
   `*-host-stderr.log`）。舞台（`%TEMP%`）不入 artifact。

**失败怎么读**：

1. 先分 `ipc-journey`（传输/断言）与桌面旅程（环境/构建/场景）。
2. 桌面旅程先看 `checks.json` 里红项与 `*-host-stderr.log`：`never listened` 是没带 `e2e` tag，
   `backend status` 报 `stopped` 是 Python/venv 或后端副本问题，`unsupported` 是拿 `snapshot` 去读页面。
3. `page-reaches-backend` 红而传输层绿，是 §13.1 的前端缺陷，不是驱动问题。

## 13. #652 轮发现的两处真实缺陷（不在 #652 的可写范围）

**现状（#660 复核）**：两处已在 `6e2d1d34` 之后的提交里修好。本轮 `all` 运行里
`diagnostic-log-binding-reads-it`、`diagnostic-log-clear-removes-it`、`page-reaches-backend`
三条均 `PASS`（§15），三条检查保留为它们的回归判据。下文是当时的测量与因果，不改写。

这两条是本轮驱动跑出来的红项，不是环境问题：传输层与磁盘文件都在现场读到了原文。修复位置分别在
`frontend/src/**` 与 `desktop/**/*.go`，都不属本 Issue 的可写范围，因此保持为独立的未通过检查，
不合并进其他断言、不标 `BLOCKED` 了事。

### 13.1 页面仍走 HTTP 传输（`frontend/src/lib/transport.ts`）

`transport.ts` 当时按 `isTauri` 选传输：`isTauri = '__TAURI__' in window`（`frontend/src/lib/desktop-api.ts`）；现在是 `isDesktopMode()`。
MyGo 宿主里没有 `__TAURI__`，于是页面走 `httpTransport`，请求发往一个不存在的 HTTP 端口。

实测（`business` 旅程）：

- 页面上三张卡都显示「无法连接本地后端服务」，`today-continue-list` 为空，点「开始学习」不跳转
  （`page-after-reload.txt`）。
- 同一次运行里 `Desktop.IpcSend` 直接调用是通的：`GET /api/documents` 返回 200（`api-documents-before.json`），
  导入与回读都成功。所以断的是「页面 → 绑定」这一跳，不是绑定本身。

修法方向：在 MyGo 宿主里把传输判据从 `__TAURI__` 换成宿主自己的标记，让页面走
`window.mygo.call("Desktop.IpcSend", …)`。PR #656（`feat/mygo-api-switch`，写 `frontend/src/lib/desktop-api.ts`
与 `transport.ts`）正是这件事；它合入后 `page-reaches-backend` 应该转绿，这条检查就是它的回归判据。
在那之前本文件与功能地图保持 `NOT RUN`/红项，不预支结论。

> 已修（2026-12-09）：#656 把判据换成 `desktop-client` 的 `isDesktopShell()`；`a9c2e9d7` 又把它改成
> 调用时求值的 `isDesktopMode()`（`window.mygo` 不保证早于模块求值）。上文的
> `isTauri = '__TAURI__' in window` 是这条缺陷**当时**的写法，不是现在的代码。同一个缺陷还有一处
> 路由表：`routes/index.tsx` 也读 `__TAURI__`，启动门因此从未挂载，由 #658 修（见 §3.2）。

### 13.2 诊断日志读写不同源（`desktop/main.go` × `desktop/service_stubs_desktop.go`）

- 写：`desktop/main.go` 调 `diag.Init(filepath.Join(dir, "desktop"))`，落到
  `<APPDATA>\<应用名>\logs\desktop\zhifan-desktop.log`（实测写入成功，含 `process.start`）。
- 读：`desktop/service_stubs_desktop.go` 的 `GetDiagnosticLogInfo` 读 `<APPDATA>\<应用名>\logs`（少一层），
  所以 `files=[]`、`count` 为 0；`ClearDiagnosticLogs` 删除 0 个文件。

实测（`shell` 旅程）：`diagnostic-log-info.json` 的 `dir` 是 `…\知返\logs`、`files=[]`；
`diagnostic-log-after-clear.json` 的 `removed=0`，而 `app-diagnostics.log` 里事件仍在，
`evidence\app-diagnostics.log` 与舞台内 `<appdata>\知返\logs\desktop\zhifan-desktop.log` 是同一份内容。

修法：两处引用同一个目录常量。判据是 `shell` 旅程的 `diagnostic-log-binding-reads-it` 与
`diagnostic-log-clear-removes-it`。

## 14. #660 轮发现的真实缺陷：worker 退出后 `StartBackend` 不恢复（已修）

> 已修：`desktop/backend.go` 在 `m.session.Done()` 时清槽并重新启动；回归判据为 `acceptance-backend-start-after-exit`，
> 最新全量记录见 §16。下文保留 #660 轮的测量与因果，不改写历史。

测量（`acceptance` 旅程，`acceptance-backend-start-after-exit`，本轮唯一红项）：

1. 杀掉 worker 进程后，`GetBackendStatus` 报 `status=stopped`、`running=false`、`has_child=false`、
   `healthy=false`，业务调用回 `BACKEND_EXITED: backend worker exited`，这三项都是对的。
2. 此时调 `Desktop.StartBackend` 返回 `后端已在运行（pid <已死的 pid>）`，等 25 秒后状态仍是
   `stopped`、`has_child=false`，`ParentProcessId` 下没有任何 python 子进程。
3. 同一现场调 `Desktop.StopBackend` 再 `StartBackend`，立刻回到 `running+healthy`，
   新 worker 换了一个 pid，业务调用 200（`acceptance-backend-restart-healthy`，绿）。

根因：`desktop/backend.go` 的 `Start` 只在 `m.session == nil` 时启动；worker 死掉不会清掉这个槽，
而 `Snapshot` 已经根据 `session.Done()` 报 `has_child=false`。于是同一个对象里两个答案矛盾：
状态说「没在跑」，启动说「已在运行」。

影响（用户可达到）：`frontend/src/components/desktop/AppStartupGate.tsx` 的 `startIfStopped` 正是
`status === 'stopped'` 时调 `startBackend()` 的那条重试；worker 中途死掉后它永远拉不起来。设置页
`LocalServiceDiagnostics.tsx` 明写不提供停止/重启按钮，所以用户可用的恢复只剩重开宿主（`shell` 旅程
的 `window-restored-after-restart` 证明重开本身可用）。

修法方向（不在 #660 可写范围，`desktop/**/*.go`）：`Start` 在看到 `m.session != nil` 时先判
`<-session.Done()` 是否已关闭，已关闭就清槽后继续启动。判据就是本轮这条红检查：它转绿即修好。

## 15. 本轮执行记录（#660）

环境：Windows 11（WSL2 内构建与驱动，窗口在 Windows）；宿主为驱动自己交叉编译的 `-tags e2e`
运行；Windows venv Python 3.12.10；无 Provider；候选 `501b191d`（已 rebase 到 `migration/mygo` 的
`d8055f8a`，含 #658 的桌面路由与 production CSP；`facts.json` 记 `dirty=false`）。

运行目录 `.logs/verify-desktop/20261209-140843-21804/`，一次 `all` 跑完五条旅程，
**45 条检查：44 通过、1 未通过、0 阻塞**，退出码 1（唯一未通过项是 §14 的真实缺陷）。
相对 #652 的 27 条，新增 18 条（`acceptance-*`）；`release` 2/2、`shell` 11/11、`business` 10/10、
`parallel` 4/4 全绿，既有 27 条无一回退。

同一份改动在 rebase 之前的 `a9c2e9d7` 上也跑过一次（`20261209-135930-34504`，45 条同结果），
两次结论一致，说明新增检查不依赖 #658 的路由改动。

`acceptance` 的 18 条实测（`判据 → 实测值`，原文在 `checks.json`）：

| 检查 | 实测值 |
| --- | --- |
| `acceptance-nomodel-reading-available` | 导入 `sequence-limit.md` → 1 document/1 chunk；`teaching-outline` 1 个 section（`数列极限`）；`reading?section=数列极限` → 4 blocks、`status=RESOLVED`（同一数据根里 `documents_total=2`，含 `business` 旅程导入的那份） |
| `acceptance-note-create-edit-readback` | 建 200 / 改 200 / 读回 200，revision `1→2`，读回正文 == 改写正文，`note_revisions` 2 行（`1,2`） |
| `acceptance-review-clock-proxy-scheduled` | `dueAt=2026-12-08T06:09:51Z`（昨天，时钟代理）落库一致；`state=scheduled`；`/api/review/today-checks` 1 项、`dueStatus=due` |
| `acceptance-review-due-after-restart` | 重开宿主后 API 仍 1 项 `due`；页面 `today-check-list` 一行「跨天复查 20261209-140843-21804 已到期」，`data-due-status=due` |
| `acceptance-coach-two-turn-context` | 两轮经过 200/200，thread revision `1→2→3`，bundle 与库两边都是 `1:learning_record,2:correction`，第二轮断点带第一轮原话 |
| `acceptance-practice-manual-verdict` | 手动题面 200，作答 200，读回快照 200；`formalJudgement=unknown/not_judged/no_frozen_rubric`；作答在 `review_session_responses`；challenge `submitted`；`challenge_result` 经过 1 条 |
| `acceptance-preview-artifact` | `fileName=zhifan-explainer-d0e44467….html`，443 B；文件名摘 == 落盘字节 sha256 前 32 位；缓存目录 1 个受管文件 |
| `acceptance-preview-untrusted` | `<head>` 后第一个子节点就是 shell 注入的 CSP meta（`default-src 'none'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'`）；无 `<script`、无 `http(s)://` |
| `acceptance-preview-bounds` | `EXPLAINER_HTML_EMPTY` / `EXPLAINER_HTML_TOO_LARGE` / `EXPLAINER_HTML_NOT_GENERATED` 三个码；三次拒绝都没写文件（计数不变）；预置 8 个受管名 + 1 次真写 → 仍 8 个，最旧被修剪、本次的留着 |
| `acceptance-cancel-inflight-code` | 第一次尝试（delay 0，1 ms）就得到 `IPC_CANCELLED: request cancelled`；没有任何 `IPC_INTERNAL`/`DESKTOP_INTERNAL`/`BACKEND_EXITED` |
| `acceptance-cancel-no-residue` | 紧接着的业务调用 200；worker 1 个仍在（pid 8240）；`provider_calls=0` |
| `acceptance-backend-exit-observed` | 杀 worker（pid 8240）后 `status=stopped`、`running=false`、`has_child=false`、`healthy=false`；业务调用建 rejection `BACKEND_EXITED: backend worker exited` |
| `acceptance-backend-start-after-exit` | **红**：`StartBackend` 答「后端已在运行（pid 8240）」，25 s 后仍 `stopped`、无 worker（§14） |
| `acceptance-backend-restart-healthy` | `StopBackend` → `StartBackend` 200/200，`running+healthy`，worker pid `8240→29492`，业务调用 200 |
| `acceptance-nomodel-model-gate` | `agent/runs` 503 `MODEL_NOT_CONFIGURED`（`reason=no_runtime`）；模型出题 503 `MODEL_GENERATION_FAILED`；模型点评 503 `MODEL_COMMENTARY_FAILED`；`provider_calls=0` |
| `acceptance-provider-calls-zero` | `provider_calls=0`（真调一次模型就不可能是 0） |
| `repo-data-untouched` | 仓库 `data/` 指纹 `c0c97048ab44` 前后一致 |
| `acceptance-no-residual-worker` | 关宿主后记录的 worker pid 已不存在 |

证据：上述运行目录下的 `checks.json`、`summary.txt`、`facts.json`、`actions.jsonl`、
`08-acceptance-today.png`、`09-acceptance.png`、`today-check-row.txt`、`preview-artifact.html`、
`*-host-stderr.log`、`repo-data-before.txt`/`repo-data-after.txt`。

引用时必须连候选 SHA、档位、旅程、运行目录一起引；不要写成「桌面已验证」。

## 16. beta.11 依赖升级候选的桌面闸门（2026-12-11）

MyGo 从 beta.6 升到 beta.11 的依赖升级候选（基于 `5e53c1fa` 的隔离工作树，只改 Go 与 npm 两份 pin 与锁文件）在真实 Windows MyGo/WebView2 上跑完整桌面闸门，5 条旅程 `shell`、`business`、`release`、`acceptance`、`parallel` 共 **45/45 项通过**，运行目录 `<run-id> 20261211-210709-32260`，`provider_calls=0`，隔离数据根与 worker 生命周期均在真实宿主机上。

同批另跑 `resume-note` 4/4（运行目录 `20261211-210932-37372`）：首页保存、关闭重开后续学、笔记内容一致、无 Provider 调用。

门禁：提交 `12b2c949722a346704af4b554b53464e3b31ac62`、tree `631cd25b3accbc4d59f41d8527f13fdb32533bdf`，`bash scripts/verify.sh --reuse-local changed --base origin/main` 在同一 tree 通过（后端 4,639 passed / 34 skipped，前端 2,322 单测 + 12 集成，Go vet/tests/Windows cross-build），退出码 0。

**这一轮证明了什么**：beta.11 宿主能承载现有五条旅程的全部检查，且页面传输、worker、隔离数据根在升级后仍然成立。

**这一轮没有证明什么**：

- 它是**未打包候选**。安装器、`mygo build` 的内嵌资源、干净 Windows 用户首次安装都不在范围内。
- 同日另有一段便携 ZIP 证据（候选 `c311f855aa78e8dc893593a18838b6b3a2e93197`，383 MiB，`sha256sum -c` 通过，隔离 profile 下精确 EXE 启动、可见窗口、打包 Python worker 与正常关闭均正常）。它只证明发行包能启动与关闭，**没有跑 DOM 控件或业务旅程**。
- 真实模型质量、输入法过程、多日使用仍未验证。
- 本轮只记录总数 45/45，没有逐旅程拆分，因此 [`verify-zhifan-desktop/features/README.md`](../.claude/skills/verify-zhifan-desktop/features/README.md) 的 F-D01–F-D07 分级状态保持不变。

**证据位置**：运行目录位于当时的隔离工作树 `~/code/wt-mygo-beta11-w4`，该工作树已删除，因此目录路径不可再引用。摘要与原始日志摘抄保存在仓库外的本地记录 `.alma/evidence/2026-12-11-mygo-beta11.md`（`.alma` 未入库，**不要在文档里写成链接**，否则在 CI 与别的克隆上必然断链）。候选提交 `5e53c1fa`、`12b2c949`、`c311f855` 均在本仓库历史中，可用 `git show` 复核。

## 17. 真模型旅程（`-Journey provider`，2026-12-12）

在这一轮之前，所有桌面旅程都刻意断言 `provider_calls = 0`：仓库自带验收 18 PASS、beta.11 的 45/45，证明的都是「没有模型时按名字失败」。**真模型讲解从未被《DESKTOP_VERIFICATION》验证过**，而它恰恰是学习产品唯一无法替代的能力。这一节补上它。

### 17.1 怎么跑

`desktop/scripts/verify-windows.ps1` 新增 `-Journey provider` 与三个参数。它需要真实安装的形状，不能用仓库里构建出来的舞台凭空跑：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File <repo>\desktop\scripts\verify-windows.ps1 -Journey provider `
  -RuntimeFrom 'C:\Users\<user>\AppData\Local\Programs\知返\runtime'
```

- `-RuntimeFrom`：把安装版打包的 `runtime`（含 `dsh/node_modules`）用 `mklink /J` 挂进舞台的 `repo\runtime`。不给这一项，装配探针永远报「全新安装缺运行时」，模型请求会在装配阶段失败，而不是「没配 provider」——这正是 #704 在 17/17 全绿下漏掉的那个 bug 的形状。
- `-SeedProviderDb`（默认 `%APPDATA%\zhifan\data\index\zhifan.sqlite3`）与 `-SeedProviderId`（默认 `magpie-local`）：从真实安装版数据库**只读**复制一行 `agent_providers` 进舞台并设为 active。只复制这一行，不搬文档、单元或任何学习数据。
- `-SeedConfigFrom`（默认 `~/.zhifan`）：复制 `config.json`、`secrets.json`、`agent-providers`。**没有这一项，provider 行存在但没有凭据，同一个 503 `MODEL_NOT_CONFIGURED`，于是「拿掉 provider 后按名字失败」会因为和种子阶段一样的原因而通过**——这是本轮踩到的假绿，已在检查里加了前置断言（种子阶段必须真的 `answered`）。

`-Journey all` **不包含** `provider`：其余旅程都断言 `provider_calls = 0`，模型只在该出现的时候出现。

### 17.2 它断言什么

| 检查 | 断言 |
| --- | --- |
| `provider-stage-has-runtime` | 舞台里 `repo\runtime\dsh\node_modules` 存在（挂了真运行时） |
| `provider-ask-answered` | 导入 Markdown 后 `POST /api/documents/{id}/ask` 返回 200、`status=answered`、至少 1 条引用、正文 ≥20 字且**引用材料原文**（`上确界` 或 `单调有界`） |
| `provider-nomodel-fails-by-name` | 删掉 provider 行并清空 active 后，同一问题 503 且码在冻结词表里（实测 `MODEL_NOT_CONFIGURED`），`provider_calls` 不多一条 |
| `repo-data-untouched` | 真用户数据根摘要前后一致 |

### 17.3 本轮实测

运行目录 `<run-id> 20261212-210125-22444`，`Journey=provider`，退出码 0，4/4 通过。模型是安装版里配置的 `magpie-local`，回答 22 字：「单调且有界的数列必有极限，且极限就是上确界。」（另一轮拿到 30 字版本，带 `**` 标记，见 17.4）。

跑通这一条之前失败过三轮，每一轮都是它自己抓出来的：

1. **只有 provider 行、没有凭据** → 503，且「拿掉 provider」也因此假绿。修法：`-SeedConfigFrom` + 前置断言。
2. **整句提问检索不到** → `status=no_context`、`citations=0`。`chunks_fts` 用问题里的短语做匹配，长问句命不中原文。修法：问题改为材料里出现的短语，并在 `no_context` 时重试等待索引。
3. **状态词写错** → 期望 `ok`，接口实际返回 `answered`。修法：按接口契约断言。

### 17.4 这一轮顺带查出的三件事

1. **教材问答不写 `provider_calls`。** `/api/documents/{id}/ask` 经 `model_access.require_client()` 直连模型，只有 agent run 记账。所以「真模型被调用」在这条路上没有任何数据库证据，只有响应正文。这是记账缺口，不是本轮的断言，记在 `provider-facts.json` 的 `providerCalls` 字段里。
2. **真实回复带 Markdown。** 30 字版本返回 `资料指出：**单调有界的数列必有极限…**`，前端是否渲染、观感如何未核。
3. **检索是短语匹配，不是语义检索。** 用户问「用一句话解释这篇材料里的单调有界定理，并说明它为什么需要「有界」」会拿到 `no_context` 与一句礼貌兜底，且**不消耗模型调用**。产品侧要不要把这句话变成「没检索到，换个说法」需要产品决定，不是驱动能定的。

### 17.5 它没有证明什么

- 只跑一次、一个问题、一个文档。多轮、长材料、多文档未验。
- 只验「教材问答」这一条模型路径。教练对话（agent run）、出题生成、点评仍未在真模型下验过。
- 未验失败恢复：模型超时、限流、错误码透出到界面。
- 装配探针（`runtime_state`）的结论未在本旅程中断言，只保证运行时目录存在。

### 17.6 与 `.logs` 里那份驱动的关系

本轮之前，同样的「真 provider + 真回复」是在一个未版本化的驱动里跑出来的。现在这套开关与断言在 `desktop/scripts/verify-windows.ps1` 里，**版本化的是这一份**；`-Journey provider` 与 `-Journey acceptance` 共用同一套舞台、宿主、IPC、数据库回查助手。未版本化的那份不再需要维护。

## 18. 教练对话旅程（`-Journey coach`，2026-12-13）

### 18.1 为什么单独一条旅程

`acceptance` 里有一条 `acceptance-coach-two-turn-context`，它只证明「两轮对话能带上上下文」。它**不**证明：回复来自模型（而不是占位文案）、run 与 provider 调用真的落库、app 报出的 active provider 与 run 实际用的是同一个。

这三件事是「侧边栏 Agent 到底能不能用」的全部内容，而在此之前一条证据都没有。

### 18.2 怎么跑

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File <repo>\desktop\scripts\verify-windows.ps1 `
  -Journey coach `
  -RuntimeFrom "C:\Users\<you>\AppData\Local\Programs\知返\runtime" `
  -SeedDataFrom "C:\Users\<you>\AppData\Roaming\zhifan\data\index\zhifan.sqlite3" `
  -KeepAllProviders
```

`-SeedDataFrom` 是**必需项**：不给就直接抛错，不再走「启动后往库里塞 provider」那条被 §18.5 否决的路。快照库还必须有 `agent_settings.active_provider_id`（为空同样抛错），因为整条旅程是围绕「app 自报的 active」展开的。`-KeepAllProviders` 保留快照里全部 provider 时，真实 profile 里那个死掉的 provider 正是 #695 的现场（`coach-after-delete-behaves-honestly` 会走到「有 run 且失败」的形态）；不加它会先剪成只剩 active 那一个（多一条 `coach-stage-keeps-one-provider`）。

### 18.3 断言（14 条）

| 断言 | 证明什么 |
| --- | --- |
| `coach-real-database-snapshotted` | 真实库在**启动前**被只读快照进舞台（含 `-wal` / `-shm`，用 `sqlite3.backup` 而不是文件复制）；**数据根按后端自己的规则算**——直接 import 舞台里那份 `backend/app/storage/data_root.py` 的 `infer_data_dir_from_db_path`（`<data>/index/zhifan.sqlite3` → `<data>`），`documents` 与 `wrong_questions` 必须从 `source_root` 拷到目标数据根的同一相对位置。每个目录都有记录：拷了记 `data-root-copy`，缺了记 `data-root-missing` 并让本条变红（旧实现按 `index` 这一层找，两个都找不到，于是整段静默跳过） |
| `coach-shell-painted` | 页面画出外壳锚点（`#agent-dock` 或 `today-quick-start`）。真实库会重开到用户上次的页面，所以锚点是外壳不是 Today 页 |
| `coach-app-lists-the-chosen-provider` | app **自报**的 provider 列表与 active（`/api/agent/providers`）与**舞台库文件**（`agent_providers` / `agent_settings.active_provider_id`）逐项一致：集合相同、active 相同、active 非空且在自己列表里。两处都读、互相比——旧实现拿 app 自报的 active 当期望值，等于自己跟自己比 |
| `coach-runtime-ready` | `runtime_state=ready` |
| `coach-run-accepted` | run 被接受（202）并给出 `runId` / `conversationId` |
| `coach-run-completed` | 走到终态 `completed`，`finishReason=completed`；同时记下这一轮自报的 `historyMessages`（新会话应为 0，是第 12 条的对照） |
| `coach-reply-is-model-text` | 同一会话至少 2 条消息、其中 assistant 恰好 1 条且去空白后 ≥120 字符（一个 run 只写一条 assistant：`ConversationService.build_from_run` 在 `settle_run` 里写，文本为空就不写）。字符数**只算 assistant 那一条**（`replyChars` 是整个会话的字符总数，用户那句也在里面，不能拿它当「回复长度」） |
| `coach-run-row-persisted` | `agent_runs(state=completed)` 恰好 1 行 |
| `coach-provider-call-bound-to-run` | `provider_calls(run_id=…)` 恰好 1 行，并记下 `used` |
| `coach-run-uses-the-chosen-provider` | run 实际用的 provider（`provider_calls.used`）等于 **app 自报的 active**。不拿默认常量 `magpie-local` 比：真实库里 active 恰好等于那个常量只是巧合 |
| `coach-second-turn-keeps-conversation` | 第二轮落在同一个 `conversationId` 上并同样 `completed` |
| `coach-second-turn-carries-history` | **内容级**：第二轮 run 自己记的 `historyMessages=2`、`historyHasOlder=false`，而第一轮是 0（同一计数器在新会话上的对照）；库内 `seq=1` 是**逐字**发出的第一问，`seq=2` 是 ≥120 字的 assistant 回复。只数行数不算——第二轮自己也会追加两行，历史完全没带上时 `2 → 4` 照样成立 |
| `coach-delete-provider-took-effect` | DELETE 的**结果本身**是判据：`status` 必须是 200/204、删的 id 非空，回读列表里**不再有它**（回读必须成功——`status=200` 且无 IPC 错误，读不到列表不算「已消失」），且 app 自报的 `activeProviderId` 不能还指着刚删掉的那个（行还在时是这样，行没了而指针还指着它则 app 会继续拿它去跑）。没有这条，删除静默失败时 provider 还在服务，`coach-after-delete-behaves-honestly` 读到的是另一种状态却照样绿 |
| `coach-after-delete-behaves-honestly` | 前置：`coach-delete-provider-took-effect` 为真（provider 确实没了）。删掉 **app 自报的那个 active provider** 之后，同一请求按实际形态分别判定（三种里必命中一种）：<br>① 没有 run（当场拒绝）：POST 是 4xx/5xx、错误码是**模型侧拒绝白名单**里的一个（`Get-ModelRefusalCodes`：`MODEL_NOT_CONFIGURED` / `MODEL_GENERATION_FAILED` / `PROVIDER_UNAVAILABLE` / `MODEL_COMMENTARY_FAILED` / `LLM_FAILED`；只校验形状会把 422/409 这类校验错误也放过），且 `messages` 与 `provider_calls` 两张表的总数**都不变**（什么都没写、什么都没试）。<br>② 有 run 且 `state=failed`：错误码非空且形如 `AUTH_INVALID`、`httpStatus` 是 4xx，**并查库**：`agent_runs` 那一行的 `state` / `error_code` 与 API 报的一致、`finish_reason='error'`，该会话没有 assistant 消息，该 run 没有 `status='ok'` 的 `provider_calls`。唯一豁免 `httpStatus` 的是 `MODEL_NOT_CONFIGURED`，因为它的意思是**根本没联系过 provider**；所以豁免的条件是该 run 的 `provider_calls` **总行数为 0**——`status='error'` 的行也算联系过，读不到行数（负数）同样算红。<br>③ 有 run 且 `state=completed`（还剩一个活着的 provider）：`provider_calls` 点名的 provider 必须在删除后仍然存在，且确实写了回复。点名被删掉的、或 completed 却没有任何回复，都红 |

给了 `-SeedDataFrom` 时，`coach-stage-keeps-one-provider` 只在**不加** `-KeepAllProviders` 时执行；`coach-active-provider-applied` 已随「启动后塞 provider」那条路一起删除（那条路现在直接抛错，不再藏在检查名后面）。

### 18.4 本轮运行

```
run: 20261213-224035-45456   candidate: 6e59f49d   Journey=coach   exit 0   13/13 PASS
```

这是**第 14 条（`coach-delete-provider-took-effect`）加入之前**最后一次真实运行。再上一次：

```
run: 20261213-175010-35368   candidate: d24412c7   Journey=coach   exit 0   13/13 PASS
runId            run_d2d0da719e2648b78355506f21adef51
conversationId   conv_ee712f0d1b5f4e17bfc6f219d09b3cdd
replyChars       755      runRows 1      provider_calls 1（used=magpie-local）
turn2            run_e69d51fd…  同一 conversation   messages 2 → 4
删掉 magpie-local 后   state=failed  AUTH_INVALID  http=401
```

`20261213-175010-35368`（candidate `d24412c7`）发生在断言修订之前。当时的 13/13 里有四条判据是恒真的（三子句 `-or` 的第三句；`failureRunRows` 初始化成 0 后再没赋过值，却被文档当成「失败 run 不写行」的证据；第二轮只比消息条数；快照的数据根算深了一层于是根本不拷），所以它证明的是「链路通、回复来自模型」，**不能**证明这些判据会在该红的时候红。

`20261213-224035-45456`（candidate `6e59f49d`）是判据提成纯函数之后的重跑，13/13 PASS。之后复审又指出三处：删除的 `status` / `ok` 与 `activeAfterDelete` 一次都没被读、`Test-CoachSyncRefusalHonest` 只校验错误码形状、`MODEL_NOT_CONFIGURED` 的豁免只要求「成功的 `provider_calls` 为 0」。三处已修，判据多一条，所以本轮 14 条的完整运行**尚未发生**：桌面上用户的 `zhifan-desktop.exe` 在运行，一次只允许一个实例，由主代理统一重跑并把上面的数字换掉。`failureRunRows` 不再是常量——按数据模型，`state=failed` 的 run 必然有 `agent_runs` 行（`agent_runs.state` 的枚举里就有 `failed`，run 是先插入再启动的），所以那一行记的是查库得到的真实行数（1）以及该行的 `state` / `error_code` / `finish_reason`。

证据目录：`<worktree>/.logs/verify-desktop/20261213-224035-45456/`；上一轮同一批文件在 `.logs/verify-desktop/20261213-175010-35368/`（`summary.txt`、`evidence/checks.json`、`evidence/facts.json`、截图）。

### 18.5 为什么必须用真实库快照，而不是往库里塞 provider

app 的 provider 注册表是**启动时**构建的。启动之后往 `agent_providers` 里插一行，app 看不见，它会静默继续用启动时加载的那一份——于是旅程测的是一个用户到不了的状态，断言却照样绿。本节之前的几次尝试正是这么失败的：塞 provider、删 provider 都在启动后做，得到的 401 与产品行为无关（见 `docs/DESKTOP_VERIFICATION.md` 的既有教训与 #695 的复核）。

现在的做法是：把用户真实库在**启动前**只读快照进舞台（拷贝 `.sqlite3` + `-wal` + `-shm` 到临时目录，再用 `sqlite3.backup` 取一致快照），`-KeepAllProviders` 保留全部 provider——「真实 profile 里有一个死掉的 provider」正是 #695 的现场，它必须可达。这条现在是**强制**的：`-SeedDataFrom` 缺失直接抛错，不再有一条「反正也报同一批检查」的旁路。

### 18.6 它没有证明什么

- 只跑两轮、一个问题。长对话、上下文压缩、多轮后的历史窗口未验。
- **没有验流式**：断言的是终态与落库，不是逐字推送的时序。
- 没有验失败恢复：模型超时、限流、中途断网。
- 失败码只覆盖到「删掉 active 之后的那一次」。三种形态都有判据，但一次运行只会碰到其中一种（真实 profile 目前落到形态②）。
- 删除 provider 后 app 的 UI 文案是否把 401 讲清楚，没有断言。断言的是失败事实的**一致性**：API 报的 `state` / 错误码 / `httpStatus`，与库内 `agent_runs` 那一行的 `state` / `error_code` / `finish_reason` 相同，该会话没有 assistant 消息，该 run 没有 `status='ok'` 的 `provider_calls`。
- **并没有**「失败 run 不写 `agent_runs` 行」这回事：`agent_runs.state` 的枚举里就有 `failed`，run 是先插入再启动的，所以如实失败的 run 必然有行。之前的文本把 `failureRunRows=0`（一个初始化后再没赋过值的字段）当成了「不写行」的证据，那是一个文档错误，不是产品行为。
- `coach-after-delete-behaves-honestly` 里 401 是**真实结局**，不是旅程想要的结果：它证明的是「失败会如实说」，不是「401 已经被修好」。

### 18.7 这 14 条断言怎么证明自己能红

一条永远为真的判据不是判据。#752 的复审就是这样发现四条 BLOCKER 的：三子句 `-or`、从不赋值的 `failureRunRows`、只比消息条数的「历史被带上」、数据根深了一层于是根本不拷。修完之后，判据不再写在 `Add-Check` 的行内，而是提成纯函数（`Test-SnapshotDataRoot`、`Test-AppProvidersMatchDatabase`、`Test-CoachHistoryCarried`、`Test-CoachSyncRefusalHonest`、`Test-CoachFailedRunHonest`、`Test-CoachSwitchHonest`、`Test-CoachDeleteTookEffect`，以及它们的唯一共享表 `Get-ModelRefusalCodes`）：证据进、true/false 出，自己不做任何读库。

入口（Windows，不需要舞台、不需要宿主、不需要模型）：

```powershell
pwsh -NoProfile -File <repo>\desktop\scripts\falsify-windows-assertions.ps1
```

它按 AST 解析 `verify-windows.ps1`，只把上面七个 `Test-*`（和 `Get-ModelRefusalCodes`）定义到自己的作用域，然后拿「诚实的证据」和「复审点名的那几种坏证据」各喂一遍：每个判据对诚实证据必须答 `true`，对每一种变异必须答 `false`。任何一个没翻过来就 exit 1 并点名。缺一个判据（改名、删除）也是 exit 1：它证明的判据必须还在。

实测（55 个用例全过，exit 0）：把判据改回旧逻辑，脚本就会失败——

| 变异（改回旧逻辑） | 变红的用例 |
| --- | --- |
| 不再要求 `state=failed` | `Test-CoachFailedRunHonest`：`state=completed` 那条 |
| `failureRunRows` 不参与判定 | `Test-CoachFailedRunHonest`：查库找不到行那条 |
| 历史只比条数 | `Test-CoachHistoryCarried`：没带历史、第一条不是原问、回复是占位、窗口被截断四条 |
| 只看库到了 | `Test-SnapshotDataRoot`：两个目录都缺（数据根差一层）、只拷了一个 |
| 与常量 / 自己比 | `Test-AppProvidersMatchDatabase`：active 不同、库里有 app 没列的 |
| 不看成功调用 | `Test-CoachFailedRunHonest`：失败却有过成功的 `provider_calls` |
| 只看错误码形状（不查白名单） | `Test-CoachSyncRefusalHonest`：422 `VALIDATION_ERROR`、409 `IDEMPOTENCY_CONFLICT` 两条（exit 1，2 条翻错） |
| 豁免只看「成功的调用为 0」（不看总行数） | `Test-CoachFailedRunHonest`：`MODEL_NOT_CONFIGURED` 却有一行 `status='error'` 的调用、以及行数读不到（负数）两条 |
| 不判断删除结果（判据恒真） | `Test-CoachDeleteTookEffect`：回读列表里 provider 还在、404、500、IPC 没回来、id 为空、回读失败、`activeProviderId` 仍指向它，七条 |

为什么它不在 CI 里自动跑：CI 没有 PowerShell，桌面车道（`desktop/` → `go vet` + 宿主测试 + 交叉构建）也跑不了 `.ps1`，和这些旅程本身一样属于 Windows 上的手动验收（见 `.github/workflows/desktop-nightly.yml` 的排除列表）。所以它是一条**写在文档里、有人跑过并给出结果的入口**，不是一个静默的脚本。
