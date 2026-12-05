# #122 — 学习模型 v2 合同（以当前真实迁移与服务写入路径为准）

> **本报告核对基线：`12b77622`；与 [ARCHITECTURE_CONTRACT](../ARCHITECTURE_CONTRACT.md) §4/§5 一致。**
> 性质：**报告**，不是规范。规则事实以 `docs/ARCHITECTURE_CONTRACT.md`、
> `docs/architecture/LEARNING_AGENT_CONTRACT.md`、`docs/ux/STATE_MATRIX.md`、`docs/DECISIONS.md` 为准；
> 本文只记录它们在本基线下的落点与证据。
>
> 本文件由 archive 分支 `c1c6fa97` 的同一路径搬迁而来。原稿写于 2026-11-09，基线 `8b16b05`；
> 中间主线前进了 15 个迁移版本与 4 个域，原稿有 6 处结论已过期。**过期段落不是删除，而是按现状改写**，
> 逐条列在 §0。凡本文没有给出「文件 → 符号」证据的字段，不得写进 v2 合同。

---

## §0 搬迁与改写清单（先看这里）

| 原稿位置 | 原结论 | 判定 | 本版改写为 |
| --- | --- | --- | --- |
| §1.1 | 「当前注册版本共 13 个」 | **过期** | 29 个（`0001_baseline` + 28 步），见 §1.2 |
| §1.2 | 13 行逐版本表 | **过期** | 只保留仍在 v2 语义内的版本，新增域按行补入，见 §1.2 |
| §2.1 Note | 「笔记没有来源身份」 | **过期** | `notes` 表仍无 source 列，但 **`note_external_sources`（`0024`）已是显式来源关系表**，覆盖「笔记 → 外部学习记录」，见 §2.1 |
| §2.1 ReviewTask | 「引用 Attempt，不拥有 Attempt 写入」 | **收窄** | 弱点侧 `review_tasks` 已退役为只读历史（R1-005 方案 D 阶段 1），见 §2.1 |
| §4.2 G1/G3/G6 | 建议新增 8 条事实边界测试 | **部分取代** | 本轮只补一条最小合同测试（§4.2），其余缺口按现状重新归位 |
| §5.1 | 「`goal_versions` 生产写入方为零，`intentBinding` 恒 `not_bound` 是缺口」 | **半过期** | 严格 1A 版本现在**有两条生产写入路径**（`api/objectives.py`、`api/study_threads.py`）；`intentBinding` 仍硬编码 `not_bound`，见 §5.1 |
| §5.2 | 「Activity 域没有前端写入路径」「ARCHITECTURE_CONTRACT §2.1 缺 Notes/目标所有者行」 | **前者仍成立，后者已修** | 前端仍无 `/api/activities` 调用方；§2.1 已登记笔记域、目标与进度域、活动与观察、新复习会话 |
| §6 | 原稿命令与 `8b16b05` 结果 | **过期** | 换成本轮真实命令与结果，见 §7 |

原稿保留有效的部分：迁移机制的不可变规则、Activity/Observation/ExternalRecord 的语义边界、
「合同不得包含的字段」清单（除笔记来源一行）、以及 #123 边界声明。

---

## §1 迁移集合与它确定的事实

### 1.1 机制（这部分原稿仍成立，只换证据口径）

| 事实 | 证据 |
| --- | --- |
| 基线版本常量是 `0001_baseline`，其 DDL 固化在 `schema.sql`，**不从迁移重放** | `backend/app/storage/migrations/__init__.py` → `BASELINE_VERSION` |
| 其后每个版本一个模块，`MIGRATION = Migration(version="NNNN_name", ...)`，按 version 字符串排序执行 | `migrations/__init__.py` → `registered()` / `_load_registry` |
| 已应用集合的唯一权威表是 `schema_migrations(version, applied_at, checksum)` | `backend/app/storage/schema.sql` 中 `CREATE TABLE schema_migrations` 段 |
| `checksum` = 该步骤**模块文件字节**的 sha256（基线取 `schema.sql` 字节）；代码与账本不一致则**拒绝启动**，不重放、不修账本 | `migrations/__init__.py` → `Migration.checksum`；`backend/app/storage/database.py` → `_verify_ledger` |
| `schema.sql` 自身在发布后同样冻结：新 DDL 只能进迁移步骤 | `schema.sql` 中 `schema_migrations` 段的前置注释 |

