# ARCHITECTURE CONTRACT

> 状态：ACTIVE（Engineering Harness V1）。2026-11-22 复核模块地图、依赖锚点与债务计数；静态基线 `main@cb714061`。
> 行号会漂移：本案中债务与例外条目的身份是「模块 + 计数 + 核对命令」，不是绝对行号。
> 本文件是**模块所有权、依赖方向、复用规则、状态/事务规则、Desktop IPC 边界**的唯一规范来源。
> 新增代码与评审都对照本文件。

## 1. 这份合同是什么 / 不是什么

**是什么**：一份「谁拥有什么、谁可以改、改动放在哪」的判定表；规则逐条指向当前 HEAD 上的真实路径。
它描述现状约束 + 对新增代码的约束，不描述尚未存在的抽象。§4 把「与目标不符的现状」分成**已登记例外**、
**未清偿债务**、**已复核项**三类，处理方式不同，不能混为一谈。

**不是什么**——下列主题各有唯一来源，本文件不复制：

| 主题 | 唯一来源 |
| --- | --- |
| 静态门禁规则 G1/G2/G3/G6/G8/G9/G10、基线格式、key 粒度、检测边界 | [`ARCHITECTURE_GATE.md`](ARCHITECTURE_GATE.md) |
| 改动面 → 必需验证 | [`TEST_GATE.md`](TEST_GATE.md) |
| 分支、PR、合并、破坏性操作 | [`GIT_WORKFLOW.md`](GIT_WORKFLOW.md) |
| 当前任务与历史 R1 适用性 | [`ACTIVE_DEVELOPMENT_ROADMAP.md`](ACTIVE_DEVELOPMENT_ROADMAP.md)；R1_EXECUTION_CHARTER/BACKLOG 保留历史证据 |
| 学习语义、产品范围、已定决策 | `LEARNING_MODEL_V1.md`、`CURRENT_PRODUCT_SCOPE.md`、`DECISIONS.md` |

**不定义产品语义**。`R1-005` 的 `validated` 长期展示方式仍待产品决定；`R1-014` 已有产品决定，但实现与验收未完成。
实现与验收状态只在 [`CURRENT_PRODUCT_SCOPE.md`](CURRENT_PRODUCT_SCOPE.md) 维护；本合同定义工程职责与约束，不把已裁决的工程原则或候选机制当作已交付能力。

## 2. 模块所有权表

「谁可以改」= 该模块的状态与规则只能由列出的所有者写入；其它模块必须经由「公共接口」列的入口。

### 2.0 模块类型（判据，不按文件长度）

| 类型 | 判据 | 例子 |
| --- | --- | --- |
| Domain Owner | 拥有持久状态，或拥有该状态的唯一转换规则；其它模块必须经它的入口写入 | `answer_service`、`review_task_service`、`review_session_service`、`note_service`、`study_thread_service`、`artifact_service`、`fsrs_card_service` |
| Orchestrator（跨领域协调） | 不新增事实源，只在一个事务内组合多个 owner 的 `*_in_tx` 入口，并拥有该工作单元的提交点 | `study_thread_service` 的挑战提交路径、`review_validation_service`、`recall_service` |
| Pure Service（无自有状态） | 只做计算/派生，不落库 | `deterministic_policy_service`、`evidence_interpretation_service`、`evidence_aggregation_service`、`fsrs_inference`、`model_access`、`local_retrieval`、`projection_identity` |
| Adapter | 适配外部系统或协议，不含业务规则 | `llm_client`、`agent/dsh_runtime`、`agent/mcp_stdio`、`agent/runtime_adapter`、`secret_store`、`ipc_worker` |
| Repository（Storage） | 只拥有 SQL 与行级写入规则 | `app/storage/*_repository.py`、`repositories.py`、`history.py` |

同一模块可以同时是 Owner 与 Orchestrator（`study_thread_service` 即如此）——**这不构成缺陷**。
判断标准是 §4.6.1 的三条（唯一不变量 / 修改权限 / 跨模块调用边界），不是文件长度或函数个数。

### 2.1 后端

