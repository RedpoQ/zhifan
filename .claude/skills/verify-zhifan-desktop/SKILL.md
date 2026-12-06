---
name: verify-zhifan-desktop
description: 知返桌面（Tauri）真实应用验证。需要证明「桌面用户路径真的可用」而代码测试不能证明时使用；用 WebKit WebDriver 驱动未打包的正式二进制，覆盖真实窗口、Rust 外壳、Python IPC worker、隔离数据目录、截图与只读数据库取证。
---

# 验证知返桌面应用

代码测试、CI 和浏览器验收都不能证明桌面应用可用：桌面走的是 `React → Tauri command → Rust → NDJSON → Python worker → FastAPI`，
不启动 uvicorn、不绑业务端口，前端由安装包内嵌资源提供。本 Skill 用 **真实二进制 + 真实窗口 + 真实 IPC** 证明用户路径。

它不替代另外两件事：

| 已有的东西 | 管什么 | 什么时候用 |
| --- | --- | --- |
| `.claude/skills/verify/SKILL.md` | 浏览器里的同一套产品行为（HTTP 传输） | 业务逻辑、页面交互的日常验收 |
| `docs/TEST_GATE.md` | 机械门禁（lint、pytest、Vitest、Rust、no-bundle 构建） | 每次改动 |
| 本 Skill | 桌面壳、IPC 传输、进程与数据隔离、真实窗口里的用户路径 | 桌面交付、IPC/打包/启动相关改动、用户报「装好的应用里不对」 |

产品事实以源码和 [`features/`](features/README.md) 为准，不按历史文档推定已实现。

## 1. 先选场景，再动手

1. 读 [`features/README.md`](features/README.md)，挑与被改动面相关的场景文件。一个方便入口通过不等于整个功能通过。
2. 记录候选身份：`git rev-parse HEAD`、`git status --short`。Launch 会把它们写进证据。
3. 无 Provider 的运行只能证明本地路径与真实的不可用提示。模型讲解、真实教练回复、AI 出题属于 §9 的第三类，默认不跑。

可用场景（`list` 子命令是唯一权威）：

| 场景 | 证明什么 | 需要模型 |
| --- | --- | --- |
| `material-journey`（`scripts/drive/material-journey.mjs`） | 导入资料 → 组织教学 → 开始学习 → 坑点笔记自动保存 → 重启后从两个入口续学 | 否 |
| `free-journey`（`scripts/drive/free-journey.mjs`） | 无资料线程的能力目标 → 仪器被拒理由码 → 可执行仪器 → 证据账本 → 重启回到同一版本 | 否 |
| `practice-journey`（`scripts/drive/practice-journey.mjs`） | 有来源线程测验视图 → 题包未生成态与缺模型文案 → 独立检验手动出题 → 提示 → 作答回执 → 笔记出处 → 重启恢复 | 否 |
| `review-journey`（`scripts/drive/review-journey.mjs`） | 能力目标错答真实生成到期卡 → 排期设置（3 天后 / 明天）→ 今日学习台到期复查 → 跨 3 分钟窗口作答 → 学习地图单元复习会话（工作区激活 / 作答 / 回读 / 结束）→ 重启一致 | 否 |
| `restart-continue-journey`（`scripts/drive/restart-continue-journey.mjs`） | #442 跨重启继续学：错答入队后跨关闭保持同一 `cardId`/`due_at` → 今日学习台点卡回到原 objective 版本与原作答 → 再答推进 `due_at` → 重开无重复线程/作答。关闭动作只能走驱动（应用内关闭控件在本通道 `NOT REACHABLE`，见 `features/resume-restart.md`） | 否 |
| `shell-journey`（`scripts/drive/shell-journey.mjs`） | 改窗口几何与持久化恢复 → 设置页诊断日志读取与清除 → 失焦仅衰减壳层对比度（无托盘标不适用） | 否 |

## 2. 三档产物：先分清你验证的是哪一档

| 档 | 产物 | 怎么来 | 能证明 | 不能证明 |
| --- | --- | --- | --- | --- |
| 开发模式 | `tauri dev` + Vite | `cd frontend && npx tauri dev` | 前端改动在真实 WebView 里的手感 | 不证明发布路径：`devUrl` 是 HTTP，资源不内嵌，Rust 用 debug 的 Python 解析顺序 |
| 未打包构建（默认档） | `frontend/src-tauri/target/release/zhifan-desktop` | `node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs build` | 与发布包同一个 release 二进制、同一套内嵌资源、同一条 IPC 链路；少了安装器与便携 Python | 不证明 MSI/便携包的安装、便携运行时与签名 |
| 正式发布包 | `zhifan-desktop.exe` + `.portable-python` | `scripts/package_windows_portable.ps1`（Windows 前台） | 用户实际拿到的东西 | 本 Skill 在 Linux 上不跑这一档 |

