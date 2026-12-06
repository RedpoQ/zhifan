# 桌面诊断日志：定位与清除

面向用户与支持人员的说明。本文只描述桌面端（Tauri）持久诊断日志的生命周期；
后端内存日志与 HTTP 日志不在此文件范围内。

## 1. 两条日志，两种用途

| 日志 | 位置 | 保留策略 | 内容 |
| --- | --- | --- | --- |
| 最近运行日志 | 只在内存（Rust 环形缓冲） | 最近 200 行，退出即丢失 | 本地服务 stdout/stderr 原文、启动命令与 CWD；**可能含本机路径** |
| 后端启动失败转储 | 与磁盘诊断日志同目录的 `zhifan-backend-failure.log` | 单文件 512 KiB，超出保留尾部；每次失败覆盖写；**启动成功后删除** | 同「最近运行日志」的原始行（traceback、绝对路径、环境里的凭据），**只在本地服务启动失败时出现** |
| 磁盘诊断日志 | 系统应用日志目录（见下） | 单文件 512 KiB，最多 1 个当前文件 + 3 个归档（上限 2 MiB） | 只记录固定事件代码（+ 计数/布尔/固定步骤标签）与 UTC 时间戳 |

两条日志都**只在本机**，没有自动上传、没有远端遥测。设置页「运行与诊断 → 本地服务状态与日志」同时展示两者：上半部分是最新 200 行内存日志，下半部分是磁盘日志目录、占用与清除按钮。

## 2. 目录在哪里

目录由 Tauri 的 `app_log_dir()`（应用日志目录）解析，标识符为 `com.zhifan.desktop`，**不再写到 exe 所在目录**：

