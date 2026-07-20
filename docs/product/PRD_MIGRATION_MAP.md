# 旧 PRD 迁移映射草案

> 状态：DRAFT。本文只提出迁移方案，不修改 `docs/PRD.md`、README 或其他 canonical 文档。

## 1. Migration Goal

当前 `docs/PRD.md` 同时承担产品定位、当前实现清单、页面设计、算法设想、provider 参数、测试门禁、合并状态和设计资产索引。信息本身有价值，但放在同一 PRD 中导致三个问题：

1. 产品定义随代码提交频繁漂移；
2. Current、计划和愿景混写，读者难以判断已实现能力；
3. 技术与测试细节淹没用户问题、核心循环和产品决策。

迁移目标是把长期稳定的产品定义、当前版本事实、技术契约和历史记录分别放回合适文档。

操作类型：KEEP、REWRITE、MOVE、ARCHIVE、DELETE。

## 2. Chapter-by-Chapter Mapping

| 旧章节 | 当前问题 | 新位置 | 操作 |
| --- | --- | --- | --- |
| §1 文档目的 | 声称记录“当前真实状态与下一阶段”，导致 PRD 变成动态状态汇总 | 新 `docs/PRD.md` 的 Document Status；Current 事实转 Release Scope | REWRITE |
| §2 产品定位 | “AI 学习训练系统”过度突出技术；没有本地优先、核心用户和个人学习 Wiki 边界 | `docs/PRODUCT_CHARTER.md`；新 `docs/PRD.md` Product Summary | REWRITE |
| §2 “知返不是” | 非目标方向基本仍有效 | Product Charter / PRD v2 Non-Goals | KEEP |
| §2 目标路径 | 资料中心—地图—工作台—复习队列仍有价值，但复习动作尚未闭合 | PRD v2 Core Product Loop / IA | REWRITE |
| §3 当前真实能力 | DOCX、多题型、Desktop 设置等已过期或遗漏；实现事实不应长期塞在 PRD | `docs/CURRENT_PRODUCT_SCOPE.md` 或版本 Release Scope；Product Fact Audit | MOVE |
| §3.1 输入范围 | 漏掉 DOCX，重复版本能力与限制 | Current Product Scope / `KNOWN_LIMITATIONS.md` | MOVE |
| §3.2 闭环骨架 | 对象链仍有价值；LLM smoke 和 strategy 属技术细节 | PRD v2 Core Loop；具体生成路径移技术设计 | REWRITE |
| §3.3 上下文能力 | URL、API 路径和前端组件是实现事实 | `API_CONTRACT.md` / Architecture / Current Product Scope | MOVE |
| §4 当前未完成 | 把 UI bug、LLM 状态、版本范围混在一起，且多项已过期 | Current Product Scope、KNOWN_LIMITATIONS、问题跟踪 | MOVE |
| §5 当前版本定义 | “单文档主动学习闭环验证版”仍可作为版本说明 | 版本 Release Scope | MOVE |
| §6 核心对象 | Document—WeaknessItem 的产品语义仍有价值；缺少当前/未来分层 | PRD v2 Product Modules；技术字段留 Data Storage Design | REWRITE |
| §6.1 训练层级 | 对主链理解有价值 | PRD v2 Core Product Loop | KEEP |
| §6.2 题型边界 | 以 P1 计划写成旧状态，已与公开多题型实现冲突 | Current Product Scope；题型质量要求另建 Question Design | REWRITE |
| §7 用户主流程 | 主路径仍成立，但把目标旅程写成已完成，复习和完成页被夸大 | PRD v2 User Journey / Core Loop | REWRITE |
| §7.1 页面职责 | 页面边界有长期价值 | PRD v2 Information Architecture | KEEP |
| §7.2 资料中心 | 仍有产品价值，但格式列表与 P1 口径过期 | PRD v2 IA / Material Import module | REWRITE |
| §7.3 学习地图 | LearningUnit 路径定义有价值；P2/P3 图谱规划不应占据当前 PRD | Current 留 PRD v2；图谱部分移 Future Vision 或归档 | MOVE |
| §7.4 工作台定位 | “只负责训练”的边界仍有效 | PRD v2 IA / Practice Session | KEEP |
| §7.5 最后一题逻辑 | 当前实现已有“完成本轮”，属于产品行为 | PRD v2 User Stories / Acceptance Criteria | KEEP |
| §7.6 复习队列 | 对未来形态描述远高于当前实现；排序、任务类型、难度层级混入算法设计 | PRD v2 Review Task 只留职责与最小动作；算法另做设计 | REWRITE |
| §7.6 复习生成条件 | 一部分与 WeaknessItem 当前写入一致，一部分未实现 | Current Product Scope + Review Product Spec | MOVE |
| §7.6 五类任务 | 当前前端只是推断标签，不能视为正式任务模型 | Future Review Product Spec | MOVE |
| §7.6 排序、难度与前置知识 | 大部分未实现，需要数据模型与算法设计 | Future Technical Decision / separate review design | MOVE |
| §7.7 单元完成逻辑 | 是有价值的目标行为，但当前状态记录不完整 | PRD v2 User Journey / User Stories | REWRITE |
| §7.8 全资料完成逻辑 | 当前无页面与路由，却写得像确定能力 | PRD v2 Near-Term + Acceptance Criteria | REWRITE |
| §7.9 学习记录 | “暂不显示”是 Current Scope；长期学习历史是 Future | Current Product Scope / Charter Vision | MOVE |
| §8 页面定义 | 路由是实现细节，页面职责是产品内容 | 路由移 Architecture；职责留 PRD v2 IA | MOVE |
| §9 AI 能力定义 | provider smoke、参数和 merge 状态不属于产品 PRD | AI Technical Design / LLM Smoke Test / AI Worklog | MOVE |
| §9.1 LLM 与规则系统分工 | “AI 辅助、规则负责事实”是稳定原则 | Product Charter Principles；具体边界移技术设计 | REWRITE |
| §9.2 Provider 兼容性 | 模型名、token 参数、smoke 结果高度易变 | `LLM_SMOKE_TEST.md` / provider 技术文档 | MOVE |
| §10 下一阶段优先级 | 按 LLM、多题型、抽象层排序，且部分已完成，不再表达用户价值 | PRD v2 Near-Term Product Priorities | REWRITE |
| §10.1 UI 验收门槛 | 有价值，但属于 UI 质量与发布门禁 | Frontend Acceptance / TEST_GATE | MOVE |
| §10.2 LLM 与多题型 | 已被实现推进取代，且是技术模块清单 | Question Technical Design / Current Product Scope | ARCHIVE |
| §10.3 Provider 抽象 | 是未来技术方向，不是产品优先级 | Architecture / Future Technical Decision | MOVE |
| §11 非目标范围 | 大部分仍有效，但 Current、P1 和永久非目标混在一起 | Charter Non-Goals；PRD v2 Current/Near-Term/Future/Non-Goal | REWRITE |
| §12 成功标准 | 多为功能完成清单，不是用户成功指标；部分与当前实现不符 | PRD v2 Success Metrics；功能门禁移 TEST_GATE | REWRITE |
| §13 测试与质量门禁 | pytest、smoke、Playwright 与样例材料不属于产品 PRD | `TEST_GATE.md`、`LLM_SMOKE_TEST.md`、测试文档 | MOVE |
| §14 设计资产路径 | 是设计工作索引 | Design README / design asset index | MOVE |