本 Skill 默认驱动 **未打包构建**：它是唯一能在 Linux/WSL 上完整跑通、又和用户拿到的东西差最少的产物。
Windows 档走 cua 通道（§5.1，`scripts/drive/windows-surface.mjs`）：`msedgedriver` 依赖的 WebView2 调试端口实测打不开，已排除；cua 经 UIA 已实测跑通。默认只跑不借前台的子集，输入链路放在 `--with-input` 后面。

## 3. Launch

一次启动 = 一个隔离运行目录 + 一个 WebDriver 进程 + 一个应用进程。

```bash
node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs run material-journey --label material --record
```

`run` = 构建（缺失或过期时）→ `launch` → `drive` → `stop`，返回码 0 表示场景通过。分步用法：

```bash
node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs build
node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs launch --label manual
node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs drive free-journey --run <run-dir>
node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs stop <run-dir>
```

启动做了什么，逐条可核对：

- 运行目录 `.logs/verify-desktop/<run-id>/`，内含 `home/`、`data/`、`evidence/`、`sample.md`、`driver.log`、`state.json`。
- 应用环境只有白名单变量 + 隔离项：`HOME`、`XDG_*` 指向 `<run>/home`，`ZHIFAN_IPC_DATA_DIR=<run>/data`，
  `ZHIFAN_REPO_ROOT`、`ZHIFAN_PYTHON_PATH=backend/.venv/bin/python`、`TAURI_WEBVIEW_AUTOMATION=true`。
  **Provider 密钥不继承**（`DEEPSEEK_API_KEY` 一类变量根本不在白名单里），隔离数据根里也没有 provider 行。
- 渲染用软件光栅（`WEBKIT_DISABLE_DMABUF_RENDERER=1`、`LIBGL_ALWAYS_SOFTWARE=1`）：WSLg 没有可用 GPU 节点，不开这两项 WebView 在第一次绘制前就退出。
- 就绪标准不是进程存在：`GET /session/{id}/url` 必须是 `tauri://localhost`（内嵌资源，不是 devUrl），且 `GET /api/version` 经
  IPC 返回 200（Python worker 已应答）。任一不满足就报 `BLOCKED`，不进入驱动。

依赖缺失时输出 `BLOCKED` 并说明缺什么：不装依赖、不换解释器、不杀占用端口的进程、不动真实 `data/`。

## 4. Doctor

```bash
node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs doctor <run-dir>
```

只读检查，任何异常先跑它：state 文件、驱动 PID 存活、端口归这个 PID 所有（`ss -ltnp`）、会话 URL 是 `tauri://`、
IPC 后端可答、应用诊断日志里最后一次 `process.start` 之后有 `backend.autostart.finished ok=true`、隔离数据根里有 `<run>/data/index/zhifan.sqlite3`、
二进制不比源码旧、数据库可读。清理之后再跑会报 `driver-pid: FAIL` —— 那是预期的「进程已经关了」，不是故障。

异常时读 `<run-dir>/evidence/` 的截图与 `.ui.txt`、`<run-dir>/driver.log`、`<run-dir>/home/.local/share/com.zhifan.desktop/logs/zhifan-desktop.log`。
不要凭端口占用猜进程归属。

## 5. Drive

驱动原语在 `scripts/lib/act.mjs`，只有用户真能做的事：点有名字的控件、往输入框打字、往真实 `type="file"` 输入框挂文件、浏览历史后退。
读取只有三个来源：屏幕、应用自己的 IPC 传输（`window.__TAURI__.core.invoke('ipc_send', …)` 的 GET）、以 `mode=ro` 打开的 SQLite。

稳定句柄优先级：`data-testid` > `aria-label` / `id` / `href` > 可见文本 > 坐标（不用）。已有实例：