| 平台 | 路径 |
| --- | --- |
| Windows | `%LOCALAPPDATA%\com.zhifan.desktop\logs\` |
| macOS | `~/Library/Logs/com.zhifan.desktop/` |
| Linux | `$XDG_DATA_HOME/com.zhifan.desktop/logs/`（默认 `~/.local/share/com.zhifan.desktop/logs/`） |

文件名 `zhifan-desktop.log`，轮转出的归档为 `zhifan-desktop.log.1` … `zhifan-desktop.log.3`。

最省事的定位方式：打开 设置 → 运行与诊断 → 本地服务状态与日志，「诊断日志文件」一行直接显示**当前机器上的真实绝对路径**，可选中复制。

Windows 手动定位：`Win+R` → 粘贴 `%LOCALAPPDATA%\com.zhifan.desktop\logs` → 回车。

## 3. 如何清除

1. 设置 → 运行与诊断 → 本地服务状态与日志 → 点「清除诊断日志」。
   该操作只删除本应用自己写进该目录的日志文件（`zhifan-desktop.log*` 与 `zhifan-backend-failure.log`），目录里的其他文件不动，删除后会重新读取目录并显示剩余文件数。
2. 或退出桌面程序后，直接删除第 2 节目录中的 `zhifan-desktop.log*` 与 `zhifan-backend-failure.log`。程序下次启动会重新创建。

内存日志不需要清理：它不落盘，随进程退出消失。

### 3.1 `zhifan-backend-failure.log` 不能原样分享

同目录下的 `zhifan-backend-failure.log` 不属于「磁盘诊断日志」，它是**原始后端输出**：

- 只在 `start_backend` 失败时写一次，内容是 `[start-failed] <原因>` 加上内存里那 200 行后端 stdout/stderr；
- 一次失败一份，覆盖上一次，最多 512 KiB（超出时丢掉最旧的行，保留解释退出的尾部）；
- 启动成功时**删除上一份**：成功的启动让旧的失败报告过期，留着会让人把旧 traceback 当成本次状态。

它存在的理由：后端进程如果在**导入期**就崩（缺依赖、启动环境里的变量不全），内存日志会随进程退出一起消失，
桌面壳只剩 `backend.autostart.finished ok=false`，用户只看到「本地服务未能启动」却说不出原因。
代价是它必然含原文：后端自己的 traceback、**本机路径与用户名**，以及后端环境里的**凭据**（`DEEPSEEK_API_KEY`、
`ZHIFAN_LLM_API_KEY` 一类的值可能出现在报错行或打印出来的配置里）。
它没有脱敏，也**不要**把它当「可以贴出去的东西」：分享前按内存日志对待，先自己删掉路径与凭据，
也不要原样贴进 issue / 群聊 / 评审评论。

## 4. 磁盘日志为什么可以安全分享

持久化是**按事件白名单**写入的（`frontend/src-tauri/src/diagnostics.rs`）：

- 只有静态事件代码（如 `process.start`、`setup.window.create_failed`）与固定的安全字段（`count=`、`ok=`、`step=`）；
- 事件类型里没有自由文本分支，因此错误对象、异常消息、绝对路径、文件名、URL、`Authorization`/`Cookie` 头、API Key、Provider 凭据、配置转储**在类型层面无法写入**；
- 单行长度上限 512 字节，写入超过上限直接丢弃；主动旋转失败时放弃写入，不会把文件写超上限；
- 日志级别只有 `INFO` / `WARN` / `ERROR`，没有 Debug/Trace 级别，生产构建不会额外输出详细载荷。

因此磁盘日志可以附在 issue 里作为支持材料。**但内存日志不行**：它包含本地服务原始输出、启动命令与工作目录，可能暴露本机用户名和绝对路径。分享截图或文本前请自行检查或只分享磁盘日志。

## 5. 行为边界（非目标）

- 不做 ELK/Loki/云端采集，不自动上传日志。
- 不引入行为分析；日志只用于本地排障。
- 旧版本遗留在 exe 同目录的 `desktop-startup.log` 不会被新版本自动删除（那不是受管目录）。升级后可以手动删除该文件，之后不会再生。

## 6. 实现与测试位置

- 实现：`frontend/src-tauri/src/diagnostics.rs`（白名单事件、固定字段、UTC 时间戳、有界轮转/保留、清除）。
- 接线：`frontend/src-tauri/src/lib.rs`（`setup` 用 `app_log_dir()` 初始化、`get_diagnostic_log_info` / `clear_diagnostic_logs` 命令）。
- 确定性检查：`frontend/src-tauri/src/tests/log_lifecycle.rs`（事件行只含静态代码与安全字段、时间戳、轮转上限、失败旋转不追加、单行上限、保留清理、清除只删受管文件）。
- 用户界面：`frontend/src/components/settings/LocalServiceDiagnostics.tsx`。

## 7. 启动三段：`frontend.workspace_visible` 与 `frontend.settled`

启动基线（#427）要的是三段：`process.start → 窗口可见`、`process.start → backend.ready`、
`process.start → 前端 settled`。第三段由两个不同的事件界定，**它们的口径不同，不能互相顶替**。

### 7.1 `frontend.workspace_visible`（#428 / #493）：下界

`frontend.workspace_visible` 记录的是**工作区框架的首帧已经提交**。命令为
`record_frontend_workspace_visible`，前端入口 `lib/desktop-api.ts::recordWorkspaceVisible`，
记录点与判定在 `lib/workspace-visible.ts`（`recordWorkspaceVisibleOnce`），由
`frontend/src/components/desktop/DesktopWorkspaceFrame.tsx` 的首次 commit effect 调用。
事件无字段、无载荷。

它标记的是「外壳出现」，口径与 `setup.window.shown` 不同：后者是原生窗口显示，前者是
React 已经提交了一次左侧导航 / 顶栏 / 内容外框的渲染。**它不是「前端 settled」**：

- 它不等待任何业务数据（资料库、今日台、学习列表都还没发请求）；
- 它不表示页面可交互（依赖后端的写操作在就绪前不可用）。

**记录点为什么在框架上，而不在启动门的 `initializing` 阶段（#493）**：#493 之前这条事件由
启动门在 `view.phase === 'initializing'` 时记录。那个条件记录的是「启动门当前觉得自己还在
初始化」，不是「框架已经出现」，两者在热启动时会分叉：真机热启动实测
`backend.ready 19:19:03.220` → `workspace_visible 19:19:03.248`，事件比后端就绪**晚** 28 ms。
根因是 Rust 在 `setup` 里就能记下 `backend.ready`，而渲染进程要等页面加载完才提交首帧；
启动门的阶段条件对这个间隔毫无约束。把记录点挪到框架自己的首次 commit 之后：

- 事件时间戳必然 **≤ 首帧被截图的时间**（截图只可能晚于首帧提交），这正是 #428 验收需要的下界；
- 与后端就绪解耦：后端在首帧之前就已就绪（热启动）也照样记录，不依赖 `initializing` 阶段；
- 一个进程一次启动只记录一次：重复渲染、框架重新挂载（失败页重试后再进初始态）都不产生第二条。

因此这条事件的正确用法是「首帧上界不超过截图」的下界，**不是**「早于 `backend.ready`」的证据。
冷启动里它确实比 `backend.ready` 早（后端忙 9.36 s 的样本：
`workspace_visible 19:17:55.120` → `backend.ready 19:18:04.476`）；热启动里两者先后可以反转，
这不影响它作为「框架出现」时刻的口径。

**为什么不能拿它当 settled 用**：它和 settled 描述的是不同的事实——一个是外壳的首帧，
一个是首批数据已经画出来；前者不等待任何业务数据。把 `workspace_visible` 当成第三段，
会把「首屏数据出来」缩写为「外壳出现」，测得的耗时几乎等于第二段，指标失去意义；
而且它无法反映首屏读请求慢或失败。

### 7.2 `frontend.settled`（#272）：上界

`frontend.settled` 是启动门在**首屏数据就绪**时记录一次的事件。命令为
`record_frontend_settled`，前端入口 `lib/desktop-api.ts::recordFrontendSettled`，判据在
`frontend/src/lib/startup-settled.ts`，计数点在统一 transport
（`frontend/src/lib/transport.ts`，只数 GET）。

判定口径：

1. 启动门把后端就绪的结论写下来时开始计数（这时排队中的业务请求才被放行）；
2. 此后派发的每一条读请求（GET）都算进首批。写请求不算：它们由用户操作发起，
   不是首屏数据；
3. 最后一条读请求结束后的一个宏任务里没有新的读请求，批次结束（这样「读到 A 再读 B」
   的链式首屏仍落在同一批）；
4. 批次结束且启动门完成了随之而来的渲染提交之后，记录一次。记录时刻晚于
   「响应到达」，因为读请求结束不等于已经画出来；
5. 一个进程一次启动只记录一次，重复渲染、重复读请求、重试都不会产生第二条。

字段只有两个安全标量：

| 行 | 含义 |
| --- | --- |
| `INFO frontend.settled ok=true requests=3` | 首批 3 条读请求全部成功 |
| `WARN frontend.settled ok=false requests=3` | 首批 3 条读请求里有失败的那一条也算 settled，只是标记为失败 |
| `WARN frontend.settled ok=false requests=0` | 启动门超时 / 拉起失败，没有首屏数据可等 |
| `INFO frontend.settled ok=true requests=0` | 就绪后 5 秒内一条读请求都没有（首屏不依赖数据，或漏了读请求） |

**失败也算 settled**：任一首屏读请求失败、或启动门给出终态失败（超时、`start_backend`
抛错），都记录一次带 `ok=false` 的事件，而不是不记。指标缺席会被误读成「无限慢」，
而 `ok=false` + `requests=` 能把「读失败」和「根本没就绪」分开。轮询中一次性的
就绪读取失败（`readFailed`）不算终态失败：下一轮可能就绪，此时记 settled 会把指标
截短。

### 7.3 三者与时序关系

```
冷启动：process.start → setup.window.shown → frontend.workspace_visible → backend.ready → frontend.settled
                     （原生窗口）      （框架首帧提交，下界）      （服务可用）      （首屏数据画出来，上界）

