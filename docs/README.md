# 文档地图

更新：2026-11-27（治理去重）；2026-11-28 补 §7.2 一行（`/` 入口形态差异，issue #161）；2026-11-30 补 §5 ADR 与 §7.1 裁决行（#277）；
2026-12-02 补 §2 桌面真实应用验证一行（`DESKTOP_VERIFICATION.md`）；2026-12-08 补 §2、§7 教学行为裁决及待定实现边界；2026-12-15 补双视角教练 ADR 索引与 §7.1 裁决行；2026-12-17 补 A11 12 题实测与 B04 路线 ADR 索引及 §7.1 裁决行；2026-12-18 补 §6 的 `scripts/check_doc_drift.py` 与 §8 功能清单/更新记录的唯一写法；2026-12-19 补 §5 教学原则与学习困难研究配套一行（#989）与教练 Harness 指令边界审计设计稿（#147）；2026-12-20 补 §2 学习效果评测协议（L1–L4，issue #1023，L3/L4 `NOT RUN`）与真人学习效果试点执行入口（#1032，`NOT RUN`/未授权）。2026-12-20 补旧教学决策链收缩证据（#1033，离线 L1/L2，L3/L4 `NOT RUN`）。 本文件只回答「想知道 X 该读哪里」，
每类信息只有一个权威来源；其它文件只许链接，不再复述同一事实。实现事实以源码与
[CURRENT_PRODUCT_SCOPE](CURRENT_PRODUCT_SCOPE.md) 为准；任务状态以 Git、GitHub 与 Herdr 为准。

## 1. 文档状态

每份规范类文档头部必须带一个状态值。**文档状态与功能交付状态是两件事**，不要混用：

| 文档状态 | 含义 |
| --- | --- |
| `ACTIVE` | 当前生效；与本文件表内其它文件冲突时以表内权威为准 |
| `DRAFT` | 提案/讨论中，**不得作为验收或实现依据** |
| `SUPERSEDED` | 曾被当规范使用，已被某条 [DECISIONS](DECISIONS.md) 取代；保留可追溯 |
| `ARCHIVED` | 只作历史证据，不再维护 |

功能交付状态（只允许写在 [CURRENT_PRODUCT_SCOPE](CURRENT_PRODUCT_SCOPE.md) 及其引用的证据里）：
`NOT IMPLEMENTED` → `IMPLEMENTED`（源码存在）→ `INTEGRATED`（正式调用链静态接通）→ `VERIFIED`
（绑定 SHA + 平台 + 场景的真实运行记录）；未执行的写 `NOT RUN`，被阻塞的写 `BLOCKED`。

## 2. 按「我想知道什么」查