- 文件输入：首页 `input[type="file"]`（快速开始卡片）。
- 组织教学 / 开始学习 / 阅读完整正文：资料地图里的按钮与链接。
- 工作台视图：`[data-testid="workbench-view-model"]`、`workbench-view-quiz`、`workbench-view-pitfall`。
- 坑点笔记：`[aria-label="坑点笔记正文"]`，保存状态 `[data-testid="draft-save-status"]` 的文本「已自动保存」。
- 能力目标：`[data-testid="thread-objective-section"]`（版本在 `data-objective-version-id`）、`objective-seal`、`objective-instrument-generate`、
  `objective-instrument-refusal`（理由码在 `data-objective-instrument-code`）、`objective-answer-input`/`objective-answer-submit`、`objective-evidence-record`（`data-contribution`）。
- 续学入口：`[data-testid="today-continue-list"] a[href="/threads/<id>"]` 与 `a[href="/threads/<id>"]`。

重启恢复是桌面特有的一步：`restartApp()` 删会话（驱动会关掉应用）再用同一运行目录开会话，得到新进程、同一数据根。
续学必须走正常入口（继续卡片或学习线程列表），不能用 URL 拼回原线程假装恢复。

**这条路径不是应用自己的关闭控件**：`restart-continue-journey` 的 A2 项要求「用应用自己的关闭控件退出」，
本通道做不到，证据与原因写在 [`features/resume-restart.md`](features/resume-restart.md)：产品没有应用内退出控件，
窗口标题栏由 WSLg 的 Weston 合成（WebDriver 只能操作页面内容），Tauri 的 `window.close()` 被 ACL 拒绝，
删会话后应用诊断日志里 `window.close_requested` / `app.exit_requested` / `process.exit` 一个都没有。
要证 A2 只有两条路：产品露出应用内退出控件，或改用 Windows cua 通道点窗口自己的关闭按钮（§5.1）。

**探索性测试（首次使用者身份）**：不给操作路径，只给目标和一个空运行目录。

```bash
node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs launch --label explore
node .claude/skills/verify-zhifan-desktop/scripts/explore.mjs <run-dir>
```

`explore.mjs` 是一个按行输入的小命令行：`ui` 打印当前屏的可交互结构，`click <css>`、`type <css> <文本>`、
`file <css> <路径>`、`shot <name>`、`step <意图>`、`expect <文本>`、`actual <文本>`、`obstacle <类别> <描述>`、
`note <文本>`、`back`、`url`、`api <GET 路径>`、`quit`。探索时不要读源码找路径，先按屏幕上的名字走。

记录有固定结构，写在 `<run-dir>/evidence/explore/`：

- `exploration.md`：环境（候选、窗口尺寸、主题、减弱动效）、走过的路径（每步意图/操作/期望/实际/截图）、障碍清单。
- `exploration.json`：同一份事实的机读版本。
- 障碍类别固定五类：`cannot-complete`、`needs-guessing`、`copy-unclear`、`visual-anomaly`、`needs-model`。

一条障碍转成 issue 起草（只打印，不提交）：

```bash
node .claude/skills/verify-zhifan-desktop/scripts/explore-to-issue.mjs <run-dir> --obstacle <n>
```

**探索性运行不是回归证据**：它没有断言，不能作为「已验证」引用。修复要在功能地图上补一条可复跑的断言。

### 5.1 Windows 通道（cua）

Linux 通道在 Windows 上跑不了：WebView2 从不打开 DevTools 端口，`msedgedriver` 无从附着
（实测与对照矩阵见 [`docs/DESKTOP_VERIFICATION.md`](../../../docs/DESKTOP_VERIFICATION.md) §3.1）。
Windows 改用 cua-driver 读 UIA 树，只证桌面**表面**，不重跑学习旅程。

```bash
# 驱动属于机器，不进仓库；缺它就 BLOCKED，不静默跳过
export ZHIFAN_CUA_DRIVER='<cua-driver 可执行文件>'

# 默认：只读观测，10 项，纯后台可跑，不碰系统焦点
node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs windows \
  --package <便携包目录>

# 追加输入链路：12 项，借一次前台再还原
node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs windows \
  --package <便携包目录> --with-input
```

拿驱动（Windows 侧，免 sudo）：

```powershell
irm https://cua.ai/driver/install.ps1 | iex     # 可先 $env:CUA_DRIVER_RS_VERSION 钉版本
```

它从 `trycua/cua` 的 Releases 装，用目录 junction 分层，升级只改指向。默认落在
`%LOCALAPPDATA%\Programs\Cua\cua-driver\bin\cua-driver.exe`；不想动机器默认位置时，用
`CUA_DRIVER_RS_HOME` 与 `CUA_DRIVER_RS_INSTALL_DIR` 把它装到隔离目录，再把
`ZHIFAN_CUA_DRIVER` 指过去。本轮实测版本 `0.73.0`。

