# 知返当前产品范围

> 本文记录随代码和发布状态变化的产品事实，不替代 Product Charter、Learning Model 或 PRD。状态结论以审计基线为准。\n>\n> **重要：** 2026-10-04 冻结的 Learning Model v1 是目标产品模型，不代表本文所述代码已经实现 Goal / Objective / Evidence Ledger / Policy。本文事实审计基线仍为 2026-07-31；在任何架构迁移前，需要先对当前 main 做一次新的只读 KEEP / ADAPT / NEW / REMOVE 审计。

## 1. Scope Baseline

| 项目 | 当前值 |
| --- | --- |
| 事实审计基线 | `origin/main` @ `27c7e76c7c033c6dffd790ee161e6f8aa63b603d` |
| 审计日期 | 2026-07-31 |
| 当前 main 状态 | E1 可执行 ReviewTask、E2 复习后再次验证和 Phase 1 Agent goal loop 治理循环均已进入 `origin/main`；当前没有未合并功能分支被计入本文 Current |
| 当前公开版本依据 | `v0.1-alpha`，发布提交 `3fa32feea454bccb35825fefdb299617dc760d9a` |
| 源码维护候选 | `v0.1-alpha.2`，尚未由当前 README 声明为公开可下载版本 |

`SHIPPED` 表示已进入公开发布版本；`MAIN` 表示审计基线的 `origin/main` 已有但未确认公开发布；`PR CANDIDATE` 仅表示仍未合并的候选分支；`EXPERIMENTAL` 仅表示存在于未合并实验；`PLANNED` 表示已进入方向但尚未成为 Current 能力；`NOT IN SCOPE` 表示不属于当前或近期范围。

未合并分支、未提交实现和历史计划不计为 Current。公开版本与源码候选必须分别表述，不能用 `origin/main` 的能力反向改写已发布版本事实。

## 2. Current Product Form

- Windows Desktop 是主要交付形态，使用 Tauri 2 并加载本地构建的前端资源；
- React Web 是本地开发和调试入口，不是独立云服务；
- Desktop 与 Web 开发入口共用本地 FastAPI 业务后端；
- 学习数据保存在本地 SQLite，原始资料保存在本地资料目录；
- 当前为单用户、无账号、无云同步；
- Desktop 生产运行不依赖 Vite 开发端口；
- 用户可以配置 OpenAI-compatible 模型，也存在规则法能力，但无 Key 的默认 Desktop 入口尚未形成顺畅产品路径。

## 3. Current Capability Matrix

| 能力 | 状态 | 当前边界 |
| --- | --- | --- |
| PDF | SHIPPED | 单文件基础文本提取；扫描件不支持 OCR |
| DOCX | SHIPPED | OOXML 文本、标题和表格基础提取；不支持旧 `.doc` |
| Markdown | SHIPPED | 支持 `.md` / `.markdown`，按单份资料处理 |
| PPTX | SHIPPED | 幻灯片文本提取；不支持旧 `.ppt` |
| OCR | NOT IN SCOPE | 当前与近期不处理扫描图片文字识别 |
| 多文档学习主路径 | PLANNED | 可保存多份独立资料，但一次学习链绑定一个 `documentId`；不等于跨资料学习项目 |
| LearningUnit | SHIPPED | 规则生成、持久化并在学习地图展示，是当前学习单元技术对象 |
| 多题型训练 | SHIPPED | 判断、单选、多选、短答/概念理解、应用迁移、依据追溯；仍为 alpha 质量 |
| 规则题目 | SHIPPED | 无模型时可生成基础题目，并承担 LLM 失败 fallback |
| LLM 题目 | SHIPPED | OpenAI-compatible 路径已接线，不能表述为稳定高质量智能出题 |
| AnswerAttempt | SHIPPED | 保存一次作答、结构化载荷、判定结果、缺失点与出处 |
| WeaknessItem | SHIPPED | 错误、部分正确或跳过可形成或更新薄弱点 |
| 复习队列 | SHIPPED | WeaknessItem 的基础列表、简单排序和详情入口，不是成熟调度器 |
| 可执行复习任务 | MAIN | ReviewTask 已进入 `origin/main`，可以从 WeaknessItem 创建或读取任务，并可进入关联 LearningUnit 回看；不代表完整复习动作、成熟调度器或复杂 FSRS |
| 复习后再次验证 | MAIN | 复用 ReviewTask 精确关联的原始 Question；提交后保存新的 AnswerAttempt。正确时进入 `validated`，未通过时回到 `pending`，并按当前实现更新对应 WeaknessItem；关联检查与幂等处理已存在。本轮通过不代表永久掌握、成熟复习调度系统或复杂 FSRS，也不表示 `v0.1-alpha` 已公开包含该能力 |
| FSRS | NOT IN SCOPE | 当前无正式依赖、数据表、服务或 API；复杂 FSRS 已冻结 |
| Tauri Desktop | SHIPPED | Windows Desktop、内嵌前端、本地后端，不依赖 5173 运行生产构建 |
| Desktop 设置 | SHIPPED | 本机 provider、模型、API Key 和连接测试；公开响应保持密钥脱敏 |
| 无 Key 产品路径 | MAIN | 规则生成和判定能力存在，但 Desktop 默认入口仍把 AI 配置置于进入主应用之前 |
| RAG | NOT IN SCOPE | 有 FTS5 与历史问答表面，但无向量检索，也不是当前产品主路径 |
| 知识图谱 | NOT IN SCOPE | 当前没有正式概念关系模型或图谱页面 |
| 个人学习 Wiki | PLANNED | LearningUnit 提供基础内容边界；当前无通用编辑、历史、双向链接或跨资料融合 |

