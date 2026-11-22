# 知返 Desktop V1 实施基线（W0）

> **状态：`ARCHIVED`（2026-11-22）。** W0 波次的实施基线快照，仅作历史证据；
> 当前架构所有权以 [ARCHITECTURE_CONTRACT](../ARCHITECTURE_CONTRACT.md) 为准，IPC 以
> [DESKTOP_IPC_PROTOCOL](../DESKTOP_IPC_PROTOCOL.md) 为准。

日期：2026-11-05 · 依据：`ZHIFAN_DESKTOP_IMPLEMENTATION_PLAN_2026-11-05.md`（下称"计划书"）
本文件记录 A 波次事实基线、工作区布局与隔离规则。产品与架构决策仍以 canonical 文档为准，本文件不另立规则。

## 1. 仓库与提交

| 项 | 值 |
| --- | --- |
| 计划书审查基线 | `e6f4f1993e32a276ca7f1d90ed5d72be32b9da06`（GitHub `origin/main`） |
| 实际实施起点 | `0e24bb01d10f9db7f4e0b8205212460a49b16b1c`（`main`，领先 origin 11 个未推送提交） |
| 集成分支 | `chore/desktop-v1-integration`（自 `0e24bb0`） |
| 主机 | omarchy，`ssh redpoq@192.168.1.232` |

计划书基于 `e6f4f19` 的静态审查；实际起点比它多 11 个提交（launcher 移除、启动门、文案真实性修正）。见 §4。

## 2. 主机与工具链

| 工具 | 事实 |
| --- | --- |
| Python | `backend/.venv/bin/python`，3.12.14（与 `backend/.python-version` 一致；唯一可用 venv，位于主检出） |
| Node | 系统默认 `v26.8.1`；前端测试必须用 `PATH=$HOME/.local/share/mise/installs/node/24.21.0/bin:$PATH` |
| Rust | `cargo 1.98.1` |
| Herdr | `herdr 0.9.1`，会话 `pi-main` |

## 3. 工作区与 Agent

| Work | 分支 | worktree | Herdr 位置 | Agent |
| --- | --- | --- | --- | --- |
| W0 总协调 | `chore/desktop-v1-integration` | `/home/redpoq/Projects/zhifan-desktop-w0-20261105` | `wB` | 主代理（不占用 Herdr agent） |
| W1 数据/活动/迁移 | `feat/desktop-w1-data-20261105` | `/home/redpoq/Projects/zhifan-desktop-w1-20261105` | `w8` | `w1-data`（pi） |
| W2 Agent/DSH | `feat/desktop-w2-agent-20261105` | `/home/redpoq/Projects/zhifan-desktop-w2-20261105` | `w9` | `w2-agent`（pi） |
| W3 工作区/OpenUI | `feat/desktop-w3-workspace-20261105` | `/home/redpoq/Projects/zhifan-desktop-w3-20261105` | `wA` | `w3-workspace`（pi） |

同时最多 3 个实现 Work。W7 由 W0 单独派出的只读审查代理承担，不复用实现者会话。

## 4. 相对计划书的复用矩阵更新

已在起点提交中完成，不应重做：

- **Launcher 移除**（`d09ea34`、`da18c8f`、`87cd9c1`)：独立 `LauncherPanel` 删除，改为 `AppStartupGate` + `desktop-startup.ts`。
  W0-07 剩余工作只是核验启动状态机是否保留重试/诊断语义，并把服务状态、重启、日志入口放在设置里。
- **设置迁移**（`22bd3ef`)：`LocalServiceDiagnostics` 已进入设置页。
- **文案真实性**（`12fdbfa`、`159117b`、`6704b43`)：已修正学习工作台与"解释"提交标注。
- **启动门测试**（`2886d0e`)：集成测试提供 ready 后端。

其余矩阵（笔记、目标、Agent/OpenUI、复习、工作区）与计划书 §1.3 一致。

## 5. 隔离规则

1. 每个 worktree 的 `data/` 相互独立：`get_default_data_dir()` 由源码根推导（`backend/app/storage/database.py:11`），
   worktree 天然拥有自己的数据目录。
2. 禁止读写主检出 `/home/redpoq/Projects/zhifan-learning/data/`。
3. 固定端口 8010 / 5173 / 3199 一次只允许一个实例；开发与验收串行。
4. 共享持久化或跨域改动：按 `docs/TEST_GATE.md` 选择行，后端用主检出 venv（cwd 在各自 `backend/`）。
5. 不安装、不升级任何依赖；需要时提交精确版本清单由 W0 一次性请示。
6. 不 push GitHub、不合并 `main`、不改正式数据库、不删他人 worktree。

## 6. 当前波次

A 波次：W0 主导基线与契约；W1/W2/W3 只读调查各自领域，产出 `.logs/wave-a-report.md`，不改代码。
退出条件：基线 SHA、dirty 状态、复用矩阵、共享契约、精确目录 owner、依赖清单齐全。
