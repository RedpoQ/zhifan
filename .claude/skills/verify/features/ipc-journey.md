# 桌面 IPC 旅程（真子进程 + NDJSON 帧）

## Drive entry

- `entry_wsl`: `bash desktop/scripts/verify-windows.sh business`
- `entry_windows`: `pwsh -NoProfile -File desktop/scripts/verify-windows.ps1 -Journey business`
- `verify_case`: `desktop/backend_test.go#TestBackendLifecycleReachesTheRealWorker`

桌面端不是浏览器：React 调 `invoke('ipc_request')`，宿主侧 `desktop/internal/ipc/bridge.go`
拉起 `python -u -m app.ipc_worker`，请求与响应是同一条 stdin/stdout 上的 NDJSON 帧，帧后面
仍是同一个 FastAPI 应用。Rust 只做传输，不改错误分类。本文件覆盖这条链路上「完整学习旅程」
的真实运行证据：真子进程、真帧、真隔离数据根，不依赖 Windows，也不需要 Tauri 窗口。

`backend/tests/test_ipc_worker.py` 已经在真子进程上测协议场景（健康检查、上传、重启恢复线程
与草稿）。本文件不是把那个能力再建一遍，而是把覆盖从「协议场景」扩到「一次完整旅程」：
导入 → 组织教学 → 开始学习 → 存草稿 → 作答 → 重启 → 逐项读回。

## Sub-features

- `IPC-01-transport`：`GET /health` 经帧往返，记录 ready 耗时；stdout 只允许出现帧。
- `IPC-02-upload`：Markdown 以 `form.file.base64` 帧上传（`backend/app/ipc_worker.py` 的
  24 MiB 上限、32 MiB 帧上限），断言 `documentId`。
- `IPC-03-organize`：`POST /api/documents/{id}/generate-learning-units` 显式组织教学，
  再 `GET .../learning-units` 读回单元。
- `IPC-04-start`：显式开始学习 = 先按 `sourceRef` 找、找不到才 `POST /api/study-threads`；
  断言 `sourceState.status === "ready"` 且来源就是那个单元。
- `IPC-05-draft`：`PUT /api/notes/{noteId}`（`expectedRevision` + 幂等键）写草稿，断言
  revision 恰好 +1，再从线程 bundle 读回同一 revision 与正文。
- `IPC-06-answer`：`POST /api/recall/questions/{id}/answer` 提交一次作答，断言 `attemptId`、
  `rawAnswer`、`systemEvaluation.result`、`observationKind`，并断言资料历史列表里有它。
- `IPC-07-shutdown`：`SIGTERM` 结束 worker，断言进程确实退出（负退出码即信号终止）。
- `IPC-08-restart`：同一数据根起新 worker（新 PID），经帧重读同一线程、同一草稿 revision、
  同一 Attempt；再对同一单元走一次「开始学习」的「先找」那一半，断言仍是原线程、线程数不增。
- `IPC-09-increments`：`documents +1`、`study_threads +1`、`provider_calls +0`
  （`learning_units` 增量一并记录）。

## 怎么跑

```bash
bash scripts/backend-python.sh tests/ipc_journey_driver.py
```

`scripts/backend-python.sh` 会 `cd` 到 `backend/` 再用 `backend/.venv` 的解释器，所以脚本路径
相对 `backend/`。证据目录默认 `.logs/ipc-journey/<run-id>/`，数据根与 `HOME` 默认
`.logs/test-data/ipc-journey-<run-id>/`；两者都可以用 `--evidence` / `--data-root` 覆盖，
pytest 包装就是这么把它放进 `tmp_path` 的。

代码在哪：驱动 `backend/tests/ipc_journey_driver.py`，pytest 包装
`backend/tests/test_ipc_journey.py`。后端测试运行会自动带上这两个用例：

```bash
bash scripts/verify.sh backend --test tests/test_ipc_journey.py
```

放在 `backend/tests/` 而不是 `scripts/`：它驱动的就是 `test_ipc_worker.py` 驱动的那个 worker，
不需要前端；而 `scripts/` 下的每个路径都在 [`docs/TEST_GATE.md`](../../../../docs/TEST_GATE.md)
的选择表里逐条登记，新增一个文件要新开一行分类。

## 每步断言与什么算通过

驱动打印 `PASS 1` 到 `PASS 9`，并把每一步的请求形状、响应摘要与断言结果写进
`result.json`（49 条断言，`assertions.failed` 必须为 0）。判定通过的标准是退出码 `0`
加 `result.json` 的 `result: "PASS"`，不是「打印里没报错」。

| 步 | 关键断言 |
| --- | --- |
| 1 | ready 帧 `protocol === 1`、`pid` 等于子进程 PID；`/health` 的 `status`/`service`；隔离数据根四类计数全为 0 |
| 2 | `documentId` 非空、`fileName === "sample.md"`、`status === "ready"`、资料列表恰好一条 |
| 3 | `generated > 0`；读回单元非空且全部属于这份资料 |
| 4 | 动作前无线程；`sourceState.status === "ready"`；绑定来源 = 启动的那个单元；草稿 revision 从 1 开始；「先找」能找回这条线程 |
| 5 | 草稿 revision 恰好 +1；正文一致；线程 bundle 读回同一 revision 与正文 |
| 6 | `attemptId` 非空；`rawAnswer` 一致；`systemEvaluation.result === "unknown"`（没有判据判过它）；`observationKind` 非空；资料历史列表里有这条 Attempt |
| 7 | 进程已退出；退出码为负（信号终止） |
| 8 | 新 worker PID 与重启前不同；同一线程 / 同一 note / 同一 revision / 同一正文；同一 Attempt 的 id、正文、判定、提交时间都不变；同一单元仍解析到原线程，线程数仍为 1 |
| 9 | `documents +1`、`studyThreads +1`、`providerCalls +0`、`learningUnits > 0` |

