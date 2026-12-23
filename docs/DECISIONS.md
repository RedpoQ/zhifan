# 技术与产品决策记录

更新：2026-12-16 追加 Python 注释禁令收窄决定；2026-12-15 追加双视角 AI 教练与动态主动性产品决定；2026-12-13 追加 #743 裁决（到期投影的所有者与线程作用域；当前题取作答前投影）；2026-11-22（文档治理：仅补阅读规则与一处被追问的旧决定标注；未改写任何历史条目）；2026-11-28 仅补 2026-11-12 条状态追问的裁决结果指针，历史条目正文仍未改写；2026-11-30 追加一条产品主线裁决（`ADR-ai-native-single-track`）；2026-12-04 追加一条存储锁模式裁决（#421 启用 WAL）；同日追加旧路由处置表（#159 收口）；2026-12-05 追加 #159 收口第二段：6 条裸别名路由直接删除（上表对应 6 行处置同步改为已删除）。

**怎么读**：本文件是追加式历史，**后条可以取代前条的结论**，但旧条原文不改写（要知道某条是否失效，往下找是否已有新条）。
更长的技术取舍另见 [decisions/](decisions/)（ADR）；单次实现细节留在 Git commit / PR，不进本文件。
每条至少应有：背景、要解决的问题、选项与取舍、是否被后续决定取代。**禁止事后补写当时没做的决定。**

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

> 已部分取代：其中**关于 Question 生成**的部分已被「2026-11：模型是硬要求」取代（规则题已删除）。
> LearningUnit 结构生成与 AnswerAttempt 判定的规则法仍然有效。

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
- **R1-014 采纳实施计划 §6.2 的推荐**：failed 资料可在新 tab 打开并显示错误；原有效活动 A 的阅读位置与活动身份不变；“继续学习”仍指向最近可恢复的有效活动。实现落地前 backlog 状态不变，不提前标 DONE。本条的上下文接线与预算现状见 [REVIEW_OWNERSHIP_2026-11-09](reports/REVIEW_OWNERSHIP_2026-11-09.md) §4（预算已落在后端 `learning_context`）。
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

本条目的所有权矩阵、冲突清单与逐条现状核对见 [REVIEW_OWNERSHIP_2026-11-09](reports/REVIEW_OWNERSHIP_2026-11-09.md)（核对基线 `12b77622`）。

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

> **状态追问（2026-11-22）**：本条的四项导航前提与当前 `main` 不一致（代码只有一个一级入口），
> 且开放 PR #135 提议取消四导航硬约束。本条保留原记录，不作废、不改写。
> **已裁决（2026-11-24）**：正式采纳单一学习线程入口，取消四项一级导航硬约束，见本文件 2026-11-24 条。
> `/` 打开后是今日学习台还是线程工作区，另见[文档地图](README.md) §7.2，仍未裁决。

决定：

- 一级导航四项的显示文案是 **概览**、笔记、目标、复习；`frontend/src/lib/routes.ts` 的实现即为准。
- `docs/PRD.md` §5 与 `docs/UX_BASELINE.md` 表格里遗留的「概况」改为「概览」，与 `UX_BASELINE` 正文和实现一致。

原因：实现（`routes.ts` 的 `label: '概览'`）、`UX_BASELINE` 正文、以及所有既有前端测试都已经是「概览」，只有两处文档是孤例。为两处孤例反向修改实现与测试，收益为零而面更广。

替代方案：把实现和测试统一改成「概况」（分支 `fix/nav-label-gaikuang-20261109`、worktree `zhifan-nav-copy-20261110` 上做过一版，套到当前 main 有 2 处冲突）——被否决：它把「跟随两份文档中的一份」当成默认，反而要改代码、测试与快照，且需重新对齐 `UX_BASELINE` 正文。该工作未合入，其补丁只作为历史留存，不要重新捡起来。

边界：这条只决定**文案**。导航项的数量、顺序、路径与 active 判定（`lib/chrome/nav-selection.ts`）都不因此变化。

## 2026-11-13：弱点复习队列停用（R1-005 方案 D 阶段 1）

决定：

- 弱点不再生成 `review_tasks` 行。答错仍然写 Attempt 与 WeaknessItem——那是产品保留的证据——但不再派生出可执行的复习任务。
- `sync_review_task_evidence_in_connection` 保留为显式空操作（返回 `reason="legacy_weakness_retired"`），让两个调用点把「队列已退役」写在原来写入的位置，而不是悄悄少一步。
- `ensure_review_task_for_weakness_in_connection`、`get_or_create_review_task`、`reconcile_review_tasks_for_document`、`reconcile_all_review_tasks` 全部改为只读；`reconcile` 恒返回 `created=0`，且不再于启动期调用。
- 历史 `legacy_weakness` 行（`weakness_item_id IS NOT NULL`）的 start / complete / validate 一律拒绝，API 返回 409 `LEGACY_WEAKNESS_READ_ONLY`。同一幂等键加同一载荷的验证重放仍返回已记录结果，异载荷仍冲突。
- `legacy_recall`（`weakness_item_id IS NULL`）完全不受影响，继续由 `recall_service` 拥有。
- `/weakness` 从「复习队列」改为「弱点」列表：读 `weakness-items`，卡片只提供「回看对应单元」，跳转不带 `reviewTaskId`。带 `reviewTaskId` 的旧深链接显示为历史只读视图。

与 2026-11-05 条目的关系：那条保留了双形态兼容，本条让其中一形态**停止生长**。这不是推翻，是收窄——`legacy_weakness` 从「可读写」变成「只读历史」，`legacy_recall` 不变。

原因：弱点队列是从 WeaknessItem 派生的待办外壳，`weakness_items` 自身已有 `review_status` / `review_count` / `last_reviewed_at`，并已有独立的 `GET /api/documents/{id}/weakness-items`。两套队列并存会让「本轮验证通过」与「本次复习活动完成」反复混淆，而后者不等于掌握是 `LEARNING_MODEL_V1` 的底线。

替代方案：按 ADR 的方案 B 拆表并保留双向兼容（`docs/decisions/R1-005-review-task-shape.md` 的推荐）——被产品否决：既然弱点队列本身是可以消失的一层，就不必为它设计长期共存契约。方案 A（一表兼容）与方案 C（迁移合并）都要求重新解释已落库的 `validated`，代价更高。

失效边界：本决定只停止**弱点侧**的队列。`review_sessions`、`review_schedules`、`recall_service` 与 `legacy_review_adapter` 的只读投影都不变。历史 `validated` / `validation_result` / `validated_at` 原样保留，不迁移、不回填。

`R1_BACKLOG.yaml` 的 R1-005 状态在观察期结束前保持 IN_PROGRESS；`validated` 的长期展示方式属于阶段 3，需要另一次产品决定。

阶段 1 之后复习域的写入边界见 [REVIEW_OWNERSHIP_2026-11-09](reports/REVIEW_OWNERSHIP_2026-11-09.md) §1.1、§2；学习事实的字段与迁移边界见 [ISSUE122_LEARNING_MODEL_V2_CONTRACT](reports/ISSUE122_LEARNING_MODEL_V2_CONTRACT.md)。

## 2026-11-13：Agent Provider 配置统一（ADR 方案 A / A2 两阶段，已接受）

决定：`agent_providers` 是 Provider 配置的唯一事实源；`agent_settings`（迁移 `0016`，单行 `id='agent'`）
存 `active_provider_id` 与一次性迁移标记。旧 `~/.zhifan/config.json` 的 `llm` 段降级为**迁移源 + 回滚备份**，
任何请求路径不再写它。完整论证见
[`decisions/ADR-provider-config-source-of-truth.md`](decisions/ADR-provider-config-source-of-truth.md)（状态：ACCEPTED）。

第一阶段（已完成，本次）：

- `GET /api/agent/capability` 的 `credential_configured` 改由 provider 侧判定（当前可解析 provider 的
  凭据引用存在且文件可读），并新增 `activeProviderId` / `selectionReady`；`reason` 增加
  `no_active_provider`，顺序 `no_runtime` → `no_profile` → `no_active_provider` → `no_credential`。
- `POST /api/agent/runs` 不传 `profileId` 时按「active → 唯一候选 → 明确拒绝」选择，不再取 `profiles[0]`；
  显式 `profileId` 只覆盖单次 run，不改变 active。`PUT /api/agent/active-provider` 是唯一写入口。
- 启动期（仅 desktop 分支）把旧 `llm` 一次性迁移成一条 provider，凭据复制到
  `agent-providers/<id>.json` 并重绑 target；幂等靠 `legacy_desktop_llm_migrated_at`，
  用户删光 provider 后重启**不会**复活旧 Key；旧文件不删不改。
- `/api/desktop/config*`：`llm` 读为投影；涉及 `llm` 的写返回 `409 llm_config_moved`；
  仅 `backend_port` 的写保留且逐字节保留 `llm` 段；兼容探针不持久化、默认目标为当前 provider。

第二阶段（未做，债务）：题目生成 / AI 回忆 / 资料问答仍经 `apply_saved_config_to_env()` 读旧 `llm`。
在此之前设置页必须分别标注「Agent 使用」与「其他 AI 功能仍使用旧设置」；旧写路径
（`save_config` / `update_llm_config` / `begin_connection_test` / `save_test_result`）已无请求路径可达，
随旧链在第二阶段删除。

原因：两条链各自定义「已配置」与「用哪个 provider」，用户看到两句互相矛盾的话；
多 provider 并存时实际路由由 id 字典序决定，不可解释也不可选。统一后 capability、run 路由与设置页
共用同一行事实。

替代方案：双源 OR（保留旧链为第二事实源）——被否决，OR 无法回答「哪把 Key 会被发送」；
以 desktop 配置为主、provider 表作投影——被否决，投影会破坏多 provider 与价格/用量归属。

## 2026-11-14：删除无消费者的 ReviewTask 队列文案所有权声明

决定：

- 删除 `frontend/src/lib/review-task-status.ts` 及其测试。删的是**一条过时的所有权声明**，不是把所有者迁移到别处：模块里的 `REVIEW_TASK_LABELS`、`REVIEW_TASK_STYLES`、`reviewTaskCta`、`reviewTaskAction` 在仓库内没有任何消费者。
- `docs/ARCHITECTURE_CONTRACT.md` 中把它登记为「队列状态文案」唯一所有者的表格行、§4.3 正例、§5 复用规则一并移除；§8 第 3 条改为「目前没有统一所有者」。
- `ReviewTaskStatus` 类型继续留在 `src/lib/api-types.ts`，API 仍然返回它。

原因：

- 判断依据是零消费者 + 没有队列卡片 UI：`rg REVIEW_TASK_LABELS|REVIEW_TASK_STYLES|reviewTaskCta|reviewTaskAction frontend/src` 只命中该模块自身与它的测试；可达性分析里它只有测试能到达。这个「所有者」今天没有实体，没有第二个实现可供指认。
- 继续保留会让后来者以为队列文案存在单一真源，而实际渲染在 `WeaknessDetailPage` 与 `StudyWorkbenchPage` 各自内联，反而更容易新增副本。

失效边界：本决定只删除前端展示副本，不触碰 ReviewTask 状态机（仍在 `app/services/review_task_service.py`）、E2 验证转换与资料身份判定。若将来需要统一的队列卡片，应按当时真实 UI 重新指定所有者，而不是恢复本模块。

## 2026-11：模型是硬要求（删除规则机械题 + 收拢「没有可用模型」的引导）

决定：出题只来自模型。删除 `question_service` 的本地规则题生成（`_build_rule_based_questions`、
`fallback_rule_only`）；「没有可用模型」只保留一个所有者（`services/model_access.py`，原因词表归
`services/agent/settings_service.py`）与一个码值 `MODEL_NOT_CONFIGURED` + `reason`；无模型时明确失败且
不写库，模型候选全不合格仍是 `422 CANDIDATES_REJECTED`。前端文案与入口只有一处
（`src/lib/model-guidance.ts`），在出题失败、`?mode=ai`、Agent 面板三处复用（资料问答 API 目前没有界面入口，等有界面再接）。完整论证见
[`decisions/ADR-model-is-required.md`](decisions/ADR-model-is-required.md)（状态：ACCEPTED）。

取代「2026-06-06：规则法先落地，LLM 后接入」中关于 Question 的那一半；LearningUnit 结构生成与
AnswerAttempt 判定的规则法不变，基础主动回忆（无 Key 合法能力）不变。

顺带完成 `ADR-provider-config-source-of-truth` 第二阶段的一小步：题目生成 / AI 任务 / 资料问答
改为从「当前选中的 provider」取端点与凭据（复用 `desktop_llm_projection.probe_target()`）；
仅当数据库里**完全没有 provider** 时才回落到环境变量客户端（迁移前安装 / 开发与 CI）。
存在 provider 却不可用时如实报 `no_profile` / `no_active_provider` / `no_credential`，
不会静默改用环境变量里的 Key。旧 `config.json` 的 `llm` 段不再是这些功能的读取源。

原因：旧规则题是假题——题干要求「用自己的话说明」，交互却是选项且标准答案就是概念词本身，
学习者点中即「答对」。它同样是配置缺失的伪装：设置页什么都没配也能拿到一批题。
四处不同的「没有模型」说法还让人去做修不好问题的那一步。

## 2026-11-14：Agent run 工具策略快照

决定：每个 run 在创建时冻结工具允许集；Dispatcher 是实际执行判定边界。HTTP 目前传入全 catalog 名称，缺省内部选择表示全部可用工具；DSH 当前不消费 `RuntimeStartRequest.tool_names`，该字段不是运行时门禁。策略拒绝使用 `tool_not_allowed` 错误码；该码不在冻结的桌面契约码表内，其 HTTP 400 映射由本批新增。

恢复时，启动对账将旧活动 run 收敛为 `interrupted` 并给出 `RUN_INTERRUPTED` 原因；快照随终态释放，不落库。完整语义与限制见 [`ADR-agent-tool-policy-snapshot.md`](decisions/ADR-agent-tool-policy-snapshot.md)。

原因：策略必须在运行开始时可解释且对同一 run 保持冻结，同时不能接管工具定义、授权或领域写入的所有权。当前无 HTTP 工具选择控件，也没有 DSH 对请求工具名的消费点；本决定明确记录这些实现边界。

失效边界：真实 DSH 执行仍由 `ActionDispatcher` 做策略二次判定；`RuntimeStartRequest.tool_names` 仅提供描述性列表。新增持久化或前端工具选择能力需另行决策。

