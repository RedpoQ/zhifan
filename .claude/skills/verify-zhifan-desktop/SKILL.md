---
name: verify-zhifan-desktop
description: 知返桌面（Linux WebKitGTK 与 Windows WebView2）真实应用验证。需要证明「桌面用户路径真的可用」而代码测试不能证明时使用；用 mygo-automation 经 NDJSON socket 驱动未打包的发布态二进制，覆盖真实窗口、Go 外壳、Python IPC worker、隔离数据目录、截图与只读数据库取证。
---

# 验证知返桌面应用

代码测试、CI 和浏览器验收都不能证明桌面应用可用：桌面走的是
`React → window.mygo.call → Go 绑定 → NDJSON → Python worker → FastAPI`，不启动 uvicorn、不绑业务端口，
前端由宿主内嵌或从磁盘提供。本 Skill 用 **真实二进制 + 真实窗口 + 真实 worker** 证明用户路径。

| 已有的东西 | 管什么 | 什么时候用 |
| --- | --- | --- |
| `.claude/skills/verify/SKILL.md` | 浏览器里的同一套产品行为（HTTP 传输） | 业务逻辑、页面交互的日常验收 |
| `docs/TEST_GATE.md` | 机械门禁（lint、pytest、Vitest、Go、构建） | 每次改动 |
| 本 Skill | 桌面壳、IPC 传输、进程与数据隔离、真实窗口里的用户路径 | 桌面交付、IPC/打包/启动相关改动、用户报「装好的应用里不对」 |

产品事实以源码和 [`features/`](features/README.md) 为准，不按历史文档推定已实现。

## 1. 驱动只有一个：`mygo-automation`

宿主链接 MyGo 的自动化插件（`desktop/automation_e2e.go`，build tag `e2e`），在
`MYGO_AUTOMATION` 命名的 Unix domain socket 上监听；`mygo-automation` 是它的客户端，一条请求一行 JSON。
**没有 WebDriver、没有 msedgedriver、没有 UIA 树**：Tauri 宿主退役后这些通道一并退役
（历史与实测见 [`docs/DESKTOP_VERIFICATION.md`](../../../docs/DESKTOP_VERIFICATION.md) §3）。

插件能做的只有三件与本 Skill 有关的事：

| 插件方法 | 本 Skill 用它做什么 | 不能做什么 |
| --- | --- | --- |
| `windows` | 读窗口的 `kind` / `title` / `url` / `bounds` / `contentBounds` / `visible` / `focused` | 读页面内部结构 |
| `eval` | 在页面里执行脚本：读 DOM、读状态、点控件、填字段、调绑定 | 读原生元素 |
| `capture` | 截图（`screenshot`） | 代替断言 |

官方原文（`go tool mygo-automation skills`）。版本不在这里抄写，以 `desktop/go.mod` 的 pin 为准：
`grep -m1 'egoist/mygo ' desktop/go.mod`。

> A window showing a web page has no tree: `tree` answers `unsupported`, and clients read the page with `eval`.
>
> Native UI windows have elements: `snapshot`, selectors, `press`, input. Page windows have none: `snapshot` and input fail with `unsupported`. Read and drive them with `eval <script>`.

知返的窗口就是 `kind=page` 的 web 窗口（真机读数见 §4），所以：

- **`snapshot` 在本项目永远 `unsupported`**，元素级覆盖率对 React 面是 **0**。不要引用 `snapshot` 的输出，
  也不要把「`windows` 列出了窗口」当成元素可读。
- 一切页面断言都是 `eval` 表达式 + 绑定响应的组合：选择器仍用 `data-testid` / `aria-label` / `id` / `href`，
  但取值方式是 `document.querySelector(...)`，不是在 WebDriver 里拿元素句柄。
- `input`（原生指针/键盘事件）对 page 窗口同样 `unsupported`：输入只能是页面级 DOM 事件
  （原生 `value` setter + `input`/`change` 事件），点按钮是 `element.click()`。这驱动的是真实的 React 处理器，
  但**不是**操作系统的输入注入；按 Tab 焦点顺序、输入法组合过程不在覆盖范围内。
