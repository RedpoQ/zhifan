# 知返产品需求文档

## 1. 合同状态与职责

| 项目 | 值 |
| --- | --- |
| 适用版本 | Zhifan v0.2-alpha |
| 产品合同 | 保留 2026-10-09 Phase 0-B v1.1 核心范围；2026-10-22 补充启动体验与后续候选需求 |
| 代码核对基线 | `main@a827a59ad5f7c6e7d03cbe402d4bb71793d42606`；核对日期 2026-10-22 |
| 本文状态 | 文档更新待审；需求、实现、候选验收与发布分别记录 |
| 验证状态 | 当前阅读/回忆/AI/历史路径已有实现；历史真实模型试跑及部分 Windows 验收见 Current Scope，完整候选发布门禁尚未收口；本轮不运行应用测试 |

本文负责用户流程、P0 / P1 / DEFER 范围和验收合同，不指定数据库迁移、API schema、组件或解析依赖。[PRODUCT_CHARTER.md](PRODUCT_CHARTER.md) 负责长期定位，[LEARNING_MODEL_V1.md](LEARNING_MODEL_V1.md) 负责学习语义，[CURRENT_PRODUCT_SCOPE.md](CURRENT_PRODUCT_SCOPE.md) 负责实现与验证事实，[ACTIVE_DEVELOPMENT_ROADMAP.md](ACTIVE_DEVELOPMENT_ROADMAP.md) 负责阶段及授权。历史决策保留在 [DECISIONS.md](DECISIONS.md)。

## 2. 产品定义与用户

知返是本地优先的个人主动学习工作台，用户层循环为组织 → 理解 → 训练 → 复习。首要用户是学习课程、备考的大学生及围绕明确主题持续学习的自学者。

v0.2-alpha 使用 **Materials-first**。AI 是未来完整版的核心语义能力，alpha 最低 AI 交付为可信学习任务与有依据的参考反馈。无 Key 提供可靠阅读、主动回忆、自主核对与历史访问。优先复用既有存储、API、组件和工作流，并评估成熟开源资料处理方案。

长期学习决策目标仍是依据 Goal 与真实学习 Evidence 减少对当前状态和下一行动的不确定性。长期模型不要求本次实现 Goal-first、Today-first 或完整 Learning Loop 用户闭环；V1 主要面向知识与认知表现，不承诺覆盖所有身体技能、情绪训练或开放人生目标。

## 3. v0.2-alpha 范围

| 编号 | 能力 | 优先级与策略 |
| --- | --- | --- |
| P0-01 | 资料解析与原文保真 | P0 / ADAPT，开源优先评估 |
| P0-02 | 完整内容阅读 | P0 / NEW，复用现有存储 |
| P0-03 | LearningUnit 组织 | P0 / ADAPT |
| P0-04 | 无 Key 主动回忆 | P0 / ADAPT，候选方向需验证 |
| P0-05 | 用户自主核对与结果保存 | P0 / ADAPT / NEW |
| P0-06 | AI 学习任务与参考反馈 | P0 / ADAPT |
| P0-07 | 评分、unknown 与 Evidence 边界 | P0 / ADAPT |
| P0-08 | 基础历史保存、访问与复习 | P0 / KEEP / ADAPT |
| P0-09 | 资料主入口与生成状态反馈 | P0 / KEEP / ADAPT |
| P0-10 | Desktop 启动体验与失败恢复 | alpha 发布前 / ADAPT，第 14 节 |
| P1-01 | 独立完整学习历史管理页面 | P1 |
| P1-02 | 资料自由 AI 问答界面 | P1 |
| P1-03 | 高级章节摘要、语义组织及交互优化 | P1 |
| D-01 | 完整 Goal / Objective / Evidence / Policy / Action Session 用户集成，Goal-first / Today-first 入口 | DEFER |
| D-02 | 通用开放回答 AI 自动评分 | DEFER |
| D-03 | 高级自适应模型（FSRS / BKT / IRT 等）、复杂知识图谱及跨学科能力扩展 | DEFER |
| D-04 | 外部学习、知识及多设备自动同步 | DEFER |
| D-05 | 全面 OCR、复杂扫描件支持 | DEFER |
| D-06 | 4B2 | DEFER |

本轮讨论的发布准备任务 A01–A10、原型 B01–B05 和后续候选 C01–C11 见 [产品演进计划](PRODUCT_EVOLUTION_PLAN.md)。任务编号用于执行计划，不替代本表需求编号。DSH、交互式理解、断点续学等候选不自动进入 alpha。

P1 不阻塞 alpha。若某项 P1 被证明是完成 P0 的必要前提，须经范围变更批准；不得默默加入实施。通用 RAG Chat、云端多人协作、账号平台、通用 Agent 平台不属于本次产品范围。DEFER 不删除已有内部服务，也不把其存在解释为用户交付。

