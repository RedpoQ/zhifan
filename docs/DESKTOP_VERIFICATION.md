# 桌面应用验证

状态：`ACTIVE`。本文件是「桌面（Tauri）真实应用验证」的唯一权威：能力边界、产物分档、隔离与证据标准、
三类测试的界线、CI 策略与已知限制。操作步骤在
[`.claude/skills/verify-zhifan-desktop/SKILL.md`](../.claude/skills/verify-zhifan-desktop/SKILL.md)，
场景清单在其 [功能地图](../.claude/skills/verify-zhifan-desktop/features/README.md)。
门禁选择规则仍只在 [TEST_GATE](TEST_GATE.md)。

## 1. 为什么需要它

产品只有在桌面壳里才算交付：桌面走 `React → Tauri command → Rust → NDJSON → Python worker → FastAPI`，
不启动 uvicorn、不绑业务端口，前端资源内嵌在二进制里（[`DESKTOP_IPC_PROTOCOL.md`](DESKTOP_IPC_PROTOCOL.md)）。
浏览器验收（[`.claude/skills/verify/SKILL.md`](../.claude/skills/verify/SKILL.md)）证明的是 HTTP 传输下的同一套行为，
它看不到 shell 与 IPC 这一段。

本轮要解决的三个具体问题：

1. 代码测试与 CI 全绿，仍不能回答「装好的桌面应用点下去对不对」。
2. 手动打包 + 安装 + 点一遍的成本高到没人愿意每次做，问题被推到用户那里。
3. 用户能感到卡顿与学习业务上的障碍，但没有可复现的记录。

## 2. 现有能力审计

2026-12-02 在 `19aa05ec` 上盘点（数量按文件计，只描述覆盖范围，不重复门禁规则）：

| 层 | 位置 | 证明什么 | 不证明什么 |
| --- | --- | --- | --- |
| 后端单测/契约 | `backend/tests/`（205 个 `test_*.py`） | 服务、存储、迁移、错误映射 | 用户能不能在界面上做到 |
| IPC 协议 | `backend/tests/test_ipc_worker.py` | 真子进程、真 stdin/stdout 帧、上传、重启后读回 | 窗口、渲染、Tauri 命令接线、用户动作 |
| 前端单测 | `frontend/src/**/*.test.tsx`（191 个） | 组件契约、页面状态机（jsdom） | 真实 WebView 渲染、CSP、IPC 往返 |
| 前端子进程集成 | `frontend/src/pages/ReadingPage.integration.test.tsx` | 真 uvicorn + PDF worker 的页面流程 | 桌面壳 |
| Rust 单测 | `frontend/src-tauri/src/tests/`（5 个文件） | 进程生命周期、日志轮转、讲解 HTML | 界面可用性 |
| 浏览器旅程 | `.claude/skills/verify/scripts/drive-browser.mjs`、`frontend/scripts/check-free-journey-browser.mjs` 等 | HTTP 传输下的真实用户路径 | 桌面壳、IPC、安装产物 |
| 构建 | `npm run tauri build -- --no-bundle`（Tier 2） | 二进制能产出 | 二进制跑起来对不对 |
| 教练评测脚手架 | `scripts/run_coach_evals.py`（`--check`/`--plan`，`--run` 需授权） | 语料与指标契约、运行计划 | 默认不产生真实调用 |
| LLM smoke | [`LLM_SMOKE_TEST.md`](LLM_SMOKE_TEST.md) | 手动真实 Provider 路径 | 不在 CI，不给质量结论 |

盘出来的缺口（本轮直接处理前两条）：

| 缺口 | 影响 | 本轮处置 |
| --- | --- | --- |
| 没有任何脚本驱动**真实桌面窗口** | 「测试通过但用户路径不可用」无法在交付前发现 | 建 WebDriver 通道（§3、§4） |
| 每次都靠 `scripts/package_windows_portable.ps1` + 手动安装 | 成本高 → 实际不跑 | 未打包构建档成为默认验证对象（§4） |
| 用户障碍没有复现记录 | 反馈不可行动 | 探索性测试入口 + 证据格式（§7） |
| Windows 原生验收无自动化 | Windows 侧仍人工 | 建 cua 通道（§3.1、§4） |
| 真实模型教学质量无自动化评估 | 质量只能人工抽样 | 与确定性验证分开（§6） |

## 3. 结论：怎么驱动桌面应用

选型结论（都实际验证过，不是推断）：

