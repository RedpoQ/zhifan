---
name: verify
description: 知返真实应用行为验证。端到端交付、联调、验收或排查“测试通过但用户路径不可用”时使用；覆盖浏览器资料导入、学习线程、教学工作台、持久化、练习与学习证据。
---

# 验证知返真实应用

目标是用真实用户路径证明当前候选代码可用。单元测试、集成测试和 CI 不能替代本 Skill。
功能事实以源码和 [`features/`](features/README.md) 为准，不按历史产品文档推定已交付。

## 1. 选择验证范围

1. 从任务 worktree 运行 `bash scripts/verify.sh changed --base main --dry-run`，确认机械门禁范围。
2. 读 [`features/README.md`](features/README.md)，选择与改动相关的功能文件。不要只验证一个方便入口而宣称整个功能通过。
3. 记录候选 `git rev-parse HEAD`、`git status --short` 和未提交 diff。验证脚本会记录 HEAD、版本和 worktree diff 摘要。
4. 无 Key、无 Provider 的环境只能验证本地路径和真实的不可用提示。模型生成、真实教练回复和付费调用不在默认范围内。

Linux 回归用 `bash scripts/verify-linux.sh`，同时检查 WebKitGTK 历史回读时加 `--desktop`。入口先跑练习失效、笔记去重、复习队列与无模型回忆的定向测试，再运行下述隔离旅程。原生证据范围见桌面技能 §4.3。

Windows 桌面验收在纯 Linux 主机上走 Omarchy Windows 11 VM：`bash scripts/verify-windows-vm.sh --doctor` 只读检查环境，`--journey smoke` 证明发布态真实窗口与无自动化 socket，`--journey business` 证明 e2e 宿主 + WebView2 + IPC 业务回读与重启恢复，`--journey acceptance` 覆盖 18 项无模型确定性验收路径。`desktop/scripts/verify-windows.sh` 在无 WSL 的纯 Linux 主机以退出码 3 `BLOCKED`。详见桌面技能 §4。

## 2. Launch

在**当前任务 worktree 根目录**执行唯一完整命令：

```bash
VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh
```

脚本复用现有后端验收设施，一次启动：

- FastAPI：`127.0.0.1:3187`，经 `scripts/backend-python.sh` 使用 `backend/.venv`。
- Vite：`127.0.0.1:4173`，经 `scripts/frontend-node.sh` 使用已安装依赖，`VITE_API_BASE_URL` 指向上述后端。
- 后端数据与 `HOME`：本次 `.logs/verify-backend-flow/<run-id>/repo/data` 和 `home/`。
- 浏览器：纯 Linux 默认 Playwright 无头 Chromium（每次新 context）；有 ego 的 Windows/WSL 机器默认 ego lite，每个阶段各自一个本次新建的专用 profile。`VERIFY_DRIVER=playwright` 固定走 Playwright。

就绪标准不是端口开放。脚本必须完成健康与版本检查、Vite 可服务、真实资料上传、学习单元生成、线程创建、草稿自动保存、刷新恢复和列表重开。默认驱动见 [`features/material-import.md`](features/material-import.md) 与 [`features/learning-state-persistence.md`](features/learning-state-persistence.md)。

同一命令随后停掉并重启本次后端（同一隔离数据根、`HOME` 与端口），再跑第二个驱动进程：
新浏览器会话（**另一个专用 profile**，不是上一阶段那个）从 `/threads` 重开原线程，核对同一线程、同一 `noteRevision`，并对同一单元再点一次「开始学习」。
两阶段共用同一个 profile 时，「恢复」可能只是浏览器本地状态回来了，所以脚本会拒绝这种证据。
步骤与证据见 [`features/learning-state-persistence.md`](features/learning-state-persistence.md) 的「后端重启恢复」。
自由探索旅程的重启恢复在它自己的驱动里，见 [`features/free-journey.md`](features/free-journey.md)。