- 窗口尺寸/位置的改变用 Win32 `SetWindowPos`（用户拖窗口边缘的等价物），再经 `windows` 读回。
  Linux 原生 dev 窗口没有这一层，`windows` 的 `bounds`/`contentBounds` 只读；需要改尺寸时用宿主自己的
  窗口配置或重新启动，不要用 `hyprctl`/`wtype`/`ydotool` 等 OS 注入。
- Linux 原生 dev 窗口（Omarchy：GTK4 + webkitgtk-6.0）走同一套 `mygo-automation` 的 `eval`/`screenshot`，
  驱动方式见 §4.3。

## 2. 先选旅程，再动手

1. 读 [`features/README.md`](features/README.md) 挑与被改动面相关的旅程；断言逐条对照
   [`features/driver-mapping.md`](features/driver-mapping.md)（旧 WebDriver 断言 → 新 `eval`/绑定断言）。
2. 记录候选身份：`git rev-parse HEAD`、`git status --short`。驱动会把它们写进 `facts.json`。
3. 无 Provider 的运行只能证明本地路径与真实的不可用提示。只有 `provider`、`practice`、`explainer` 三个旅程会真调模型，它们必须同时给 `-RuntimeFrom`（打包 `runtime` 目录）与 provider 种子；其余旅程默认不调模型。

可用旅程（`verify-windows.ps1 -Journey` 的取值是唯一权威）：

| 旅程 | 证明什么 | 需要模型 |
| --- | --- | --- |
| `shell` | 窗口 `kind`/几何；`SetWindowPos` 改尺寸后写入 MyGo 的 `window-state.json`；重启后几何恢复；失焦只衰减壳层；应用写入的诊断日志；设置侧读/清诊断日志的绑定 | 否 |
| `business` | `StartBackend` → `running+healthy`；`Desktop.IpcSend` 上的业务读、Markdown 导入、自由学习线程、回读、`provider_calls=0`、重启后两条事实仍在；页面自己是否走通同一条传输 | 否 |
| `release` | 无 `e2e` tag 的构建没有 socket，驱动以「没有 e2e tag」明确失败 | 否 |
| `parallel` | 两个实例同时跑，各自 stage/socket/session/profile/data 互不可见 | 否 |
| `resume-note`（单独选择，不在 `all` 中） | 经真实 UI 导入资料、记笔记，重启后从首页找回；再写一段不保存的草稿，第二次重启后草稿仍在且库里笔记行数不变 | 否 |
| `acceptance` | #660 剩余八条路径各一条具名断言（导入落点、笔记回读、复习排期与重启后到期、讲解预览三种、取消、后端退出与重启、无模型门禁），全程断言 `provider_calls=0` | 否 |
| `provider`（单独选择，不在 `all` 中） | 真实 provider 对导入的资料答一个问题：运行时装配完成、provider 被选、答案来自模型；再清掉 provider，同一请求按名字拒绝 | **是** |
| `practice`（单独选择，不在 `all` 中） | 真模型为单元出一道题包：每道题都带可判定题面 id，脚本挑第一道封闭题作答（简答题排第一是合法题包）并核对题包项 / 作答行 / 题面表是同一个 id；答错得到 `judged=true` 与 `result=wrong`，并进单元 FSRS 复习卡（`due_at` 有值）；清空 provider 后强制重新生成 → 503 `MODEL_NOT_CONFIGURED` 且不新增作答 | **是** |
| `explainer`（单独选择，不在 `all` 中） | 教材讲解那一段：导入只产可读资料 → 组织教学出单元 → 开单元工作台 → 请求讲解得到 `provenance=model` 的工件（约 17 秒）→ 页面上该讲解状态位到 `ready`；再清空 provider 并强制 `regenerate`，同一请求 503 `MODEL_NOT_CONFIGURED`，且拒绝不写工件 | **是** |
| `coach`（单独选择，不在 `all` 中） | 对话本身：启动前把**用户真实库只读快照**进舞台（含 `documents` / `wrong_questions`，数据根用后端自己的 `infer_data_dir_from_db_path` 算）→ 页面外壳画出 → app 自报的 provider 集合与 active 和库文件一致 → run 走到 `state=completed` → assistant 那一条 ≥120 字（非占位）→ `agent_runs` 一行、`provider_calls` 一行且绑同一个 `run_id`、`used` 是 app 自报的 active → 第二轮 run 自报 `historyMessages=2` 且那两条逐字是第一问与第一答 → 删掉 active provider 后同一请求按形态如实失败（错误码 + 查库一致 + 无回复 + 无成功的 provider_calls） | **是** |

