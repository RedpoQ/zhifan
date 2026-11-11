# 技术与产品决策记录

## 2026-06-05：v0.1-alpha 聚焦单个文本型 PDF 学习闭环

决定：

- 当前只支持单个文本型 PDF
- 目标是最小学习闭环
- 不把产品做成通用资料聊天工具

原因：

- 第一版必须先验证训练闭环
- 输入范围过大只会拖慢闭环验证

## 2026-06-17：P1 输入范围扩展至 PDF / Markdown / PPTX

决定：

- P1 输入范围从"单个文本型 PDF"扩展为"单个文本型 PDF / Markdown / PPTX"
- 支持格式：.pdf、.md、.markdown、.pptx
- 不支持格式：旧版 .ppt（提示转换为 .pptx）、OCR、LibreOffice、向量检索、FSRS、知识图谱
- Markdown fenced code block 处理：去掉围栏符号，保留内部代码文本
- API 契约不变，仅扩展 parser 层

原因：

- Markdown 和 PPTX 是常见学习资料格式，用户有真实需求
- 扩展 parser 层不影响现有学习闭环链路
- 旧版 .ppt 不做转换支持，明确提示用户自行转换

## 2026-06-06：规则法先落地，LLM 后接入

决定：

- 先用规则法生成 LearningUnit
- 先用规则法生成 Question
- 先用规则法判定 AnswerAttempt
- LLM 放到下一阶段接入

原因：

- 当前优先目标是打通真实数据链路
- 没有稳定链路时，先接 LLM 只会放大问题

## 2026-06-15：题目生成口径收敛为规则模板基础回忆题

决定：

- v0.1-alpha / P1 当前题目统一表述为“基于资料原文与规则模板生成的基础回忆题”
- 题目生成链路统一写为 `PDF 文本 → chunks → LearningUnit → keyPoints / difficulties → 规则模板基础回忆题 → AnswerAttempt → WeaknessItem`
- 明确当前题目不依赖 DeepSeek / LLM
- 明确当前题目不代表成熟智能出题系统
- 明确当前题目主要用于验证 `LearningUnit → Question → AnswerAttempt → WeaknessItem` 主链路

原因：

- 当前真实实现是规则模板链路，不是智能出题链路
- 如果只写“短答 / 回忆题”，仍容易让人误读为已经具备更成熟的题目生成能力
- 文档口径必须服务于真实范围控制，避免把 P2 方向写成 P1 已有能力

## 2026-06-15：本地开发端口统一为 backend 8010 / frontend 5173

决定：

- backend 默认本地启动端口统一为 `8010`
- frontend 默认本地访问端口统一为 `5173`
- 不再把 `8000` 写成本项目推荐启动端口

原因：

- 当前前后端联调与文档验收都已统一按 `8010 / 5173` 运行
- 继续保留 `8000` 作为推荐端口会制造无效排障和文档歧义

## 2026-06-06：`source_refs` 必须可回溯到 chunk

决定：

所有学习闭环对象的出处都应落到：

- `chunkId`
- `page`
- `excerpt`

原因：

- 原文依据必须可验证
- 后续不论规则法还是 LLM，都要共享统一出处结构

## 2026-06-10：学习工作台必须以 LearningUnit 为中心

决定：

- 中间区域承载当前学习单元
- 右侧承载训练与反馈
- 自由问答只能作为辅助能力

原因：

- 否则产品会回退成资料问答工具

## 2026-06-11：document metadata API 补齐为 P0

决定：

优先补齐：

- `GET /api/documents`
- `GET /api/documents/{documentId}`

并要求前端各页从 URL `documentId` 恢复真实上下文。

原因：

- 学习页、分析页、未掌握点页必须绑定真实资料
- 没有 metadata API，前端只能依赖本地 session 或 demo 数据

## 2026-06-11：document context 恢复优先级高于继续扩功能

决定：

先修：

- AnalysisPage metadata 恢复
- StudyWorkbenchPage metadata 恢复
- WeaknessPage 路由支持
- WeaknessDetailPage 回退逻辑
- Sidebar / TopNav 路由联动

再做下一阶段功能。

原因：

- 上下文错乱会直接破坏学习闭环可信度
- 在上下文不稳定时继续接新能力，会造成更多假状态

## 2026-06-11：DeepSeek 进入 P2，不进入当前文档口径的“已完成”

决定：

- DeepSeek 相关能力只写为下一阶段
- 当前文档必须明确：尚未接入可用产品流程

原因：

- 仓库现阶段的主价值在真实规则法闭环
- 不能把“有类名 / 有草稿能力”写成“产品已支持”

## 2026-06-11：复杂解析与向量检索只保留为候选

决定：

以下仅作为候选，不进入当前版本：

- RAG-Anything
- turbovec
- MinerU
- Docling
- FSRS

原因：

- 当前版本仍在验证学习工作台与最小训练闭环
- 提前接入会让系统复杂度失控

## 2026-06-11：训练层级与进度文案

决定：

- 训练层级为 Document → LearningUnit → Question → AnswerAttempt → WeaknessItem
- 一轮训练只围绕当前 LearningUnit 抽取题
- 进度文案"本轮 3 / 5"指的是当前训练轮次的第 3 题、共 5 题
- 不要把"3 / 5"解释为整份 PDF 的全部题数

原因：

- 用户需要知道自己在当前单元的进度，而不是整份文档的全局进度
- 全局进度在一轮训练中没有可操作意义