| 方案 | 结论 | 原因 |
| --- | --- | --- |
| **Tauri WebDriver + `WebKitWebDriver`** | **采用**（Linux/WSLg） | 能创建真实会话：`browserName=wry`，URL 是 `tauri://localhost`，可截图、可取 DOM、可点可打字，走真 IPC |
| `tauri-driver` | 不必需 | 它只把 `tauri:options` 翻译成 `webkitgtk:browserOptions` 再转发；同一件事 30 行代码可达，少一个待编译依赖 |
| WebdriverIO | 不采用 | 为了四个动词引入整套依赖与版本矩阵，收益低于自有 W3C 客户端（`scripts/lib/w3c.mjs`） |
| Playwright | 不采用 | 只认 Chromium/Firefox/WebKit 浏览器，接不到 WebKitGTK 的 WebView |
| `tauri dev` + 浏览器 | 只作开发档 | `devUrl` 是 HTTP，资源不内嵌，证明不了发布路径 |
| Windows 原生 UI 自动化（UIA/pywinauto） | 未采用 | 只能在 Windows 上跑；本机（WSL）无法提供原生窗口证据。Windows 档仍人工 |
| **cua-driver（Windows UIA 树）** | **采用**（仅 Windows 档） | 实测能驱动便携包：真实窗口与像素、UIA 树上带 DOM 的 `id` 与 `enabled` 状态、中文输入真的改变产品状态。见 §3.1 |
| `msedgedriver` + WebView2 DevTools | **已排除**（实测 2026-12-03） | WebView2 从不打开 DevTools 端口，见 §3.1 |

关键实测事实（同一台机器，2026-12-02）：

- `WebKitWebDriver` 可由 `webkitgtk-webdriver` 包提供，**无需 root**：`apt-get download` + `dpkg -x` 到
  `.logs/verify-desktop/toolchain/`，与已装 `libwebkit2gtk-4.1` 版本对齐。
- 会话创建后 `GET /session/{id}/url` 返回 `tauri://localhost`，`GET /api/version` 经 IPC 返回 200：
  就绪判定因此是「内嵌资源 + IPC 后端可答」，不是端口开放。
- WSLg 下必须关掉 DMABUF 渲染（`WEBKIT_DISABLE_DMABUF_RENDERER=1`、`LIBGL_ALWAYS_SOFTWARE=1`），否则 WebView 在首帧前退出。
- WebKitGTK 的 `GET /element/{id}/text` 对部分嵌套标题返回空串；读文本用 DOM `innerText`（仍只读取，不改状态）。
- 一个 `WebKitWebDriver` 进程同一时间只允许一个自动化上下文：所以本 Skill 用锁保证单实例。

### 3.1 Windows 档：cua-driver 经 UIA

Linux 通道的能力在 Windows 上拿不到，因为 WebView2 不提供可用的调试端口。实测（2026-12-03，Windows，WebView2 Runtime `158.0.4370.45`，宿主未提权、无企业策略）：

- `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9333` 能让参数进到
  `msedgewebview2.exe` 宿主进程的命令行，**但端口从不 bind**。加强制开关
  `--enable-features=msEdgeDevToolsWdpRemoteDebugging` 结果相同。
- 两个对照把原因隔离到 WebView2 宿主，不是本仓库或构建配置：同版本 Edge 用同一开关 bind 了
  `127.0.0.1:9444` 且 `/json/version` 返 200；另一个厂商的 Tauri + WebView2 应用（CC Switch）
  用同一环境变量得到同样的「参数在、端口不开」。

所以 Windows 档改走 UIA 树。它能读到的东西与 DOM 对得上：

- 真实窗口与几何：`window_bounds` 2560×1392；最小化时是一个哨兵值，必须等 `minimized:false`。
- 真实渲染：截图像素可判（实测 256 个不同字节值 / 5.34 MB 原始字节），不是「文件存在」。
- 前端真的进了 WebView2：DOM 自己的 `id`（`today-topic-input`、`desktop-navigation`）出现在 UIA 行上。
- 用户级输入真的驱动产品：点输入框拿到焦点 → 中文打字 → `[value="为什么天是蓝的"]` → 「开始学习」从 `enabled=false` 变成可点。
- 关闭走应用自己的「关闭」控件（实测 `via=close-control`），不是强杀。

三条实测限制，写在场景注释与运行 notes 里，不写成通过：

- **无页内 JavaScript**。`page` 工具在 Windows 上走 UIA，`query_dom` 只支持 `*` 与裸标签；本仓库未使用。
- **点击可以纯后台**。实测默认投递下点一个 tab 走的是 `UIA SelectionItem.Select`（无输入注入），
  前后系统焦点都留在 ChatGPT。
- **文本输入不能后台**。带 `role` 定位的 `type_text` 被明确拒绝（Tauri 窗口类拒绝后台 `text_input`）；
  不带定位的 `PostMessage` 会报「发出但无法验证焦点字段」，等于没证明什么。要真打字就得前台投递，
  而 `foreground_fallback` 只激活不还原，显式 `delivery_mode:"foreground"` 才在动作后还原。
- **启动不取走前台（已实测）**。`launch_app` 走 `SW_SHOWNOACTIVATE`，`active=false`，跑完焦点还在
  原来那个窗口；七步全流程里唯一必须借前台的是原生文件对话框里的路径打字（`set_value` 在系统
  `#32770` 对话框上不生效），2026-12-04 那次完整 run 记到 `foreground_seconds=1.58`，其余动作
  （点击、表单 `set_value`、关闭、读 UIA）都在后台完成。窗口仍然是 2560×1392 全屏，看得见但不抢焦点。