## 2026-11-15：移除 MCP stdio 入口（含 trial launcher）

决定：删除 `backend/app/services/agent/mcp_stdio.py`（手写 JSON-RPC stdio 服务）、
`backend/scripts/trial_mcp_server.py`（trial launcher）与 `backend/tests/test_agent_mcp_stdio.py`；
`ToolCatalog.mcp_tool_schemas()` 一并移除（唯一用途是 MCP `tools/list` 序列化），
`backend/scripts/trial_dsh_real_run.py` 不再声明 `mcp-zhifan` 客户端。

原因：产品口径两次写明工作台 MCP 未接，这个入口只服务一次已归档的 trial，留着它等于要求每个新只读工具
在第二种传输下再证一遍同一套拒绝规则。

依据：本次审计确认产品代码零调用（`rg` 命中仅自身 docstring、trial launcher、测试）、无迁移、无 HTTP 路由、
`app/main.py` 与 `app/ipc_worker.py` 都不 spawn 它、前端与 Tauri 零引用；文档侧 `CURRENT_PRODUCT_SCOPE.md`、
`ACTIVE_DEVELOPMENT_ROADMAP.md`、`reference/REFERENCE_TODO.md` #7 与 `architecture/DESKTOP_V1_CONTRACTS.md`
已同步为「已移除」。

失效边界：重新引入 MCP 需要先做产品决定（是否随发布打包 DSH 运行时），并按
`docs/reference/REFERENCE_TODO.md` #7 的「先产品决定、再单 server 受限预热」重做；原 683 行测试固定的
「写工具在第二种传输下不可达」论证不会自动回来。历史 trial 取证
（`docs/reports/DSH_TRIAL_2026-11-13.md`）保留原文，只标注该入口已移除。

## 2026-11-15：工作区布局快照接线

决定：`AppShell` 实例化一次工作区持久化控制器（`frontend/src/components/layout/AppShell.tsx:168,491-510`）：
挂载时按服务端 revision 加载一次快照，结构变化去抖 800 ms 后带 `expectedRevision` 保存，冲突时保留本地布局并把
「保留本地布局 / 采用服务端布局」交给用户，保存失败可重试，`unavailable` 静默降级为纯本地
（`frontend/src/lib/workspace/workspace-persistence.ts:24,104-140,190-310`）；冲突与失败只在
`WorkspaceSyncStatus` 一处可见（`frontend/src/components/workspace-host/WorkspaceSyncStatus.tsx:41-90`）。

原因：W0 已决定快照存 SQLite 且 `SnapshotPort` 是远端唯一出口，但编排此前没有消费者，用户的布局在重启后无法恢复；
接线仍把全部编排留在 `lib/workspace/**`，壳只负责实例化，避免出现第二套保存/冲突规则。

依据：`docs/architecture/DESKTOP_V1_CONTRACTS.md` §2.1（快照只存布局，冲突返回 `REVISION_CONFLICT` 409）。

失效边界：本决定只接前端编排，不改快照格式、后端 workspace API 或布局参数的既有语义；`localStorage` 所有权不变
（仍只归 `document-session.ts`）。

## 2026-12-12：打开应用内备份恢复（#713 Owner 裁决）

决定：`POST /api/backups/{snapshotId}/restore` 从 `BACKUP_RESTORE_DISABLED`（501）改为可用；恢复实现归
`app/services/backup_restore_service.py`，`backup_service.restore_backup` 是入口。恢复必须满足：

- **显式确认**：请求体 `{"confirm": true}`，缺失或 false 返回 `400 BACKUP_CONFIRM_REQUIRED`，不碰任何文件；设置页逐行「恢复」先展开「恢复会覆盖当前数据」确认区，再点「确认恢复」才发请求。
- **独占**：恢复持有数据根维护锁（`backup_service.maintenance_lock`，线上与离线共用同一把锁/同一个错误码），并探测活跃 SQLite 写入（`409 BACKUP_WRITER_ACTIVE` / `409 BACKUP_BUSY`）；窗口内通过 `app/storage/write_gate.py` 拒绝普通写入（`409 BACKUP_MAINTENANCE_ACTIVE`），恢复前打开的可写连接对已替换数据库的提交也被拒绝（`409 DATABASE_REPLACED`），不会出现返回成功但被恢复覆盖的写入。
- **先校验再动**：清单、全部哈希、`integrity_check`、行 ↔ 目录一致性、外键、迁移版本（未知更高版本 `422 BACKUP_VERSION_INCOMPATIBLE`）都在改动数据根之前完成；核对有任何问题（`verified=false`，含 `BACKUP_DRIFT` / `BACKUP_UNKNOWN_DATA_ROOT` / `BACKUP_MISSING_SOURCE`）以 `422 BACKUP_UNVERIFIED` 拒绝且数据根不变；恢复中途失败按 `ROLLBACK.json` 回滚到恢复前状态，回滚不完时报告 `problems`/`residue`。
- **跨数据根可用**：恢复前在 staging 副本中按备份清单的 `dataRoot` → 目标数据根重写 `documents.file_path`（唯一允许的路径写入：`backup_repository.update_document_file_path`），旧源数据根删除或移走后资料正文/附件/笔记/复习排期仍可读。
- **异步/后台不做**：恢复只在显式 API 调用或离线 CLI 里发生，不在读路径、启动路径或后台任务里自动执行。

依据：issue #713 的 Owner 评论（2026-12-12）「把这功能打开」；`docs/API_CONTRACT.md` 的 `/api/backups` 小节；
`docs/ARCHITECTURE_CONTRACT.md` §6（读取路径不写库、跨资源写入先 staging 后原子发布）。

失效边界：不改备份格式、`backup_offline_scope` 的既有裁决或离线 CLI 的恢复语义（#837 披露的离线跨根路径限制仍在）；
不提供云备份/跨设备同步。L3 安装版真机验收待 Windows 舞台执行（`docs/CURRENT_PRODUCT_SCOPE.md` §8）。

## 2026-11-15：备份入口只开放创建 / 列出 / 查看，恢复仍禁用

决定：设置页「数据与备份」接 `POST /api/backups`、`GET /api/backups`、`GET /api/backups/{id}`（创建、列出、逐项核对）；
`POST /api/backups/{id}/restore` 不接 UI，后端在用户可见边界恒返回 501 `BACKUP_RESTORE_DISABLED`
（`frontend/src/components/settings/BackupsCard.tsx:18-30,254-256`、`frontend/src/pages/SettingsPage.tsx:110`、
`backend/app/api/backups.py:48-56`、`backend/app/services/backup_service.py:101-108,844-856`）。

原因：恢复的并发写入互斥、跨数据根路径重写与 journal/启动恢复尚未验证安全（A06），提供一个必然失败的按钮
只会把未验证的破坏性操作暴露给用户。

依据：`docs/API_CONTRACT.md` 新增的 `/api/backups` 小节。

失效边界：A06 收口后恢复入口需单独切片接入；本决定不改备份格式、校验规则或账本语义。

## 2026-11-15：题目反馈口径改为「判分器未匹配到的参考要点」，persona 增补

决定：未跳过且结果不是 `unknown` 时，缺失点块标题改为「判分器未匹配到的参考要点」，边界说明放进 `title`，
不再用「你遗漏了」（`frontend/src/pages/StudyWorkbenchPage.tsx:803-827`）；`PRODUCT_PERSONA` 规则 4 增列
「笔记、弱点清单、复习排期」为看不到的资料，规则 5 增「先回应用户当前的问题」
（`backend/app/services/agent/prompt.py:31-37`），所有权与交付路径不变（仍是后端唯一的 system prompt，
经 `runtime_assembly.persona_patch_text()` 写入 DSH `system-prompt.personaPrefix`，
`backend/app/services/agent/runtime_assembly.py:102-121`）。

原因：旧标题把「判分器在参考答案里没匹配到」说成学习者的缺陷，而 persona 没写明它看不到哪些资料，
模型容易假设或索取路径。

依据：persona 的所有权与交付路径见 `docs/decisions/ADR-agent-learning-loop-continuity.md` §1.4。

失效边界：只改展示文案与 persona 文本，不改判分器规则、API 形状、错误码或弱点清单写入。

## 2026-11-18：生成式 HTML 走受限桌面命令在默认浏览器打开，不存独立 artifact

决定：桌面端把前端模板确定性生成的单页 HTML 交给系统默认浏览器查看，走 app 自定义命令
`open_generated_html_preview(app, html)`（`frontend/src-tauri/src/lib.rs`），渲染进程只提供 HTML 文本，
没有 path / URL / 文件名字段；壳写入 `app_cache_dir()/explainer-preview/zhifan-explainer-<sha256前32hex>.html`
（内容定址、≤4 MiB、只保留最近 8 个、只删自己的命名模式），在 `canonicalize` 二次校验目标后调用
`tauri-plugin-shell` 的 **Rust 侧** `open`（`frontend/src-tauri/src/explainer_artifact.rs`）。
文档必须先通过静态白名单结构校验（标签 / 属性 / 样式 / 实体四层，`frontend/src-tauri/src/explainer_html.rs`），
否则 fail closed。前端统一入口是 `src/lib/desktop-api.ts::openGeneratedHtmlPreview` 与交付面适配
`src/lib/explainer-export.ts::exportExplainerHtml`（浏览器构建退化为本地下载）。
生成的 HTML **不**入库、不写数据根、不作为持久事实：缓存文件是投影，删了可重建。

原因：①把「打开任意路径 / 任意 URL / 通用 shell」暴露给 WebView 是持久化执行面，而这里只需要打开自己刚写的那一个文件；
②关键词黑名单（禁 `<script>` 等）不是边界——内联事件、远程 `<img>/<link>`、`<meta refresh>`、`<form>`、CSS `url()`/`@import`
都能绕过，且产物会被用户真实浏览器以 `file://` 渲染，桌面 WebView 的 CSP 管不到；③存独立 HTML artifact 会引入
与笔记 revision 脱钩的过期快照，以及新的目录布局、配额、备份/恢复与迁移所有权，收益不抵成本。

依据：`docs/EXPLAINER_HTML_EXPORT.md`（边界、方案对比、artifact 权衡、联调点与实机验证步骤）；
capabilities 仍只有 `core:window:allow-set-title`，生产 CSP 未改（`frontend/src/test/tauri-csp.test.ts` 等式门禁）；
跨语言契约由 `frontend/src/test/explainer-preview-contract.test.ts` 固定（参数面、无 `Command::new`/URL 拼接、上限一致、
白名单不含危险标签与属性）。

失效边界：需要「发给外部/长期归档」的导出产物时，必须另做显式导出（用户选择位置、命名、可能的脱敏），
走 §6 跨资源写入与备份合同，不能拿预览缓存目录顶替；需要打开用户文件或外链时，另开独立的最小权限切片，
不把通用 open 借给预览。模板若新增标签/属性（如 `<a>`、内联 `style`），必须同一改动内更新白名单表与负向单测。

## 2026-11-18（补充）：桌面预览文档由壳注入固定 CSP meta

决定：写盘的预览文档在 `<head>` 第一个子元素位置插入壳生成的
`<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'" />`
（`frontend/src-tauri/src/explainer_artifact.rs` 的 `PREVIEW_CSP` / `with_preview_csp`，内容定址文件名取**注入后**的字节）。
渲染进程无法自带策略（白名单属性表里没有 `http-equiv`，出现即拒绝），主 WebView 的 `tauri.conf.json` CSP 不变。
静态结构白名单继续保留并新增 `image-set(`、`src:` 禁用词。

原因：产物是被**用户真实浏览器**以 `file://` 打开的，桌面 WebView 的 CSP 管不到它；而结构校验只能让形状变小——
CSS 仍有不写 `url(` 的资源引用（`image-set("https://…" 1x)`、`@font-face{src:…}`），关键词枚举永远慢一步。
`default-src 'none'` 一次关掉 img/font/connect/script/frame/object 的回退，是唯一与具体语法无关的边界。

依据：`docs/EXPLAINER_HTML_EXPORT.md` §3 第 5 层与 §6.2。真实浏览器实测（Windows Chrome headless 加载落盘文件）：
`<link>`、`<script src>`、`<img>`、iframe 与 `image-set("https://…" 1x)` 全部报 `violates … blocked`，内联 `<script>`
未执行；单测 `stored_document_starts_with_the_shell_csp_meta` 固定落盘字节里的策略与位置；
`frontend/src/test/explainer-preview-contract.test.ts` 固定 directive 集合、注入点与「主 WebView CSP 未被污染」。

失效边界：模板若要加载任何外部资源（图片/字体/脚本），必须先改这条策略并重新做实测，不得只改白名单；
本策略只作用于生成式预览文档，不改变应用壳、后端或用户文件的 CSP 边界。

## 2026-11-24：采纳 REVIEW_POLICY V2 审查策略与单一学习线程入口

决定：
1. **审查触发**：正式以 `docs/REVIEW_POLICY.md` §2 为准（默认不派独立子代理审查，含治理元变更；仅在用户明确要求或显式调用 `independent-review` 时按需触发），同步更新 `AGENTS.md` §Review 与相关 skill，结束 `docs/README.md` §7 中的审查冲突。
2. **一级导航**：正式采纳单一学习线程入口（「开始新学习」→ `/`），取消 2026-11-08「四项一级导航」硬约束，同步更新 `docs/PRD.md` §5 与 `docs/UX_BASELINE.md`。

原因：日常小步垂直切片已有 `scripts/verify.sh`、静态架构门禁（G1–G10）和 CI 兜底；单一入口已落入主线并成为当前真实用户旅程基线。

## 2026-11-25：产品定义收敛为单一来源（定义板）

决定：
1. 新增 [`docs/PRODUCT_DEFINITION.md`](PRODUCT_DEFINITION.md)（`DEF-01`–`DEF-06`）为**产品定义的唯一来源**；
   `PRODUCT_CHARTER.md` 与 `PRD.md` 只链接、不复述定义。定义取「两条入口（自由探索 / 教材陪学）+ 一个教练 + 一个工作台」。
2. `PRD.md` 的 `P0-05` 拆为 `P0-05a`（产品内教学）与 `P0-05b`（手动复习与再次验证），解决 #112 / #114 同号。
3. `.github/ISSUE_TEMPLATE/task.md` 增必填「依据:」字段（`DEF-nn` 或 ADR 编号）；填不出来的是定义提议，不是任务。

