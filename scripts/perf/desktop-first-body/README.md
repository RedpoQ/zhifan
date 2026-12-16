# Desktop first-visible-body baseline（#827）

本目录是知返桌面「首字」基线的固定样本、外部观测脚本与可复跑记录方法，不含产品代码改动，也不更换 IPC。

## 固定样本

`sample.md` 是固定混合正文：二级标题、段落、表格、行内公式、独立公式、TypeScript 代码块与加粗结论。

- 样本原文以 `# ` 开头；#833 合入后桌面对 `agent-reply` 走 Markdown 渲染，因此当前首字基线的期望值取渲染后的标题文本首字符 `单`（`result.json` 的 `sample.renderedFirstChar`）；原文首字符 `#` 另记在 `sample.firstChar`。同一请求从发送到首次可见正文，而不是在首帧就做最终排版。
- 文件 SHA-256 记录在每次 `result.json` 的 `sample.sha256` 中；改样本必须更新基线记录。
- 回放时会在样本前加一个只含空白的独立分片 `PREAMBLE`，用来验证空白不触发首字；它不属于固定正文。

## 复跑

在纯 Linux（Omarchy，GTK4 + `webkitgtk-6.0`，有可见显示会话）上，从仓库根目录执行：

```bash
python3 scripts/perf/desktop-first-body/bench.py \
  --pairs 3 \
  --output .logs/perf/desktop-first-body/<run-id>
```

脚本默认重新构建 `frontend/dist` 与 `desktop/` 的 `-tags e2e` 未打包宿主；`--skip-build` 只复用 `--output` 里已有产物。它要求工作树没有 tracked 修改（开发时可用 `--allow-dirty`，证据必须标脏）；占用保留的非浏览器回环端口 `18827`（只用于配置一个本地免密 provider 端点，实际模型事件由回放运行时产生）。

前置条件：

- Linux 显示会话（`DISPLAY` 或 `WAYLAND_DISPLAY` + `XDG_RUNTIME_DIR`）；
- `node` 24.x（`scripts/frontend-node.sh`）、Go 与 `desktop/go.mod` 钉住的工具链；
- `backend/.venv` 已安装；
- 端口 `18827` 空闲。

L1 判定（可控事件序列 + 时钟域）可单跑：

```bash
bash scripts/backend-python.sh -m pytest tests/test_desktop_first_body_observer.py -q
```

## 隔离与受控回放

每次 `--pairs` 迭代启动一个新的可见 MyGo 窗口（`ZHIFAN_HOST_MODE=release`，加载本次构建的 `frontend/dist`），舞台在 `--output/stages/pair-N/` 下，互相隔离：

| 项 | 做法 |
| --- | --- |
| 配置 / 数据 / 缓存 | 独立 `HOME`、`XDG_CONFIG_HOME`、`XDG_DATA_HOME`、`XDG_CACHE_HOME` 与 `ZHIFAN_IPC_DATA_DIR`；不读写仓库 `data/` 或所有者数据 |
| 自动化 | 独立 `MYGO_AUTOMATION` Unix socket 与 automation session；`mygo-automation` 只对本次窗口 `eval` / `screenshot` |
| 后端 | 真实 `desktop/` 宿主拉起真实 `app.ipc_worker`；`ZHIFAN_PYTHON` 指向 `worker_proxy.py`，它只透明转发 NDJSON 并记录边界帧，不伪造响应 |
| 进程隔离与清理 | 宿主环境注入本舞台唯一 `ZHIFAN_FIRST_BODY_STAGE`，子进程继承隔离 `HOME`；关闭后按 `/proc/<pid>/environ` 中该标记或精确隔离 `HOME` 只清理本舞台进程（含独立进程组的 worker 与 DSH 回放），断言无残留并写 `logs/diagnostics-after-close.json` |
| 模型 | `replay_dsh.py` 通过 `ZHIFAN_DSH_BIN` 接入真实 DSH runtime 适配器；装配探针复用 `backend/tests/fixtures/stub_dsh.py`，运行期只发固定脚本分片，不访问网关、不读凭据、不产生付费模型调用 |
| Provider | 通过页面自己的 `Desktop.IpcSend` 调公开 `/api/agent/providers` 建一个 `127.0.0.1:18827` 的 `local_no_key` 记录；本地 18827 只回答 `/models` 探测，不承接模型生成 |

回放时序写入 `stages/pair-N/logs/replay-dsh.jsonl`；宿主与 worker 的完整 stderr 留在 `logs/host.err`；`logs/worker-observation.jsonl` 只记录调用路径/状态/事件元数据与固定样本文本（受控样本，不是用户数据）。

## 测量口径

`observer.js` 在页面就绪后由 `mygo-automation eval` 注入。它只读 DOM，不接管 `AgentTranscript`、`session-store` 或 IPC：

- 首字 = 正文候选容器（流式 `agent-reply` 或本轮新增的 `agent-message-assistant`）去掉首尾空白后的第一个字符；#833 之后是渲染后的可见文本首字符；
- 工具状态、`agent-run-state` 文案、占位符 `正在等待教练回复…`、纯空白都只记入 `ignored`，不成为首字；
- 复用旧消息的基线节点不参与本轮；run 必须先从终态进入 active state 才开始判定本轮正文；
- 发送时间由页面捕获的 `submit` 事件时间（`performance.now()`）给出；
- `waitForFirstBody` 在第二个 `requestAnimationFrame` 回调后立即返回（`timedOut: false`），真正超时返回 `timedOut: true` 并保留不完整的 `first`，分析层据此失败，不能把未完成等待伪装成成功。

