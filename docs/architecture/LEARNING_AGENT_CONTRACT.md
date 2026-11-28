# Learning Agent 架构契约（提案）

> 状态：设计提案，供产品确认与后续架构审计；不代表实现已存在或本文件授权改 schema/API/UI。基线 `b7f9cbab`，分支 `design-learning-20261115`。一级导航维持「概览 / 笔记 / 目标 / 复习」——**该前提已于 2026-11-24 裁决取消**，现行入口以 [PRD](../PRD.md) §5 与 [CURRENT_PRODUCT_SCOPE](../CURRENT_PRODUCT_SCOPE.md) §3 为准。
>
> **与 PRD 的关系**：产品行为、范围与验收以 [`PRD.md`](../PRD.md) 为准；本文件只负责实体、owner、事务与证据语义，不建立第二套产品验收来源。
>
> 现状锚点按本基线源码列出。`现存`只描述已有字段/状态；`新增`是待批准的产品契约。凡涉及新增持久状态，先按 `docs/ARCHITECTURE_CONTRACT.md` §7 明确 owner、入口、事务与迁移，再另行授权实施。

## 1. 六阶段工作流

阶段顺序与回退选择属于 **Engineering heuristic**，用于说明编排边界，不宣称普遍的学习科学顺序；实体写入 owner 以各领域实现为准。

| 阶段 | 进入条件 | 退出条件 | 阶段状态 owner | 界面最小可见事实 |
|---|---|---|---|---|
| 目标 | 用户提出目标；允许只有问题/粗目标，资料不是前置条件 | 用户确认可表达的结果或明确暂不设目标；有目标时形成可检验 Objective 候选 | 产品目标由 `goal_intent_service` 拥有 `goals`、`goal_intent_versions`、`goal_lifecycle_events`、`goal_capabilities`、`goal_phases`；严格 1A 版本由 `goal_objective_service` 拥有 `goal_versions`、`objectives`、`objective_versions` 与 bindings | 当前目标原文/约束，哪些是用户确认、哪些尚未定义；不显示掌握百分比 |
| 诊断 | 存在目标或用户请求判断下一步；已有自然表现则先复用 | 取得足以改变下一动作的证据，或明确显示「未知/证据不足」并选择低风险可逆动作 | 判分事实由 `answer_service` / `review_validation_service`；观察由 `activity_service`；只读解释由 Evidence 服务。Agent 只协调 | 诊断问题/来源/是否用提示；诊断结果标注判分器或模型推断及其限制 |
| 规划 | 目标/约束可用，或用户要求安排；不要求诊断一定完成 | 用户接受/编辑/拒绝下一动作，或选择暂不计划 | 既有计划 owner 持有 `plan_revisions`、`plan_tasks`；学习决策候选由 `deterministic_policy_service` 产生 | 展示下一动作、原因、估时（未知可空）和可拒绝/编辑入口；`done` 仅表示任务完成 |
| 学习 | 选定 BUILD/讲解/建模/资料阅读等动作 | 用户可开始尝试、继续学习、暂停或返回规划；阅读/讲解完成本身不代表能力提升 | 学习活动与观察归 `activity_service`；内容归各自资源 owner；Agent run 只归 Agent 域 | 当前材料/单元、主动参与方式、提示级别、保存的回答/草稿状态 |
| 练习与复习 | 用户开始练习或到达已安排的复查；不把 due 当命令 | 提交作答或回忆；结束活动；必要时安排下一次复查。结束不等于掌握 | 题目/Attempt/Weakness 归 `answer_service`；复习会话与排期归 `review_session_service`；旧 `review_tasks` 仍按现有 R1 适用性约束 | 独立/提示后作答、原回答、判分结果（含 unknown）、自评、来源和复习安排分别呈现 |
| 评估 | 用户选择独立测试，且有符合准入条件的冻结题目/标准 | 只读得出有界结果或样本不足；缺口回到学习/规划，冲突或未知保留不确定 | 新测试候选/呈现仍待题目域 owner 批准；Attempt 归答题域；Warranted Claim 由 Evidence 聚合只读重算 | 明示题目未参与本轮训练、范围/时间间隔/迁移条件、样本数、unknown 与结果边界 |

