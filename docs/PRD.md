# 知返产品需求文档

## 1. 文档状态与职责

本文是知返当前 canonical PRD，负责定义**用户旅程、产品对象、产品行为、下一验证范围和验收指标**。

三层 Source of Truth：

- [PRODUCT_CHARTER.md](PRODUCT_CHARTER.md)：为什么做、给谁做、产品边界；
- [LEARNING_MODEL_V1.md](LEARNING_MODEL_V1.md)：Goal / Objective / Evidence / Interpretation / Policy 的学习决策语义；
- 本文：用户在产品里如何完成目标，以及下一阶段要验证什么。

另外：

- [CURRENT_PRODUCT_SCOPE.md](CURRENT_PRODUCT_SCOPE.md) 只记录当前代码与发布事实；
- [DECISIONS.md](DECISIONS.md) 保存历史决策；
- 本 PRD 不定义数据库表、API schema、算法参数、组件文件或路由实现。

本次同步是**产品模型与需求同步，不代表当前代码已经实现 Learning Model v1**。

## 2. 产品定义

知返是一个**本地优先的个人主动学习工作台**。

它的长期产品任务不是“替用户学习”，也不是把所有学习搬进一个 App，而是：

> 根据用户的 Goal 和真实学习 Evidence，帮助用户判断当前在哪里、下一步最值得做什么，并在适当的时候确认是否真的取得了进展。

用户层仍使用：

~~~text
组织 → 理解 → 训练 → 复习
~~~

底层决策模型见 [LEARNING_MODEL_V1.md](LEARNING_MODEL_V1.md)。

## 3. Target User

### Primary

需要在有限时间内学习课程、准备考试、处理知识缺口的大学生。

### Secondary

围绕明确主题进行长期学习的自学者，例如编程、数学、语言、经济学、专业知识等。

### Current boundary

V1 优先支持能够通过知识或认知 performance 产生可解释 Evidence 的学习目标，不承诺覆盖所有身体技能、情绪训练或开放式人生目标。

## 4. Core JTBD

### JTBD 1 — 我有目标，但不知道现在该学什么

用户期望知返：

- 看清 Goal；
- 建立或维护可追踪 Objective；
- 根据 Evidence 与约束给出一个默认 Next Action；
- 说明为什么推荐它；
- 允许用户覆盖、推迟或停止。

### JTBD 2 — 我刚在别处学完，知返应该接得上

用户可能刚刚：

- 上完课；
- 看完视频；
- 读完教材；
- 在 IDE 中完成任务；
- 使用其他 AI 学习；
- 做完外部题库或考试。

知返不要求重放完整学习过程。它首先检查是否已有可信 natural Evidence；只有下一决策确实缺证据时，才使用 Minimum Evidence Sync。

### JTBD 3 — 我不知道自己是真的会，还是只是看懂了

产品必须明确区分：

~~~text
Activity
≠ Evidence
≠ Formal Verification
~~~

用户应能看到系统当前能支持什么 Claim，以及哪些地方仍然未知。

### JTBD 4 — 我卡住了，但不想被无意义地重新学一遍

当失败原因会导致不同 remediation 时，系统才做最小诊断。

复杂任务失败不得自动把所有 prerequisite 或 construct 标为失败。

### JTBD 5 — 我想确认自己真的学会了

Formal Verification 与轻量 MES 分离。

用户可以为了更强 Claim 进入：

- Verified；
- Stable；
- Transfer Verified。

具体 criterion 由 Objective / Construct / Domain 决定，而不是统一“答对 N 次”。

### JTBD 6 — 我现在只有一点时间

Policy 必须基于当前可行的 Objective × Action 做资源分配。

如果没有值得做的动作，STOP / DEFER 是合法结果。

## 5. Product Principles

本 PRD 继承 Product Charter 和 Learning Model v1，产品行为必须满足：

1. 不把 Activity 当能力 Evidence；
2. 不显示未经校准的 mastery 百分比作为事实；
3. Priority 不等于 Weakness；
4. Goal 可以改变推荐，但不能改写 Evidence；
5. 新 Evidence 到来后允许重新规划；
6. 额外 measurement 必须有 decision value；
7. 支持外部学习，不强迫所有学习在知返内部发生；
8. 保留 productive cognitive effort，降低无关产品摩擦；
9. 用户能够理解推荐原因，并能 override / skip / defer；
10. LLM 不直接决定 learner-state truth 或 runtime Policy。

## 6. Core Product Objects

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

## 7. Transitional Mapping from Current Implementation

当前代码仍以 Document / LearningUnit / Question / AnswerAttempt / WeaknessItem / ReviewTask 为主要对象。它们不需要因为 Learning Model v1 冻结就立即删除。

下一阶段架构审计应按：

~~~text
KEEP
ADAPT
NEW
REMOVE / DEPRECATE
~~~

映射现有对象。

暂定语义关系，仅用于审计：

| Current object | Learning Model direction |
| --- | --- |
| Document / Page / Chunk | Content Source / provenance infrastructure |
| LearningUnit | 可能承载 Objective scope 或内容组织，但不能默认等于 Objective |
| Question | Evidence Instrument / Learning Action realization |
| AnswerAttempt | Observed Performance 的重要来源 |
| WeaknessItem | 当前实现中的 remediation signal；未来不能成为 learner truth |
| ReviewTask | 当前行动机制；未来应服从 Policy，而不是固定队列成为最高权威 |

本 PRD 不提前决定 schema migration。

## 8. User Journey A — Start from a Goal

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

## 9. User Journey B — Start from Learning Material