真调模型的旅程有四个（`provider` / `practice` / `explainer` / `coach`），它们必须同时给 `-RuntimeFrom`（把打包 `runtime` 目录 junction 进舞台，否则装配一定 `no_runtime`）与 provider 种子：`-SeedConfigFrom`（真用户 `.zhifan` 目录，只复制 config.json / secrets.json / agent-providers）、`-SeedProviderDb` + `-SeedProviderId`（只读搬一行 provider 并设为 active，不搬任何学习数据）；暖启动时用 `-SeedProviderId` 现建库。

`coach` 额外**必须**给 `-SeedDataFrom <安装版 data/index/zhifan.sqlite3>`：app 的 provider 注册表在**启动时**构建，启动后插进去的行不可见（它会静默继续用旧的那份），所以「启动后往库里塞 provider」测的是一个用户到不了的状态——不给这个参数现在直接抛错，不再有一条报同样检查名的旁路。快照库还必须有 `agent_settings.active_provider_id`。给 `-KeepAllProviders` 保留快照里全部 provider——真实 profile 里有一个死掉的 provider（过期 MiMo key）正是 #695 的现场，它必须可达。

## 3. 三档产物：先分清你验证的是哪一档

| 档 | 产物 | 怎么来 | 能证明 | 不能证明 |
| --- | --- | --- | --- | --- |
| 开发模式 | `go tool mygo dev`（Go 增量重启 + Vite HMR） | 纯 Linux：`cd desktop && ZHIFAN_HOST_MODE=dev go tool mygo dev`；WSL：`pwsh.exe -File desktop/scripts/dev.ps1` | 前端改动在真实 WebView 里的手感 | 不证明发布路径（devUrl 是 HTTP，资源不内嵌） |
| **未打包构建（本 Skill 默认）** | `desktop/build/zhifan-desktop.exe`（`-tags e2e`，交叉编译） | 驱动自己构建 | 与发布包同一个 host 代码路径、同一条 IPC 链路、真实 WebView2 | 不含 `mygo build` 的内嵌资源、安装器与便携 Python |
| 打包产物 | `mygo build` 的 `-setup-amd64.exe` + 便携目录 | `go tool mygo build`（M6 负责） | 用户实际拿到的东西 | 本 Skill 不跑这一档 |

未打包档的前端来自 `frontend/dist`（`ZHIFAN_DESKTOP_DIST`），后端来自仓库 `backend/` 的私有副本 + `VERSION.json`。

## 4. 入口与一次运行

**纯 Linux 主机（非 WSL，无 `pwsh.exe`）边界**：`desktop/scripts/verify-windows.sh` 依赖 WSL 侧 `wslpath` 与 Windows 侧 PowerShell 7，在纯 Linux 主机上以退出码 3 `BLOCKED` 结束（不再静默尝试 `pwsh.exe`）。纯 Linux 本机可证项：`cd desktop && go vet ./... && go build ./...`、`GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build` 交叉编译、`scripts/verify.sh`、`bash scripts/verify-linux.sh`（Chromium 旅程与可选 `--desktop` 的 Linux 原生 MyGo/WebKitGTK 窗口，只覆盖开发态页面与视觉回读）。

需要真实 Windows WebView2 / 发布态时，使用已配置的 Omarchy Windows 11 VM：