只需验证公开 HTTP 后端时，保留既有命令：

```bash
bash scripts/verify-backend-flow.sh
```

冲突与缺失依赖会输出 `BLOCKED`。不要安装依赖、换解释器、杀占用端口的进程或改用真实 `data/`。端口 8010、5173、3199 保留给其他验收；本脚本默认使用 3187/4173。可用 `VERIFY_PORT`、`VERIFY_UI_PORT` 指定其他空闲端口，UI 端口必须出现在后端 CORS 允许列表，当前为 4173 与 5174。

多个 worktree 可能同时需要这一对端口，又是同一份验收环境，所以同样要串行。把整条命令交给端口锁，让第二个跑到这里的任务排队而不是撞端口：

```bash
bash scripts/with-accept-port.sh env VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh
```

锁在仓库的 git common dir 里，同一仓库的所有 worktree 共用一把；持有者进程已死或超过 30 分钟会自动回收，等不到锁返回 `75`（记 `BLOCKED`，不要改端口绕过）。

## 3. Doctor

完整驱动会自动执行 Doctor，并写入 `doctor.txt`。驱动过程中发现异常时，对脚本打印的证据目录再运行一次只读检查：

```bash
bash scripts/verify-backend-flow.sh --doctor .logs/verify-backend-flow/<run-id>
```

它核对本次 PID 仍存活、PID 拥有对应 loopback 端口、`/health` 的服务名与版本，以及浏览器模式的 Vite 响应。完整驱动结束会清理进程，因此结束后运行 Doctor 应报告进程不存在，这是预期行为。

异常时读取本次 `server.log`、`ui.log`、`browser.log`、`browser-console.json` 和 `99-failure.png`。不要凭端口占用猜测进程归属。

## 4. Drive

浏览器驱动脚本是 `.claude/skills/verify/scripts/drive-browser.mjs`，由 Launch 命令调用，不手工启动第二套服务。它使用真实页面、公开 API 和真实 SQLite，不 mock 网络、数据库或文件系统。

### 驱动选择：Playwright（纯 Linux）与 ego（Windows/WSL）

同一个旅程、同一套断言，两种驱动：

```bash
node .claude/skills/verify/scripts/drive-browser.mjs                  # 自动：无 ego 时退回 Playwright 并打印说明
node .claude/skills/verify/scripts/drive-browser.mjs --driver ego     # 强制 ego，缺失即 BLOCKED（仅 Windows/WSL）
node .claude/skills/verify/scripts/drive-browser.mjs --driver playwright
node .claude/skills/verify/scripts/drive-browser.mjs --profile real   # ego 跑在本机真实 profile 上
VERIFY_DRIVER=playwright VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh  # 纯 Linux 固定驱动跑完整 Launch/Drive
VERIFY_PROFILE=real bash scripts/verify-backend-flow.sh               # 固定 profile 档，同上
```

