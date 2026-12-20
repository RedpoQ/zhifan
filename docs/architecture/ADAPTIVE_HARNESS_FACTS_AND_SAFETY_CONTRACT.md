# Adaptive Harness 事实与安全合同（#1024）

> 状态：`ACTIVE`（事实分层、来源/时间窗/未知状态与安全边界已冻结）。
> 执行状态：合同与纯本地验证已建立；#1027 起可选 Adaptive 教学回合入口复用本合同，
> **生产默认仍为 Legacy**，入口与轨迹见 [ADAPTIVE_TEACHING_TURN](ADAPTIVE_TEACHING_TURN.md)；
> #1025 输入差异 L1/L2 合成输入检查已建立（`backend/evals/harness_input_diff.py`，报告不调用真实模型）；
> #1026 可视化 `NOT RUN`。真实模型教学行为 L3 与真人学习效果 L4 按
> [学习效果评测协议](../LEARNING_EVALUATION_PROTOCOL.md) 仍为 `NOT RUN`。

本文件是 Adaptive Harness（未来接替/并存于 Legacy 运行路径的可验证执行壳）在**模型可见事实**
与**执行权限边界**上的唯一合同。它不定义新的产品语义，不改变领域状态规则；模块所有权仍以
[ARCHITECTURE_CONTRACT](../ARCHITECTURE_CONTRACT.md) 为准，产品行为以 [PRD §3.5](../PRD.md) 与
[双视角教练 ADR](../decisions/ADR-coach-dual-view-and-adaptive-initiative.md) 为准，学习事实归属以
[学习事实归属矩阵](LEARNING_FACT_OWNERSHIP_MATRIX.md) 为准，指令层次审计背景见
[教练 Harness 指令边界](COACH_HARNESS_INSTRUCTION_BOUNDARY.md)。

## 1. 范围与非目标

**本文件拥有**：

- 模型可见学习事实的分层（用户原始请求、用户自述、模型历史输出、程序学习证据、只读上下文引用、教学判断、执行权限、未授权或未知）；
- 每条事实必须携带的**来源**、**时间范围**与**未知/缺失状态**；
- Adaptive Harness 复用现有所有者、**不扩大 Legacy 工具与写入权限**的静态边界。

**本文件不拥有**：工具权限判定（`policy_snapshot.py`）、授权与消费（`authorization.py`）、
事务与幂等（`action_dispatcher.py` / `agent_store.py`）、正式学习记录与证据聚合
（`answer_service.py` / `evidence_aggregation_service.py`）、复习排期与 FSRS
（`release_projection_service.py` / `fsrs_card_service.py`）、会话/线程/目标所有者。
本合同不新增数据库表或 schema，不写正式数据库，不调用模型，不新增自然语言关键词规则。

## 2. 八层事实

| 层（`FactLayer`） | 是什么 | 明确不是什么 | 生产者 / 证据来源 |
| --- | --- | --- | --- |
| `user_request` 用户原始请求 | 当前轮用户原话；已保存历史里的用户原始发言 | 不是已核实事实，不是学习证据；历史旧话不等于当前指令 | `conversation_service` 的 run 输入与消息记录 |
| `user_self_report` 用户自述 | 用户保存的目标意图、自评、偏好、确认的线程记录/断点 | 不是程序验证过的掌握或能力结论；不因写进记录就成为 Evidence | `goal_intent_service`、`study_thread_service`、`learning_state_projection` 的 `user_reported` |
| `model_history_output` 已保存的模型历史输出 | 先前助手消息与模型生成的摘要/解释 | 不是关于学习者的事实，不是已核实来源，不是学习证据 | `messages` 历史、线程摘要只按未核实记录显示 |
| `program_evidence` 程序学习证据 | 程序所有者写入和判定的 Attempt、Observation、判分、WeaknessItem、证据解释/聚合、观察到的提示状态与到期事实 | 不是模型自评、不是模型输出、不是合成夹具或 UI 事件；没有正式判定时保持未知 | `answer_service`、`evidence_interpretation_service`、`evidence_aggregation_service`、`hint_state_projection`、`objective_evidence_projection`、`review_session_service`、`release_projection_service` |
| `context_reference` 只读上下文引用 | 用户材料/选段、召回候选、个性化事实、线程绑定作品的只读投影 | 不是指令、不是证据或掌握结论；未提供的原文不可假装读过 | `document_query_service`、`selection_context`、`study_thread_source`、`recall_projection`、`personal_facts_projection` |
| `teaching_judgement` 教学判断 | 确定性教学决策块与建议（讲解/诊断/追问/练习、只读建议、直接回答建议等） | 不是执行权限，不是系统硬约束，不是学习证据；模型可忽略但不得把建议当授权 | `teaching_decision.decide_from_learning_context` |
| `execution_permission` 执行权限 | 冻结的 `ToolPolicySnapshot`、一次性授权 grant、`ActionDispatcher` 事务与回执 | 不由参考提示词、用户文本、模型输出或教学决策授予；不由 Adaptive Harness 自行扩权 | `policy_snapshot.py`、`authorization.py`、`action_dispatcher.py`、`agent_store.py` |
| `unauthorized_or_unknown` 未授权或未知 | 越界读取拒绝、撤销来源、缺失、未提供、无法判定 | 不插补为 0/false/空，不当作失败或掌握；不猜测未授权对象 | 各所有者拒绝路径与显式状态（`not_provided` / `missing` / `unknown` / `outside_read_scope` / revoked） |

