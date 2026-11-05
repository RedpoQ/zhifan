# 知返当前产品范围

> 本文记录代码、用户入口、证据和缺口。产品行为由 [PRD](PRD.md) 定义，
> 发布任务与后续候选见 [产品演进计划](PRODUCT_EVOLUTION_PLAN.md)，阶段入口见
> [路线图](ACTIVE_DEVELOPMENT_ROADMAP.md)。代码存在、历史测试和正式验收分别记录。

## 1. 核对基线与状态

| 项目 | 值 |
| --- | --- |
| 日期 / 方法 | 2026-10-22；主分支源码、路由、服务、文档及 GitHub PR 只读核对 |
| 代码基线 | `main@a827a59ad5f7c6e7d03cbe402d4bb71793d42606`（PR #68 合并） |
| 产品方向 | v0.2-alpha Materials-first；本地优先，AI 可选；完整 Learning Loop 集成延期 |
| 本轮新增运行证据 | 无；未运行应用测试、真实 Provider、迁移、构建或 Windows E2E |
| 发布状态 | 本次未核验 Releases / 下载资产；不声明 v0.2-alpha 已公开发布 |

- **IMPLEMENTED**：本基线源码已有实现。
- **INTEGRATED**：正式路由和调用链静态接通，不代表本轮运行通过。
- **HISTORICAL EVIDENCE**：注明候选 SHA、平台和场景的既有记录，不外推到全部功能。
- **INTERNAL-ONLY**：内部服务已有，但没有完整用户入口。
- **PENDING ACCEPTANCE**：需要精确候选上的真实验收，不能因实现存在就标 PASS。
- **CANDIDATE / DEFER**：后续产品候选或延期，不计当前交付。

旧版 `6717e73`、`242eb1b`、`63bd828` 基线及“3C/3D 未提交候选”表述
是历史任务快照，已不代表本基线。旧版全文及授权保留在 Git 历史。

## 2. 当前实现与入口

### 2.1 架构与存储

Tauri 2 / React + 本地 Python FastAPI / uvicorn；SQLite、FTS5、原文件和
revision sidecar 构成存储。Windows Desktop 是主要交付形态，当前无账号或云同步。
当前组合适合单用户工作台；本轮没有性能、Windows 包体或运行可靠性的新增测量。

### 2.2 用户流程

| 能力 | 本基线可核对事实 | 入口 / 限制 |
| --- | --- | --- |
| 资料导入与 LU | PDF/DOCX/Markdown/PPTX 解析、Chunk 和单元生成已存在；Markdown 文字目标地址保留，LU 要点分句已保护标识符内句点并保留所选句子 | 资料页 → 学习地图；不是全格式/复杂版面保真保证 |
| 完整有效正文阅读 | reading API 与 ReadingPage 已接通；DOCX/Markdown 使用逻辑来源，PDF/PPTX 保留 PAGE_SCOPE 边界 | 正文页；页级内容可能含相邻单元，不宣称精确字符定位 |
| 无 Key 回忆 | 来源绑定任务、原始回答或 skip、提交后冻结参考已接入 | 正式 recall 页面；不调用远程模型，不自动语义评分 |
| AI 学习任务 | 显式生成 API、单元资料上下文、结构/来源/revision gate、生成身份保存、已存在任务复用 | 与基础回忆分开；新生成与历史复用明确区分；引用合法不证明答案正确 |
| 自主核对 | 四枚举自评及追加修订保存；不覆盖原始回答或旧事实 | 回忆反馈 / 学习记录；自评不形成能力结论 |
| 资料历史 | 资料内历史列表、详情、冻结来源与历史评价入口已存在 | 所有 Attempt 的资料内查询；当前未分页，逐条读取详情存在规模成本 |
| 手动再次复习 | 从已保存记录启动原任务复习，新建回答并保留原身份 | 历史入口；可在重处理后使用合格冻结任务；不是完整自动调度 |
| 旧工作台兼容 | 旧路由和记录保留；当前开放文本回答无可靠评分条件时 unknown，仅符合适用合同的完整二值判断题保留规则评价 | 不可沿用旧审查结论认定所有开放题仍按关键词评分；历史评价不重算 |
| revision / 快照 | 重处理更新当前 Pages/Chunks 并保留历史 LU、Question、Attempt、Review 与冻结快照；自评记录独立保存 | 保留关系仍须候选迁移/重处理回归验证 |
| 主导航 | Materials、Learning Map、资料内 Learning History；Settings 在底部，旧复习路由保留 | 近期导航/窄屏修复已合并；不等于完整业务验收 |
| 启动 | 无 Key 自动启动/进入能力已存在；Launcher 仍展示服务与 AI 状态及控制 | PRD P0-10 的简化体验待实施，不能当作已有界面 |
| 模型配置 | Provider、模型、Key、本机配置、连接测试和脱敏响应 | 配置成功/连接成功不等于题目质量验收 |

依据：[解析](../backend/app/services/document_parsers.py)、
[单元](../backend/app/services/learning_unit_service.py)、
[阅读](../backend/app/services/document_reading.py)、
[回忆/历史](../backend/app/services/recall_service.py)、
[AI 任务](../backend/app/services/ai_learning_service.py)、
[评分边界](../backend/app/services/answer_service.py)、
[重处理](../backend/app/services/document_ingestion.py)、
[路由](../frontend/src/routes/index.tsx)、
[启动门](../frontend/src/components/desktop/AppStartupGate.tsx)、[启动状态](../frontend/src/lib/desktop-startup.ts)。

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