原因：同一件事在 charter 里是「文档修订提案」、在 PRD 里是「已定」、在 issue 里已按 P0 分解排队；
52 个开放 issue 分属四套产品定义（v0.2 资料优先 / 连续性 P0 / 教练工作台 / Agent 设计），
issue 成为唯一仍在被写入的定义载体。收敛前不清理这三处状态差，会持续产生互斥的新任务。

未取代：charter 的使命、长期原则与边界；`LEARNING_MODEL_V1` 的 Evidence/Policy 语义；PRD 的旅程与验收场景。
仍待裁决（不属本条）：`#133` 固定三栏 ↔ PR #135 按内容自由开窗；Exam/Mastery 是否参与 Policy 选择
（charter §7 ↔ `DETERMINISTIC_POLICY_CONTRACT.md`）。

## 2026-11-28：模型管理交互语义（预设是推荐候选，不是默认启用）

背景：#170（`def:c-教练工作台`）报告「已启用模型」无法移除、选中 OpenCode Go 预设即一次性
填入 12 个模型、模型多到两行却无搜索。根因是两个列表共用一个点击语义（一个点击=设为默认，
另一个点击=增删），以及 `vendor-presets.ts` 的 `defaultModels` 被当成「默认启用」直接写进表单。

决定：
1. `VendorPreset.recommendedModels`（原 `defaultModels`）语义固定为**推荐候选**：新建服务商时
   只填连接参数，**一个模型都不自动启用**，默认模型为「未设置」；启用的动作只能由用户逐个触发。
2. 三个动作入口彼此独立：**启用**只加（推荐/探测结果区，`+`），**移除**只减（已启用行内的 `×`），
   **设为默认**只改默认（已启用行内的单项按钮）。任一动作都不得顺带改变另外两个语义。
3. 探测结果与预设推荐合并成同一份候选清单，不覆盖已有服务商的模型配置。
4. 启用 + 候选总数超过 8 时提供按模型 ID 的搜索过滤（小于等于 8 时不加搜索框）。
5. 允许把已启用模型减到 0，由保存校验给出「请至少添加一个模型」，而不是让移除按钮静默失效。

原因：预设表达的是「这家厂商通常能用到这些」，不是用户的选择；把推荐写成启用，用户在第一次
打开设置时就已经「配置好了」12 个自己没选过的模型，且没有任何路径能删掉它们。

依据：`frontend/src/components/settings/agent-provider/ProviderModelEditor.tsx`（三个入口的所有者）、
`vendor-presets.ts` 的 `recommendedModels` 注释、`ProviderModelEditor.test.tsx`（语义互不越界）、
`vendor-presets.test.ts`（推荐 id 的字符/空白/重复规则，挡住 `hu` 这类脏项）、
`AgentProviderSettings.test.tsx`（12 个预设模型不自动启用、移除后重进不回填、搜索过滤）、
#170 的隔离浏览器验收（27 项断言，含后端只持久化 1 个模型的持久化事实）。

失效边界：如果产品决定「新建服务商时自动启用 1 个推荐模型」，必须先改本条并同步改
`ProviderDetailForm.initialValues` 与上述测试，不能让界面默认值与决定相反；
搜索阈值（8）是可调的展示参数，不属于语义。

未取代：`ADR-provider-config-source-of-truth`（服务商配置的唯一来源仍是后端保存的配置）；
本条只与「未保存的新建表单初始值」和「已启用模型的操作入口」有关。

## 2026-11-29：中央工作台三视图的五个产品取舍（#216 A2 收尾）

背景：#216 的 P1–P4 落地后，实现里存在五个无法由代码回答的问题。用户明确「只做产品决策」，
以下五条由用户当次拍板（都按实现方建议），技术侧的执行方式不写进本条。

决定：
1. **视图 3 复用线程绑定的作品笔记**，不新增「坑点笔记」笔记类型。同一份正文既是作品草稿也是
   坑点与个人理解的载体；界面上不设两个独立入口。
2. **默认视图 = 上次视图，否则视图 1**（建模理解）。不做「有活跃挑战就跳视图 2」这类启发式，
   页面不代替用户决定所在步骤。
3. **「加入复查」的粒度是「在既有复查会话里记一条 recall prompt」**。线程尚无复查会话时只给提示、
   不静默新建；按笔记范围新建带 FSRS 卡片的复查项留到学习闭环 B（#218）。
4. **多模型胶囊只在会话确实存在多份 `interactive_html` artifact 时出现**，不接受「后端为同一单元
   保留多版讲解」的方案。
5. **划词产生的候选标注为「划词候选 · 待确认」**，不改标成「AI 候选 · 待确认」。非 AI 产出不得
   冒充 AI 产出。

原因：第 1 条避免同一份学习内容在两个入口分叉；第 2 条让「进入学习」不依赖猜用户意图；第 3 条
把复习调度留给它的所有者；第 4 条不为一个演示态付出后端多版存储；第 5 条是诚实性边界——标注一旦
失真，用户无法判断哪条内容是模型生成的。

依据：`frontend/src/pages/StudyThreadPage.tsx`（视图判定与默认视图）、
`frontend/src/lib/study-thread/workbench-view.ts`、`frontend/src/lib/study-thread/pitfall-notes.ts`
（候选来源与「待确认」标注）、`frontend/src/lib/study-thread/explainer-models.ts`（胶囊出现条件）、
#216 PR #237 的「已知缺口」与「需要产品决策」两节。

失效边界：若产品要把「坑点」与「作品」分成两个实体（例如坑点需要独立 FSRS 调度），必须先改本条，
并由后端新增笔记类型；在那之前，前端不得出现两套笔记入口。第 5 条只有在这条候选确实由模型生成时
才能改标。

未取代：无。本条与 `2026-11-28 模型管理交互语义` 无关。

## 2026-11-29：治理推进顺序（技术侧，实现方决定）

背景：#234/#235 落地后，待办里有「修测试隔离」「拆大文件」「扩展 planner 归类」三类。用户明确
技术决策由实现方做，本条记录当次取舍。

决定：
1. **先修测试隔离（#236），再拆大文件。** 本地全量套件有顺序相关假失败，导致「本地绿 = 可合」
   这条判断失效；它比任何单个文件的行数更卡流程。
2. **第一个拆 `frontend/src/components/layout/AgentDock.tsx`**，顺序由「当前行数 × 近 90 天改动
   次数 × 可独立推进的工作面」决定，不用「行数最多优先」。
3. **按接缝切，不按行数切。** 若拆分需要改现有测试断言才能通过，视为改变了对外契约，停止并
   重新确定接缝。
4. **planner 的路径归类继续用验证工具表扩展**（`scripts/plan-verification.py` 的
   `VALIDATION_TOOLS`），不引入第二种判定机制；未知路径仍 fallback 到 Tier 2。

原因：第 1 条恢复「本地绿可信」；第 2 条让拆分收益（并行工作面）最大化；第 3 条防止重构偷改行为；
第 4 条避免门禁出现两套口径。

依据：`docs/ARCHITECTURE_GATE.md`（G11/G7 已实现，基线只许收缩）、`.logs/quality-review/report.md`
（12 个文件的接缝与优先序）、#236、`scripts/verify.sh` 与 `scripts/plan-verification.py`。

失效边界：若拆完 `AgentDock.tsx` 后并行收益不明显，下一个目标改为 `dsh_runtime.py`（审计第 2 位）
而不是继续按行数排队。

未取代：无。

## 2026-11-29：13 个待裁决 issue 的范围裁决

背景：本次裁决前，#83、#111、#112、#113、#114、#115、#132、#133、#155、#159、#169、#174、#212
共 13 个 issue 均标记为 `state:定义待裁决`。产品负责人完成一次范围裁决，明确 v1 学习闭环主干与
延后项的边界。

决定：
1. v1 范围锁定为 Epic #220 的学习闭环主干。
2. 五个 P0 Epic #111、#112、#113、#114、#115 与 #132、#83 延后到 v0.3，v1 不纳入其扩展范围。
   #114 仅保留已实现的到期查询与复查闭环，其余扩展范围延后。
3. #133 被 #216 A2（PR #237）的单视图三态取代，标记为归档候选，不关闭 issue。
4. #212：删除当前默认模型后保存时，自动改选启用列表中第一个模型作为默认模型并给出提示。
5. #174：预设提示词收进「⋯」菜单，不再与教法入口并排显示。
6. #169：v1 只修设置页 5 处视觉与交互缺陷，信息架构三区重排延后。
7. #159：`/overview` 重定向到 `/`；`/learning` 下线空页；`/review` 重定向到 `/`；保留 `/analysis`
   作为学习地图；保留 `/goals` 并补侧栏入口。
8. #155：用户可见术语统一为「学习（线程）/ 资料 / 笔记 / 教练」，侧栏使用「我的学习」「待复查」，
   并收敛新建入口。
9. #212、#174、#169、#159、#155 转为 `state:可开工`；延后项保留 `state:定义待裁决`；#133 增加
   `state:归档候选`。

原因：先把资源集中到 #220 的学习闭环主干，避免 P0 Epic、独立交互图解与候选池重新扩大 v1 范围。
路由、术语与设置缺陷已有明确处置，可以进入开工范围；#133 的旧三栏方案会推翻已合并的 #237。

依据：2026-11-29 产品负责人在 #83、#111、#112、#113、#114、#115、#132、#133、#155、#159、
#169、#174、#212 留下的裁决评论；#220 的阶段与波次；#216 A2 与 PR #237 的交付结果。

失效边界：若 v1 完成后要重启 P0 Epic，必须先改本条并重新排波次。

## 2026-11-30：产品主线收敛为单一 AI 原生学习产品

背景：`ADR-model-is-required`（2026-11）已确认「出题只来自模型」，但产品侧仍把「无可用模型时完成完整
学习闭环」当作承诺、成功判据与交付门槛：`DEF-05` 第 2 条、PRD P0-07 与 §4.1、Charter 原则 9/10、
UX 基线、roadmap S2 的退出条件都复述了同一语义。同一句「无 Key」还被同时用来指代无 API Key、
keyless 本地网关、无可用模型与本来不需要模型调用的功能。

决定：

1. 知返只维护**一条** AI 原生学习产品主线（`DEF-01`）；不设「AI 模式 / 无模型模式」双模式。
2. **取消**「无可用模型时必须完成完整学习闭环」的产品承诺（`DEF-04`、`DEF-05`）。
3. **保留**全部服务 AI 主线的确定性业务能力：资料导入、解析、切分、检索、阅读、笔记、历史、学习证据、
   状态管理、FSRS 与其它复习调度、持久化，以及已生成学习内容的使用（`DEF-07` 第 1 条）。
4. **不为了 AI 原生把确定性逻辑交给 LLM**（`DEF-07` 第 3 条）。
5. **不为无模型用户建设**专属学习入口、任务生成流程、教学替代方案与完整验收路径（`DEF-04`）。
6. 现有基础回忆、自评、手动复习等能力**按是否服务 AI 主线逐项判断**保留、合并或退役，不默认全部保留。
7. **保留**历史记录、生成 provenance、冻结参考、已有题目使用与必要的数据兼容。
8. **keyless Provider 属于合法模型配置**，不以是否填写 API Key 判断模型能力（`DEF-07` 第 4 条）。

原因：当前无可用模型时能成立的是「资料 → 阅读 → 通用复述 → 提交/跳过 → 查看冻结参考 → 自评 →
历史 → 再次复习」，其中不含模型出题、教学解释、可靠语义反馈、能力认证或完整 Goal/Policy 推进。
把它叫做完整闭环会让用户对能力产生错误预期。底层 `Question`、`AnswerAttempt`、`ReviewTask`、FSRS 与
学习线程事实已经共享，重复投入在定义、页面表达与测试契约反复维护第二种叙事，不在状态机。
确定性能力是 AI 学习流程的输入、存储与事实基础，被称为「降级路径」会诱导后续另建第二套状态。

依据：产品负责人 2026-11-30 裁决；[`decisions/ADR-ai-native-single-track.md`](decisions/ADR-ai-native-single-track.md)
（ACCEPTED）；`#277` 同步权威规范，`#278` 收敛入口与测试契约且依赖 `#277`。静态事实基线
`main@117afcc6`（`recall_service` 不调用模型客户端；`model_access` 统一持有模型可用性判定与
`MODEL_NOT_CONFIGURED`）。

失效边界：本条只改产品定位与规范表述，不改代码、不删历史数据、不改变 `ADR-model-is-required` 的技术裁决。
基础回忆、自评、手动复习的具体去留由 `#278` 判断；历史查询性能与 Agent 初始化仍由既有 PERF 调查跟踪。
重新引入无模型独立学习模式必须改本条与 `DEF-07`，并重新给出成功判据。

## 2026-12-02：服务商配置不再由应用自己制造 401/404（地址变更、模型 id、启用归属）

背景：#75/#153 报「按预设配置真实服务商后首次对话 401，改地址后变 404」。只读数据库与源码给出三个
原因是应用自己制造的：

1. `update()` 允许改 `baseUrl` 而保留旧 `credential_ref`，`resolve_credential` 于是返回
   `CREDENTIAL_TARGET_MISMATCH`，请求**不带** `Authorization` 发出，服务端回 401，用户读到的是「密钥错了」；
2. `vendor-presets.ts` 写了未核对过的模型 id（DeepSeek 预设给 `deepseek-flash`/`deepseek-v4-pro`，
   官方只有 `deepseek-chat`/`deepseek-reasoner`）。`/models` 不校验选中的 id，对话才 404；
3. 探测用的服务商与 `agent_settings.active_provider_id` 决定的服务商可以不是同一个，界面没把两者放一起说。

决定：

1. **地址变更必须重新提交密钥**。`baseUrl` 变化且已存凭据、本次未提交新凭据时，保存被拒绝：
   沿用既有 400 码 `MODEL_CAPABILITY_UNSUPPORTED` + `detail.reason = CREDENTIAL_REQUIRES_REENTRY`
   （`detail.field = apiKey`）。行与凭据文件都不变，旧密钥继续只对原地址有效。不新增冻结码值。
2. **预设只写核对过的模型 id**。`VendorPreset.recommendedModels` 改为可选，仅 DeepSeek 保留官方两个；
   其余厂商留空。真实候选只来自该服务商 `/models` 的返回（「测试连接并获取模型」）。