~~~text
导入资料
→ 提取可追溯内容
→ 形成候选 Objectives / learning structure
→ 用户进入学习
→ Activity / Performance 持续产生 Evidence
~~~

资料仍然重要，但不再是产品唯一入口或长期数据主脊柱。

Source 能帮助定义内容范围和生成任务，但：

> Source ≠ Evidence ≠ Truth about the learner.

## 10. User Journey C — Return after External Learning

用户点击类似“我刚刚在外部学了这个”时：

1. 记录 Activity / source context；
2. 检查是否存在自然 performance evidence；
3. 有可靠 Evidence → 直接复用；
4. 没有 Evidence，但下一决策不依赖 competence → 不强制测；
5. 下一决策依赖 competence → 进入最低成本 MES probe；
6. action 稳定后立即停止测量。

“看完视频”“学完了”“我觉得会了”默认不直接升级 competence Claim。

## 11. User Journey D — What should I do now?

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

## 12. User Journey E — I am stuck

当用户失败时，产品不能自动生成永久 weakness label。

优先检查：

1. 失败是否有明确可观察 attribution；
2. 如果 attribution 不明确，不同解释是否会导致不同 Action；
3. 若不会 → 直接选共享的低风险学习动作；
4. 若会 → 做最小 targeted probe；
5. 若相同 intervention 连续不产生预期 Evidence → 重新检查 prerequisite、Objective 粒度、task validity、difficulty 或 intervention hypothesis。

Repeated non-response 必须质疑系统假设，而不只是把用户判得“更弱”。

## 13. User Journey F — Formal Verification

Formal Verification 是显式、更严格的产品动作。

要求：

- 与 Objective claim 对齐；
- 尽量独立；
- 对需要 novelty 的 construct 使用新任务；
- Stable 必须包含 meaningful delayed evidence；
- Transfer Verified 必须预先定义 transfer condition；
- 允许系统 abstain / 保持 Unknown；
- 不因一次 success 或一个 scalar score 永久写死 learner state。

## 14. Learning Actions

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

## 15. Evidence UX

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

## 16. Exam Mode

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

## 17. Mastery Mode

Mastery Mode 优化长期理解、保持、迁移和未来重建能力。

Policy 更重视：

- core conceptual structure；
- prerequisite leverage；
- delayed retrieval；
- future reuse；
- broader application / transfer；
- maintenance over longer horizon。

Mastery 不等于永不遗忘细节；长期目标更关心结构、独立使用和遗忘后的快速恢复。

## 18. External Learning and Minimum Data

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

## 19. AI Strategy

用户不应该因为没有 API Key 而失去基础学习闭环。

AI 的产品作用：

- 资料语义编译；
- Objective / prerequisite candidates；
- domain-realized probe / variant；
- explanation；
- rubric；
- constrained open-response evaluation；
- misconception hypotheses。

运行时 Evidence 和 Policy 主干必须可以通过确定性逻辑重放和测试。

## 20. Information Architecture

Learning Model v1 冻结**不等于当前 UI 路由立即重做**。

当前资料中心、学习地图、学习工作台、复习队列和设置仍属于 Current implementation surface，具体事实见 Current Product Scope。

下一 IA 设计必须服务六个用户旅程：

- Goal；
- Material；
- External Learning Sync；
- What should I do now；
- Stuck / Repair；
- Formal Verification。

在完成代码架构审计前，本 PRD 不锁定新页面数量、路由或导航结构。

## 21. Next Validation Scope

下一阶段不以“增加最多功能”为目标，而验证 Learning Model v1 是否能改善真实学习决策。

在架构审计后，优先寻找**最小可实现切片**，至少覆盖以下能力中的必要子集：

1. Goal / Mode 的最小表达；
2. Objective 与现有 LearningUnit / Question 的可追溯映射；
3. Evidence Ledger 最小语义；
4. Warranted Claim 的可解释投影；
5. deterministic Next Action；
6. MES 的 0/1/2-probe stopping experiment；
7. Formal Verification 与普通 practice 分离；
8. Action / Decision reason 可追溯。

候选公开版本可能是 v0.2-alpha，但版本号和发布范围**尚未在本 PRD 锁定**。

## 22. Success Metrics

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

## 23. V1 Product Experiments

优先实验：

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

## 24. Evidence Labels for Product Decisions

后续设计文档、Issue 或 PR 中的重要学习模型规则应尽量标明：

- **Research-backed**
- **Domain-dependent**
- **Engineering heuristic**
- **Zhifan empirical**

不能把产品 heuristic 写成学习科学定律，也不能因为单个用户一次主观反馈就升级为普适规则。

## 25. Non-Goals for the next validation cycle

- global mastery score；
- general intelligence / learning-style profile；
- universal critical-thinking score；
- DKT / RL / bandit-first architecture；
- calibrated IRT/CAT without a reusable calibrated item bank；
- complete automatic knowledge graph；
- full student surveillance telemetry；
- generic AI chat as product center；
- large-scale cloud/team/account complexity；
- feature expansion unrelated to decision quality.

## 26. Open Questions

以下明确不在 Design Freeze 内：

1. exact Objective granularity；
2. six Construct families 是否最终增删；
3. exact probe budget；
4. spacing algorithm；
5. verification threshold；
6. Exam / Mastery heuristic ordering；
7. best IA / page structure；
8. which current objects should be migrated or retained；
9. when statistical learner models beat deterministic baselines；
10. which Policy feedback signals predict later learning outcomes。

这些问题应通过代码审计、真实使用和实验逐步回答，而不是继续在 PRD 中制造伪精确。