## 4. 最低用户流程

```text
资料主入口 → 导入资料 → 检查解析状态与限制 → 选择 LearningUnit → 阅读完整有效正文
→ 无 Key：开放回忆 → 保存原始回答 → 查看冻结原文与来源 → 自主核对并保存
→ 有 Key：生成 AI 候选 → 校验后交付任务 → 保存回答 → 查看有依据的参考反馈
→ 查看本次与既往记录 → 继续学习或进入基础复习
```

Desktop 正常启动应自动进入可用学习界面；基础路径不以 AI/Agent 配置为前提，详细行为见第 14 节。

两条路径都必须在正式用户界面分别验收。提交前不暴露本次任务答案和参考反馈；阅读阶段可阅读原文，因此不能据此宣称闭卷、独立作答。系统应允许明确跳过；若评价不适用，反馈显示未评价或 unknown，并仍保留真实活动。

复习沿用原任务与冻结来源的历史身份，另存再次回答；ReviewTask 的本轮 `validated` 只描述这次复习状态，不等同 Formal Verification、永久掌握或长期稳定。

## 5. P0 可执行验收场景

所有 PASS 必须归属精确候选版本、环境、固定输入和实际输出；未执行、缺资产或缺真实 Provider 的项目不得标记通过。适用工程检查遵守 [TEST_GATE.md](TEST_GATE.md)。

| 编号 | 固定输入与执行场景 | PASS 条件 |
| --- | --- | --- |
| P0-01 | 对规定 DOCX / 文字 PDF / Markdown / PPTX 导入，并对扫描或无文本资料执行失败路径 | 标注关键事实、标题归属、文件名、技术标识符、代码缩进与结构全部通过样本检查；来源可追溯。不能可靠保真的内容明确提示限制，不能静默继续生成可信任务；扫描或无文本资料不伪装成功。PDF 页码、PPTX 幻灯片编号、DOCX 逻辑位置分别表达 |
| P0-02 | 选择包含长正文、代码、表格和多段落的学习单元；在正式界面阅读并定位来源 | 可读取选定内容的完整有效正文，覆盖标注范围而非仅摘要、150 字引用或截断片段；正文与规则摘要明确区分，代码及关键信息保真；展示内容与该 revision/source 对应，重复重叠分块不造成内容丢失或归属混淆 |
| P0-03 | 多级标题、重复章节标题、相邻不同主题及 B01 DOCX；比对标注章节与 LU | 单元属于正确章节，重复标题有可区别的来源位置；不跨主题混合并错误归属；每个相关内容片段可追溯。规则摘要、要点及难点标明其派生性质，不宣称完整语义理解；LearningUnit 不自动等于 Objective |
| P0-04 | 清空测试配置中的 API Key，在正式界面选择有效正文、发起开放回忆、提交并继续学习 | 不调用远程模型也能完成任务、保存原始回答并查看对应冻结原文；题干不编造概念或迁移情境；不依赖字符串语义评分，评价不可靠时弃判。无法建立来源时明确无法生成 |
| P0-05 | 无 Key 完成回答、查看参考、选择自评、保存、重新打开；另执行自评修订与重处理 | 第 7 节字段、显示语义与历史保持一致；用户自评和系统评价分别记录；修订保留旧事实；不因自评产生掌握或失败 Evidence |
| P0-06 | 选定具体 Provider / Model，使用四格式固定材料实际生成初始 12 个任务并人工核验 | 第 8 节每道任务的关键项目全部通过，保存真实输出与版本；错误答案或无依据引用使该轮 FAIL；假客户端、合法 JSON 或 SourceRef 存在不能代替真实 AI 与语义核验 |
| P0-07 | 执行 C01 否定、同义改写、部分正确、skip、空答及不可评分输入，并核对记录和后续状态 | 高风险开放回答不凭关键词提升为能力支持或反证；无可靠适用 criterion 时 unknown；skip 与 unknown 不伪装失败，不产生虚假负面 Evidence。系统评价、自评、原始表现与派生能力解释分开；正确也不自动宣布掌握 |
| P0-08 | 同一资料多轮回答、自主核对、复习再次回答后重新解析；从正式历史入口读取各轮记录 | 第 9 节信息可查且归属正确；旧 Question / Attempt / Review / Snapshot/revision 的适用回归通过；不使用新规则改写旧评价；历史读取无隐式写入 |
| P0-09 | 从资料入口分别走通无 Key 与 AI 路径，再执行未配置、生成中、无有效候选、连接/生成失败及历史题复用 | 不要求先配 Key 才能基础学习；状态区分 AI 任务、基础任务、无法生成和失败；回退如被使用须明确声明，历史题不得因新配置 Key 改称 AI 新任务；所有用户可见状态对应持久化事实或可核验运行结果，无假成功 |
| P0-10 | 在明确 Windows 候选包上执行快速启动、较慢启动、失败重试、错误端口服务及无 Key 场景 | 自动进入且不重复启动；不要求用户操作前端/后端服务；错误可恢复，诊断可访问；无虚假进度或人为等待，细则见第 14 节 |