驱动守护进程不用手动起：场景的 preflight 会 `ensureDaemon()`，冷机器直接 `PASS`。

`--with-input` 写在最后（或紧跟另一个 `--flag`）：`harness.mjs` 的 `parseArgs` 会把紧跟其后的非 `--`
开头 token 当成它的值，`--with-input x` 会吞掉 `x`。

两个子集按「要不要借前台」切：

| 子集 | 检查（`checks.json` 的 `name`） | 前台 |
| --- | --- | --- |
| 默认 | `package: 便携包带自己的解释器`、`package: 主程序在位`；`window: 有标题`、`window: 真实几何而非最小化哨兵`、`window: 结构完整读出`；`render: 截图像素有真实内容`、`render: 打包前端进了 WebView2`、`render: 导航树来自 DOM`；`isolation: 仓库 data/ 未被这条通道改动`；`shutdown: 进程干净退出`（10 项） | 不注入输入；启动本身会不会取走前台**不确定**（实测两种结果都有） |
| `--with-input` | 上面 10 项 + `input: 中文落进输入框`、`input: 产品状态跟着变（开始学习解除禁用）`（12 项） | 借一次，动作后还原 |

默认运行的 `checks.json` 里没有输入相关检查，`result.json` 的 `notes` 里有一行
`input: 未运行（未给 --with-input）`；读证据时不看 `notes` 就会把「没跑」当成「过了」。

这条通道里能说的：便携包带自己的解释器；窗口有真实几何而非最小化哨兵；截图像素有真实内容；
打包的前端真的进了 WebView2（DOM 的 `id` 出现在 UIA 行上）；仓库 `data/` 未被改动；
点应用自己的「关闭」后进程干净退出；给了 `--with-input` 时，中文输入真的改变产品状态。

开跑前桌面必须干净：已有知返窗口就 `BLOCKED`，否则量的是上一轮的几何与焦点。

通道在读完第一个窗口后会**先等界面落定再断言**：便携包要自己拉起 Python worker，worker 应答前
今日学习台只是占位文字，`today-topic-input` 这些 id 根本不存在，一读到窗口就断言会把冷启动读成渲染失败。
落定判据是树里出现 `today-topic-input`，或出现应用自己的放弃状态「本地服务未能启动」（这时断言报的是真原因，
不是竞态）；上限 `ZHIFAN_CUA_READY_MS`（默认 90000），等待时长写进 `result.json` 的 `notes`（`settle: <ms>`）。
实测：后端正常时整轮 24.5–27.2 s（含一次真输入与干净退出），后端起不来时 1.5 s 就停在该状态。

不在这条通道里的，不要写成通过：

- 学习旅程、掌握评估、复习排期（在 Linux 通道的五个场景里）。
- 页内 JavaScript：`page` 在 Windows 上走 UIA，跑不了脚本，也没有 `apiGet`。
- 隔离数据根：`launch_app` 没有 env 参数，设不了 `ZHIFAN_IPC_DATA_DIR`。
- 「不打扰」：默认子集不做任何输入注入；`--with-input` 的文本输入必须前台投递（窗口还是全屏的），
  只在动作后还原。启动本身是否取走前台不确定（两种结果都测到），不写成通过。

## 6. Evidence

`run` 打印证据目录 `<run-dir>/evidence/`。每次运行至少保留：

| 证据 | 证明什么 |
| --- | --- |
| `summary.txt`、`result.json`、`checks.json` | 结论、失败原因，以及每条检查的实测值 |
| `actions.jsonl` | 每次用户动作、当时的 URL、资源 ID |
| `NN-<name>.png` + `NN-<name>.ui.txt` | 动作后的可见状态与可交互结构（图文双份） |
| `counts-*.json` | 各阶段表计数（`documents`、`learning_units`、`study_threads`、`note_revisions`、`provider_calls` …） |
| `db-*.json` | 只读 SQL 及其结果，含 SQL 原文，评审可复跑 |
| `api-*.json` | 经真实 IPC 读到的业务响应 |
| `app-diagnostics.log` | 应用诊断日志（只有固定事件码，可安全分享） |
| `repo-data-before.json` / `repo-data-after.json` | 仓库真实 `data/` 指纹未变 |
| `frames/`、`session.mp4` | 录像：每步一帧 + 定时帧；装了 ffmpeg 才汇编 mp4，否则保留帧序列 |

证明标准：