3. **探测先说清事实**。`ConnectionProbe` 增加 `modelsEndpoint` / `chatEndpoint` / `authDelivery`
   (`sent|missing|mismatch`)；`current_model_id` 不在 `/models` 返回列表时不发对话请求（`MODEL_NOT_ENTITLED`）；
   对话 404 的结论点名模型 id，与 401 分开；401 且未发送密钥时结论说明「本次未携带密钥」而不是「密钥被拒」。
4. **编辑区说清启用归属**：编辑既有服务商时显示「当前启用」是哪一个，以及保存不改变它。

原因：这三件事的代价都由用户承担而动作不由用户决定——发出一个必然被拒的请求、保存一个不存在的模型 id、
测一个与对话不同的服务商。把规则放在唯一所有者（`provider_service` 拒绝、`provider_probe` 出事实、
`vendor-presets` 只存核对过的数据）比在界面上事后解释更便宜。

依据：`backend/app/services/agent/provider_service.py::_reject_silent_endpoint_move`、
`backend/app/services/agent/provider_probe.py`、`backend/app/services/agent/provider_failures.py`、
`frontend/src/components/settings/agent-provider/vendor-presets.ts`、`ProviderDetailForm.tsx`、
`backend/tests/test_agent_provider_{config,auth,api}.py`、`provider_probe` 的 API 测试、
真实 uvicorn 反向证据（改地址不带 key → 400 `CREDENTIAL_REQUIRES_REENTRY`，行未变、密钥仍绑定原地址）。

仍待裁决（不属本条）：`ProviderConfigService` 超 G11 预算后拆出的 `provider_probe.py` 是否继续承载
DSH 侧的探测；#170 的「候选必须逐个启用」语义不变。

## 2026-12-04：可写连接启用 WAL，读写不再互相等锁（#421）

背景：#415 的真模型真实流程里，运行进行中轮询 `GET /api/agent/runs/<id>` 会间歇 500，
`sqlite3.OperationalError: database is locked`（4 次跑 2 次命中）。全仓没有 `PRAGMA journal_mode`，
即默认 `DELETE` journal：提交中的写者持 PENDING，所有新读者被挡；持 SHARED 的读者也挡住提交。
两边共用 `BUSY_TIMEOUT_SECONDS = 5.0`，排不上就抛。运行期事件很密（每次工具/文本事件一条
`BEGIN IMMEDIATE` 事务），所以偶发命中。

决定：

1. **journal mode 归 `database.get_connection` 一个所有者**，设 `PRAGMA journal_mode = WAL`。它是数据库
   文件属性：转换既有库只发生一次，之后是 no-op。repository 不设 journal mode。
2. **只读连接 `mode=ro` 保持零 PRAGMA**（§3.10）：它继承文件的 journal mode，不设也不该设。
3. 不改事务边界、不改事件写入结构、不改 run 语义；`busy_timeout` 仍走 `timeout` 参数。
4. **红测试先提交再修**：`backend/tests/test_agent_store_sqlite_lock.py` 用一个打开的读事务 + 两个按真实
   频率写事件事务的线程 + 每 200ms 一次的 run 读取，在 `DELETE` 下复现读端 `database is locked`，
   修复后在 WAL 下走绿。

原因：这类 500 不是 run 逻辑错，而是存储层的锁模式让读者和写者互相等。WAL 让读者看一致的快照、
写者只与写者排队，是唯一不需要把重试逻辑散到服务层的修法。代价是备份/复制必须走
`Connection.backup`（本来就如此）而不是复制 `.sqlite3` 文件，这一条已由既有实现满足。

依据：`backend/app/storage/database.py`、`backend/tests/test_agent_store_sqlite_lock.py`、
`docs/architecture/DESKTOP_V1_CONTRACTS.md` §3.7/§3.10、`docs/REFERENCE_STACK.md`「SQLite 连接与备份」。

## 2026-12-04：一个笔记 = 一份资料；文件夹导入逐份返回（#424）

背景：导入一次只能选一个文件，而真实笔记库是按目录组织的（一个「方法与工作流」目录 26 篇）。#414 已经
把单元定成顶层章节，但一次导入只能是**一份资料**这件事让资料列表无法按笔记搜索、单独删除或单独重导入。

决定：

1. **一个文件 = 一份资料**。目录导入 N 篇 → 资料列表 N 条；单元仍按 #414 从这份资料自己的顶层标题取，
   没有标题的笔记**恰好 1 个单元、标题用资料名**，绝不取片段标题。
2. **批量入口逐份返回**。`POST /api/documents/import-batch` 一次收「目录 / 本地路径清单 / 内联文件内容」
   （桌面与本机脚本给目录或路径，浏览器给内容），响应永远同时含 `imported[]` 与 `failed[{fileName, code, message}]`。
   部分失败仍是 200：已导入的资料留下并在列表可见，客户端不允许把「有一份失败」显示成整批失败。
3. **资料身份是内容指纹**，不是文件名或文件夹。身份证据是数据库已经认定的当前来源字节
   （`documents.file_path`，与 `metadata.json` 的 `sourceFingerprint` 同值）。同样的字节再导一次返回既有资料
   （`status=existing`）且不产生副本；同名不同内容、同内容不同名都不会被误判成同一份。
4. **单元生成不复制规则**。批量导入只调用 `teaching_organization.organize_document`（它再调用章节所有者）。
   本次请求是否组织由该请求的 `organizeUnits` 声明；`units.on_demand` 只决定客户端在导入时是否声明组织，
   服务端导入路径不读它——「导入只产生可读资料」这条 #287 P4 默认不被批量入口推翻，也不被它复制成第二份判定。
5. **桌面与浏览器同一个入口**。桌面 webview 本身就是浏览器，用目录输入（`webkitdirectory`）选文件夹即可；
   **不新增 Rust 命令**，也不新增第二个 Http/IPC 客户端。IPC 每次仍只带一个文件 part（协议未改），所以批量请求体
   是 JSON 里的文件内容列表，而不是 multipart 的多个文件。将来若要用**原生**目录对话框（而非 webview 的目录输入），
   唯一落点是 `frontend/src-tauri/src/lib.rs` 的 `invoke_handler` 注册处加一个只返回路径的命令 +
   `frontend/src/lib/desktop-api.ts` 的动态导入，页面不得自己 invoke；后端 `directory` 形状已经就位，不需要第二条导入路径。

原因：一份资料一条记录是「能搜索、能单独删除、能单独重导入」的前提；而复习排期已经按单元归属，
把一篇笔记切成多份资料会让同一篇笔记的单元散落在不同资料下。身份用内容指纹是唯一不需要迁移、
也不需要用户理解「路径」这个概念的判据：复制、改名、换目录都不会制造副本。

依据：`backend/app/services/document_processor.py::import_materials`、
`backend/app/services/document_ingestion.py::find_document_with_same_source`、
`backend/app/services/teaching_organization.py::organize_document`、`backend/app/api/documents.py::import_documents_batch`、
`frontend/src/lib/api.ts::importDocumentsBatch`、`frontend/src/components/workspace/import-material.ts::importFolderMaterials`、
`backend/tests/test_folder_import.py`、`scripts/verify-folder-import.py`（真实语料 26 篇：26 份资料、27 个单元，
重复导入 created=0 / existing=26、资料列表不增长）。

失效边界：本条只改导入形状与身份判据，不改 #414 的单元切分、不改重解析只重建正文的规则，也不改
`units.on_demand` 的默认值。同一路径**改了内容**再导入会得到一份新资料（不是重解析）；要让改动回流到既有资料，
仍要按资料自己的「重新解析」入口做，那属于另一个决定。

## 2026-12-04：旧路由处置表（#159 收口）

背景：2026-11-29「13 个待裁决 issue 的范围裁决」第 7 条只写了 `/overview`、`/learning`、`/review`、
`/analysis`、`/goals` 五条处置；`/read`、`/reading`、`/recall`、`/history`、`/study`、`/weakness*`
与兜底 `*` 的处置只存在于代码注释里。没有逐条表，「每个旧路由的行为与处置一致」就没有可核对的基准：
把 `/read` 的重定向改回渲染页面，或者把 `/history` 改到别的目标，既有测试仍然全绿。

决定：把 2026-11-29 第 7 条**枚举成一张表**，逐条给出当前实现事实。本表不新增、不改变任何产品处置；
它只是把已有裁决摊开成可逐条比对的行，并为每行指定唯一的覆盖用例。

列含义：**保留**＝仍注册并渲染自己的页面；**重定向**＝路由层 `<Navigate replace>`（不靠组件内
`useEffect` 跳转）；**只声明路径**＝该路径属于应用壳，不渲染页面元素；**已删除**＝不再注册，
由表尾 `*` 兜底 replace 回 `/`（见下方 2026-12-05 条）。

| 路径 | 处置 | 理由 | 覆盖测试（`frontend/src/routes/legacy-routes-159.test.tsx`） |
| --- | --- | --- | --- |
| `/overview` | 已删除 | 旧概览页已删除，内容由今日学习台覆盖。产品负责人 2026-12-05 裁决：旧入口直接删除，靠 `*` 兜底回首页 | `/overview 不再有自己的路由记录，落 * 兜底并 replace 到 /`；`/overview 真渲染落到首页并显示今日学习台` |
| `/review` | 已删除 | 旧复习页下线：今日复查在首页，会话在工作区标签里打开。产品负责人 2026-12-05 裁决：旧入口直接删除，靠 `*` 兜底回首页 | `/review 不再有自己的路由记录，落 * 兜底并 replace 到 /`；`/review 真渲染落到首页并显示今日学习台` |
| `/recall` | 已删除 | 主动回忆的落脚点也是首页（复习页已下线）。产品负责人 2026-12-05 裁决：旧入口直接删除，靠 `*` 兜底回首页 | `/recall 不再有自己的路由记录，落 * 兜底并 replace 到 /`；`/recall 真渲染落到首页并显示今日学习台` |
| `/review/due/:cardId` | 保留（到期复习页） | 今日学习台到期卡的深链，cardId 来自服务端只读队列 | `/review/due/card-1 保留并渲染到期复习页，不是重定向也不是兜底` |
| `/learning` | 只声明路径（应用壳常驻工作区） | 中央工作区由 `AppShell` 按路径挂载；重定向到 `/` 会让工作区与「在工作区打开」类入口全部失效 | `路由只声明工作区路径，不再渲染页面元素（工作区由应用壳常驻挂载）`；`访问 /learning 仍显示中央工作区（它不属于被重定向的旧页面）` |
| `/analysis` | 保留（学习地图） | 学习地图入口，2026-11-29 第 7 条明确保留 | `/analysis 仍是学习地图入口，不是重定向`；`/analysis 保留并渲染学习地图，不是重定向也不是兜底` |
| `/analysis/:documentId` | 保留（学习地图，带资料上下文） | 同上；资料身份只来自 URL 的 documentId | `/analysis/doc-1 保留并渲染学习地图，不是重定向也不是兜底` |
| `/read` | 已删除 | 不带资料 id 的 `/read` 没有可读的对象。产品负责人 2026-12-05 裁决：旧入口直接删除，靠 `*` 兜底回首页 | `/read 不再有自己的路由记录，落 * 兜底并 replace 到 /`；`/read 真渲染落到首页并显示今日学习台` |
| `/read/:documentId` | 保留（资料正文阅读页） | 资料自己那一段的正文，锚点来自大纲，不要求先组织教学（#387） | `/read/doc-1 保留并渲染资料正文阅读页，不是重定向也不是兜底` |
| `/read/:documentId/:unitId` | 保留（学习单元阅读页） | 按学习单元阅读正文，与 `/reading/:documentId/:unitId` 同一页面 | `/read/doc-1/unit-1 保留并渲染学习单元阅读页，不是重定向也不是兜底` |
| `/reading` | 已删除 | 同 `/read`：没有资料上下文时没有主体。产品负责人 2026-12-05 裁决：旧入口直接删除，靠 `*` 兜底回首页 | `/reading 不再有自己的路由记录，落 * 兜底并 replace 到 /`；`/reading 真渲染落到首页并显示今日学习台` |
| `/reading/:documentId` | 保留（学习地图别名页） | 旧链接的兼容别名，落到该资料的学习地图 | `/reading/doc-1 保留并渲染学习地图别名页，不是重定向也不是兜底` |
| `/reading/:documentId/:unitId` | 保留（学习单元阅读页） | 与 `/read/:documentId/:unitId` 同一页面 | `/reading/doc-1/unit-1 保留并渲染学习单元阅读页，不是重定向也不是兜底` |
| `/recall/:documentId/:unitId` | 保留（主动回忆页） | 带资料与单元的深链才是回忆的落脚点 | `/recall/doc-1/unit-1 保留并渲染主动回忆页，不是重定向也不是兜底` |
| `/history` | 已删除 | 不带资料的「学习历史」没有主体。产品负责人 2026-12-05 裁决：旧入口直接删除，靠 `*` 兜底回首页 | `/history 不再有自己的路由记录，落 * 兜底并 replace 到 /`；`/history 真渲染落到首页并显示今日学习台` |
| `/history/:documentId` | 保留（资料学习历史页） | 历史属于某一份资料，身份来自 URL | `/history/doc-1 保留并渲染资料学习历史页，不是重定向也不是兜底` |
| `/history/:documentId/:attemptId` | 保留（资料学习历史页，定位到作答） | 与列表同一页面，attemptId 只是定位 | `/history/doc-1/attempt-1 保留并渲染资料学习历史页，不是重定向也不是兜底` |
| `/study` | 保留（学习工作台） | 没有资料时工作台自己给出「缺少资料上下文」，不重定向（用户能看到失败原因） | `/study 保留并渲染学习工作台，不是重定向也不是兜底`；`/study 真渲染停在原路径，显示学习工作台的「缺少资料上下文」` |
| `/study/:documentId` | 保留（学习工作台，带资料上下文） | 学习单元来自 `/analysis` 的选择，URL 只带资料 id | `/study/doc-1 保留并渲染学习工作台，不是重定向也不是兜底` |
| `/weakness` | 保留（弱点页） | 弱点不占用一级导航，但旧链接仍可达；缺资料时页面自己说明 | `/weakness 保留并渲染弱点页，不是重定向也不是兜底`；`/weakness 真渲染停在原路径，显示弱点页的「尚未选择学习资料」` |
| `/weakness/document/:documentId` | 保留（弱点页，按资料筛选） | 同一弱点页，资料身份来自 URL | `/weakness/document/doc-1 保留并渲染弱点页，不是重定向也不是兜底` |
| `/weakness/detail/:id` | 保留（弱点详情页） | 历史复习任务只读回看入口 | `/weakness/detail/weakness-1 保留并渲染弱点详情页，不是重定向也不是兜底`；`/weakness/detail/:id 真渲染停在原路径，渲染弱点详情页` |
| `*`（未知路径） | 重定向 → `/` | 与 #159 之前的行为一致：未知路径回落到首页，不做 404 | `未知路径 * → /：兜底仍重定向到今日学习台` |

