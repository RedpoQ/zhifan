# Adaptive 教学回合入口与 Legacy 回退（#1027）

> 状态：`ACTIVE`（#1027 交付的入口与轨迹合同）。
> 执行状态：可选 Adaptive 教学回合已静态接通 `start_conversation_run`，**生产默认仍是 Legacy**；
> 离线测试覆盖 Legacy / Adaptive 两条入口、事实信封、权限等价、回退与轨迹；真实模型教学行为 L3
> 与真人学习效果 L4 按 [学习效果评测协议](../LEARNING_EVALUATION_PROTOCOL.md) 仍为 `NOT RUN`。

本文件是 Adaptive 教学回合入口的唯一合同。事实分层、来源/时间窗/未知状态与权限不扩大边界仍归
[ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT](ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT.md)（#1024）；
模型显式可视化计划与静态 SVG 合同仍归 [EXPLAINER_SVG_VISUALIZATION](../EXPLAINER_SVG_VISUALIZATION.md)（#1026）；
模块所有权见 [ARCHITECTURE_CONTRACT](../ARCHITECTURE_CONTRACT.md) §2.4。

## 1. 入口与切换

- **默认 Legacy**：`start_conversation_run` 未显式选择、环境变量缺失或值无效时走 `legacy`。
  Legacy 的 run context（`teaching.mode` / `requestedMode` / `route`）、确定性
  `teaching_decision` 块与 `prompt.render_prompt` / `build_prompt` 输出保持不变。
- **可选 Adaptive**：调用 `start_conversation_run(..., teaching_harness="adaptive")`，或设置
  `ZHIFAN_TEACHING_HARNESS=adaptive`；`teaching_harness="legacy"` 或
  `ZHIFAN_TEACHING_HARNESS=legacy` 立即回退 Legacy。选择逻辑只在
  `app.services.agent.adaptive_teaching.resolve_teaching_harness` 一处。
- 配置入口只落在 `backend/app/services/agent`，不新增数据库 schema、API 请求字段或前端/桌面开关。

## 2. Adaptive 模型输入

`build_adaptive_turn` 只接线以下既有所有者输出，模型自主选择本轮方式：

| 输入 | 所有者 | Adaptive 处理 |
| --- | --- | --- |
| 当前请求 | `conversation_service` run 输入 | `request_fact` 信封；`【本次问题】` 只出现一次且在最后 |
| 学习事实 | `learning_context.resolve_learning_context` 与 `adaptive_harness_contract` 信封 | 复用 `learning_context_facts`；事实来源/时间窗/未知状态作为【数据】段投影，不重算判定 |
| 历史 | `conversation_service.history_for_prompt` | 保留既有有界、角色与截断标记；`history_facts` 信封标明省略/截断 |
| 能力与技能目录 | `teaching.CAPABILITY` 词表 + `skills.routing.route_skill(agent_selects=True)` | 能力词表列出回答/解释/提示/追问/练习/图解/暂停；候选集是全部内置技能，`selected=None`，DSH 运行按既有 `published_run_skill_ids` 发布目录 |
| 对话可视化载体 | `app.services.agent.tools.artifacts` 的 `artifact.create` 与既有 Activity 载体 | Markdown 对话 prompt 不携带 JSON explainer 的 `explainer_visualization_plan.VISUALIZATION_PROMPT`/SVG 合同；需要图解时调用既有 `artifact.create` 创建 OpenUI 工件，不新建聊天消息协议（#1136） |
| 教练点评已保存作答 | `coach_review` 的 `coachReview.submissionText` + `prompt.SECTION_SUBMISSION` | 与 Legacy 一样作为点评依据进入 prompt，不因切换模式丢弃 |
| 工具权限 | `tools_for_turn` + `create_tool_policy_snapshot` | 与同 run Legacy 使用同一 `selected_tools`、runtime scope 与授权材料/线程；Adaptive 不新增工具、不扩大读取范围、不绕过 grant |

Adaptive **不**调用 `effective_teaching_mode` 或 `teaching_decision` 用自然语言关键词/正则改写教学模式；
用户选择的 `teachingMode` 只作为弱默认倾向写入 prompt 与轨迹。当前用户明确改口由模型按当前原话调整；
普通问答直接回答，不强制转为整课教学。权限侧原有的只读工具守卫仍由 `tools_for_turn` /
`ToolPolicySnapshot` 决定，不依赖模型文本。