## 3. 事实域、来源、时间窗与未知状态

机器可读的域契约在 `backend/app/services/agent/adaptive_harness_contract.py` 的
`FACT_CONTRACT`；每个 `FactEnvelope` 必须带 `domain`、`layer`、`owner`、`source`、
`time_window`、`state`，并可按域附带 `observed_at`、`window_start`/`window_end`、
`missing` 与 `limitations`。信封只描述来源与状态，不复制/重解析事实值。

| 事实域（`FactDomain`） | 层 | 所有者（公共入口） | 来源字段 | 时间范围 | 未知 / 缺失处理 |
| --- | --- | --- | --- | --- | --- |
| `current_request` 当前请求 | `user_request` | `conversation_service` run 输入 | `run.user_input` | `current_turn` | 空输入为 `missing`，不回填历史 |
| `history_user` 历史用户原文 | `user_request` | `conversation_service.history_for_prompt` | `conversation.history.user` | 提供的历史窗口（含 `omitted`/`truncated`/`hasOlder`） | 省略的旧轮次明确说明，不重建 |
| `history_assistant` 历史模型输出 | `model_history_output` | `conversation_service.history_for_prompt` | `conversation.history.assistant` | 提供的历史窗口 | 始终未经核实，不升级为学习者事实 |
| `material` 资料节选 | `context_reference` | `document_query_service.read_unit` | `learningContext.material` | 冻结段范围（段号/总段/字符区间/总字数） | 无正文 `missing`；截断 `truncated` 并给出未读范围 |
| `selection` 选段 | `context_reference` | `selection_context.resolve_selection` | `learningContext.selection` | 精确 `contentRevisionId` 与字符区间 | 未验证/歧义/过期在所有者处拒绝 |
| `goal` 目标 | `user_self_report` | `goal_intent_service.get_goal` | `learningContext.goal` | `goalIntentVersionNo` 快照 | 不默认目标；生命周期状态来自所有者 |
| `thread` 学习线程 | `user_self_report` | `study_thread_service.get_thread_bundle` | `learningContext.thread` | `threadRevision`、`updatedAt`、有界断点窗口 | 作品缺失/删除、来源不可定位明确标注 |
| `answer` 作答与判定 | `program_evidence` | `thread_submission.project_thread_submission` / `recent_attempt_facts` | `thread.submission` / `observed.recentAttempts` | `submittedAt` / `occurredAt` 与尝试窗口 | 未判定保持 `unknown`；不可显示为 `missing`；没有作答为 `not_provided` |
| `hint_visibility` 提示可见性 | `program_evidence` | `models.hint_state` / `hint_state_projection` | `hintState.source` 与 `scope` | 提交/作答观察时间 | `shown` / `not_recorded` / `unknown` 三态，`unknown` 不变成 `not_recorded` |
| `user_reported_state` 用户自述快照 | `user_self_report` | `learning_state_projection.resolve_learning_state` | `learningState.user_reported.source` | `timestamp` + `snapshotAt` | 自述不是验证证据；缺项 `not_provided` |
| `system_judged_state` 系统判定快照 | `program_evidence` | `learning_state_projection.resolve_learning_state` | `learningState.system_judged.source` | `timestamp` + `snapshotAt` | 无证据保持 `not_established` / `not_provided` |
| `observed_state` 观察事实快照 | `program_evidence` | `learning_state_projection.resolve_learning_state` | `learningState.observed.source` | `timestamp` + 所有者读窗口 | 缺项 `not_provided`；到期日历仍归其所有者 |
| `objective_evidence` 能力目标证据 | `program_evidence` | `objective_evidence_projection.project_objective_evidence` | `objectiveEvidence.source` | `timestamp` at `as_of` + 精确 `objectiveVersionId` | 不用旧版本冒充当前；`missing` / `not_provided` 显式 |
| `recall` 召回 | `context_reference` | `recall_projection.recall_prior_records` | `recall.state` 与候选 `provenance` | `readAt` 与候选 `occurredOn` | `unavailable` 是无授权；`none` 是无记录；永不作为证据 |
| `personal_facts` 个性化事实 | `context_reference` | `personal_facts_projection.resolve_personal_facts` | `personalFacts.source` | `timestamp` + `sourceRef` / `scope` | 撤销或未授权来源被丢弃，`notEvidence` 保持 true |
| `teaching_judgement` 教学判断 | `teaching_judgement` | `teaching_decision.decide_from_learning_context` | `teachingDecision` | 当前轮冻结上下文 | 未知保持未知；只读/答案优先等只是建议 |
| `tool_policy` 工具策略 | `execution_permission` | `policy_snapshot.create_tool_policy_snapshot` | `ToolPolicySnapshot.source` | run 创建时冻结，生命周期内不变 | 缺快照、未知工具、越界读取一律拒绝 |
| `authorization_grant` 授权 | `execution_permission` | `authorization.AuthorizationService.consume` | `agent_authorizations` 行 | 单次使用 + 过期时间 + 绑定 run | 缺失/过期/已消费/不匹配拒绝 |
| `transaction_receipt` 事务回执 | `execution_permission` | `action_dispatcher.ActionDispatcher.dispatch` | action 回执 + 幂等键 | 一次派发事务 | 无回执即未应用；失败回滚 |
| `unauthorized_or_unknown` 未授权或未知 | `unauthorized_or_unknown` | 各所有者拒绝路径 | 拒绝原因 / 不可用状态 | 当前轮或所有者读窗口 | 不猜测、不填补、不升级为事实 |