| 想知道 | 唯一权威 | 状态 |
| --- | --- | --- |
| 这个项目是什么、从哪开始 | [README.md](../README.md) | ACTIVE |
| Coding Agent 开工规则 | [AGENTS.md](../AGENTS.md) | ACTIVE |
| **产品定义（是什么 / 给谁 / 边界 / 怎么算成）** | **[PRODUCT_DEFINITION.md](PRODUCT_DEFINITION.md)** —— 唯一来源，其它文档只许链接 | ACTIVE |
| 产品使命与长期原则 | [PRODUCT_CHARTER.md](PRODUCT_CHARTER.md) | ACTIVE |
| 目标行为、范围、验收场景（含 §3.5 双视角教练、主动自适应教学） | [PRD.md](PRD.md) | ACTIVE |
| Evidence / Interpretation / Verification / Policy 语义 | [LEARNING_MODEL_V1.md](LEARNING_MODEL_V1.md) | ACTIVE |
| 学习效果评测协议（L1–L4 证据等级、终点、分母与缺失口径） | [LEARNING_EVALUATION_PROTOCOL.md](LEARNING_EVALUATION_PROTOCOL.md) | ACTIVE |
| 真人学习效果试点运行细则、冻结产物与执行入口（#1032，`NOT RUN`/未授权） | [experiments/learning-pilot/protocol.md](../experiments/learning-pilot/protocol.md)（由 `scripts/learning_pilot.py` 生成） | ACTIVE |
| 可视化能力分级 L1/L2 调查、降级策略与原型比较（#1065–#1068，L3/L4 `NOT RUN`） | [experiments/visualization-capability/REPORT.md](../experiments/visualization-capability/REPORT.md) | ACTIVE |
| 单回路 DC 电路静态离线原型（#1089，L1/L2 确定性夹具，L3/L4 `NOT RUN`） | [experiments/circuit-static/REPORT.md](../experiments/circuit-static/REPORT.md) | ACTIVE |
| 多支路 DC 电路与节点电势静态离线原型（#1090，L1/L2 确定性夹具，L3/L4 `NOT RUN`） | [experiments/circuit-multibranch/REPORT.md](../experiments/circuit-multibranch/REPORT.md) | ACTIVE |
| 电路边界状态与安全降级静态离线原型（#1091，L1/L2 确定性夹具，L3/L4 `NOT RUN`） | [experiments/circuit-boundary/REPORT.md](../experiments/circuit-boundary/REPORT.md) | ACTIVE |
| Learning UI 桌面真实路径验收（IU-07b #1179，Linux WebKitGTK 真跑：第 6 条仅通用 Activity/Observation `RUN`，其余 `NOT RUN`；Windows WebView2 矩阵 `NOT RUN — 需 Windows 宿主`） | [experiments/learning-ui-desktop/REPORT.md](../experiments/learning-ui-desktop/REPORT.md) | ACTIVE |
| Adaptive Harness 事实分层与执行权限边界（#1024） | [ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT.md](architecture/ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT.md) | ACTIVE |
| Legacy / Adaptive 离线输入差异检查（#1025，L1/L2 合成输入，L3/L4 `NOT RUN`） | [backend/evals/README.md](../backend/evals/README.md)（`harness_input_diff.py`） | ACTIVE |
| Adaptive 教学回合入口、Legacy 回退与可审计轨迹（#1027） | [ADAPTIVE_TEACHING_TURN.md](architecture/ADAPTIVE_TEACHING_TURN.md) | ACTIVE |
| 目标交互原则（已批准的 UX 基线） | [UX_BASELINE.md](UX_BASELINE.md) | ACTIVE |
| 桌面端视觉、排版、色彩与控件设计规范（学习者极简版） | [UI_DESIGN_SPEC.md](UI_DESIGN_SPEC.md) | ACTIVE |
| 详细交互规范 | `docs/ux/` 中的 `DRAFT` 提案（目录见 §5）；当前以 UX_BASELINE 为准 | 提案为 `DRAFT` |
| 主线实际有什么、哪些没验收 | [CURRENT_PRODUCT_SCOPE.md](CURRENT_PRODUCT_SCOPE.md) | ACTIVE |
| 模块所有权、依赖方向、事务语义 | [ARCHITECTURE_CONTRACT.md](ARCHITECTURE_CONTRACT.md) | ACTIVE |
| 架构机检规则、基线、检测边界 | [ARCHITECTURE_GATE.md](ARCHITECTURE_GATE.md) | ACTIVE |
| 真实应用行为验证（浏览器 / HTTP 传输） | [`.claude/skills/verify/SKILL.md`](../.claude/skills/verify/SKILL.md) 与 [功能地图](../.claude/skills/verify/features/README.md) | ACTIVE |
| 桌面真实应用验证（MyGo 宿主 / IPC 传输） | [DESKTOP_VERIFICATION.md](DESKTOP_VERIFICATION.md) 与 [`.claude/skills/verify-zhifan-desktop/SKILL.md`](../.claude/skills/verify-zhifan-desktop/SKILL.md) | ACTIVE |
| 改动面 → 必需验证 | [TEST_GATE.md](TEST_GATE.md) | ACTIVE |
| **一项学习功能是否业务闭环（七层证据、逐路径六项记录、结果分离报告）** | [BUSINESS_CLOSURE_EVIDENCE.md](BUSINESS_CLOSURE_EVIDENCE.md) | ACTIVE |
| 审查触发与阻断 | [REVIEW_POLICY.md](REVIEW_POLICY.md) | ACTIVE |
| 分支、worktree、PR、破坏性操作 | [GIT_WORKFLOW.md](GIT_WORKFLOW.md) | ACTIVE |
| 改代码到进 main 的必做步骤（索引） | [CHANGE_TO_MAIN.md](CHANGE_TO_MAIN.md) | ACTIVE |
| 当前阶段与可选任务顺序 | [ACTIVE_DEVELOPMENT_ROADMAP.md](ACTIVE_DEVELOPMENT_ROADMAP.md) | ACTIVE |
| 历史决策与取舍 | [DECISIONS.md](DECISIONS.md) 与 [decisions/](decisions/)（ADR 详版） | ACTIVE（追加式） |
| HTTP / Desktop IPC 形状 | [API_CONTRACT.md](API_CONTRACT.md)（部分历史）/ [DESKTOP_IPC_PROTOCOL.md](DESKTOP_IPC_PROTOCOL.md)（FROZEN）；接口清单核对源码 | 混合 |
| 学习单元 release 批量读取与错误码 | [RELEASE_API_CONTRACT.md](RELEASE_API_CONTRACT.md) | ACTIVE |
| 跨线程记忆的选择策略、作用域规则与 DSH 压缩边界（#148 设计交付物） | [architecture/LONGTERM_MEMORY_CONTRACT.md](architecture/LONGTERM_MEMORY_CONTRACT.md) | `DRAFT`（未裁决，不得当验收依据） |
| 桌面诊断日志 | [DIAGNOSTIC_LOGS.md](DIAGNOSTIC_LOGS.md) | ACTIVE |
| 生成式 HTML 预览边界 | [EXPLAINER_HTML_EXPORT.md](EXPLAINER_HTML_EXPORT.md) | ACTIVE |
| 第三方依赖与离线资产（KaTeX 版本与许可） | [THIRD_PARTY_DEPENDENCIES.md](THIRD_PARTY_DEPENDENCIES.md) | ACTIVE |
| 模型显性可视化计划与静态 SVG 图解合同 | [EXPLAINER_SVG_VISUALIZATION.md](EXPLAINER_SVG_VISUALIZATION.md) | ACTIVE |
| 开发环境与解释器 | [DEVELOPMENT_ENVIRONMENT.md](DEVELOPMENT_ENVIRONMENT.md) + [TEST_GATE](TEST_GATE.md) | ACTIVE |
| 开发成本与 Agent 用量观测 | [DEVELOPMENT_METRICS.md](DEVELOPMENT_METRICS.md) | ACTIVE |
| CI 自托管 Runner 的设计、安装、运维与回滚 | [CI_SELF_HOSTED_RUNNERS.md](CI_SELF_HOSTED_RUNNERS.md) | ACTIVE（本机 WSL runner 池） |
| 审计报告与工程经验 | [reports/README.md](reports/README.md) | 索引 |
| 开源落地（仓库定位、许可证 FSL-1.1-ALv2、门面文案与发布漏斗；DRAFT） | [OPEN_SOURCE_PLAN.md](OPEN_SOURCE_PLAN.md) | DRAFT |
| 历史产品研究与归档 | [product/README.md](product/README.md)、[archive/](archive/PRD_V0_1_ALPHA.md) | SUPERSEDED / ARCHIVED |
| Issue 与 PR 的实时状态 | GitHub 原始记录 | 外部 |