| 模块 | 职责 | 拥有的数据/状态 | 公共接口 | 路径 |
| --- | --- | --- | --- | --- |
| API 边界 | HTTP 契约、请求/响应模型、错误码 → 状态码、端点选连接 | 不拥有业务状态；拥有 API 形状（多写入口复核见 §4.6.1） | `api_router` | `app/api/`（19 个域模块 + `router.py`；`routes/mock.py` 已删除，目录无跟踪文件） |
| 文档摄取与解析 | 上传解析、chunk、sidecar 发布、重处理 | `documents`/`pages`/`chunks` 的写入**经由** storage 原语；sidecar 文件布局。**`documents` 多写入口**（复核见 §4.6.1） | `process_document`、`reprocess_document`、`ingest_parsed_document`、`replace_document_content` | `app/services/document_processor.py`、`document_ingestion.py`、`document_parsers.py`、`text_chunker.py`、`pdf_parser.py` |
| 题目与作答 | 生成/保存题目、作答写 Attempt、产生 Weakness | 「失败作答产生 WeaknessItem」与「作答前使用提示（hint dependency）产生 WeaknessItem」两条规则（都在作答这一写事务内，都不改写 Attempt 的表现结果）；「本 Question 有没有 unit 作用域」的判定与失败弱点的写入归 `weakness_write_service`；`answer_attempt_idempotency`（幂等键 → 已提交 Attempt 的重试索引，由 `submit_answer_in_connection` 在同一事务写入，不是事实源）；追加式作答复核 `answer_attempt_reviews`（`append_attempt_review` 以 `(attempt_id, idempotency_key)` 幂等追加，保存原判快照、复核结论与派生状态影响说明，不改写 Attempt/Question/FSRS/弱点/证据，读取投影 `attempt_review_projection_in_connection` 取最新复核并保留原判）；**`weakness_items` 多写入口**（复核见 §4.6.1） | `submit_answer`、`submit_answer_in_connection`、`append_attempt_review`、`attempt_review_projection_in_connection`、`save_questions*`、`generate_*`、`weakness_scope`、`write_failed_criterion_weakness` | `app/services/answer_service.py`、`answer_review_service.py`、`question_service.py`、`question_llm_service.py`、`instrument_objective_service.py`、`weakness_write_service.py` |
| Review 域 | 历史 ReviewTask 的只读兼容（2026-11-13 起弱点侧停止生长） | `review_tasks` 的状态语义；**弱点侧不再创建行**，`legacy_weakness` 只读（409 `LEGACY_WEAKNESS_READ_ONLY`），`legacy_recall` 仍可写；复核见 §4.6.1 | `sync_review_task_evidence_in_connection`（空操作）、`reconcile_decision`、`reconcile_*_review_tasks`（只读，`created=0`） | `app/services/review_task_service.py` |
| E2 验证 | 验证题交付与提交、验证历史 | `review_validation_attempts` 与任务验证列的转换；也更新 `weakness_items` 与 `review_tasks` | `get_review_validation_question`、`submit_review_validation` | `app/services/review_validation_service.py` |
| 无 Key 回忆 | 来源绑定回忆、自检与历史只读、回忆型任务 | `recall_submissions`、`attempt_self_assessments`；回忆型 `review_tasks`（`weakness_item_id IS NULL`） | `get_recall`、`submit_recall`、`save_self_check`、`start_review`、`list_history`、`get_attempt` | `app/services/recall_service.py` |
| 学习语义层 | 证据解释/聚合、确定性策略、决策轨迹、回路投影、Goal/Objective 版本 | 冻结快照的**读**语义；不写学习者状态 | `interpret_attempt`、`aggregate_evidence`、`evaluate_policy`、`read_learning_loop_projection`、`create_*_version`、`insert_objective_version`、`read_objective_version_in_tx` | `app/services/evidence_interpretation_service.py`、`evidence_aggregation_service.py`、`deterministic_policy_service.py`、`decision_trace_service.py`、`learning_loop_projection_service.py`、`goal_objective_service.py`、`retrieval_contract.py` |
| 辅助策略原型（实验，未接入产品） | 只读确定性映射「现有证据投影 → 媒介形态/支架档位」与辅助工件契约；不写状态、不调用模型、不接入产品默认路径 | 无（纯函数与闭集校验） | `evaluate_assistance_policy`、`validate_assisted_explainer_document` | `app/services/assistance_policy.py`、`assistance_artifact_contract.py` |
| 教学回合辅助指引 | 纯函数把已投影学习上下文组装为 `AssistanceBasis` 并真实调用既有辅助策略，输出帮助档位、媒介形态、学习者产出与 reveal 门禁；把 `MediaForm` 与 `LearnerOutputKind` 映射为 `VisualRequest` 并经既有 `route_visual` 协商能力，输出 capability、renderer 与 fallback；Adaptive 回合把它作为 `teachingTurnGuidance` 与 `visualRoute` 写入 run context 与轨迹；不解析学习者语言、不写库、不调用模型、不判断掌握状态 | 无（纯函数；guidance 随既有 run context 保存，不新增持久状态） | `assistance_basis_from_learning_context`、`build_teaching_turn_guidance`、`build_visual_request`、`TeachingTurnGuidance` | `app/services/agent/teaching_turn_guidance.py` |
| 可视化能力路由与讲解能力协商 | 只读能力注册表与内容协商选择：把显式表征需求、可用能力与约束匹配到既有渲染器或显式回退；讲解写路径薄适配把显式可视化计划与既有演示形态映射为请求，能力缺口或约束不满足映射为 `capability:<reason>` 并降级为步骤/文字；不按学科关键词路由、不写状态、不调用模型 | 无（纯函数与闭集注册表） | `route_visual`、`validate_registry`、`build_visual_request`、`negotiate_explainer_visual`、`apply_write_path_routing` | `app/services/visual_capability_routing.py`、`app/services/explainer_capability_routing.py` |
| 受控 Mermaid 图解契约（离线） | 纯函数校验 flowchart/sequenceDiagram 受控子集：限制源码长度、节点/边数、嵌套与标签长度，拒绝 directive/front matter/外链/点击链接/图片字体/CSS/危险配置/标记，输出规范化源码与文字替代；不写库、不调用模型、不接产品默认路径 | 无（纯函数与闭集校验） | `validate_mermaid_diagram`、`mermaid_text_alternative`、`MermaidDiagram` | `app/services/mermaid_diagram_contract.py` |
| 阅读与来源追溯 | 学习单元正文装配、来源可定位校验 | 无自有持久状态（只读） | `read_learning_unit`、`get_chunk_sources` | `app/services/document_reading.py`、`source_traceability.py` |
| 教学组织（TeachingGroup） | 教学分组的**锚点校验、声明覆盖与覆盖报告**：「哪些 chunk 区间属于这一章」「这份资料哪些区间还没被组织」。分组的文案（标题/摘要/要点/难点）与聚合规则仍归 `learning_unit_service`，本模块只调用它。落库经 `learning_unit_service.save_learning_units`，所以本模块**不拥有**持久化格式 | 无自有持久状态；锚点是 `source_refs_json` 里的有序 chunk id，标题路径由 `chunks.section` 唯一拥有 | `document_sections`、`section_anchors`、`project_units`、`coverage`、`organize_document`、`read_outline`；开关 `units_policy.on_demand` | `app/services/teaching_organization.py`、`units_policy.py` |
| 桌面配置与凭据 | 配置读写、密钥存储与迁移。**Provider 配置不在本模块**：2026-11-13 的 ADR（`docs/DECISIONS.md`「Agent Provider 配置统一」）之后 `agent_providers` 是唯一事实源，归 `app/services/agent/provider_service.py`（它的「测试连接」请求与报告在 `app/services/agent/provider_probe.py`，无自有状态、不形成第二套判定）；本模块的 `llm` 段只剩迁移源与回滚备份 | 配置文件与 secret store 内容；迁移只在启动期发生 | `load_config`、`save_config`、`migrate_legacy_credentials`、`secret_store.*` | `app/services/desktop_config_service.py`、`secret_store.py`、`private_files.py`、`llm_client.py` |
| 活动与观察 | 学习活动、外部学习记录、观察事实的追加与只读查询。外部记录的来源规则（平台名、原始链接、日历日）在 `external_record_provenance.py`，错误类型在 `activity_errors.py`：两者都是本行的文件级拆分，所有者不变量 | `learning_activities` / `activity_resources` / `activity_goals` / `external_learning_records` / `learning_observations` | `start_activity`、`complete_activity`、`record_observation`、`record_external_learning`、`record_external_learning_in_connection`、`normalize_platform`、`normalize_source_url`、`require_calendar_day`、`list_observations`、`list_legacy_observation_refs` | `app/services/activity_service.py`、`external_record_provenance.py`、`activity_errors.py`、`app/storage/activity_repository.py` |
| 外部选段保存命令 | 一个事务内组合两个所有者：写外部学习记录 → 写用户确认的笔记 → 经 `note_external_sources` 关联；单一幂等键（记录侧 `dedupe_key` + 笔记侧 `idempotency_key`），重放返回同一组事实，任一步失败整体回滚。不新增事实源、不写 SQL、不调用模型，不同时启动两个事务 | 无自有持久状态；拥有该工作单元的顺序、提交点与错误码映射 | `save_external_note` | `app/services/external_capture_service.py` |
| 模型可用性 | 判断当前是否可调用模型、选择实际客户端并解释不可用原因；keyless provider 按可用处理 | 无持久状态；拥有统一模型可用性判定及 `MODEL_NOT_CONFIGURED` 的 `reason` / `settingsPath` 响应形状 | `resolve`、`require_client`、`client_if_available` | `app/services/model_access.py` |
| 模型调用失败记录 | 直连调用（出题、点评、图解、探针、文档问答）失败的**一条结构化记录**：入口、模型、状态、耗时、`finish_reason`、解析停点。一个形状、一个所有者；字段走闭集，prompt/响应/凭据/标识符无处可入（#524 F2、#545） | 数据根下 `diagnostics/provider-call-failures.log`：追加写、单文件 `MAX_FILE_BYTES` 上限 + 一个归档。**是诊断工件，不是业务事实源**：不建表、不迁移、不进备份（`FILE_RESOURCE_DIRS` 只含 `documents`/`wrong_questions`）；读侧不创建、不轮转、不修复 | `record_failure`（写：日志行与文件行是同一个字符串）、`read_failure_records`（读：`ok`/`empty`/`corrupt`/`no_source`/`unreadable` 闭集）| `app/services/model_call_record.py` |
| 模型调用预算 | **每个模型动作**的完成预算、超时与尝试次数的唯一声明（#527）：客户端与调用点都不持有数字，前端等待窗口由这张表生成 | 无持久状态；拥有 `Budget` 行的数值，以及「哪条路由的等待覆盖几次尝试」 | `EXPLAINER`、`QUESTION_GENERATION`、`PRACTICE_PACK`、`CHAT_PROBE` 等行、`ACTIONS`、`BY_ACTION`、`Budget` | `app/services/model_budget.py`（前端产物 `frontend/src/lib/model-budgets.generated.ts`，生成脚本 `backend/scripts/generate_model_budgets.py`，机检 G13） |
| Agent 工具策略快照 | 按 run 的显式工具选择与目录可用性生成不可变的只读允许/拒绝判定；这是判定 owner，不是授权 owner，授权与执行仍归 `ActionDispatcher` | 无持久状态；拥有 `ToolPolicySnapshot` 与每工具 `ToolPolicyDecision` 的只读判定结果，不拥有授权或写入状态 | `create_tool_policy_snapshot`、`ToolPolicySnapshot.decision_for` | `app/services/agent/policy_snapshot.py` |
| Agent 域 | run 状态机与唯一终态提交、对话消息日志、事件流、动作确认与授权、Provider 配置与选择、用量记账、运行时装配与 DSH 适配、学习上下文解析与提示词渲染 | `agent_runs`/`run_events`/`conversations`/`messages`/`agent_actions`/`agent_authorizations`/`provider_calls`/`agent_providers`/`agent_settings`；**run 终态与 assistant 消息在同一事务提交**（`AgentStore.settle_run`，`docs/decisions/ADR-agent-learning-loop-continuity.md`） | `RunService`、`ConversationService`（含 `history_for_prompt`/`ConversationRunRecorder`）、`ActionDispatcher`、`ProviderConfigService`、`UsageService`、`register_persisted_runtime`、`resolve_learning_context`、`render_prompt` | `app/services/agent/`、`app/services/agent_store_sqlite.py`、`app/storage/agent_repository.py` |
| 学习线程域 | 一次持续学习的指针与确认：线程、断点、下一步、对象关联、挑战、命令收据。**不保存内容副本**：正文在笔记、来源在资料、题目与作答在复习会话、对话在 Agent 存储。每个命令一个事务；跨 owner 写入复用对方 `*_in_tx` 组合入口 | `study_threads`/`study_thread_checkpoints`/`study_thread_challenges`/`study_thread_receipts`（m0020–m0022）及 `study_thread_current_bindings`（m0579） | `create_thread`、`update_thread`、`append_checkpoint`、`start_challenge`、`submit_challenge`、`seal_objective_version`、`get_thread_bundle`、`due_review_batch` | `app/services/study_thread_service.py`、`study_thread_objective.py`、`app/storage/study_thread_repository.py`、`app/api/study_threads.py` |
| 巩固题包生成会话（#1229） | 一次出题尝试的**持久状态**：让重复点击、刷新与第二个窗口汇到同一次模型调用，并记录它怎么结束（`completed`/`failed`/`cancelled`/`interrupted`）。**不拥有题包**：模型调用、规则反馈重试、组合规则与题包回执仍在「学习线程域」的 `study_thread_practice_pack`，本行只用发布事务里的 `settle` 钩子决定「这次出题是否还能发布」 | `practice_pack_generation_sessions`（m1229；`request_key` 上 running 行局部唯一索引是重复请求的仲裁者，`idempotency_key` 让丢答复的重试重放已发布题包） | `start`、`start_async`、`claim`、`cancel`、`read_session`、`read_latest`、`settle_completed_in_transaction`、`interrupt_unfinished_after_restart` | `app/services/practice_pack_session_service.py`、`app/storage/practice_pack_session_repository.py`、`app/storage/migrations/m1229_practice_pack_generation_sessions.py`、`app/api/study_threads.py` |
| 巩固题包首题预览（#1231） | 一次出题尝试里，第一道**已经完整、并且能通过题包准入规则**的题在整包校验之前先给学员看的只读投影。**不拥有**题包、作答与学习事实：预览不带题目身份（`itemId`/`questionId`）、不带答案键与解析，所以提交不了，也不会写 Attempt、weakness 或复习卡；它是否还成立只由「巩固题包生成会话」的 `state` 说话，本模块不另存状态、也不自己判定这次尝试结束了没有 | 无持久状态：进程内一次尝试一个缓冲（`MAX_PREVIEW_CHARS` 上限），attempt 结束即关闭，刷新或重启后没有东西可恢复，不进迁移与备份 | `PracticePackPreview.feed`/`reset`/`wire`、`preview_pack_item`（唯一准入判定是 `normalize_pack_item`）、`read_preview` | `app/services/practice_pack_preview.py`、`practice_pack_session_service.py`、`study_thread_pack_items.py`、`app/api/study_threads.py` |
| 学习线程记录摘要 | 只读投影已保存的挑战、题包回执、断点与撤回记录，按任务汇总独立、辅助、自述与未知；不新增事实源、不写库、不评价掌握或长期能力 | 无持久状态；只读学习线程记录与现有提示状态/复核投影 | `attach_record_summaries`、`build_thread_record_summary` | `app/services/thread_record_summary.py` |
| 笔记域 | 笔记正文、revision 冲突检测、软删、组织和外部原文引用。组织和显式来源关联独立于正文 revision；**摘录来源锚点**（m1186：冻结的资料/单元/修订/段落与字符区间，写入与正文首版同事务，是否仍可读在读取时派生，锚点行不可改写）也归本行，选段核对仍调用 `selection_context.resolve_selection` | `notes`/`note_revisions`/`note_folders`/`note_tags`/`note_tag_relations`/`note_goal_relations`/`note_links`/`note_external_sources`/`note_source_anchors` | `create_note`、`update_note`、`soft_delete_note`、`list_notes`、`get_note`、`set_note_external_source`、`create_note_excerpt`、`get_note_with_source_anchor`、`read_source_anchor`，以及 `*_in_tx` 组合入口（`get_note_in_tx`、`create_note_in_tx`、`create_note_with_source_in_tx`、`update_note_in_tx`、`attach_external_source_in_tx`） | `app/services/note_service.py`、`note_source_anchor.py`、`app/storage/note_repository.py`、`note_source_anchor_repository.py`、`app/api/notes.py` |
| 目标与进度域 | 产品层目标生命周期（create/update/lifecycle/完成确认）、能力/阶段与计划候选、目标进度只读投影。**不拥有** Goal/Objective 密封版本集（归「学习语义层」） | `goals`/`goal_versions`/`goal_capabilities`/`goal_phases`/`goal_lifecycle_events`/`goal_completion_confirmations`/`plan_revisions`/`plan_tasks` | `create_goal`、`update_goal`、`change_lifecycle`、`confirm_completion`、`read_goal_progress` | `app/services/goal_intent_service.py`、`goal_progress_service.py`、`app/storage/goal_intent_repository.py`、`goal_progress_repository.py`、`app/api/goals.py` |
| 工件与交互式讲解 | 工件信封（`kind`/`renderer_kind`/`revision`）、生成式讲解的生成与刷新、练习卡绑定已存题目；**不拥有**题目、Attempt、ReviewTask 或 Evidence。默认 write-once；所有已存类型（`openui`/`lesson`/`interactive_html`）的编辑与恢复走 `artifact_revision_service` 追加修订（m0876 放开 live-row 仅限 `interactive_html` 的刷新限制；归档行不可变，比较并交换用 `expectedRevision`），交互内容提交先经 `artifact_revision_validation` 校验组件与回答类型。模型显性 `visualization` 计划的校验/读取与静态内联 SVG 白名单、受信外壳与冻结桥脚本归 `explainer_visualization_plan.py`、`explainer_svg_visualization.py`；通用树场景合同/布局/受信 SVG 归 `explainer_generic_tree.py`，文本替代、fallback 完整性与可读投影归 `explainer_fallback.py`，降级/一次重试策略归 `explainer_retry.py`（`missing_text_alternative_reason`、`retry_exception_reason`、`exception_retry_message`、`mark_retry_result` 等公共接口）；`sources_json` 的写入规则唯一归 `artifact_sources`：唯一写入的原文片段来源属于**讲解**（既要能在该章当前 revision 里定位，也要**原样出现在该讲解自己的文档文字里**——`summaryMarkdown` 与步骤面板，不是 OpenUI props；任一条不过就丢弃）；卡片（`artifact.create`）只登记它被造出来时的身份（学习单元、线程），**不登记逐句来源**——props 是无类型 JSON，「哪个 prop 会被画出来」属于前端 catalog，靠 prop 名猜会产出读者在工件里找不到的假引文（#519/#531）（Pure Service，无自有状态；行仍由 `artifact_service` 写） | `artifacts`（含 `practice_question_id`、`run_id`，m0012/m0018；同 id 归档行 `<id>@<revision>`，m0876） | `create_artifact`、`update_artifact`、`get_artifact`、`submit_artifact_answer`、`artifact_revision_service`（`edit_artifact_revision` / `restore_artifact_revision` / `list_artifact_revisions` / `list_artifact_submissions`）、`artifact_revision_validation`、`interactive_explainer_service` 的生成入口、`artifact_sources` 的 `identity_sources` / `verified_passages` / `explainer_sources`（源码列表的两条身份条目由 `identity_sources` 给出；讲解的引文语料由 `interactive_explainer_service` 传入它自己那行的文档文字） | `app/services/artifact_service.py`、`artifact_sources.py`、`interactive_explainer_service.py`（及其模板 `explainer_demo_templates.py`、冻结脚本 `explainer_demo_script.py`、演示形态契约 `explainer_demo_contract.py`、参数演示算术与几何 `explainer_param_demo.py`、可视化计划 `explainer_visualization_plan.py`、静态 SVG 外壳 `explainer_svg_visualization.py`、通用树场景 `explainer_generic_tree.py`、文本替代 `explainer_fallback.py`、重试策略 `explainer_retry.py`、能力协商适配 `explainer_capability_routing.py`）、`artifact_followup_service.py`、`artifact_revision_service.py`、`artifact_revision_validation.py`、`app/storage/artifact_repository.py`、`app/api/artifacts.py` |
| 工作区布局快照 | 前端布局的**服务端**持久化：pane/tab 结构 + revision 冲突。不拥有任何学习事实，也不拥有阅读位置/草稿正文 | `workspace_snapshots` | `get_snapshot`、`save_snapshot` | `app/services/workspace_snapshot_service.py`、`app/storage/workspace_repository.py`、`app/api/workspaces.py`；前端 `frontend/src/lib/workspace/*` |
| 备份与恢复 | 数据根打包、校验、列出、查看与恢复（#713）：恢复需显式确认、持有数据根维护锁并拒绝活跃写入、恢复窗口持有写门拒绝普通写入、核对有任何问题（`verified=false`）拒绝恢复（`BACKUP_UNVERIFIED`）、校验完整性与版本、失败回滚；跨数据根恢复重写 `documents.file_path`（唯一允许的 `documents` 路径写入，经 `backup_repository.update_document_file_path`） | `backups` + 快照归档文件 | `create_backup`、`list_backups`、`inspect_backup`、`restore_backup`（`backup_restore_service`）；`offline_maintenance_lock`/`maintenance_lock`；`write_gate.exclusive_maintenance` | `app/services/backup_service.py`、`app/services/backup_restore_service.py`、`app/services/backup_offline_service.py`、`app/storage/backup_repository.py`、`app/storage/write_gate.py`、`app/api/backups.py` |
| Storage：迁移框架 | 版本账本与步骤执行；历史补丁保持原样 | `schema_migrations` | `init_database`、`registered()`、`Migration` | `app/storage/migrations/`、`app/storage/database.py` |
| 轻量定时自测 | 固定既有题目范围的轻量自测、服务端持久计时续答、作答草稿/标疑/跳过与幂等交卷；判分与 Attempt 复用「题目与作答」所有者，不写 Weakness/FSRS/Evidence，不做完整试卷管理（F04）。`GET /api/self-tests/{id}` 等入口归本行 | `self_tests` / `self_test_items`（m0872） | `create_self_test`、`start_self_test`、`read_self_test`、`update_self_test_item`、`submit_self_test` | `app/services/self_test_service.py`、`app/storage/self_test_repository.py`、`app/api/self_tests.py` |
| 新复习会话 | 多颗粒度复习会话、提示/回答记录、下次检查建议；不改写旧 ReviewTask。产品入口：学习地图单元「为这个单元开始复习」（create + record_prompt，随后把该会话作为 `review` 内容引用开进中央工作区）；工作区 `ReviewView` 负责 activate / 作答（record_response）/ close / 回读（`/review` 只剩路由重定向）。今日学习台的手动排期是**只读投影**（#119）：状态与日期仍归本行，投影只给出到期/未到/日期未知与续接目的地，`GET /review/today-checks` | `review_sessions` / `review_schedules` | `create_session`、`record_prompt`、`record_hint`、`record_response`、`record_feedback`、`activate_session`、`close_session`、`suggest_next_check`、`schedule_next_check`、`update_schedule`、`list_schedules`、`read_today_checks` | `app/services/review_session_service.py`、`review_schedule_projection.py`（只读投影）、`app/storage/review_session_repository.py` |
| FSRS 卡片 | 独立稳定 ID 的 FSRS-7 卡片与四级训练评分历史；评分状态与历史在一个事务内更新；不拥有既有复习排期。**卡片目标身份的唯一规则在这里**：`objective_version_id` 优先、`learning_unit_id` 回退（#289），队列与到期读取都经 `review_target` 取这个判定，不各写一份；**卡片 ID 的唯一规则在 `release_projection_service.practice_card_id`**（`release:<unit>` / `release:objective:<版本>`，#577），题包、挑战与标准答题都经 `record_answer_for_release_in_connection` 排期；**被合并掉的旧卡 id 只经 `fsrs_repository.resolve_card_id` 解析**（`fsrs_card_id_aliases`，m0577），读卡与评分都走这一个入口，不按前缀各自拼；`record_rating` 的 `attempt_id` 让同一 Attempt 的重放不重复推进计划；能力覆盖结论归「学习语义层」（#286），本模块只读转发 | `fsrs_cards`（含 `objective_version_id`）/ `fsrs_review_history`（含 `attempt_id`，m0577）/ `fsrs_card_id_aliases`（m0577） | `create_card`、`record_rating`、`get_card`、`list_reviews`、`resolve_card_id`、`review_target`、`ReviewTarget` | `app/services/fsrs_card_service.py`、`app/storage/fsrs_repository.py` |
| 学习选择投影 | 只读组合既有每日上限队列、目标期限与释放状态，输出训练/保持/实践的可解释选择与依据；不拥有排期、证据或目标状态，不新建排期源或权重表，无依据时保持 `unknown` | 无（只读） | `read_study_selection` | `app/services/study_selection_service.py`、`app/api/release.py` |
| 旧复习只读投影 | weakness/recall 两形态的统一只读视图 | 无（只读） | `list_legacy_review_refs` | `app/services/legacy_review_adapter.py`、`app/storage/legacy_review_repository.py` |
| 投影身份戳 | 只读投影的**输入身份**指纹：证明两次读取消费了同一组事实与同一组 revision。指纹覆盖**读侧真正读到的行**，包括被显示上限切掉的行——按显示出来的行做戳会把两次不同读取判成同一次。只表达身份：时钟瞬时、分页上限、行读取顺序、UI 状态与模型生成文字都在哈希之外，`asOf` 与 `scope`（读窗口 / 有效容量 / 被读行数）并列声明而不是塞进戳里；没有自身 revision 的派生输入（Warranted Claim Profile）用内容摘要 `digest` 入指纹；决定切页位次的派生事实（队列优先级）也入指纹，否则同一戳会对应两页；产出戳的模块不得重算别人已发布的戳 | 无（纯函数） | `stamp`、`digest`、`descriptor`、`canonical_json` | `app/services/projection_identity.py`（调用方 `review_schedule_projection` 的 `identity`、`review_recovery.queue_tokens` / `assemble_today_queue`） |
| Storage：连接与迁移 | 连接工厂、schema 初始化与升级 | 数据库文件生命周期；**唯一允许构造 `?mode=ro` 的地方**；`documents.current_content_revision_id` 的迁移回填 | `get_connection`、`get_readonly_connection`、`connection`、`readonly_connection`、`init_database` | `app/storage/database.py` |
| Storage：SQL 原语 | 所有表的读写原语 | **`review_tasks` 的写 SQL 只在这里**（G3）；各表行级写入规则 | `insert_*`、`get_*`、`list_*`、`update_*`、`require_*` | `app/storage/repositories.py`、`app/storage/objective_review_repository.py`（按 Objective 版本的只读题目与作答原语，#289） |
| Storage：历史与修订守卫 | revision 判定、冻结快照、观测上下文 | 「当前 revision 才能执行」与快照不可变规则 | `require_current_unit`、`require_current_question`、`ensure_instrument_snapshot`、`observation_context` | `app/storage/history.py` |
| Storage：Goal/Objective | 密封版本集的事务内原语 | 版本集不可变性与 `BEGIN IMMEDIATE` 所有权 | `version_set_transaction`、`get_*_version`、`insert_*` | `app/storage/goal_objective_repository.py` |
| 数据模型与纯契约 | Pydantic API 模型、题型归一、学习者文本契约 | 无持久状态；纯函数/常量 | `app.models.schemas`、`normalize_question_type`、`require_learner_text_contract` | `app/models/`（`schemas.py`、`question_types.py`、`question_delivery.py`、`desktop_config.py`） |
| 电路静态原型（离线） | 单回路 DC 电路声明式载荷闭集校验、确定性节点电势/带符号电流/功率求解、静态 SVG 示意图与文字回退；不接产品 API/提示词/前端默认路径，不写库、不调用模型 | 无自有持久状态；无产品调用点 | `validate_single_loop_circuit`、`solve_single_loop_circuit`、`render_circuit_svg`、`render_circuit_text`、`build_circuit_static` | `app/services/circuit_static.py` |
| 多支路 DC 电路静态原型（离线） | 多支路 DC 电路声明式载荷闭集校验（节点、必填参考节点、电压源与电阻支路）、确定性节点电势/带符号支路电流/功率求解、KCL/KVL 校验、静态 SVG 示意图与文字回退；不接产品 API/提示词/前端默认路径，不写库、不调用模型 | 无自有持久状态；无产品调用点 | `validate_multibranch_circuit`、`solve_circuit_network`、`render_network_svg`、`render_network_text`、`build_circuit_network` | `app/services/circuit_network.py`、`app/services/circuit_network_presentation.py` |
| 电路边界状态与安全降级原型（离线） | 对 `circuit-static/v1`、`circuit-static/v2` 载荷输出确定性 valid/invalid/unknown 状态与原因码（开路、理想短路、零阻/负值/越界、悬空节点、断开/奇异网络、冲突/冗余理想源、契约拒绝），非法或未知状态不产出任何电路读数，仅给出文字/步骤回退与经既有白名单校验的无读数静态状态卡；不接产品 API/提示词/前端默认路径，不写库、不调用模型 | 无自有持久状态；无产品调用点（唯一调用点是受控多支路 DC 电路模板） | `build_circuit_boundary` | `app/services/circuit_boundary.py` |
| 受控多支路 DC 电路模板（离线） | 版本化输入合同（`controlled-circuit-input/v1`：标题/摘要、活动与 Objective 引用、artifact revision、学习者提交组件、**仅** `circuit-static/v2` 载荷、一列严格递增且以电路自身阻值起始的电阻扫描值）与受信 HTML 模板：每个扫描值先由 `build_circuit_boundary` 预解成一帧（读数、状态、原因码），连滑杆标签也取该帧所有者给出的阻值字符串（`readings.resistors[id].resistance`），页面只切换并插入这些字符串——脚本不求解、模板不复用第二套数字格式化，因此不存在前端/Python 求解器/取整规则漂移，也不存在标签与读数行各用一套格式化的分裂；非法或未知状态只给状态卡、原因码与修复步骤且不出现任何电路读数；document 复用 Learning UI Contract 的 identity/revision/learnerAction/fallback 记录与能力注册表条目（`explainer.circuit_network`），family→capability 对齐只在 `learning_ui_contract.validate_param_contract_alignment` 的规则下、按参数族与非参数族分工登记；受信外壳、样式、CSP 与冻结脚本归本行，冻结脚本已登记进 `explainer_document` 的可信脚本分支与 `explainer_projection` 的已知脚本集合，读取路径不再丢 html；不接产品 API/提示词/前端默认写路径，不写库、不调用模型，切换帧产生的读数不是学习事实 | 无自有持久状态；无产品调用点（能力注册表条目 + 既有讲解读取路径） | `validate_controlled_circuit_input`、`validate_controlled_circuit_data_node`、`build_controlled_circuit_document`、`render_controlled_circuit_html`、`circuit_readings`、`CIRCUIT_SCRIPT` | `app/services/controlled_circuit_template.py`、`app/services/controlled_circuit_script.py` |
| 受控 Vega-Lite 图表契约（离线） | 声明式图表受控 JSON 子集的纯 Python 校验：只允许内联数据与受控 mark/encoding/transform，拒绝外部 URL/图片/数据/loader/signal/参数/表达式与未知键，限制 spec 字节数、节点数、递归深度、数据行数与组合深度，失败返回带 code/path 的可读诊断；不接默认讲解写路径/API/前端默认渲染，不写库、不调用模型 | 无自有持久状态；无产品调用点（仅能力注册表与显式前端入口引用） | `validate_vega_lite_spec`、`VegaLiteSpecError` | `app/services/vega_lite_contract.py` |
| 确定性计算内核（离线） | 可审计的纯函数计算内核契约与闭集注册表：输入参数、单位、假设、容差、版本、资源上限与错误诊断；受限表达式 AST 白名单解析（禁止属性访问/私有名/任意函数与运算符）、子进程隔离与墙钟超时；SymPy 符号求导/化简/方程求解与 NumPy/SciPy 数值积分/线性求解的首批适配内核；能力注册表按显式 need 选中 `compute.*` 能力（`schema_ref` 映射到内核校验器），能力缺失、约束不满足或内核失败显式降级为步骤或文字，不伪造数值；不写库、不调用模型、不接产品 API 或讲解默认路径 | 无自有持久状态；无产品调用点 | `parse_restricted_expression`、`validate_kernel_payload`、`invoke_kernel`、`invoke_routed_kernel`、`DEFAULT_KERNEL_REGISTRY` | `app/services/compute_kernel_contract.py`、`compute_kernel_expressions.py`、`compute_kernel_registry.py`、`compute_kernel_symbolic.py`、`compute_kernel_numeric.py`、`compute_kernel_worker.py`、`compute_kernel_routing.py` |
| Learning UI Contract（离线） | 一个交互活动的纯文档形态与交叉规则：活动身份与 Objective 引用、有界多条的参数滑杆本地状态与 slider→可跟随滑杆的展示组件联动、确定性计算所有者与入口点、已登记派生的引用、条件显示与条件禁用的声明、唯一学习者提交入口、绑定的 artifact revision 与既有回退链；每条事实按名引用既有所有者（能力注册表、demo 合同、OpenUI catalog v2、活动种类、提交入口）并校验其存在，不重算算术，也不新造能力或组件 registry（确定性派生表与条件词表归下一行 Learning UI Runtime）；不接产品 API/提示词/前端默认渲染，不写库、不调用模型 | 无自有持久状态；无产品调用点（只读既有注册表条目与 catalog v2 组件表） | `build_learning_ui_contract`、`validate_learning_ui_contract`、`contract_document`、`validate_param_contract_alignment`、`param_contract_alignment`、`submit_component_schemas`、`LearningUIContract`、`PARAM_CONTRACT_ALIGNMENT` | `app/services/learning_ui_contract.py` |
| Learning UI Runtime（离线） | Learning UI 契约里属于**词表**的三件事与它们的纯函数解释器：条件比较与效果闭集、按 local state 判定的条件显示/禁用（闭集比较 + 声明的参数，不执行任何文本或表达式）、已登记确定性派生表（注册能力 id，所有者取自该能力条目、入口点取自对齐表，都不在此重述；或既有计算内核注册表里的 kernel id；导入期校验存在），以及可进 trace 的运行时读数（两个 revision + 登记过的失败原因）；不持有状态、不写库、不调用模型、不重算算术 | 无自有持久状态；无产品调用点（只读既有能力注册表与内核注册表条目） | `StateCondition`、`ConditionalRule`、`evaluate_conditional_rules`、`validate_condition_targets`、`DERIVED_COMPUTATION_REGISTRY`、`derivation_registration`、`bindable_display_kind`、`LearningUIRuntimeTrace`、`RUNTIME_FAULT_REASONS` | `app/services/learning_ui_runtime.py` |
| Learning UI Renderer（离线） | 一个学习活动在 OpenUI、受控 HTML、静态 SVG 与文字四种 renderer 之间的**同一份**身份与降级模型：能力族→renderer 闭集连接（导入期对 `FAMILIES` 全量校验，任一方向有洞即失败）与 renderer→**挂载方式**闭集表（静态 SVG 的 renderer 是 `static_svg`、mount 是受控 HTML 外壳，两个事实分别命名并都写进 trace）、跨 renderer 不变的身份（活动与 Objective 引用、artifact 与 revision、来源 provenance、学习者提交动作，记录全部取自学习 UI 契约与 `artifact_sources.identity_sources` 的形状）、按注册表自身 `fallback_ids` 逐级出走（调用方 chain 只定起点与顺序、不能替换注册表链条）并保留每一级原因的选择、命名 artifact/revision/renderer/provenance 四类不匹配且保留旧 artifact 自身 renderer 的恢复判定；trace 复用 `LearningUIRuntimeTrace` 并在其键旁追加 renderer/mount 事实与含顶层原因的 `reasonCodes`；文字回退的块与完整性裁定归下一行（`learning_ui_renderer_text.py`，调用 `explainer_fallback` 的 `build_fallback_blocks` / `answer_fallback_text` / `assess_fallback_completeness`，不另立测量文本的构成规则）；不写活动或观察记录、不标记完成、不持状态、不调用模型、不重算算术 | 无自有持久状态；无产品调用点（只读既有能力注册表与学习 UI 契约记录；前端 `lib/workspace/renderer-fallback.ts` 按其词表投影，由 `backend/tests/test_learning_ui_renderer.py` 机检对齐） | `select_renderer`、`restore_renderer`、`read_sources`、`renderer_for_capability`、`validate_family_renderers`、`validate_renderer_mounts`、`FAMILY_RENDERERS`、`RENDERER_KINDS`、`RENDERER_MOUNTS`、`MOUNT_KINDS`、`RENDERER_FALLBACK_REASONS`、`RendererIdentity`、`RendererSelection`、`RendererRestore` | `app/services/learning_ui_renderer.py`、`app/services/learning_ui_renderer_text.py` |
| Learning UI Selection（离线） | 按统一 `LearningWorkspaceProjection`（公开读入口 `read_learning_workspace_projection` 或其有界副本）、当前 Activity / Objective 与显式学习意图选择一种已注册的 Learning UI 表达方式：七种意图（普通解释、步骤说明、结构关系、参数探索、代码轨迹、受控复杂可视化、文字 fallback）到 need 的闭集映射（能力 id 只作偏好提示，可用性一律问 `route_visual` 注册表）、绑定 workspace revision/stamp 与 Objective / Activity / 来源 revision（跨 thread、objective、revision 一律拒绝）、输出可审计选择记录（选中能力、renderer/mount、compute_owner、fallback chain、unmet requirements、原因码与理由），`activityEffect` 与 `masteryClaim` 恒为 `none`（Activity 完成与 Concept 覆盖状态都不是掌握结论）；同模块按 `openui_catalog.publish` 模式把六个「什么时候」的选型规程写进 run 私有 skill 目录（正文无可执行代码、不写库、不渲染、不进常驻 system prefix）；不执行运行时计算、不渲染、不写库、不调用模型、不替代能力注册表或 Activity / Observation | 无自有持久状态；无产品调用点（只读既有统一投影与能力注册表条目） | `select_learning_ui`、`select_learning_ui_for_thread`、`LearningUISelectionRecord`、`publish`、`render_learning_ui_selection_guidance`、`SKILL_ID`、`SELECTION_INTENTS` | `app/services/learning_ui_selection.py`、`app/services/learning_ui_selection_skill.py` |

