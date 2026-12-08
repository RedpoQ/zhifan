# 知返 Product Charter

## 1. 产品类别与使命

> 产品定义的唯一来源是 [PRODUCT_DEFINITION.md](PRODUCT_DEFINITION.md)（2026-11-25 裁决）。
> 本文件只保留使命、长期原则与边界；反映定义的那几句不再于此重述。

知返是一个**AI 原生、本地优先、以统一学习 Agent 协调学习、并允许用户直接操作的个人主动学习工作台**。

2026-11 的产品方向已转为统一学习 Agent 与可直接操作的工作台：用户可在产品内理解、练习、修正和复习，也可记录产品外的学习。资料与目标不是开始学习的前置条件；模型不可用时，需要模型的能力明确失败，不依赖模型调用的确定性能力保留（边界见 [PRODUCT_DEFINITION](PRODUCT_DEFINITION.md) `DEF-07`）。11-01 已取消原 v0.2 发布推进；旧 Materials-first 合同保留为历史，当前范围与验收由 [PRD.md](PRD.md) 定义。

Agent 是核心交互与学习协调方式；产品目的仍是帮助用户学习和做下一步决策，用户也可直接操作同一份学习内容。

正式使命：

> **在不要求学习必须发生于知返内部的前提下，根据用户的学习目标和真实学习证据，持续减少对当前学习状态与下一步行动的不确定性，并帮助用户把有限时间投入到最有价值的学习行为中。**

用户语言版本：

> 我想真正学会这件事。知返不必替我完成所有学习，但应帮助我判断自己现在在哪里、下一步最值得做什么，并在适当的时候确认我是否真的前进了。

**2026-11-08 首期切入点（待产品验证）**：先解决“我在 AI/教材/IDE 等工具学过的内容和未解问题，下一次为什么还得重新解释、重新整理、重新开始”。知返应让用户主动保存有来源的学习片段，形成可找回、可修改的笔记与行动上下文，并在后续学习中复用。长期使命仍是以真实表现为依据的下一步学习决策；首期学习连续性价值不取代 Evidence-first，也不把保存的文本当成掌握证据。

## 2. 首要用户

首要用户：

- 需要在有限时间内系统学习课程内容、备考和复习的大学生；
- 有持续认知型学习目标、会跨教材、课堂、视频、AI、IDE、题库等工具学习的长期自学者。

知返当前不试图覆盖所有“学习”类型。V1 重点仍是可通过知识与认知表现产生可靠 Evidence 的持续学习目标。

## 3. 用户核心问题

知返保留四个长期学习决策问题。在进入这些问题之前，首期需要解决一个更直接的**使用摩擦**：学习分散在 AI 对话、资料、笔记和工具之间，用户难以在下次学习时找回背景、未解问题和已作出的选择。连续性是降低学习决策负担的入口，不是能力掌握的替代指标。

四个长期问题：

1. **我到底会不会？**
   阅读流畅、熟悉感和完成活动容易制造“已经掌握”的错觉。

2. **为什么不会？**
   失败可能来自 prerequisite、概念边界、程序执行、应用映射、一次失误或其他原因；错误归因会浪费学习时间。

3. **现在最值得做什么？**
   阅读、解释、练习、检索、诊断、验证、复习、前进或停止都可能是合理动作，关键是当前哪一个价值最高。

4. **我是真的前进了，还是只是花了时间？**
   Activity、Evidence 与 Verified Progress 必须分开。

## 4. 用户层核心循环

~~~text
组织 → 理解 → 训练 → 复习
~~~

这仍是用户可以理解的主循环：

- **组织：** 看清当前目标、资料与学习结构；
- **理解：** 建立必要的概念和上下文；
- **训练：** 通过 retrieval、discrimination、procedure、application、production 等主动表现产生学习与 Evidence；
- **复习：** 在合适时机修复、重新提取、再次验证并重新分配学习资源。

该循环不是 rigid pipeline。真实学习可以在知返之外发生，也可以在理解、检索、练习和反馈之间来回切换。

## 5. 底层 Learning Alignment Loop

正式目标、证据与验证路径的长期方向是（不是日常教学必经步骤）：

~~~text
Goal
→ Objective
→ Evidence
→ Interpretation
→ Decision
→ Policy
→ Learning Action
→ New Evidence
↺
~~~

