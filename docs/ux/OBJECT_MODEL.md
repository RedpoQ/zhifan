# 学习对象与关系模型（以现有代码为准）

更新时间：2026-11-12 · 静态核对基线：`feat/ux-arch-20261113` @ `463d9bd2`

> **纪律**：本文只描述**代码里已经存在的对象、关系、基数与删除规则**。
> 代码不支持的关系一律写「当前不支持」，并在 §6 集中列出。
> 不发明新领域模型、不提出重构建议。所有权以 [ARCHITECTURE_CONTRACT](../ARCHITECTURE_CONTRACT.md)
> §4/§5 为准；语义（Activity ≠ Evidence）以 [LEARNING_MODEL_V1](../LEARNING_MODEL_V1.md) §3 为准。
>
> 证据来源：`backend/app/storage/schema.sql`、`backend/app/storage/migrations/*`、
> 对应 service 与 API。所有 `文件:行号` 为静态阅读结果。

## 0. 对象清单（谁拥有、存在哪）

| 对象 | 存储 | 生命周期所有者 | 当前用户入口 |
| --- | --- | --- | --- |
| 资料 document | `schema.sql:3` | 上传/重处理（`backend/app/services/document_ingestion.py`、`document_processor.py`） | 有（上传、重处理） |
| 页/块 page/chunk | `schema.sql:15`、`:25` | 重处理时整体替换（`document_ingestion.replace_document_content`） | 间接（阅读） |
| 学习单元 learning_unit | `schema.sql:69` | `backend/app/services/learning_unit_service.py` | 有（学习地图、阅读） |
| 题目 question | `schema.sql:87` | `question_service.py` / `question_llm_service.py` | 旧训练路径 |
| 作答 attempt | `schema.sql:110` | `backend/app/services/answer_service.py`、`recall_service.py` | 有（回忆/训练） |
| 自评 self-assessment | `schema.sql:130` | `recall_service`（append-only 触发器 `schema.sql:136-148`） | 有（回忆反馈） |
| 弱点 weakness_item | `schema.sql:158` | 作答域写入事实（`answer_service`），Review 域只读判定 | 只读展示（旧队列） |
| 旧复习任务 review_task | `schema.sql:185` | `backend/app/services/review_task_service.py` | 有（`/weakness` → `/study`） |
| 目标 goal | `schema.sql:233`、`m0005_goal_planning.py:70-230` | `backend/app/services/goal_intent_service.py` | 有 |
| Objective / ObjectiveVersion | `schema.sql:252`、`:257` | `goal_objective_service.py`（INTERNAL-ONLY） | **无** |
| 笔记 note / revision | `m0003_notes.py:42`、`:52` | `backend/app/services/note_service.py` | 有 |
| 文件夹 / 标签 | `m0008_note_organization.py:77`、`:121` | `note_service.py:666-886` | **无**（组件未挂载） |
| 笔记链接 | `m0010_note_links.py:49-60` | `note_service._sync_note_links` | **无**（组件未挂载） |
| 活动 activity / resources / goals / observations | `m0002_activity_observation.py:45-140` | `backend/app/services/activity_service.py` | 部分（只有外部自报） |
| 外部学习记录 external_learning_record | `m0002_activity_observation.py:94` | `activity_service.record_external_learning:452` | 有（目标页表单） |
| 复习会话 review_session（+ prompt/hint/response/feedback/teaching segment/schedule） | `m0006_review_sessions.py:76-236`、`m0009_review_feedback.py:52` | `backend/app/services/review_session_service.py` | 有（`/review`、单元入口） |
| Agent 运行/事件/动作/授权/调用 | `m0004_agent_tables.py:41-210` | `backend/app/services/agent_store_sqlite.py` | 部分（面板可发 run） |
| Agent 产物 artifact | `m0012_artifacts.py:35` | `backend/app/services/artifact_service.py:93`（write-once） | **无**（openui 视图从不打开） |
| 工作区快照 workspace_snapshot | `m0007_workspace_snapshots.py:33` | `backend/app/api/workspaces.py:46-56` | **无**（未接线） |
| 证据 evidence | **非独立表**：由 attempt + `instrument_snapshot_json` + Objective 绑定派生 | `evidence_interpretation_service.py`、`evidence_aggregation_service.py` | 只读投影（目标页「证据结论」） |
| 标注/摘录 annotation/highlight | **不存在** | — | — |