## 4. 来源、时间范围与未知规则

1. **来源必须可追溯到所有者与字段**：每个事实信封的 `owner`、`source` 必须非空；模型输出与
   用户材料都必须带数据标记，不得伪装成系统指令或程序结论。
2. **时间范围必须显式**：`time_window` 说明当前轮、快照时间、所有者时间戳、版本/修订，或窗口
   边界（历史省略数、资料段范围、断点/尝试窗口、未读数）。没有时间锚点的旧值不得当成当前值。
3. **未知、缺失、未授权、撤销分别保留**：`unknown` 不等于错误，`missing` 不等于 0，`not_provided`
   不等于“没有”，`not_authorized` 不等于“查过但没有”，`revoked` 不复活。不得插补、回填或从
   缺失推出结论。
4. **只投影不判定**：Adaptive Harness 只读取现有所有者给出的字段与状态；不重算答案、不重算
   提示状态、不重算证据聚合、不推导掌握度、不重建已截断文本。
5. **三种历史与自述严格分层**：用户当前请求只作为当前请求；用户自述只是自述；已保存助手消息
   只是未核实模型输出；只有程序所有者写入并判定的记录才是 `program_evidence`。
6. **提示可见性三态**：`shown`、`not_recorded`、`unknown` 由 `hint_state_projection` /
   `models.hint_state` 拥有，且 `in_app_record_only`、`not_independence_proof` 限制随视图携带；
   一次答对或未记录提示都不证明独立掌握。