具体语义见 [LEARNING_MODEL_V1.md](LEARNING_MODEL_V1.md)。

知返不要求拥有学习发生的全部场景。课堂、教材、视频、纸笔、IDE、题库、ChatGPT 或其他工具都可以成为学习发生的位置。

知返真正需要维护的是：

> **Goal → Objective → Evidence → Next Action 的连续性。**

在首期产品中，这一连续性首先通过可追溯的学习来源、用户确认的笔记、未完成行动和可恢复的工作区呈现。用户可以暂时没有 Goal 或 Evidence，也能保存内容、继续学习；Agent 不强迫用户先建立完整学习模型。

## 6. 产品原则

1. **Evidence first。**
   事实优先于标签；历史 Evidence 是能力推断的基础，当前解释必须可修正。

2. **Activity ≠ Evidence。**
   看过、读过、完成过、停留过不自动证明学会。

3. **整体学习效率优先。**
   目标不是让用户做更多题或停留更久，而是在有限时间、精力和机会成本下提高有意义的学习进展。

4. **Priority ≠ Weakness。**
   最弱的知识点不一定最值得现在处理；Goal relevance、prerequisite leverage、deadline、可推进性和成本都可能改变决策。

5. **只测量会改变重要决策的东西。**
   额外 Evidence 必须证明其 decision value。系统允许不知道。

6. **保留 productive cognitive effort，删除 product friction。**
   retrieval、reasoning、problem solving 等必要认知努力应保留；无意义导航、重复确认、过度测试和不必要模型等待应减少。首期重点测量跨会话恢复、找回来源、重复解释和整理时间是否下降。

7. **学习可以发生在产品外。**
   外部自然 performance 能成为 Evidence 时，应优先复用，而不是重复测试。

8. **Formal Verification 与轻量决策分离。**
   “足以决定下一步”不等于“足以声明 Stable 或 Transfer Verified”。

9. **本地优先与 Minimum Data。**
   资料与学习记录默认在本机保存；资料导入、解析、切分、检索、阅读、笔记、历史与复习调度的确定性部分不调用模型。用户明确配置并使用远程 Provider 时，模型所需材料会按该功能发送到所选服务，本地优先不等于远程 AI 请求完全离线。默认保存最少必要的学习数据；不以持续摄像、全局键盘、窗口监控或完整浏览轨迹作为 learner model 基础。