- **设不了隔离数据根**。`launch_app` 没有 env 参数，`ZHIFAN_IPC_DATA_DIR` 只能由 Linux 通道设置。
- **`LOCALAPPDATA` / `APPDATA` 覆盖不搬日志，也不搬 WebView2 profile**。把这两个变量指到运行目录，
  诊断日志仍在 `C:\Users\<用户>\AppData\Local\com.zhifan.desktop\logs\zhifan-desktop.log`，
  WebView2 的 profile 也仍在 `…\com.zhifan.desktop\EBWebView`：两者走 Windows 的 known-folder API，
  不读这两个环境变量。所以 Windows 档的日志归属只能按时间戳 / 字节偏移切片，不能靠「换 HOME」。
- **数据根隔离成立，但包自带 `data/` 仍会建出三个空目录**。`ZHIFAN_IPC_DATA_DIR` 生效：
  唯一落库点是 `<run>/data/index/zhifan.sqlite3`（含 `-wal`/`-shm`）；包自带 `data/` 关闭后仍是
  **0 个文件**，只多了 `documents/`、`index/`、`wrong_questions/` 三个空目录。判「数据根隔离成立」
  看文件数，不看目录数（#483 实测）。

复习卡的判据（#590）：`scripts/verify-desktop-cua.py` 的第 6/8/9/10 步不再假设「每题一张卡」。卡片身份只从应用
自己写下的事实读：作答回执的 `cardId`（`release_projection_service.practice_card_id` 的值）、`fsrs_cards.id`、
`fsrs_review_history`、`release_review_attempts`、`learning_observations`；「本次写入」与历史数据用第 5 步
作答前的 rowid 水位分开，因为便携包的 `data/` 不能被隔离。第 6 步的队列判据是双向的：卡已到期且今天没计过
复查就必须在今日到期卡上；今天已经计过复查的（`release_review_attempts.counts_toward_daily_limit=1`，只有复查
提交与闭卷自查会写）就必须不在。第 9 步从这条队列入口进复查页只做一次复查，第 10 步重启后断言「卡、复习历史、
当天 counted 复查都不许多，队列也不再派它」；跨日复查（第二天队列再要求这张卡）不在单次运行内。卡片身份规则
（`practice_card_id`、重指 `fsrs_cards.id` 的迁移）或题包作答的写入路径（`study_thread_practice_pack` 的回执、
观察、`release_review_attempts`）改动后要重跑这条 lane。

关闭链路（#485 起四条齐全）：点窗口标题栏的关闭控件后，诊断日志按序出现
`window.close_requested` → `app.exit_requested` → `window.destroyed` → `process.exit`，随后
`Get-Process -Name zhifan-desktop` 与 IPC worker 均无残留。

`process.exit` 在 #485 之前**永远不会出现**，不是样本不足：#483 在同一份日志里数到
`window.close_requested` 67 条、`process.exit` 0 条。原因是它写在 `app.run(...)` 之后，而
tauri 2.11.3 的 `App::run` 不返回，结束时直接 `std::process::exit`（`tauri-2.11.3/src/app.rs`），
那段代码不可达。#485 把 `app.exit_requested` / `process.exit` 两条挪进
`app.run(|_app, event| …)` 回调（`RunEvent::ExitRequested` / `RunEvent::Exit`），口径与事件名不变。
所以「原生关闭成立」的判据从「两行日志 + 无残留」恢复为「四条日志 + 无残留」。

实测（2026-12-06，Windows 便携包只换入本分支的未打包 release exe，其余不动；
关闭动作是 UIA 对标题栏「关闭」按钮的 `Invoke`，不是 `CloseMainWindow`、不是强杀）：
三次关闭 3/3 都是四条齐全且各一条，相邻间隔
`close_requested → app.exit_requested` 52–53 ms、`→ window.destroyed` 11–18 ms、
`→ process.exit` 32–37 ms；每次关闭后 `zhifan-desktop`、IPC worker、WebView2 宿主进程数都是 0。

## 4. 三档产物

| 档 | 产物 | 怎么来 | 证明了什么 | 边界 |
| --- | --- | --- | --- | --- |
| 开发模式 | `tauri dev` + Vite | `cd frontend && npx tauri dev` | 前端改动在真实 WebView 里的手感 | 不证明发布路径（HTTP 资源、debug 解释器解析顺序） |
| **未打包构建（默认）** | `frontend/src-tauri/target/release/zhifan-desktop` | `node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs build` | 与发布包同一个 release 二进制、同一套内嵌资源、同一条 IPC 链路 | 不含安装器与便携 Python |
| 正式发布包 | Windows exe + `.portable-python` | `scripts/package_windows_portable.ps1`（Windows 前台） | 用户实际拿到的东西 | 用 cua 通道跑（§3.1），不跑学习旅程 |