### 回退规则

1. 评估发现未覆盖维度、反证或 `unknown`：进入**规划**选择 BUILD / DIAGNOSE / VERIFY / MAINTAIN；若缺口可直接修复，再回到**学习**。评估记录保留，不覆盖旧 Attempt。
2. 练习错误或部分正确：只能由适用判分器的真实结果产生 Weakness（当前 `answer_service` 规则）；`unknown` 不生成“错误”结论。Agent 推断可建议诊断，不得直接改写 Weakness/掌握状态。
3. 用户修改目标：产品目标路径追加新的 intent version；严格 1A 路径追加新的 sealed Goal/Objective 版本并重算后续候选；不重解释历史 Evidence，不改写旧版本。两条 `goals` 创建路径（`goal_intent_service.create_goal` 与 `goal_objective_service.create_goal_version` 的 `new_identity` 分支）均可达，二者关系是已知张力；本文件不决定合并或互斥，任何所有权调整须先有 ADR。
4. 用户选择“不知道”、退出、跳过或无样本：保留 unknown/缺失；不自动回退成 wrong，也不把缺失解释为能力差。
5. 学习者可以任意阶段退出、直接学习或返回目标；阶段跳转是编排，不写独立阶段行。

## 2. 数据流

下列箭头列出输入 → 输出及写入 owner；读取是只读投影。无指定 owner 的新增能力标为待定，不可由 Agent/API 临时写入。数据流编排属于 **Engineering heuristic**；具体持久化 owner 是现状事实。

```text
组织：documents/pages/chunks（资料摄取 owner 写）
  → learning_units（学习单元 owner 写；含 document_id、content_revision_id、source_refs_json）
  → 产品目标（`goal_intent_service` 写 `goals` + `goal_intent_versions` + `goal_lifecycle_events`；创建目标只产生此模型）
  →（可选）严格 1A Goal/Objective 版本（`goal_objective_service` 写 `goal_versions`/`objectives`/`objective_versions`/bindings；仅在 Objective sealed 且文档 scope 非空后追加；产品目标可长期没有 sealed Goal version）
  → 诊断（输入：目标版本 + 冻结任务/自然表现；输出：Attempt/observation，answer_service/activity_service 写）
  → 解释（只读：interpret_attempt → Evidence Ledger；聚合 supporting/counter/unjudgeable/excluded，Evidence 服务读）
  → 规划（输入：`goalVersion` + `objectives[].claimProfile` + `runtimeContext.constraints`；`decision_trace_service` 生成 basis，`deterministic_policy_service` 产候选，`decision_trace_service` 写 decision_traces/action_events；活动历史尚未进入 basis）
  → 学习（用户选动作；review_sessions/learning_activities 持有活动状态；材料/教学内容由原资源 owner 写）
  → 练习（questions 冻结题目；answer_attempts 追加原回答及 result；answer_service 写，弱点按现有适用判定写 weakness_items）
  → 复习（review_sessions + prompts/hints/responses + review_schedules；review_session_service 写；结果不改变旧 ReviewTask 形状）
  → 评估（新增：从未参与训练的独立题集 + 延迟/迁移条件取样；提交仍落真实 Attempt，评估集合/独立性证明待题目域 owner 定义）
  → 回到规划（只读重算 Claim Profile 和候选；新 evidence 可新增 decision_trace，不覆写历史）
```

数据流守则：Activity ≠ Evidence ≠ Verification Claim；`learning_activities.status='completed'` 是活动结束；`review_sessions.state='completed'` 也是活动结束；两者都不能推导掌握。`decision_traces` 是不可变决策依据，不是 learner state。当前 `Claim Profile` 是只读派生，无持久化 Claim 表。

## 3. 状态转换表

本表共 **23 条数据行**。涉及规范性学习语义的条目按 §4 的证据类别标注；事务、幂等与状态守卫属于 **Engineering heuristic**（工程约束），不代表学习效果证据。