## 3. Information Value Assessment

### 3.1 仍有长期价值

- 产品不应回到通用 RAG Chat；
- 资料中心、学习地图、学习工作台、复习队列的职责分离；
- Document → LearningUnit → Question → AnswerAttempt → WeaknessItem 的产品层级；
- 主动回忆优先、训练前不泄露答案；
- source_refs 可追溯；
- “完成本轮”与“下一题”的清晰结束语义；
- 不做登录、云同步、团队、会员和复杂知识图谱的当前边界；
- 规则能力与 AI 能力分工、AI 失败可降级的原则。

这些内容应进入 Product Charter 或 PRD v2，而不是留在版本历史段落中。

### 3.2 已过期

- 当前不支持 DOCX；
- 当前仍只有短答 / 回忆题；
- API Key 只通过开发者环境变量配置；
- 学习工作台仍未形成真实训练流；
- 多题型一定需要未来 schema 扩展；
- 现有 P1 / P2 / P3 与真实提交阶段一一对应。

过期内容应 ARCHIVE 或重写，不能在 canonical PRD 中继续以“当前”出现。

### 3.3 属于版本说明

- 公开版与源码维护候选版本；
- 当前支持格式、文件大小和解析限制；
- 当前已发布题型与 alpha 质量边界；
- Desktop 打包、启动与已知限制；
- 当前是否具备设置页、fallback 和基础复习入口。

建议放入 `docs/CURRENT_PRODUCT_SCOPE.md` 或各版本 Release Scope。

### 3.4 属于技术设计

