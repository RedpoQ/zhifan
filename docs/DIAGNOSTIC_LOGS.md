# 桌面诊断日志：定位与清除

面向用户与支持人员的说明。本文只描述桌面端（Tauri）持久诊断日志的生命周期；
后端内存日志与 HTTP 日志不在此文件范围内。

## 1. 两条日志，两种用途

| 日志 | 位置 | 保留策略 | 内容 |
| --- | --- | --- | --- |
| 最近运行日志 | 只在内存（Rust 环形缓冲） | 最近 200 行，退出即丢失 | 本地服务 stdout/stderr 原文、启动命令与 CWD；**可能含本机路径** |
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
   该操作只删除本应用自己的 `zhifan-desktop.log*` 文件，目录里的其他文件不动，删除后会重新读取目录并显示剩余文件数。
2. 或退出桌面程序后，直接删除第 2 节目录中的 `zhifan-desktop.log*`。程序下次启动会重新创建。

内存日志不需要清理：它不落盘，随进程退出消失。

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

## 7. `frontend.workspace_visible`（#428）

`frontend.workspace_visible` 是启动门（`frontend/src/components/desktop/AppStartupGate.tsx`）在
**桌面工作区框架已渲染到 DOM** 时记录一次的事件，无字段、无载荷。命令为
`record_frontend_workspace_visible`，前端入口 `lib/desktop-api.ts::recordWorkspaceVisible`。

它标记的是「外壳出现」，口径与 `setup.window.shown` 不同：后者是原生窗口显示，前者是
React 已经挂上左侧导航 / 顶栏 / 内容外框。**它不是「前端 settled」**：

- 它不等待任何业务数据（资料库、今日台、学习列表都还没发请求）；
- 它不表示页面可交互（依赖后端的写操作在就绪前不可用）；
- 一个进程一次启动只记录一次，重试不会重复记录。

所以它可以作为 #427 缺失的「前端 settled」指标的下界（`process.start → 框架可见`），
不能直接当作「数据已就绪」使用。要得到真正的 settled 时间，需要另加一个在首个
数据页报告 ready 之后记录的事件。