`AGENTS.md` 另有一份「与写代码相关」的快捷表：它只是本节的子集（只给链接），新增主题只往本节加。

## 3. 怎么判断一份文档还能不能当依据

1. **看头部状态**。没有状态头的规范类文档视为待补，不要默认为 `ACTIVE`。
2. **看引用方向**。被本文件 §2 指向的是权威；只能从其它文档链接进来、且头部写「历史/快照/提案」的，不是权威。
3. **看是否被取代**。`SUPERSEDED` 与 `ARCHIVED` 只能按原提交和日期解释，不能当作当前行为。
4. **代码优先于叙述**。文档与源码冲突时，源码是行为证据、文档是规则表达；冲突要**明确写出性质**
   （谁错、错在哪、影响什么），不得擅自改代码迎合文档，也不得自行宣布文档失效。

## 4. 已退出当前执行入口（保留追溯）

| 材料 | 处理方式 |
| --- | --- |
| [DEV_PLAN.md](DEV_PLAN.md)、[FRONTEND_SPEC.md](FRONTEND_SPEC.md)、[DESIGN.md](DESIGN.md)、[REVIEW_GUIDE.md](REVIEW_GUIDE.md) | `SUPERSEDED`：v0.1-alpha 前端/开发规格。**不再是改前端必读**；新产品按 PRD/UX，存量行为按源码与架构合同 |
| [HANDOFF.md](HANDOFF.md) | `ARCHIVED`：2026-11-22 历史接手快照，不再作为当前开工入口 |
| [PRODUCT_EVOLUTION_PLAN.md](PRODUCT_EVOLUTION_PLAN.md) | `SUPERSEDED`：旧 alpha A/B/C 任务快照，问题与证据可复用，排序不可恢复执行 |
| [architecture/R1_EXECUTION_CHARTER.md](architecture/R1_EXECUTION_CHARTER.md)、[R1_BACKLOG.yaml](architecture/R1_BACKLOG.yaml)、[R1_QUALITY_METRICS.md](architecture/R1_QUALITY_METRICS.md) | `ARCHIVED`：R1 批次执行历史与测量快照。BACKLOG 里的 `BLOCKED` 是**当时的任务状态**，不再等于当前产品语义未定 |
| [AI_WORKLOG.md](AI_WORKLOG.md)、[CHANGELOG_DEV.md](CHANGELOG_DEV.md) | `ARCHIVED`（2026-11-22 冻结）：双份变更日志，**不再要求每次改动追加**；变更历史以 Git/PR 为准 |
| [product/](product/README.md)、[archive/](archive/PRD_V0_1_ALPHA.md) | `SUPERSEDED` / `ARCHIVED`：产品定位过程材料与旧版 PRD |
| [ux/](ux/README.md) | 设计输入与历史静态证据（2026-11-12 分支快照），不覆盖产品、语义与架构合同 |
| [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md) | `ARCHIVED`：v0.1-alpha 的限制。当前范围见 [CURRENT_PRODUCT_SCOPE.md](CURRENT_PRODUCT_SCOPE.md)。 |