Turn Guidance 只读复用既有受阻诊断所有者 `teaching_decision.decide_from_learning_context(...)` 的
`performance.blockage`（`reviewed` / `cause`）作为辅助策略输入，不改写教学模式或技能路由：
仅当存在已复核且有明确原因的受阻时，本轮才向辅助策略声明结构化视觉媒介可渲染（`STATIC_SVG` /
`STEPS` / `INTERACTIVE_DEMO` + `TEXT`），否则保持既有 `TEXT` 声明。`teaching_turn_guidance` 本身仍是
纯函数适配层，不解析学习者语言、不读写存储。

JSON 讲解的显式可视化合同（`explainer_visualization_plan.VISUALIZATION_PROMPT`）只进入 JSON
explainer 入口，不进入 Markdown 教学对话 prompt（#1136）；对话可视化只经既有 artifact/Activity
载体，不新建聊天消息协议。

## 3. 可审计运行轨迹

Adaptive 的 run context 写入 `adaptiveTrace`（持久化在既有 `agent_runs.context` JSON，无新表/迁移；
经既有 run 记录只读回查，不新增 API 字段）；`teaching.harness = "adaptive"` 作为 Legacy/Adaptive
标识，Legacy 不写该字段：

- `schema = adaptive-teaching-trace/v1`、`harness`、`legacyFallback`；
- 模式信息：`requestedMode`、`modeDefault = weak_default`、`modeSelection = model_autonomous`、`capabilities`、`route`；
- 输入来源与事实摘要：`inputSources`、`factSummary`（层/状态/域/来源/未知缺失列表）、`facts`（#1024 信封）；
- 策略与权限摘要：`policySource`、`toolPolicy`（owner、source、允许/拒绝工具与原因、读取范围、写入工具 grant/dispatch 摘要）；
- 模型输入证据：`digests` 记录 system prompt、Adaptive prompt core（含技能规程目录与教练点评提交块）、历史、学习上下文、事实、教学路由、工具策略、技能规程目录与提交块摘要，以及整体 `modelInputSha256`；`publishedSkills` 记录本轮实际目录 id；
- 不包含凭据、provider endpoint、密钥或正式学习证据；真实模型输入与结果仍为 `NOT RUN`。

## 3.1 Teaching Activity 生命周期（#1135）

每个 Adaptive teaching run 都有一条可追踪的 teaching Activity，生命周期所有者是
`app/services/teaching_activity_service.py`（活动行本身的校验、关联与关闭仍走
`app/services/activity_service.py`；不新增表、迁移、Activity status 枚举或教学策略）：

- **确定性身份**：`teaching_activity_id(run_id)` = `activity-teaching-<run_id>`，同一个 run 重试时
  `ensure_teaching_activity` 复用同一行，不产生重复活动；
- **同一事务关联**：`activity_kind = teaching`、`status = active` 与合法的资源/目标关联（当前 run 的
  学习上下文材料：document / reading + contentRevisionId；目标：`learning.goal`）在同一个
  `BEGIN IMMEDIATE` 事务内提交，非法引用整体回滚；
- **入口**：`start_conversation_run` 先分配 run id 并调用 `TeachingActivityLedger.ensure`，再把真实写入状态交给
  `build_adaptive_turn` 冻结 trace，最后创建 run 并交给 runtime；`create_run` 拒绝时对已写入 Activity 做
  `abandoned` 清理。`build_services` 默认按 `db_path` 接线（`main.py` 不再单独开关）；写入失败只记日志，
  不阻塞学习者的本轮 run，trace 的 `activity.status` 记为 `planned` 而非 `active`；
- **状态收束**：`RunService._finish` 结算成功后，`failed` / `cancelled` / `interrupted` 把该 run 的
  Activity 走既有 `abandoned` 状态；正常生成完成的 run 保持 `active` 等待学习者提交 Observation，
  Activity 完成不被解释为 Objective 掌握，也不写 Evidence。

## 3.2 Turn Guidance 与 Activity 决策轨迹（#1145）

`adaptiveTrace` 只记录本轮计划与已读学习者事实，不新增表、迁移、消息协议或教学策略引擎：

