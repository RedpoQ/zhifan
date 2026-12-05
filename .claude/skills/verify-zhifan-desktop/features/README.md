# 桌面功能验证地图

本目录是「桌面用户目标」的验证索引。状态来自当前源码与本文记录的真实运行证据，不按历史文档推定。

驱动只有一个：`.claude/skills/verify-zhifan-desktop/scripts/harness.mjs`（规则见 `../SKILL.md`）。地图不写第二套 Launch。

## 状态含义

| 状态 | 判定 |
| --- | --- |
| `IMPLEMENTED` | 当前源码有接通的桌面用户路径；本轮未单独跑过仍标 `NOT RUN` |
| `PARTIAL` | 只有部分子路径接通，或入口与结果和当前能力不一致 |
| `VERIFIED` | 绑定候选 SHA、运行目录与场景的真实通过 |
| `NOT RUN` | 路径在，但本轮没跑过；不当作通过 |
| `BLOCKED` | 当前环境不具备执行条件（无显示服务、无 Provider 凭据）；写清阻塞原因 |

状态词只有上面五个，`scripts/check_verify_skill.py` 会拒绝自造状态。

## 基线前置条件

- 未打包 release 二进制已构建：`node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs build`。
- `backend/.venv` 存在（Python 解释器由 `ZHIFAN_PYTHON_PATH` 指过去）；本 Skill 不装依赖。
- 每次运行一个隔离目录 `.logs/verify-desktop/<run-id>/`：`home/`、`data/`、`evidence/`。
- 无 Provider 行、无 Provider 密钥；`provider_calls` 必须保持 0。
- 同一时间只允许一个本 Skill 的运行（`libwebkit2gtk` 只允许一个自动化上下文）。
- Linux/WSLg 下需要 `$DISPLAY` 或 `$WAYLAND_DISPLAY` 可用；纯 headless 无显示服务的环境属于 `BLOCKED`。

## 驱动约定

- 用户动作经真实控件：点、打字、挂文件、后退。禁止内部 setter、直接写库、测试专用端点。
- 事实来源三处：屏幕、应用自己的 IPC 传输（只读 GET）、以 `mode=ro` 打开的 SQLite。
- 每个持久化结论都要第二入口或重启后重读，并核对数据库 revision。
- 稳定句柄优先 `data-testid`、`aria-label`、`id`、`href`；不用坐标，不靠 DOM 顺序。
- 前置数据不足时报失败原因，不弱化步骤迁就测试。

## 功能索引

| ID | 功能 | 源码状态 | 默认验证状态 |
| --- | --- | --- | --- |
| [F-D01](./material-journey.md) | 资料陪学：导入 → 阅读 → 组织教学 → 开始学习 | `IMPLEMENTED` | `material-journey` `VERIFIED`（Markdown） |
| [F-D02](./coach-boundary.md) | 教练讲解与无 Provider 边界 | 本地壳 `IMPLEMENTED`；模型回复 `BLOCKED`（无 Provider 凭据） | 无 Provider 提示 `VERIFIED`；模型回复 `NOT RUN` |
| [F-D03](./practice-feedback.md) | 练习、作答回执与反馈 | `PARTIAL` | `practice-journey` `PARTIAL`（题包未生成态与失败文案、手动出题/提示/回执/笔记出处 `VERIFIED`；题包内容需模型 `NOT RUN`） |
| [F-D04](./mastery-evidence.md) | 掌握评估：能力目标 → 仪器 → 证据账本 | `IMPLEMENTED` | `free-journey` `VERIFIED` |
| [F-D05](./notes-review.md) | 坑点笔记与今日复习 | 笔记 `IMPLEMENTED`；复习 `IMPLEMENTED` | 笔记 `VERIFIED`；今日到期复查/排期与工作区复习会话（开始/作答/回读/结束）`review-journey` `VERIFIED`（跨日释放 `NOT RUN`） |
| [F-D06](./resume-restart.md) | 断点恢复：重启后从两个入口续学；到期队列与到期卡跨重启继续 | `IMPLEMENTED` | `material-journey` / `free-journey` `VERIFIED`；`restart-continue-journey` `PARTIAL`（A1/A3/A4 与 B 全部 `VERIFIED`，A2「应用自己的关闭控件」`BLOCKED`：产品无应用内退出控件、标题栏点不到、ACL 拒 `window.close()`） |
| [F-D07](./desktop-shell.md) | 桌面壳自身：窗口状态、诊断日志、设置页服务状态 | `IMPLEMENTED` | `shell-journey` `VERIFIED`（系统托盘不适用）；Windows 表面 `windows-surface` `VERIFIED` |

## 已知边界（不写进通过结论）

- **Windows 档走 cua 通道**：`msedgedriver` 依赖的 WebView2 调试端口实测打不开（已排除）；cua 经 UIA
  已实测跑通 `windows-surface`，但只证桌面表面，不证学习旅程。限制见 [`desktop-shell.md`](./desktop-shell.md) 的 Windows 一节。
- **正式发布包未验证**：安装器、便携 `.portable-python`、签名不在本 Skill 范围内。
- **真实模型质量**：需要授权与凭据；不给 `VERIFIED`，只给样本与人工评分。
- **录像**：未装 `ffmpeg` 时只保留帧序列，不汇编 mp4。
- **PDF/DOCX/PPTX 导入**：本轮只验证 Markdown。

## 证据命名

每次运行用 `run` 打印的 `.logs/verify-desktop/<run-id>/evidence/`。引用具体子路径（`03-units-organized.png`、
`counts-after-import.json`、`db-note-revisions.json`），不只写「截图已保存」。清理不删除证据。