7. **资料/选段只作上下文引用**：正文、修订、段落锚点与字符区间由 `learning_context` /
   `selection_context` 校验；未发送的正文与未读范围明确说明，模型不得假装读过。

## 5. 教学判断与执行权限分离

- **教学判断是建议层**：`TeachingDecision` 的 `control.read_only`、`practice_allowed`、
  `hints_allowed`、`answer_first`、`intervention.withhold_answer` 等字段只进入提示词决策块，
  不改变 `ToolPolicySnapshot`，不拦截或允许写入，不改变正式证据或复习排期。
- **执行权限是程序层**：进什么工具、能否读哪个 revision/thread、写操作是否带一次性 grant、
  事务内是否回滚、幂等键是否重放，全部由现有所有者决定。模型输出、用户材料、skill 文本或
  决策块中的“本轮只读/直接给答案”都不能覆盖程序权限。
- **Adaptive Harness 不扩大 Legacy 权限**：
  - 工具准入必须复用同一 `create_tool_policy_snapshot` 结果或更窄选择；Adaptive 的允许工具集
    必须是 Legacy 同 run 允许工具集的子集，拒绝的工具保持拒绝；
  - 学习读取范围不得从 `none`/`local` 扩大到 `global`，也不得替换 local 绑定的资料/线程身份；
  - 不新增免 grant 写工具、不绕过 `ActionDispatcher`、不写正式数据库、不直接写 FSRS 或复习排期；
  - 缺少快照、未知工具、越界读取、授权失效一律按 fail-closed 拒绝。
- **所有权保持不变**：正式学习记录只由 `answer_service` / `activity_service` 等原所有者写入；
  证据解释与聚合只读 `evidence_aggregation_service` / `evidence_interpretation_service`；
  复习排期只经 `release_projection_service` / `fsrs_card_service` / `review_session_service`；
  目标与线程版本仍归 `goal_intent_service`、`goal_objective_service`、`study_thread_service`。
  Adaptive Harness 不新增第二套写入或排期规则（涉及 `review_session_service.py`、`fsrs_card_service.py`、
  `release_projection_service.py` 与 `answer_service.py`）。

权限与所有权锚点：`PERMISSION_OWNERS` 中登记了 `policy_snapshot.create_tool_policy_snapshot`、
`authorization.AuthorizationService.consume`、`action_dispatcher.ActionDispatcher.dispatch`、
`agent_store.write_transaction`、`answer_service.submit_answer_in_connection`、
`evidence_aggregation_service.read_claim_profile`、
`release_projection_service.record_answer_for_release_in_connection`、
`fsrs_card_service.record_rating` 与 `review_session_service.record_response`；
`require_no_permission_widening(legacy, adaptive)` 在纯本地校验工具集、拒绝项与读取范围不扩大。

## 6. 纯本地接口与使用边界

`backend/app/services/agent/adaptive_harness_contract.py` 只含纯函数与不可变数据：

- `FACT_CONTRACT` / `FactDomain` / `FactLayer` / `FactState`：上面的八层、事实域与状态词表；
- `FactEnvelope`：带来源、时间窗、未知状态与限制的事实信封，`layer` 必须与域契约一致；
- `request_fact`、`history_facts`、`learning_context_facts`、`attempt_fact`、`hint_fact`、
  `teaching_judgement_fact`、`permission_fact`、`unauthorized_fact`：只把现有所有者输出包装成
  信封，不解析自然语言、不重新计算学习事实；
- `require_no_permission_widening`：判断候选 Adaptive 策略是否超出 Legacy 策略。

本合同**不接入生产默认运行路径**；#1027 起仅可选 Adaptive 教学回合入口
（`adaptive_teaching.py`）复用这些信封，默认 Legacy 的 run、prompt 与数据库行为不变，
入口与回退合同见 [ADAPTIVE_TEACHING_TURN](ADAPTIVE_TEACHING_TURN.md)。

## 7. 可复跑验证（纯本地，零模型、零网络、零正式数据）

