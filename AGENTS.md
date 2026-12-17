# AGENTS.md

## Product

知返 is an AI-native, local-first learning Agent workspace: 组织 → 理解 → 训练 → 复习. Agent 与直接操作工作台共享内容；资料、阅读、笔记、历史与复习调度不调用模型，需要模型的能力在无可用模型时明确失败（`docs/PRODUCT_DEFINITION.md` `DEF-07`）。产品目标不等于当前实现，先读 `docs/README.md`。
Do not expand into generic RAG chat, cloud collaboration, or an agent platform without an explicit product decision.

本文件只做入口与索引。规则细节只在 `docs/README.md` 指向的权威文件里。

## Start here

| Need | Source |
| --- | --- |
| 模块所有权、依赖方向、复用规则、状态/事务语义（改代码前必读） | `docs/ARCHITECTURE_CONTRACT.md` |
| 机检架构规则、基线与检测边界 | `docs/ARCHITECTURE_GATE.md` |
| 改动面 → 必需验证 | `docs/TEST_GATE.md` |
| 何时审查、阻断标准、证据要求 | `docs/REVIEW_POLICY.md` |
| Issue/Git/Herdr/PR 事实所有权、派发、分支、worktree、合并与清理 | `docs/GIT_WORKFLOW.md` |
| Product identity | `docs/PRODUCT_CHARTER.md` |
| Learning semantics (Evidence / Interpretation / Verification / Policy) | `docs/LEARNING_MODEL_V1.md` |
| Requirements and flows | `docs/PRD.md` |
| Implemented scope and known gaps | `docs/CURRENT_PRODUCT_SCOPE.md` |
| 前端行为与目标交互 | `docs/PRD.md`、`docs/UX_BASELINE.md`、`docs/CURRENT_PRODUCT_SCOPE.md`。`docs/FRONTEND_SPEC.md`、`docs/DESIGN.md` 已 `SUPERSEDED`，只作历史证据 |
| Decisions | `docs/DECISIONS.md` |
| Current phase and optional next slices | `docs/ACTIVE_DEVELOPMENT_ROADMAP.md` |
| 文档职责、状态与已知冲突 | `docs/README.md` |

## Layout

`backend/app/{api,services,storage,models}` · `backend/tests/`（含 `test_architecture_gate_*.py` 与 `architecture_baseline.json`）·
`frontend/src/{lib,pages,components}` · `desktop/`（MyGo 宿主，Go）· `scripts/` · `docs/` · `data/`、`design/`（本地资产）。

## Workflow

- 新增或修改业务功能：`.claude/skills/zhifan-feature-development/SKILL.md`。
- 提交或交付前：`.claude/skills/zhifan-change-verification/SKILL.md`。验证命令与改动面只在 `docs/TEST_GATE.md`。
- 需要证明桌面（MyGo 宿主）用户路径真的可用：`.claude/skills/verify-zhifan-desktop/SKILL.md`，边界与三档产物在 `docs/DESKTOP_VERIFICATION.md`。
- 派工：`.claude/skills/herdr-task-package/SKILL.md`（角色模板在 `herdr/templates/`，装用 `bash scripts/hc-templates-bootstrap.sh`）。
- 交付三段（收工核对 / 独立审查 / 合并裁决）：`.claude/skills/zhifan-delivery/SKILL.md`。
- 桌面前端 UI/UX 与连续性动效：`.claude/skills/zhifan-desktop-ui-motion/SKILL.md`。
- 学习成效验收：`.claude/skills/zhifan-learning-evaluation/SKILL.md`。
- 授权、派工、Issue/Git/Herdr/PR、风险边界、停止与恢复只在 `docs/GIT_WORKFLOW.md`。
- 审查触发与阻断只在 `docs/REVIEW_POLICY.md`。独立审查默认不派。

Skill 正文只在 `.claude/skills/` 一处维护。Pi 从 `.agents/skills/` 发现指针；Claude Code / Codex 直接读 `.claude/skills/`。

## Invariants

只列最容易违反的七条；定义、例外与债务只在 `docs/ARCHITECTURE_CONTRACT.md` 和 `docs/ARCHITECTURE_GATE.md`。

1. 状态转换规则有唯一所有者。同一实体的多个领域写入口按 `docs/ARCHITECTURE_CONTRACT.md` §4.6.1 判定，不按入口数量判定。
2. API 层只做协议适配、入参校验、Application 调用与错误码映射，边界见 `docs/ARCHITECTURE_CONTRACT.md` §3。
3. 页面与组件经统一 client 访问数据，边界见 `docs/ARCHITECTURE_CONTRACT.md` §2.2。
4. 读取路径不写库，迁移与修复只在启动期，规则见 `docs/ARCHITECTURE_CONTRACT.md` §6。
5. 跨资源写入的顺序与失败清理见 `docs/ARCHITECTURE_CONTRACT.md` §6。
6. 同一业务规则不得复制。ReviewTask 的领域转换、资料身份与队列文案的所有权见 `docs/ARCHITECTURE_CONTRACT.md` §5。
7. 门禁基线只许收缩，定义见 `docs/ARCHITECTURE_GATE.md`。

## 规则 → 执行者

重复犯过的错写在这里，每条都必须有机器执行者。没有执行者的条目不算规则，删掉。

| 规则 | 执行者 |
| --- | --- |
| 面向学习者的下发投影不得用 `**` 展开（#524 `noteTakeaway` 就是展开带下去的） | `backend/tests/test_architecture_gate_learner_projection.py` |
| `backend/app` 新增注释在提交时就拦下，不靠 `verify.sh` 事后回退（#795、#864、#880 共 6 次） | `.githooks/pre-commit`（`scripts/worktree-install.sh` 自动设 `core.hooksPath`）+ `scripts/check_new_python_comments.py --staged` |
| 架构机检必须被 `scripts/verify.sh` 收集，漏收即失败（#540 前 G11/G13 在定向轨道不执行） | `backend/tests/test_architecture_gate_collection.py` |
| 模型调用的预算与超时只能来自 `model_budget.py` 登记表（#527） | `backend/tests/test_model_budget_gate.py` |
| 合并证据必须绑定当前候选 head：审查 `reviewed_sha` == `headRefOid`、结论 PASS、CI 归属该 head 且 success、被审提交仍在候选里（#588） | `scripts/pr-merge-gate.sh` + `backend/tests/test_pr_merge_gate.py` |
| 候选必须包含最新 `origin/main`，且不得含外来合并提交 | `scripts/pr-preflight.sh`（CI 也跑）+ `backend/tests/test_pr_preflight.py` |
| 门禁基线只许收缩 | `architecture_gate_support.assert_no_unexpected` |

仓库外的执行者（不在本仓库树内，无法从仓库确认它跑没跑，所以不列进上表）：

| 规则 | 执行者 | 位置 |
| --- | --- | --- |
| 派工前先同步 `origin/main`，不把脏树判死 | `herdr-delivery.py` 的 `sync_branch()` / `commit_pending()` | `~/dl/dispatch/`（协调者的交付器） |
| 已结束的子 Agent 不得继续占并发槽 | `zf-cli reap-slot`，`zf-dispatch` 满槽时自动调用 | `~/.pi/agent/lib/` + `~/.local/bin/zf-dispatch` |

## Stop and ask


授权、风险边界、停止条件与恢复流程只按 `docs/GIT_WORKFLOW.md`。
