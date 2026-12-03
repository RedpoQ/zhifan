# F-D07 桌面壳自身：窗口状态、诊断日志、设置页服务状态

只有桌面才有的行为：窗口尺寸记忆、磁盘诊断日志、后端进程状态与退出码在设置页的呈现、窗口失焦对比度衰减（`#335`）。

## Sub-features

- `F-D07-window-state`：调整窗口大小后写盘 `<run>/home/.zhifan/window-state.json`（`version=2`），重启后读取持久化几何恢复窗口（`VERIFIED`）。
- `F-D07-diagnostics`：`<run>/home/.local/share/com.zhifan.desktop/logs/zhifan-desktop.log` 仅记录固定事件码（`process.start`、`backend.autostart.finished` 等）（`VERIFIED`）。
- `F-D07-service-panel`：设置 → 运行与诊断 → 本地服务状态与日志：显示 `运行中`、隔离诊断目录与真实文件计数（`VERIFIED`）。
- `F-D07-clear-logs`：点「清除诊断日志」删除受管日志文件，UI 报已清除且目录归零（`VERIFIED`）。
- `F-D07-focus-attenuation`：窗口失焦（`data-window-focused="false"`）只将壳层（侧栏 / 顶栏 `opacity=0.78`）衰减，正文区保持 `opacity=1`，恢复聚焦还原（`VERIFIED`）。
- `F-D07-tray`：系统托盘 —— **不适用**（已核实 `frontend/src-tauri/Cargo.toml` 与 `frontend/src-tauri/src/` 未启用托盘图标与菜单）。

## How to get to it (user POV)

- 窗口：改大小 → 关掉 → 重开。
- 设置：侧栏「设置」（`Ctrl+,`）→「运行与诊断」区块 →「查看技术详情与诊断日志」。
- 失焦：切到其他窗口触发 `blur` / `focus`。

## Driving it with WebKitWebDriver

状态：`VERIFIED`（`shell-journey`，`#335`；系统托盘不适用）。

- 场景：`shell-journey`（`scripts/drive/shell-journey.mjs`）
- 复跑：`node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs run shell-journey --label shell --record`
- 候选 SHA：`0161bcd0dff768a5f28b7dea245b0d7e8a377582`
- 证据：`run` 打印的 `.logs/verify-desktop/<run-id>/evidence/`；`<run-id>` 是运行时的时间戳加 `--label`，`.logs/` 被 `.gitignore:69` 忽略，不进仓库，要证据就当场重跑。
- 历史运行：该候选上跑过一次 13 项检查全过的运行（记录在 `9a363728`），产物是 6 张截图 + `.ui.txt`、`window-rect-*.json`、`window-state-*.json`、`app-diagnostics-before-clear.log`、`checks.json`，`provider_calls=0`。那次的证据目录同样是本地临时产物，仓库里没有原件；这组数字属于那次运行，不当作重跑结论。

## Driving it on Windows (cua)

Windows 上没有 WebKitWebDriver，`msedgedriver` 又需要一个 WebView2 从不打开的 DevTools 端口（实测见
[`docs/DESKTOP_VERIFICATION.md`](../../../../docs/DESKTOP_VERIFICATION.md) §3.1）。这一档改走 UIA 树，只证桌面表面（`windows-surface`）。

状态：`VERIFIED`（`windows-surface`：默认子集 10 项与 `--with-input` 12 项都在候选 `0cfe97da` 上实测通过，产物 `ba28dc1` 便携包，2026-12-03）。

- 场景：`windows-surface`（`scripts/drive/windows-surface.mjs`）
- 默认子集（10 项，纯后台，不借前台）：`harness.mjs windows --package <便携包目录>`，驱动由 `ZHIFAN_CUA_DRIVER` 指定；
  证据目录：`.logs/verify-desktop/20261203-094412-windows/evidence/`（1 张截图 + `.ui.txt`、`01-window.uia.txt`、
  `focus-*.json`、`shutdown.json`、`checks.json`）
- 输入子集（在上面 10 项后追加 2 项，借一次前台再还原）：同一条命令加 `--with-input`，写在行末；
  证据目录：`.logs/verify-desktop/20261203-094449-windows/evidence/`（另含 `02-after-input.uia.txt`、
  `input-diff.json`、`focus-after-input.json`，共 2 张截图）
- 默认子集的 `checks.json` 里没有输入相关检查，`result.json` 的 notes 写 `input: 未运行（未给 --with-input）`；
  不给 flag 就不存在「输入过了」这个结论。
- 默认子集证到：便携包自带解释器；窗口真实几何 2560×1392；截图像素 256 个不同字节值；DOM 的
  `today-topic-input` / `desktop-navigation` 出现在 UIA；仓库 `data/` 指纹不变；
  关闭走应用自己的「关闭」控件，`via=close-control`。
- `--with-input` 额外证到：中文输入把「开始学习」从禁用变为可点。

不写在这一档里的：学习旅程、页内 JavaScript、隔离数据根（`launch_app` 无 env 参数）、「不打扰」
（默认子集不做输入注入；文本输入必须前台投递，且应用自己显示窗口时可能取走前台）。

## Gotchas

- **WSLg / GTK3 CSD 装饰帧漂移（已由 `#346` 修复）**：此前在 Linux WSLg 下，`tao` `connect_configure_event` 把含 CSD 阴影与标题栏的矩形写入 `inner_size`，导致 `1024x700` 被保存为 `1076x799`、重启后再漂移成 `1128x898`（每次 `+52x+99`）。`#346` 在 Linux 端改为直接读取 `gtk_window.size()`（与 `gtk_window_resize()` 内容坐标系严格可逆），`shell-journey` 实测已收敛至 `savedBefore=1024x700`、`rectAfter=1024x700`、`savedAfter=1024x700`（`csdDrift: { dw: 0, dh: 0 }`），Windows/macOS 路径未受影响。
- 诊断日志是白名单事件，不含自由文本；内存日志与磁盘固定事件日志分开呈现。
- 改名或移动应用标识符会让日志目录变化，`com.zhifan.desktop` 是当前标识符。