## 2026-06-11：最后一题显示"完成本轮"

决定：

- 如果当前题不是本轮最后一题：提交后主操作是"下一题"
- 如果当前题是本轮最后一题：提交后不显示"下一题"，主操作改为"完成本轮"
- 完成后可引导：查看复习队列、返回学习地图、继续下一个单元
- 但主按钮只能是"完成本轮"

原因：

- 最后一题再显示"下一题"会误导用户
- "完成本轮"明确标识一轮训练结束
- 引导选项帮助用户决定下一步，但不替用户决定

## 2026-06-11：学习记录 P1 隐藏

决定：

- P1 暂不显示学习记录入口

原因：

- 当前后端没有 AnswerAttempt 历史查询 API
- 没有数据支撑的页面只会做成空壳
- 等后续补充历史作答查询接口后，再加入学习记录页面

## 2026-06-11：题型目标与当前真实链路分离

决定：

- P1 文档中区分"目标题型结构"和"当前真实链路"
- 当前后端 Question 仍主要生成短答 / 回忆题
- 不要求 P1 实现真实多题型后端生成
- 不改 schema
- P1 前端可预留 QuestionRenderer，默认渲染短答 / 回忆题
- 后续题型目标：概念判断题、单选题、概念理解题、应用迁移题、依据追溯题

原因：

- 前端结构预留可以减少后续重构成本
- 但不能在文档中承诺这些题型已经全部真实生成

## 2026-06-11：StudyWorkbenchPage 只负责当前训练

决定：

- StudyWorkbenchPage 是当前学习单元的一轮主动训练页面
- 不是资料 dashboard
- 不是普通文档问答页
- 答题前隐藏提示、依据、未掌握点，避免泄露线索
- "查看全部单元"和"返回学习地图"职责分离

原因：

- 主动回忆训练需要先让用户自己提取知识
- 提前看到线索会破坏训练效果
- 页面职责单一才能保证训练体验

## 2026-06-12：学习流程分为四个明确页面

决定：

- 学习流程分为资料中心、学习地图、学习工作台、复习队列
- 资料中心负责上传资料、展示解析状态、展示最近资料、进入学习地图或开始学习
- 学习地图负责单元导学、重难点、易错点、原文范围、学习路径、进入训练
- 学习工作台只负责当前单元主动训练：题目、作答、反馈、依据、未掌握点、下一题 / 完成本轮
- 复习队列负责未掌握点复习，不是简单错题列表

原因：

- 页面职责单一才能保证用户体验
- 资料中心不应该出现训练页元素（本轮进度、当前单元、返回学习地图等）
- 学习工作台不应该大面积展示核心要点、难点提醒、完整单元导学说明

## 2026-06-12：单元导学属于学习地图，不属于学习工作台

决定：

- 学习地图承载单元导学、重难点、易错点、原文范围
- 学习工作台只做当前单元训练，不展示大段核心要点 / 难点提醒
- 学习化说明：P1 可先使用规则提取 / 原文片段 / 基础结构化说明，P2 再接入 LLM 生成更自然的同源改写导学内容

原因：

- 学习地图是"训练前准备"，学习工作台是"训练中执行"
- 把导学内容塞进工作台会干扰训练流程
- P1 先用规则法打通链路，P2 再用 LLM 提升质量

## 2026-06-12：最后单元完成后进入全资料完成页，不自动进入复习队列

决定：

- 最后一个单元完成后，不要自动进入复习队列
- 应该进入本资料学习完成页
- 该页面显示：已完成学习单元数量、已完成题目数量、新增未掌握点数量、掌握较好的单元、需要复习的单元、建议下一步
- 如果有未掌握点：主按钮"开始复习队列"，次按钮"返回学习地图""重新训练薄弱单元"
- 如果没有明显未掌握点：主按钮"返回学习地图"，次按钮"上传新资料""再来一轮巩固训练"

原因：

- 自动跳转复习队列会打断学习主线
- 全资料完成页让用户了解整体学习情况
- 用户应该自主选择下一步：复习、返回学习地图、或再训练

## 2026-06-12：四类题型是目标规划，P1 真实链路仍以短答 / 回忆题为主

决定：

- 理想题型分为四类：概念判断题、单选题、概念理解题、应用迁移题
- 但当前 P1 真实链路不要强行实现完整多题型后端
- P1 默认真实链路仍以短答 / 回忆题为主
- QuestionRenderer 可以预留多题型结构
- 完整多题型生成、选项字段、判断题字段、应用题场景字段放到 P2
- 不要在 P1 前端硬造后端不存在的数据

原因：

- 前端结构预留可以减少后续重构成本
- 但不能在 P1 前端硬造后端不存在的数据
- P1 先验证短答 / 回忆题的训练效果，P2 再扩展题型

## 2026-06-14：学习地图定义与分期

决定：

- 学习地图 = 章节分组结构 + 学习单元路径 + 核心概念摘要 + 重难点摘要 + 学习状态 + 优先处理提示 + 训练入口
- 学习地图不是资料中心的重复列表、普通章节目录、完整 Obsidian 知识图谱、复杂毛球图
- P1 学习地图主对象是 LearningUnit / 学习单元
- P1 做路径式学习地图：章节折叠、学习单元节点、学习状态、核心概念摘要、重难点摘要、未掌握点数量、source_refs、进入训练、结构视图 / 优先处理视图
- P2 做单文档知识点图谱：Concept 节点、ConceptRelation 边、薄弱知识点高亮
- P3 做跨文档 Obsidian 式知识网络：多文档概念合并、跨资料知识点连接、全局知识网络