| 当前状态 | 触发动作 | 守卫条件（前置校验） | 新状态 | 副作用（写谁） | 失败回退 |
|---|---|---|---|---|---|
| 目标不存在/产品目标已存在且需追加严格 1A 版本 | 创建产品目标，或从 sealed Objective 与文档范围追加 Goal version | 创建产品目标：文本有效、不要求资料/Objectives；追加严格 1A 版本：Objective 已 sealed，`scope.documentIds` 非空且每个文档绑定可核验 | 创建时写 `goals` identity + `goal_intent_versions(version_no=1)` + `goal_lifecycle_events(created→active)`；严格 1A 版本只在其前置条件满足后追加 `goal_versions`、`objectives`、`objective_versions` 与 bindings | 产品目标由 `goal_intent_service` 在同一事务写入且不创建 `goal_versions`；严格 1A 版本由 `goal_objective_service` 在版本集事务写入 | 对应工作单元整体回滚；产品目标允许保持零个 sealed Goal version |
| Goal version sealed（现存 `goal_versions.sealed_at`） | 用户编辑目标/约束 | `expected` 当前版匹配；历史版不可变 | 新 `goal_versions.version_no`；旧版保留 | `goal_objective_service` 写新版本 | 冲突 409，保留草稿 |
| Objective version unsealed（现存 `objective_versions.sealed_at IS NULL`） | 完成 Objective 定义 | action/content/condition/criterion/grounding 完整；来源 revision 可核验 | sealed Objective version | `goal_objective_service`；绑定集合在 seal 前组装 | 回滚未封存组装；不更新 sealed 版本 |
| Plan proposal（现存 `plan_revisions.revision_no IS NULL`） | 用户接受计划 | Proposal 属于该 Goal；尚未被采纳 | 新 accepted `plan_revisions.revision_no`; Proposal 保留 | 计划 owner 写 revision 和新 `plan_tasks` | 整体回滚；proposal 可再读 |
| `plan_tasks.status='todo'`（现存） | 用户开始任务 | task 属于当前 plan revision；状态仍 todo | `in_progress` | 计划 owner 更新 task | 状态冲突时返回当前行，不重复启动 |
| `plan_tasks.status='in_progress'`（现存） | 用户完成任务 | 同一 goal/revision；用户显式完成 | `done` + `completed_at` | 计划 owner 更新 task | 事务回滚；完成任务不写 Evidence |
| 无活动行（现存 `learning_activities`） | 开始学习/练习/复习活动 | activity_kind 合法；资源/目标引用可解析 | `status='active'`，追加资源/Goal links | `activity_service`，一个事务 | 不创建半链接活动；用户可重试幂等键 |
| `learning_activities.status='active'`（现存） | 结束/放弃活动 | 当前状态仍 active；duration 非负或未知 | `completed` / `abandoned` + `ended_at` | `activity_service` | 冲突不覆盖；只重读状态 |
| 无观察行（现存 `learning_observations`） | 记录用户报告/应用观察/导入/模型推断 | activity-resource 已关联；显式 source_type/method；dedupe 未冲突 | 追加 observation；修订用 `supersedes_id` | `activity_service` 同事务写观察及关联 | 同键同指纹重放原行；异指纹冲突；原行不修改 |
| `review_sessions.state='prepared'`（现存） | 用户开始复习会话 | scope/revision 有效；仍 prepared | `active` + `started_at` | `review_session_service` 更新会话；只绑定创建会话时已存在的 activity，不启动或改变 activity 状态 | 失败回滚到 prepared |
| `review_sessions.state='active'`（现存） | 追加提示/回答 | session active；prompt 属于该 session；顺序与 dedupe 合法 | session 仍 active；append prompt/hint/response | Review Session owner；response 可引用 observation | 保留原回应；同键 replay；异载荷冲突 |
| `review_session_responses.self_assessment` 空（现存） | 用户自评回应 | 只能 `understood/partial/unsure`；**现存缺口**：写入侧未强制它与 `source_type='user_report'` 一致；读投影把 `selfAssessmentSource` 硬编码为 `user_report`，会掩盖真实来源（例如 `model_inference`）。**候选修法（需产品/领域 owner 选择并单独授权实现）**：①服务层拒绝存在 `selfAssessment` 且 `sourceType != 'user_report'` 的组合，并明确 `app_observed` 是否可作回应来源；②投影回读真实 `source_type`，API/UI 将自评内容与来源分列呈现。两者涉及的产品语义需先定，不在本文件决定。 | 追加 response 自评；实际 `source_type` 按独立入参保存 | Review Session owner；服务层只分别校验两个枚举，DB 无跨字段 CHECK | 当前不能据此声称自评只进入用户报告字段；需修复后验收 |
| 复习回应无评分（现存；无四级列） | 用户给回忆质量 1–4（契约新增） | 必须是本次回应的用户评分；不能从判分器反推 | 新增**待定字段/子实体** `recall_rating=1..4` | **新增**复习域持久化；owner/迁移须批准 | 未批准前不写现有 `self_assessment`；拒绝未知枚举 |
| `review_sessions.state='active'`（现存） | 用户结束会话 | 会话活动已开始；允许无回应结束 | `completed` + `ended_at` | `review_session_service` | 失败则仍 active；绝不写掌握 |
| `review_schedules.state='scheduled'`（现存） | 到期/用户延后/忽略/完成复查 | due_at 非空才可称“到期”；动作显式 | `reviewed` / `deferred` / `ignored` | `review_session_service` 的 schedule owner | 缺少 due_at 显示未安排；不得当最差优先级 |
| 题目可作答（现存 `questions`） | 用户提交答案/skip | 当前题 revision 可作答；幂等键同题同载荷 | 向既有 `answer_attempts` 追加行；`result ∈ correct/partial/wrong/unknown` | `answer_service.submit_answer` 单事务；Attempt append-only | 整体回滚；同键同指纹读首次结果；异载荷 409 |
| Attempt `result='unknown'`（现存） | 后续策略读取 | 不可由 unknown 自动转换；只允许新增独立证据 | Attempt 不变；解释为 unjudgeable/excluded | Evidence interpretation 只读；不新建 Weakness | 保留 unknown；不降级为 wrong |
| Attempt 已存在（现存） | 用户追加自评 | Attempt 存在；值限现有 `MATCHES_REFERENCE/PARTIALLY_MATCHES/DOES_NOT_MATCH/UNSURE` | 新 `attempt_self_assessments` 追加行 | Recall owner，append-only | 保留旧自评；不可更新/删除 |
| 新评估尚无独立样本（新增集合语义） | 评估器准入独立题 | 题目训练暴露/提示/原题关系可核验，评估题未训练且 criterion 冻结 | 新增评估采样记录（实体与字段待题目域 owner 定义） | **新增 owner 待定**；不得借用 `review_tasks` | 独立性无法证明则标不合格，不纳入分数 |
| 有独立评估结果（新增派生状态，不落影子列） | 用户要求评估 | 题量和题型覆盖达到预设门槛；unknown 单列 | 可重算的 bounded claim / 样本不足 | Evidence aggregation 只读输出；评估记录追加于真实 Attempt | 条件不足返回“样本不足”，不形成状态 |
| 有 supporting/counter 证据（现存只读 Claim Profile） | 新练习/复习/外部表现产生 | 原始任务绑定精确 sealed Objective 和冻结 Instrument；revision 条件满足 | Claim Profile 重算，support/contest 并存 | `evidence_aggregation_service` 只读；decision owner 可写新 trace | 不修改旧解释快照；不支持/冲突则保留 unknown |
| Agent run active（现存 Agent 状态） | Agent 解释/提出计划 | Provider/授权/工具快照校验；输出为候选 | Agent run terminal；无 learner state 写入 | Agent owner 写 `agent_runs/messages`；用户接受后调用领域入口 | failed/cancelled/interrupted 不能伪装成功或写业务事实 |
| 计划/目标收到模型推断（新增边界，无事实列） | Agent 提出 misconception/下一步假设 | 输出必须含 `source_type=model_inference`、模型/提示版本、对象引用、置信表达与可撤回状态 | 仅候选；被用户确认时追加用户报告事实 | 新候选存储形式待 Agent/领域 owner 批准；禁止写 `app_observed` 或 `answer_attempts.result` | 不可解析/模型不可用则不写；只显示未验证建议 |