未打包构建是 Linux 通道的默认验证对象：它不需要生成安装包，却跑的是发布同一条代码路径。
正式包靠 Windows 的 cua 通道（§3.1）验，只证桌面表面；解压不要用 `Expand-Archive` 往 drvfs 写，
>15 分钟会被超时打断而留下一棵看着完整的半棵树（实测：exe 在位，但 `site-packages` 只有 354/44885，
应用报「本地服务启动超时」）。用 Windows 自带 `tar.exe -xf`，同一台机器 107 秒。

### 4.1 日常开发用哪层、发布候选用哪层（实测）

下表的数都是 2026-12-06 在 `chore/332-feedback-loop`（base `b11cbb04`）上单次实测，
测量脚本与逐条日志在 `.logs/332/`（git 忽略，只在本机留存）。不是估算，不是历史日志。

| 用途 | 用哪层 | 命令 | 实测耗时 | 这一层证明了什么 |
| --- | --- | --- | --- | --- |
| 改样式 / 文案，看效果 | Vite dev + 浏览器 | `cd frontend && npm run dev` | 文案 **0.2 s**、CSS **0.54 s**（n=5 中位，文件写入→浏览器 DOM 真的变了）；冷启动 1.0 s | 页面在真实浏览器里的样子 |
| 前端交互，要一条完整旅程 | `verify-backend-flow.sh` + Playwright | `VERIFY_BROWSER=1 VERIFY_DRIVER=playwright bash scripts/verify-backend-flow.sh` | **17.6 s**（n=2） | 上传→组织教学→学习→笔记→刷新→后端重启恢复，40+16 条断言 |
| 后端判定 | 定向 pytest | `cd backend && .venv/bin/python -m pytest tests/<file>::<test>` | 单函数 **1.16 s**、单文件 16 条 **2.32 s**（n=3） | 领域逻辑的断言 |
| 后端判定，要在真实 HTTP 上看 | `dev-backend.sh` 热重载 | `ZHIFAN_DEV_PORT=<port> bash scripts/dev-backend.sh` | 改一个 `.py` → 服务可用 **1.07 s**（n=3） | 真实服务带新代码回答 |
| 真实桌面壳里的手感 | 未打包 release 构建 | `harness.mjs build` 后 `harness.mjs launch` | 改 1 个 `.tsx` → 窗口里看到并点动 **28.5 s**（增量构建 27.46 s + 启动 0.98 s）；冷构建 119.85 s | 发布同一条 Rust + IPC + 内嵌资源链路 |
| 桌面壳的变化，不看打包 | 同上，第二次及以后 | `harness.mjs run <scenario> --no-build` | 复用已有二进制，只付场景时间 | 同上 |
| Windows 真机表面 | cua 通道（§3.1） | `harness.mjs windows --package <目录> --with-input` | **24.5–27.2 s**（12 项含一次真输入与干净退出） | 便携包真的在 WebView2 里跑起来、点得动、关得干净 |
| 发布候选 | 完整便携包 | `scripts/package_windows_portable.ps1`（Windows 前台） | **10 分 33 秒**（本次一次；历史 12 分 50 秒），zip 705 MB | 用户实际拿到的东西 |

结论：日常改动的最短闭环是**第一行（前端）和第三行（后端）**，都不产生构建产物。
真实桌面壳只需要一次**增量**重建（27.5 s），不是打包（10.5 分钟）。便携包只在发布候选时建一次。

这一轮的边界：

- **`tauri dev` 没有实测**（§4 表格第一行的「开发模式」）。`tauri.conf.json` 的 `devUrl` 固定
  `http://localhost:5173`、`beforeDevCommand` 固定 `npm run dev`，5173 是保留端口，仓库里也没有可换端口的
  桌面 dev 脚本。补这个入口要先让这两个值可配。
- 上表「首次 / 增量」的差只在前端构建（27.46 s）与冷构建（119.85 s）之间；后端与浏览器两层没有构建，
  首次只是 OS 缓存冷，差 0.3–0.8 s。
- 同机并发任务会显著改变后端数字：`loadavg` 6.8 时单文件 2.32 s，20 时 3.06 s。对比数字前先看机器空不空。


## 5. 隔离与生命周期

每次运行一个目录 `.logs/verify-desktop/<run-id>/`，其中 `home/`、`data/`、`evidence/`、`driver.log`、`state.json`。

| 隔离项 | 手段 | 判据 |
| --- | --- | --- |
| 应用数据 | `ZHIFAN_IPC_DATA_DIR=<run>/data` | 运行结束后仓库 `data/` 指纹不变（`repo-data-before/after.json`） |
| 应用 HOME | `HOME`、`XDG_*` 指向 `<run>/home` | 窗口状态、诊断日志、缓存都落在运行目录 |
| 模型凭据 | 进程环境白名单，`DEEPSEEK_API_KEY` 一类不在白名单 | `provider_calls=0`；设置页显示「Agent 暂不可用」 |
| 进程 | 记录驱动 PID；退出按进程组 TERM→8s→KILL | 不按进程名杀；`ss` 显示端口已释放 |
| 并发 | `.logs/verify-desktop/active-run.json` 锁 | 第二次运行直接报已有实例，不抢上下文 |
| 二进制 | 源码比二进制新时先构建 | `doctor` 报 `binary-fresh` |