## 5. 专项契约与子目录

- 来源绑定复述、冻结参考与自评的接口和不变量见 [NO_KEY_RECALL_CONTRACT.md](NO_KEY_RECALL_CONTRACT.md)。产品范围见 `DEF-07`。
- 单次作答解释与密封目标版本上的证据聚合分别见 [EVIDENCE_INTERPRETATION_CONTRACT.md](EVIDENCE_INTERPRETATION_CONTRACT.md) 和 [EVIDENCE_AGGREGATION_CONTRACT.md](EVIDENCE_AGGREGATION_CONTRACT.md)。

**`docs/architecture/`**（设计/契约/历史；当前所有权仍看 ARCHITECTURE_CONTRACT）

| 文件 | 状态 | 用途 |
| --- | --- | --- |
| [DESKTOP_V1_CONTRACTS.md](architecture/DESKTOP_V1_CONTRACTS.md) | `SUPERSEDED` | 2026-11-05 W0 跨 Work 接口冻结件；锚点已失效 |
| [DESKTOP_V1_BASELINE.md](architecture/DESKTOP_V1_BASELINE.md) | `ARCHIVED` | W0 实施基线快照 |
| [STUDY_THREAD_V1_HANDOFF.md](architecture/STUDY_THREAD_V1_HANDOFF.md) / [STUDY_THREAD_AGENT_READ_CONTRACT.md](architecture/STUDY_THREAD_AGENT_READ_CONTRACT.md) | `ACTIVE`（联调约定） | 学习线程的数据所有权与 Agent 只读接口 |
| [LEARNING_AGENT_CONTRACT.md](architecture/LEARNING_AGENT_CONTRACT.md) | `DRAFT` | 实体/owner/事务的提案（导航与阶段次序属历史） |
| [LONGTERM_MEMORY_CONTRACT.md](architecture/LONGTERM_MEMORY_CONTRACT.md) | `DRAFT` | 三层记忆归属、召回键与拒绝规则、作用域复用点、与 DSH compaction 的优先级与非目标（#148） |
| [LEARNING_METRICS.md](architecture/LEARNING_METRICS.md) | `DRAFT` | 学习效果指标与开放测试方案（研究提案） |
| [TEACHING_MODULE_CONTRACT.md](architecture/TEACHING_MODULE_CONTRACT.md) / [LEARNING_VISUAL_EXPLAINER_HANDOFF.md](architecture/LEARNING_VISUAL_EXPLAINER_HANDOFF.md) | `DRAFT` / `ARCHIVED` | 教学模块切片契约 / 图解交接快照 |
| [LEARNING_PRINCIPLES_AND_DIFFICULTIES.md](architecture/LEARNING_PRINCIPLES_AND_DIFFICULTIES.md) | `DRAFT`（研究配套） | 十二项教学原则的学习困难解释、最小观察/帮助/可推翻结果、递归案例与现行规则映射冲突；不更改产品定义（#989） |
| [COACH_HARNESS_INSTRUCTION_BOUNDARY.md](architecture/COACH_HARNESS_INSTRUCTION_BOUNDARY.md) | `DRAFT`（审计/设计稿） | #147 教练 Harness 教学决策、System Prompt 与指令边界审计：四层职责、保留/调整/删除清单、反例证据与待裁决分歧 |
| [ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT.md](architecture/ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT.md) | `ACTIVE` | #1024 Adaptive Harness 事实分层（来源、时间窗、未知状态）与执行权限不扩大合同 |
| [ADAPTIVE_TEACHING_TURN.md](architecture/ADAPTIVE_TEACHING_TURN.md) | `ACTIVE` | #1027 可选 Adaptive 教学回合入口、默认 Legacy 与回退、模型输入/权限/可审计轨迹合同 |
| [CONCEPT_MAP_UI_SPEC.md](architecture/CONCEPT_MAP_UI_SPEC.md) | `ACTIVE` | #1206 学习地图（Concept Map）UI/UX 冻结规格：中文术语、三层视觉编码、1-hop 状态转换、四档视口与焦点规则 |
| [AGENT_RUN_LIFECYCLE.md](architecture/AGENT_RUN_LIFECYCLE.md) | `ACTIVE` | Agent run 状态转移图与终态映射（由属性测试与 `runtime_adapter.py` 常量校验） |
| [GOAL_COMPLETION_CONFIRMATION_PROOF.md](architecture/GOAL_COMPLETION_CONFIRMATION_PROOF.md) | 证据文档 | 目标完成确认迁移的理由与反例 |
| [R1_EXECUTION_CHARTER.md](architecture/R1_EXECUTION_CHARTER.md) / [R1_BACKLOG.yaml](architecture/R1_BACKLOG.yaml) / [R1_QUALITY_METRICS.md](architecture/R1_QUALITY_METRICS.md) | `ARCHIVED` | R1 批次执行历史、任务状态与测量快照 |