**新增实体明确清单**：评估集合/独立性证明、四级回忆评分承载、Agent 推断候选的长期记录方式均未在现有 schema 中找到对应正式字段；在 owner 与事务语义确认之前，不实施，不塞入 `evaluation_json`/`details_json` 形成未治理的影子字段。

## 4. 证据模型

四级回忆评分（**新增产品枚举**，不是现有 schema；**Domain-dependent**）：1「未能提取」= 无相关内容/明确想不起；2「线索后提取」= 看过提示后才说出；3「部分独立提取」= 无提示但只提取到部分目标要点；4「完整独立提取」= 无提示、满足本次预先定义的回忆范围。评分记录是用户对自己回忆过程的报告（**Engineering heuristic**），必须与 `self_assessment=understood/partial/unsure` 分列；不得从正确率、提示点击或模型推断自动换算。若没有可信 rubric，仍允许用户评分，但只作为自报事实，不作为掌握结论。未来新增字段时，应以约束或测试验证 rating 与 `result` 的任意组合均不会自动产生系统判分。

| 证据类别 | 现有承载字段/实体 | 可信范围 | 能否互相推导 | 对状态的效力 | 依据类别 |
|---|---|---|---|---|---|
| 用户自评（本契约术语 `understood/partial/unsure`） | `review_session_responses.self_assessment` 支持这三值（`m0006_review_sessions.py`）；题后旧自评 `attempt_self_assessments.self_assessment` 实际枚举为大写四值（`schema.sql`）；均 append-only | 只证明用户在时间点表达了该自评，不证明答案正确/掌握 | 不得转换成判分器结果、Claim 或 Agent 观察；不能从表现推导自评 | 只可作为参考/用户偏好输入；不能单独触发“已掌握”、weakness 清除或验证通过 | **Engineering heuristic** |
| Agent 推断 | 活动观察的 `learning_observations.source_type='model_inference'` 是现存来源标记；其 `method/body/details_json` 能承载观察记录形状，但没有正式、独立的“假设”生命周期合同 | 表达模型提出了什么推断，不是被观察事实；需保留来源、时间、模型/提示版本、不确定性 | 不可写入 `app_observed`；不能升级成用户事实；用户确认须另追加 `user_report` | 只能作解释/候选行动参考，不能单独转换 Goal/Weakness/Claim/Review 状态。若要持久化候选，新增 owner/字段待定 | **Engineering heuristic** |
| 真实练习结果 | `answer_attempts.result`=`correct/partial/wrong/unknown`、`evaluation_json`、`observation_context_json`、`question_id`、`created_at`；来源题 `questions.instrument_snapshot_json` | 仅在冻结任务/判分器适用时，是该题、该条件下的判分器观察；不是普遍能力结论。旧题/不适用判分器须保留 unknown | 不得由自评或 Agent 输出推导。Wrong/partial 也只支持有界反证；一个复合题失败不推导所有前置能力失败 | 只有有效、精确绑定 Objective 的判分表现，能作为 Evidence aggregation 的输入；目前答题域可基于 wrong/partial 创建 Weakness。`unknown` 不触发 wrong/weakness；不能直接触发“已掌握” | **Domain-dependent** |
| 复习结果 | 现有 `review_session_responses.body/source_type/hint_used/occurred_at/observation_id` 与 `review_session_hints`；可选自评仅三值；旧 `review_validation_attempts.result` 四值 | 回忆回答是原始表现；提示使用与评语分列。旧验证 `correct` 语义只为本轮验证通过；session completed 只表示活动结束 | 自评不能变为评分结果；活动结束不能推导能力；只按显式判分器与冻结任务解释。四级回忆评分是新增，不等同于正确率 | 适用旧验证转换由 `review_validation_service`/既有 Review owner 控制；新的 ReviewSession 回答当前不自动写 Weakness/ReviewTask/Claim。四级评分只能作参考，除非另批判分合同 | **Domain-dependent** |

