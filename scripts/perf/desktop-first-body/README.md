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

## 联合联测：首字等待、轮询间隔与排版抖动（#835）

`joint_bench.py` 复用本目录的 `bench.py`、`replay_dsh.py`、`worker_proxy.py`、`observer.js` 与隔离舞台，在同一个桌面可见窗口里用同一混合回答做冷、热与证据三组回放，并把页面、worker 代理与 DSH 回放对齐到同一请求。

- 固定样本：`sample.md`（#827）后接 `frontend/src/components/ui/math-rendering.samples.ts` 的 `MATH_MIXED_SAMPLE`（#834，脚本按源码提取，不复制样本正文）。两个分量与联合样本的 SHA-256 写入 `result.json` 的 `sample`。
- 隔离与回放：沿用 #827 的临时 `HOME`、数据根、Unix socket、发布态 `-tags e2e` 宿主与受控 DSH 回放；本次使用保留端口 `18835`，不访问真实模型、凭据或所有者窗口。
- 复跑：

```bash
python3 scripts/perf/desktop-first-body/joint_bench.py \
  --pairs 3 \
  --output .logs/perf/desktop-joint/<run-id>
```

`--pairs` 每组启动一个新的可见窗口，窗口内依次回放 `cold`、`warm`、`evidence` 三次同一请求；`--skip-build` 复用同一输出目录里已有的宿主二进制，仍需磁盘上已有同树 `frontend/dist`。默认端口 `18835` 必须空闲。

同一请求对齐与分开统计：

| 维度 | 证据来源与口径 |
| --- | --- |
| 请求对齐 | 页面 `armed.requestId/promptSha256`、worker 代理 `POST /api/agent/runs` 的 `inputSha256`、runId 与事件轮询路径、DSH 回放的 prompt/chunk/turn-end 行都必须在同一窗口内一一对应；任一不符判该 run 失败 |
| 轮询耗时 vs 等待间隔 | worker 代理单调时钟 `worker-proxy-monotonic`：`pollCallDurationsMs` 是单次 `/events` 请求的 call→result；`pollWaitIntervalsMs` 是 result→下一次 call；`eventPollIntervalsMs` 是 call→call 全周期。500 ms 只是代码默认定时器值，报告写实测分布 |
| 首字与绘制 | 页面单调时钟 `page-monotonic` 的 `sendToDomMs`、`domToFrameOneMs`、`domToFrameTwoMs`；跨进程只用同机 wall clock 的 `stagesWallClockMs`（页面提交→worker 创建→回放 prompt→首条正文分片→后端事件时间→代理交付→页面 DOM→第二 rAF）；跨时钟域不相减 |
| 滚动位移 | `joint_observer.js` 逐 rAF 记录 `agent-messages` 的 `scrollTop/scrollHeight/clientHeight/distanceFromBottom` 与滚动事件；分析输出净位移、总变差、最大帧跳变、≥32 px 跳变列表、方向反转次数及跳变是否邻近公式事件/终态 |
| 公式重复排版 | 只扫描当前回答容器（流式 `agent-reply` 或本轮新增助手消息）里的 `math-inline` / `math-block` 节点，MutationObserver + rAF 记录 added/removed/source-changed/height-changed；同一 `data-math-source` 再次作为新 DOM 节点出现记为 `retypeset`，若此前已移除则同时记为 `flicker`，按终端状态分为流式阶段与终态切换阶段 |
| 增量绘制序列 | 逐 rAF 快照中的 `bodyChars/bodyTrimmedChars/scroll/math/runState` 变化序列，含帧间隔分布、最大帧间隔、首个正文附近快照与终态后的帧数 |
| 截图 | `cold`/`warm` 在第二 rAF 后与终态后截图；`evidence` 组从发送后约每 160 ms 取图直到终态后 0.25 s，并映射每张图相对发送/首字的时间、最近快照与邻近公式/滚动事件 |

报告字段与原始分布：

- `result.json`：`runs[]` 保留逐 run 全部原始数组（轮询间隔、耗时、等待、滚动跳变、公式事件、截图映射、请求各阶段 wall-clock 区间、失败列表），`summary` 按 `cold`/`warm`/`evidence` 给出 count/min/median/max 与 `values` 原始值；`isolation` 记录仓库 `data/` 指纹与端口释放。
- `distributions.tsv`：逐 run 标量指标、轮询数组与滚动跳变的扁平原值。
- `stages/pair-N/traces/{cold,warm,evidence}-joint.json`：未聚合的 rAF 快照、滚动事件、公式事件；`stages/pair-N/screenshots/`：对应截图；`logs/`：worker 代理、DSH 回放、宿主 stderr 与关闭后诊断/清理记录。

边界：与 #827 相同的页面 rAF 代理不是 OS 合成器 present；跨进程区间是同机 wall clock 上界，含进程调度；DSH/MCP 握手没有独立 `run_events` 边界；滚动是共享对话容器绝对位移，cold 从空对话开始而 warm/evidence 含之前回答；同一帧内 0 ms 间隔的公式卸载/重挂不等于人眼可见闪烁；实时录屏、Windows WebView2 与打包产物为 `NOT RUN`。L1 机检：

```bash
bash scripts/backend-python.sh -m pytest tests/test_desktop_joint_measurement.py -q
```