### 1.2 当前注册版本（29 个）

`bash scripts/backend-python.sh -c "from app.storage.migrations import registered; print(len(registered()))"`
→ `28`，加基线共 29 个；步骤创建 54 张表。版本集合：

`0001_baseline` + `0002_activity_observation`、`0003_notes`、`0004_agent_tables`、`0005_goal_planning`、
`0006_review_sessions`、`0007_workspace_snapshots`、`0008_note_organization`、`0009_review_feedback`、
`0010_note_links`、`0011_backups`、`0012_artifacts`、`0013_goal_completion_confirmations`、
`0014_answer_attempt_idempotency`、`0015_agent_providers`、`0016_agent_settings`、`0017_fsrs_cards`、
`0018_artifact_practice_question`、`0019_choice_evidence`、`0020_study_threads`、
`0021_study_thread_challenge_sequence`、`0022_study_thread_bound_challenge`、
`0023_agent_provider_auth_mode`、`0024_note_external_sources`、`0025_release_review_attempts`、
`0026_agent_provider_source`、`0153_study_thread_objective_binding`、`0285_objective_unbound_questions`、
`0289_fsrs_card_objective_identity`。

原稿逐版本表里**仍然成立**的语义（v2 必须遵守）：

| 版本 | 它确定的学习事实 |
| --- | --- |
| `0001_baseline` | `answer_attempts` 是追加式学习者事实表；`attempt_self_assessments` 由 `self_assessments_no_replace/no_update/no_delete` 三个触发器锁为追加式；`goal_versions`/`objective_versions` 密封后不可改不可删；`decision_traces`/`action_events` 不可改不可删 |
| `0002_activity_observation` | **Activity = 发生过什么，不带能力结论**；Observation 是带来源的单条事实，`source_type`/`resource_kind` 为冻结枚举；修正即追加（`supersedes_id`）；`dedupe_key` 唯一；观察必须指向该活动已关联的资源（复合外键） |
| `0003_notes` + `0008_note_organization` | 正文**只**在 `note_revisions.body_markdown`；`notes.current_revision` 只是指针；revision 追加式，`note_revisions_no_update/no_delete` 锁住；`notes` 硬删被拒 |
| `0005_goal_planning` | 产品目标「当前值」= 最高 `version_no` 的 intent 版本；lifecycle 是追加事件流；plan task `done` 不改 lifecycle，也不产生能力结论 |
| `0006_review_sessions` | 会话 `state='completed'` 只表示活动结束，无 `mastered` 列；prompt/hint/response 三表分离且 append-only；response 可引用一条 `learning_observations` 行 |
| `0009_review_feedback` + `0025_release_review_attempts` | 自评（`user_report`）与模型/用户判定分表分来源，反馈追加式；没有任何「掌握」列 |
| `0010_note_links` | 链接存目标 id；`resolved/unresolved/ambiguous` 与 `resolution` 由 CHECK 绑定；链接集是当前 revision 的派生结果，不是追加历史 |
| `0012_artifacts` + `0018` + `0019` | 工件是教学产物（`kind`/`renderer_kind`），不做掌握声明；练习卡绑定**已存**题目，不新建题目域 |

原稿未覆盖、v2 必须知道的新域：