### 证据共通不变量

以下共通不变量均属 **Engineering heuristic**（保守的工程与产品边界），不是已经验证的学习科学结论：

- 原始事实不可被当前解释覆盖；历史 Evidence 保留、Claim 可重算。
- 不可靠判分、缺少来源/题目绑定、缺失条件、拒答/skip 必须保留 `unknown`、excluded 或 unjudgeable；不补造负证据。
- Agent 生成的解释必须在 UI/API 语义上明确标“推断/建议”，不得落入事实列或以 `source_type='app_observed'` 保存。
- Activity 完成、计划 task done、材料阅读、对话记录、用户满意都不是能力 Evidence。

## 5. 三层设置边界

| 层级 | 谁写 / 存在哪 | 范围 | 改动失效规则 |
|---|---|---|---|
| 学习策略 | 产品决定；确定性算法 owner 实现并版本化策略；现有 `deterministic_policy_service` 有 policy 版本输入，但没有用户策略设置表 | 选择/排序/停止规则、证据门槛；用户只可改产品明示的开关/强度，不能改判分/掌握标准 | 策略版本变化必须使决策 basis/fingerprint 失效并重算新建议；不重算历史事实、Attempt 或已封存 Goal/Objective。开关/强度字段为新增，持久位置待 owner 确认 |
| 个人偏好 | 用户自由编辑；偏好存储目前未在学习域 schema 中发现，新增 preference owner/本地存储位置待定；不得复用 Agent 域表（`agent_settings` 定义见 `backend/app/storage/migrations/m0016_agent_provider_config.py:40-47`，只承载 Agent 配置） | 展示、学习时段偏好、讲解详略、默认提示强度、偏好的教学方式；不能改变证据可信标准 | 改偏好只使展示/候选排序失效；仅当偏好改变了明确计划输入时生成新计划版本。原始学习事实和既有判定不失效 |
| DSH Runtime | 运维/打包配置写入；Agent 域拥有 provider/runtime 事实：`agent_providers`、`agent_settings.active_provider_id`；运行时环境和打包选择归部署/DSH adapter | Runtime 是否存在/可启动、Provider 可用性、能力与资源限制；用户不可见内部二进制路径、运维 secret 和部署细节。用户对自己的 Provider 配置按现有 Agent 设置流程操作，但不能控制运维层 | Runtime/provider 可用性变化只使 run 能力与运行时建议失效；不改变策略、偏好、Evidence 或历史判分。Provider 切换不触发重算复习排期 |

