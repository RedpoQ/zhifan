# 知返当前产品范围

> 本文记录基线代码、用户入口、验证证据和缺口。产品目标由 [PRD.md](PRD.md) 定义；计划、内部 Service、未提交候选与历史测试不等于当前已验证产品。

## Slice 3D 候选补充（未提交 / 独立 Review 待定）

基线为已核验远端 `main@63bd8280d97955679c7e926a7a46520e09e96401`，其已合并
3A/3B/3C；下方 3C 候选和 Phase 0 审计段落保留为历史事实。
`feat/phase3d-ai-tasks` 新候选提供明确 AI 入口、真实单元原文上下文、严格候选/来源/
Revision 校验、保存生成身份、提交后冻结参考反馈及同一套四档自主核对/只读历史/
原任务复习。新 AI 开放回答系统评价 unknown，无自动能力判断；基础回忆独立可用。

本地四格式 Mock HTTP/Chromium 集成与工程检查的具体执行结果见
[实施报告](reports/PHASE_3D_AI_TASKS_REPORT.md)，边界见
[AI 合同](AI_LEARNING_TASK_CONTRACT.md)。候选不是 main 已提交或发布能力；
真实 Provider、12 题人工质量验收、Windows E2E 均 NOT_RUN，独立 Review PENDING。

## Slice 3C 候选补充（未提交 / 独立 Review 待定）

以下候选建立在已核实的远端 `main@242eb1beb7fe5d488bfc49cba722ccdc6b8009ea`
（Slice 3A/3B 合并基线），分支 `feat/phase3c-no-key-loop`，不是下方旧审计的能力声明。
用户本轮仅授权最小无 Key 主动回忆、自主核对、资料内只读历史及主动再次复习；不授权
Commit、Push、PR、Merge、Slice 3D 或 Phase 4/5 收口。

候选已接入共用 React 路由：阅读器/工作台 → 来源绑定自主复述 → 原始回答或明确 skip
→ 保存后揭示冻结参考 → 四档追加式自评 → 资料历史 → 原 Snapshot 再次复习。
新路径不调用模型或关键词评分，系统结果为 unknown，不制造 WeaknessItem 或能力主张。
PDF/PPTX 仍为 PAGE_SCOPE；旧模板训练/评分保持兼容，不宣称已修复全部旧路径。

具体 API、迁移及限制见 [NO_KEY_RECALL_CONTRACT.md](NO_KEY_RECALL_CONTRACT.md)，
执行检查与候选文件清单见 [PHASE_3C_REVIEW_REPORT.md](PHASE_3C_REVIEW_REPORT.md)。
自动化及合成本地集成检查通过不等于固定真实资产、独立 Review、真实 AI 或 Windows
业务验收通过；本候选尚未合并/发布。下方保留的是历史基线审计事实。

## 1. 审计基线与状态词

| 项目 | 值 |
| --- | --- |
| 代码基线 | 已提交 `main@6717e73a497862ef41e3e9eb84d8cd4e55efeac8` |
| 审计日期及方法 | 2026-10-09，Phase 0-A 与架构/API 只读静态审计；Phase 1 核对基线源码与用户入口 |
| 产品合同 | Phase 0-B v1.1 用户批准，Phase 0 PASS；v0.2-alpha 冻结 Materials-first |
| 验证边界 | 本轮未运行应用测试、真实 Provider 调用、构建、数据库迁移或 Windows E2E |
| 原 main 工作区 | 审计时 24 个已修改文件 + 1 个未跟踪文件，N1–N3 未提交候选；不属于本文 main 能力 |
| 发布边界 | 仓库 README 仍标公开版本 `v0.1-alpha`、源码维护候选 `v0.1-alpha.2`；本轮未核验远程发布/下载，不宣布 v0.2-alpha 已发布 |

状态必须分别记录：

- **CURRENT IMPLEMENTED**：本基线已提交实现，源码可核对；不等于已验证。
- **CURRENT INTEGRATED**：正式用户入口与调用链静态接通；不等于本次实际走通。
- **CURRENT VALIDATED**：具有对应精确版本、环境、输入输出和当前执行证据；本轮没有新增此类应用证据。
- **INTERNAL-ONLY**：后端 Service 实现，未注册公共 API 或接入正式 UI。
- **UNVERIFIED CANDIDATE**：未提交或未验证的修复；不得算作 main。
- **PLANNED**：批准合同要求但未完成实现/验收；**DEFER**：本次明确延期。