## 失败分类

三种失败各有退出码，并且都写进 `result.json` 的 `failure`（含失败前最后 20 条原始帧与
stderr 尾部）：

| 退出码 | `failure.kind` | 含义 |
| --- | --- | --- |
| 1 | `assertion` | 软件说了与断言不符的话（含非预期 HTTP 状态、注入故障） |
| 2 | `frame` | stdout 出现无法解析成 JSON 帧的行 |
| 3 | `worker_exit` | worker 在帧还没回来时退出（附 stderr 尾部） |
| 4 | `timeout` | 单请求超过 30 s 或整条旅程超过 10 min |

反向证据是常驻开关，不是一次性手工改动：

```bash
bash scripts/backend-python.sh tests/ipc_journey_driver.py --inject-fault missing-thread
```

它让第 8 步去读一个不可能存在的 `threadId`。期望结果：退出码 `1`，
`failure.message` 指出第 8 步、`GET /api/study-threads/thread-does-not-exist-in-this-run`
与后端返回的 `404 RESOURCE_NOT_FOUND`，`steps` 停在 8（第 9 步不跑），
`assertions.failed === 1`。`test_ipc_journey.py` 的第二个用例每次运行都会核对这一条，
所以「驱动静默通过」这种回归进不了门禁。

## 与浏览器旅程的关系

共用同一批公开端点与同一批断言对象，差别在驱动面：

| | 资料旅程（浏览器） | 自由探索旅程（浏览器） | 本旅程（IPC 帧） |
| --- | --- | --- | --- |
| 入口 | `VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh` | `node frontend/scripts/check-free-journey-browser.mjs` | `bash scripts/backend-python.sh tests/ipc_journey_driver.py` |
| 驱动面 | 真实页面 + 公开 API | 真实页面 + 公开 API | 真子进程 + NDJSON 帧 |
| 证明什么 | 页面行为与持久化 | 页面行为与证据账本 | 桌面传输能走完同一条学习路径 |
| 证明不了什么 | 桌面 IPC 传输 | 桌面 IPC 传输 | 页面渲染、Tauri 窗口、Windows 原生包 |

两个驱动的事实口径一致：`/api/documents` 的 `total`、`/api/study-threads` 的行数、
`/api/agent/usage/daily` 的 `measuredCalls + unknownCalls + partialCalls`（即 `provider_calls`）。
三种计数都经公开读路径取，不打开数据库文件。

## Gotchas

- 这**不是** GUI 验收。它证明「桌面传输 + 业务旅程」可用；页面、Tauri 窗口与 Windows
  原生安装包仍未验证，不要用它替代桌面验收。
- worker 在 import 应用前把 fd 1 重定向到 stderr，stdout 只走帧。驱动按行解析，
  任何混进 JSON 的日志都会以退出码 `2` 立刻失败，而不是猜一个边界。
- `SIGTERM` 的退出码是负数（`-15`）。断言 `exitCode < 0` 而不是 `== 0`：
  `0` 只会出现在 EOF 或 `shutdown` 帧的正常收尾。
- 第 6 步的 `systemEvaluation.result` 是 `unknown`，这是**正确**结果：来源绑定回忆的答案是
  原文自述，没有判据判过它，也没有模型参与。驱动断言这个具体值，而不是断言「有个结果」，
  这样「悄悄编一个分数」才会被测出来。
- 单写 SQLite（非 WAL）：写请求与读请求重叠的瞬间读可能短暂失败。本驱动按顺序发帧，
  不并发，所以不做重试；真出现 5xx 就按断言失败记录下来。
- `result.json` 里的 `worktreeDirty` 是必读字段：为 `true` 时这份证据属于工作区，
  不能当成某个提交的运行结果。
- 数据根与 `HOME` 都在 `.logs/` 下，绝不写仓库 `data/`；pytest 包装用 `tmp_path`，
  不读用户真实数据。

## 状态

- 桌面 IPC 传输：`IMPLEMENTED`（`backend/app/ipc_worker.py`，与浏览器共用同一 FastAPI 应用）。
- 完整旅程驱动：`VERIFIED`（连续两次运行各 9/9 步、49/49 断言、退出码 0；证据
  `.logs/ipc-journey/<run-id>/result.json`）。两次运行的 `threadId`、`documentId`、
  `noteId`、`attemptId` 各自独立，说明隔离数据根没有串。
- 重启恢复：`VERIFIED`（第 7、8 步；同一数据根上新 worker、新 PID，草稿 revision 与
  Attempt 前后一致，线程数不增）。
- 反向证据：`VERIFIED`（`--inject-fault missing-thread` → 退出码 1、第 8 步点名失败）。
- 模型调用：`NOT RUN` 且不需要（`provider_calls +0` 是断言）。
- 页面渲染 / Tauri 窗口 / Windows 原生包：`NOT RUN`（本旅程不覆盖）。