**`docs/decisions/`**（ADR 详版）

`ADR-ai-native-single-track`、`ADR-model-is-required`、`ADR-provider-config-source-of-truth`、`ADR-agent-runtime-assembly`、
`ADR-agent-learning-loop-continuity`、`ADR-agent-tool-policy-snapshot`、`ADR-openui-catalog-v2-and-agent-skills`、
`ADR-coach-dual-view-and-adaptive-initiative`、`ADR-a11-12-bench-and-b04-route`、
`R1-005-review-task-shape`（`DRAFT`）、`R1-005-implementation-plan`（阶段 1 已在 main 执行）。
索引与背景见 [DECISIONS.md](DECISIONS.md)。

**其他目录**：`ux/` → [ux/README.md](ux/README.md) · `reports/` → [reports/README.md](reports/README.md) ·
`product/` → [product/README.md](product/README.md) · `archive/` → [archive/PRD_V0_1_ALPHA.md](archive/PRD_V0_1_ALPHA.md) ·
`design-assets/` 是设计稿源文件（含 `code.html`/`screen.png`），只在需要复现设计时读。

## 6. 维护工具

- `python3 scripts/check_docs_links.py`：只读检查六个方向——Markdown 相对链接是否指向存在的文件；
  `ACTIVE` 文档里反引号包裹的仓内路径是否存在；链接与证据引用是否指向 Git 追踪的路径（`.alma/`、
  `.logs/` 里的具体文件在本机存在但干净检出里打不开，目录与 `<run-id>` 模板不算引用）；文档里写出的
  `github.com/egoist/mygo` 版本是否等于 `desktop/go.mod` 的 pin（记历史版本的行末写 `allow-mygo-version`）；
  本文件的裸 `§N` 自引用；跨文件 `<file>.md §N` 是否指向存在的编号标题。它是 `TEST_GATE` 的文档门禁，
  由 `scripts/verify.sh docs` 执行，CI 入口见 [TEST_GATE.md](TEST_GATE.md#ci-contract)。
  历史文档（`docs/reports/`、`docs/ux/`、`archive/`、`product/`、`AI_WORKLOG`、`CHANGELOG_DEV`）里的
  失效源码路径是历史，不要求修。
- `python3 scripts/check_doc_drift.py`：只读检查可枚举事实的代码-文档漂移——前端路由 vs `CURRENT_PRODUCT_SCOPE.md` §3 路由清单、`frontend/src/pages` 是否被路由/壳引用、`backend/app/api/*.py` 带路由模块是否被 `router.py` 收录、当前状态文档引用的 `/api/...` 是否命中后端路由、`UI_DESIGN_SPEC.md` 引用的 token 与 `components/ui` 基础件是否存在。
  输出人读摘要或 `--json` 机器报告；已接受的漂移记在 `scripts/doc_drift_baseline.json`，基线只许收缩（例外不再命中当前漂移时同样失败）。它是 `TEST_GATE` 的文档门禁，由 `scripts/verify.sh docs` 执行。
- `python3 scripts/check_verify_skill.py`：只读检查两份验证地图——`.claude/skills/verify/`（浏览器）与
  `.claude/skills/verify-zhifan-desktop/`（桌面）。每份查三件事：反引号包裹的仓内路径是否存在、
  `scripts/*.mjs`（桌面还有 `scripts/drive/*.mjs`）驱动是否被 `SKILL.md` 引用、`.agents/skills/<name>/SKILL.md`
  这个 Pi 指针是否存在并指向真实存在的 `.claude` 文档；桌面地图另查 `features/*.md` 的状态词是否取自固定词表
  （`IMPLEMENTED` / `VERIFIED` / `PARTIAL` / `NOT RUN` / `BLOCKED`）；浏览器地图另查每张地图的 `entry_linux`
  （可执行命令或 `none` + `entry_linux_reason`）、入口脚本归属与 `verify_case` 锚点是否在同套件驱动里。
  失败信息点名文件、行号与路径或词。
  `--root verify` 只查一份。同为 `verify.sh docs` 的一部分。
- 结构规则与机检门禁仍是 [ARCHITECTURE_GATE](ARCHITECTURE_GATE.md) 与 [TEST_GATE](TEST_GATE.md)，本文件不新增放行标准。

## 7. 冲突裁决记录

### 7.1 已裁决

| 主题 | 裁决结论（按日期） | 依据 |
| --- | --- | --- |
| 独立审查触发条件 | 采纳 [REVIEW_POLICY.md](REVIEW_POLICY.md) §2（默认不派，按需触发），同步更新 [AGENTS.md](../AGENTS.md) §Review | [DECISIONS.md](DECISIONS.md) |
| 一级导航形态 | 2026-12-13 确认桌面四个入口「今天 / 资料 / 练习 / 笔记」，目标、导入和章节树收进「资料」。见 [PRD.md](PRD.md) §5 与 [UX_BASELINE.md](UX_BASELINE.md) | [DECISIONS.md](DECISIONS.md) |
| `/` 入口内容形态 | 2026-12-13 确认默认首页为「今天」，学习工作区保留在 `/threads/:threadId` | [PRD.md](PRD.md) §5、[UX_BASELINE.md](UX_BASELINE.md) |
| 无模型学习的产品地位 | 采纳 `DEF-07` 与 [`ADR-ai-native-single-track`](decisions/ADR-ai-native-single-track.md)：只维护一条 AI 原生学习主线，取消无模型独立学习闭环承诺；确定性能力保留，入口与测试契约收敛在 `#278`（2026-11-30） | [DECISIONS.md](DECISIONS.md) |
| 交互基准（原 issue `#133` 三栏定版） | 2026-11-29 裁决为 `state:归档候选`：旧三栏方案会推翻已合并的 #237，现行交互以 #216 A2 单视图三态为准 | [DECISIONS.md](DECISIONS.md) 2026-11-29 第 9 条 |
| 主动教学与长期适配 | 2026-12-08 裁决；产品定义看 [PRODUCT_DEFINITION](PRODUCT_DEFINITION.md)，行为看 [PRD](PRD.md) §3.5，证据语义看 [LEARNING_MODEL_V1](LEARNING_MODEL_V1.md)；实现边界另见 §7.2 | [DECISIONS.md](DECISIONS.md) |
| 自适应教学技术原则 | 2026-12-08 产品负责人审查通过五轮原则。教学与正式判定以 [学习模型](LEARNING_MODEL_V1.md#13-llm-algorithms-and-agent) 为准；执行以 [架构契约](ARCHITECTURE_CONTRACT.md) 为准。已裁决不等于已实现，差距见 [CURRENT_PRODUCT_SCOPE](CURRENT_PRODUCT_SCOPE.md)；机制与验收未决项见 §7.2。 | [DECISIONS.md](DECISIONS.md) |
| 双视角教练与动态主动性 | 2026-12-15 裁决：全局学习导航与局部任务指导是两大并列核心能力，共享同一教练与学习事实；主动性随长期偏好、情境与实际表现调整，即时指令优先；跨上下文推断保留不确定性。产品定义见 [PRODUCT_DEFINITION](PRODUCT_DEFINITION.md) `DEF-08`，行为见 [PRD.md](PRD.md) §3.5，决策见 [ADR](decisions/ADR-coach-dual-view-and-adaptive-initiative.md) | [DECISIONS.md](DECISIONS.md) |
| A11 12 题实测与 B04 可视化路线 | 2026-12-17 已采纳：B04 先以受限模板扩展为基线推进 2D 正确性、首轮可用与多轮编辑小样；仅当动画/复杂直接操纵成为必须且对比小样证明收益时再单独立项评估 sandbox+离线图形库；不开放任意脚本/CSP；#04 保持 `NOT RUN`；B04/B05 未开始。 | [ADR](decisions/ADR-a11-12-bench-and-b04-route.md) |

### 7.2 未裁决（裁决前不要选边）

| 主题 | 双方 | 临时处置 |
| --- | --- | --- |
| 正式 Policy 的最终去留与 Exam/Mastery 是否参与选择 | [正式 Policy 合同](DETERMINISTIC_POLICY_CONTRACT.md) 保留限定路径 | 暂冻结扩展、不接管日常教学；现行正式选择不受模式影响。 |
| 长期复习的目标身份、评级与开放题自评 | [学习模型](LEARNING_MODEL_V1.md#review-and-retention-boundary) | 保留 FSRS 与现行合同；待真实验证，不预定以整线程或新实体为目标。 |
| 背景复用授权、跨线程原文、压缩与长期整理 | [学习模型：长期适配](LEARNING_MODEL_V1.md#131-longitudinal-teaching-adaptation-product-semantics-2026-12-08) / [长期记忆专项草案](architecture/LONGTERM_MEMORY_CONTRACT.md) | 先用现有恢复与 M1；新增机制、范围及教学收益待验证。 |

本表是职责索引，不新增放行标准。任务授权与风险边界只按 [GIT_WORKFLOW](GIT_WORKFLOW.md)；历史任务授权不能套用到新任务。

## 8. 功能清单与更新记录的唯一写法

- **功能清单**只写在 [CURRENT_PRODUCT_SCOPE.md](CURRENT_PRODUCT_SCOPE.md)：状态词用该文件 §5 定义的 `IMPLEMENTED` / `INTEGRATED` / `VERIFIED` / `NOT RUN` / `BLOCKED`；条目粒度是一个可列举的当前能力/切片一行 = 源码事实 + 入口或限制，不把同一清单复制到其他文档。
- **更新记录**不新增手写 changelog：`AI_WORKLOG.md` / `CHANGELOG_DEV.md` 已 `ARCHIVED`，变更历史以 Git/PR 为准；产品裁决写 [DECISIONS.md](DECISIONS.md) 或 `docs/decisions/`，当前实现事实更新 `CURRENT_PRODUCT_SCOPE.md` 的对应行并在头部记核对日期与静态基线，真实运行证据写验证地图与各自证据目录。
- 可枚举事实（路由、页面、API 模块、文档中的 API 路径、UI token/基础件）由 `scripts/check_doc_drift.py` 在 `scripts/verify.sh docs` 中拦截；已接受漂移记 `scripts/doc_drift_baseline.json`，基线只许收缩。