- **ego（仅 Windows/WSL）**：真实 ego lite 浏览器。它跑在 Windows 上，所以证据目录与 `sample.md` 经 `wslpath -w` 转成 UNC 路径；配置内联进任务脚本（ego 不继承 shell 环境），脚本副本留在 logs 的 ego-driver-task-<phase>.mjs，完整输出在 logs 的 ego-driver.log。纯 Linux 没有 `/mnt/c`、`wslpath` 与 `pwsh.exe`，不要强制 `--driver ego`。边界：`goto` 只等 `load`（Vite 的 HMR socket 让 `networkidle` 不收敛）；标题层级用 `h<level>` 等价物；容器内定位只支持 button/link/tab。
- **ego 版本必须与正在运行的应用一致**：`ego-browser` 通过 `mojo.CitroLabs.egolite.<版本>` 命名管道连到 ego lite 应用，`Application/Current` 只是跟随自动更新的指针。版本不一致时 CLI 只会回一句 `Failed to connect to ego_cli bootstrap`（实测要 30s 才吐），看起来像旅程失败。驱动先读管道名确认正在运行的版本，再用 `Application/<版本>/ego-browser.exe`；对不上时直接 `BLOCKED` 并说明是版本问题（常见原因：刚自动升级但应用没重启）。`VERIFY_EGO_BIN` 仍可覆盖，覆盖值也会先探测连通性。
- **ego 定位按可访问名**：旅程描述的是「名字」= 可访问名。ego 的 `:text-is` 匹配的是元素文本，像大纲按钮那种 `aria-label="Active recall"` 但正文里还挂着「12 字 · 1 段」的控件会 0 命中（#410）。ego 又不接受选择器列表（逗号判非法），所以容器内定位按 `[aria-label="…"]` → `:text-is("…")` 的顺序探测。新控件请确保有可访问名（`aria-label` 或纯文本子节点）；两者都没有的元素不在可定位范围内。
- **Playwright（纯 Linux 默认）**：无头 Chromium，每次新建 context。无 ego 的机器或与 CI 对齐时用 `--driver playwright` 或 `VERIFY_DRIVER=playwright`；不带参数时 ego 不可用会自动退到这里，输出会写明「本次 PASS 不代表 ego 路径通过」。浏览器可执行文件按 `CHROMIUM_BIN` → PATH 常见名（`chromium` / `google-chrome-stable`）→ `~/.cache/ms-playwright` 解析，不下载浏览器。没有 profile 概念，`--profile` 对它无效（会打印一行说明）。

两条路径的断言都是普通抛错，错误信息同时给出期望值与实际值；结果文件名与字段一致，`verify-backend-flow.sh` 的 jq 断言对两者都适用。

### 失败要能区分「驱动环境」与「被测应用」

每次失败都会写 `browser-failure.json`，其中 `failureKind` 是两件事之一：

| `failureKind` | 含义 | 看哪里 |
| --- | --- | --- |
| `assertion` | 被测应用的行为不符（或驱动定位/等待失败） | `error` 字段、`99-failure.png`、`browser.log` |
| `evidence-capture` | 应用的断言已经过了，是截图/ARIA 快照没拿到（例如 `Page.captureScreenshot` 超时） | `evidenceFailure` 字段 + `<步骤>.capture-failure.json` |

`assertions.passed` 记录实际通过数。ego 如果遇到截图超时，同一阶段剩余截图标为 `NOT RUN`，继续收集 ARIA 快照与行为断言。阶段结束时，证据有缺口则写 `result: INCOMPLETE` 和 `evidenceGaps`，每个缺口另存 `<步骤>.<类型>.capture-failure.json`。

`INCOMPLETE` 不算通过（#529）：断言可能一条没挂，但这一轮没有截图/快照证据。`verify-backend-flow.sh` 先判断言（`INCOMPLETE` 在这一步是合法值），再单独要求结果确实是 `PASS`；不是 `PASS` 就打印「证据不完整，不是断言失败」+ 断言数 + 缺口条数与清单 + 缺口文件名，写一份 `browser-result-check-<阶段>.txt`，然后非零退出。任一阶段失败都会停下，不会继续跑完后面的阶段。

驱动本身失败时写的 `browser-failure.json` 也带 `evidenceGaps`（到那一刻累计的全部缺口），所以一次 FAIL 不需要逐份翻 `*.capture-failure.json`。

### profile 档：clean（默认）与 real

`--profile`（或 `VERIFY_PROFILE`）只对 ego 生效，两档都不使用「不传 `profileId`」这种隐式默认，每次建 space 都显式传。

| 档 | 用途 | 有什么 |
| --- | --- | --- |
| `clean`（默认） | 常规验收：要的就是被测应用本身 | 每个阶段各新建一个 `zhifan-verify-clean-<阶段>-<时间戳>`，无用户扩展、无登录态，跑完删掉 |
| `real` | 需要真实登录态、脚本注入或扩展行为的 dogfood | 本机默认 profile（用户已装扩展、cookie 全在）；**不是隔离证据** |