| 版本 | 域 | 与 v2 的关系 |
| --- | --- | --- |
| `0014` | `answer_attempt_idempotency` | 幂等键**不落在** `answer_attempts` 上：`(question_id, idempotency_key)` 的映射在侧表，理由是「事实表的列必须始终表示学习者提交了什么」 |
| `0017` + `0289` | `fsrs_cards` / `fsrs_review_history` | 独立卡片身份与四级训练评分历史；**与 legacy 复习排期无关系**（`0017` 模块 docstring 明说） |
| `0020`–`0022` + `0153` | `study_threads` 等 | 学习线程只存指针与确认，不保存内容副本；线程可 seal Objective 版本 |
| `0024` | `note_external_sources` | 笔记 → 外部学习记录的**显式**来源关系表（#116 A3 的缺口在此闭合一部分） |
| `0285` | `objective_unbound_questions` | 未绑定 Objective 的题目归属 |

### 1.3 由 §1 直接推出的 v2 硬约束

1. 新增学习事实表**只能**通过新 migration，不能追加到 `schema.sql`，也不能改已应用步骤（改注释也算破坏性变更）。
2. Observation 的 `source_type`、`resource_kind` 是**合同冻结值**，前端/合同不得扩写。
3. `answer_attempts` 上不得新增「幂等键」「来源」这类传输字段；它们属于侧表（`0014` 已示范）。

---

## §2 v2 对象映射（对象 → 表 → 唯一写入口）

### 2.1 持久化事实对象

| v2 对象 | 表 | 唯一写入口（决策所在） | 关键约束 |
| --- | --- | --- | --- |
| **Activity** | `learning_activities`(+`activity_resources`/`activity_goals`) | `activity_service.start_activity` / `complete_activity`；原语 `activity_repository.*` | 三表禁 DELETE；Activity 不携带能力结论 |
| **ExternalLearningRecord** | `external_learning_records` | `activity_service.record_external_learning`（`external_learning_service` 只是解析前置） | API 恒附 `verification: "not_verified"`，无 `verified` 列 |
| **Observation** | `learning_observations` | `activity_service.record_observation`；原语 `activity_repository.insert_learning_observation` | 一条观察一个资源（复合外键）；修正即追加 |
| **Attempt** | `answer_attempts` | `answer_service.submit_answer_in_connection` → 唯一原语 `insert_answer_attempt` | append-only 事实表；结果列不可改（见 §4） |
| **Attempt 幂等映射** | `answer_attempt_idempotency` | `answer_service` 在同一事务写入 | 不可 UPDATE；attempt 必须属于同一 question |
| **SelfAssessment** | `attempt_self_assessments` | `recall_service.save_self_check` | `no_replace/no_update/no_delete` 三触发器 |
| **Note / NoteRevision** | `notes` / `note_revisions` | `note_service.create_note` / `update_note` / `soft_delete_note` | 正文只在 revision；revision 不可改不可删 |
| **Note 显式来源** | `note_external_sources` | `note_service.set_note_external_source` | 只覆盖「笔记 → 外部学习记录」；`notes` 表仍无 source 列 |
| **产品目标（intent）** | `goals` + `goal_intent_versions` + 计划表 | `goal_intent_service.*` | 当前值 = 最高 `version_no` |
| **密封 Goal/Objective 版本** | `goal_versions` / `objectives` / `objective_versions` | `goal_objective_service.create_goal_version`（经 `api/objectives.py`）与 `study_thread_objective.seal_objective_version`（经 `api/study_threads.py`） | 密封后不可改不可删；两条写入路径并存是**已知张力**（`LEARNING_AGENT_CONTRACT` §1 第 3 条） |
| **ReviewTask（legacy）** | `review_tasks` | 弱点侧**停止生长**：`sync_review_task_evidence_in_connection` 是显式空操作，`reconcile_*` 只读，`legacy_weakness` 写入口返回 409 `LEGACY_WEAKNESS_READ_ONLY`；`legacy_recall` 仍由 `recall_service` 拥有 | 只通过 `source_attempt_id`/`validation_attempt_id` 引用 Attempt，**不拥有** Attempt 写入 |
| **新复习会话** | `review_sessions` + prompts/hints/responses + `review_schedules` | `review_session_service.*` | 会话完成 ≠ 掌握；内容子表 append-only |
| **FSRS 卡片** | `fsrs_cards` / `fsrs_review_history` | `fsrs_card_service.*` | 卡片身份 `objective_version_id` 优先、`learning_unit_id` 回退 |
| **学习线程** | `study_threads` / checkpoints / challenges / receipts | `study_thread_service.*` | 不保存内容副本；每个命令一个事务 |