```bash
bash scripts/verify-windows-vm.sh --doctor                 # 只检查环境，不修改状态
bash scripts/verify-windows-vm.sh --dry-run --journey smoke
bash scripts/verify-windows-vm.sh --journey smoke          # 发布态真实窗口 + 无自动化 socket
bash scripts/verify-windows-vm.sh --journey business       # e2e 宿主 + WebView2 + IPC + 导入/笔记 + 重启恢复
bash scripts/verify-windows-vm.sh --journey acceptance     # 18 项确定性验收（无模型路径）
```

- 入口通过 `~/Windows` 共享目录提交受限请求，Windows 侧固定 launcher 只接受白名单 journey 和 SHA/nonce 校验过的候选包；不开放新端口，不接受任意命令。
- 证据绑定 `runId`、候选 SHA、nonce，写入 `.logs/verify-windows-vm/<runId>/`；`PASS` / `FAIL` / `BLOCKED` 不混报。
- `acceptance` 旅程已迁移到 VM 固定驱动，覆盖 18 项确定性验收（无模型阅读、笔记、跨天复习、教练两轮、手动题判定、图解工件、取消、worker 恢复、无模型门禁、隔离数据根与无残留 worker）；所有检查都要求真实宿主/worker 与只读 SQLite 证据。
- VM 固定旅程只做未打包构建（e2e 与 release exe 来自同一候选）；W3 人工发布清单另在修复后候选 `440908d9` 增量验证：W3-1 安装/卸载 PASS、W3-2 正式首次启动 PASS（无可见控制台窗口）、W3-3 便携 Python/DSH 与缺运行时按名失败 PASS（release 不回落 PATH），W3-4/W3-5 `NOT RUN`、W3-6 `BLOCKED`；此前 `8c7940c5` 的可见控制台窗口与 PATH 回落缺陷已由 `b069b0da`/`440908d9` 修复，见 `docs/DESKTOP_VERIFICATION.md` §4.3。
- 首次或 VM 重启后若停在登录界面，登录一次控制台即可；先执行 `bash scripts/prepare-windows-vm-bootstrap.sh` 把 `bootstrap.ps1`、`launcher.ps1`、`verify-windows-vm-journey.ps1` 放入共享目录，再在 Windows 执行 `\\host.lan\Data\zhifan-verify\bootstrap\bootstrap.ps1`：一次性 bootstrap 把 launcher 与固定旅程脚本安装到 `C:\zf\verify` 并注册当前用户登录启动项（无需管理员权限）。更新这两个脚本后需要重跑 bootstrap。**不要反复尝试调用 `pwsh.exe`**，也不要拿 Linux dev 窗口结果冒充 Windows 发布路径。

从 WSL（模块与前端在 WSL，窗口在 Windows）：

```bash
bash desktop/scripts/verify-windows.sh all                     # 全部旅程（含 11 条验收路径）
bash desktop/scripts/verify-windows.sh shell business           # 指定旅程
bash desktop/scripts/verify-windows.sh all -ReuseBuild          # 仅复用来源与舞台字节匹配的构建
```

从 Windows：

```powershell
pwsh -ExecutionPolicy Bypass -File desktop/scripts/verify-windows.ps1 -Journey shell,business
```

`-ExecutionPolicy Bypass` 不是可选项：脚本在 `\\wsl.localhost\…` 上，机器策略会拒绝未签名脚本。
其余参数：`-RepoWsl`（默认由脚本位置推出）、`-Session`（默认时间戳 + pid）、`-Python`（默认空：按 `ZHIFAN_WIN_PYTHON` → `C:\zf\app\python\python.exe` → `C:\zf\verify\python\python.exe` → `python.exe` 发现，找不到就明确报错，不写死个人用户名）、`-KeepStage`（保留 `%TEMP%` 舞台）。

一次运行做了什么，逐条可核对：

1. `go vet ./...`、`go build ./...`（linux），再交叉编译 `zhifan-desktop.exe`（`-tags e2e`）、
   `zhifan-desktop-release.exe`（无 tag）与 `mygo-automation.exe`。