原因：

- P1 先让用户理解资料结构并知道下一步学哪里
- 复杂知识图谱会分散用户注意力，不适合初版验证
- 分期推进可以逐步验证用户需求

## 2026-06-14：复习队列定义与弱调度规则

决定：

- 复习队列 = 基于未掌握点、前置知识、难度层级和学习进度生成的优先处理队列
- 复习队列不是错题本、未掌握点列表、学习记录、任务管理器、后台 dashboard
- 一句话解释：复习队列不是"错题堆"，而是"把用户拉回合理难度曲线的学习调度器"
- P1 做可解释的弱调度，不做复杂算法
- P1 排序基于明确事实：是否存在 WeaknessItem、是否来自当前学习中单元、是否重复错误、是否属于前序学习单元、是否影响后续学习、任务优先级、难度层级、source_refs 是否存在
- 推荐排序规则：1. 前置缺口/阻塞后续 2. 反复错误 3. 当前学习中单元未掌握点 4. 高难度但必要重难点 5. 普通未掌握点 6. 已复习但到期回顾
- P1 不做：完整 FSRS、完整知识图谱调度、LLM 实时推荐、主观心理推断、个性化最优路径

原因：

- 弱调度基于明确事实，可解释、可调试、可预测
- 复杂算法在没有足够数据时效果不佳
- 用户需要理解"为什么先补这个"

## 2026-06-14：复习任务类型

决定：

- 复习队列包含 5 类复习任务：补前置、重学概念、纠正误区、重新练习、间隔复习
- 补前置 = 当前错误来自更基础的知识缺口
- 重学概念 = 概念理解不稳定，需要回到原文
- 纠正误区 = 用户形成了错误理解
- 重新练习 = 缺口已定位，需要再次训练
- 间隔复习 = 曾经掌握，需要防止遗忘
- 复习队列不是简单错题列表，而是可执行的学习修复任务队列

原因：

- 不同类型的未掌握点需要不同的修复策略
- 简单错题列表无法指导用户下一步行动
- 可执行的任务类型让用户知道"该怎么做"

## 2026-06-14：难度层级与降阶策略

决定：

- 难度层级：L1 概念识别、L2 规则复述/概念辨析、L3 直接应用、L4 条件判断、L5 综合迁移
- 降阶原则：错了高难任务时，不一定继续推同类高难题，而是降到可修复层级
- 降阶示例：L5 综合迁移错 → 降到 L4 条件判断 → 仍错，降到 L2 规则复述 → 仍错，降到 L1 概念识别

原因：

- 高难度错误可能来自更基础的知识缺口
- 继续推高难题会让用户挫败
- 降阶可以定位真正的缺口并修复

## 2026-06-14：前置知识与阻塞后续

决定：

- 核心概念：前置缺口、阻塞后续、影响范围、建议降阶
- P1 前置关系先做弱版本：同一资料中前序 LearningUnit 可视作弱前置、当前单元未完成则后续单元不建议优先、前序单元存在未掌握点则提高优先级
- P2 / P3 再做正式 ConceptRelation
- 避免在 P1 文档中承诺复杂知识图谱能力

原因：

- 弱前置关系基于文档结构，不需要复杂知识图谱
- 用户需要知道"为什么先学这个"
- 复杂知识图谱需要大量数据和算法支持

## 2026-06-14：作答行为信号替代心理推断

决定：

- 禁止使用主观心理推断类文案；统一使用"作答行为信号"与可观测行为描述
- 可记录的行为信号：作答耗时、是否跳过、是否打开提示、是否多次修改、是否提交空答案、是否回答过短、是否连续答错同类题
- P1 不做复杂行为分析，P2 可以预留 AttemptSignals
- 文案必须中性：本题作答耗时较长、多次修改答案、打开过提示、跳过本题

原因：

- 心理推断不准确且可能让用户不适
- 行为信号是客观事实，可记录、可分析
- 中性文案避免对用户造成压力

## 2026-06-14：LLM 与规则系统分工

决定：

- 不是所有学习调度都交给 LLM
- 系统分工：规则系统负责事实与排序，LLM 负责语义解释与生成
- 不需要 LLM 的部分：答题是否正确、是否跳过、作答耗时、是否存在 WeaknessItem、是否完成本轮、历史错误次数、优先级排序基础规则
- 适合 LLM 的部分：错误归因、未掌握点提取、核心概念提取、重难点摘要、缺失前置概念判断、推荐原因生成、降阶练习题生成
- P1 仍然明确：不接 DeepSeek / LLM 实时能力、不接 OCR、不接向量搜索、不接 RAG
- 但 PRD 应预留 P2 方向

原因：

- 规则系统处理事实更可靠、更可预测
- LLM 处理语义更灵活、更自然
- 分工明确可以避免过度依赖 LLM

## 2026-07：知返产品定位收敛为本地优先的个人主动学习工作台

决定：