Python 解释器由 `ZHIFAN_PYTHON_PATH` 指向 `backend/.venv/bin/python`：release 构建不会自己去 `PATH` 里找解释器，
这是未打包档与正式包（自带便携 Python）的差别之一，Doctor 会检查后端是否真的起来了。

## 6. 三类测试，不许混报

| 类别 | 入口 | 可以断言 | 不可以 |
| --- | --- | --- | --- |
| 确定性业务 | 本 Skill 场景、`scripts/verify.sh` | 资源 ID、计数、revision、理由码、路由、可见文案 | 用模型输出当断言 |
| Mock / Replay | [`LLM_SMOKE_TEST.md`](LLM_SMOKE_TEST.md)、假 Provider 脚本 | 请求形状、回退、错误映射、回放内容 | 声称教学质量 |
| 真实模型教学质量 | `scripts/run_coach_evals.py --run --allow-real-model-cost`（需授权） | 样本 + 人工评分 | 给 `PASS` |

`provider_calls` 是分界线：前两类跑完必须为 0。不为 0 说明隔离失效，先修隔离再谈结论。

## 7. 探索性测试

Agent 以**首次使用者**身份操作：只给目标和空运行目录，不给操作路径，不读源码找入口。
入口是 `scripts/explore.mjs`（`ui` / `click` / `type` / `file` / `shot` / `note` / `back` / `url` / `api`）。
产出是「我想做什么 → 看到什么 → 卡在哪」的记录 + 截图，落在运行目录的 `evidence/explore/`，
可直接变成 issue 的复现材料。探索发现的问题不修，先记录。

## 8. 场景与验收

场景清单、每个场景的句柄与结束状态在
[功能地图](../.claude/skills/verify-zhifan-desktop/features/README.md)。当前已覆盖五条确定性场景：

| 场景 | 覆盖的用户目标 | 结果 |
| --- | --- | --- |
| `material-journey` | 资料陪学、笔记、无 Provider 边界、断点恢复 | 见 §9 |
| `free-journey` | 自由学习、掌握评估、证据账本、版本绑定恢复 | 见 §9 |
| `practice-journey` | 练习与反馈、无模型题包边界、手动出题提示与作答回执、笔记出处 | 见 §9 |
| `review-journey` | 今日复习与排期、真实错答生成到期卡、到期复查作答反馈、学习地图单元复习会话的工作区激活/作答/回读/结束与重启一致 | 见 §9 |
| `shell-journey` | 桌面壳窗口几何持久化恢复、设置诊断日志读取与清除、失焦对比度衰减（无托盘标不适用） | 见 §9 |

未跑通的目标（练习/反馈、复习会话、桌面壳设置页）在功能地图里是 `NOT RUN`，不是通过。

## 9. 本轮执行记录

环境：Linux（WSL2 + WSLg）；`WebKitWebDriver` 2.52.6 与 `libwebkit2gtk-4.1` 同版本；未打包 release 构建；
无 Provider；候选 `3c9f7d35`，worktree 干净（`candidateDirty: false`）。

| 场景 | 运行目录（git-ignored） | 结论 |
| --- | --- | --- |
| `material-journey` | `.logs/verify-desktop/20261202-123651-clean-material/` | `PASS`：20 条检查全过，11 张截图 + 结构，含重启后两个入口续学 |
| `free-journey` | `.logs/verify-desktop/20261202-123708-clean-free/` | `PASS`：14 条检查全过，仪器被拒理由码、可执行仪器、两条证据、重启回到同一版本 |
| `practice-journey` | `.logs/verify-desktop/20261202-143855-practice/`（候选 `f377bf4c`） | `PASS`：18 项检查全过，8 张截图；手动出题/提示/作答/笔记出处落库并重启恢复；无 Provider 题包与点评显式拒绝且 `provider_calls=0`（需模型题包与 `learning_observations` 标 `NOT RUN`） |
| `review-journey` | `.logs/verify-desktop/20261202-145210-review/`（候选 `b9b52dd`） | `PASS`：17 项检查全过，7 张截图；自由探索错答真实造卡 → 排期写入 `review_schedules` → 跨 3 分钟窗口到期作答反馈 → 重启后队列与 `schedule` 一致；`provider_calls=0`、`review_tasks=0`（跨 UTC 日释放标 `NOT RUN`） |
| `shell-journey` | `.logs/verify-desktop/20261202-150142-shell/`（候选 `0161bcd`） | `PASS`：13 项检查全过，6 张截图；窗口几何写入 `window-state.json` 并重启恢复（记录 WSLg GTK3 CSD `+52×+99` 边距漂移）、诊断日志读取与清除归零、失焦只衰减壳层对比度（`0.78` vs 正文 `1`）、系统托盘不适用 |