2. 默认重新构建前端。显式 `-ReuseBuild` 才跳过编译：仅适用于同一 WSL 工作树及锁文件安装的未修改依赖；工作树来源和舞台内 dist、三个 exe 的字节摘要必须与上次成功构建一致（外部 Go workspace、本地替换依赖或自定义 Vite 环境不签发热复用凭据），否则去掉 `-ReuseBuild` 重跑；`backend/app` + `pyproject.toml` +
   `VERSION.json` 拷成舞台内的「仓库形状」（worker 从 `backend/app/version.py` 的 `parents[2]` 读版本清单）。
3. 每次启动一个宿主进程：自己的 socket、session 名、WebView2 profile（每次启动一个新目录）、
   `APPDATA`/`LOCALAPPDATA`、`ZHIFAN_IPC_DATA_DIR`，并从环境里剔除 `*KEY*`/`*TOKEN*`/`*SECRET*`/`ZHIFAN_*` 等继承项。
4. 用 `mygo-automation eval` 在页面里读与动；`windows` 读几何；`screenshot` 留图；关闭走 `CloseMainWindow`（6 s 后强杀）。
5. 证据写进 `.logs/verify-desktop/<run-id>/evidence/`（git 忽略），控制台打印每条检查与退出码。

### 4.1 隔离（每次运行一个舞台）