- 当前产品类别正式定义为“本地优先的个人主动学习工作台”
- 正式定位为“知返把已有学习资料整理成清晰、可追溯的学习单元，并通过理解、主动训练和复习行动帮助用户真正掌握”
- 核心循环统一为“组织 → 理解 → 训练 → 复习”
- Windows Desktop 是当前主要产品交付形态；React Web 主要服务本地开发和调试
- `LearningUnit` 保留为内部技术对象，“学习单元”是当前用户可见主术语，“知识页”是未来内容展示形态
- 个人学习 Wiki 是长期愿景，不代表当前已具备通用编辑、页面历史、双向链接、跨资料融合、多人协作或完整知识图谱
- Near-Term 只包括四项：P0 复习任务可执行、P0 复习后再次验证、P1 学习单元可读、P1 无 Key 基础模式产品化
- 在核心闭环完成前，新题型、更多 LLM provider、通用 RAG Chat、向量数据库、OCR、跨文档自动融合、完整知识图谱、通用 Wiki 编辑器、复杂 FSRS 和通用 AI 聊天不自动进入 Near-Term
- 产品定位、当前代码范围和技术门禁分别由 `PRODUCT_CHARTER.md`、`PRD.md`、`CURRENT_PRODUCT_SCOPE.md` 及对应技术文档承载

原因：

- 当前真实主链已经能够组织资料、进行训练并产生薄弱点，但这还不等于完整主动学习闭环
- 当前主要产品缺口是薄弱点尚未稳定转化为可执行复习行动，复习后也缺少再次验证
- 继续优先增加 LLM、RAG、新题型或知识图谱会分散产品主线，无法替代用户实际完成复习的动作
- 将长期产品定义、当前代码范围和技术门禁分离，可以避免版本事实、产品愿景和实现计划互相覆盖

本条决策收敛当前产品方向；旧决策继续作为历史记录保留，不应脱离其时间和版本背景解释为当前事实。

## 2026-07-22：复习后再次验证采用原题、新 Attempt 与事务化状态更新

- E2 只允许 `awaiting_validation` ReviewTask 重新回答任务精确关联的原始 Question；关联损坏时明确报错，不静默换题。
- 每次验证创建新的 AnswerAttempt，并通过最小 `review_validation_attempts` 关联保留 ReviewTask、Attempt、幂等键和结果历史；不覆盖原错误 Attempt。
- ReviewTask 保存最新验证 Attempt、验证次数、结果和时间。正确进入 `validated`，其产品语义仅为“本轮验证通过”；其他结果回到 `pending` 并把错误追溯更新到新 Attempt。
- AnswerAttempt、验证历史、WeaknessItem 与 ReviewTask 状态在单个 `BEGIN IMMEDIATE` SQLite 事务内更新；相同幂等键可安全重放，不同输入复用 key 明确冲突。
- 验证题读取模型不返回答案、解释、rubric 或原文依据。依据追溯题在验证时不回显其选项文案，而要求用户独立写出支持依据；服务端仅以原题正确依据作验证专用的规则判分。链路不调用 LLM、不生成新题、不引入 FSRS、掌握度或间隔调度。


## 2026-10-04：Learning Model v1 进入 Design Freeze

决定：

- 知返长期学习决策主链冻结为：Goal → Objective → Evidence → Interpretation → Decision → Policy → Learning Action → New Evidence。
- Evidence Ledger 是能力历史的 source of truth；Current State / Warranted Claim / Verification Claim 均为可重算推断，不是第二套事实来源。
- Activity、Evidence 与 Verified Progress 必须分离；看完、完成、停留、confidence 等活动或自报信息不得自动升级 competence。
- Evidence Interpretation 保持 policy-neutral：只回答当前 Evidence 有资格支持什么 bounded claim，不读取 deadline、考试分值或当前可用时间来改写能力事实。
- Goal-aware Decision Analysis 与 Policy 单独处理“现在应该做什么”。
- Minimum Evidence Sync 只服务下一学习决策；Formal Verification 独立使用更严格的 claim-specific criterion。
- Verified / Stable / Transfer Verified 是 derived claims；历史 verification event 可以保留，但当前 claim 必须可重新计算。
- Policy 比较当前 Objective × Candidate Action 的边际目标价值，不采用永久 Objective priority 分数，也不把 Priority 等同于 Weakness。
- Allocation 与 Intervention 分层：Allocation 负责 SELECT / SWITCH / DEFER / STOP；Intervention 负责 BUILD / DIAGNOSE / VERIFY / MAINTAIN。
- Review due 只提高候选价值，不拥有调度最高权威；STOP / DEFER 是合法输出。
- 同类 intervention 连续没有产生预期 Evidence 时，Policy 必须重新检查 prerequisite、Objective 粒度、task validity、difficulty 或原 attribution，而不是机械重复。
- Goal-relevant、长期缺少 Evidence 的 Objective 允许 bounded exploration，避免 recommendation feedback loop 只围绕已知弱点自我强化。
- Objective / prerequisite 结构是 versioned、revisable model，不是永久心理事实。
- V1 采用 Hybrid Evidence Adapter：small Construct Contract layer + Domain realization + Objective-specific criterion + shared Evidence kernel。
- V1 Construct starting set 为 Retrieval / Access、Comprehension & Discrimination、Procedural Execution、Application / Integrated Problem Solving、Production / Construction、Argumentation / Evaluation；它不是永久认知 ontology。
- AI 架构原则升级为“LLM 编译，算法运行，Agent 协调”。LLM 可以提出语义候选，但不得直接写 learner-state truth 或拥有 runtime Policy。
- Product Charter、Learning Model、PRD 形成三层 canonical product documentation；Current Product Scope 继续只记录实现事实。