## 1. 资料域

```text
documents ─1:N─ pages
          ─1:N─ chunks
          ─1:N─ learning_units ─1:N─ questions ─1:N─ answer_attempts ─1:N─ attempt_self_assessments
```

| 关系 | 基数 | 所有权 | 删除/替换规则 | 证据 |
| --- | --- | --- | --- | --- |
| document → page / chunk | 1:N | 资料域 | 重处理**整体替换**当前 pages/chunks，`learning_units/questions/attempts/weakness/review_tasks` 保留 | `schema.sql:15-41`、`backend/app/api/documents.py:425`（重处理响应含 `deletedCounts/retainedCounts`） |
| document → learning_unit | 1:N | 资料域 | 重处理时重新生成；旧单元是否可执行由 revision/冻结来源决定 | `schema.sql:69-83`、`docs/CURRENT_PRODUCT_SCOPE.md` §2.2 |
| learning_unit → question | 1:N | 题目域 | 无删除路径（FK 无 CASCADE） | `schema.sql:87-108` |
| question → answer_attempt | 1:N | 作答域 | 追加式；唯一约束只用幂等键防重复（`recall_submissions`） | `schema.sql:110-128`、`:149-156` |
| attempt → self_assessment | 1:N | 作答域 | **append-only**（三个触发器阻止 insert-replace/update/delete） | `schema.sql:130-148` |
| **document 删除** | — | — | **当前不支持**：`backend/app/api/documents.py` 只有 upload/list/detail/ask/reading/reprocess，无 DELETE | 同上文件 |

注意：`questions.answer` 字段**存在**（`schema.sql:94`），但答题前的读取被 learner-safe 契约裁剪
（`docs/API_CONTRACT.md` §0「Learner Text Contract」、`backend/app/models/question_delivery.py`）。

## 2. 弱点与旧复习任务域

```text
question ─1:N─ answer_attempt ─1:1─ weakness_item ─1:1─ review_task ─1:N─ review_validation_attempt
```

| 关系 | 基数 | 所有权 | 规则 | 证据 |
| --- | --- | --- | --- | --- |
| attempt → weakness_item | 1:1（同一题反复失败会更新同一条） | 作答域写事实 | 失败/部分正确才产生；最新原因与 `attempt_id` 在同一事务内更新 | `schema.sql:158-177`、`docs/API_CONTRACT.md` §0 |
| weakness_item → review_task | 1:1 | **Review 域判定状态** | `UNIQUE(weakness_item_id)`；作答域不直接写 `review_tasks` | `schema.sql:185-190`；`backend/app/services/review_task_service.py:123-180` |
| review_task 状态 | 4 值 `pending / in_progress / awaiting_validation / validated` | `review_task_service` | 只有真实失败观测能让 `validated` 翻回 `pending`，其它状态保留 | `schema.sql:193-194`、`review_task_service.py:101-120`、`:490-560` |
| review_task → validation attempt | 1:N | Review 域 | 幂等键唯一；不产生半完成记录 | `schema.sql:217-231`、`backend/app/services/review_validation_service.py` |

旧复习任务与**新复习会话是两套并存的对象**（不是同义改名）：
`review_tasks` 不变，新会话在 `review_sessions`（§5）。前端 `/review` 不读写旧任务
（`frontend/src/pages/ReviewPage.tsx:650-659`）；旧队列 `/weakness` 仍可写：开始任务后进入旧工作台 `/study` 作答与验证（`frontend/src/pages/WeaknessPage.tsx:44-110`）
（`frontend/src/lib/clients/review.ts:565-592`）。

## 3. 目标域

