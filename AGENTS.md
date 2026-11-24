# AGENTS.md

## Product

知返 is a local-first learning Agent workspace: 组织 → 理解 → 训练 → 复习. Agent 与直接操作工作台共享内容；无 Key 保留本地基础能力。产品目标不等于当前实现，先读 `docs/README.md`。
Do not expand into generic RAG chat, cloud collaboration, or an agent platform without an explicit product decision.

本文件只做**入口与索引**：规则各自有唯一来源，不要在这里找细节。

## Canonical sources

本表是 [docs/README.md](docs/README.md) 文档地图中**与写代码相关**的子集，只给链接、不复述规则；
新增主题只加到地图，不在这里扩表。两处内容不一致时以地图为准。

| Need | Source |
| --- | --- |
| 模块所有权、依赖方向、复用规则、状态/事务语义（改代码前必读） | `docs/ARCHITECTURE_CONTRACT.md` |
| 机检架构规则 G1/G2/G3/G6/G8/G9/G10、基线格式、检测能力边界 | `docs/ARCHITECTURE_GATE.md` |
| 改动面 → 必需验证 | `docs/TEST_GATE.md` |
| 何时审查、阻断标准、证据要求 | `docs/REVIEW_POLICY.md` |
| 分支、PR、合并、破坏性操作 | `docs/GIT_WORKFLOW.md` |
| Product identity | `docs/PRODUCT_CHARTER.md` |
| Learning semantics (Evidence / Interpretation / Verification / Policy) | `docs/LEARNING_MODEL_V1.md` |
| Requirements and flows | `docs/PRD.md` |
| Implemented scope and known gaps | `docs/CURRENT_PRODUCT_SCOPE.md` |
| 前端行为与目标交互 | `docs/PRD.md`（行为/验收）、`docs/UX_BASELINE.md`（交互原则）、`docs/CURRENT_PRODUCT_SCOPE.md`（已实现事实）。`docs/FRONTEND_SPEC.md`、`docs/DESIGN.md` 是 `SUPERSEDED` 的 v0.1-alpha 规格，**不再必读**，只能按历史证据引用 |
| Decisions | `docs/DECISIONS.md` |
| Current phase and authorization | `docs/ACTIVE_DEVELOPMENT_ROADMAP.md` |
| 文档职责、状态与已知冲突 | `docs/README.md`（地图；§7 列未裁决冲突） |
| 当前切片、任务授权与旧 R1 证据边界 | `docs/ACTIVE_DEVELOPMENT_ROADMAP.md`；R1_BACKLOG/旧执行宪章只作历史，不覆盖当前 Git/测试/审查合同 |

## Layout

`backend/app/{api,services,storage,models}` · `backend/tests/`（含 `test_architecture_gate_*.py` 与 `architecture_baseline.json`）·
`frontend/src/{lib,pages,components}` · `frontend/src-tauri/` · `scripts/` · `docs/` · `data/`、`design/`（本地资产）。

## Workflows

| 做什么 | 读哪个文件 |
| --- | --- |
| 新增或修改业务功能 | `.claude/skills/zhifan-feature-development/SKILL.md` |
| 提交/交付前的自检与经验性验证 | `.claude/skills/zhifan-change-verification/SKILL.md` |
| 高风险改动的独立审查（按需，不是默认） | `.claude/skills/independent-review/SKILL.md` |

这些 Skill 是**仓库内的普通 Markdown**，正文只在 `.claude/skills/` 一处维护。
Pi 会自动发现 `.agents/skills/`（那里只有 name/description 加一句指向正文的指针）；
Claude Code / Codex 直接读上面 `.claude/skills/` 的路径。不要等它被「适配」成别的格式。

## Invariants

只列最容易违反的七条；说明与债务清单见合同对应章节。