10. **Agent 核心交互，事实由产品持有。**
    Agent 承担教学协调、相关上下文找回、任务与计划候选、参考解释及受约束分析；用户也可直接编辑内容、接受或拒绝建议。首期主动性限于用户请求和前台相关上下文的非阻断式建议，不默认后台监控或自动操作其他应用。无可用模型时保留资料、阅读、笔记、历史与手动安排；需要模型的能力明确失败并给出可执行引导，不伪造 AI。keyless Provider（本地网关）是合法模型配置，不以是否填写 API Key 判断模型能力。AI 不拥有 learner-state truth 或正式 Policy 的决定权；日常教学判断与正式判定的分工见 [LEARNING_MODEL_V1](LEARNING_MODEL_V1.md#13-llm-algorithms-and-agent)。

11. **解释性优先于伪精确。**
    不把未经校准的 mastery 百分比包装成心理事实。用户应该看到当前 Claim、依据、不确定性和推荐原因。

12. **复杂度必须证明价值。**
    新的 Objective、Construct、measurement、LLM call 或算法，至少应改善 Evidence 解释、下一动作、延迟学习结果，或以更低成本取得同等效果。

## 7. Exam Mode 与 Mastery Mode

二者不是两套 learner model。

它们共享：

- Goal / Objective structure；
- Evidence history；
- Warranted Claims；
- Action History。

不同之处主要在教学目标、优先级和时间范围；是否纳入现行正式 Policy 另按其合同裁决：

- **Exam Mode** 更重视 deadline、考试范围、分值、题型匹配和单位时间得分回报；
- **Mastery Mode** 更重视 prerequisite structure、长期保持、未来复用和 transfer。

目标可以改变“下一步怎么做”，不能改写已经发生的 Evidence。

## 8. 产品边界

知返不是：

- 通用 AI Chat（但允许用户主动保存有来源的 AI 学习对话选段，不能因此自动读取第三方聊天历史）；
- PDF Chat / 摘要器；
- 题库；
- Anki 克隆；
- 课程平台；
- 通用笔记或知识图谱工具（但首期必须能编辑、找回学习笔记并关联可追溯来源）；
- 学生监控系统；
- 心理、智力或“学习风格”测评系统；
- 一个要求所有学习都必须发生于自身内部的封闭平台。

独立笔记、知识关系、交互学习和扩展能力服务学习内容与行动；完整 Wiki、自动知识本体和统计 learner model 仍须证明价值，不能因采用 Agent 形态自动扩大范围。P0 的**手动复习安排与到期列表**不等于自动间隔算法或系统通知，后者需独立验证。

## 9. AI / Algorithm / Agent 边界

用户拥有学习控制权；LLM 可以动态组织教学，但不能把生成结果变成能力事实。[学习模型 §13](LEARNING_MODEL_V1.md#13-llm-algorithms-and-agent) 定义日常教学与正式判定的边界，[架构契约](ARCHITECTURE_CONTRACT.md) 定义执行与写入职责。

该分工同时约束产品定位：不为了强调 AI 原生，把资料导入、解析、切分、检索、阅读、笔记、历史、复习调度等确定性能力或确定性判定改写为模型调用（[PRODUCT_DEFINITION](PRODUCT_DEFINITION.md) `DEF-07`）。

LLM 输出首先是候选，不直接成为能力事实。结构合法或来源可定位只证明相应前置条件，不能单独证明答案的语义正确性；alpha 的 AI 任务需要真实 Provider 运行与人工语义核验。

原始回答、历史系统评价、用户自评与能力 Evidence 分别记录。AI 判断或规则评分必须具有明确适用合同；不可靠时弃判，保留 unknown。skip、不知道、完成阅读或自评“符合参考”不自动表示能力失败或掌握。能力解释必须依据可追溯表现、冻结任务与条件；Formal Verification 需要独立的相应证据，工程验收通过也不证明长期学习效率提高。

## 10. 当前产品形态

当前代码与发布事实不由本 Charter 定义。2026-11-08 的首期切入点与新 P0 属文档修订提案，不能直接解释为 main、集成分支或正式 Windows 候选已经交付。

截至最近一次正式事实审计，Windows Desktop 仍是主要交付形态，本地单用户、无账号、无云同步，资料与学习数据默认保存在本机。当前能力、代码边界与发布状态以 [CURRENT_PRODUCT_SCOPE.md](CURRENT_PRODUCT_SCOPE.md) 为准。

本 Charter 的长期模型不表示主线已具备完整 Learning Loop。Goal / Objective / Evidence / Policy / Action Session 的内部实现与用户集成差距由 Current Product Scope 记录；哪些内容进入下一切片以 PRD 和路线图为准，不沿用旧 alpha 的整批延期标签替代当前范围。资料解析优先评估成熟开源方案，保留资料身份、版本、来源和历史；具体选型必须经过固定样本对照，不由本 Charter 指定依赖。

## 11. 文档三层职责

Canonical product documentation 分三层：

1. **Product Charter — Why / Who / Boundary**
   [PRODUCT_CHARTER.md](PRODUCT_CHARTER.md) 负责长期产品定位、用户、核心问题、原则和非目标。

2. **Learning Model — How learning decisions are reasoned about**
   [LEARNING_MODEL_V1.md](LEARNING_MODEL_V1.md) 负责 Goal、Objective、Evidence、Interpretation、Verification、Policy、Construct / Domain 和 AI 边界。

3. **PRD — What product behavior is being built and validated**
   [PRD.md](PRD.md) 负责用户旅程、产品对象、交互行为、验证目标、成功指标和下一验证范围。

另外：

- [CURRENT_PRODUCT_SCOPE.md](CURRENT_PRODUCT_SCOPE.md) 只记录当前代码 / 发布事实；
- [DECISIONS.md](DECISIONS.md) 保存历史决策，旧决策不得脱离时间背景解释为当前 canonical 方向。

## 12. 长期成功标准

知返的长期成功不是：

- 用户做了更多题；
- session 更长；
- AI 调用更多；
- mastery score 更高。

更重要的是：

- delayed novel performance 更好；
- false mastery 更少；
- false remediation 更少；
- learning gain per study minute 更高；
- 用户为获得有效学习决策付出的 assessment / product burden 更低；
- 用户在“准备开始学习”时自然愿意回到知返，因为它能减少“现在该做什么”的决策负担。