两条运行的共同硬事实：`study_threads` 只增加 1（重复「开始学习」不新增）、`note_revisions` 记录了正文、
`provider_calls` 全程 0、仓库 `data/` 指纹前后一致（`repo-data-before.json` / `repo-data-after.json`）。

§9 表的 2026-12-02 那一轮不含工作区复习会话。同日追加的一次 `review-journey` 运行（#120）覆盖了它：

| 场景 | 运行目录（git-ignored） | 结论 |
| --- | --- | --- |
| `review-journey` | `.logs/verify-desktop/20261203-144941-review-merged/`（候选 `c4384fa5`，已并入 #387 的合并树） | `PASS`：25 项检查全过，11 个 proof；在原到期卡与排期闭环之外，新增学习地图单元「为这个单元开始复习」→ 工作区 `review` 标签 `prepared` 即 `active` → 保存回答写入 `review_session_responses` 并按 API 回读 → 草稿清空 → 结束这一轮后会话 `completed` 且回答仍可见 → 重启后重读仍为 `completed` 且保留 1 条回答；`provider_calls=0`、`review_tasks=0`、仓库 `data/` 指纹一致 |

引用时必须连候选 SHA、档位、场景一起引；不要写成「桌面已验证」。

## 10. 已知限制

- **Windows 档走 cua 通道**：`msedgedriver` 需要 WebView2 从不打开的 DevTools 端口（实测见 §3.1），已排除；
  cua 经 UIA 能读到 DOM 与可操作元素，已跑到 PASS。但它有实测限制（无页内 JS、文本输入要前台、
  设不了隔离数据根），所以只证桌面表面，不写学习旅程的通过结论。
- **正式发布包**：安装器、便携 Python、签名不在本 Skill 范围。
- **录像**：帧序列为主路径，`ffmpeg` 只影响能否额外得到一个视频。见 §10.1。
- **无显示服务**：没有 `DISPLAY`/`WAYLAND_DISPLAY` 的环境报 `BLOCKED`，不降级成浏览器验证冒充桌面。
- **导入格式**：只验证 Markdown；PDF/DOCX/PPTX `NOT RUN`。
- **模型质量**：不在本轮范围。

### 10.1 帧序列与录像

`--record` 会在每 1.2 秒以及每次 `proof()` 抓一帧，写到 `evidence/frames/frame-NNNNN.png`，并同时维护 `evidence/frames.json` 索引：

```json
{
  "scenario": "material-journey",
  "intervalMs": 1200,
  "frameCount": 11,
  "video": null,
  "videoNote": "not assembled: ffmpeg unavailable (spawn ffmpeg ENOENT)",
  "frames": [
    { "frame": 1, "at": "…", "afterAction": 1, "path": "frames/frame-00001.png", "bytes": 77611 }
  ]
}
```

`afterAction` 是该帧之前 `actions.jsonl` 的最后一行序号（0 表示第一个动作之前）。靠它可以从一个帧回到产生它的那次操作，而不是翻一堆同名图。

**没有 ffmpeg 是主路径，不是故障。** 索引与帧序列本身就是可回放的最小证据；要视频时任何工具都能合成，例如：

```bash
ffmpeg -framerate 1 -i evidence/frames/frame-%05d.png -c:v libvpx-vp9 session.webm
```

装了 `ffmpeg` 时 `stopRecording()` 会额外汇编 `session.webm`。选 webm 而非 mp4：VP8/VP9 编码器随 ffmpeg 自带，H.264 常要另装编码库。

**保留策略**（`applyRetention`，在拿到最终状态后执行）：

| 运行结果 | 帧 |
| --- | --- |
| `PASS` | 只留第一帧与最后一帧；`frames.json` 仍记录全部帧与各自对应的动作 |
| `FAIL` | 全部保留 —— 出错那一刻正是要看的东西 |

**上限**：默认 1.2 秒一帧、最多 600 帧（约 20 分钟）。到达上限时停止录制并往 `actions.jsonl` 写一条 `recording-stopped`，写明原因，不做静默截断。640×480 级别的一帧约 80–110 KB，因此一次失败运行的上限量级约 65 MB；`PASS` 运行固定两张。

录像与帧序列只留在本地 `.logs/`，不进 PR 证据，也不进 nightly 的 artifact 白名单以外的地方。

### 10.2 探索性运行

`explore.mjs` 以「第一次使用者」身份走界面，产出固定结构，不再是自由文本流水账：

- `evidence/explore/exploration.md`：环境（候选、窗口尺寸、主题、减弱动效、聚焦）、走过的路径（每步意图 / 操作 / 期望 / 实际 / 截图）、障碍清单。
- `evidence/explore/exploration.json`：同一份事实的机读版本。

障碍类别固定五类，与分流方式一一对应：

| 类别 | 含义 |
| --- | --- |
| `cannot-complete` | 走到这一步就卡住，没有别的路径 |
| `needs-guessing` | 界面没说，只能靠试 |
| `copy-unclear` | 字都在，但不知道要我做什么 |
| `visual-anomaly` | 重叠、截断、闪动、对齐错位 |
| `needs-model` | 只有配了 Provider 才能继续 |