不属本表的现行入口：`/`、`/threads`、`/threads/:threadId`、`/goals`、`/goals/:goalId`、`/notes`、
`/upload`、`/settings` 是当前 IA 的一部分，不是「旧路由」；`/goals` 与 `/goals/:goalId` 的保留另见
2026-11-29 第 7 条与 `Issue #159 保留：/analysis 与 /goals` 用例组。

**已知的断言边界**（2026-12-05 更新）：6 条裸别名删除后，它们的落点与未知路径完全相同（都是
`*` → `/`），所以「不落兜底」已经不能区分实现；区分靠的是路由表断言
（`matchRoutes` 最后一条记录必须是 `*`）：把别名重新注册回路由表时该断言变红。

依据：`frontend/src/routes/index.tsx:57,66,68,74-95,98`、`frontend/src/lib/routes.ts`
（`WORKSPACE_PATH`、`ROUTE_TITLES`、`PRIMARY_NAV`、`isWorkspacePath`）、
`frontend/src/routes/legacy-routes-159.test.tsx`（2026-12-04 首次实跑；2026-12-05 删除裸别名后 40 个用例实跑通过）、
`docs/CURRENT_PRODUCT_SCOPE.md` §3「首页与导航」。

失效边界：改动表中任何一行的处置，必须先改 2026-11-29 第 7 条或本条，再改代码并同步该行的覆盖用例；
新增任何旧路径必须同时补一行与一条断言。本表不裁决导航文案、页面标题与视觉，也不覆盖桌面（Tauri）
侧的路由（`isTauri` 分支只注册 `*`→`DesktopPage`）。

## 2026-12-05：6 条裸别名路由直接删除（#159 收口第二段）

背景：2026-12-04 的处置表把 `/overview`、`/review`、`/read`、`/reading`、`/recall`、`/history`
写成「路由层重定向」。产品负责人 2026-12-05 重审后裁决：这 6 条没有页面内入口、只服务老书签的
**裸别名**不做重定向保留，直接删除，靠表尾 `*` 兜底回首页。

决定：

- 从 `frontend/src/routes/index.tsx` 删除这 6 条记录；上表对应 6 行的「处置」改为**已删除**，
  理由写入本裁决日期。
- 上表其余 17 行不改变（保留 / 现行 IA / `/learning` 只声明路径 / `*` 兜底）。
- 禁止删除的三类不动：`/learning`（应用壳工作区路径声明）、全部带参深链
  （`/read/:documentId*`、`/reading/:documentId*`、`/recall/:documentId/:unitId`、
  `/history/:documentId*`、`/review/due/:cardId`、`/study*`、`/weakness*`、`/analysis/:documentId`、
  `/threads/:threadId`、`/goals/:goalId`）、以及 `*` 兜底本身——它就是删除后的落点。

后果：这 6 条路径的用户可见结果从「跳到某个页面」变成「兜底回今日学习台」。它们是老书签入口，
没有页面内引用（侧栏、⌘K 面板均不指向它们，已有断言锁定）。

依据：`frontend/src/routes/index.tsx`、`frontend/src/routes/legacy-routes-159.test.tsx`
（删除前 6 条「不落兜底」用例实跑失败 9 例，删除后 40 个用例全绿）、`docs/CURRENT_PRODUCT_SCOPE.md` §3。

## 2026-12-06：更正「移除 MCP stdio 入口」，MCP 已重新引入并在线上写路径上