- 专用 profile 落在 ego lite 用户数据根下的 `<profileId>` 目录（Windows 上是 `%LOCALAPPDATA%\Citro Labs\ego lite\User Data\<profileId>`）。驱动每个阶段调一次 ego 的 `createProfile(name)` 新建，`close` 时调 `deleteProfile(id)` 删掉**本次建的那一个**；`deleteProfile` 只接受 `createProfile` 建出的 id，所以用户自己建的 profile 结构上删不到。
- 两个阶段因此永远是两个不同 profile。重启恢复证的是服务端数据，不是浏览器 localStorage 或 cookie（#529：两阶段共用 `zhifan-verify-clean` 时，`ego-profile.json` 也被后写的阶段覆盖，只剩一份）。
- `profileId` 只是**建 space 的参数**（`help("taskSpace")` 写明），不是全局设置，所以每阶段都要重新传；space 名字因此带档位、阶段与时间戳。
- 每次运行都把档位、`profileId`、名字、目录、扩展清单、落地页节点数打印到 stdout，并写进**本阶段自己的**证据文件 `ego-profile-primary.json` 与 `ego-profile-restart.json`；清理结果记在同一个文件的 `cleanup` 字段。两阶段可以按这两个文件直接比 id、扩展与节点数。缺文件时驱动报错，不接受「没记录但看起来是通过」。
- **clean 不是 hermetic**：它是这台机器上真实启动的 Chromium profile，机器级外部扩展（例如迅雷的浏览器支持扩展）会被自动装进来，系统代理、字体、GPU 都还是真实的。它只保证「没有用户自己装的、会往页面里注入节点的扩展，也没有登录态」。
- 建不出专用 profile（ego 没有 `createProfile`）时驱动报 `BLOCKED`，不会退回默认 profile，也不会复用人工建的 profile。升级 ego lite 后重跑同一命令。
- 两档都只清 `127.0.0.1` 这个源的 localStorage/sessionStorage，不动 cookie；`real` 档因此不会把用户登出任何站点。

稳定入口与操作顺序：

1. `/upload`，确认空状态，使用 `aria-label="上传资料文件"` 选择本次 `sample.md`。
2. 选择文件后页面进入 `/analysis/:documentId`：导入只产生可读资料，不建学习线程。断言「资料已可阅读，尚未组织教学」与 `data-unit-list-status="unorganized"`，并核对 `study_threads` 仍为 0；若停在 `/upload` 或直接进了 `/threads/:threadId`，读 `browser.log` 与 `99-failure.png`，不要改回旧的直达流程。资料大纲阅读入口在 `/materials` 的「章节树」。
3. 在学习地图点「组织教学」，等单元列表 `data-unit-list-status="ready"`；再从 `GET /api/documents/:id/learning-units` 读真实单元 id。
4. 依次打开前两个单元的「阅读完整正文」再回到学习地图，断言 `study_threads` 没有新增：阅读不是学习动作。
5. 点单元上的「开始学习」进入 `/threads/:threadId`。用 `GET /api/study-threads/:id` 读取真实 `sourceState.source`，取 `documentId` 与 `learningUnitId`，并核对页面标题等于线程标题。
6. 回学习地图再点同一个单元的「开始学习」，断言回到同一 `threadId` 且 `study_threads` 仍为 1：显式动作幂等。
7. 填写「作品笔记正文」，等待「已自动保存」；刷新并核对正文恢复。
8. 打开「打开教练」，确认无运行时/Provider 时显示「教练暂不可用」。
9. 回 `/threads`，从列表重开同一线程，再次核对草稿。
10. 开始第二章并写入不同的笔记，检查第一章未变。重启后重新打开两章，核对线程、笔记 ID、正文与版本。