| 隔离项 | 手段 | 判据 |
| --- | --- | --- |
| 会话 | session 名 `zhifan-verify-<时间戳>-<pid>`（每次启动再带上 `-shell` / `-business` 等后缀） | 两个实例的 session 文件都出现在 `local-appdata\mygo\automation\`，名字不同 |
| 自动化 socket | `%TEMP%\zdv-<run-id>\pkg\app.sock` | `parallel` 旅程断言两个 socket 同时存在且不同 |
| 客户端缓存 | `LOCALAPPDATA`、`XDG_CACHE_HOME`、`MYGO_AUTOMATION_DIR` 都指向舞台（当前 pin 的会话文件走 `os.UserCacheDir()`，实际生效的是前两项） | 会话文件落在舞台里，不动用户自己的 `%LOCALAPPDATA%\mygo` |
| 应用数据 / 日志 / 窗口状态 | `APPDATA`、`LOCALAPPDATA` 指向舞台；`WEBVIEW2_USER_DATA_FOLDER` 每次启动一个新目录 | 设置里显示的日志目录是舞台内路径；`window-state.json` 落在舞台内 |
| 学习数据 | `ZHIFAN_IPC_DATA_DIR=<pkg>\data` | 唯一落库点 `<pkg>\data\index\zhifan.sqlite3`（含 `-wal`/`-shm`），仓库 `data/` 指纹前后一致 |
| 后端 | 私有 `backend/app` 副本 + `ZHIFAN_PYTHON` 指向 Windows venv | `GetBackendStatus` 的 `running/healthy` 为真；仓库 checkout 不被写 |
| 进程 | 记录 PID，关闭走 `CloseMainWindow`，6 s 不退出再强杀 | 不按进程名杀别人；下一次启动用新 profile，不与上一轮的 WebView2 抢目录 |

舞台目录名**不以 `zhifan-` 开头**，这是有原因的：后端空库守卫会扫描包目录的父目录里
`zhifan-*` 兄弟目录，发现旧数据就拒绝建新库（`backend/app/storage/database.py`
`_known_data_root_candidates`）。舞台放在 `%TEMP%\zdv-<run-id>\pkg`，父目录里没有
`zhifan-*` 兄弟，守卫就不会把别人的运行当成旧数据。

### 4.2 页面读写的真实边界

- 读取只有三个来源：`windows`（窗口几何/状态）、`eval`（页面 DOM 与绑定响应）、以只读方式打开的 SQLite。
- 绑定调用是页面自己的入口：`await window.mygo.call("Desktop.IpcSend", "<id>", {method,path,json|form})`、
  `("Desktop.GetBackendStatus")`、`("Desktop.StartBackend")`、`("Desktop.GetDiagnosticLogInfo")`、
  `("Desktop.ClearDiagnosticLogs")`。断言同时看 HTTP 状态、响应体与数据库行。
- 页面里的点击/输入是 DOM 事件，不是 OS 输入注入（原因见 §1）。
- 不许用测试专用端点、内部 setter 或直接写库制造状态；SQLite 只以 `mode=ro` 读。

### 4.3 Linux 原生 dev 自动化与截图

在带图形会话、GTK4、WebKitGTK 6 和 Go 的 Linux 工作树根目录运行 `bash scripts/verify-linux.sh --desktop`。仅检查客户端可用性时执行 `cd desktop && go tool mygo-automation --help`。

`desktop/scripts/verify-linux.py` 临时构建带 e2e 标签的宿主与客户端，隔离 HOME、XDG、IPC 数据目录及自动化 socket。窗口通过开发 HTTP 连接浏览器重启后的隔离后端。检查本轮证据目录中的 `linux-host.log`、`linux-windows.txt`、`linux-history.json` 和 `linux-history.png`。核对原答案、自评、未评价状态、参考可见性和 MyGo 桥。结束时清理临时宿主与目录。

本项只证明 WebKitGTK 开发窗口的历史回读。发布态 IPC、Windows WebView2、安装器和系统对话框需要分别验收。

## 5. 证据

`run` 打印 `.logs/verify-desktop/<run-id>/evidence/`。每次运行至少保留：

| 证据 | 证明什么 |
| --- | --- |
| `summary.txt`、`facts.json`、`checks.json` | 结论、候选 SHA、舞台/socket/data 路径，以及每条检查的实测值 |
| `actions.jsonl` | 每次启动/attach/eval/截图的时间和内容 |
| `NN-<name>.png` | 动作后的可见状态 |
| `window-*.json`、`window-state-before-restart.json` | `windows` 的原始回答与持久化的窗口状态 |
| `api-*.json` | 经真实 IPC 读到的业务响应原文 |
| `db-counts.json`、`data-files.txt` | 隔离数据根的表计数与文件清单 |
| `app-diagnostics.log`、`diagnostic-*.json` | 应用写下的诊断日志与设置侧绑定的回答 |
| `page-after-reload.txt` | 页面重新加载后的可见文本（页面自己是否拿到数据） |
| `*-host-stderr.log` | 宿主 stderr（含 worker 的启动失败原文） |
| `repo-data-before.txt` / `repo-data-after.txt` | 仓库 `data/` 指纹未变 |

证明标准：

- 动作与结果成对出现，不能只交最终截图。
- 持久化结论必须来自第二入口或重启后的重读，并核对数据库行。
- 界面显示「已保存」不等于服务端已存。
- 只读查询可以证明事实，不能用来绕过用户写入路径。
- 外部 Provider 只在任务明确授权时才出现；默认隔离环境不具备调用条件，`provider_calls` 必须保持 0。
- 404 / 空状态可能是已实现的正常态，功能文件要解释它，不能一律当失败。

## 6. Cleanup

运行结束（成功或失败）都会：`close` 会话 → `CloseMainWindow` → 6 s 后强杀 → 删舞台（`-KeepStage` 时保留）。
证据在删除前已拷进仓库 `.logs/`，舞台里只剩 profile、node_modules 级的临时物。

清理后确认：

```bash
ls .logs/verify-desktop/ | tail -3
tasklist.exe | grep -i zhifan-desktop || echo "no host left"
```

## 7. 已知限制

- **React 面无元素级覆盖**：`snapshot`/`input` 对 page 窗口 `unsupported`（§1 官方原文）。本 Skill 的页面断言全是
  `eval` + 绑定，能力上限就是「脚本能看到、能点到的」。
- **页面传输与诊断日志同源（已修，判据保留）**：`#652` 轮发现的两处缺陷（页面走 HTTP、诊断日志读写不同源）
  已在随后提交修复，回归判据是 `page-reaches-backend`、`diagnostic-log-binding-reads-it`、
  `diagnostic-log-clear-removes-it`；历史因果与实测在
  [`docs/DESKTOP_VERIFICATION.md`](../../../docs/DESKTOP_VERIFICATION.md) §13。不要再把这两条写成当前缺口，除非新证据显示回退。