Design Freeze 的含义：

- **冻结语义与职责边界**，用于下一轮产品验证和代码架构审计；
- **不冻结经验参数**，包括 heuristic 排序、probe 数量、Construct 数量、Objective 粒度、spacing 算法、verification threshold、UI、统计 learner model 和具体 Exam / Mastery 参数；
- 若真实使用出现系统性 false mastery、false remediation、poor allocation、重要 domain 无法表达，或更简单模型能产生同等/更好决策，可以 reopen。

原因：

- 当前 Evidence、Interpretation、Verification、Policy 的职责已经经过第一性原理讨论、跨领域研究和反例压力测试；继续增加 learner labels 的边际价值较低。
- 产品需要从“文档/题目/薄弱点链路”升级为能够跨学习场景维护 Goal、Evidence 与 Next Action 连续性的学习决策系统。
- 冻结概念边界后，下一步应先让当前代码接受 KEEP / ADAPT / NEW / REMOVE 的只读架构审计，再决定最小迁移，不应直接重写实现。
- 该模型包含 research-backed measurement principles、domain-dependent learning-science directions 和 Zhifan engineering heuristics；它不是关于人类认知结构的最终科学理论。

当本条与 2026 年 6–7 月关于 Document → LearningUnit → Question → AnswerAttempt → WeaknessItem、固定复习队列排序或页面职责的历史决策发生产品语义冲突时，本条作为当前产品模型优先；旧条目继续保留为当时实现背景与历史记录。

## 2026-11-02：ReviewTask 重开由 Review 领域决策，作答域只提供事实

决定：

- `answer_service` 只写 `answer_attempts` / `weakness_items` 事实并返回 `result`、`attemptId`、`weaknessItemId`；不直接写 `review_tasks`。
- 重开规则收敛到 Review 领域单一入口 `review_task_service.sync_review_task_evidence_in_connection`，由纯函数 `reconcile_decision(current_status, observed_result)` 判定：只有失败观察（`wrong`/`partial`）且 `current_status == "validated"` 才翻回 `pending`，其余状态保留，`correct`/`unknown` 不改变状态。
- 该入口不自带 `BEGIN`/`COMMIT`/`ROLLBACK`，必须运行在调用方事务内。
- 任务创建也归该入口：失败写事件（`wrong`/`partial` 作答）在同一事务内创建 WeaknessItem 所属的 ReviewTask，不再依赖 GET 惰性物化。
- 历史 WeaknessItem 由启动时的幂等 reconcile（`reconcile_all_review_tasks`）补齐；它只补新建，不重写已有任务，也不为已被 superseded 的 revision 建任务。
- `GET /api/documents/{id}/review-tasks` 是纯读：列表与其前置文档存在性检查都使用只读连接（`database.get_readonly_connection`，`mode=ro`），不创建任务、不改写任何行，数据库文件缺失时直接失败而不是隐式建库。
- 任务插入失败不等于“没有任务”：`ensure_review_task_for_weakness_in_connection` 只在重新查询确实读到该 WeaknessItem 的任务时把 `IntegrityError` 视为并发唯一约束竞态；否则原样抛出并回滚调用方事务。reconcile 同样不吞真实插入错误。

原因：

- 重开与创建都是复习生命周期语义，不是作答判定语义；规则留在作答域会让作答服务承担第二个领域的状态所有权。
- 规则以 SQL `CASE` 内联在存储层时无法单测、无法给出原因码，也无法区分“未观察”和“保留状态”。
- 创建跟随失败写事件，保证学习者不需要额外一次列表读取就拥有可执行任务，且与 Attempt/Weakness 同事务回滚。
- GET 写库会使读接口变成写入者，并在旧 revision 上产生隐式补建；把修复显式化为启动 reconcile 后，读路径无副作用且可幂等重跑。

## 2026-11-03：Desktop 业务通信改为 Tauri IPC + stdio，取消本地 HTTP

决定：

- 正式 Windows Desktop 不再启动 uvicorn，不绑定任何业务 TCP 端口。
- 链路固定为：React → Tauri command → Rust → stdio NDJSON → Python worker → httpx `ASGITransport` → FastAPI app。
- Rust 只负责进程、关联、超时、取消与大小限制，不复制任何业务规则；Python worker 不感知 Tauri；FastAPI 应用不感知传输。
- 浏览器开发环境继续使用 HTTP adapter，业务语义与 IPC 必须一致。
- 协议细节见 `docs/DESKTOP_IPC_PROTOCOL.md`（V1 已冻结）。

原因：

- 现有业务通道建在 localhost TCP 上，端口既是攻击面，也是当前最常见的启动失败来源（占用、防火墙、IPv6 解析差异）。把 8010 换成随机端口只是隐藏了端口，没有取消监听。
- Rust 侧的 spawn 已经建立 stdin/stdout 管道，stdio 不需要 named pipe、不需要新依赖，Windows 打包与子进程清理路径最短。
- 复用 `httpx.ASGITransport` 让路由、依赖注入、Pydantic 校验、异常处理器与错误码零复制；Rust 逐条重写路由会把业务规则变成第二份实现，直接违反 Architecture Contract 的单一所有者原则。
- 文件上传改为传字节而非传路径：WebView2 的 `File` 对象本来就没有真实路径，传字节同时消灭了路径穿越面。
- 拒绝的方案：随机端口（仍在监听 TCP）；named pipe（Windows 可行，但多一层 ACL 与生命周期，收益不足）；Rust 内嵌 Python（打包与崩溃隔离代价更大）。


