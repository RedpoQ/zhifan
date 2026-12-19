# 桌面功能验证地图

本目录是「桌面用户目标」的验证索引。状态来自当前源码与本文记录的真实运行证据，不按历史文档推定。

驱动只有一个：`desktop/scripts/verify-windows.ps1`（从 WSL 用 `desktop/scripts/verify-windows.sh`；纯 Linux Omarchy 主机用 `bash scripts/verify-windows-vm.sh --journey smoke|business|acceptance` 在 Windows 11 VM 内执行同一候选的未打包构建），
它用 `mygo-automation` 经 NDJSON socket 驱动 MyGo 宿主。规则见 [`../SKILL.md`](../SKILL.md)。
本目录不写第二套 launch。旧 WebDriver 断言到新 `eval`/绑定断言的逐条对照在
[`driver-mapping.md`](./driver-mapping.md)。

## 状态含义

| 状态 | 判定 |
| --- | --- |
| `IMPLEMENTED` | 当前源码有接通的桌面用户路径；本轮未单独跑过仍标 `NOT RUN` |
| `PARTIAL` | 只有部分子路径接通，或入口与结果和当前能力不一致 |
| `VERIFIED` | 绑定候选 SHA、运行目录与检查名的真实通过 |
| `NOT RUN` | 路径在，但本轮没跑过；不当作通过 |
| `BLOCKED` | 当前环境不具备执行条件（无显示服务、无 Provider 凭据、无可驱动的宿主）；写清阻塞原因 |

状态词只有上面五个，`scripts/check_verify_skill.py` 会拒绝自造状态。

## 基线前置条件

- Windows 侧：PowerShell 7、Node（构建前端）、一个带 backend 依赖的 Python
  （按 `ZHIFAN_WIN_PYTHON` → `C:\zf\app\python\python.exe` → `C:\zf\verify\python\python.exe` → `python.exe` 发现，`-Python` 可显式指定）。
- Windows VM（纯 Linux 主机）：`bash scripts/verify-windows-vm.sh --doctor` 检查 VM/共享/launcher；真实结果为 `.logs/verify-windows-vm/<run-id>/result.json`，不读到 WSL 舞台冒充。
- WSL 侧：Go 工具链与前端依赖；驱动自己交叉编译 `-tags e2e` 与无 tag 两种宿主。
- 每次运行一个舞台 `.logs/verify-desktop/<run-id>/`（证据）+ `%TEMP%\zdv-<run-id>\pkg`（包、数据、
  profile、socket）；两个实例并行互不可见（`parallel` 旅程断言）。
- 无 Provider 行、无 Provider 密钥；`provider_calls` 必须保持 0。
- 会话名、socket、profile、`ZHIFAN_IPC_DATA_DIR` 每轮独立；同一台机器可以同时跑两轮。

## 驱动约定

- 页面只能 `eval`：`snapshot` 与原生 `input` 对 `kind=page` 的窗口 `unsupported`（官方原文见
  [`../SKILL.md`](../SKILL.md) §1）。所以元素级覆盖率对 React 面是 **0**，不要引用 `snapshot`。
- 动作与读取都是页面级：`document.querySelector(...)` + `element.click()` + 原生 `value` setter，
  绑定调用走 `window.mygo.call("Desktop.<Method>", ...)`。
- 事实来源三处：`windows` 的窗口回答、`eval` 的 DOM/绑定回答、以 `mode=ro` 打开的 SQLite。
- 稳定句柄仍优先 `data-testid`、`aria-label`、`id`、`href`；不用坐标，不靠 DOM 顺序。
- 每个持久化结论都要第二入口或重启后重读，并核对数据库行。
- 前置数据不足时报失败原因，不弱化步骤迁就测试。

## 旅程

| 旅程 | 证明什么 | 检查数 |
| --- | --- | --- |
| `shell` | 窗口 `kind=page`、真实几何、改尺寸写入并重启恢复、失焦只衰减壳层、诊断日志写入与读写同源 | 11 |
| `business` | `StartBackend` → `running+healthy`；导入、自由学习线程、回读、重启后仍在；页面自己走通同一传输 | 10 |
| `release` | 无 `e2e` tag 的构建没有 socket，驱动以理由失败 | 2 |
| `acceptance` | #660 的八条路径，每条一个具名检查（`acceptance-*`） | 18 |
| `parallel` | 两个实例各自 socket/session/data 互不可见 | 4 |

`acceptance` 的逐条判据与实测值、以及十一条路径 × L1/L2/L3/W/P 的覆盖表，只在
[`docs/DESKTOP_VERIFICATION.md`](../../../../docs/DESKTOP_VERIFICATION.md) §8.1 与 §15 维护。

最近一次 Windows VM 实跑（2026-12-18，候选 `d9db22b9`，`dirty=false`）：`smoke` 7/7、`business` 15/15、`acceptance` 18/18 PASS，运行 ID `20261218-222042-2644390` / `20261218-222104-2645250` / `20261218-220252-2580610`，证据目录 `.logs/verify-windows-vm/`；边界与逐项说明见
[`docs/DESKTOP_VERIFICATION.md`](../../../../docs/DESKTOP_VERIFICATION.md) §4.2.1。此前 MyGo beta.11 升级候选（基于 `5e53c1fa`）在 2026-12-11 跑满五条旅程 **45/45**（运行目录 `20261211-210709-32260`，`provider_calls=0`），历史记录见 §16。

## 功能索引