- 动作与结果成对出现，不能只交最终截图。
- 持久化结论必须来自第二入口或重启后的重读，并核对数据库 revision；界面显示「已保存」不等于服务端已存。
- 只读查询可以证明事实，不能用来绕过用户写入路径；禁止内部 setter、直接写库、测试专用端点造状态。
- 外部 Provider 只在任务明确授权时才出现；默认隔离环境根本不具备调用条件，`provider_calls` 必须保持 0。
- 404 / 空状态可能是已实现的正常态（例如未生成讲解），功能文件要解释它，不能一律当失败。

## 7. Cleanup

`run` 无论成功失败都会执行 cleanup：删会话 → 向本次驱动的进程组发 TERM → 等 8 s → KILL。
它不按进程名杀进程，也不碰别人的实例（同一时间只允许一个本 Skill 的运行，锁在 `.logs/verify-desktop/active-run.json`）。

清理后确认：

```bash
cat .logs/verify-desktop/active-run.json 2>/dev/null || echo "no active run"
ss -ltnp | rg 'WebKitWebDriver|zhifan-desktop' || true
```

证据目录保留，包括 scratch 数据库与上传的资料目录；它被 git 忽略，不提交。

## 8. Helpers

| 文件 | 用途 |
| --- | --- |
| `.claude/skills/verify-zhifan-desktop/scripts/harness.mjs` | `build` / `launch` / `doctor` / `drive` / `windows` / `run` / `stop` / `list` |
| `.claude/skills/verify-zhifan-desktop/scripts/lib/run.mjs` | 运行目录、环境白名单、驱动与端口、锁、只读 SQLite、数据指纹 |
| `.claude/skills/verify-zhifan-desktop/scripts/lib/w3c.mjs` | W3C WebDriver 客户端（无第三方依赖）与只读 IPC 调用 |
| `.claude/skills/verify-zhifan-desktop/scripts/lib/act.mjs` | 用户动作原语、断言记录、重启 |
| `.claude/skills/verify-zhifan-desktop/scripts/lib/evidence.mjs` | 截图/结构/动作/计数/录像 |
| `.claude/skills/verify-zhifan-desktop/scripts/lib/cua.mjs` | Windows 通道：cua-driver 调用、会话、UIA 树、像素判真实渲染、礼貌关闭 |
| `.claude/skills/verify-zhifan-desktop/scripts/install-webkit-driver.sh` | 无 root 取 WebKitWebDriver（`apt-get download` + `dpkg -x`），版本与已装 `libwebkit2gtk` 对齐 |
| `.claude/skills/verify-zhifan-desktop/scripts/explore.mjs` | 探索性测试的交互入口 |
| `.claude/skills/verify-zhifan-desktop/scripts/explore-to-issue.mjs` | 把一条探索障碍转成 issue 起草（只打印） |

首次在新机器上跑：

```bash
bash .claude/skills/verify-zhifan-desktop/scripts/install-webkit-driver.sh
node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs list
```

## 9. 三类测试：不要混着报

| 类别 | 入口 | 允许的断言 | 成本 |
| --- | --- | --- | --- |
| 确定性业务 | 本 Skill 的 `material-journey`、`free-journey`；`scripts/verify.sh` | 资源 ID、计数、revision、理由码、路由、可见文案 | 分钟级，无模型 |
| Mock / Replay | `docs/LLM_SMOKE_TEST.md` 与既有的假 Provider 脚本 | 请求形状、重试与错误映射、回放内容 | 分钟级，无真实计费 |
| 真实模型教学质量 | 不默认执行；需要任务明确授权与凭据 | 主观质量只能给样本与人工评分，不给 `PASS` | 有成本，不可重复 |

`provider_calls` 是分界线的硬事实：前两类跑完它必须是 0；不为 0 说明隔离失效，先修隔离再看结论。

## 10. 报告

每条结论写 `PASS` / `FAIL` / `BLOCKED` / `NOT RUN`，附运行目录、候选 SHA、场景名、检查清单、未覆盖范围。
不要用「源码里有」代替「跑过」。桌面特有的缺口必须写明：Windows 原生、正式安装包、便携运行时、真实模型质量。

## 11. 维护

功能变化后更新对应功能文件与场景断言，用 `/maintain-verification-skill` 做周期性核对。
CI 的 PR 门禁**不**跑本 Skill：PR 只跑 `docs/TEST_GATE.md` 的定向门禁。确定性场景另有 nightly 批次，
跑什么、不跑什么、失败怎么读见 `docs/DESKTOP_VERIFICATION.md` §12；操作者仍可按需手动执行。
