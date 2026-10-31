---
name: desktop-acceptance
description: 用真实 zhifan-desktop.exe + 真实 WebView2 对桌面端做端到端验收（端口与进程场景 + CDP 读取真实 DOM 与控制台）。当改动涉及桌面启动流程、后端子进程管理、启动器界面或 Tauri 壳，且需要平台级启动证据时使用。
---

# 桌面端真机验收

## 什么时候用

- 改动涉及 `frontend/src-tauri/`、桌面启动流程、后端子进程管理、启动器界面
- 需要产出「平台级启动验证」证据 —— `docs/TEST_GATE.md` 对桌面启动那一行有硬要求

单元测试覆盖不了这些：Rust 的 `normal_startup_*` 断言的是注入 Seam，不是真实的 `spawn_backend`；前端 vitest 用的是 mock 的 `getBackendStatus`。只有真机这一层能证明进程、端口与 WebView2 行为。

## 前置条件

| 项 | 要求 |
|---|---|
| 平台 | Windows，`pwsh` 可用 |
| exe | `frontend/src-tauri/target/debug/zhifan-desktop.exe` —— **必须 debug**，release 会走另一条 Python 候选探测分支，破坏场景 C |
| 后端 venv | `backend/.venv/Scripts/python.exe` |
| 前端依赖 | `frontend/node_modules`（场景 D 起 vite） |
| 端口 | 8010（后端）、5173（vite devUrl）、3199（CDP）必须空闲 |
| Node | `node.exe` 在 PATH（场景 D 用全局 fetch / WebSocket，无依赖） |
| 代码一致性 | Windows 检出必须**就是被验收的那个提交**（`git rev-parse HEAD`）。前端改动由 vite 从本地工作树实时提供，代码在别的机器上开发时必须先拉过来 |

## 与其他机器的分工

| 工作 | 在哪跑 | 原因 |
|---|---|---|
| 写代码、后端 pytest、前端 test/lint/build | Linux 可以 | 避开 Windows 的 MinGW 链接失败、GBK 编码与 MSYS 路径转译 |
| `cargo test` | **两边都要** | 测试集不相交，见下 |
| Windows exe 构建 | **只能 Windows + MSVC** | 默认 GNU 工具链链接失败 |
| **桌面端验收** | **只能 Windows** | WebView2、Job Object、`Get-CimInstance` 进程树、8010/5173/3199 绑定都依赖 Windows |

Rust 改动两边都要跑：Linux 上编译不到 `cfg(windows)` 的测试（`windows_supervisor_*`、Job Object 相关），Windows 上又覆盖不到 Linux 分支。所以「Linux 过了」不等于 Rust 改动安全。

关键约束：debug 构建加载 `devUrl`，vite 从**本机工作树**取文件。所以在 Linux 上改完前端、推送之后，Windows 这边必须先 `git pull` 再验收，否则验的是旧代码。报告里要同时写明两边的 `git rev-parse HEAD`。

**换机器或跨版本拉取后，先 `npm ci`。** 依赖陈旧的表现是一批 import 解析失败（例如 `Failed to resolve import "@radix-ui/react-separator"`），看着像代码坏了，实际只是 `node_modules` 没跟上——在 omarchy 上就因为这一条多排查了一轮 9 个文件的失败。

同一提交下的对照数据：`src/pages/ReadingPage.integration.test.tsx` 在 Linux 全过（341/341），在 Windows 失败。它用 `bash scripts/backend-python.sh` 找 `backend/.venv/bin/python`，而 Windows 的 venv 布局是 `Scripts/`。这类失败是环境问题，别当成代码缺陷。

## 跑法

```bash
pwsh -NoProfile -File scripts/desktop-acceptance/run-e2e.ps1 > .logs/win-e2e.log 2>&1
```

- 退出码 = FAIL 数量（0 表示全过），**不是崩溃信号**。
- 产物：`.logs/win-e2e.log`（文本汇总）、`.logs/cdp-d.json`（场景 D 结构化结果）。
- 重跑会覆盖这两个文件，跑之前先备份上一轮。
- 全程约 1 分钟。