`app/services/` 共 185 个业务模块 + `__init__.py`（另 `agent/` 子包 92 个模块 + `__init__.py`；2026-12-24 本候选按计数命令核对，含 23 个未接入产品的实验模块：辅助策略 2 个、电路静态/网络/边界 4 个、受控电路模板与冻结脚本 2 个、确定性计算内核 7 个、受控 Vega-Lite 契约 1 个、受控 Mermaid 契约 1 个、Learning UI Contract/Runtime/Renderer/Text/Selection 6 个，其余 152 个为既有业务模块）；桶文件只重导出，不承载逻辑。模块类型见 §2.0。计数命令：`ls app/services/*.py | grep -v __init__ | wc -l` 与 `ls app/services/agent/*.py | grep -v __init__ | wc -l`。

### 2.2 前端

| 模块 | 职责 | 拥有的状态 | 公共接口 | 路径 |
| --- | --- | --- | --- | --- |
| 业务 client 与 Transport | 业务函数、错误映射；Transport 统一选择 HTTP/IPC 并处理请求 | 传输选择与请求生命周期 | `getReviewTasks`、`submitAnswer`、`getDocumentById`、`getTransport().send` … | `src/lib/api.ts`、`transport.ts`、`api-types.ts`、`api-errors.ts` |
| current-document 会话 | 会话记录的**唯一写入点**与订阅 | `localStorage['zhifan.current-document']` 内容与写事件 | `saveCurrentDocument`、`saveCurrentDocumentId`、`subscribeCurrentDocument`、`getCurrentDocumentFromStorage` | `src/lib/document-session.ts` |
| 资料身份判定 | 唯一身份规则：URL > weakness/detail state > 会话 | 无（订阅会话写入） | `useCurrentDocumentId()`、`extractDocumentId()` | `src/lib/use-current-document-id.ts` |
| Document 读取 | 当前资料的**唯一**读取者与 `ready`/`processing` 会话投影 | 读取结果、loading/error、轮询预算 | `useDocument()`、`toCurrentDocumentRecord()`、`syncDocumentSession()` | `src/lib/use-document.ts` |
| 答题会话 | 单元/题目加载与选择、草稿、提交、请求代次守卫 | 上述会话状态；`submitRequestIdRef`/`nextRequestIdRef`/`nextQuestionInFlightRef`、`answerIdempotencyRef` | `useStudySession()` | `src/lib/use-study-session.ts` |
| 路由形状 | 承载资料的路由前缀、路由→标题、导航激活 | 无 | `DOCUMENT_ID_ROUTE_PREFIXES`、`pageTitleForPath`、`isLearningMapPath` … | `src/lib/routes.ts` |
| 桌面 API | 桌面配置 + 后端进程生命周期（唯一 `invoke` 出口） | 无 | `getDesktopConfig`、`startBackend`、`getBackendStatus`、`checkBackendHealth` | `src/lib/desktop-api.ts` |
| Agent 会话 | 草稿、对话消息投影、当前 run 的本地跟踪与在途 `createRun` 的**唯一所有者**；`AgentDock` 只是订阅者（面板因导航卸载时状态不丢） | 输入草稿、`AgentRunTracker`、AbortController、run/对话错误文案；`localStorage['zhifan.agent-session']` 的会话记忆（只有 `conversationId` + 最近 `runId`，不是事实源，消息只在 SQLite `messages`）；学习上下文选择与预览；保存笔记草稿；「关闭面板 = 停止本地跟踪」（W-1）也在这里判定 | `agentSession`（`getSnapshot`/`subscribe`/`getDraft`/`setDraft`/`send`/`stop`/`recover`/`newConversation`/`setContext`/`openNoteDraft`/`saveNote`/`detach`）、`isFinishedMessage`、`messageStateLabel`、`AGENT_SESSION_STORAGE_KEY`、`RUNTIME_UNAVAILABLE_REASON`、`NO_ACTIVE_PROVIDER_REASON` | `src/lib/agent/session-store.ts` |
| 外壳布局族 | 当前渲染的是工作台族还是设置族（决定导航卸载时 Agent 是否继续跟踪），以及「返回工作台」的目标路径 | 本会话的族与最后工作台路径（不落盘） | `noteShellRouteFamily`、`currentShellRouteFamily`、`lastWorkspaceLocation` | `src/lib/chrome/shell-route.ts` |
| 设置分类 | 设置页的活动分类读数：`?tab=` 主入口 + `#hash` 深链兜底（分类清单与解析函数归「路由形状」） | 无 | `useActiveSettingsSection()` | `src/lib/chrome/use-settings-section.ts` |
| Agent 状态派生（S4，**未实现**） | 五个状态的唯一定义与派生：配置已保存 / 连接测试成功 / Runtime 可用 / Agent 可执行 / 工具可用；两处展示（「AI 与模型」摘要、「运行与诊断」明细）必须共用同一函数 | 无（纯派生） | 待定：`deriveAgentStatus(input)`、`deriveReadiness(config, capability)` | `src/lib/agent-status.ts`（S4 新建） |
| Agent 运行事实投影（S4，**未实现**） | 本会话最近一次 run 的只读投影（`runId`/`state`/开始时间），供设置页摘要读；**不接管 tracker** | 最近一次 run 的只读快照（内存，不落盘） | 待定：`readRunFacts()`/`subscribeRunFacts()` | `src/lib/agent/run-facts.ts`（S4 新建） |
| 工作区布局（前端） | pane/tab 结构、焦点、宽度、打开的内容引用；结构持久化经服务端快照 | 布局与临时 UI 状态；**不拥有任何学习事实** | `workspaceStore`、`openContent`、`contentRef`、`workspacePersistence`、`resourceDraftStore`、`selectArtifactRenderer`、`rendererChainLabel`（renderer 词表镜像后端 `learning_ui_renderer.py`，机检对齐） | `src/lib/workspace/*`、`src/components/workspace-host/`（`WorkspaceHost`/`SplitContainer`/`TabStrip`/`PaneView`/`registry`） |
| Agent 面板与工件渲染 | 面板组合、OpenUI 渲染与沙箱 iframe 宿主、讲解/练习窗格 | 仅展示状态；渲染不产生 Attempt | `AgentDock`、`OpenUIView`、`ThreadExplainPane`、`ThreadPracticePackPane` | `src/components/layout/AgentDock.tsx`、`src/components/workspace-host/openui/`、`src/components/study-thread/` |
| Mermaid 图解隔离渲染（显式入口） | 受控 Mermaid 源码先经契约校验，再在独立 Web Worker 中确定性渲染并带超时/输入输出上限；失败保留文字替代；不接入 OpenUI catalog/validate 或默认 `DiagramBlock` 路径 | 仅组件临时渲染状态 | `MermaidDiagramBlock`、`renderMermaidIsolated`、`renderMermaidDeterministic`、`validateMermaidSource` | `src/components/workspace-host/mermaid/`、`src/lib/workspace/mermaid/` |
| 受控声明式图表（显式入口，未接入默认路径） | 用 vega-interpreter（AST 解释器，CSP 兼容）把经 `vega_lite_contract` 合同约束的 Vega-Lite 子集离线渲染为静态 SVG；自定义 loader 拒绝所有加载，前端重复最小运行时防护与 SVG 安全校验，失败返回可读文字降级，不抛宿主错误；仅显式调用，不替换既有 diagram/步骤/OpenUI 渲染 | 无业务状态；渲染结果仅局部组件状态 | `renderVegaLiteOffline`、`createOfflineVegaLoader`、`describeVegaLiteSpec`、`VegaLiteChart` | `src/lib/visual/vega-lite-renderer.ts`、`src/components/ui/vega-lite-chart.tsx` |
| 页面 | 组合布局与页面局部视图状态；不持有资料读取状态 | 部分页面仍有状态文案副本（§8.3） | 各页面组件 | `src/pages/`（18 个页面组件） |
| 组件 | 纯展示与交互回调 | 无业务状态 | props | `src/components/`（`layout`/`study`/`reading`/`settings`/`ui`/…） |