11. 首次回忆保存多行原文与自评。重启后从历史再次回忆并跳过，核对冻结快照、两次作答关联、未评价状态和零模型调用。

首页 `/` 是「今日学习台」（`TodayDeskPage`），`/threads` 保留旧的问题表单入口；两者都能进入学习，驱动默认走 `/upload` 导入资料、显式组织教学后再显式开始学习。

其他功能按 Feature Map 的步骤扩展驱动或使用同一已启动实例操作。禁止用内部 setter、直接写库或测试专用端点替代用户动作。编写新断言时优先 ARIA 名称、路由和现有 `data-*` 状态，不使用坐标或 DOM 顺序。

自由探索旅程（无来源线程的能力目标 → 仪器 → 证据）另有一个独立入口，自带隔离后端与 Vite，不依赖上面这一次 Launch：`node frontend/scripts/check-free-journey-browser.mjs`。步骤、断言与已知边界见 [`features/free-journey.md`](features/free-journey.md)；它与资料旅程共用同一个线程页，不需要 Provider。

## 5. Evidence

脚本打印本次证据目录。至少保留并核对：

| 证据 | 证明什么 |
| --- | --- |
| `run.txt`、`health.json`、`doctor.txt` | 候选版本、进程/端口与启动身份 |
| `browser-actions.jsonl` | 每次用户动作、URL 和产生的资源 ID |
| `01-*.png` 到 `10-*.png`、对应 `.aria.txt` | 动作后的可见状态与可访问结构 |
| `browser-result.json`、`browser-console.json` | 驱动结论、页面错误与 API 5xx |
| `journey-tests.log` | 判据自身的机检测试（`node --test`，浏览器阶段开跑前先跑，不通过就不启动驱动） |
| `ego-window.json` | ego 前置检查的结论：本次 ego lite 有没有可见窗口（`MainWindowHandle != 0`），以及 pid 与标题 |
| `restart.txt`、`health-after-restart.json`、`doctor-after-restart.txt` | 重启前后后端 PID、同一数据根、新进程的端口与版本身份 |
| `drive-state.json`、`browser-result-restart.json` | 重启前记录的线程/笔记/revision 与重启恢复的结论 |
| `10b-second-chapter-saved.png` 到 `14-second-chapter-restored.png` | 第二章保存、重启后从列表重开、两章草稿恢复与重复开始学习 |
| `agent-capability.json` | 无 Key 边界的真实能力状态 |
| `counts.json`、`repo/data/index/zhifan.sqlite3` | 资料、单元、线程、笔记与 revision 副作用 |
| `repo/data/documents/<document-id>/` | 上传资料的真实落盘目录 |
| `user-data.before.sha256`、`user-data.after.sha256` | 真实 `data/` 内容未改变 |
| `ego-profile-primary.json`、`ego-profile-restart.json` | 两阶段各自的 profile 身份、扩展清单、节点数与清理结果；两份 id 必须不同 |
| `evidence-path.txt` | 重启前后后端 PID、同一数据根与 HOME、两阶段 profile 与 `browser_profile_isolated` |
| `summary.txt`、`server.log`、`ui.log`、`browser.log`、`browser-restart.log`、`ego-driver-<phase>.log` | 结果摘要与诊断上下文（两阶段的日志分开，不互相覆盖） |

证明标准：