## 2026-11-06：统一主线产品与文档入口

用户本轮要求治理 GitHub 主线，覆盖开发、文档和产品形态。本次从 docs/learning-agent-prd-20261105@1299e09 提取 PRD 文档，不整体合入其旧前端快照。

- 产品方向以统一学习 Agent 与可直接操作的工作台并存为基线；产品内学习及产品外记录都保留。
- 记录用户已选择的先学习再逐步规划、参考 Obsidian 分区布局；具体侧栏/专注视图/OpenUI 场景继续标未决。
- main 是当前集成基线；旧 R1 宪章、任务快照、alpha 计划和早期 UI 文档保留历史，不覆盖当前任务或现行检查/审查规则。
- 正式 Desktop 已是 stdio IPC；更正 uvicorn、端口注入、凭据和发布资产的过时描述。
- 市场调研提出的示例体验、内容导出、分享、渠道与话术仍是建议，未升级为全部已批准 P0。
- R1-005/R1-014 未决语义不因本次治理解除；不删除分支、不发布、不改依赖/业务代码/数据库/版本号。

证据范围与后续处理见 [主线盘点](reports/MAINLINE_ALIGNMENT_2026-11-06.md)。本次检查结果在 PR 中按真实执行登记；历史测试数字不改写。

## 2026-11-05：Desktop V1 A 波次契约决策（W0）

决定：

- **工作区快照存 SQLite**，由 W1 增表；单窗口单 workspace，`workspaceId` 由后端生成。`localStorage` 仍只由 `document-session.ts` 独占，工作区不新增第二个 localStorage 所有者。前端以 `SnapshotPort` 接口隔离实现。
- **ContentRef 增加 `reading` 成员**（`{kind:reading, documentId, unitId, contentRevisionId?}`）。旧路由 `/read/:documentId/:unitId` 需要一个稳定内容身份，`document` 无法定位单元；`document` 成员保持不含 unit。
- **R1-014 采纳实施计划 §6.2 的推荐**：failed 资料可在新 tab 打开并显示错误；原有效活动 A 的阅读位置与活动身份不变；“继续学习”仍指向最近可恢复的有效活动。实现落地前 backlog 状态不变，不提前标 DONE。
- **迁移采用增量版本表，不重写既有补丁**：保留 `schema.sql` 与 `_migrate_existing_database` 的幂等结构探测；新增 `schema_migrations`，现有结构在首次运行标记为 `0001_baseline`；新步骤放 `app/storage/migrations/`，每步单事务、提交前 `foreign_key_check`。这样新步骤有顺序与已执行事实，又不要求一次性重构历史补丁。
- **新表 DDL 归 W1，领域 repository 归各领域**：W1 只写 `schema.sql`、迁移步骤、活动/观察/外部记录 repository 与共享原语，避免两个 owner 改同一文件。
- **OpenUI 先自研 catalog 与 artifact 契约**；官方 `@openuidev/react-lang` renderer 待依赖 ADR 与 Windows 实测，不在本轮安装。
- **PDF 原件视图本轮不做**：先交付提取正文视图与页号/引用跳转；原件依赖、后端二进制端点与传输通道另立授权切片。IPC 协议 V1 保持冻结。
- **布局上限是参数不是产品约束**：默认最多 4 个可见 pane，记为实现参数，可由用户配置调整。
- **旧 `current-document` 会话只保留在 LegacyRouteAdapter**；新工作区视图按 ContentRef 读取，不依赖全局“当前资料”。该边界在 W3 落地时同步写入 Architecture Contract §2.2。
- **本轮不启用 WAL、不改默认数据目录**；打包数据目录策略留到 Windows 候选阶段统一处理。

共享类型、错误码与文件所有权见 `docs/architecture/DESKTOP_V1_CONTRACTS.md`。

原因：

- 现有迁移补丁已经被真实旧库与测试覆盖，重写会同时引入历史数据与启动失败两类风险；版本表只解决“新步骤的顺序与已执行事实”，代价最小。
- 工作区需要重启恢复与版本降级，`localStorage` 不满足一致性；但它的写权限必须保持单一，所以新存储必须走 SQLite。
- R1-014 与 ContentRef 的选择直接决定多 tab 是否会把 failed 资料覆盖到有效活动上，必须先冻结再实现。

替代方案：

- 迁移整体重写为单一版本化框架：收益是概念统一，代价是重放全部历史补丁、重新验证旧库迁移，本轮否决。
- 工作区快照放 `localStorage`：实现快，但无法参与备份/恢复，也会制造第二个 localStorage 所有者，否决。

## 2026-11-05：复习域新旧链路兼容（R1-005）

决定（W6 草案经 W0 收编）：