前端分层单向：`pages`/`components` → `lib`；`src/lib/*` 中无 `from '@/pages` / `from '@/components'`。页面与组件里没有
直接 `fetch(...)` / `window.mygo.call(...)` 调用。

### 2.3 桌面壳与后端进程

| 边界 | 归属 | 说明 | 路径 |
| --- | --- | --- | --- |
| 进程生命周期与 IPC | 宿主（Go，`desktop/`） | 正式 Desktop 以 `python -u -m app.ipc_worker` 拉起 Python worker 并注入 `ZHIFAN_DESKTOP_MODE=1`，经 stdio NDJSON 通信；不启动业务 uvicorn，不绑定业务端口 | `desktop/backend.go`、`desktop/internal/worker`、`desktop/internal/ipc` |
| 业务数据 | Python 后端 | 浏览器 HTTP 与 worker ASGITransport 共用 FastAPI/API/Application 语义；前端不直接访问 SQLite | `backend/app/ipc_worker.py`、`backend/app/main.py`、`backend/app/api/router.py` |
| 桌面配置与凭据 | 后端 `desktop_config` + `desktop_config_service`/`secret_store` | 前端经 `desktop-config-api.ts` 与统一 client/Transport；`desktop-api.ts` 保留兼容重导出，密钥只以掩码回传 | `backend/app/api/desktop_config.py` |
| 生成式 HTML 预览（默认浏览器） | 宿主（Go，`desktop/`） | 渲染进程**只传 HTML 文本**，没有 path/URL/文件名；宿主决定缓存位置（应用缓存目录下的 `explainer-preview`）与内容定址文件名，文档先过静态白名单结构校验，路径二次校验后才调宿主侧 opener；不新增 capability、不改应用 CSP、不存 artifact | `desktop/internal/preview/preview.go`、`validate.go`（命令在 `desktop/service_stubs_desktop.go`；前端入口 `src/lib/desktop-api.ts`、`src/lib/explainer-export.ts`；边界见 `docs/EXPLAINER_HTML_EXPORT.md`） |
| 启动期副作用 | 后端启动钩子 | `init_database` → 桌面模式下的凭据迁移与配置应用。**不再 reconcile review tasks**：读路径不得写库（见 §6） | `backend/app/main.py` |