- 同时 capture 动作和结果状态，不能只交最终截图。
- 持久化必须刷新或从第二入口重读，并核对数据库最新 revision；本地草稿恢复不等于服务端已保存。
- 重启恢复必须能证明三件事：后端进程换了（`restart.txt` 的前后 PID）、数据根没换（同一 `repo/data` 与 `HOME`）、浏览器 profile 换了（两份 `ego-profile-<phase>.json` 的 id 不同）。缺任一件，脚本判 `FAIL`。
- `--profile real` 或 `VERIFY_PROFILE=real` 的跑法仍保留给需要登录态的 dogfood，但它写的 `evidence-path.txt` 是 `browser_profile_isolated=NO`，不能当隔离验收证据引用。
- 只读查询可以证明事实，不得用来绕过用户写入路径。
- 404 可能是已实现的空状态，例如未生成讲解；驱动只把页面异常和契约外的 API 5xx 视为驱动错误，功能文件仍需解释该状态。
- 「契约内的拒绝」只有一条：无模型模式下 `GET /api/artifacts/explainers?checkModel=true` 带恰好一个 `learningUnitId` / `studyThreadId` 的 503 `MODEL_NOT_CONFIGURED`。它按契约记进 `browser-contract-refusals.json`，不算故障。判据在 `.claude/skills/verify/scripts/lib/journey.mjs`，由同目录的 `journey.test.mjs` 用 `node --test` 守住（`bash scripts/frontend-node.sh node --test "$PWD/.claude/skills/verify/scripts/lib/journey.test.mjs"`，包装脚本会先 `cd frontend/`，所以测试路径要写绝对路径）；浏览器阶段开跑前先跑它，非零即 `BLOCKED`。
- 外部 Provider 只有在任务明确授权且已有生产隔离方式时才替换；默认不调用真实模型。

## 6. Cleanup

### OpenCode Browse 探索式验证（可选）

`Browse` 由官方 CLI、Chrome 扩展与 MCP server 组成，只用来补“探索式用户体验”这一层，不替代 Playwright/ego 的可重复断言。先跑只读体检：

```bash
python3 scripts/check_browse.py --json
```

通用返回码：全部条件满足为 `PASS`（0），否则 `BLOCKED`（3）并列出缺失项。当前本机实测：CLI、Chrome 扩展与 Magpie 注册均缺失（`BLOCKED`），因此探索式任务尚未执行，不得用 Playwright 结果冒充 Browse 探索通过。恢复前必须先备份 `~/.config/magpie` 与 `~/.config/opencode`，只通过 `magpie library mcp add browse ...` 和官方来源安装；Chrome 扩展只能装在专用隔离 profile，配对码由人工完成，不得读取或复用用户日常 Chrome profile 的登录态。

Launch/Drive 无论成功或失败都会执行 EXIT/INT/TERM cleanup：向本次启动的进程组发 TERM，并等待自身子进程；不按进程名杀服务。进程结束后保留整个证据目录，包括 scratch 数据库与资料目录。

浏览器侧只清本次建的东西：每个阶段的任务空间用 `finish({ keep: [] })` 关掉，本阶段新建的专用 profile 用 `deleteProfile` 删掉（结果写在 `ego-profile-<phase>.json` 的 `cleanup`）。用户自己建的 profile、其他窗口与其他 run 的证据都不碰。

清理后确认：

```bash
ss -ltnp | rg ':(3187|4173)\b' || true
test -f .logs/verify-backend-flow/<run-id>/summary.txt
```

若使用了自定义端口，替换上述端口。证据目录是 git-ignored 运行产物，不提交到仓库；需要长期留存时由任务报告引用其路径。不要删除其他 run 的证据，也不要清理共享 checkout 的 `data/`。

## 7. 报告与维护

按 `docs/TEST_GATE.md` 分别报告机械门禁和真实驱动结果。每条结论使用 `PASS`、`FAIL`、`BLOCKED` 或 `NOT RUN`，并附命令、证据路径、资源 ID 和未覆盖范围。

以下情况必须写明，不得把源码存在写成运行通过：

- 无运行时/Provider 的教练对话、模型讲解、AI 练习生成。
- 没有对应种子或前置数据的旧路由、历史兼容入口。
- Linux 上的 Windows 原生桌面验收。
- 未实现入口与只读兼容路径。

功能变化后更新对应 Feature Map 的实现状态、入口和证据要求。使用 `/maintain-verification-skill` 做周期性核对；不要新建第二套 Launch 或验证状态机。