### 2.2 派生对象（**没有表**，只有可重算函数）

| v2 对象 | 持久化 | 唯一计算入口 |
| --- | --- | --- |
| **Evidence（逐 Attempt 解释）** | **无表** | `evidence_interpretation_service.interpret_attempt` / `evidence_ledger_in_connection` |
| **WarrantedClaimProfile** | **无表** | `evidence_aggregation_service.aggregate_evidence` / `read_claim_profile` |
| **Policy 决策** | 读 basis 后不落库 | `deterministic_policy_service.evaluate_policy` |
| **LearningLoopProjection / GoalProgress** | 无表（只读投影） | `learning_loop_projection_service.read_learning_loop_projection`、`goal_progress_service.read_goal_progress` |

补充：Agent 侧现在另有**服务端**学习上下文解析（`app/services/agent/learning_context.py`），它也是只读派生，
带显式字符预算，见 [REVIEW_OWNERSHIP_2026-11-09.md](REVIEW_OWNERSHIP_2026-11-09.md) §4。

### 2.3 映射必须同时写明的三条语义（原稿结论仍成立）

1. **Activity / Attempt / Observation 之间没有直接外键**：`answer_attempts` 无 `activity_id`；
   `learning_observations` 无 `attempt_id`。唯一跨层引用是 `review_session_responses.observation_id`。
2. **Activity 与 Evidence 不相连**：证据链只读 `answer_attempts` + `questions`；Activity 只被进度投影计数。
3. **同一实体只有一个写入原语**，事件各自校验——不是「只有一个 API 端点」。

---

## §3 「合同不得包含的字段」清单（写了就是伪造事实源）

| 拟写字段 / 对象 | 真实情况 | 合同应怎么写 |
| --- | --- | --- |
| `evidence` / `evidence_ledger` 表、`evidence_score` 列 | 不存在，Evidence 是派生 | 「Evidence = 对 Attempt 的只读解释，v2 不新增表」 |
| `mastery` / `mastery_percent` 列 | 不存在；`schema.sql` 里 `mastery` 只作为 `goal_versions.mode` 的**枚举取值**（`('exam','mastery')`）出现 | 「掌握度不是存储事实，v2 不提供百分比」 |
| `verified` / `verification_status` / `verified_at` 列 | 不存在；`verification: "not_verified"` 是 API 拼出的常量 | 「外部记录永远标 `user_report` + `not_verified`」 |
| `notes.source*` / `note_revisions.source*` / `document_id` | **仍不存在**；来源改为独立关系表 `note_external_sources`（`0024`） | 「笔记正文无来源列；外部来源是关系表，资料/页来源仍不存在」 |
| `notes.revision` | 不存在；只有 `current_revision` | 写 `current_revision` |
| `answer_attempts.activity_id` / `learning_observations.attempt_id` | **不存在**（`schema.sql` 的 `answer_attempts`、`m0002` 的 `learning_observations`） | 「Activity 与 Attempt 无关联；要建立必须新迁移」 |
| `answer_attempts.idempotency_key` 列 | 不存在；幂等在侧表 `answer_attempt_idempotency`（`0014`） | 不要把它写成事实表字段 |
| `learning_observations.score` / `grade` / `construct_family` / `transfer_distance` | 不存在；只有 `hint_used`(0/1) + `method` + `body` + `details_json` | 协助只写 `hint_used`；其余维度只能进 `details_json` |
| `learning_observations.sources_json`（多来源） | 不存在；一条观察一个 `(resource_kind, resource_id)` | 「一条观察一个资源」 |
| `activity.capability` / `activity.evidence_ids` | 不存在 | 「Activity 绝不携带能力结论」 |
| `review_sessions.mastered` / `.score` | 不存在；会话完成 ≠ 掌握 | 只写 `state` |
| `review_session_responses.score` | 不存在 | 判定另存 `review_response_feedback` |
| `intent_binding` 列（任何表） | 不存在；`"intentBinding": "not_bound"` 是投影字面量 | 写「只读投影字段，恒 `not_bound`，来源是 gap」 |
| `objective.priority` 列 | 不存在；优先级是每次决策的上下文函数 | 「无永久 priority 分数」 |
| `goal_intent_versions.source` 当作「学习来源」 | 该列存在，但语义是 **user / migration**（目标从哪来） | 不要与笔记/观察来源混为一谈 |
| 由产品目标自动产出 `goal_versions` | **不存在该写入路径**：产品目标路径不写密封版本；密封版本只由 §2.1 的两条显式路径追加 | 写「两套模型未自动绑定」，并注明两条密封写入路径 |