```text
goals ─1:N─ goal_intent_versions（不可变，版本号递增）
      ─1:N─ goal_lifecycle_events（append-only 事件流，状态=最新事件的 to_status）
      ─1:N─ goal_capabilities
      ─1:N─ goal_phases
      ─1:N─ plan_revisions（proposal → accepted）─1:N─ plan_tasks
      ─1:N─ goal_completion_confirmations（每次「完成」记录当时意图版本）

goal_versions ─1:N─ goal_objective_bindings ─N:1─ objective_versions
objective_versions ─1:N─ objective_learning_unit_bindings ─N:1─ learning_units
```

| 关系 | 基数 | 所有权 | 删除规则 | 证据 |
| --- | --- | --- | --- | --- |
| goal → intent versions | 1:N | `goal_intent_service` | 不可变；无删除 | `m0005_goal_planning.py:70-100` |
| goal → lifecycle events | 1:N | `goal_intent_service.change_lifecycle:852` | 追加；`archived` 是终态（`ALLOWED_LIFECYCLE_TRANSITIONS`，`:104-109`） | 同上 |
| goal → capability / phase | 1:N | `goal_intent_service:1077`、`:1111` | 无删除路径 | `m0005:130-166` |
| plan revision → tasks | 1:N | `goal_intent_service:1194`（propose）/`:1257`（accept）/`:1328`（task 状态） | 建议稿与已采纳版本都保留，不覆盖历史 | `m0005:168-230` |
| goal → completion confirmation | 1:N（每次完成一次确认） | `goal_intent_service:942` | 追加；完成时同事务写入 | `m0013_goal_completion_confirmations.py:59-70` |
| goal_version → objective_version | N:N（绑定表） | `goal_objective_service`（INTERNAL-ONLY） | `ON DELETE RESTRICT` | `schema.sql:274-282` |
| objective_version → learning_unit | N:N | 同上 | `ON DELETE RESTRICT`，含 `content_revision_id` | `schema.sql:284-295` |

**删除规则**：目标没有 DELETE 接口；`change_lifecycle` 的 docstring 明确「Nothing is deleted and
nothing cascades: activities, notes and plans keep their rows」（`goal_intent_service.py:852-860`）。
因此：
- 目标「结束」= 生命周期事件，不删除任何关联对象；
- 笔记→目标关系是 `ON DELETE RESTRICT`（`m0008_note_organization.py:143-152`），
  归档不会连带删笔记，目标 id 也不会被静默丢弃。

## 4. 笔记域

```text
notes ─1:N─ note_revisions（append-only）
      ─N:1─ note_folders（folder_id 可空 = 未整理）
      ─N:N─ note_tags
      ─N:N─ goals
      ─N:N─ notes（[[label]] 链接，存 target_note_id）
      ─N:1─ note_search_fts（每篇笔记一行，随 revision 触发器更新）
```

| 关系 | 基数 | 所有权 | 删除/变更规则 | 证据 |
| --- | --- | --- | --- | --- |
| note → revision | 1:N | `note_service` | **append-only**（`note_revisions_no_update` 触发器）；保存=新修订 + `expectedRevision` 校验 | `m0003_notes.py:52-80`；`backend/app/services/note_service.py:402-493` |
| note → folder | N:1（可空） | `note_service` | 删文件夹**不删笔记**：同事务把笔记移到「未整理」再软删文件夹；有子文件夹则 409 | `note_service.py:760-791`、`m0008:9-13` |
| note ↔ tag | N:N | `note_service` | 删标签只删关系（硬删标签行），笔记与正文不动 | `note_service.py:866-886`、`m0008:14-17` |
| note ↔ goal | N:N | `note_service.set_note_goals:918` | `ON DELETE RESTRICT`；只增删关系行，正文只有一份 | `m0008:143-153` |
| note ↔ note | N:N（仅 `resolved`） | `note_service._sync_note_links:1057` | 链接在保存时一次性解析成 id；`unresolved/ambiguous` **没有目标行**；目标被删是**读时派生**的 `deleted` 状态 | `m0010_note_links.py:5-22`、`note_service.py:1154-1190`、`frontend/src/components/notes/NoteLinks.tsx:36-47` |
| note 软删除 | — | `note_service.soft_delete_note:494` | 只写 `deleted_at`，revisions 原样保留；重复删除返回 `already_applied` | 同上 |