- 旧 `review_tasks` 的两种形态**显式保留**，只在新视图层给出稳定标签 `legacy_weakness`（`weakness_item_id IS NOT NULL`）与 `legacy_recall`（`weakness_item_id IS NULL`）；不新增状态枚举、不迁移历史行。
- 真实身份是旧 `review_task_id`，不生成影子 ID；列表是只读联合投影，旧分支只 `SELECT`，不复制状态列。
- 旧任务的开始/完成/验证仍调用 `review_task_service` / `recall_service` 既有入口；投影不提供任何“把旧任务变成新会话”的写接口。
- `completed ≠ mastered`：新 `review_sessions.state = completed` 只表示本次活动结束，不写弱点或旧任务状态，`mastery` / `capabilityConclusion` 恒为 null。
- 旧 `validated` 渲染为 `verification.scope = "this_round"`、`mastery = null`，界面沿用“本轮验证通过”，禁止“已掌握”。
- `review_schedules` 只回答“何时再检查”，不做掌握判定，不引入 FSRS 或固定掌握率；`due_at` 未知为 null。
- 新会话的提示/回答只落 `user_report` / `app_observed` / `model_inference`；自评永不写成 `app_observed` 的正确性结论。

原因：旧链路已经是“双形态单表 + 单一状态机”，重写枚举会同时破坏历史 Attempt 可解释性、弱点驱动重开语义和 recall 型“不做语义判定”的诚实边界。

替代方案：把所有旧任务迁移成新会话状态枚举——被否决，等于用展示层目标改写历史事实与既有验证合同。

`R1_BACKLOG.yaml` 的 R1-005 状态在集成验收完成前保持 BLOCKED，不在本条目中提前标 DONE。

## 2026-11-08：`reconfirm_required` 由显式确认端点消解（新增 `POST /api/goals/{goal_id}/completion-confirmation`）

决定：

- 新增 additive 端点 `POST /api/goals/{goal_id}/completion-confirmation`：目标处于 `completed` 时，把**当前最新 intent version** 追加为一条完成确认（`confirmation_no` 递增）。既有 `change_lifecycle` 的返回值语义与 `completed → completed = UNCHANGED` 分支不变；不改 lifecycle 枚举、不改 `ALLOWED_LIFECYCLE_TRANSITIONS`、不改 `m0013` 表结构。
- 确认绑定**整版 intent version**：任何产生新 intent version 的编辑（含只改名称/措辞）都会让派生状态回到 `reconfirm_required`，必须重新确认；不做名称豁免，也不引入"实质性变更"的语义分类。
- `expectedIntentVersionNo` **必填**（缺失 → 422，不写行）；与事务内当前版本不符 → 409。服务端**不得**自行选版，不得把用户没看过的版本写成用户断言。
- 判定优先级固定，身份判定先于前置校验：目标存在 → 状态为 `completed` → 「请求版本是否已有确认行」（是 → 200 `already_confirmed`，跳过后续校验）→ `expectedIntentVersionNo` → `expectedConfirmationNo`（若给出）→ 追加。这样响应丢失后的**原样重试**（携带已过期的 `expectedConfirmationNo`）不会被误报成 409。
- 幂等：同目标 + 同 intent version 重复请求不新增行，返回既有确认（确认 id / `confirmation_no` / `confirmed_at` 与首次一致）。正常路径靠同一 `BEGIN IMMEDIATE` 内的显式读取命中原有确认行；捕获唯一约束异常仅作兜底，且**只有** `UNIQUE(goal_id, intent_version_id)` 允许翻成 `already_confirmed`，`UNIQUE(goal_id, confirmation_no)`、复合 FK、`CHECK`、主键等失败一律保持失败并回滚（按 500 记录），锁等待超时不得伪装成「已经确认」。
- `unknown`（含 0013 迁移之前完成、零确认行的历史目标）允许用户**显式首次确认**：写 `confirmation_no = 1`，绑定当前最新 intent version，`confirmed_at` 为**现在**（不冒充旧完成时间）。读取路径与迁移路径仍然永不写入确认行、不回填、不推断。没有任何 intent version 的严格模型目标不允许确认（422，不写行），也不得为让请求成功而新建 intent version。
- `reconfirm_required` 不阻断 `completed → archived`，维持现状。
- 实现与验证的完整契约（①–⑪ 的输入 → 操作 → 预期、允许/禁止改动范围）记录在仓外草案 ADR（`~/Projects/zhifan-ux-handoff-20261107/ADR-reconfirm-required.md`，不入库，仅作追溯）；本条目不把该文件写成前置依赖。**本条决定已实施**：后端 `8a0646d`（判定顺序、异常白名单、`unknown` 显式首次确认、只读原语）与 `6ff0ddb`（目标不存在时 404 优先于参数校验），前端 `95de8af` / `27b4667`（按钮只在 `reconfirm_required` 出现、409 保持 pending 并重读、同 tick 单飞）。已按 `docs/REVIEW_POLICY.md` §6 做过一次高风险跨模型独立审查：两个 BLOCKER（后端 404 顺序、前端单飞用例空转）均已修复并复核。

原因：

- 决策前 `reconfirm_required` 是终态：`completed` 只能转 `archived`，`completed → completed` 走 `UNCHANGED` 不写确认行，而派生状态按「最新确认版本 == 当前 intent version」计算；改过完成条件的已完成目标因此没有任何路径回到 `confirmed`，界面上只能显示「需重新确认」而无动作可做。
- 选新端点而非复用 `change_lifecycle`：只增不改，既有端点承诺与所有既有调用方零影响；「状态转换」与「确认追加」两个决定点各自只有一个入口。
- `expectedIntentVersionNo` 必填：确认行 append-only、写入后不可撤销，服务端不能替用户选中他没看过的版本。
- 幂等先判身份：响应丢失属于正常网络事实，重试必须成功，否则用户会以为失败而重复操作。