ReviewTask V1 已进入 `origin/main`，E2 复习后再次验证已随普通 merge commit `3314bf5bce16f588b3a0b900e08470dddd219d98` 进入 `origin/main`。未合并 Question Quality、ReviewCard 或 ReviewLog 等实现仍不得写成 Current。

## 4. Current User Journey

当前真实主路径是：

```text
启动 Windows Desktop
→ 检查本地服务与当前入口条件
→ 进入资料中心
→ 导入受支持的单份资料
→ 解析并保存 Document / Page / Chunk
→ 查看 LearningUnit
→ 进入学习工作台
→ 生成或读取 Question
→ 提交 AnswerAttempt
→ 查看反馈与出处
→ 形成或更新 WeaknessItem
→ 在复习队列进入 ReviewTask
→ 回看关联 LearningUnit
→ 完成回看并进入 awaiting_validation
→ 再次回答任务关联的原始 Question
→ 保存新的 AnswerAttempt
→ 正确则 ReviewTask 进入 validated
→ 未通过则 ReviewTask 回到 pending
```

当前 `origin/main` 已走通资料导入、学习结构、训练、作答反馈、出处追溯、薄弱点沉淀、回看学习单元和最小再次验证。该流程不宣称永久掌握、复杂调度、所有复习动作、D0/D1/D2 已完成或无 Key Desktop 路径已经顺畅。

## 5. Known Product Gaps

1. **Desktop 用户可见表面仍可能与真实状态不一致。** 按钮、搜索、指标或文案需要在 D0 中进行真实性审计；本文不预先认定具体 finding。
2. **学习单元可读性不足。** 地图可展示摘要、要点、难点与来源，但尚不能稳定回答“讲什么、为什么学、应掌握什么、何时开始训练”。
3. **学习工作台阶段尚未分明。** 当前主要承担训练；产品目标要求形成理解阶段与训练阶段明确分离的学习会话。
4. **无 Key 路径产品化不足。** 后端规则能力存在，Desktop 默认体验仍容易让用户误以为必须配置 API Key。
5. **复习动作范围仍有限。** 当前已有“回看学习单元”和最小再次验证；重练、纠正误区和暂不处理仍是缺口。
6. **当前不是成熟调度器，也未采用复杂 FSRS。**
7. **部分历史文案与当前产品定位可能仍不一致。** 需要后续按各自范围逐步同步。

## 6. 发布边界与治理状态

- 当前公开发布仍是 `v0.1-alpha`；当前 `origin/main` 比公开版本更新。
- E1 和 E2 已进入 `origin/main`，不等于已进入公开发布版本；本次同步不宣布 `v0.2-alpha`，也不创建新版本状态。
- Phase 1 Agent goal loop 治理流程已进入 `origin/main`。它是开发治理能力，不是用户产品功能，不应写入用户功能能力矩阵。

## 7. Frozen Directions

在“组织 → 理解 → 训练 → 复习”闭环完成前，以下方向不自动进入 Near-Term：

- 新题型；
- 更多 LLM provider；
- 通用 RAG Chat；
- 向量数据库；
- OCR；
- 跨文档自动融合；
- 完整知识图谱；
- 通用 Wiki 编辑器；
- 复杂 FSRS；
- 通用 AI 聊天。

这些方向不是永久禁止，但必须单独证明能够改善核心循环。

## 8. Source of Truth

| 内容 | 权威文档 |
| --- | --- |
| 长期产品定位、用户、原则与愿景 | [`PRODUCT_CHARTER.md`](PRODUCT_CHARTER.md) |
| 学习决策语义、Evidence / Interpretation / Verification / Policy 边界 | [`LEARNING_MODEL_V1.md`](LEARNING_MODEL_V1.md) |\n| 用户旅程、产品行为、下一验证范围与指标 | [`PRD.md`](PRD.md) |
| 当前代码能力、发布边界与产品缺口 | 本文 |
| Agent 开发与审查流程 | [`DEVELOPMENT_LOOP.md`](DEVELOPMENT_LOOP.md) |
| 当前阶段顺序与阶段状态 | [`ACTIVE_DEVELOPMENT_ROADMAP.md`](ACTIVE_DEVELOPMENT_ROADMAP.md) |
| 当前 API 行为 | FastAPI 路由、请求/响应模型、相关 service / repository 实现和 API 测试；入口见 [`backend/app/main.py`](../backend/app/main.py)、[`backend/app/api/router.py`](../backend/app/api/router.py) 与 [`backend/tests`](../backend/tests) |
| 部分历史 API 契约 | [`API_CONTRACT.md`](API_CONTRACT.md)；尚未完整同步当前真实 API，不得独立作为当前接口实现依据 |
| 测试、构建和发布门禁 | [`TEST_GATE.md`](TEST_GATE.md) |
| 历史版本产品定义 | [`archive/PRD_V0_1_ALPHA.md`](archive/PRD_V0_1_ALPHA.md) 与 Release 文档 |
| 历史前端设计与开发计划快照 | [`FRONTEND_SPEC.md`](FRONTEND_SPEC.md)、[`DESIGN.md`](DESIGN.md)、[`DEV_PLAN.md`](DEV_PLAN.md)；不是当前产品定位、范围或页面职责的 canonical 来源 |

README 面向首次访问者提供概览和入口，不替代上述权威文档。历史决策保留在 [`DECISIONS.md`](DECISIONS.md)，旧条目不因后续决策自动变成当前事实。

`FRONTEND_SPEC.md`、`DESIGN.md` 与 `DEV_PLAN.md` 保留早期实现历史；其中的旧能力描述不代表当前代码事实。产品方向冲突时，以 `PRODUCT_CHARTER.md`、`LEARNING_MODEL_V1.md` 与 `PRD.md` 为准；当前实现事实仍以本文经审计的基线为准。