依据：[实际 API 注册](../backend/app/api/router.py)、[正式前端路由](../frontend/src/routes/index.tsx)、[启动门](../frontend/src/components/desktop/AppStartupGate.tsx)、[前端 API](../frontend/src/lib/api.ts)、[Goal/Objective](../backend/app/services/goal_objective_service.py)、[Evidence](../backend/app/services/evidence_interpretation_service.py)、[聚合](../backend/app/services/evidence_aggregation_service.py)、[Policy](../backend/app/services/deterministic_policy_service.py)、[Session](../backend/app/services/action_session_service.py)。内部服务的技术合同保留在相应既有文档，不能因此列为用户已交付。


## 3. 已有证据及其适用范围

以下是从既有 PR 核对的记录，本轮未独立重跑，也未取得所有原始运行日志：

| 来源 | 已记录证据 | 不能据此宣称 |
| --- | --- | --- |
| [PR #55](https://github.com/RedpoQ/zhifan-learning/pull/55) | 最终提示合同修复报告 83 项 focused 测试；此前 Prompt 的真实 DeepSeek 四格式批次 11/12 候选准入，PDF 空白不一致引用被拒绝 | 最终 Prompt 的新一轮真实 Provider 已验收，或 12 题逐题人工语义质量通过 |
| [PR #67](https://github.com/RedpoQ/zhifan-learning/pull/67) | 候选 `911107bf00ccd475c03b0c5926dbc6b15f19e2bf`：前端 329、后端 1270 等历史检查及 Linux 浏览器记录 | 当前主分支已重新执行全套，或真实 AI 与完整 Windows 发布 gate 通过 |
| [PR #68](https://github.com/RedpoQ/zhifan-learning/pull/68) | Windows 候选 `88885f0fee98e20a17f48855e7127e242d2f6650`：Sprint 3A 原生验收 33 PASS，覆盖焦点/窄屏修复、剩余验收项、冒烟及退出释放端口 | 四格式 AI/no-Key 全业务、旧库迁移或 v0.2-alpha 整体发布通过 |
| [草稿 PR #69](https://github.com/RedpoQ/zhifan-learning/pull/69) | 未合并候选 `82e05a0a980f7fba661346a9f7003175180c5383`：后端身份校验，报告 Linux Rust 19 项测试及 Tauri 构建通过；版本仅作诊断 | main 已包含修复，或 Windows 原生验收已收口；本轮未重跑 |

3B/3C/3D 实施报告及 v0.2 并行审查报告保留各自原始基线和 NOT_RUN 的历史含义。
报告中的“未提交”“旧开放题关键词评分”“图片文字地址遗漏”等结论需对照本基线，
不能不经复核作为仍未修复的当前事实。不能把历史报告原文改造成伪造的新验收记录。

## 4. 当前缺口与待验证风险

| 观察 | 证据 / 边界 | 计划 |
| --- | --- | --- |
| 静态资源路径未校验目录归属 | [main.py](../backend/app/main.py) 中 SPA fallback 直接拼接路径；请求级风险尚未复现 | A03 |
| 主线服务健康探测只判断成功状态 | [Tauri](../frontend/src-tauri/src/lib.rs)；PR #69 已有未合并身份校验候选，版本仅作诊断，Windows 验收待收口 | A04 / Issue #11，复用现有候选 |
| 上传同步解析阻塞异步处理；全量读取后限制大小 | [documents.py](../backend/app/api/documents.py)；未进行慢资料耗时测量 | A05 |
| 最低一致性备份/恢复路径缺口 | SQLite 与原文件/revision sidecar 必须共同恢复；[Issue #12](https://github.com/RedpoQ/zhifan-learning/issues/12) | A06 |
| 历史列表规模成本 | [list_history](../backend/app/services/recall_service.py) 全量列表逐项读取详情；未做性能测试 | B01 |
| 启动台已移除；启动失败重试与诊断入口在启动门与设置页 | [AppStartupGate](../frontend/src/components/desktop/AppStartupGate.tsx)、[诊断](../frontend/src/components/settings/LocalServiceDiagnostics.tsx)；Windows 候选验收仍未收口 | A10（已落地，待验收） |
| 完整真实 AI 与 Windows 候选证据待收口 | 第 3 节的部分通过不能补齐 PRD 全部条件 | A08/A09 |

PDF/PPTX 的页级定位、复杂版面、提取顺序等已知边界仍须准确展示并按固定样本验证。
结构合法、SourceRef 存在、测试数量或一次演示不能证明语义正确或学习有效。

## 5. 历史候选与未来范围

2026-10-09 的 N1–N3 未提交实验及当时工作区状态只属于旧审计背景；本轮没有访问、
清理或验证用户其他机器上的工作区。不能把旧的“24+1 文件”当作当前环境事实。
主线已选择性发展相关能力，不整体移植旧候选；未来要采用旧实验时重新冻结身份并比较。

DSH Agent、交互式理解、断点续学、困惑标记、对比辨析、渐进提示、错例修复及日期复习
均为后续候选，不声明已有产品集成。完整 Goal/Policy、Formal Verification、同步、
全面 OCR、高级算法和 4B2 继续延期。既有多个资料独立保存不等于跨资料知识融合。

README 的公开可下载版本仍是 `v0.1-alpha`；源码维护候选已提升为 `v0.2-alpha.1`
（SemVer `0.2.0-alpha.1`，待重新构建）。本轮未核验公开资产，不把版本提升当作
v0.2-alpha 已发布。

## 6. Source of Truth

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