一条障碍转成 issue 起草（**只打印到 stdout，从不提交**）：

```bash
node .claude/skills/verify-zhifan-desktop/scripts/explore-to-issue.mjs <run-dir> --obstacle <n>
```

自动建 issue 会把一次走查变成一堆低信号条目，所以这一步刻意留给人。

**探索性运行不是回归证据。** 它没有断言，不能作为「已验证」引用。修完之后要在 `features/` 对应功能地图上补一条可复跑的断言，而不是重跑探索当作通过。

## 11. CI 策略

- PR 与 `main` 推送**不**跑本 Skill：仍是 [TEST_GATE](TEST_GATE.md) 的定向门禁（含 Rust + `--no-bundle` 构建）。
- 桌面验证是操作者在需要时的动作（桌面/IPC/打包相关改动、发布前）。它比 Tier 2 全量更贵，因为它驱动真实窗口。
- 若要接自动化，接在 nightly 的自托管 Linux runner 上，并且只跑确定性场景；真实模型评估永不进 CI。
  接入后的批次、范围与失败读法见 §12。
- Windows 的 cua 通道**不进任何批次**：它需要 Windows 交互桌面和用户级守护进程，跑起来有全屏窗口，
  真打字时还要借一次前台。
  它是操作者在本机跑的通道，结论写进 Issue，不写成 nightly 通过。

## 12. Nightly

入口：`.github/workflows/desktop-nightly.yml`，每日 18:43 UTC 一次（避开 `architecture-gate.yml` 19:17 UTC 的
全量 Tier 2），加 `workflow_dispatch` 手动触发。PR 与推送的门禁不变，仍是 [TEST_GATE](TEST_GATE.md)。

只跑确定性、无模型的批次：

| 任务 | 证明什么 | 需要窗口 |
| --- | --- | --- |
| `material-journey` 场景 | 桌面壳 + IPC 下的资料陪学、笔记、无 Provider 边界、重启续学 | 是 |
| `free-journey` 场景 | 能力目标、仪器拒绝理由码、证据账本、版本绑定恢复 | 是 |
| `practice-journey` 场景 | 有来源线程的测验视图、无模型题包边界、手动出题、提示、作答回执、笔记出处、重启恢复 | 是 |
| `review-journey` 场景 | 错答生成到期卡、排期设置、今日学习台到期复查、越过 3 分钟窗口作答、学习地图单元复习会话的工作区激活/作答/结束、重启一致 | 是 |
| `shell-journey` 场景 | 窗口几何持久化、设置页诊断日志读取与清除、失焦衰减对比度 | 是 |
| IPC 旅程（`backend/tests/test_ipc_journey.py`） | Python worker 单独走完同一条学习路径 | 否 |

两个 job：`ipc-journey`（6 分钟上限，不需要显示服务）与 `desktop-journeys`（15 分钟上限，含一次构建）。
单场景 6 分钟由 `timeout 6m` 限定；构建在场景预算之外，五个场景复用同一个未打包二进制。
场景用 `--record` 跑，证据里有帧序列。

**五个场景串行，不能并行**：harness 持有单实例锁（`.logs/verify-desktop/active-run.json`），
WebKitWebDriver 一次只允许一个自动化上下文。所以 `practice` / `review` / `shell` 接在 `material` → `free`
之后，五个场景在同一个 job 里串行，没有拆成并行 job。

```bash
# 场景（workflow 里逐条执行，--label 带 nightly 前缀）
timeout 6m node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs \
  run material-journey --label nightly-material --record
# IPC 旅程：pytest 的 tmp_path 指到 .logs/，失败那晚的证据不会被 workspace 一起丢掉
bash scripts/backend-python.sh -m pytest tests/test_ipc_journey.py \
  --basetemp="$GITHUB_WORKSPACE/.logs/ipc-journey/pytest"
```

### 12.1 时长与上限