- provider 参数、模型名和 token 配置；
- Question schema、interaction_mode 与 validator；
- ParserProvider、RetrievalProvider、MemoryProvider、ReviewScheduler；
- ConceptRelation、ReviewCard、ReviewLog、FSRS；
- API 路径、SQLite 字段与迁移策略；
- 规则题生成、LLM fallback 和排序算法细节。

这些内容应移到 Architecture、API Contract、Data Storage Design 或专项技术设计。

### 3.5 属于测试门禁

- pytest、lint、build、Tauri 构建命令；
- provider smoke 参数与结果；
- merge 前 UI 问题清单；
- 样例材料、Playwright、prompt 评测与安全扫描。

这些内容应移到 `docs/TEST_GATE.md`、`docs/FRONTEND_ACCEPTANCE.md`、`docs/LLM_SMOKE_TEST.md` 或测试专项文档。

### 3.6 属于产品 PRD

- 首要用户、问题和 Jobs To Be Done；
- Primary Scenario；
- 首次价值、学习和复习循环；
- 页面与模块职责；
- Current / Near-Term / Future / Non-Goal；
- User Stories 与 Acceptance Criteria；
- 成功指标、产品风险和开放决策。

## 4. Special Migration Decisions

### 4.1 Product Positioning

旧定位“基于资料的 AI 学习训练系统”改为“本地优先的个人学习 Wiki 与主动训练系统”。AI 从产品类别降为辅助能力；Wiki 必须同时写明当前不具备完整 Wiki 引擎。

### 4.2 Current Capability

不再在 canonical PRD 中逐项维护格式、接口和版本 SHA。当前能力放入 Current Product Scope 或 Release Scope，Product Fact Audit 保留审计证据。

### 4.3 Provider Parameters

全部移出 PRD。产品层只保留“AI 可选、可替换、可降级”和“用户自行配置本机 Key”。

### 4.4 Page Responsibilities

保留并压缩。PRD 只写主目标、主对象、主操作和不应承担的职责；路由路径移 Architecture。

### 4.5 Test Gates and Merge State

测试命令全部 MOVE 到 TEST_GATE。具体 merge blocker、smoke 结果和某分支状态从 PRD DELETE，历史需要时由 AI_WORKLOG / CHANGELOG 保留。

### 4.6 P1 / P2 / P3

全部改写为 Current / Near-Term / Future / Non-Goal。优先级用用户问题排序，不再用同一标签同时表示版本、严重级别和时间阶段。

## 5. Proposed Canonical Documentation Structure

```text
README.md
  面向首次访问者：知返是什么、公开版本、快速开始、当前支持与限制入口

docs/PRODUCT_CHARTER.md
  长期稳定：产品类别、用户、价值、原则、承诺、非目标与愿景

docs/PRD.md
  当前产品决策：主场景、用户旅程、循环、IA、模块、阶段范围、故事、指标与风险

docs/CURRENT_PRODUCT_SCOPE.md
  随版本更新：当前真实能力、限制、产品形态和发布状态

docs/DECISIONS.md
  决策历史：每条包含 Active / Superseded / Rejected 状态和替代链接

docs/API_CONTRACT.md
  当前真实 API；早期 mock 契约归档

docs/TEST_GATE.md
  测试、构建、发布、安全与文档一致性门禁

docs/product/
  审计、评审草案、专项产品规格与历史迁移材料
```

版本 Release Note、KNOWN_LIMITATIONS、AI_WORKLOG、CHANGELOG 继续保留各自职责，但不作为长期产品定义的首要来源。

## 6. Recommended Migration Sequence

1. 人工评审 Product Charter 草案，先决定类别、用户、核心循环、无 Key 原则和 Wiki 边界。
2. 人工评审 PRD v2 草案，解决 LearningUnit / 知识页、复习最小动作和完成语义。
3. 从 Product Fact Audit 生成 `CURRENT_PRODUCT_SCOPE.md`，把版本事实从 PRD 剥离。
4. 用评审后的草案重写 canonical `docs/PRODUCT_CHARTER.md` 与 `docs/PRD.md`。
5. 重建 `API_CONTRACT.md` 的当前真实部分，将 mock 契约归档。
6. 为 `DECISIONS.md` 增加状态与 superseded 关系，不删除历史上下文。
7. 更新 README、AGENTS、HANDOFF、设置页文案，使入口口径与 canonical 文档一致。
8. 最后执行文档交叉检查与发布门禁。

本任务只完成映射，不执行上述迁移。