旧版本文以 2026-07-31 的 `27c7e76c7c033c6dffd790ee161e6f8aa63b603d` 为事实基线，已被本次审计取代。旧版 SHIPPED 标签不作为此次精确 main 的质量、公开包或运行证据。

## 2. CURRENT IMPLEMENTED：已提交 main 事实

### 2.1 架构与存储

Tauri 2 / React 本地前端配合 Python FastAPI；Desktop 启动本地 uvicorn，生产前端加载构建资源，不以 Vite 5173 为生产入口。本地 SQLite、FTS5 与原文件及解析 sidecar 构成存储。当前单用户、无账号、无云同步。Windows Desktop 是主要交付形态，React Web 是本地开发入口；本轮未验证 Windows 安装包、启动或打包体积。

依据：[Tauri 入口](../frontend/src-tauri/src/lib.rs)、[FastAPI 入口](../backend/app/main.py)、[存储 schema](../backend/app/storage/schema.sql)、[资料处理](../backend/app/services/document_processor.py)。

### 2.2 资料、学习与复习

| 能力 | main 实现事实 | 正式入口静态接通 | 本轮实际验证与限制 |
| --- | --- | --- | --- |
| PDF / DOCX / Markdown / PPTX 导入 | Parser → Page → Chunk → 持久化 Document、FTS 与原文件；没有全面 OCR | 资料上传页 | NOT_RUN；仅基础提取，不宣称保真通过。DOCX 逻辑单页、PPTX 原幻灯片编号、PDF 页码不同 |
| LearningUnit | 显式生成并保存规则摘要、要点、难点及来源；首次上传不自动创建 LU，前端随后请求生成 | 学习地图 / 工作台 | NOT_RUN；固定字符分块、标题位置、标识符分句、同页来源去重和截断存在审计缺口 |
| 完整内容阅读 | 存储中有正文/Chunk；当前公共学习接口主要交付摘要和片段 | 现有地图与工作台提供内容片段 | P0-02 PLANNED；不能据此宣称完整有效正文可读 |
| 无 Key 任务 | 规则模板及部分 LLM 失败 fallback；可生成多种内部题型 | 工作台已有生成与训练调用 | NOT_RUN；模板概念/迁移与来源可信度尚未完成 P0 验收。不是已验收的开放回忆自主核对产品 |
| AI 任务 | 已配置模型的候选生成、结构及 SourceRef 校验、保存；全拒绝候选不以规则题掩盖 | 工作台与模型设置 | NOT_RUN；未选择本次 Provider/Model、未真实生成固定 12 任务。来源合法不证明答案语义正确 |
| 作答前交付 | learner text contract 交付独立题干与文本输入，不公开答案/解释 | 工作台、复习验证 | NOT_RUN；持久化题型不等于前端已有多题型交互 |
| 回答与反馈 | AnswerAttempt 保存原始 payload、ObservationContext、历史评价；普通反馈为确定性规则评分，非 AI 评分 | 工作台 | NOT_RUN；精确文本与关键词片段匹配不能可靠处理否定/同义改写，不能宣称能力评价可信 |
| skip / unknown | 明确观察类型，普通提交不为 skip/unknown 创建错误薄弱点 | 工作台提交 / 跳过 | NOT_RUN；开放回答仍可能先被旧规则误判，P0-07 尚未验收 |
| WeaknessItem | wrong/partial 可创建或更新薄弱点 | 资料薄弱点列表及详情 | NOT_RUN；它是复习信号，不是正式能力 Evidence 或能力真值 |
| 基础 ReviewTask | 列表、start、complete、原题再次回答；正确可 validated，失败回 pending，新 unknown/skip 保留 awaiting_validation | 薄弱点页与工作台 | NOT_RUN；列表 GET 可懒创建任务，不能作为 P0-08 纯只读历史入口；validated 不等于 Formal Verification |
| Revision 与历史保存 | 重处理替换当前内容并保留旧 LU/Question/Attempt/Review；冻结 Instrument Snapshot 和版本身份；同秒 Attempt 有稳定顺序 | 地图重处理；部分当前反馈入口 | NOT_RUN；迁移、旧库、重处理及完整历史兼容需后续回归 |
| 全部 Attempt 历史访问 | repository 有历史读取能力，当前无完整公开历史 API/正式入口 | 有当前反馈和局部复习结果，不能找到全部历史 | P0-08 最低资料内历史访问 PLANNED；独立历史中心 P1 |
| 自主核对结果保存 | 有 AnswerAttempt / context / snapshot 基础；未形成四枚举自评保存及修订完整产品合同 | 没有 P0-05 完整正式流程 | P0-05 PLANNED；候选评分弃判不等于用户核对已保存 |
| 无 Key 进入应用 | Launcher 根据服务就绪/健康进入，不要求先配置 Key | Desktop Launcher → 资料入口 | 静态已接通，Windows 实际流程 NOT_RUN；旧版“Key 为进入前提”已过时 |
| 模型设置 | 本机 Provider、模型、Key、连接测试与公开响应脱敏 | Settings / Launcher | NOT_RUN；连接测试成功不等于 AI 任务质量通过 |