## 6. 固定验收样本

### 6.1 样本身份

每个案例记录以下字段。`asset_path` 指向实际测试文件，`asset_sha256` 由内容计算；缺真实资产时两者留空，标记 NEEDS_ASSET。不得用描述或临时替代文件宣称历史事故复现通过。

```yaml
fixture_id:
defect_id:
asset_path:
asset_sha256:
source_format:
source_origin:
defect_description:
expected_result:
acceptance_assertions:
asset_status: AVAILABLE | NEEDS_ASSET
test_status: NOT_RUN | PASS | FAIL | BLOCKED | NOT_APPLICABLE
```

`source_origin` 区分真实事故材料与 `SYNTHETIC_REGRESSION`。C01 可建立人工最小反例，但不能冒充真实事故文件。

### 6.2 初始缺陷目录（2026-10-09 资产登记快照）

| 样本 ID | 缺陷与预期结果 | 当前资产状态 |
| --- | --- | --- |
| ZF-B01-01 | 多章节 DOCX 标题与正文归属正确，不跨章节混合 | NEEDS_ASSET |
| ZF-B02-01 | 技术资料中 `lesson_chart.png`、`matplotlib.pyplot` 等标识符完整 | NEEDS_ASSET |
| ZF-B02-02 | Python 缩进、列表和长行的重要结构及字符不静默损坏 | NEEDS_ASSET |
| ZF-B03-01 | 题干、答案、引用一致；错误概念猜测与虚构迁移题不正常交付 | NEEDS_ASSET |
| ZF-C01-01 | 否定回答含参考关键词时，不仅凭关键词判正确 | NEEDS_ASSET |
| ZF-C01-02 | 同义改写没有可靠语义评价时，不自动判能力失败 | NEEDS_ASSET |
| ZF-C01-03 | skip 或不可评分提交不产生虚假负面能力 Evidence | NEEDS_ASSET |

上表中的 NEEDS_ASSET 是原合同建立时的登记，不是对 2026-10-22 全部资产的重新盘点。正式验收前须逐例更新资产、哈希、预期及候选版本，不得把已有合成回归冒充真实事故材料。实施文件存在或历史试跑数量均不替代逐例证据。

另需覆盖：多级标题、表格与重复标题 DOCX；带章节和真实页码的文字 PDF；标题、列表与代码块 Markdown；多幻灯片 PPTX；无法可靠评分的开放回答、部分正确；重新解析后的旧 Question / Attempt / Review。以上为覆盖要求；待在正式验收清单逐项核验资产路径、哈希、输入输出和标注。本次文档更新未新建或执行这些案例。

### 6.3 覆盖门槛

每个 B01/B02/B03/C01 缺陷至少有一个可执行固定回归案例，具有机器可检查或人工可核验的明确预期。NEEDS_ASSET、NOT_RUN、BLOCKED 不计覆盖完成或通过；不得只改期望值消除失败。已标注关键事实、标识符、代码结构和章节来源全部通过相应检查。

Phase 2 对 main、N1–N3 及开源候选统一使用固定样本目录、资产身份和预期，但按照候选实际能力执行对应测试，不要求不同能力对象运行全部业务用例。B01/B02 可比较解析结果；独立 Parser 不负责 B03 的任务生成一致性或 C01 的评价/Evidence 语义，对应项使用 NOT_APPLICABLE 并记录不适用理由，不要求其独立执行。具备对应能力的候选仍须执行适用测试；NOT_APPLICABLE 不计通过，不得用于掩盖实际失败、缺资产、未执行或阻塞。缺失样本在报告中明确保留。

选型集成后另执行 B01/B02/B03/C01 的适用端到端验证；独立解析对照通过不替代业务验收，也不降低全部缺陷的固定回归覆盖门槛。

## 7. 自主核对保存合同（P0-05）

### 7.1 交互与枚举

展示任务 → 用户提交 → 保存原始回答 → 展示冻结参考与来源 → 选择自评 → 保存核对结果及时间 → 返回查看。

```text
MATCHES_REFERENCE
PARTIALLY_MATCHES
DOES_NOT_MATCH
UNSURE
```

分别表示用户认为符合、部分符合、不符合或无法确定。它们是主观记录，不是系统自动评分或正式能力验证。

### 7.2 最低保存信息