---

## §4 三条权威事实的落点与最小合同测试

本票要求的「合同测试」不再是原稿 §4.2 的 8 条事实边界用例：那 8 条里有 5 条已经被主线测试覆盖，
剩下的属于新 Issue（见 §6）。**本票只补一条纯静态的文档 + schema 一致性测试**，断言下面三条权威事实
在规范文档与 schema 上都成立，防止「文档说 append-only、schema 已经能改」这类漂移。

| 权威事实 | 规范落点 | schema / 代码落点 |
| --- | --- | --- |
| **ReviewTask 只读兼容** | `docs/ARCHITECTURE_CONTRACT.md` §2.1「Review 域」行 | `review_task_service.py` → `LegacyWeaknessReviewTaskReadOnlyError`（`LEGACY_WEAKNESS_READ_ONLY`）、`sync_review_task_evidence_in_connection` 空操作 |
| **Attempt 与自评 append-only** | `docs/architecture/LEARNING_AGENT_CONTRACT.md` §3 状态转换表（题目可作答 / Attempt 已存在两行） | `schema.sql` → `self_assessments_no_replace/no_update/no_delete`；`m0014` 地图 docstring 声明 `answer_attempts` 是追加式事实表 |
| **笔记与复习内容 append-only 触发器存在** | `docs/ux/STATE_MATRIX.md` §1.2 笔记、§1.5 复习会话 | `m0003` → `note_revisions_no_update/no_delete`、`notes_no_delete`；`m0006` → `review_session_{prompts,hints,responses}_no_update/no_delete`；`m0009` → `review_response_feedback_no_update/no_delete` |

测试文件：`backend/tests/test_contract_learning_fact_boundaries.py`（只读文件与源码，不建库、不跑服务）。

---

## §5 与 #116 / #123 的边界

### 5.1 #116 四条结论的现状复核

| #116 结论 | 本基线复核 | 性质 |
| --- | --- | --- |
| 「Goal `intentBinding` 恒 `not_bound`」 | **仍成立**：`goal_intent_service._strict_model_projection` 硬编码 `"intentBinding": "not_bound"` | 设计决策（诚实空值）；但「无密封版本」这一半已过期——密封版本现在有两条生产写入路径 |
| 「Note 无来源列」 | **部分闭合**：`note_external_sources`（`0024`）是显式来源关系表，只覆盖外部学习记录；资料/页级来源仍缺 | 剩余缺口 |
| 「Activity ↔ Attempt ↔ Evidence 互不相连」 | **仍成立**（§2.3 第 1、2 条） | 缺口（需新迁移，且要先有产品决定） |
| 「ReviewTask / ReviewSession 双轨未合并」 | **收窄**：弱点侧已退役为只读历史（R1-005 方案 D 阶段 1，`docs/DECISIONS.md` 2026-11-13 条），`legacy_recall` 与新会话仍并存 | 产品语义未决（`R1_BACKLOG.yaml` 的 R1-005 仍 `BLOCKED`） |