## 四个场景

| 场景 | 断言的东西 |
|---|---|
| A 外来服务占 8010 | 桌面端报端口冲突、不 spawn、不碰外来进程 |
| B 真 `zhifan-backend` 已占 8010 | 复用，不重复启动 |
| C 端口空闲 | 真实 spawn（supervisor + 期望 uvicorn argv）、`/health` 返回 `service: zhifan-backend`、**杀桌面端后 0 残留 + 端口释放** |
| D CDP 驱动真实 WebView2 | 页面加载、React 挂载、标题、启动器日志可见、**无 console 错误/未捕获异常** |

## 判读

看 `.logs/win-e2e.log` 的 `FAILED CHECKS: n / 20` 与逐条 PASS/FAIL。场景 D 的细节在 `.logs/cdp-d.json`：

- `consoleErrors` —— 只有真正的错误，校准探针（`/__calib_probe__`）被排除在外
- `consoleErrorEvents[].url` / `isoEstimate` —— 每个错误的 origin 与发生时刻
- `calibration.semantics` —— 证明该时间戳是 Unix 纪元（`epoch`）还是单调时钟

## 踩过的坑

1. **场景 D 绝不能调 `Page.reload()`**。`/` 上全新加载会 `autoOpen=true`，后端在跑就自动跳进主应用并卸载启动器 DOM。正确路径：等只有主应用才有的「返回启动器」按钮出现 → 点它 → 再读启动器。
2. **日志块在折叠的 `<details>` 里**，`innerText` 读不到；要先 `details.open = true` 再取 `div.max-h-56 p` 的 `textContent`。
3. **debug 构建加载 `devUrl`**，vite 不在 5173 时 webview 停在 Edge 错误页；D 必须先起 vite 并预热 `/` 与 `/src/main.tsx`。
4. **`desktop-startup.log` 只由 `slog()` 写**；`[backend] …` 那几行走 `push_log` 只进内存再经 IPC 到 UI。断言文件日志要用 `bg-thread:` 开头的行。
5. **Windows venv 重定向器**让每个逻辑 Python 进程出现两次 —— 场景 C 看到 4 个进程是正常的，不是泄漏。
6. **`Test-Port` 走 `127.0.0.1`**，所以 vite 必须 `--host 127.0.0.1`。
7. **Git Bash 会吃掉反斜杠**：`.logs\run-e2e.ps1` 到达 PowerShell 之前就变成 `.logsrun-e2e.ps1`（`printf '%s' .logs\run-e2e.ps1` 即可看到），于是 pwsh 报「无法识别为脚本文件」并 **exit 64**。注意 64 只是「脚本路径无效」的通用退出码，不是反斜杠专属。一律用正斜杠。
8. **退出码别信尾部 `echo`**：`cmd; echo "EXIT=$?"` 会让整条命令恒为 0（实测：子命令 exit 3，加上尾部 echo 后外层退出码是 0）。用脚本自身退出码，或读 `FAILED CHECKS:` 行交叉验证。
9. **不要用 `MainWindowTitle` 做断言**：现象不稳定——run-2 返回过空串，本机探针又从 279ms 起就立即返回正确标题（有无 `Refresh()` 都一样），**机制未确认**。窗口是否真的渲染一律由场景 D 的 `document.title` 断言。
10. **CDP 的 `LogEntry.timestamp` 在 WebView2 里是 Unix 纪元毫秒**，不是协议文档常说的单调秒。`cdp-check.mjs` 用一次必失败的探针请求标定，别凭文档假设。

## 限制（结论里要写明）

- 只覆盖 debug 构建的 `devUrl`（5173）路径，**不等于生产 `frontendDist`（`../dist`）已验证**。
- 需要**预构建的 exe**。前端改动可由 vite 实时生效、无需重建；但 Rust 改动必须先构建，构建不了就无法验收。
- **同时只能跑一个**：8010/5173/3199 是固定端口，两套并行会互相踩。