| 字段 | 含义 |
| --- | --- |
| attemptId / questionId | 原始回答与学习任务身份 |
| documentId / learningUnitId | 资料和学习单元身份 |
| instrumentSnapshotId | 当时冻结任务与参考内容身份 |
| contentRevisionId | 当时资料版本 |
| rawAnswer / answerPayload | 实际原始提交 |
| answerSubmittedAt | 回答提交时间 |
| referenceSourceRefs | 核对采用的冻结来源 |
| selfAssessment / selfCheckedAt | 用户自评及核对完成时间 |
| systemEvaluation | 若存在，分别保存并显示当时系统评价、评价方法及适用限制 |

可以复用 AnswerAttempt、ObservationContext 和 Instrument Snapshot；具体持久化方式留给后续技术设计，不能为保存自评改写不可变快照。不得用自评覆盖原始回答或自动 correct/wrong；MATCHES_REFERENCE 不宣布掌握，UNSURE 不建立失败 Evidence。资料重处理后保留原版本关系。重新核对或修订自评保留此前事实与时间，不静默覆盖历史。

## 8. AI 学习任务与参考反馈（P0-06）

### 8.1 真实运行身份

```text
PROVIDER=
BASE_URL=
MODEL_ID=
MODEL_VERSION_IF_AVAILABLE=
API_COMPATIBILITY=
PROMPT_VERSION=
GENERATOR_VERSION=
MATERIAL_FIXTURE_IDS=
GENERATED_TASK_IDS=
EXECUTION_TIMESTAMP=
LATENCY=
TOKEN_USAGE_IF_AVAILABLE=
COST_IF_AVAILABLE=
HUMAN_REVIEWER=
```