1. 一个实体只有一个决定状态转换的地方。`weakness_items`/`review_tasks`/`documents` 的写入必须并入既有入口，并在同一事务内先校验当前状态（判定标准见 §4.6.1）。
2. API 层只做「校验入参 → 调用 Application 层 → 映射错误码」，不直连 `app.storage`、不写 SQL 文本、不自持事务（§3）；存量例外见 §4.1、未清偿债务见 §4.2。
3. 页面与组件不直接 `fetch`/`invoke`；数据只经 `src/lib/api.ts` 与 `src/lib/desktop-api.ts`（§2.2）。
4. 迁移、回填与修复只发生在启动期，读取路径不得写库（§6）。
5. 跨资源（SQLite + 文件）写入必须「先 staging → 原子命名 → 再提交数据库，失败时清理已命名产物」（§6）。
6. 同一业务规则不得复制：ReviewTask 状态决策、资料身份判定、队列文案各只有一个所有者（§5）。
7. 门禁基线只许收缩；新增豁免属于架构变更，需评审说明理由（`docs/ARCHITECTURE_GATE.md`）。

## Validate

按 `docs/TEST_GATE.md` 选行——**命令只写在那里**，这里不复制（避免两份漂移）。

只用 `backend/.venv`（版本见 `backend/.python-version`）；不装、不升级依赖，环境不可用就报 `BLOCKED`。
固定验收端口 8010/5173/3199 一次只跑一个；不要占用 18xxx 手动验收环境。
只报告本轮真实执行过的命令与结果（`docs/TEST_GATE.md` §Validation evidence）。

## Git and data safety

- 任务分支 + 独立 worktree；不在 `main` 上改。
- 不 push、不 merge、不发布、不改写历史，除非用户对本任务明确授权。
- 不读、不打印、不提交凭据、token、`.env`、认证或备份文件。
- 日志与临时输出写 worktree 内的 `.logs/`（git-ignored）；不写 `/tmp`，不提交生成物。
- 不覆盖他人改动；破坏性操作与清理流程见 `docs/GIT_WORKFLOW.md`。

## Review

实现与测试由主代理自己做，审查按风险决定：低与中风险默认不派，高风险派一次风险聚焦的只读审查
（优先 `architecture-auditor`），看的是**真实 diff**。

**治理元变更**——改变放行条件、风险分类、检查覆盖、豁免机制或权限边界的改动——一律按高风险处理，
不受「纯文档」豁免。

> **待裁决（2026-11-22 文档治理标注）**：本节与 `docs/REVIEW_POLICY.md` §2（V2 写明「默认不派独立
> 子代理审查…风险分类或治理元变更本身不触发派审」）互相否定。两份规则都没有被正式废止：
> **裁决前按更严的一方（即本节）执行，并把冲突记入交付说明**，不要据任何一方删掉另一方的约束。
> 原引用 `docs/REVIEW_POLICY.md` 的旧章节号 `§6` / `§6.1` 在该文件中已不存在，已改为下方正确入口。
> 开放 PR #137 提议以后者为准并重写本节，尚未合并。

报告是输入不是事实，逐条核验后再改。派工方式（`hc run --bg` / `herdr agent start`）、只读边界与已知坑见
`.claude/skills/independent-review/SKILL.md`（其中 `§6` / `§6.1` 引用已失效，按本段理解）；
高风险审查的角色边界见 `.claude/agents/architecture-auditor.md`，此处不重复。

## Stop and ask

遇到下列情况先停下，写 ADR 或请示，不要自行决定：

- 需要改变模块所有权、公共接口或事务语义（§7）。
- 产品语义未定：`R1-005`（ReviewTask 双形状）的 `validated` 长期展示方式。`R1-014`（failed 资料是否接管会话）已有产品决定（可在新 tab 查看，原活动不被接管），但实现与验收未核对，不能当已交付；两者当前状态见 `docs/CURRENT_PRODUCT_SCOPE.md` §5 与 `docs/DECISIONS.md`。
- 需要新增/升级依赖、跨仓库改动、发布，或修改正式数据库。
- 环境不可用（缺 `backend/.venv`、`npm ci` 失败）→ 报 `BLOCKED`，不退回系统 Python。
- **已知冲突不自行选边**：AGENTS ↔ REVIEW_POLICY 的审查触发、一级导航形态，见 `docs/README.md` §7；
  需要改变结论时先请用户裁决并同 PR 更新两条规则，不要只改一边。