- **计划（plan）**：`teachingTurnGuidance` 明确标记 `kind = plan`、`recorded = false`、
  `writtenAsObservation = false`；`assistanceDecision` 复述同一份 `TeachingTurnGuidance`
  决策（helpLevel/mediaForm/learnerOutputKind/requireOutputBeforeReveal/withholdAnswer/
  reasonCodes 与 `GUIDANCE_POLICY_OWNER`），同样标为计划；`expectedObservation` 是下一轮期待
  学习者产生的观察计划，只描述 `requireOutputBeforeReveal`/`learnerOutputKind`/媒体与视觉能力，
  不写入 `learning_observations`，也不成为 Evidence；`activity` 记录本轮确定性 teaching Activity
  身份（`activity-teaching-<runId>`，所有者 `teaching_activity_service`，写入成功时 `active` 等待学习者
  提交 Observation，写入失败时 trace 记为 `planned`），不表示 Objective 掌握；`visualRoute` 保持 `visual_capability_routing` 路由结果；
- **学习者实际表现（observed）**：`recentObservations` 记录 `learning_context.to_wire()` 的
  `recentObservations` 来源、状态、`count`、`sentCount`、`omitted` 与实际发送条目的
  `observationIds`；`basisObservationIds`/`basisAttemptIds` 记录本轮 `TeachingTurnGuidance` 实际
  采用的观察或 Attempt 身份；默认以尝试投影优先、`recentObservations` 只是只读回退，Adaptive 入口
  允许严格晚于最近 Attempt 的已判定 Observation 取代尝试投影作为本轮依据（此时 `basisSource =
  recentObservations`、`basisAttemptIds = []`）；`priorActivityId` 指向最新一条近期观察所属的先前
  Activity；
- **区分计划与表现**：`plan`/`observed` 两个分区声明各自字段与 `kind`，`basisSource` 标明依据来自
  Attempt 投影、Observation 回退或 none；Turn Guidance 与 expectedObservation 绝不写入
  `learning_observations` 或 Evidence。

## 3.3 递归调用栈双回合验收（#1147）

`backend/tests/test_recursive_call_stack_two_turn.py` 在同一个 `tmp_path` 数据库上驱动两轮公开入口
`start_conversation_run(..., teaching_harness="adaptive")` 与既有 HTTP Activity/Observation 接口：

- **第一轮**：学习上下文读到既有 Attempt Evidence（近期两次错误作答）与明确的受阻表述，既有受阻诊断
  给出 `reviewed = true, cause = understanding`；Turn Guidance 选择 `key_knowledge` +
  `static_svg`，要求学习者在揭示前产出 `prediction`，并在同一事务创建 teaching Activity
  `activity-teaching-<run1>`（active，关联 document/reading 与 goal）；
- **学习者提交**：通过 `POST /api/activities/{activityId}/observations` 在第一条 teaching Activity 上
  写入 actual Observation（resource = 该阅读单元，`details.result = correct`、`judged = true`），
  再将 Activity 标记 `completed`；完成只改变 Activity 状态，`goal_progress_service` 的
  `evidenceConclusion` 仍为 `not_established`，不写 Evidence/Weakness/复习数据；
- **第二轮**：`recentObservations` 现在包含该 Observation（`activity_repository` 的文档作用域读取把
  reading/lesson 资源按所属 `learning_units.document_id` 纳入同一文档，仍受 unit/revision 约束），
  Turn Guidance 依据该 Observation 从 `key_knowledge/static_svg/prediction` 变为
  `wait/none`（`fade_after_correct_unaided_or_no_hint`），创建新的 teaching Activity
  `activity-teaching-<run2>`；
- **身份与轨迹**：两轮 Activity 身份不同且互不覆盖（A `completed`、B `active`，Observation 只在 A
  上）；第二轮 `adaptiveTrace` 以 `priorActivityId = A`、`basisSource = recentObservations`、
  `basisObservationIds`、`observationIds`、`recentObservations` 与 `assistanceDecision.reasonCodes`
  说明活动与计划为何改变，`plan`/`observed` 继续分区且不写 `learning_observations` 或 Evidence。

## 4. 非范围

- 不修改正式学习记录、复习调度、工具授权规则、数据库 schema、前端/桌面、GitHub Issue 或其他 worktree；
- 不实现 #1028 评测集或 #1029 评分器；不调用真实 Provider、不写正式数据库；
- 合成离线测试不证明真实模型教学行为或真人学习效果，L3/L4 仍为 `NOT RUN`。

## 5. 验证

```bash
bash scripts/verify.sh changed --base 9197dbeef030183f7c36938e75e19c2db24d5165 --dry-run
bash scripts/verify.sh changed --base 9197dbeef030183f7c36938e75e19c2db24d5165
bash scripts/backend-python.sh -m pytest tests/test_recursive_call_stack_two_turn.py tests/test_adaptive_teaching_entry.py tests/test_teaching_turn_guidance.py tests/test_activity_observation.py tests/test_agent_learning_context.py
```