**当前不支持**：note ↔ document/learning_unit（无外键、无关系表），因此「这篇笔记来自哪页资料」
没有数据落点（见 §6）。

## 5. 活动与复习会话域

```text
learning_activities ─N:N─ resources（note|document|reading|lesson|openui|practice|review）
                    ─N:N─ goals
                    ─1:N─ learning_observations（可 supersede 旧观测）
                    ─1:N─ external_learning_records（activity_id 可空）

review_sessions ─1:N─ review_session_prompts（append-only）
                ─1:N─ review_session_hints
                ─1:N─ review_session_responses（append-only）─1:N─ review_response_feedback
                ─1:N─ review_teaching_segments
                ─1:N─ review_schedules（session_id 可空）
                ─N:1─ learning_activities（activity_id 可空）
                ─scope_json─> note / resource_section / capability / phase / concept（**非外键**）
```

| 关系 | 基数 | 所有权 | 规则 | 证据 |
| --- | --- | --- | --- | --- |
| activity ↔ resource / goal | N:N | `activity_service.start_activity:251` | `ON DELETE RESTRICT`；资源类型白名单 7 类 | `m0002:62-92`、`activity_service.py:60` |
| activity → observation | 1:N | `activity_service.record_observation:351` | 可 `supersedes_id` 指向旧观测；幂等键唯一 | `m0002:112-140` |
| session → prompt / hint / response / segment | 1:N | `review_session_service` | prompt 与 response **append-only 触发器**；会话内容只能追加新行，不能改写 | `m0006:37-45`（docstring）、`:246-260` 附近的触发器 |
| response → feedback | 1:N | `review_session_service.record_feedback:884` | 反馈带 `source_type`（`model_inference` / `user_report`），verdict 可空 | `m0009:52-70`、`clients/review.ts:83-100` |
| session → schedule | 1:N | `review_session_service:1176-1275` | `state` 四值 `scheduled/deferred/ignored/reviewed`；`due_at` 可空 | `m0006:219-240`、`clients/review.ts:161-169` |
| session.scope | 逻辑引用（JSON + 创建时校验） | `review_session_service._verified_scope:221` | 创建时确认目标行存在并冻结 revision（笔记为 `noteRevision`、单元为 `contentRevisionId`） | `review_session_service.py:169-296` |
| **session 删除** | — | — | **当前不支持**；只有状态转换（`prepared→active→completed/abandoned`，`prepared→abandoned`） | `review_session_service.py:617-666` |

**注意**：`review_sessions` 与 `review_tasks` **没有关系**——不是同一对象的两条实现，
也互不迁移。brief 的「复习任务」在新路径上对应 `review_session`，在旧路径上对应
`review_task`（`docs/CURRENT_PRODUCT_SCOPE.md` §5 R1-005 保持 BLOCKED）。

## 6. Agent 与产物域

```text
conversations ─1:N─ messages
agent_runs ─1:N─ run_events
           ─1:N─ agent_actions（proposed → confirmed/rejected → applied）
           ─1:N─ agent_authorizations（一次性授权，有 expiry）
           ─1:N─ provider_calls
           ─0:N─ artifacts（run_id 可空，无 FK 级联）
```

| 关系 | 基数 | 所有权 | 删除规则 | 证据 |
| --- | --- | --- | --- | --- |
| run → events / actions / authorizations | 1:N | `agent_store_sqlite` | `ON DELETE CASCADE`（父 run 删除时连带） | `m0004:41-210` |
| artifact | 独立行，`run_id` 可空 | `artifact_service.create_artifact:93` | **write-once**：没有 update 路径（`m0012:8-20` docstring）；无删除接口 | `m0012:35-55` |
| 用户确认 Agent 动作 | `agent_actions.status` 四态 | `backend/app/api/agent.py:360-386` | 客户端只确认/拒绝**已提出的动作**，不能自己组装命令 | 同上 |
| 会话/产物与学习对象的关系 | **无外键** | — | artifact 的 `sources_json` 只是自述来源，不是领域关系 | `m0012:44` |