代价：

- 改名或措辞修改也会要求重新确认，用户会觉得啰嗦；将来若要豁免，那是另一个决定，不在本条内。
- 客户端每次确认都必须先读到当前 intent version 号，否则只能得到 422/409。
- `reconfirm_required` 的目标仍可被归档，归档后历史冻结、不再有确认机会。
- 确认写入从"一个入口"变成"两个入口"（状态转换时的首次确认 + 显式追加），因此必须同一次改动内同步 `docs/architecture/DESKTOP_V1_CONTRACTS.md` §10.2（「唯一写入点」→「两个写入点 + 职责边界」，并保留 `UNCHANGED` 分支原样）、§10.3（去掉 `PENDING_APPROVAL` 与「尚未提供端点」）、§10.4（所有权补新端点），三处不得只改其一。

替代方案：

- B：复用 `change_lifecycle`（`HANDOVER.md` §2 的最小修法，约 10 行、不加路由）——被否决：会把 `completed → completed` 从 `UNCHANGED` 改成有条件 `APPLIED`，破坏既有公共端点语义与依赖它的断言，并让「完成」这一个动作同时兼管「确认」。
- C：保持终态、不做任何动作——被否决：风险最低但 `reconfirm_required` 永远是死路，三态中有一态成为只读陷阱。

## 2026-11-09：普通答题引入可选幂等键（旁表 `answer_attempt_idempotency`，migration `0014`）

决定：

- `POST /api/questions/{question_id}/answer` 接受可选 `idempotencyKey`。不带键 = 旧客户端，行为与之前完全一致（每次新 Attempt、不写旁表）。
- 键的作用域是 `(question_id, idempotency_key)`（复合主键），与 `recall_submissions`、`review_validation_attempts` 的既有作用域规则一致。理由：请求寻址的就是这道题；本产品没有用户身份（无 users 表、无鉴权），也没有落在答题路径上的持久会话（学习会话是前端状态），把这两个维度写进键只会得到常量或让跨重启重试失效。同一字符串键在不同题目下互不影响。
- `attempt_id` 一对一：`REFERENCES answer_attempts(id) ON DELETE RESTRICT ON UPDATE RESTRICT` + `UNIQUE`。Attempt 是 append-only 学习者事实，任何“映射还在、Attempt 没了”或级联删除都是缺陷，因此显式 RESTRICT；插入触发器额外拒绝“映射指向别的题目的 Attempt”，映射本身禁止 UPDATE（不可变）。
- 键与 fingerprint 由**客户端**生成并维护：一次提交内容（answer / answerPayload / action）对应一个键，重试复用同一个键；内容变了要换键。fingerprint = sha256 规范化 JSON，只含这三个客户端字段（`question_id` 已是键作用域的一半；时间戳、attempt id、题目 revision 属服务端派生，重试必然重算，不能参与）。
- 同键同 fingerprint → 返回首次结果（从已提交 Attempt 重建响应，包含 `weaknessItemId`，body 与首次一致），不新建行；同键异 fingerprint → 409 `IDEMPOTENCY_CONFLICT`。重放是读语义：不重跑 `sync_review_task_evidence_in_connection`，也不改变 Evidence 的口径。
- 事务：旁表行与 Attempt 在 `submit_answer` 的同一个 `BEGIN IMMEDIATE` 内写入（写点在 `submit_answer_in_connection`），任一失败整体回滚，不留孤儿 Attempt。Evidence / Interpretation 仍然只从 `answer_attempts` 只读重算，旁表不存结果，不是第二个事实源。
- 不回填：0014 之前产生的 Attempt 没有键（当时没有客户端会发），伪造映射等于编造请求身份；它们保持无映射，读取与重算行为不变。

原因：网络重试一次就会产生两条 Attempt，两条又各自被聚合进 supporting/counter evidence，重复计算学习者证据。

代价：只有会发键的客户端受保护；服务端不替客户端发明键（否则无法区分“重试”与“真的又答了一次”）。

替代方案：给 `answer_attempts` 加 `idempotency_key` 列——被否决：要么违反 append-only 事实表语义，要么在既有表上做 `ALTER`，且单列 `UNIQUE` 无法表达按题作用域。

## 2026-11-12：一级导航第一个标签定为「概览」

决定：

- 一级导航四项的显示文案是 **概览**、笔记、目标、复习；`frontend/src/lib/routes.ts` 的实现即为准。
- `docs/PRD.md` §5 与 `docs/UX_BASELINE.md` 表格里遗留的「概况」改为「概览」，与 `UX_BASELINE` 正文和实现一致。

原因：实现（`routes.ts` 的 `label: '概览'`）、`UX_BASELINE` 正文、以及所有既有前端测试都已经是「概览」，只有两处文档是孤例。为两处孤例反向修改实现与测试，收益为零而面更广。

替代方案：把实现和测试统一改成「概况」（分支 `fix/nav-label-gaikuang-20261109`、worktree `zhifan-nav-copy-20261110` 上做过一版，套到当前 main 有 2 处冲突）——被否决：它把「跟随两份文档中的一份」当成默认，反而要改代码、测试与快照，且需重新对齐 `UX_BASELINE` 正文。该工作未合入，其补丁只作为历史留存，不要重新捡起来。

边界：这条只决定**文案**。导航项的数量、顺序、路径与 active 判定（`lib/chrome/nav-selection.ts`）都不因此变化。