- **无 OS 输入**：见 §1 最后两条。输入法、Tab 顺序、真实拖拽（`wheel`/`pointer` 对 page 同样 `unsupported`）不在覆盖内。

- **无 Provider**：模型讲解、教练回复、AI 出题不跑；`provider_calls` 必须为 0。
- **打包产物**：安装器、便携 Python、`mygo build` 的内嵌资源不在本 Skill 的固定 VM 旅程范围；W3 人工发布清单增量见 `docs/DESKTOP_VERIFICATION.md` §4.3（修复后候选 `440908d9`：W3-1/W3-2/W3-3 PASS、W3-4/W3-5 `NOT RUN`、W3-6 `BLOCKED`）。
- **Linux 原生窗口边界**：当前 Omarchy（GTK4 + webkitgtk-6.0）可以真实运行 `go tool mygo dev` 并用
  `mygo-automation` 做 `eval`/`screenshot`（§4.3）；它只覆盖开发态页面与视觉观察，不覆盖 Windows
  WebView2、发布路径或 OS 级输入。缺少 GTK4/webkitgtk-6.0 或没有显示服务时报 `BLOCKED`，不降级成浏览器验证冒充桌面。
- **导入格式**：只验证 Markdown；PDF/DOCX/PPTX `NOT RUN`。

### 7.1 系统级 CUA 验收边界（实测）

`cua-driver 0.73.7` 在纯 Linux Omarchy（Hyprland Wayland）上的实测：

- 设置 `CUA_DRIVER_RS_ENABLE_WAYLAND=1` 后 `list_windows` 能列出 Hyprland 原生窗口与 bounds；不设置时 `windows` 为空、桌面捕获覆盖仅 `x11_windows_only`。
- 原生 Wayland 窗口 `get_window_state` 的逐窗口截图返回 `surface_identity_unproven`，AT-SPI 树退化为单个 window 节点（`x11_property_fallback_partial`），不能作为元素级断言依据。
- `bring_to_front` 返回 `foreground_unavailable`（缺 Hyprland 输入插件）；桌面级键盘输入虽可经 portal 送出，但结果为 `effect:"unverifiable"` 且只能落到当前焦点，无法绑定到精确窗口。

因此当前 Linux 主机不把 CUA 当作知返桌面的判定通道，也不能在无人值守下用桌面输入控制文件选择器等原生对话框；仍以 `mygo-automation` 的窗口/页面/绑定断言为主。原生文件选择器场景尚未执行，标 `NOT RUN`。Windows 侧 CUA 留作未来可选层，不恢复已退役的 UIA/WebDriver 驱动，也不改变 VM 固定 launcher 的安全边界。

## 8. Helpers