时钟域规则（L1 机检）：

- 同一时钟才相减：`page-monotonic` 内算 `sendToDomMs`、`sendToFrameTwoMs`、`domToFrameOneMs`、`domToFrameTwoMs`；`worker-proxy-monotonic` 内算轮询 call 间隔与调用耗时；诊断日志自身时间戳内算冷启动分段；
- 跨进程只用同机 wall clock epoch 的显式区间（`*WallClockMs` 字段），不把两个进程的 monotonic 数相减；
- 不同时钟域传入 `comparableIntervalMs` 直接返回 `null`。

主要字段：

| 字段 | 端点 | 含义 / 边界 |
| --- | --- | --- |
| `sendToDomMs` | 页面 monotonic：submit → 首次正文 DOM 出现 | 发送到首次正文可被 DOM 读到；不含合成器实际呈现 |
| `sendToFrameTwoMs` | 页面 monotonic：submit → 首个正文后的第二个 rAF | 页面第二次 rAF 回调，是绘制请求代理上界；`frameTwoKind=page-raf-proxy-not-os-present`，不等于 OS 合成器 present |
| `domToFrameOneMs` / `domToFrameTwoMs` | 页面 monotonic | DOM 变化到下一帧 / 再下一帧；`frameTwo` 是保守的页面代理，不是 OS present |
| `presentationBoundary` / `measurementBoundaries` | 观测结果元数据 | 明确标出 rAF 代理与 `osCompositorPresent=NOT_MEASURED` |
| `screenshot` | 同机 wall clock | 记录截图命令开始/结束时刻、相对首字/第二 rAF 的真实滞后；截图发生在第二 rAF 完成后，不是首帧，也不是 OS present |
| `eventToProxyResponseWallClockMs` | 同机 wall clock：后端首条正文 `text_delta` 落库时间 → worker stdout 写出该响应帧 | 跨进程（worker → 代理），含 worker 调度/序列化；不是单调时钟区间 |
| `proxyResponseToPageDomWallClockMs` | 同机 wall clock：proxy 交出响应 → 页面 DOM 变更 | 含宿主 IPC 回传、React 更新；跨进程时间戳，毫秒级同机可比 |
| `eventToFrameTwoWallClockMs` | 同机 wall clock：事件时间 → 第二个 rAF | 汇总上两项 + 页面帧；不能分辨其中的 OS compositor 耗时 |
| `pollIntervalsMs` | proxy monotonic：相邻 `/api/agent/runs/<id>/events` call 帧间隔 | 实际轮询间隔；500 ms 是代码的默认「轮询结束后的等待值」，实测间隔含请求耗时与定时器抖动 |
| `proxy.eventPollSummary` / `pollDurationSummary` | proxy monotonic | 轮询间隔与单次轮询耗时分布 |
| 宿主诊断日志 `segmentsFromProcessStartMs` | 诊断日志同源 UTC 时间戳 | `process.start → window.shown / backend.autostart.finished / workspace.visible / settled` 的冷启动分段 |

冷 / 热定义：`cold` = 每个新隔离舞台、新宿主窗口的第一次请求（包含首次运行时装配后的第一轮 DSH 调用与页面首次发送）；`warm` = 同一进程、同一对话里的第二次请求，复测同一正文。两者都不清 OS 页缓存，所以 `cold` 不声称控制磁盘缓存。

## 不可测 / 不声称

- 冻结的 DSH/MCP 协议没有把握手、MCP 就绪独立写进 `run_events`（`run_timing` 已把 handshake 标为 `no_source`）；本基线不编造 DSH/MCP 内部冷启动毫秒数，只报告宿主/诊断可见的启动分段与首条正文事件。
- WebKitGTK 页面没有暴露 OS 合成器实际 present 时间；`frameOne/frameTwo` 是页面 rAF 代理，实际屏幕呈现时刻 `NOT RUN`。截图只能在 `waitForFirstBody` 完成后由 `mygo-automation screenshot` 捕获，因此不是首帧截图；真实捕获时刻与滞后记录在每个 run 的 `screenshot` 字段与 `actions.jsonl`。
- Windows WebView2 / 打包产物未在本机执行，`NOT RUN`；本基线只代表可见 Linux MyGo 窗口（GTK4 + WebKitGTK 6.0）上的未打包发布构建。
- 中文输入法、OS 级键盘/指针、真实模型质量不在本票内。
- 真实模型延迟不在此测量：回放分片时序是受控固定输入，不是质量或延迟结论。

## 产物

一次运行在 `--output` 下保存：

- `result.json`：候选 SHA/tree、环境、样本哈希、逐 run 时间线、分组汇总与 `allPassed`；
- `summary.txt`：控制台摘要副本；
- `actions.jsonl`：每次构建、自动化调用、发送、首字、终态与退出的时间与结果；
- `stages/pair-N/traces/{cold,warm}.json`：观察器原始 trace；`*-final-text.json`：终态页面文本；
- `stages/pair-N/logs/{host.out,host.err,worker-observation.jsonl,replay-dsh.jsonl}`；
- `stages/pair-N/screenshots/*-after-frame-two.png`：第二 rAF 完成后捕获的页面截图（不是首帧，详见 `screenshot` 元数据）；
- `stages/pair-N/xdg_config/知返/logs/zhifan-desktop.log`：隔离诊断日志（含关闭链路）；
- `stages/pair-N/logs/diagnostics-after-close.json`：关闭后重新解析的诊断日志与清理结果（标记、观测/终止/强杀 PID、剩余残留断言）。