决定：本条更正 [2026-11-15](#2026-11-15移除-mcp-stdio-入口含-trial-launcher) 的决定，不代表重新裁决 MCP 的产品地位。

事实：`backend/app/services/agent/mcp_stdio.py` 与本文件的 2026-11-15 条目矛盾——它当前**在 main 上存在**，
而且是 Agent 唯一写路的必经入口：
- `backend/app/services/agent/learning_profile.py:145` 为每个 run 起 MCP 子进程；
- `backend/app/services/agent/mcp_stdio.py:432` 是**唯一**调用 `validate_tool_arguments` 的地方（#479 的参数门禁落点）；
- `backend/tests/test_agent_mcp_stdio.py` 28 个用例在 main 上通过。

因此 2026-11-15 那条「删除 mcp_stdio.py / trial_mcp_server.py / test_agent_mcp_stdio.py」与源码不符，
按 [docs/README.md](README.md) §1「源码是当前实现的事实来源」，以本条为准。

失效边界：若将来真要回到「无 MCP stdio」的形态，必须先给出替代的唯一写路与参数门禁落点，
并同时改本条与 #479 的门禁位置；不得只删文件。

## 2026-12-06：缺 home 环境时向操作系统要 Profile 目录，配置目录只有一个候选（#525 复审）

背景：缺 home 环境下 `Path.home()` 抛 `RuntimeError`，把整个本地服务在导入期带走（#525 第一轮）。
第一轮的回退链是 `%LOCALAPPDATA%\zhifan` → `%XDG_CONFIG_HOME%\zhifan` → `%TEMP%\zhifan`；第二轮改成
「候选固定、已存在优先」，仍然错在同一个地方：缺 home 的那次启动会在**别的根**下新建一份配置，而老用户
`~/.zhifan/config.json` 与 `agent-providers\` 里的模型凭据留在原处；home 恢复后又换回去，于是同一个人
看到「配置丢了 / 凭据没了」。空的新 profile 上看不出来，只有已存在的旧配置能暴露。

决定（唯一所有者 `backend/app/services/config_dir.py`，配置与 Agent 凭据都从这里派生）：

- **唯一候选 `<home>/.zhifan`**，删掉 app data / `%TEMP%` 的所有候选与「已存在优先」选择。别的根就是第二份
  配置，不存在「回退后仍然正确」的情况。
- 环境里的 home 优先（`Path.home()`，保留把 `USERPROFILE` 指到临时目录的隔离能力）；当环境里没有 home
  变量时，**向操作系统要当前用户的 Profile 目录**：Windows 用 `SHGetKnownFolderPath(FOLDERID_Profile)`，
  退 `SHGetFolderPathW(CSIDL_PROFILE)`；POSIX 用 `pwd`。它不读环境变量，返回的就是交互式登录使用的同一
  个目录，所以缺变量的那次启动与正常启动读同一根。真机实测：从子进程环境删掉
  `USERPROFILE`/`HOMEDRIVE`/`HOMEPATH` 后，OS 返回值与原 `USERPROFILE` 完全相等。
- 环境与 OS 都问不到时，import 仍不抛（D-1 保持），但状态是具名的：`CONFIG_DIR` 落在哨兵路径上，
  `ensure_config_dir()` 抛 `ConfigDirUnavailable`，配置写入以该错误失败，不猜别处；凭据目录同样由这一根
  派生，不会另找地方。真正的文件系统错误（权限、被文件占位）仍原样抛 `OSError`，不被这条包装掉。
- `provider_service` 不再自己拼 `~/.zhifan/agent-providers`，改调 `config_dir.agent_credentials_dir()`。

依据：`backend/tests/test_desktop_config_home_fallback.py`（OS 查询与 `Path.home()` 落到同一根、环境 home
优先、缺变量仍只有一根、两者都失败时具名失败、凭据同根），以及 `docs/EXPLAINER_HTML_EXPORT.md` §6.2.2
的隔离说明。代价：**删掉 `USERPROFILE` 不再能把后端配置引到别处**，隔离必须靠「设成临时目录」而不是「删掉」。

## 2026-12-11：模型动作的预算与超时只有一份声明（#527）

背景：同一件事（这次模型调用能用多少完成 token、能跑多久）在五处各有一份答案，而且互相打架：
客户端默认 1200/30 s（可被 `DEEPSEEK_MAX_TOKENS` / `DEEPSEEK_TIMEOUT_SECONDS` 覆盖）、
`model_access._MAX_TOKENS = 2400`、三个调用点自带的 6000/120 s、8000/120 s、4000/120 s；
另外四个调用点（AI 学习任务、资料问答、挑战题面、作答点评）什么都不写，于是**同一个动作**
在 provider 路径上拿到 2400/30 s，在环境变量路径上拿到 1200/30 s——预算成了「接线」的事实，
而不是「动作」的事实（#518 点名的就是这几处）。

决定：

- `backend/app/services/model_budget.py` 是唯一所有者：每个动作一行，声明 `max_tokens`、
  `timeout_seconds`、`attempts` 和这条数字的来源（`evidence`）。
- `LLMClient.answer_with_context(..., budget=...)` **必须**传这一行，没有默认值；客户端不再持有
  `max_tokens` / `timeout_seconds`，`_DEFAULT_*` 与 `model_access._MAX_TOKENS` 删除。
- 删掉 `DEEPSEEK_MAX_TOKENS` / `DEEPSEEK_TIMEOUT_SECONDS` / `ZHIFAN_LLM_MAX_TOKENS` /
  `ZHIFAN_LLM_TIMEOUT_SECONDS`：动作的预算不能由进程环境变量改。`ZHIFAN_LLM_MAX_COMPLETION_TOKENS`
  保留但**只切换请求键**（`max_completion_tokens` 代替 `max_tokens`，MiMo 需要），不再决定数值。
- 前端窗口不另写数字：`backend/scripts/generate_model_budgets.py` 从登记表生成
  `frontend/src/lib/model-budgets.generated.ts`，`request-timeouts.ts` 只做
  「超时 × 尝试次数 + 固定余量」的推导。陈旧会被 `backend/tests/test_model_budget_declaration.py` 判红。
- 机检 G13（`backend/tests/test_model_budget_gate.py`）：调用点不传 `budget=`、传了非登记表的值、
  自带 `max_tokens`/`timeout_seconds` 数值字面量、或在模块级声明 `*MAX_TOKENS` 常量，一律失败。

取舍：

- 四个原本「什么都不写」的动作按**今天 provider 路径实际发出的值**（2400/30 s）登记，不改行为；
  30 s 没有放大，因为这些路由没有声明前端窗口、吃的是 60 s 传输默认值——后端预算超过它会让前端
  先判死而后端继续跑（#149 R-02）。放大需要同一次改动里加窗口 + 一次实测。
- 删环境变量是一次可见的配置面收缩：以前靠设环境变量救传来的安装，现在要改登记表并重新构建。
  这是「预算只有一个所有者」的代价，写在这里而不是留在代码里当兼容层。

后果与失效边界：数值要变，改 `model_budget.py` 并附实测；前端窗口自动跟随，不需要第二次改动。
若将来出现「同一动作需要按租户/按调用区分预算」的真实需求，那是一个新的产品决定，不是把数字
写回调用点。

## 2026-12-07：资料摄取不再有 `parsed` 中间态（#553 T11a）

背景：`documents.status` 曾经有三个值，其中 `parsed` 只是「正文已落盘、chunk 还没校验」的人为
中间态，它的存在完全来自两条独立连接分写（`document_ingestion.py` 与 `document_processor.py`）。
启动恢复 `recover_parsed_documents` 只在崩溃时把它推向 `ready`，且不校验 chunk、不更新
`metadata.json`，于是 0 chunk 的坏文档会被晋升成可读资料，随后在组织/出题阶段异常。
`find_document_with_same_source` 命中未就绪的 `parsed` 行还会阻断同一份资料的重新导入。

决定：

- 摄取改成单事务直接提交 `ready`：解析在事务外，正文、chunks、完整性校验与 `ready` 在一个
  `BEGIN IMMEDIATE` 内落库。0 chunk 在写盘写库前就被拒绝（`NoChunksError`）。
- 删除 `parsed` 状态与 `recover_parsed_documents`。`metadata.json` 与数据库不再有第二个写入方
  在同一次摄取里各写一半。
- 迁移 `m0553_document_ingestion_status` 一次性收敛历史行：**有非空 chunk 的历史 `parsed` 行改成
  `ready`；一个非空 chunk 都没有的改成 `failed`**。

数据行为变化与被影响的存量范围：

- 只有历史库里真实存在的 `parsed` 行受影响，新上传不可能再产生 `failed` 资料：摄取失败直接在
  请求上返回 `422 NO_TEXT_EXTRACTED` 或 `500 DOCUMENT_PROCESSING_FAILED`，**不建 `documents` 行**。
  所以 `failed` 现在的含义是「迁移时确认没有任何可读正文的历史资料」。
- 收敛成 `ready` 的行只加了一个状态值，正文、chunk 与 revision 没有变化，组织与出题行为不变。
- 收敛成 `failed` 的行在本次迁移前就是读不出内容的资料，任何依赖 chunk 的操作（组织教学、出题、
  生成讲解）本来就无法用它产生结果。变化是它不再显示为一个永远不会推进的中间态，而是显示为
  「解析失败」，与资料列表里的其它失败语义一致。

现有重试方式（本轮实跑核对，不是推断）：

- `POST /api/documents/{id}/reprocess` **不校验 `status`**，`failed` 行可以重试。它需要原始上传文件
  还在磁盘上，否则返回 `409 SOURCE_FILE_MISSING`。
- 对确实是「文件里没有可提取文字」的那批行，重试不会变绿：同一份文件仍然产出 0 chunk，
  `replace_document_content` 在持久化前抛 `NoChunksError`，接口返回 `422 NO_CHUNKS`。
  这是有意的：**重试不能把没有正文的文件变成可读资料**，补救方式是换一份有可提取正文的源文件
  重新上传（同一路径改了内容会得到一份新资料）。
- 缺口：资料页在非 `ready` 行上只给「查看已有历史」，没有「重新解析」按钮（`UploadPage.tsx`
  只在 `status === 'ready'` 时渲染 `MaterialActions`）。API 层可重试，UI 层没有入口。
  这是已知缺口，单独开票处理，不在这里假装已可用。

代价与失效边界：`documents.status` 只剩 `ready`（以及迁移产出的历史 `failed`）两个取值，任何按
`parsed` 写的代码路径都失效——这是有意的减法。若将来引入「上传后异步解析」的真实需求（大文件
后台解析、可恢复进度），那是一个新的产品决定，需要一个新的、有生命周期的状态，而不是把 `parsed`
从历史里请回来。

## 2026-12-07：题包错题共用资料单元的那一张 FSRS 卡（#577 T12b）

背景：`fsrs_cards` 里并存两套卡片命名空间。标准答题、到期复习与写守卫都按「复习目标」的
`release:<unit>` / `release:objective:<版本>` 找卡（#289 的 `review_target` + `release_projection_service`），
而结构化题包给每个题项造了 `pack-card-<pack>-q-<n>`，按题项各自推进一条 FSRS 计划。同一个资料单元因此
可能同时有三四张卡：到期队列把其中任意一张派给学习者，写守卫却按目标判归属，同一道题的作答回执与今日
队列指向的卡可以不是同一张（R-02 / O-04）。

决定：

- **卡片身份只有一个定义**：`release_projection_service.practice_card_id`
  （`release:<unit>` / `release:objective:<版本>`）。题包作答经
  `record_answer_for_release_in_connection` 排期，与标准答题、线程挑战同一条路径；题包不再给题项编卡片 id，
  下发的 `PracticePackItem` 不含 `cardId`，提交回执里的 `cardId` 是这张单元卡。
- **同一 `(answer_attempt, rating)` 只算一次**：`fsrs_review_history.attempt_id` 记录评分来自哪个 Attempt，
  `(card_id, attempt_id)` 上有部分唯一索引；重放返回已提交的卡，不重复推进计划、不改 `due_at`、不写第二条历史。
- **历史 `pack-card-*` 收敛，不删除复习历史**：`m0577_pack_card_release_identity` 把每张历史题包卡并进它
  自己目标的 release 卡——复习历史与 `release_review_attempts` 改成指向新卡，被并卡取**较晚的一次排期**
  （`last_review_at` 大者）与两者 `review_count` 之和，`created_at` 保留目标卡的。无力化身份（两个目标都为 NULL）
  的残留行会让迁移直接失败，而不是悄悄留成孤儿。

被影响的存量范围与数据行为变化：

- 存量库里真实存在的 `pack-card-*` 行会被合并；`fsrs_review_history` 的行数**不减**，只有 `card_id` 变。
  空库升级是纯 no-op（没有可并的行）。
- 新作答不再产生 `pack-card-*`。同一个单元的多道题包题共用一张卡：三分钟窗口内的重复作答只推进一次计划
  （这是 `derive_release` 与写守卫一直用的窗口规则，题包以前绕过了它）。
- 历史冻结题包 JSON（`study_thread_receipts.result_json`）里仍留着当年的 `cardId` 字符串。它是 write-once
  回放缓存，不是卡片归属来源；下发投影不再读它，也不再对一个题项报出卡片 id。

不做/失效边界：不换 FSRS 算法与库，不合并语义不同的记忆单元（unit 目标与 objective 目标仍是两张卡），
不动 `study_thread_receipts` 的保护触发器。`scripts/verify-desktop-cua.py` 的第 6/8 步当时仍按「每题一张卡」的旧
命名空间推导期望，需要 Windows 便携包 lane 重写；本轮没有运行它，不把它当作已验证。

补（#590）：那条 lane 的第 6/8/9/10 步已按本决定重写。卡片身份改读应用自己写下的值（作答回执 `cardId`、
`fsrs_cards.id`、`fsrs_review_history`、`release_review_attempts`、`learning_observations`），用第 5 步作答前的
rowid 水位把本次写入与历史数据分开，不再拼任何卡片 id。

同时按产品的真实写入路径改正了两条旧期望（读码 + 后端 probe 核对：题包作答走 `_schedule_practice`，
只写复习历史，不写 `release_review_attempts`）：

- 题包作答是学习，不占当天的复查额度，所以那张卡当天仍在今日到期卡上；计入每日额度的只有复查提交
  （`_rate_answered_card`）与闭卷自查（`record_due_recall_in_connection`）。第 6 步因此断言「答错的题在队列上」，
  第 9 步从这条队列入口进复查页。
- 一旦复查计入，`reviewed_release_targets_since` 把该目标放进排除集，`_select_today_reviews` 与写守卫
  `review_card_eligible_in_connection` 共用它，所以同日只剩这一次复查。第 10 步把这条约束变成可测断言：
  重启后卡、复习历史、当天 counted 复查都不许多，队列也不再派这张卡。跨日复查不在单次运行内，仍是缺口。

#590 这一轮同样**没有**在 Windows 便携包上跑 6/8/9/10 步（该 lane 没有 Windows/WebView2），仍未验证。

## 2026-12-07：测试不得写真实用户目录，这条改成机器判定

背景：上一轮发现后端测试能通过两条路径写到开发者真实的 `~/.zhifan`：一条是把
`desktop_config_service.CONFIG_DIR` / `CONFIG_FILE` 按值绑在模块里（重定向
`config_dir.CONFIG_DIR` 到不了它），一条是子进程从 `HOME` 重新算配置根。当时的隔离是
「记得 patch 这些常量」，所以只要有人漏一处、或者分支落后于修复，就会重犯——T12a 的候选分支
就是这样重犯过一次，靠 rebase 才干净。

决定：

- `config_dir.CONFIG_FILE` 这个常量删除，改成 `config_file()` 每次从 `CONFIG_DIR` 推导。
  同一个根只留一个答案。`desktop_config_service` 改成调用期读 `config_dir.CONFIG_DIR` 与
  `config_dir.config_file()`，不再持有任何一份拷贝。
- 新机检 G14（`backend/tests/test_architecture_gate_config_root.py`）：`app` 内不得
  `from app.services.config_dir import CONFIG_DIR` 按值绑定，`config_dir.py` 之外不得重新声明
  `CONFIG_DIR` / `CONFIG_FILE`。带负向测试，被 `scripts/verify.sh` 按路径收集。
- `backend/tests/conftest.py` 把 `HOME` / `USERPROFILE` / `HOMEDRIVE` / `HOMEPATH` 指到会话临时根，
  子进程（`python -m app.ipc_worker`）因此与父进程解析同一个配置根；会话结束时对**两个真实根**
  （仓库 `data/` 与真实 `~/.zhifan`）做结构性指纹比对（目录名集合 + 每文件 size/mtime_ns/sha256），
  有任何差异就让整个会话失败并打印差量。
- 指纹比对抽到 `backend/tests/isolation_fingerprint.py`，并带自己的负向测试
  （`backend/tests/test_isolation_guard.py` 证明新增文件、删文件、同大小改写都会红）。守卫不能靠
  「看起来没写」成立。

取舍：隔离从「patch 列表」变成「一个解析点 + 两层判定」。代价是会话级 fixture 变重（要在开始和
结束各走两棵树），收益是漏 patch 与补丁打错地方都不再能静默通过。不引入新框架：仍是一个 `ast`
检测函数加一个指纹函数。

后果与失效边界：`CONFIG_FILE` 这个名字不再是常量，任何 `from app.services.config_dir import
CONFIG_FILE` 会直接导入失败——这是有意的收缩。指纹比对按字节比，所以会话期间真实 `data/` 或
`~/.zhifan` 被别的东西写（例如同时开着桌面应用）也会红；那时应当停并发，而不是放宽守卫。

## 2026-12-08：题包卡片身份收敛留下的旧 id 保留在别名表里（#577 复审）

背景：上一轮的 #577 收敛把历史 `pack-card-*` 卡的复习历史与 `release_review_attempts` 改指到目标卡，
然后**删掉了旧卡行**。历史评分行没丢，但旧卡各自的 FSRS 状态再也无法从任何 id 反查——不可逆的数据删除
属于人的决策边界，所以这一轮把删除改成可解析的合并。

决定：

- `m0577_pack_card_release_identity` 在删旧卡行之前，把每一对「旧卡 id → 目标卡 id」写进
  `fsrs_card_id_aliases(old_card_id PK, card_id, source_migration, migrated_at)`，`source_migration`
  记下是哪一步做的合并。表在建库时就存在（即使没有可并的卡），所以空库升级仍是纯 no-op。
  `old_card_id` 不设外键（它指向的行已经删了），`card_id` 设 `RESTRICT` 外键，别名不可能活过它指向的卡。
- **只有一个解析入口**：`fsrs_repository.resolve_card_id(conn, card_id)`。卡片的读（`get_card`、
  `list_reviews`）与评分写（`record_rating_in_connection`）都经它，所以旧 id 与合并后的 id 指向同一张卡，
  任何调用方都不按前缀自己猜。没有别名行的 id 解析到自己，存量调用行为不变。
- **为什么这是收敛而不是删除**：卡片身份收敛的目标是「一个复习目标一张卡」，内存状态必须落到那一张上，
  所以旧卡行不会保留；但「旧 id 还指得回那张卡」是收敛的一部分——复习历史与 `release_review_attempts`
  的行数不减，评分不重算，旧 id 仍能打开它继承来的历史与计划。删除会丢的是这条可追溯性，不是行数。

被影响的存量范围与数据行为变化：

- 升级后旧卡 id 是**别名**而不是卡：`fsrs_card_id_aliases` 里有行的 id 读卡返回目标卡，
  `list_reviews(旧 id)` 返回合并后卡的全部历史。写入走旧 id 会推进目标卡，不会再产生 `pack-card-*` 行。
- 别名表被删或被改指时，解析跟着表走（`test_pack_card_identity_migration` 的正向/负向两条用例：
  删行后旧 id 解析到自己且读不到卡，改指后解析到被指的那张卡）。

不做/失效边界：别名只有一跳（`pack-card-*` → `release:*`），一次性合并，不做链式解析；不建按天/按目标的
反查索引（当前没有这种读法）；不换 FSRS 算法与库；不删任何历史行；不改 `0576`、不动
`study_thread_receipts`。

## 0578 迁移收敛前记录非法枚举原值（#580）

0578 在覆盖非法枚举值前逐行写入应用日志，记录迁移名、表、行 ID、列及其新旧值。日志用于诊断，原值在覆盖后无法从数据库恢复，这是该迁移已知的不可逆变更。

## 0579 用 SQLite 保证资料单元的当前线程唯一（#407）

普通打开复用绑定仍可定位的最早线程。显式创建允许新建同来源的线程，其中最早的可用线程仍能被普通打开复用。换版或段落变化可以让现有线程失去绑定资格。

`0579` 从冻结来源派生查询列，把通过当前资料、单元和段落校验的首条线程写进 `study_thread_current_bindings`。这张表只存每个单元选中的线程，复合主键提供部分唯一索引的效果。触发器在源数据的写事务内更新键，所以原有冻结指针仍可供历史查看。

回填按 `(created_at, id)` 决定占键线程。每条重复线程继续保有原 ID、笔记和对话。迁移日志记录重复线程与占键线程的 ID。当占键线程失去资格时，其余可定位线程仍按原有顺序参与选择。

## 2026-12-08：主动、自适应、长期个性化教学（产品行为裁决）

背景：产品讨论从 Why/What 到 How，先后模拟了 DDIA 系统学习和三天数据库期末复习。前者暴露局部纠错/反复验证压倒主线与停止意愿；后者暴露答对可能猜测、错误与不知道不能机械映射教学策略。模拟回答有意覆盖不同反馈，不是用户真实学习证据。

已裁决的取舍：

- 共享控制，而非纯用户驱动的 AI 阅读器或强制自动授课：统一教练主动组织教学，用户保有最终决定权。
- 自适应帮助，而非一律直接答案或一律追问：最小充分干预，用户要求直接答案时尊重其选择；允许跳过、暂停、结束和延后验证。
- 动态证据诊断，而非单次正确率或固定长期画像：即时表现、相关历史、最小必要验证共同服务教学决策；诊断是可修正的假设。
- 根据学习目标选择修复、发展、保持及相应媒介，而非为每个策略建设独立流程；以整体学习价值约束局部干预。
- 目标相关的独立输出（含费曼式解释、作答、实践与迁移）是验证核心；区分辅助、猜测可能性与延迟保持，不追求统一掌握率。
- 修订原「随着用户能力增长逐渐减少 AI」的设想：长期价值是利用积累的知识背景与历史教学经验改善教学适配；学科熟悉度、策略熟悉度和通用学习能力不是同一变量。不要求每次学习证明通用能力增长，不以使用时长降低辅助，不固定视觉/文字学习风格。

权威归属：产品定义见 [PRODUCT_DEFINITION](PRODUCT_DEFINITION.md)；详细用户行为及模拟验收见 [PRD](PRD.md) §3.5；证据与解释边界见 [LEARNING_MODEL_V1](LEARNING_MODEL_V1.md)。本条不替代 2026-11-30 的单一 AI 原生主线及确定性能力保留裁决。

待定：目标粒度（建议以有意义的学习目标组织）、教练教学决策与正式运行时 Policy 的协调、记忆调度及 Dreaming 的具体机制、教学覆盖与可靠性方案。跨学科、跨天和长期真实效果尚须验收。当前只收敛产品文档；无新增实现、重构、调度器、数据库变更、派工、合并或发布授权。后续先对照现有实现分析最小差距，再逐项讨论技术方案。

## 2026-12-08 · 教学技术原则正式裁决

- **来源。** 承接 2026-12-08 的产品候选与五轮技术讨论，以当轮主线关键调用链复核实际边界。产品负责人在 PR #631 收口时通过五轮原则；本条记录正式裁决，不扩大到具体机制。前一决策的「仅记录产品行为、技术边界待定」仍是当时的历史记录。
- **取舍。** 分开日常教法选择、正式判定和受控执行，保留领域事实所有者以及现有运行时、兼容路径和 FSRS；不预设某种教法必需一个模块，也不从长对话摘要生成学习事实。范围与理由引用 [学习模型](LEARNING_MODEL_V1.md)、[架构契约](ARCHITECTURE_CONTRACT.md) 与 [线程读契约](architecture/STUDY_THREAD_AGENT_READ_CONTRACT.md)，不再另立规范。
- **为什么这样收敛。** 现有运行时和领域边界已经能承载精准现场、一次记录、多用途解释与无模型恢复；当前缺口不证明需要第二策略引擎、新记忆层或替换运行时。[当前范围](CURRENT_PRODUCT_SCOPE.md#21-教学技术收敛核对2026-12-08-静态基线-aa790c0) 留存源码差距；[未决索引](README.md#72-未裁决裁决前不要选边) 保留需要产品或实验裁决的事项。
- **授权边界。** 本次仅确认原则并收口文档；不改变业务行为、验收状态、正式 Policy 的实施或未来开发授权。合并仍须产品负责人另行授权。

## 2026-12-10：冻结协议 §8 以实现为准，并改成不变量 + 枚举 + 变更记录（#638）

背景：`DESKTOP_IPC_PROTOCOL.md`（FROZEN，2026-11-03）§8 的白名单列 6 条，宿主实际注册 11 条。差的 5 条是
`get_diagnostic_log_info`、`clear_diagnostic_logs`、`record_frontend_workspace_visible`、
`record_frontend_settled`、`open_generated_html_preview`。这份文档自称冻结，但它列的是一份实现清单，
所以宿主一换它就漂移：Tauri 宿主在 `1a511384` 删除，`f9ba3e8e` 换成 Go 宿主，注册点从
`frontend/src-tauri/src/lib.rs` 变成 `desktop/main.go:79`。

要解决的问题：§8 与实现不一致。两个方向都合法——改协议，或按协议收敛实现——必须选一个并写清依据。

决定：**以实现为准更新协议**。判据（白名单的目的是限制宿主可转发的路径面）未被削弱：5 条新增都不接受
调用方传入的 `path` 或目标，可转发的 `/api/` 路径面仍然只有 `ipc_send`。

- 选项 a（采用）：把 §8 按实现更新，并改成三层——不变量（规范句）/ 权威枚举（11 条，带分类与注册点）/
  变更记录。
- 选项 b（不采用）：把 5 条从实现里删掉，让实现回到协议的 6 条。这 5 条有真实调用方（诊断页、前端事件、
  解释器 HTML 预览），删掉是删功能，不是收窄权限面。

为什么不是「在原 6 条后面追加 5 个名字」：这份文档已经因为把实现清单当规范漂移过一次，追加名字只保证
这一次对得上，下一次宿主迁移照样变成假话。改成三层后，冻结对象是**不变量**那一层；枚举层明确写
「本清单以实现注册为准，实现新增命令必须同时更新本节」并给出文件:行注册点，对不上时可以直接判红。

同时修正的失真：§8 原第三句「capability 只对 `main` 窗口开放」已不成立——Tauri capability 换成 MyGo 的
权限模型（`MYGO_HOST_CONTRACT.md` N12）。不变量保留（不得出现可被渲染进程传入目标的通用执行/打开入口），
只把表达方式改到现状。`protocol: 1` 不变：帧、超时、取消与终态语义都没有动。

不做/失效边界：不改 `desktop/**` 与 `backend/**`；不动 §4/§5/§9/§10；不因为「没用到」删实现里的命令。
本条不改变「宿主只做进程、请求关联、超时、取消、大小限制、错误分类」的既有分工。

## 2026-12-10：#518 第 2 条，复习排期身份继续绑学习目标（#518）

背景：#518 验收第 2 条写的是「同一道题在『卡片』『作答』『复习』三处读到同一个题面 id」。真实模型跑通
场景 A 后，卡片与作答那一侧确实是被绑定的题面 id（`practiceQuestionId`），但复习那一侧是按学习单元排期
（`fsrs_cards.learning_unit_id`，`backend/app/storage/fsrs_repository.py:25`），不按题面 id。
措辞与实现不完全对应，需要确认改哪一侧。

决定：**保持「一目标一卡」**。复习排期的身份继续绑定 LearningUnit / Objective 版本，不改成绑定题面 id。

取舍：

- 绑题面 id 会让同一目标下的每道题各拿一张卡，复习量随出题数增长；而 FSRS 的状态（由遗忘曲线推出的
  下次到期）描述的是「这个目标还会不会」，不是「这道题还会不会」。
- 绑目标后，同一目标换题面时接着用同一张卡的历史；绑题面 id 则每次换题都从新卡开始，等于把历史清零，
  而「换了一道题就说明已经掌握」没有证据支持。
- 「同一题面 id 在三处一致」仍然成立，只是「复习」那一处的读法改为按目标读：它回答的是这组题共同服务的
  那个目标何时该再练，题面 id 只在卡片与作答之间要求一致。

受影响：`fsrs_card_id_aliases`（0577）的旧卡别名解析与「一个复习目标一张卡」的收敛口径不变
（`fsrs_repository.resolve_card_id` 仍是唯一解析入口）。

不做/失效边界：不改 #518 其余验收项；不改排期算法与卡身份迁移；本条只固定身份绑定的粒度。

## 2026-12-10：#510 取消语义走请求级 abandon 旗标，检查点在 COMMIT（#510）

背景：#510（#149 的 R-01）实测：取消之后后端仍把写操作执行完——`ipc_worker.py` 的 `task.cancel()` 只能
取消 asyncio 任务，杀不掉线程池里的同步 handler，而写路由绝大多数是 `sync def`。三条路代价不同：
把写路由全改 async；请求级 abandon 旗标；传输层不再声称「已取消」。

决定：**以路线 2（请求级 abandon 旗标，边界在 COMMIT）为已定语义**，不再在三条路之间选。

- 旗标的所有权在请求作用域与提交点：`backend/app/storage/write_scope.py` 把「这次调用已被答复」交给
  `WriteGuardedConnection`（`database.py:307` 用它建连接），两条提交通道——显式 `connection.commit()`
  与 `with connection:` 的隐式提交——都在提交前读这个旗标。
- **已 COMMIT 的事务保持提交**，不回滚、不补偿；未 COMMIT 的不得提交；改动了零行的事务不被拒，
  所以被取消的读不会在路上变成错误。这是 `ARCHITECTURE_CONTRACT.md` §9.3「不能用超时或仅丢弃结果
  声称完整业务取消」的落地方式。
- 宿主不参与：`MYGO_HOST_CONTRACT.md` 的 N10 已把宿主范围收窄为「只保证取消帧的顺序，不得加补偿写、回滚或第二次写」。

#677 只是这条语义的证据文档（99 条写入口清单、check-point 表与真实竞争测量），不是另一条路线，也不改运行时。

不做/失效边界：#510 **继续开放**——剩余验收（逐 checkpoint 方案文档、真实写挂起时收到 cancel 不提交的
真跑证据）在 #677 收口；运行时实现由 #629（`9b174b45`）落地，本条不重复授权改动。不改 FSRS、
不加第二个调度器或治理层；错误码沿用既有。

## 2026-12-10：协议 §8.2 的注册点不再被当成授权来源（#686）

背景：#682 把 `docs/DESKTOP_IPC_PROTOCOL.md` §8 重写成「不变量 + 权威枚举 + 变更记录」三层，但枚举层
仍写着「本清单以实现注册为准，实现新增命令必须同时更新本节」（原文见本文件 2026-12-10 的 #638 条）。
独立审查（codex `gpt-6.2-sol` high）对 #682 判 `CONCERN` 而非 `WRONG`：§8.1 第二条「多一条命令就是一次
协议变更」还在，所以「以实现为准」并没有真的授权任何东西。问题出在别处——`mygo.BindAs` 会把
**每一个导出方法**变成一条命令，审查者若按「路径校验 + 11 行表」对照，就会漏掉根本没有 `path` 参数的能力。

决定：**注册点只用来核对，不授予权限**；并给两条不经 `ValidatePath` 的命令单独立一节。

- §8.2 标题改为「注册点用来核对，不授予权限」。与表对上只说明本节没漏记，对不上就是 §8.1 第二/三条的
  违规，**不属「文档滞后」**；「实现先行、文档追认」不算获准。
- 新增或放宽一条绑定，**先获准、再改实现**，然后才更新本节。授权按 `docs/GIT_WORKFLOW.md` 的
  「Task authorization」与「Authority and enforcement」取得；`docs/REVIEW_POLICY.md` §2 只规定
  **何时**派只读独立审查，它本身不是授权（该文件从来没有「治理元变更」这一条，原文引用已一并拆开）。
- 新增 §8.2.1：`clear_diagnostic_logs`（删除）与 `open_generated_html_preview`（落盘 + 交系统 handler）
  没有 `path` 参数、不经过 `ValidatePath`，白名单对它们的约束只剩「命令名 + 参数形状 + 副作用边界」，
  必须各自按副作用审一遍。副作用边界见该节与 `docs/DIAGNOSTIC_LOGS.md` §3、§5、
  `docs/EXPLAINER_HTML_EXPORT.md` §1、§3。

不改写旧条的原因：本文件是追加式历史，**旧条原文保留**（见文首读法）。上一条 #638 记录里那句
「本清单以实现注册为准」是当时协议的原文，保留它是为了留证；它自本条起失效，读完上一条请读到这里。

同时修正的失真：路由总数 98 → 99（`docs/reports/ISSUE510_CANCEL_SETTLEMENT.md:7`：本版 99 条、
96 同步 3 异步，唯一新增 `POST /agent/runtime/retry`）。

不做/失效边界：本条不新增命令、不改 `desktop/**` 实现、不改 §8.1 的不变量与 11 条枚举的注册点；
「新增宿主命令由谁批准」仍是**没有写下来的规则**，本条只把要求写明、把授权指向既有两节，没有替它发明
一个批准者。§8.2.1 的 `#8` / `#11` 交叉引用目前没有机检，另开票处理。

## 2026-12-12：教材问答的模型调用要记账，`provider_calls` 因此不再只属于 run

背景：`provider_calls.run_id` 外键指向 `agent_runs`，所以只有 run 发的调用可记账。教材问答
（`POST /api/documents/{id}/ask`）经 `model_access.require_client()` 直连模型，没有 run 也没有会话，
它的调用此前一行都不写。后果不是少一张报表，而是「模型真的被调用」在这条路上**没有任何数据库证据**：
调用次数、失败次数、花费都不可观测，而 `/api/agent/usage/*` 恰好读的就是这张表。

决定：`run_id` 放宽为可空，并加一列 `source`（`agent_run` / `document_ask`，默认 `agent_run`）。
记账所有者仍是 `UsageService`，只是多一个 `run_id=None` 的入口。

- 外键不删：SQLite 的外键对 NULL 满足，run 发的调用照旧被 `agent_runs` 约束，没有 run 的调用是合法行
  而不是假引用。
- `source` 显式写，不靠「`run_id` 是否为空」推断。默认值让所有旧行继续表示 `agent_run`，也让尚不认识
  这一列的读取方看到一个合法的表。
- `/api/agent/usage/daily`、`/by-model` 默认只统计 `agent_run`，新参数 `includeNonRun=true` 才把直调
  算进去。理由是**run 的合计不能因为一次 run 没发的调用而悄悄变大**；响应里回显 `includeNonRun`，
  调用方不用猜自己拿到的是哪个口径。
- 只有真的调了模型才写行：`answered` → `ok`，`llm_failed` → `error`，`no_context` 与「没有可用模型」
  不写。检索没命中时模型根本没被调用，记一行就是把没发生的事写成测量值。
- 迁移 0581 重建整表（SQLite 不能就地改外键），拷行时一律标 `agent_run`；索引 DDL 从 `sqlite_master`
  读回，避免这一步漏掉后来加的索引。备份与回滚按 `~/AGENTS.md` 的 `x-ui.db` 同类规矩：`cp -a` +
  一致性快照在写入前完成，失败即回滚。

不做/边界：本条不给教材问答造 `agent_runs`／`conversations` 行（那会污染 run 历史与「一条消息一个 run」
的不变量），也不把 agent run 的记账改成每次 HTTP 调用一行。`source` 目前只有两个取值，第三种调用形态
出现时加值并同步 §使用口径，不加「其它」兜底值。

## 2026-12-12：无资料目标的题包练「目标版本」，但不算该目标的仪器作答

背景：`study_thread_practice_pack` 只认资料区间，所以无来源线程（#288 自由探索入口）
在密封能力目标之后仍然不能在题包里练（422 `thread_has_no_source_unit`）。#718 要求
「无资料目标也能练」，而同一目标版本已经被 #286 赋予了唯一一种可执行仪器：
`criterion_text_v1`（`questions.learning_unit_id IS NULL` + `objective_version_id`
绑定，作答经 `retrieve_text_set_v1` 判据进证据账本）。

可选方案：

1. 把题包的题面绑到该目标版本（`questions.objective_version_id = <版本>`）。复查身份
   与证据投影都能免费复用，但必须放宽 `_admit_material_free_question` 那条「无资料目标
   的仪器只能是它自己的冻结判据文本」的准入不变式；后果是模型写的选择题会被当成该目标
   仪器的作答进入证据账本（按判据比较，选择标签必然 `not_met`），一次练错就可能让该目标
   的覆盖结论变成 `contested`。
2. 新增第二套「目标题包」服务/表。
3. 题包多一种 source：**目标版本**。题面的 Question 既不命名单元也不命名目标版本；题包
   回执记录目标（`objectiveVersionId`），复查卡由 release 所有者按该目标排期
   （`release:objective:<版本>`）。

决定：选 3。

- 卡片 id 与「新建/评分」规则仍只在 `release_projection_service`（`practice_card_id`、
  `_schedule_practice`），题包只声明目标，不拼 id、不自己建卡（§4.6.1：转换的唯一所有者不变）。
- 题面包不新增表、不新增服务：仍是 `study_thread_practice_pack` 的一个 source，目标判定
  拆到 `study_thread_pack_target`（同一个 owner，只是职责切分）。
- 题面包的 Attempt 因此**不进**目标版本的证据账本：`interpret_attempt` 对「没有显式目标」
  的题面返回 `no_explicit_objective_target`（`unbound`、`excluded`），这是既有规则，不是新加
  的排除名单。要让练习计入目标证据，属于 #719（证据关联）而不是本条的顺带结果。

不做/边界：不改 `_admit_material_free_question`，不改目标仪器的准入不变式，不把题面包的
Question 绑到目标版本；换境题/闭卷自查对无资料目标的 409 仍是 #719；同一个目标版本的多道
题包题共享一张复查卡（与单元题包同一规则，#577）。

## 2026-12-13 桌面导航、默认首页与连续复习

2026-11-24 已确定学习入口，#223 之后仍需明确打开根路由看到的内容。直接进入某个线程容易跳过今天到期的复习，空白用户也没有可恢复的线程。产品负责人确认采用「今天」作为 `/` 的默认首页，保留 `/threads/:threadId` 的学习上下文和深链。本次裁决同步更新 2026-11-24 的单入口约定和 #159 中目标的展示位置。

按 v8 提前实施「今天 / 资料 / 练习 / 笔记」。展开侧栏保留最近在学和底部设置。将目标、导入、章节树移入「资料」，将按资料练习、闭卷回忆、薄弱点和作答记录收进「练习」。已有业务页面和深链继续可用。

首页只读汇总到期卡、手动排期与复习会话。各来源的完成条件保持独立。只有到期卡使用服务端排序连续作答，刷新失败不得重复提交。首页行动复用现有计划，不新增计分或调度规则。约定见 [PRD](PRD.md) §5 和 [UX 基线](UX_BASELINE.md)。

## 2026-12-13 教练看得到「当前未提交的题」与「真实到期」（#743）

[ADR-agent-learning-loop-continuity](decisions/ADR-agent-learning-loop-continuity.md) 第 9 条曾把「到期事实」留成未决：当时后端没有到期投影的所有者，快照因此写死 `review.due = {"state":"not_provided","reason":"owned_by_overview_local_calendar"}`，并要求「谁拥有该投影」先决定。之后 #577/#719 一侧已经有了这个所有者：`study_thread_due_review.due_review_for_thread(conn, thread, now)`，它按线程的 source 单元返回 `dueReviewCount` / `dueItems`（已按到期时间升序）/ `nextDueAt`，并且已经在线程 bundle 里。

决定：

- **到期只按线程投影**。有线程时 `review.due` 给出 `dueReviewCount`、`nextDueAt`（原样透传）与 `earliestDueAt`（取所有者已排好的 `dueItems[0].dueAt`）。Agent 侧不比较日期、不重排、不另算本地日历日；前端 `overview-facts.ts::dueBucketOf` 的「今天到期」分桶仍是它自己的规则。没有线程的上下文（只有目标或资料）保持原来的 `not_provided` 形态，因为它没有可引用的线程所有者。
- **当前题来自题目所有者的作答前投影**。线程 bundle 的 `activeChallenge`（`study_thread_challenge_projection.challenge_dict`）原样进入 `observed.activeChallenge`：题面、交互模式、声明选项、冻结题号，不含任何正确键；题面按既有 600 字预算截断并带上截断标记。没有未提交题时是 `null`，没有线程时是 `not_provided`——两者不能互相冒充。
- **读取仍只有一条线程读入口**。两个事实都从 `study_thread_service.get_thread_bundle` 的既有返回里取，经 `ThreadContext` 的非 wire 字段（`activeChallenge` / `dueReview`）交给学习状态投影；不为它新增第二条 Agent 侧线程读表，也不新增缓存或后台投影。

不做/边界：不改 FSRS、不改复习排序、不改前端到期分桶；`nextScheduledAt`（复习会话排期）与 `review.due.nextDueAt`（FSRS 卡片的下一张到期）是两个不同事实，各自由自己的所有者给出。

## 2026-12-15：双视角 AI 教练与动态主动性（产品行为裁决）

背景：2026-12-08 已裁决主动、自适应、长期个性化教学行为，确定统一教练、用户最终控制权与证据边界。产品负责人进一步确认《知返下一代 AI 教练产品与技术决策基线 V2》：知返不应只做单点教学，也不能只停留在“今天有到期题”的被动提醒；需要在同一教练中同时提供**全局学习导航**与**局部任务指导**，并把主动性定义为可调整的偏好与情境判断。

已裁决的取舍：

- **产品定位与理念**：知返是以学习者真实状态和可核查证据为基础，能够发现知识缺口、诊断能力瓶颈、指引学习方向，并通过实践帮助学习者逐渐具备独立学习能力的 AI 教练；核心理念是**学习降熵**。
- **两大并列核心能力**：全局学习导航回答「现在应该学什么、为什么、下一步最值得做什么」；局部任务指导回答「现在遇到的问题是什么、为什么解决不了、应该怎么解决」。二者同等重要，必须同时进入设计与验收，不得将其中一个降为长期附属功能；共享同一个教练与学习事实，不建两套 Agent、记忆或数据库。
- **视角协作与不确定性**：局部反复出现的问题可作为全局导航的假设线索，但模型假设不能直接成为正式 Evidence，单次错误不能直接判定长期能力缺口，不得自动创建 Goal、Objective 或任务；必须说明依据与不确定性，用户可修正或拒绝。
- **动态主动性**：主动程度取决于用户长期指导偏好（少打扰 / 适度指导 / 主动指导，可调整而非固定类型）、当前任务与使用情境、实际表现与独立能力；即时指令优先于默认偏好。用户可随时要求直接答案、分步带领、先自己尝试、暂不提示、暂停或结束指导，教练须立即遵守。专注时减少打扰，明确求助、重复受阻或不知道方向时可主动介入。禁止后台监控、强制授课或自动生成大量学习任务。
- **教学决策**：Learner State → Uncertainty → Diagnosis → Priority → Intervention → Action → Evidence → Decision → Updated State；不把所有错误归因于知识缺失，使用竞争性解释，仅当不同解释会改变教学决策时追加最小辨别动作；简单问题直接回答，尽可能回到真实任务，依实际表现调整指导，不以使用时长或交互次数机械减少帮助，也不要求每次交互都证明学习成长。
- **证据边界**：继续区分 `user_reported` / `system_judged` / `observed` / `not_provided`；用户报告完成不等于观察结果，辅助下完成不等于独立掌握，模型推断不等于正式能力事实。

与 2026-12-08 裁决的关系：本条**承接**而非推翻 2026-12-08 的主动、自适应、长期个性化教学裁决——统一教练、用户最终控制权、动态证据诊断、最小充分干预与教学/正式判定分工均保留，本条新增两大并列视角、动态主动程度偏好与跨语境推断的不确定性边界。

权威归属：产品定义见 [PRODUCT_DEFINITION](PRODUCT_DEFINITION.md)（`DEF-01`、`DEF-05`、`DEF-06`、新增 `DEF-08`）；行为见 [PRD](PRD.md) §3.5 与 §4 P0-06；正式决策见 [ADR-coach-dual-view-and-adaptive-initiative](decisions/ADR-coach-dual-view-and-adaptive-initiative.md)；阶段路线见 [ACTIVE_DEVELOPMENT_ROADMAP](ACTIVE_DEVELOPMENT_ROADMAP.md)；文档索引见 [README](README.md) §7.1。

不做/失效边界：本条是**产品行为决策，不是具体技术实现授权**。不新增第二个教练 Agent、调度器、第二套记忆、新数据库、后台用户监控或自动学习任务生成系统；不修改业务代码、测试、数据库 Schema、API 合同或 Skill 实现；不修改或关闭 GitHub Issue；不构成派工、合并或发布授权。后续实现仍须按 [ARCHITECTURE_CONTRACT](ARCHITECTURE_CONTRACT.md) 与 [GIT_WORKFLOW](GIT_WORKFLOW.md) 单独授权与验收。

## 2026-12-16：Python 注释禁令 ablation：收窄到 `backend/app`

测量（`origin/main@db42ee41`，按非 merge 提交）：禁令前 2026-12-01..12-10 有 437 个提交，其中主题涉及注释/comment 的 4 个（0.9%），后端新增注释行 1598 行（`backend/app`）/1629 行（`backend/tests`）；禁令后 2026-12-11..12-16 有 150 个提交，主题涉及注释/comment 的 13 个（8.7%），其中 10 个是纯注释清理跟进（约 6.7% 的非 merge 提交），新增注释行降到 `backend/app` 84 行、`backend/tests` 66 行。固定样本里清理提交多数同时改测试或脚本，且只把注释搬进 docstring/断言消息；生产代码仍有少量改名收益，但全仓范围让测试与脚本承担了大部分返工。

决定：收窄为只检查 `backend/app/**/*.py` 的新增行注释；`backend/tests/` 与 `scripts/` 允许注释。生产代码仍禁止新增注释，约束改用命名、类型、测试或 docstring 表达。门禁、测试与 [TEST_GATE](TEST_GATE.md) 同步修改；不再把“全仓 Python 注释禁令”作为 Agent 规则复述。

## 2026-12-19：模型显性决定可视化并用沙箱渲染静态 SVG（#1017）

背景：讲解此前由模板枚举和提示词选择 `steps/mechanism/param/process/trace/relation/vector`
形态，模型不显性说明是否需要图、为什么这样表达。当模型判断需要静态图解时应能直接给出，
同时不能放宽既有 iframe 沙箱与无网络边界。

决定：

- **可视化由模型显性计划决定**：模型响应与持久化的 `document.visualization` 保存
  `needed`、`type`/`medium`、`genre`、`rationale`、`learningIntent`；代码按计划与返回的
  `svg`/`scene` 载荷渲染，不按主题名词硬编码映射。计划元数据经 API 与前端
  `decodeExplainerArtifact` 可回查，旧工件缺字段时为 `null`。
- **静态自包含内联 SVG 走受信外壳**：模型只返回单个内联 SVG 片段，后端按静态 allowlist
  拒绝 script、foreignObject、事件属性、href/style/url()、外链与 DOCTYPE/注释/XML 声明后，
  套入固定 CSP、固定冻结样式与固定高度/笔记快照桥脚本（`SVG_VISUALIZATION_SCRIPT`），
  再进入既有 `sandbox="allow-scripts"`（无 `allow-same-origin`）的 iframe；不引入外部
  CDN、网络、依赖或宿主 API。
- **旧形态只读兼容**：七种既有形态与无 `visualization` 的旧缓存/响应继续可读；`demoShape`
  新增单一 `svg` 媒介形态，不按树/流程/图表逐个新增固定模板枚举。合同见
  [EXPLAINER_SVG_VISUALIZATION](EXPLAINER_SVG_VISUALIZATION.md)。

不做/边界：本裁决不实现模型生成的交互式 HTML/CSS/JS、动画或网络能力（留给 #1018），
不改 #1015 的代码围栏规则，不收敛或退场旧默认路径（留给 #1019）；不放宽 iframe 沙箱或消息
类型白名单。

## 2026-12-20：接入模型显式可视化合同并降级非法 SVG 载荷（#1026）

复用 #1017 候选实现并在当前分支重放，按 #1026 验收调整两处边界：

- 模型可显性选择不做图：移除“结构/树/层级/关系/流程/过程必须 `needed=true` + SVG、不得
  退回 steps”的主题关键词硬路由，模型按学习目标自选并可用 `needed=false` + 理由 + 文字
  讲解。
- 非法 SVG 载荷安全降级：不支持的标签/属性、事件属性、外链/网络资源、`foreignObject`、
  `style`、注释/XML 声明等被白名单拒绝后，不写入危险 HTML，而是降级为文字讲解并记录
  `demoFallbackReason: "svg:rejected"`；计划 schema/字段长度/载荷一致性错误仍拒绝且不写库。

## 2026-12-21：可视化能力分级与降级策略（调查后裁决）

背景：在 `6b1fbd5c` 上完成无真实模型调用的 L1/L2 能力探针与三个原型比较，用户确认采纳调查建议。

决定：

- **模板优先、SVG 兜底**：流程/机制、结构/层级、参数关系、算法追踪、几何/向量优先用受约束声明式模板，保留自由内联 SVG 作为受控兜底并补充几何断言；纯定义默认 `needed=false`，其余类别由模型按理由决定，继续禁止主题关键词硬路由。
- **文本替代始终随行**：讲解始终携带轻量文本替代/降级要点（模型顶层 `textAlternative`，投影到 `fallbackBlocks`），完整性按语义概念召回 >=0.9 门槛检查并输出缺失概念诊断；不在降级后再发起第二次模型调用。
- **降级不重试，协议错误至多重试一次**：安全拒绝（`svg:rejected`、`scene:<code>`、`mechanism:<code>`、`param:<code>`）直接接受降级结果且永不重试；仅协议错误（`INVALID_MODEL_RESPONSE`）、Provider 拒绝或健康视觉载荷缺少文本替代时最多重试一次，重试原因持久化到 `fallbackRetryReason` / `demoFallbackReason`。
- **#1018 交互式 HTML/CSS/JS 暂缓**：当前只做声明式模板与静态 SVG，不放宽沙箱/CSP。
- **L3 真实模型评测需授权**：首轮计划 20 条样本 × 2 臂 = 40 次调用，含 20% 重试预留最多 48 次；真实 Provider 调用仍需 provider profile、USD 预算、statement 与 sender，当前 `NOT RUN`。

证据：`experiments/visualization-capability/REPORT.md` 与 `capability_tiers.json`。实现跟踪见 #1065–#1068。

## 2026-12-23：业务正确性改由分层证据判定，不再靠人工试用代替

背景：产品负责人指出，业务正确性此前只能由他自己使用软件确认，这是不可复查的证据形式。要求建立从业务
不变量、状态转换、跨模块契约、投影一致性、端到端业务路径、真实运行环境到真人学习成效的分层证据。

决定：

- 新增 [BUSINESS_CLOSURE_EVIDENCE.md](BUSINESS_CLOSURE_EVIDENCE.md)，作为「一项学习功能是否业务闭环」的唯一判定与证据索引。七层证据各自保留原所有者，该文件只索引，不复述 [TEST_GATE.md](TEST_GATE.md)、[ARCHITECTURE_GATE.md](ARCHITECTURE_GATE.md) 与 [LEARNING_EVALUATION_PROTOCOL.md](LEARNING_EVALUATION_PROTOCOL.md) 的规则。
- 判定采用四类事实并列：确定性业务规则、跨模块事实一致性、真实运行路径、学习结果。四类互不顶替，缺一项即未闭环。
- 每条学习路径的记录必须同时含输入身份、revision、projection stamp、领域状态变化、失败语义、最终可观察结果；缺一项只能记 `PARTIAL`。
- 确定性结果、真实模型结果、桌面结果与真人学习结果分开报告，不得合并成一句「已验证」。
- 四项缺口（学习语义不变量登记表、学习实体状态转移表、跨投影一致性检查、projection stamp 落地）登记在
  [BUSINESS_CLOSURE_EVIDENCE.md](BUSINESS_CLOSURE_EVIDENCE.md) §5，不因本决定视为已实现。
- Agent 可以生成场景、性质检查、测试数据与 trace 对比，不替代业务判断，也不替代真人学习成果。

取代关系：不改写任何旧条。本条只补一层判定，不改变任何模块所有权，也不放宽 `VERIFIED` 的定义。