主要源码依据：[Parser](../backend/app/services/document_parsers.py)、[分块](../backend/app/services/text_chunker.py)、[LU](../backend/app/services/learning_unit_service.py)、[题目生成](../backend/app/services/question_service.py)、[题干交付](../backend/app/services/question_delivery.py)、[作答](../backend/app/services/answer_service.py)、[快照与上下文](../backend/app/storage/history.py)、[复习 API](../backend/app/api/review_tasks.py)、[再次回答](../backend/app/services/review_validation_service.py)、[资料 API](../backend/app/api/documents.py)。

### 2.3 INTERNAL-ONLY 与其他非正式表面

| 模块 | 已提交实现及边界 | 用户产品集成 |
| --- | --- | --- |
| Goal / Objective versions | sealed 版本、exact membership、冻结 historical grounding、freshness 元数据 | 无公共 API/UI；freshness 不是学习者能力 |
| Objective-aware Instrument | 显式 exact ObjectiveVersion 绑定；与 nullable generic 任务区分 | 无正式调用方；普通学习任务不自动补 target |
| Evidence Interpretation | 逐 Attempt 只读派生 supporting/counter/unjudgeable/excluded；窄 typed retrieval 合同、冻结来源及条件 gate | 无正式 API/UI；活动、skip、自评、generic/unbound 记录不自动成为能力 Evidence |
| Claim Profile | exact-version 派生聚合，support 与 contestation 可并存、coverage 有边界 | 无持久化 Claim 表及正式 API/UI |
| Decision / Policy | immutable basis/trace、stale fingerprint gate；确定性 BUILD/DIAGNOSE、DEFER/STOP；排序为工程 heuristic | 无用户 Policy 集成；未实现完整 VERIFY/MAINTAIN 或个性化模式/截止期策略 |
| Learning Loop Projection / Action Session | 薄只读投影；trace+append-only event 原子执行 retrieval_probe 或 grounded review，支持完成/放弃 | 无公共 API/UI；阅读完成只记录活动，不产生 competence Evidence；无自动下一步/BUILD→probe |
| 资料自由问答 | 已注册 `/api/documents/{document_id}/ask`，FTS5 + LLM、有来源 | 未接入当前正式路由；界面属 P1，不是 RAG Chat 主路径 |
| Mock 路由 | 固定示例返回仍注册；`/api/documents/current` 是 mock | 不作为正式资料/学习能力或真实数据库事实 |

依据：[实际 API 注册](../backend/app/api/router.py)、[正式前端路由](../frontend/src/routes/index.tsx)、[Launcher](../frontend/src/components/desktop/LauncherPanel.tsx)、[前端 API](../frontend/src/lib/api.ts)、[Goal/Objective](../backend/app/services/goal_objective_service.py)、[Evidence](../backend/app/services/evidence_interpretation_service.py)、[聚合](../backend/app/services/evidence_aggregation_service.py)、[Policy](../backend/app/services/deterministic_policy_service.py)、[Session](../backend/app/services/action_session_service.py)。内部服务的技术合同保留在相应既有文档，不能因此列为用户已交付。

## 3. CURRENT INTEGRATED 与 CURRENT VALIDATED

正式入口在代码中连接了资料上传/列表、学习地图、学习工作台、薄弱点/复习和设置，见上述路由和 API 引用。这里的 integrated 是静态调用关系，不声明已经在本次正式包中实际走通。

本轮没有应用 CURRENT VALIDATED 新结论。此前 E1/E2 以及内部 slices 的历史测试记录只说明当时对应候选的验证背景；不能套用到 dirty main、N1–N3 或新的 alpha 合同。Phase 0 PASS 是审计/合同通过；Phase 1 文档检查通过也不是产品验收。

## 4. UNVERIFIED CANDIDATE：N1–N3