## 6. 验收标准

每项需在未来实现切片绑定具体版本、数据库 fixture 与证据路径。本轮文档本身不声称这些实现已验收。

| # | 可观察事实 | 判定方式 | 证据类型 | 当前可验收性 |
|---|---|---|---|---|
| 1 | 用户自评写入只进入用户报告字段，任何自评值都不能生成“已掌握” | 先修复写入/读投影来源缺口，再以每个自评枚举检查 Attempt/Claim/Weakness；本基线没有持久 `mastered` 状态，须先定义可观察的判定对象 | 单测 + SQLite 集成 | **当前不成立且不可完整验收**：来源行为实测不符；须先修复来源语义，并定义非恒真的掌握判定对象 |
| 2 | Agent 推断在界面/记录中带推断来源，不进入 `app_observed` 或事实列 | 固定模型推断输出并检查 source_type、来源/版本与领域行 | 单测 + API 集成 | **可验收**：来源字段与相关记录可检查 |
| 3 | `answer_attempts.result='unknown'` 不创建错误 Weakness，不进入 counter evidence | 不可判题、空答案、缺条件三个 fixture 检查 DB 与派生 Claim | 单测 + 集成 | **可验收**：既有 Attempt 与 Evidence 投影可构造 |
| 4 | wrong/partial 只被解释为题目/Objective 条件范围内的证据 | 以复合 Objective 失败例检查未绑定依赖 Objective 不被标失败 | 单测 + 语义样本审查 | **当前不可验收**：仓库没有前置/依赖图；需先定义并实现依赖实体与绑定语义 |
| 5 | 评估只使用未参与训练的独立题；独立性无法证明则结果为样本不足/不计分 | 训练题曝光后尝试加入评估集必须被拒；独立题以冻结 identity 通过 | 单测 + 集成 + 人工题集核对 | **当前不可验收**：没有题目曝光登记实体及 owner；需先批准独立性登记与准入模型 |
| 6 | 延迟保持只有间隔达到预注册 N 天才计算 | 时间戳边界 N−ε / N / 缺失分别测试；不足显示“样本不足” | 单测 + 集成 | **当前不可验收**：无延迟保持指标计算实现；需先确定并实现计算入口 |
| 7 | 迁移只计入预先声明的换材料或题型任务，不能仅改题面文字冒充迁移 | 验证冻结材料/题型来源维度；相同训练题不计 | 单测 + 人工审题 | **当前不可验收**：题目与证据无 transfer/source 维度；需先定义并持久化迁移来源和条件 |
| 8 | `review_sessions.state='completed'` 与 plan task done 不产生 mastery/claim | 完成会话和 task 后比较派生 Claim 与 Evidence 输入 | 单测 + SQLite 集成 | **可验收**：可用现有状态与只读派生输入判定 |
| 9 | 提示后作答与独立作答被分别记录、分别解释 | 使用 hint_used 0/1 配对尝试，检查快照及 Evidence 条件 | 集成 + UI 真机 | **可验收**：现有提示与回应记录可构造检查 |
| 10 | 自评 `understood` 不能驱动“本轮验证通过” | 只提交自评、不提交适用 Attempt，状态保持原值 | 单测 + 集成 | **需先确定状态字段**：可用 `review_validation_attempts.result` 作为判定对象并统一此前置定义 |
| 11 | 指标样本不足明确不计算，不以 0 或猜测值代替 | 测试每个指标的最小 n、缺失和分母为零情况 | 单测 + 导出 CSV 核验 | **当前不可验收**：四项指标均无计算实现；需先批准指标实现与导出路径 |
| 12 | 复习自评与四级 recall rating 分列，rating 不冒充判分 | 数据库/API schema 区分二者，交叉组合仍不产生系统结果 | 集成 + UI 真机 | **当前不可验收**：四级 rating 字段尚未批准；需先决定字段/owner 与“不得换算”的可执行约束 |
| 13 | 策略修改重算决策 basis，不回写学习历史；偏好修改不改变 Evidence | 快照前后比较历史行与新 trace/fingerprint | 单测 + SQLite 集成 | **可验收**：策略 basis、trace 与历史行可比较 |
| 14 | 目标、诊断、规划、学习、练习/复习、评估六阶段均可回退或结束，不强制导航变更 | 使用至少一条评估→规划→学习闭环以及直接跳过规划场景 | Desktop 真机 + 事件证据 | **当前不可验收**：独立评估阶段及样本准入未定义；需先定义评估合同和可构造的闭环 |
| 15 | 数据可本地导出、删除；退出后不再采集；导出不含原文/密钥/路径 | 使用测试参与者资料执行导出/删除并扫描脱敏字段 | Desktop 真机 + 清理证据 | **当前不可验收**：无统一导出/整库删除 API；需先定义数据生命周期与操作接口 |

## 7. 不做清单

- 不改四个一级导航（概览 / 笔记 / 目标 / 复习），不增加第五个“学习”一级入口。
- 不建新 AI 平台、Agent 平台或通用工具市场；Agent 仍是现有工作台的协调者。
- 不扩成通用 RAG Chat、向量数据库或自动读取第三方聊天历史。
- 不建完整知识点/心理状态图谱、通用学习风格画像或永久 mastery 百分比。
- 不把学习阶段复制成与 Goal、Activity、Attempt、Review Session 并列的影子状态实体。
- 不把活动完成、对话轮数、满意度、自评理解、点赞或停留时长当学习效果。
- 不更改 R1-005 / R1-014 未决语义；相关路径见待决项报告。
