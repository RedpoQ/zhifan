# F-D07 桌面壳自身：窗口状态、诊断日志、设置页服务状态

只有桌面才有的行为：窗口尺寸记忆、磁盘诊断日志、后端进程状态与退出码在设置页的呈现。

## Sub-features

- `F-D07-window-state`：调整窗口大小后重启，窗口回到上次的正常尺寸；`<run>/home/.zhifan/window-state.json` 是它的持久化位置。
- `F-D07-diagnostics`：`<run>/home/.local/share/com.zhifan.desktop/logs/zhifan-desktop.log` 只有固定事件码（`process.start`、`backend.autostart.finished` 等）。
- `F-D07-service-panel`：设置 → 运行与诊断 → 本地服务状态与日志：显示诊断目录、内存日志与清除按钮。
- `F-D07-clear-logs`：清除诊断日志只删自己的受管文件。

## How to get to it (user POV)

- 窗口：拖边框改大小 → 关掉 → 重开。
- 设置：侧栏「设置」（`Ctrl+,`）→「运行与诊断」区块。

## Driving it with WebKitWebDriver

状态：`NOT RUN`（本轮只作为证据读诊断日志）。补齐时可新建 `desktop-shell` 场景：
`POST /session/{id}/window/rect` 改尺寸 → 重启 → 读 `window-state.json` 与 `window/rect` 比对；
设置页断言诊断目录路径出现、点清除后文件数归零。

## Gotchas

- 窗口几何在无窗口管理器的会话里可能被截断/clamp，断言「结构上合法」比断言精确像素更稳。
- 诊断日志是白名单事件，不含自由文本；不要指望从里面读错误消息，那是内存日志（不落盘）。
- 改名或移动应用标识符会让日志目录变化，`com.zhifan.desktop` 是当前标识符。