### 2.4 统一教练的执行边界（已裁决原则，非交付状态）

日常教学判断与正式判定的语义按 [学习模型 §13](LEARNING_MODEL_V1.md#13-llm-algorithms-and-agent)。Harness 负责受控执行：装配授权上下文、运行生命周期、工具准入、确认与预算；不成为第二套日常教学策略引擎。领域服务在同一事实所有者下校验、计算、写入或重放回执；模型言语、run 终态与工具回显不能替代业务提交。统一教练不要求合并模型调用入口；普通 run 与专用解释、出题、点评可分别存在，但应共享对象身份、条件和事实来源。

自然语言足以达成教学目的时不要求调工具。Skill 是按收益复用的规程，不授予权限，不预设课堂顺序；Tool 提供获准读取、计算、呈现或操作。OpenUI 是教练呈现与接收交互的方式，不是新的课堂或事实源。区分可恢复的临时操作、持久工件和领域认可的提交；展示题目、调参数、恢复视图不记录作答，也不应无故调用模型。需要精确结果时使用可核对的计算与来源，不把模型生成的图形值当运行结果。保留旧数据兼容；不在本节预定合并渲染器、重写工作台或替换 DSH。

上下文与跨面引用规则见 [线程读契约](architecture/STUDY_THREAD_AGENT_READ_CONTRACT.md)，长期适配语义见学习模型 §13.1；Adaptive Harness 的事实分层、来源/时间窗/未知状态与不扩大 Legacy 权限的边界见 [Adaptive Harness 事实与安全合同](architecture/ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT.md)；可选 Adaptive 教学回合入口、默认 Legacy 回退与可审计轨迹见 [Adaptive 教学回合入口](architecture/ADAPTIVE_TEACHING_TURN.md)（`adaptive_teaching.py` 复用 `run_command` 与 `prompt` 所有者，不建立第二套事实或权限逻辑）。模型辅助摘要不是学习事实，恢复、鉴权和写入仍走原所有者。实际能力与未验证差距只记在 [CURRENT_PRODUCT_SCOPE](CURRENT_PRODUCT_SCOPE.md)。

## 3. 依赖方向

合法：

- **api → services → storage / models**。正例：`app/api/questions.py` 调用 `app/services/answer_service.py::submit_answer`；
  `app/services/answer_service.py` 经 `app/storage/repositories.py::insert_answer_attempt` 落库。
- **api → Application 公开查询函数**。API 读接口向 `app/services/` 要领域结论，而不是自己选连接、拼 SQL、读行。
  Application 层**不要求 Service 类**：一个模块级公开函数就够（例如
  `app/services/document_reading.py::read_learning_unit`）。不要为单个查询新建类、转发层或中间对象。
- **services → models 的纯契约**。正例：`app/services/answer_service.py:25` 使用 `app/models/question_delivery.py`。
- **services → services 的公开函数**。Application 之间可以协作：工具 handler 调用领域服务，只允许调用模块级公开函数；
  禁止跨模块导入 `_` 前缀私有符号（G7 已实现，检测语义与存量债务见 `ARCHITECTURE_GATE.md`）。正例：Agent 工具目录调用 `document_reading.read_learning_unit`。
- **storage → storage**。正例：`app/storage/repositories.py` 复用 `app/storage/history.py::require_current_question`。
- **frontend pages/components → lib → api/desktop-api**。正例：`src/pages/WeaknessPage.tsx` 使用
  `src/lib/use-document.ts`。

非法（G1/G2/G3 硬约束）：

- **storage ✗→ services**（G1）。反例：`app/storage/repositories.py` 里 `from app.services.question_service import …`。
  基线仅余 1 条历史豁免（`app/storage/repositories.py -> app.services.instrument_objective_service`，
  见 `backend/tests/architecture_baseline.json`），只许收缩（`R1-012` 进行中）。
- **services ✗→ api**（G2，基线为空）。反例：`app/services/answer_service.py` 导入 `app/api/documents.py`。
- **services 里写 `review_tasks` 裸 SQL**（G3，基线为空）。合法写法是调用 `app/storage/repositories.py::insert_review_task`
  等原语；反例是在 `app/services/review_task_service.py` 里直接 `conn.execute("UPDATE review_tasks …")`。
- **服务层自建只读连接**。合法：`app/storage/database.py::get_readonly_connection`；反例：服务里自己
  `sqlite3.connect(... "?mode=ro")`（`R1-013` 已清除全部此类站点）。
- **前端 lib ✗→ pages/components**。反例：`src/lib/use-document.ts` 导入 `src/pages/UploadPage.tsx`。
- **前端组件 ✗→ 业务读取 hook**。反例：`src/components/quiz/QuizCard.tsx` 里调用 `useDocument()`。
- **API 层 ✗→ `app.storage` 直连与原语调用**、**API 层 ✗→ 裸 SQL**、**API 层 ✗→ 自持事务边界**。
  这是**对新增代码的硬约束**：API 层只做协议适配 → 请求校验 → 调用 Application 层 → 错误码映射。
  其中第一条由 G10 机械拦截（`app/api/**` 新增 `app.storage` 导入即失败）；后两条没有静态规则，靠评审。
  存量站点不因这条规则立即重写：见 §4.1（已登记例外，只许收缩）与 §4.2（未清偿债务，不得复制）。

模块级环依赖由 G6 拦截；函数体延迟导入不在 G6 内（边界见 `ARCHITECTURE_GATE.md`），只用于打破包初始化期反向依赖。

## 4. 已登记例外、未清偿债务与已复核项

本节把「与目标不符的现状」分成三类。**处理方式不同，不能混为一谈**：

| 类别 | 含义 | 新增代码能否照抄 | 何时处理 |
| --- | --- | --- | --- |
| 已登记例外（§4.1） | 经决策保留、位置精确、有静态基线保护的存量站点 | 不能 | 相关模块下次修改时择机迁移；**不以清零为目标** |
| 未清偿债务（§4.2–§4.5） | 未被批准保留、但也不在本轮修复范围的站点 | 不能 | 出现真实改动需求时一并处理 |
| 已复核项（§4.6） | 曾被当成缺陷、经判定不构成缺陷的现状 | 可以按它写 | 不需要整改 |

三类都**不是**「可以照抄的样板」；区别只在于前两类有历史上的既成位置，第三类本身合规。

### 4.1 已登记例外：API 层只读查询直连 storage

**决策**：新代码的 API 层不得依赖 Storage、不得写 SQL、不得管理数据库事务（§3）。存量中已通过 R1 只读治理、
且没有对应 Application 查询函数的 API 读路径，作为**精确登记的例外**保留。

登记口径是「一个 import 站点」：6 个模块、13 个 `from app.storage…` 导入点。下表就是
`architecture_baseline.json` 的 `G10` 段：

| 模块 | 基线 key 的目标侧 | 行 |
| --- | --- | --- |
| `app/api/documents.py` | `app.storage.database`、`app.storage.repositories` | 16–17 |
| `app/api/learning_units.py` | `app.storage.database`、`app.storage.repositories` | 29–30 |
| `app/api/questions.py` | `app.storage.database`、`app.storage.history`、`app.storage.repositories` | 22–24 |
| `app/api/recall.py` | `app.storage.database` | 9 |
| `app/api/review_tasks.py` | `app.storage.database`、`app.storage.repositories` | 27–28 |
| `app/api/weakness.py` | `app.storage.database`、`app.storage.history`、`app.storage.repositories` | 10–12 |

`from app.storage import connection, database, readonly_connection` 里的 `database` 是真实子模块，
按 key 规则取子模块名而不是包名（见 `ARCHITECTURE_GATE.md`「key 粒度」）。

**理由**：这些读接口在建库时就是 API 直连 storage。R1-004 / R1-013 的治理目标是「只读安全 + 连接生命周期」，
已把它们全部收敛到 `get_readonly_connection` / `readonly_connection`，并确认不建库、不写库、不自留连接。
把它们改成 Application 查询函数等于重写读取路径，超出 R1 授权，且当前没有对应 service 可调用。

**约束**：

- 由门禁 **G10** 固定：`app/api/**` 新增任何 `app.storage` 导入都会失败；基线里就是上表这 14 个 key。
- 只许收缩：某个模块整体迁移后必须删除它对应的基线条目，否则门禁因「过期条目」失败。
- 不以「把例外清零」作为开发目标；也不因为「反正有例外」在旧模块里继续加 import —— 两者都由 G10 挡住。

### 4.2 未清偿债务：API 层自持事务与可写连接

§4.1 的例外只覆盖「只读查询」。下面这些**没有被批准保留**，只是不在本轮修复范围内：

| 债务 | 站点 |
| --- | --- |
| API 层直接打开可写连接 | **3 处**（`documents.py` 的 ask 和 `questions.py` 2 处） |
| 只读连接上再手写 `BEGIN;`（不改数据，但仍是 API 层管理事务） | **9 处**：`documents.py` 2、`learning_units.py` 1、`questions.py` 3、`review_tasks.py` 1、`weakness.py` 2 |
| 可写连接上自持 `BEGIN;` | **2 处**（`questions.py`） |
| API 模块自己写 SQL 文本（均为 SELECT） | **3 处**：`documents.py` 列表查询（含 LEFT JOIN 子查询）与 `COUNT(*)`、`questions.py` 的 Attempt JOIN |

计数用于定位现有站点。核对命令
`grep -n 'with connection(' app/api/*.py`、`grep -n 'conn.execute("BEGIN;"' app/api/*.py`。
3 个可写连接均位于 `@router.post` handler。GET handler 均不开可写连接。

目标形态：API 层只做「协议适配 → 校验入参 → 调用 Application 层 → 映射错误码」；连接选择与事务起止属于
Application / Storage。迁移这些站点时，**先抽出 Application 查询函数，再删 API 里的连接与 SQL**，一步完成；
不要出现「API 里保留连接、service 里也开一次」的中间态。

### 4.3 reprocess 候选 revision 的失败补偿（已修复）

`app/services/document_ingestion.py` 的 `_prepare_revision_sidecars` 先在 staging 写齐文件，再以
`os.replace` 发布候选 revision。`replace_document_content` 随后在 `BEGIN IMMEDIATE` 内核对预期
revision，并提交 SQLite 中的新指针。候选发布后，打开事务、校验或提交失败时，
`_discard_unreferenced_candidate` 只检查本次操作的候选。仅当只读查询确认当前资料和保留的学习单元均
未引用该候选时才删除。查询失败或提交结果无法确认时保留文件，以免删除已提交的证据。

`backend/tests/test_governance_document_reprocess.py` 覆盖过期 revision、发布后数据库失败、提交已生效但
调用方收到错误，以及其他操作的候选和历史证据保留。进程在发布与补偿之间被强制终止时，补偿无法运行。

### 4.4 跨模块私有符号引用（G7 未实现）

`app/services/goal_objective_service.py:22`（`_build_learning_unit_evidence_scope`）、
`app/services/ai_learning_service.py:15-16`（`_parse_candidates`、`_now`、`readonly`、`delivery`）、
`app/services/action_session_service.py:83-84,127`（`traces._decode_trace`/`_decode_event`/`_read_connection`）、
`app/services/instrument_objective_service.py:209`（`questions._build_llm_context_chunks`）、
`app/services/source_traceability.py:22`（`_docx_paragraph_text`）。

### 4.5 Transport 与取消的当前边界

- `transport.ts` 持有浏览器 HTTP 默认地址；`desktop-api.ts` 的 `/health` 浏览器后备保留端口参数。正式桌面业务走 IPC，不能据这些开发后备值重新引入业务监听。
- Transport 已接受 signal/timeout，HTTP 使用 AbortController，IPC 使用 invokeIpc/cancelIpc。不能再写“完全没有取消”。
- 传输有取消不证明每个页面已传 signal，也不证明全部业务副作用可回滚；新增用例仍核对发起方、后端事务和取消后结果。

### 4.6 已复核、不构成架构缺陷

下面这些现状曾被列为债务。按「唯一业务不变量 / 修改权限 / 跨模块调用边界」三条标准复核后判定**不构成本合同的
缺陷**，不需要为它们发起整改。规则变化时这三条结论要重新检查。

### 4.6.1 同一实体有多个写入口

判定标准（三条同时看，**不看写入口个数**）：

1. **唯一业务不变量**：该实体是否存在必须由单一模块决定的状态机 / 版本 / 唯一性规则；若有，只有决定转换的
   那处代码算所有者。
2. **修改权限**：每个写入口是否只改自己领域事件产生的那部分列，且不改别人的列。
3. **跨模块调用边界**：写入口使用的是 storage 公开原语，还是别的模块的私有符号 / 裸 SQL。

按此标准复核：

| 实体 | 结论 | 依据 |
| --- | --- | --- |
| `review_tasks` | 合规 | 写入点（`app/services/review_task_service.py:165,287,508,536`、`recall_service.py:220,260`）全部经 `app/storage/repositories.py` 原语（G3 强制）；每处对应各自的领域事件（reconcile 决策 / 动作 start·complete / 回忆完成）。E2 验证写入已随弱点队列退役：`review_validation_service.submit_review_validation` 只重放冻结前已提交的结果，新提交返回 409，其 `expected_status` 原语一并删除（#579）。因此转换的前置条件只剩两种写法：① `update_review_task_started` / `update_review_task_completed`（`:625-656`）把前置状态写死在 SQL `WHERE ... AND status = ?` 里；② `update_recall_review_task_completed`（`:659-685`）只按 `id` 更新，靠调用方在同一写事务内先读并校验 `in_progress`（`recall_service.py:199-205`）。状态**决策**：reconcile 决策在 `review_task_service::reconcile_decision`，start/complete 的转换判断在同模块的对应动作里。 |
| `weakness_items` | 合规 | 写入口分属「作答失败产生 weakness」与「作答前使用提示产生 hint dependency weakness」（`answer_service.py` 的 `submit_answer_in_connection` / `record_hint_dependency_weakness_in_connection`，实际写入与「本 Question 有无 unit 作用域」的判定在 `weakness_write_service.py`）两个领域事件，各自经原语、各自在自己的事务内。`review_status` 列只承载历史值：E2 写入随队列退役后不再有代码推进它，弱点进度的展示改由 `answer_attempts` 派生的释放投影提供（#579），不读这一列。 |
| `documents` | 合规 | `document_ingestion.py` 的首次入库直接写 `ready`。重处理通过当前内容版本校验后提交新内容和新指针。批量导入逐文件调用 `process_document`。历史 `parsed` 行由启动期迁移收敛。 |

新增领域写入必须复用所属领域的转换与公开写入原语。G3 核对 ReviewTask 写 SQL 的层级。G15 按模块、函数和
SQL 操作核对已登记表的直接写入，范围见 [G15 检测语义](ARCHITECTURE_GATE.md#g15-检测语义)。状态前置条件、
列级修改权限和事务归属仍按上面三条核对。

### 4.6.2 `app/services/__init__.py` 未重导出全部模块

判定标准：facade 的意义是「给外部一个稳定入口」，不是「必须镜像内部目录」。只要没有调用方依赖未导出的内部
符号，未导出就不构成缺陷。

现状：50 个业务模块中 12 个被重导出，其余 38 个由调用方按完整路径导入，两种风格并存。这是**风格不统一，
不是架构缺陷，也不作为门禁目标**。真正的边界问题在 §4.4（跨模块引用 `_` 私有符号），那条按债务处理。
新增代码按现有多数风格写（`from app.services.<module> import <symbol>`），不为「补齐 facade」批量改导出。

## 5. 复用规则

1. **先找所有者，再动手**。按 §2 定位归属；同一职责已有所有者时改所有者，不另起一份。
2. **不复制业务状态机**。ReviewTask 的 reconcile 决策只在
   `app/services/review_task_service.py::reconcile_decision`，动作 start/complete 的转换只在同模块的对应动作里；
   E2 转换只在 `app/services/review_validation_service.py::submit_review_validation`；资料身份规则只在
   `src/lib/use-current-document-id.ts`。FSRS 新卡片身份统一由 `release_projection_service.practice_card_id`
   构造，读取历史卡片 ID 时通过 `fsrs_repository.resolve_card_id` 解析迁移别名（G15）。
3. **不因形似而抽象**。`useDocument`（单资料读取）与 `useStudySession`（答题会话）职责不同，保持独立；
   `UploadPage` 的上传相位机形状相近但语义不同，仍留在页面内。抽象前提是有第二个真实调用方。
4. **不造没有调用方的通用工具**。新增 `lib/*`、`services/*` 模块必须当场有使用点。
5. **不新增第二套同义入口**。只读连接、HTTP 客户端、桌面命令、会话读写、路由形状各自只能有一个入口。
6. **一个模型动作只有一份预算**。完成预算、超时与尝试次数只在
   `app/services/model_budget.py`；客户端与调用点都不持有数字，前端窗口由该表生成
   （`frontend/src/lib/model-budgets.generated.ts`）。换供应商属于 provider 选择，
   不是换预算；要改数字就改那一行并附实测（G13 机检）。
7. **工具参数形状只在 `input_schema` 声明一次**。`backend/app/services/agent/tools/spec.py::validate_tool_arguments`
   在 handler 之前拒绝不合声明的调用（四个执行边与 `mcp_stdio`），因此 handler 不得再写
   `additionalProperties` / `enum` / `minLength` / `maxLength` / `minimum` / `maximum` / `pattern` 的同义检查：
   它会是同一规则的第二份拷贝，而且从任何入口都收不到输入（#503）。schema 词表确实表达不了的检查
   （非空白、日历日形状、trim 后的长度、作用域绑定）留在 handler，逐条登记在
   `backend/tests/test_architecture_gate_handler_params.py::HANDLER_PARAM_EXCEPTIONS` 并写明理由（G16 机检）。

## 6. 状态与事务

- **唯一权威来源**：持久事实只在 SQLite（`app/storage/schema.sql`）。`localStorage` 的 current-document 会话只是
  UI 会话记忆，由 `src/lib/document-session.ts` 独占，`src/lib/use-document.ts` 是它唯一的业务投影者。
- **写事务的合法形态**：调用方用 `app/storage/database.py::connection()`（commit/rollback/close 由它负责）；或由拥有
  整个工作单元的服务显式 `BEGIN IMMEDIATE`（`app/services/review_task_service.py`、`recall_service.py`、
  `review_validation_service.py`、`document_ingestion.py`、`question_service.py`、`learning_unit_service.py`、
  `fsrs_card_service.py`、`external_capture_service.py`）。API 层自持事务是债务（§4.2），不是合法形态。
- **失败即回滚**：服务 `except` 后 `rollback()` 再原样抛出（`app/services/review_task_service.py:347,429,499`）。
- **读接口不写库**。`app/api/**` 的 GET 处理器通过 `app/storage/database.py` 的只读实现或其服务包装读取。
  G5 拦截处理器直接打开写连接或初始化库的调用。读服务也要维持这条边界。
- **跨资源副作用**（SQLite + 文件系统）没有分布式事务。首次入库先在 staging 写出 `ready` sidecar，再原子发布目录，
  随后在同一个 SQLite 事务中把资料直接提交为 `ready`（没有 `parsed` 中间态）。新增跨资源写入也须先写 staging、
  原子发布、再提交 SQLite；失败时只清理能确认未被引用的本次产物。重处理的失败补偿见 §4.3。
- **恢复窗口的写互斥由 `app/storage/write_gate.py` 拥有**：维护锁期间普通写入被明确拒绝（`409 BACKUP_MAINTENANCE_ACTIVE`），
  恢复前打开的可写连接在数据库文件被替换后提交也被拒绝（`409 DATABASE_REPLACED`）；不存在“写入返回成功但被恢复覆盖”。
- **启动期写入是显式的**。`app/main.py::init_app_state` 先运行 `init_database` 和版本迁移，再装配 Agent 服务并调用
  `reconcile_after_restart`。桌面模式下随后迁移凭据与旧 desktop llm 配置；旧配置只作为迁移来源导入一次，
  不再向 `os.environ` 导出。
  运行时装配（`runtime_assembly.start_persisted_runtime_assembly`）也在启动期发起，但它在后台单线程完成，**不在业务就绪的关键路径上**；装配结果只经运行时注册表（`services.runtimes`）这一处入口可见。
  **ReviewTask 启动补齐已撤销**（R1-005 阶段 1）；读取路径不承担迁移、回填或修复。

### 6.1 迁移编号

- 每条新迁移归一个 GitHub Issue。用 Issue 编号补零到四位作为迁移号，例如 `#258` 对应
  `m0258_example.py` 和账本版本 `0258_example`。同一任务需多条迁移时，为每条额外迁移创建单独的 Issue。
  四位编号范围用完前需升级迁移格式。编号 `0001` 至 `0024` 已用于历史迁移。
- 分支可并行分配编号。迁移按版本排序执行，晚合入的低编号也会在下一次启动时执行。
  对另一条迁移有前置依赖时，将依赖先合入，并确保前置迁移编号更小，以覆盖从空库启动的顺序。
- PR 门禁运行 `python3 scripts/check_migration_numbers.py --head <PR-head-SHA>`，对照 `origin/main`
  检查分支新增的迁移，也检查同一分支内的重复编号。提交前可省略 `--head` 检查当前工作目录。
  撞号时为尚未发布的迁移改号，同步修改文件名、账本版本和 registry import。已发布迁移保留原编号和内容。
- **重建父表的 step**：SQLite 只能靠重建表来删除 `NOT NULL` 约束。step 跑在 runner 的 `BEGIN IMMEDIATE` 里，
  事务内 `PRAGMA foreign_keys` 与 `PRAGMA writable_schema` 都不可用；用 `PRAGMA defer_foreign_keys` 延后约束检查，
  `DROP TABLE` 后把新表 `ALTER TABLE ... RENAME` 回原名，并在返回前把它设回 `OFF`，让检查仍发生在事务内
  （形态见 `m0285_objective_unbound_questions`）。**不要把旧表改名让位**：那会改写引用它的表的 `REFERENCES` 文本。

### 6.2 学习线程的当前绑定

- 普通打开在 `BEGIN IMMEDIATE` 内读取 `study_thread_current_bindings`。每个资料单元只有一个当前绑定，指向存活且来源仍可定位的最早线程，按 `(created_at, id)` 排序。显式创建的资料线程同样参与选择。
- SQLite 用派生列从 `source_json` 取资料、单元、版本和段落。绑定资格与 `source_status` 一致，取决于资料和单元的归属、单元保留的版本（单元未命名版本时为资料当前版本）及段落归属。会话上下文、无资料来源、软删除或已失效的线程没有当前绑定。
- `study_thread_current_bindings` 的复合主键保证每对资料和单元只有一行。默认 `INSERT` 遇到已有当前绑定时由 SQLite 拒绝。显式创建可保存同来源线程，该线程仍参与最早绑定的选择。资料、单元、段落或线程的绑定字段变化时，触发器在同一事务内重算受影响的键。**重解析只让不可读的旧冻结指针失效**：单元保留的版本仍可读，它的线程与绑定保持不变（#611）。可定位的新版本可建立新线程。
- `0579` 启动迁移可重放。它按相同顺序选取当前绑定，逐条记录落选的重复线程及占键线程的 ID。所有历史线程和原有的来源、笔记、对话关联按原样保存。读取只查询绑定。
- `0580` 把「单元保留的版本仍可读」写成 `study_thread_locatable_revisions`，`study_thread_ready_bindings` 从它派生；`0579` 的触发器、投影表、唯一性与选择顺序不变，迁移末尾按同一顺序重算全部当前绑定。判断可读性用的证据只有 `documents.current_content_revision_id` 与 `learning_units.content_revision_id`（`source_status` 与来源追溯共用这一事实）。

## 7. 变更影响范围

- **默认在单个模块内完成**；需要同时改两个 §2 行时，先判断能否扩展一条现有接口。
- **必须跨领域时，说明里写清三件事**：触及的所有者（§2 行名 + 路径）、新增或改变的公共接口、受影响的持久化语义或
  API 形状。任一缺失视为范围未说清，评审应退回而不是猜测。
- **数据所有权变更要改本文件**：把状态或写入权从一个模块挪到另一个，同一 PR 内更新 §2 与 §3/§4。
- **验证按 `TEST_GATE.md` 行判定**；跨前后端契约或持久化语义的改动不是「跑一下相关 pytest」就够。
- **门禁基线只许收缩**：新增 `backend/tests/architecture_baseline.json` 条目属于架构变更，需评审说明理由。

## 8. 尚未自动覆盖的架构风险

只能靠语义审查，门禁与测试全绿不代表这些没问题：

1. **ReviewTask 双形状语义**：`R1-005` 阶段 1 已落地，`validated` 的长期展示方式仍待产品决定；当前状态见 `CURRENT_PRODUCT_SCOPE.md`。
2. **failed 资料是否接管 current-document 会话**（`R1-014`）：产品决定已有，实现与验收未完成。现状是读取 failed 资料不写会话
   （`src/lib/use-document.ts::toCurrentDocumentRecord` 对非 ready/processing 返回 `null`），是当前行为而非已交付合同。
3. **ReviewTask 展示语义没有统一所有者**：`src/pages/WeaknessDetailPage.tsx`
   与 `src/pages/StudyWorkbenchPage.tsx` 各有自己的「等待再次验证 / 本轮验证通过」文案表，没有门禁能发现新增的第三份。
   原先登记的 `src/lib/review-task-status.ts` 因零消费者已删除（见 [`DECISIONS.md`](DECISIONS.md) 2026-11-14 条），
   那条所有权声明随之失效，不是把所有者搬到了别处。
4. **API 层的裸 SQL 与自持事务**（§4.2）：G10 检查导入边界，G5 检查 GET 里直接打开写连接，G15 检查
   已登记表的字面量 DML。通过服务间接写入和在已有连接上启停事务仍需评审。
5. **跨模块私有符号引用**（§4.4）：G7 未实现，`_` 前缀符号被跨模块调用不会被门禁发现。
6. **事务所有权**没有静态检查：谁 `BEGIN`、谁 `commit`、异常是否回滚，只能靠评审读代码；G1–G3、G6、G8–G10 都看不见。
7. **状态机前置条件**（§4.6.1）：多写入口本身合规，但「写入前是否校验当前状态」只能靠评审；G3 只保证写 SQL 在
   storage 内。
8. **跨资源一致性**（§4.3）：SQLite 与 sidecar 文件不共享事务。重处理已补偿可捕获的失败，强制退出及归属查询失败仍可能留下候选目录。
9. **前端分层单向性**没有门禁：`lib → pages` 反向导入只能靠评审发现。
10. **函数体延迟导入**绕过 G6（`ARCHITECTURE_GATE.md` 已声明该边界），可用来隐藏常态依赖。

## 9. Desktop IPC 工程约束

IPC 已存在于静态核对基线；协议唯一来源为 [DESKTOP_IPC_PROTOCOL.md](DESKTOP_IPC_PROTOCOL.md)。本节规定当前 Desktop IPC 工程边界。

### 9.1 六条硬约束

| # | 约束 | 当前实现锚点 | 检查方式 |
| --- | --- | --- | --- |
| 1 | 页面和组件不直接调用宿主绑定 | `desktop-api.ts` 集中经生成的 `desktop-client` 调 `Desktop.*`；业务走 client | G9 与评审 |
| 2 | Transport 有公共接口 | api.ts → transport.ts::getTransport().send；业务 HTTP fetch 在 sendHttp | 评审与既有门禁 |
| 3 | Go 宿主不实现 Python 业务规则 | `desktop/`（`internal/ipc`、`internal/worker`、`backend.go`）只负责进程、协议请求关联与限制；worker 转 ASGI | 评审、Go 测试及真实运行 |
| 4 | Python 核心不依赖传输 | services/storage 不导入 api 或 IPC 类型 | G2 与评审 |
| 5 | HTTP dev 与正式 IPC 并存 | 浏览器 HTTP，Desktop stdio；正式业务不启动 uvicorn/监听端口 | 两路径验证 |
| 6 | 权限、生命周期、错误、取消各有 owner | 见下表 | 评审与失败路径验证 |

### 9.2 新能力接入

后端模型和 Application 入口复用同一合同；前端经 api.ts/Transport。不要让页面判断桌面环境或新增自己的 fetch/`window.mygo.call`。
desktop-api.ts 的浏览器 /health 探测是既有诊断后备，不能作为复制第二套业务 client 的理由。
不新增正式 Desktop 业务端口，不改造成由壳注入 HTTP 端口的旧方案。协议帧、大小限制、取消和退出行为继续按冻结 IPC 合同验收。

### 9.3 语义所有权

| 语义 | Owner 与边界 |
| --- | --- |
| 权限 | MyGo 宿主绑定/权限约束与 Python worker/API 校验共同执行各层边界；模型或前端不能授予自身权限 |
| 生命周期 | Go 宿主 `desktop/backend.go` 与 `desktop/internal/worker` 管 Python worker 的启动、ready、停止与退出；Python 不管理父进程 |
| 错误 | Python/FastAPI 定义业务错误，IPC 透传 status/body，前端映射；协议错误不伪装业务成功 |
| 取消 | 调用方持有 signal/意图，Transport 透传 IPC cancel；Go 宿主 `desktop/internal/ipc` 与 worker 执行协议取消。领域事务不变量保持不变；不能用超时或仅丢弃结果声称完整业务取消 |