## 7. 证据（Evidence）——派生，不是表

| 事实 | 形态 | 证据 |
| --- | --- | --- |
| 原始表现 | `answer_attempts` / `learning_observations` 行 | `schema.sql:110`、`m0002:112` |
| 冻结题面/评分条件 | `questions.instrument_snapshot_json` | `schema.sql:101` |
| 逐 attempt 解释（supporting/counter/unjudgeable/excluded） | **只读派生**，无持久表 | `backend/app/services/evidence_interpretation_service.py`；`docs/CURRENT_PRODUCT_SCOPE.md` §2.3 |
| 有界 claim profile | **只读派生**，无持久表 | `backend/app/services/evidence_aggregation_service.py` |
| 证据结论投影（目标页） | 读时计算 | `backend/app/services/goal_progress_service.py:221-311` |

即：`Activity ≠ Evidence ≠ Verified Progress` 在存储层是**结构性的**——活动与作答是行，
「掌握」没有表可写。目标的 `combinedPercentage` 恒为 `null`（`goal_progress_service.py:306`），
`masteryPercent` 逐画像恒为 `null`（同文件 `:276`）。

## 8. 当前不支持的关系（必须显式记录，不得在 UI 里假装存在）

| 期望关系 | 当前状态 | 证据 |
| --- | --- | --- |
| 笔记 ↔ 资料 / 学习单元 | **不支持**（笔记无资料外键，无关系表） | `m0003_notes.py:42-75`、`m0010:49-60` |
| 标注 / 摘录（选中片段存为对象） | **不支持**（无表、无类型、无 UI） | 全仓库无 `annotation/highlight/摘录` 实现 |
| 目标 ↔ 资料（直接） | **不支持**；只有内部 Objective→LearningUnit 绑定与活动资源两条间接路径 | `schema.sql:284-295`（INTERNAL-ONLY）、`activity_service.py:60` |
| 目标 ↔ 笔记（用户可达） | 后端与组件存在，**UI 未挂载** | `note_service.py:918`、`components/notes/NoteOrganizer.tsx:2-12` |
| 复习会话 ↔ 笔记（用户可达） | 后端支持 `note` scope，**无创建入口** | `review_session_service.py:221-246`、`AnalysisPage.tsx:778`（唯一调用点，只用 `resource_section`） |
| 复习会话 ↔ 旧 review_task | **不支持**（两套对象，互不迁移） | `m0006` vs `schema.sql:185`；`docs/CURRENT_PRODUCT_SCOPE.md` §5 |
| 复习会话 → 标准答案 | **不支持**（prompt 无 answer 字段；旧 `questions.answer` 属于旧训练路径） | `m0006:122-143` vs `schema.sql:94` |
| 活动 ↔ 资料/笔记（用户可达） | 数据模型支持，**无 UI/client** | `m0002:62-92`；`frontend/src/lib/clients/` 无 activities |
| 未解问题（unresolved question） | **不支持**（无对象） | 无表、无类型 |
| Agent 产物 ↔ 笔记（用户确认后保存） | **不支持**（artifact 独立，无转换路径） | `m0012`；`artifact_service.py` |
| 工作区标签 ↔ 持久化 | 表存在，**未接线** | `m0007:33`、`api/workspaces.py:46-56`；`workspace-store.ts:6-9` |
| 资料删除 / 资料归档 | **不支持**（无接口） | `backend/app/api/documents.py` |

## 9. 与 brief 的冲突点

1. brief 把「标注/摘录」当作现有学习对象 → **代码里不存在**。要么从 brief 移除，要么单独立项
   （新增领域模型，需 ADR）。
2. brief 假设「笔记关联资料」→ 当前只能是「活动引用资源」或新增关系表，二选一（见
   [USER_TASK_MAP](USER_TASK_MAP.md) §G.2）。
3. brief 把「复习任务」当单一对象 → 当前是 `review_task`（旧，四值状态机）与
   `review_session`（新，四值会话状态）两套，且 `R1-005` 仍 BLOCKED，不能用一个 UI 悄悄合并。