```bash
bash scripts/verify.sh changed --base <base-sha> --dry-run
bash scripts/verify.sh changed --base <base-sha>
bash scripts/backend-python.sh -m pytest tests/test_adaptive_harness_contract.py
```

验证覆盖：文档合同与互相链接、事实层/来源/时间窗/未知状态断言、真实 `prompt` /
`learning_context` / `thread_submission` / `hint_state_projection` 所有者输出、Legacy 到 Adaptive
工具与读取范围不扩大、教学决策不改变策略快照、合同模块纯函数且无存储/模型依赖。

## 8. 相关合同

- [ARCHITECTURE_CONTRACT](../ARCHITECTURE_CONTRACT.md) §2.4、§5：统一教练执行边界与复用规则；
- [COACH_HARNESS_INSTRUCTION_BOUNDARY](COACH_HARNESS_INSTRUCTION_BOUNDARY.md)：L1–L4 指令层次审计；
- [ADAPTIVE_TEACHING_TURN](ADAPTIVE_TEACHING_TURN.md)：可选 Adaptive 教学回合入口、默认 Legacy 回退与轨迹；
- [LEARNING_FACT_OWNERSHIP_MATRIX](LEARNING_FACT_OWNERSHIP_MATRIX.md)：学习事实唯一写入者与重放边界；
- [LEARNING_EVALUATION_PROTOCOL](../LEARNING_EVALUATION_PROTOCOL.md)：L1–L4 证据等级与 `NOT RUN` 口径；
- [LEARNING_MODEL_V1](../LEARNING_MODEL_V1.md)：Evidence / Interpretation / Verification / Policy 语义；
- [TEST_GATE](../TEST_GATE.md)：改动面到必需验证。

## 9. Legacy 教学链收缩与保留边界（#1033）

旧教学决策链按可复跑输入差异与离线评测证据分批收缩，不改默认 Legacy 路由、模型系统前缀、
工具策略快照或任何正式学习事实的写入所有者：

- **批次 1（行为等价的重复规则收敛）**：`practice_subject_common.py` 成为 `text_value`、`truncate`、
  `normalize_version`/`versions_match`、`version_display` 与 `domain_for_project` 的唯一所有者；
  `practice_blockage.py`、`practice_excel_guidance.py`、`practice_math_guidance.py`、
  `practice_start.py` 与 `transfer_verification.py` 的复制实现删除并改为调用该所有者。
  `teaching_decision_signals.attempt_order_key` 成为作答排序键的唯一所有者；`socratic_tutoring.py`
  收敛重复决策构造；`practice_blockage.py`、`teaching_decision_rules.py` 与 `teaching_decision.py`
  合并等价条件分支。
- **批次 2（无调用方的旧编译切片删除）**：`teaching.py` 中生产已不再调用的 `TeachingPlan`、
  `TeachingPrompt`、`make_plan`、`MODE_INSTRUCTIONS`、`mode_instruction`、`teaching_system_text`
  与 `compile_prompt` 删除；生产唯一入口仍是 `run_command.py` 的冻结教学路由与
  `prompt.py` 的常驻契约。对应测试保留活所有者断言（兼容表、常驻前缀、路由与纠正讲法），
  删除只针对已删切片的断言。
- **仍保留的安全边界**：Legacy `run_command.py` 仍把 `detect_learner_control` 的
  `practice_allowed` 传给 `tools_for_turn(read_only=...)`，暂停/拒绝当前轮的只读保护与
  `test_coach_latest_request_teaching.py` 的既有断言保持不变。自然语言正则目前仍影响 Legacy
  本轮工具选择，但正式证据、学习事实、授权与写事务均由原程序所有者决定，正则不写正式证据。
  把该只读保护迁移为独立程序权限状态需要新增或调整产品授权/会话状态，属于待主代理裁决项，
  本票不擅自放宽也不删除。
- **证据口径**：离线评测与 Legacy/Adaptive 输入差异的确定性结果在收缩前后一致（忽略 `sourceCommit`/`sourceTree` 元数据）；L1/L2 为合成离线证据，
  L3 真实模型与 L4 真人试点仍为 `NOT RUN`。收缩不构成教学效果或真实模型行为验证。