2026-10-09 原 main 的 24 个已修改文件和 `backend/tests/no_key_fixtures.py` 未跟踪文件均保留，不猜测操作者，不计 main 已修复。

| 候选范围 | 差异方向（静态审计） | 状态 |
| --- | --- | --- |
| `text_chunker.py` / `learning_unit_service.py` | 标题偏移、分块边界、完整片段与来源、规则要点/难点处理 | 未提交、未验证；是否保留待同批固定样本及开源对照 |
| `question_service.py` / `answer_service.py` / `storage/history.py` / `api/documents.py` | 有来源开放回忆、评分适用与弃判、generation provenance、失败代码 | 未提交、未验证；不等于完整内容阅读、自评保存或历史 UI 已完成 |
| 18 个已修改测试文件及未跟踪辅助文件 | 更新无 Key、评分、历史、复习与 Evidence 的回归期望/样例 | 文件存在不证明通过；本轮 NOT_RUN |

阶段 2 之前形成稳定候选身份：base SHA、完整 diff/内容哈希、未跟踪文件完整内容/哈希及环境。验证在隔离副本和测试数据上进行，不覆盖原工作区、不破坏真实学习数据；候选变化后旧结果失效。禁止直接在 dirty main 暂存、提交、清理或推送。独立 Review 与用户批准后才决定提交/PR/合并。

## 5. PLANNED 与当前缺口

P0 的完整产品定义与验收只在 [PRD.md](PRD.md) 维护：可靠解析与来源、完整阅读、正确 LU 组织、无 Key 开放回忆、自主核对保存、可信 AI 任务/参考反馈、可靠评价边界、最低历史访问及准确状态。

当前静态审计的主要缺口是：DOCX/chunk 结构和章节保真；技术标识符与摘要截断；规则模板不能保证可信任务；关键词评分误判风险；完整正文和全部历史的正式访问；用户自评保存；生成路径与失败状态的产品表达；真实 AI 固定 12 任务核验及 Windows E2E。固定样本资产和 Provider/Model 仍待补齐，无任何上述 P0 全面验收 PASS 结论。

P1 与 DEFER 按 PRD 冻结；完整 Learning Loop 用户集成、知识同步、通用 AI 自动评分、全面 OCR、高级算法和 4B2 明确延期，不阻塞 alpha。开源方案仅待对照，未安装、集成或选定 Parser。

## 6. 发布与历史边界

保留历史事实：E1/E2 已在早期 main 集成，E2 历史 merge 为 `3314bf5bce16f588b3a0b900e08470dddd219d98`；`v0.1-alpha` 历史发布提交记录为 `3fa32feea454bccb35825fefdb299617dc760d9a`。这些身份不构成本次公开资产检查或 alpha 验收。

开发 Agent 治理是开发工具背景，不是用户学习功能。多份资料可独立保存，但现有学习链仍绑定资料/单元，不等于跨资料项目或自动知识融合。没有正式知识图谱、通用 Wiki 编辑器、向量数据库必需路径或复杂 FSRS 能力；旧文档中的未来方向不计 current。

## 7. Source of Truth

| 内容 | 权威来源 |
| --- | --- |
| 长期定位、AI 角色与原则 | [PRODUCT_CHARTER.md](PRODUCT_CHARTER.md) |
| Evidence / Interpretation / Verification / Policy 语义 | [LEARNING_MODEL_V1.md](LEARNING_MODEL_V1.md) |
| alpha 范围、交互与验收合同 | [PRD.md](PRD.md) |
| 当前代码事实、入口、验证及候选 | 本文 |
| 阶段顺序与授权 | [ACTIVE_DEVELOPMENT_ROADMAP.md](ACTIVE_DEVELOPMENT_ROADMAP.md) |
| 测试与发布门禁、Git 操作 | [TEST_GATE.md](TEST_GATE.md)、[GIT_WORKFLOW.md](GIT_WORKFLOW.md) |
| API 实现 | [router](../backend/app/api/router.py)、Handler / Service / repository；测试文件不等于测试通过 |
| 历史决策、旧版本与设计 | [DECISIONS.md](DECISIONS.md)、[旧 PRD](archive/PRD_V0_1_ALPHA.md)、[FRONTEND_SPEC.md](FRONTEND_SPEC.md)、[DESIGN.md](DESIGN.md)、[DEV_PLAN.md](DEV_PLAN.md) |

[API_CONTRACT.md](API_CONTRACT.md) 尚非完整当前接口清单；README 提供概览，不替代上述来源。旧设计、治理与发布记录均须在其时间和版本背景下阅读。
