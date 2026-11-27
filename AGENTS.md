# AGENTS.md

## Product

知返 is a local-first learning Agent workspace: 组织 → 理解 → 训练 → 复习. Agent 与直接操作工作台共享内容；无 Key 保留本地基础能力。产品目标不等于当前实现，先读 `docs/README.md`。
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
| Current phase and authorization | `docs/ACTIVE_DEVELOPMENT_ROADMAP.md` |
| 文档职责、状态与已知冲突 | `docs/README.md` |

## Layout

`backend/app/{api,services,storage,models}` · `backend/tests/`（含 `test_architecture_gate_*.py` 与 `architecture_baseline.json`）·
`frontend/src/{lib,pages,components}` · `frontend/src-tauri/` · `scripts/` · `docs/` · `data/`、`design/`（本地资产）。

## Workflow

- 新增或修改业务功能：`.claude/skills/zhifan-feature-development/SKILL.md`。
- 提交或交付前：`.claude/skills/zhifan-change-verification/SKILL.md`。
- 任务状态与派发按 `docs/GIT_WORKFLOW.md`。不要另建 handoff、TASK_LEDGER 或重复任务状态副本。
- Issue 领取、Owner、交接、blocked 恢复与关闭由 Root 按 `docs/GIT_WORKFLOW.md` 执行；Ready 不等于授权。
- 权限、凭据、付费模型、用户数据、破坏性操作与停止阈值按 `docs/GIT_WORKFLOW.md`；行为规则不是安全保障。
- 验证命令只在 `docs/TEST_GATE.md`。环境缺失报 `BLOCKED`，不安装或升级依赖。
- 独立审查按 `docs/REVIEW_POLICY.md` §2，默认不派。用户明确要求或主代理显式启动 `.claude/skills/independent-review/SKILL.md` 时才派。

Skill 正文只在 `.claude/skills/` 一处维护。Pi 从 `.agents/skills/` 发现指针；Claude Code / Codex 直接读 `.claude/skills/`。

## Enforcement map

| Rule | What enforces it |
| --- | --- |
| Issue Owner, claim, handoff and close | `docs/GIT_WORKFLOW.md` plus GitHub assignee and labels; behavioral, not a task-level permission gate |
| Same-tree evidence reuse | Root diff/provenance check, PR/CI, and Herdr check fingerprint |
| Independent review and architecture audit read-only | Pi `--tools read,grep,find,ls --no-extensions --no-mcp` |
| Child-agent depth and stop | pstack depth limit, `list_agents`, and `stop_agent` |
| Herdr task-board writes | Coordinator terminal and session ownership check |
| CI token | Workflow `permissions: contents: read` |
| Credentials, paid budgets, user data and destructive operations | Explicit human approval and behavioral rules; no current task-level tool gate |

Details and approved stop thresholds are only in `docs/GIT_WORKFLOW.md`.

## Invariants

只列最容易违反的七条；说明与债务清单见合同对应章节。

1. 一个实体只有一个决定状态转换的地方。`weakness_items`/`review_tasks`/`documents` 的写入必须并入既有入口，并在同一事务内先校验当前状态（判定标准见 §4.6.1）。
2. API 层只做「校验入参 → 调用 Application 层 → 映射错误码」，不直连 `app.storage`、不写 SQL 文本、不自持事务（§3）；存量例外见 §4.1、未清偿债务见 §4.2。
3. 页面与组件不直接 `fetch`/`invoke`；数据只经 `src/lib/api.ts` 与 `src/lib/desktop-api.ts`（§2.2）。
4. 迁移、回填与修复只发生在启动期，读取路径不得写库（§6）。
5. 跨资源（SQLite + 文件）写入必须「先 staging → 原子命名 → 再提交数据库，失败时清理已命名产物」（§6）。
6. 同一业务规则不得复制：ReviewTask 状态决策、资料身份判定、队列文案各只有一个所有者（§5）。
7. 门禁基线只许收缩；新增豁免属于架构变更，需评审说明理由（`docs/ARCHITECTURE_GATE.md`）。

## Safety

- 任务分支 + 独立 worktree；不在 `main` 上改。
- 不 push、不 merge、不发布、不改写历史，除非用户对本任务明确授权。
- 不读、不打印、不提交凭据、token、`.env`、认证或备份文件。
- 日志与临时输出写 worktree 内的 `.logs/`（git-ignored）；不写 `/tmp`，不提交生成物。
- 不覆盖他人改动；破坏性操作与清理流程见 `docs/GIT_WORKFLOW.md`。

## Stop and ask

遇到下列情况先停下，写 ADR 或请示，不要自行决定：

- 需要改变模块所有权、公共接口或事务语义（§7）。
- 产品语义未定：`R1-005`（ReviewTask 双形状）的 `validated` 长期展示方式。`R1-014`（failed 资料是否接管会话）已有产品决定（可在新 tab 查看，原活动不被接管），但实现与验收未核对，不能当已交付；两者当前状态见 `docs/CURRENT_PRODUCT_SCOPE.md` §5 与 `docs/DECISIONS.md`。
- 需要新增/升级依赖、跨仓库改动、发布，或修改正式数据库。
- 环境不可用（缺 `backend/.venv`、`npm ci` 失败）→ 报 `BLOCKED`，不退回系统 Python。