| ID | 功能 | 源码状态 | 默认验证状态 |
| --- | --- | --- | --- |
| [F-D01](./material-journey.md) | 资料陪学：导入 → 阅读 → 组织教学 → 开始学习 | `IMPLEMENTED` | `PARTIAL`：导入、大纲与单段正文由 `acceptance-nomodel-reading-available` 与 `business` 覆盖；页面级「组织教学 → 开始学习」`NOT RUN` |
| [F-D02](./coach-boundary.md) | 教练讲解与无 Provider 边界 | `IMPLEMENTED`（本地壳）；模型回复 `BLOCKED`（无 Provider 凭据） | `PARTIAL`：两轮教练经过与上下文 `VERIFIED`；模型回复与「教练暂不可用」文案 `NOT RUN`；错题纠正/工件卡/Agent 动作状态/无模型入口 `NOT RUN` |
| [F-D03](./practice-feedback.md) | 练习、作答回执与反馈 | `PARTIAL` | `PARTIAL`：手动题面的判定与回执 `VERIFIED`；题包与 AI 点评 `NOT RUN`（需模型）；定时自测与练习草稿 `NOT RUN` |
| [F-D04](./mastery-evidence.md) | 掌握评估：能力目标 → 仪器 → 证据账本 | `IMPLEMENTED` | `PARTIAL`：自由学习线程的创建与回读由 `business` 覆盖；能力目标与证据账本 `NOT RUN` |
| [F-D05](./notes-review.md) | 坑点笔记与今日复习 | `IMPLEMENTED` | `PARTIAL`：笔记建改读、时钟代理的跨天复习与重开后的今日队列 `VERIFIED`；页面级笔记编辑与 FSRS 到期卡 `NOT RUN`；线程疑问收尾/笔记草稿求助/换版回看/开放自评 `NOT RUN` |
| [F-D06](./resume-restart.md) | 断点恢复：重启后从两个入口续学 | `IMPLEMENTED` | `PARTIAL`：窗口几何、资料与线程、今日队列在重启后一致 `VERIFIED`；「从续学入口回到原线程」与练习草稿恢复 `NOT RUN` |
| [F-D07](./desktop-shell.md) | 桌面壳自身：窗口状态、诊断日志、设置页服务状态、图解预览、请求取消、后端生命周期 | `IMPLEMENTED` | `PARTIAL`：窗口/日志/预览/取消/退出检测 `VERIFIED`；worker 退出后的 `StartBackend` 恢复已修，回归判据见下文 |

## 已修缺陷（#660 轮，回归判据保留）

| 缺陷 | 现状与证据 | 归属 |
| --- | --- | --- |
| worker 退出后 `StartBackend` 不恢复：`Start` 只在 `m.session == nil` 时启动，死掉的 session 占着槽位，而 `Snapshot` 已报 `has_child=false` | 已修：`desktop/backend.go` 在 `m.session.Done()` 时清槽并重新启动；回归判据 `acceptance-backend-start-after-exit`，历史因果与全量记录在 [`docs/DESKTOP_VERIFICATION.md`](../../../../docs/DESKTOP_VERIFICATION.md) §14/§16 | `desktop/backend.go` |

#652 轮的两处缺陷（页面走 HTTP、诊断日志读写不同源）已修好：本轮 `page-reaches-backend`、
`diagnostic-log-binding-reads-it`、`diagnostic-log-clear-removes-it` 均 `VERIFIED`，
历史与因果在 [`docs/DESKTOP_VERIFICATION.md`](../../../../docs/DESKTOP_VERIFICATION.md) §13。

## 已知边界（不写进通过结论）

- **React 面无元素级覆盖**：page 窗口没有元素树，`snapshot`/`input` 不可用（官方原文见
  [`../SKILL.md`](../SKILL.md) §1）。
- **打包产物不在固定 VM 旅程内**：安装器、`mygo build` 的内嵌资源、便携运行时由 W3 人工发布清单另验（修复后候选 `440908d9`：W3-1 安装/卸载 PASS、W3-2 正式首次启动 PASS、W3-3 便携 Python/DSH 与缺运行时按名失败 PASS、W3-4/W3-5 `NOT RUN`、W3-6 `BLOCKED`，见 `docs/DESKTOP_VERIFICATION.md` §4.3）。
- **真实模型质量**：需要授权与凭据；不给 `VERIFIED`，只给样本与人工评分。
- **无 OS 输入**：输入法、Tab 顺序、真实指针拖拽不在覆盖内。
- **PDF/DOCX/PPTX 导入**：本轮只验证 Markdown。
- **Linux 原生窗口**：当前 Omarchy 已装 GTK 4.14+ 与 WebKitGTK 6.0，可按 [`../SKILL.md`](../SKILL.md) §4.3 运行 `go tool mygo dev` 并用 `mygo-automation` 做 `eval`/`screenshot`；只覆盖开发态页面与视觉观察，不覆盖 Windows WebView2、发布路径或 OS 级输入。
- **Windows VM**：`bash scripts/verify-windows-vm.sh --journey smoke|business|acceptance` 覆盖未打包 release/e2e 构建的真实 WebView2、IPC、隔离数据目录、资料导入、笔记与重启恢复、无模型时 `provider_calls=0`、release 无自动化 socket，以及 18 项确定性 `acceptance` 检查（无模型路径全部实测，模型路径仍 `L3 = NOT RUN`）；W3 人工发布清单另在修复后候选 `440908d9` 增量验证：W3-1 安装/卸载 PASS、W3-2 正式首次启动 PASS（无可见控制台窗口）、W3-3 便携 Python/DSH 与缺运行时按名失败 PASS（release 不回落 PATH）、W3-4/W3-5 `NOT RUN`、W3-6 `BLOCKED`（`docs/DESKTOP_VERIFICATION.md` §4.3）。

## 证据命名

每次运行用 `.logs/verify-desktop/<run-id>/evidence/`。引用具体文件（`02-window-resized.png`、
`window-state-before-restart.json`、`api-upload.json`、`db-counts.json`），不只写「截图已保存」。
清理不删除证据。