### 5.2 仍然成立的补充缺口

| 发现 | 证据 | 建议 |
| --- | --- | --- |
| **Activity 域没有前端写入路径** | `frontend/src` 全文无 `/api/activities` 引用 | 合同把「Observation 已实现但无产品写入口」标为集成缺口，不要写成「用户已在记录观察」 |
| **`review_session_responses.observation_id` 不校验活动归属** | `review_session_service.py` 的 `record_response`/`record_feedback` 只校验 observation 存在 | 归 #123 裁决（见该报告 §3） |

原稿 §5.2 第 3 条（`ARCHITECTURE_CONTRACT.md` §2.1 缺笔记域与目标域所有者行）**已在主线修复**：
§2.1 现有「笔记域」「目标与进度域」「活动与观察」「新复习会话」四行。本票不改该文件。

### 5.3 与 #123 的写入边界（不变）

| 领域事实 | 归属 |
| --- | --- |
| `review_tasks` 状态机 / `review_sessions` / `review_schedules` | #123 |
| Activity / Observation / ExternalRecord / Attempt / SelfAssessment / Evidence 派生 / Note 正文 | #122 |
| Goal / Objective 密封版本、DecisionTrace、Policy | 共读；#122 只记录创建入口现状 |

---

## §6 未决与缺口（不属本票范围）

1. 三条事实边界测试中，原稿 G2/G5（新事实表不改变 Claim Profile、活动不升级证据）需要建库属运行时断言，
   本票未做，建议单独立项。
2. `review_session_responses.observation_id` 的归属校验：归 #123。
3. Activity 域的前端写入口：新 Issue，需产品决定。
4. `ARCHITECTURE_CONTRACT.md` §2.1 的两条 `goals` 创建路径张力（`LEARNING_AGENT_CONTRACT` §1 第 3 条）：
   任何合并/互斥都需要 ADR。

---

## §7 本轮真实执行的命令与结果

全部在 worktree `/home/redpoq/code/wt-122-port`（分支 `docs/122-123-contract-port`，基线 `12b77622`）执行；
未改 `backend/app/**`、未动 `data/`、未装依赖、未起服务。

| 命令 | 结果 |
| --- | --- |
| `git show c1c6fa97:docs/reports/ISSUE122_LEARNING_MODEL_V2_CONTRACT.md` | 取到原稿 220 行，逐段比对 main |
| `bash scripts/backend-python.sh -c "from app.storage.migrations import registered, created_tables; ..."` | `28` 个步骤、`54` 张步骤表（原稿为 12 / 42） |
| `grep -rn "CREATE TRIGGER" backend/app/storage/schema.sql backend/app/storage/migrations/*.py` | 得到 §1.2 / §4 的触发器清单 |
| `grep -rn "mastery\|verified\|verification_status\|intent_binding\|priority" backend/app/storage/**` | `mastery` 仅作 `goal_versions.mode` 枚举取值；其余四者零命中 → §3 |
| `grep -rn "api/activities" frontend/src` | 0 命中 → §5.2 |
| `grep -n "observation_id" backend/app/services/review_session_service.py` | 仅存在性校验 → §5.2 |
| `grep -rn "create_goal_version\|seal_objective_version\|create_objective_version" backend/app` | 生产调用方：`api/objectives.py`、`api/study_threads.py` → §0 / §5.1 |
| `grep -n "def sync_review_task_evidence_in_connection" -A 30 backend/app/services/review_task_service.py` | 确认为显式空操作 → §2.1 |