- **历史实测（双场景，仅作历史证据）**：[run 47028686393](https://github.com/RedpoQ/zhifan-learning/actions/runs/47028686393)
  的 `desktop-journeys` job 共 **201 秒**，拆开是 setup 48 秒 + 构建 **110 秒** +
  `material-journey` **14 秒** + `free-journey` **11 秒** + 收尾与 artifact 上传 18 秒。
  那一晚只有两个场景，**不覆盖** `practice` / `review` / `shell`。
- **`review-journey` 的 180 秒等待来自代码，不是实测**：后端 `REVIEW_WINDOW` 为 3 分钟，
  驱动要等到 `due_at + 180s` 之后才提交答案。
- **五场景实测**：[run 47053498644](https://github.com/RedpoQ/zhifan-learning/actions/runs/47053498644)
  的 `desktop-journeys` job 共 **488 秒（8 分 08 秒）**，五个场景全部 `success`。拆开是：
  构建 **159 秒**、`material-journey` **18 秒**、`free-journey` **14 秒**、`practice-journey` **21 秒**、
  `review-journey` **199 秒**（含那 180 秒窗口等待）、`shell-journey` **9 秒**，其余为 setup 与上传。
  五个场景本身合计 261 秒，构建占三分之一。

**`timeout-minutes: 15` 经实测确认可用。** 五场景整批 488 秒，余量约 7 分钟。要留意的不是平均情况而是
冷构建：runner 每夜全新 checkout，构建在 110–160 秒之间波动；某夜构建明显变慢时，被挤压的是余量而不是场景。
一旦实测超过 ~14 分钟，应提高 job 上限，而不是压缩单场景的 `timeout 6m`。

注意 job 级超时与单场景 `timeout 6m` 的差别：单场景超时只杀那一步，`Stop a scenario that hit its time limit`
与 artifact 上传（都是 `if: always()`）仍会跑；**job 级超时会把 job 一起收掉，后面的收尾与上传都不跑**。
读到「没有 `verify-desktop` artifact」的 run，先看 job 结论是不是 timed out。

### 12.2 为什么桌面场景仍然不进 PR 门禁

- 需要真实窗口（WSLg/X11）加一次 Rust release 冷构建（历史 110 秒），比 [TEST_GATE](TEST_GATE.md)
  的定向门禁贵。
- harness 的单实例锁让场景只能串行，五个场景在同一个 job 里依次跑。
- 依赖显示服务、`WebKitWebDriver`、`webkit2gtk`，失败可能来自环境而不是改动；放进 PR 门禁会把环境问题
  算成代码问题。
- 不占窗口的传输证据由 IPC 旅程覆盖，nightly 补的是「真实窗口那一段」，属于定时与按需验证。

**不跑什么**：

- 需要 Provider 的场景、`scripts/run_coach_evals.py --run`、任何真实模型调用。
- `restart-continue-journey`（#442 跨重启继续学）：它的 A2 项要求「用应用自己的关闭控件退出」，Linux 通道上做不到
  （产品无应用内退出控件、WSLg 的 Weston 标题栏 WebDriver 点不到、Tauri `window.close()` 被 ACL 拒绝），
  当前跑出来是 `FAIL`，进 nightly 只会把每晚变红。断言与缺口见
  [断点恢复功能文件](../.claude/skills/verify-zhifan-desktop/features/resume-restart.md)，操作者按需手动执行。
- Windows 原生验收：本 runner 是 Linux，没有 Windows 侧驱动会话。Windows 档在 Windows 上用 cua 通道（§3.1）
  由操作者本机跑，不进 nightly。
- 探索性 REPL `.claude/skills/verify-zhifan-desktop/scripts/explore.mjs`：它没有可判定的断言，nightly 跑它只烧时间。

桌面 job 先解析显示（继承的 `DISPLAY`，否则用 repo variable `ZHIFAN_CI_DISPLAY`，默认 `:0`），
再检查 X11 是否可连接或 Wayland socket 是否存在，最后用 harness 的查找规则检查
`WebKitWebDriver`。缺一环就以 `BLOCKED: 无可显示环境` 失败，诊断记录在 `preflight.log`。

自托管 runner 与登录用户是**同一个 uid**，WSLg 的 Xwayland socket 权限为 `srwxrwxrwx`，
所以补 `DISPLAY=:0` 就能连，不需要 `XAUTHORITY`、不需要 Xvfb、不需要 root。服务进程唯一缺的就是
这个环境变量。代价是场景窗口会真的出现在操作者桌面上；需要彻底隔离时改用 Xvfb，但本机没有安装。
**操作者注销或 WSLg 不可用时这条会失败**，那是真实限制，不要用跳过掩盖。

**失败怎么读**：

1. 先看是哪个 job。`ipc-journey` 失败是传输或断言问题；`desktop-journeys` 失败可能是环境（显示服务、工具链）、
   构建或场景，三者看不同的日志。
2. 下载 artifact：`ipc-journey` → `.logs/ipc-journey/`（`pytest.log` 与用例 tmp 目录下的 `evidence/result.json`）；
   `verify-desktop` 在成功或失败时都上传日志和 `<run-id>/evidence/` 的截图、`.ui.txt`、
   `actions.jsonl`、`result.json`。隔离 profile 和数据目录留在 runner。
3. 场景失败按 §5 的 Doctor 与 §6 的证据标准读，不要只看最后一张截图。
4. 场景被 `timeout` 杀掉时，`Stop a scenario that hit its time limit` 那一步按锁文件收尾；
   看它输出的 `STOPPED` / `PARTIAL` 判断进程是否清干净。

**已知限制**：runner 的工作区每晚是新的，Rust release 构建是冷的。构建与五个场景共用 job 的
`timeout-minutes`（见 §12.1，该上限对五场景的适用性待确认）。构建超出上限时 job 在构建步骤失败，
那不是场景失败；修法是给 runner 一个跨运行共享的 `CARGO_TARGET_DIR`，不在本文件范围内。