Provider、模型与实际材料填写具体值，不得写“任意兼容模型”。正式候选的 Provider / Model / Prompt / 资产身份须在验收记录中冻结，不能从文档示例推断选型。[PR #55](https://github.com/RedpoQ/zhifan-learning/pull/55) 已记录此前 Prompt 的 DeepSeek 四格式试跑及 11/12 候选准入；它不是最终 Prompt 的新一轮真实验收，也不是逐题语义核验通过。版本无法获得或可选计量未提供时记录限制；运行证据不包含 API Key 等秘密。

### 8.2 固定 12 个任务

初始正式验收集固定 **12 个实际 AI 生成任务**，覆盖 PDF、DOCX、Markdown、PPTX 四种资料，每种格式至少一个任务。每个任务关联实际材料、生成输出和运行身份。各格式分配及具体材料待选，不新增超出合同的任务类型要求。

样本未齐标记 BLOCKED_BY_FIXTURE；Provider / Model 未选或未实际调用不标 PASS。不得虚构任务数量，假客户端回归不能代替真实 AI 验收。模型输出不能完全复现时仍须保存当次实际输出、Prompt/生成器版本与执行身份。

### 8.3 逐题人工质量门槛

| 维度 | PASS 条件 |
| --- | --- |
| 题干可答性 | 题目清楚，知道需要回答什么 |
| 参考答案正确性 | 没有事实错误或关键遗漏 |
| 引用支撑 | 实际冻结来源支撑参考答案关键主张 |
| 任务与来源一致 | 不混入其他章节或资料 |
| 歧义控制 | 多个合理答案时，不以未声明的唯一答案限制用户 |
| 资料完整性 | 不以截断、损坏或错误归属材料生成可信任务 |
| 交付安全性 | 本次作答前不暴露答案与参考反馈 |
| 失败处理 | 无有效任务时明确失败，或使用已声明的基础路径 |

12 个任务逐项记录人工结论；每道任务的关键项目全部通过才可标记该轮 PASS，任何确认错误答案或无依据引用使该轮 FAIL。合法结构、Chunk ID、SourceRef 只是前置检查。提交后给出有依据的参考反馈，并区分参考答案、系统评价和自主核对；不要求 LLM 对用户回答自动语义评分。

## 9. 最低历史访问与复习（P0-08）

在资料详情或现有学习工作台提供该资料只读既往记录入口，不要求独立一级历史管理页面。所有已保存 Attempt 都能沿该资料历史流程找到，可以分页或按需加载。

用户必须查看：原始回答、任务、每次时间、当时系统评价或明确未评价状态、已保存用户自评、原资料 revision、冻结参考来源、复习再次作答的身份与结果，包括可用历史 revision。

重处理不否定旧活动。旧评价标为当时评价，不用最新规则静默覆盖；旧版来源不完整时准确显示“历史记录 / 来源信息不完整”等限制，不编造补齐。历史只读访问不重做题、不创建 Attempt、不隐式更新 ReviewTask。复习执行是显式动作，保留原 Question/Snapshot 绑定并新增回答。

独立历史中心、统计图表、全文检索和跨资料分析属于 P1，完整 Policy 调度与 Formal Verification 延期。

## 10. 资料处理与开源优先合同

REUSE 成熟库的格式解析、结构识别和分块；ADAPT 为既有 Document / Chunk / LearningUnit / SourceRef；BUILD 仅承担知返特有身份、Revision、历史兼容、任务绑定和交互；DEFER 无实际需求的 OCR、复杂版面、云解析与额外模型系统。

正文与规则摘要区分；代码缩进、文件名和技术标识符尽量保真，标注关键项须通过固定样本。不能保真时暴露限制，不用损坏内容继续生成可信任务。不跨章节错误归属，不编造 Chunk/位置/原文；PDF 页码、PPTX 幻灯片、DOCX 逻辑位置不混称真实页码。阅读正文与 AI Chunk 可以不同，但都能追溯来源。

Docling / Docling Core（含 docling-slim 方案）、Unstructured、Microsoft MarkItDown 是待比较候选，不同时加入正式依赖。未完成真实样本比较不授权替换 Parser；比较必须独立覆盖已提交 main、稳定 N1–N3 候选和精确版本开源方案。功能、保真、来源、性能、离线与 Windows 打包、许可证/模型依赖及历史适配门槛见路线图。新 Parser 不改写历史 Instrument Snapshot 或 AnswerAttempt。

## 11. 保留的长期 Learning Model 方向（不阻塞 alpha）

以下保留既有产品模型，不是 v0.2-alpha 实施或发布承诺。完整 Goal / Objective / Evidence / Policy / Action Session 集成、外部同步、正式能力验证与 Exam/Mastery 个性化路线延期；不存在默认启动授权。

现有对象优先 KEEP / ADAPT / NEW / DEFER：Document / Page / Chunk 承担资料与来源；LearningUnit 是内容组织，不自动等于 Objective；Question 是任务及可能的 Instrument；AnswerAttempt 保存原始表现及历史评价；WeaknessItem 是实现中的复习信号，不是能力真值；ReviewTask 是基础行动机制，不是 Policy 最高权威。保留原数据，不提前决定 schema migration。

### 11.1 长期用户问题

#### JTBD 1 — 我有目标，但不知道现在该学什么

用户期望知返：

- 看清 Goal；
- 建立或维护可追踪 Objective；
- 根据 Evidence 与约束给出一个默认 Next Action；
- 说明为什么推荐它；
- 允许用户覆盖、推迟或停止。

#### JTBD 2 — 我刚在别处学完，知返应该接得上

用户可能刚刚：

- 上完课；
- 看完视频；
- 读完教材；
- 在 IDE 中完成任务；
- 使用其他 AI 学习；
- 做完外部题库或考试。

知返不要求重放完整学习过程。它首先检查是否已有可信 natural Evidence；只有下一决策确实缺证据时，才使用 Minimum Evidence Sync。

#### JTBD 3 — 我不知道自己是真的会，还是只是看懂了

产品必须明确区分：

~~~text
Activity
≠ Evidence
≠ Formal Verification
~~~

用户应能看到系统当前能支持什么 Claim，以及哪些地方仍然未知。

#### JTBD 4 — 我卡住了，但不想被无意义地重新学一遍

当失败原因会导致不同 remediation 时，系统才做最小诊断。

复杂任务失败不得自动把所有 prerequisite 或 construct 标为失败。

#### JTBD 5 — 我想确认自己真的学会了

Formal Verification 与轻量 MES 分离。

用户可以为了更强 Claim 进入：

- Verified；
- Stable；
- Transfer Verified。

具体 criterion 由 Objective / Construct / Domain 决定，而不是统一“答对 N 次”。

#### JTBD 6 — 我现在只有一点时间

Policy 必须基于当前可行的 Objective × Action 做资源分配。

如果没有值得做的动作，STOP / DEFER 是合法结果。

### 11.2 长期产品语义对象

以下是产品语义对象，不等于当前数据库对象。

| Product object | Product responsibility | Truth status |
| --- | --- | --- |
| Goal | 用户想达到什么，以及 deadline / mode / scope / constraints | Persisted fact / user intent |
| Objective Model | 当前可追踪的学习能力结构与 prerequisite hypotheses | Persisted, versioned, revisable model |
| Content Source | 教材、讲义、视频、题库、课程、外部 AI 等学习来源 | Persisted reference/context |
| Activity | 用户或系统实际做过什么 | Persisted fact |
| Learning Action | 系统建议或用户选择的学习行为 | Persisted decision/action |
| Observed Performance | 可观察的回答、作品、代码、解题等表现 | Persisted fact |
| Evidence Event | Performance + task / assistance / novelty / provenance 等解释上下文 | Persisted source-of-truth evidence |
| Warranted Claim | 当前 Evidence 有资格支持什么能力主张 | Derived |
| Decision | 为什么现在选择某 Objective × Action | Persisted audit history, recomputable policy output |
| Verification Claim | Verified / Stable / Transfer Verified | Derived |
| Policy Outcome | Action 是否执行、成本和后续 learning outcome | Persisted product-evaluation data |

### 11.3 Goal-first 旅程

~~~text
创建 / 选择 Goal
→ 明确 Exam Mode 或 Mastery Mode
→ 导入或关联已有学习资料 / 外部来源
→ 得到初始 Objective Model
→ 查看推荐的 Next Action
~~~

要求：

- 用户可以修正 Goal、deadline、scope；
- 初始 Objective Model 是候选结构，不是假装发现了真实认知 ontology；
- 若没有足够信息，不得显示伪精确能力状态。

### 11.4 外部学习与 Minimum Evidence Sync

用户点击类似“我刚刚在外部学了这个”时：

1. 记录 Activity / source context；
2. 检查是否存在自然 performance evidence；
3. 有可靠 Evidence → 直接复用；
4. 没有 Evidence，但下一决策不依赖 competence → 不强制测；
5. 下一决策依赖 competence → 进入最低成本 MES probe；
6. action 稳定后立即停止测量。

“看完视频”“学完了”“我觉得会了”默认不直接升级 competence Claim。

### 11.5 Policy 与下一行动

用户可以给出：

- 当前可用时间；
- 是否能使用电脑 / 纸笔；
- 当前学习环境；
- 今天是否愿意做 Verification；
- 其他明确约束。

Policy 比较当前可行 Objective × Action candidates。

输出至少包括：

~~~text
Target Objective
Allocation Decision
Intervention Family
Concrete Action
Reason
Evidence Basis
Expected Purpose
Estimated Cost Band
Re-evaluation Condition
~~~

Allocation：

- SELECT；
- SWITCH；
- DEFER；
- STOP。

Intervention：

- BUILD；
- DIAGNOSE；
- VERIFY；
- MAINTAIN。

### 11.6 卡住时的诊断

当用户失败时，产品不能自动生成永久 weakness label。

优先检查：

1. 失败是否有明确可观察 attribution；
2. 如果 attribution 不明确，不同解释是否会导致不同 Action；
3. 若不会 → 直接选共享的低风险学习动作；
4. 若会 → 做最小 targeted probe；
5. 若相同 intervention 连续不产生预期 Evidence → 重新检查 prerequisite、Objective 粒度、task validity、difficulty 或 intervention hypothesis。

Repeated non-response 必须质疑系统假设，而不只是把用户判得“更弱”。

### 11.7 Formal Verification

Formal Verification 是显式、更严格的产品动作。

要求：

- 与 Objective claim 对齐；
- 尽量独立；
- 对需要 novelty 的 construct 使用新任务；
- Stable 必须包含 meaningful delayed evidence；
- Transfer Verified 必须预先定义 transfer condition；
- 允许系统 abstain / 保持 Unknown；
- 不因一次 success 或一个 scalar score 永久写死 learner state。

### 11.8 长期 Learning Actions

产品可以使用的具体 Learning Action 包括但不限于：

- Read / Observe；
- Short Explanation；
- Worked Example；
- Retrieval；
- Discrimination；
- Procedure Practice；
- Problem Solving；
- Production；
- Error Diagnosis；
- Review / Recheck；
- Formal Verification；
- External Learning；
- Switch Objective；
- Stop / Defer。

这些是可实现动作，不是 learner-state taxonomy。

Question 不是顶层产品目标；它可以服务 BUILD、DIAGNOSE、VERIFY 或 MAINTAIN。

### 11.9 长期 Evidence UX

用户应看到足够解释决策的信息，但不需要看到内部所有 schema。

推荐展示模式：

> **当前支持的 Claim**  
> 近期两个新例中均能无提示完成，但还没有延迟验证。
>
> **为什么推荐这个动作**  
> 当前最重要的未知会决定是继续前进还是补 prerequisite。
>
> **下一步**  
> 做一个约 2 分钟的区分任务。

不推荐：

> 掌握度 73%。

关键 UX 语义：

- Unknown ≠ Failed；
- Contested ≠ Incapable；
- hinted success ≠ independent success；
- skip ≠ incorrect；
- user override ≠ learning failure。

### 11.10 Exam Mode

Exam Mode 优化截止日期前的目标考试表现。

Policy 更重视：

- syllabus / exam blueprint；
- expected score contribution；
- deadline；
- exam task format；
- current learnability；
- score return per unit time。

允许：

- 理性跳过低收益深度内容；
- narrower sufficiency criterion；
- 更强 opportunity-cost 考虑。

但不能：

- 将“当前够考试用”改写成长期 Stable；
- 删除失败 Evidence；
- 把熟题正确自动当 transfer。

### 11.11 Mastery Mode

Mastery Mode 优化长期理解、保持、迁移和未来重建能力。

Policy 更重视：

- core conceptual structure；
- prerequisite leverage；
- delayed retrieval；
- future reuse；
- broader application / transfer；
- maintenance over longer horizon。

Mastery 不等于永不遗忘细节；长期目标更关心结构、独立使用和遗忘后的快速恢复。

### 11.12 外部学习与 Minimum Data

知返默认不需要持续监控用户的全部学习过程。

优先级：

~~~text
可信外部结果
> 用户主动导入 artifact / outcome
> 本地分析的 task evidence
> 选择性导入内容
> 被动 telemetry
> 持续全局监控
~~~

默认不使用：

- 持续摄像；
- 全局键盘监听；
- 全部窗口监控；
- 完整浏览历史；
- 无限制吸收所有 AI 对话。

Minimum Evidence 同时意味着 Minimum Data。

## 12. 工程验收与长期学习有效性

alpha 工程验收依据第 5–10 节及第 14 节；发布准备任务见 [产品演进计划](PRODUCT_EVOLUTION_PLAN.md)。阶段名沿用既有命名，当前进度以路线图和 Current Scope 为准：

- **Phase 3 / 最小 P0 实现及收口**：主线已有 3A–3D 实现；继续对剩余问题进行最小修复、独立 Review 和适用工程检查。新的 Parser 替换仍遵守第 10 节对照合同；不得用旧候选整体覆盖主线或从历史阶段表推断当前尚无实现。
- **Phase 4 / 真实业务验收**：no-Key 与 AI 两条正式业务路径分别通过；具体真实 Provider / Model 生成的固定 12 个任务覆盖四格式并逐题人工核验，第 8 节关键项目全部通过；旧 revision/快照/历史适用回归、清楚失败状态和明确候选 Windows 构建/包上的真实 Windows E2E 均须通过。任何必需证据缺失或失败均不得宣称验收通过。
- **Phase 5 / 发布决策**：单独执行 GO / NO-GO / DEFER；以 Phase 4 通过和适用完整 [TEST_GATE.md](TEST_GATE.md) 的当前证据为 GO 前提，发布仍须用户明确批准。验收通过不自动等于 GO 或发布授权。

所有测试绑定明确候选版本。已存在的历史试跑与部分原生验收按其实际范围记录，不一律改成 NOT_RUN，也不扩大为完整验收通过。本次仅做文档更新，未新增应用测试、真实模型调用或 Windows 运行证据。

以下长期指标与实验保留作为研究方向，不加入本次 P0：

学习有效性优先于 engagement。

### Primary learning metrics

- delayed novel-item performance；
- false mastery；
- false remediation；
- learning gain per study minute；
- time to criterion；
- Formal Verification success / later retention；
- decision-quality errors。

### Product burden / sustainability

- assessment burden；
- abandonment；
- override / skip rate with reason；
- user-perceived recommendation usefulness；
- return to study / review。

### Guardrail only

以下不能单独证明学习效果：

- DAU；
- session duration；
- question count；
- streak；
- completion rate。

长期候选实验（DEFER）：

1. MES vs no-sync vs fixed quiz；
2. decision-stopping vs fixed item count；
3. natural external Evidence reuse vs repeated assessment；
4. passive Activity updating competence vs context-only；
5. one diagnostic probe vs several shallow items；
6. generic vs domain-realized probe；
7. lightweight decision criterion vs Formal Verification criterion；
8. information-only probe vs information + learning-value probe；
9. policy recommendation vs user override outcome；
10. repeated intervention non-response handling。

实验结果必须落到 learning outcome 和 burden，而不只看点击率。

后续设计文档、Issue 或 PR 中的重要学习模型规则应尽量标明：

- **Research-backed**
- **Domain-dependent**
- **Engineering heuristic**
- **Zhifan empirical**

不能把产品 heuristic 写成学习科学定律，也不能因为单个用户一次主观反馈就升级为普适规则。

## 13. 待收口项与实施边界

正式验收需要逐项核对固定资产及哈希、逐例标注、Provider / Model / Prompt、
12 任务覆盖、精确候选 SHA、Windows 包身份和升级/历史证据。
当前实现事实与已存在的 PR 证据见 [CURRENT_PRODUCT_SCOPE.md](CURRENT_PRODUCT_SCOPE.md)，
不沿用旧版“Phase 2 尚未开始”作为现状判断。

长期未冻结的 Objective 粒度、Construct 分类、probe 预算、spacing、verification 阈值
及统计模型价值继续 DEFER，不作为 alpha 前提。后续候选允许讨论和独立原型评估，
不表示安装依赖、完整实施、迁移真实数据或发布已获授权。
当前文档任务范围见 [ACTIVE_DEVELOPMENT_ROADMAP.md](ACTIVE_DEVELOPMENT_ROADMAP.md)；
历史任务授权与旧工作区状态保留在 Git 历史，不作为持续有效的当前执行指令。

## 14. Desktop 启动体验（P0-10）

目标：打开知返后自然进入学习，不要求用户理解前端、后端、端口和进程生命周期。
复用现有自动启动/进入能力，不能通过隐藏真实失败制造成功状态。

| 状态 | 用户行为与界面 |
| --- | --- |
| 正常准备 | 简洁品牌与“正在打开知返…”；不展示前端/后端控制面板或重复 AI 状态卡 |
| 已就绪 | 自动进入资料页，或已有可靠状态支持的学习位置；无需再次点击进入 |
| 等待较久 | 明确仍在准备，提供查看详情；不伪造百分比，不为动画人为延长启动 |
| 启动失败 | 说明影响，提供重试和诊断；错误信息支持定位，普通文案不暴露命令等实现细节 |
| 无 API Key / Agent 不可用 | 基础学习仍可进入；AI 配置在设置中，Agent 不成为启动前提 |

技术状态、端口、命令和日志保留在诊断入口；非 AI 原因的启动故障不以“调整 AI 配置”
作为默认修复引导。自动进入必须以真实可用且身份匹配的后端为依据。
启动、较慢提示和超时阈值须在实施任务中以目标 Windows 环境测量后确定。

验收覆盖快速与较慢启动、失败后重试、外来服务占端口、无 Key、关闭重开，
以及导航/焦点回归；新保存的阅读断点/草稿不属于 P0-10，见后续候选 C04。
本节定义需求，不声明当前简化界面已实现。

## 15. 交互式理解与探索（后续候选）

目标用户问题：抽象概念、变量关系和动态过程仅靠文字难以理解。
用户从选定资料或学习问题进入演示，通过“先预测 → 操作观察 → 解释差异 →
换条件判断”连接理解与练习。该学习流程是待验证的产品假设，不宣称已证明学习效果。

首个原型候选为二次函数参数探索；后续可评估理想抛体、概率抽样等。
先选择一个学科、少量已核验组件；不承诺通用仿真、任意程序生成或全学科覆盖。
交互界面可独立于 Agent 使用，不依赖 DSH 先完成。

最低候选合同：

- 参数调整、重置、解释及再次打开；数值计算、参数范围和单位由可核验组件承担。
- 明确公式、适用条件及示意假设；区分资料来源与 AI 补充，不编造引用。
- 保存演示定义、组件版本、关键参数及相关资料 revision；不以新版本静默替换历史。
- 操作演示属于 Activity；明确提交的预测/解释另存，不能因拖动控件宣布掌握。
  若未来成为评估任务，另行冻结任务条件并遵守 Evidence / assistance 合同。
- 配置与交互动作经过校验；失败提供文字/静态图替代。纯参数操作优先本地更新，
  不要求每次请求模型。任意生成代码执行须单独设计隔离，不属于初期范围。
- 用新情境理解表现、耗时、错误类型和成本比较普通解释与交互解释；
  点击数、动效和主观喜欢程度不能单独证明学习有效。

OpenUI 是 B05 技术候选，不是 PRD 必选依赖；项目辨识与边界见
[产品演进计划第 6 节](PRODUCT_EVOLUTION_PLAN.md#6-交互式理解的技术候选)。
本节不新增 v0.2-alpha 发布阻塞项。

## 16. Agent 与其他后续候选

Agent 负责理解用户意图、提出安排和调用学习工具；知返保持资料、任务、历史与
Evidence 的事实边界。Agent 不直接改写原始回答、自评或能力结论。
候选接入 DSH，采用可替换适配层、按需启动和专属运行目录；先验证一个只读学习场景。
工具写入仍经过现有业务服务校验；不把插件会话日志当学习事实库。

用户定制优先覆盖角色、流程和允许工具组合。第三方可执行插件及完整 Goal/Policy
集成分别评估；Agent 故障不得阻断已有阅读、基础回忆和历史访问。
技术版本与验证计划见 [B04 / C02–C03](PRODUCT_EVOLUTION_PLAN.md)。

同时登记断点续学、原文困惑标记、对比辨析、渐进提示、错例修复、
用户安排复习六个候选（C04–C09）。其中草稿不等于正式提交，
困惑标记不等于系统薄弱点，辅助完成不等于独立表现，用户安排不等于掌握推断。
具体最小范围与验证方式只在产品演进计划维护；它们不默认成为下一版本承诺。