热启动：process.start → backend.ready → frontend.workspace_visible → frontend.settled
                              （Rust setup 内）  （页面加载后的框架首帧）
```

- 第二段（`process.start → backend.ready`）与第三段（`process.start → frontend.settled`）
  都用 `process.start` 做起点，差值就是「后端可用之后前端还要多久」；
- `frontend.workspace_visible` 与 `backend.ready` 的先后**不保证**：冷启动时外壳先到，
  热启动时后端可能先就绪（真机 +28 ms）。它的口径是「框架首帧」，不是「早于就绪」；
- `frontend.workspace_visible` 只能作为第三段的下界参考，不能单独当作 settled；
- 失败启动同样有 `frontend.settled`（`ok=false`），所以第三段不会因为启动失败而缺失。

采样脚本 `scripts/perf/bench-startup.ps1` 已采三段（#272 第二轮）：`frontend.settled`
按 `ok=` / `requests=` 原样进 `startup.tsv`，`startup-summary.tsv` 给每段的中位数与范围。
脚本不采 `frontend.workspace_visible`，也不拿它顶替 settled；只有先到后端就绪、
始终没有 `frontend.settled` 的那个样本按 FAIL 处理，而不是记成 0。

## 8. 关闭链路：四条事件

关闭应用时，磁盘日志按事件发生顺序记录四条，一次关闭各一条：

| 事件代码 | 记录点 | 含义 |
| --- | --- | --- |
| `window.close_requested` | `WindowEvent::CloseRequested` | 用户或系统要求关闭主窗口；后端清理从这一步开始 |
| `app.exit_requested` | `RunEvent::ExitRequested`（`app.run` 回调） | 事件循环接受了这次退出请求 |
| `window.destroyed` | `WindowEvent::Destroyed` | 主窗口已销毁 |
| `process.exit` | `RunEvent::Exit`（`app.run` 回调） | 事件循环正在销毁；`std::process::exit` 紧随其后 |

实测（#485，Windows 真机三次关闭）：`close_requested → app.exit_requested` 52–53 ms、
`→ window.destroyed` 11–18 ms、`→ process.exit` 32–37 ms，3/3 都是四条各一条。

四条都只带时间戳与事件名，口径与第 4 节的白名单一致。

**为什么不写在 `.run()` 之后**：tauri 2.11.3 的 `App::run` 不返回，事件循环结束时直接
`std::process::exit`（`tauri-2.11.3/src/app.rs`）。写在 `.run(...)` 之后的 `diag(..)` 永远执行不到——
#483 实测，同一份日志里 `window.close_requested` 有 67 条而 `process.exit` 有 0 条，不是样本不足。
#485 起这两条记录挪进 `app.run(|_app, event| …)` 的回调（`frontend/src-tauri/src/lib.rs`），
所以 `process.exit` 现在真的可达。

`app.exit_requested` 每次关闭只记一条：Tauri 会从两条内部路径报告同一件事
（`AppHandle::exit` 与「最后一个窗口被销毁」），而一次关闭只对应一次退出请求，所以重复报告
不再追加（`exit_chain_record`）。判「应用自己关的」看这四条齐全，判「被强杀」看它们缺失。