| 文件 | 用途 |
| --- | --- |
| `desktop/scripts/verify-windows.ps1` | 唯一的桌面驱动：构建、舞台、启动、全部旅程（shell / business / acceptance / release / parallel / model）、证据、退出码 |
| `desktop/scripts/verify-windows.sh` | 从 WSL 调 PowerShell 的包装（找 pwsh、转 Windows 路径、分流参数）；纯 Linux 上明确 `BLOCKED` |
| `scripts/verify-windows-vm.sh` + `scripts/windows_vm_verify.py` | Omarchy Windows VM 统一入口：`--doctor` / `--dry-run` / `--journey smoke\|business\|acceptance`，互斥锁、原始状态恢复、SHA+nonce 结果校验与证据归档 |
| `desktop/scripts/verify-windows-vm-journey.ps1` | VM 内固定旅程驱动：smoke（真实 WebView2 发布态）、business（e2e + IPC + 导入/笔记 + 重启恢复）与 acceptance（18 项无模型确定性验收） |
| `desktop/scripts/windows-vm/launcher.ps1` + `bootstrap.ps1` + `scripts/prepare-windows-vm-bootstrap.sh` | 把固定的 launcher 与旅程脚本放入共享目录、在 Windows 安装到 `C:\zf\verify`（用户级登录启动项，无需管理员）；请求只运行本地固定旅程脚本，manifest/nonce/timeout 均校验 |
| `scripts/windows_vm_console_login.mjs` | VM 启动后通过本地 noVNC 控制台自动登录（凭据只读凭证文件，不打印） |
| `desktop/scripts/falsify-windows-assertions.ps1` | **改了 `verify-windows.ps1` 的判据（`Test-*`）就必须跑它**：按 AST 取出这些纯函数，喂诚实证据（必须 `true`）与变异证据（必须 `false`）；有判据翻不过来、或判据被改名/删除就 exit 1。不需要舞台、宿主与模型 |
| `desktop/build/mygo-automation.exe` | 客户端本体（由 `go build github.com/egoist/mygo/plugins/automation/cmd/mygo-automation` 产出） |
| [`features/driver-mapping.md`](features/driver-mapping.md) | 旧 WebDriver 断言到新 `eval`/绑定断言的逐条对照 |
| `scripts/verify-desktop-cua.py` | 只打印「已替换」并以退出码 2 结束；保留卡片身份与今日队列两条判定函数（移植复习旅程时复用） |

首次在新机器上跑：Windows 侧要有 PowerShell 7、Node（构建前端）、可用 Python（`ZHIFAN_WIN_PYTHON` 或 `-Python` 指定）；WSL 侧要有 Go 工具链。缺任何一项都报错，不静默跳过。纯 Linux Omarchy 主机直接用 `bash scripts/verify-windows-vm.sh --doctor` 检查 Windows VM 通道。

## 9. 三类测试：不要混着报

| 类别 | 入口 | 允许的断言 | 成本 |
| --- | --- | --- | --- |
| 确定性业务 | 本 Skill 的 `shell` / `business` / `release` / `parallel`；`scripts/verify.sh` | 窗口几何与状态、资源 ID、计数、revision、理由码、路由、可见文案 | 分钟级，无模型 |
| Mock / Replay | [`docs/LLM_SMOKE_TEST.md`](../../../docs/LLM_SMOKE_TEST.md) 与既有的假 Provider 脚本 | 请求形状、重试与错误映射、回放内容 | 分钟级，无真实计费 |
| 真实模型教学质量 | 不默认执行；需要任务明确授权与凭据 | 主观质量只能给样本与人工评分，不给 `PASS` | 有成本，不可重复 |

`provider_calls` 是分界线的硬事实：前两类跑完它必须是 0；不为 0 说明隔离失效，先修隔离再看结论。

## 10. 报告

每条结论写 `PASS` / `FAIL` / `BLOCKED` / `NOT RUN`，附运行目录、候选 SHA、旅程名、检查清单、未覆盖范围。
不要用「源码里有」代替「跑过」。桌面特有的缺口必须写明：React 面无元素级覆盖、打包产物、
Linux 原生 dev 窗口不覆盖 Windows WebView2 发布路径、真实模型质量不在本轮。

## 11. 维护

功能变化后更新对应功能文件与 `checks.json` 的检查名，用 `/maintain-verification-skill` 做周期性核对。
改了 `verify-windows.ps1` 里的判据（`Test-*` / `Get-ModelRefusalCodes`）之后，**同一次改动里**就跑一遍变异入口，它红了说明判据没在量它声称的事：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File <repo>\desktop\scripts\falsify-windows-assertions.ps1
```

它不在 CI 里（CI 没有 PowerShell），所以这是门禁之外**唯一**能证明“这条判据会红”的入口（规则与实测表见 `docs/DESKTOP_VERIFICATION.md` §18.7）。

PR 门禁**不**跑本 Skill：PR 只跑 `docs/TEST_GATE.md` 的定向门禁。桌面旅程是操作者在 Windows 上的动作，
nightly 跑什么、排除了什么见 `docs/DESKTOP_VERIFICATION.md` §12。
