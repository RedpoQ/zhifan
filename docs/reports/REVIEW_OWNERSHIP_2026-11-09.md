# #123 — ReviewTask / ReviewSession / ReviewSchedule 所有权与上下文预算合同

> **本报告核对基线：`12b77622`；与 [ARCHITECTURE_CONTRACT](../ARCHITECTURE_CONTRACT.md) §4/§5 一致。**
> 性质：**报告**，不是规范。复习域的所有权与转换规则以
> `docs/ARCHITECTURE_CONTRACT.md` §2.1/§4.6.1、`docs/ux/STATE_MATRIX.md` §1.4–§1.5、
> `docs/architecture/LEARNING_AGENT_CONTRACT.md` §3 与 `docs/DECISIONS.md` 为准。
>
> 本文件由 archive 分支 `3c098d24` 的同一路径搬迁而来。原稿写于 2026-11-09，基线 `8b16b05`。
> 搬迁时按现状改写了 7 处结论（原稿的观察当时正确，但主线随后做了决定或实现），逐条列在 §0。
> 原稿的 file:line 引用已换成「文件 → 符号」，因为 15 个迁移与非复习域改动让行号全部失效。

---

## §0 搬迁与改写清单（先看这里）

| 原稿位置 | 原结论 | 判定 | 本版改写为 |
| --- | --- | --- | --- |
| §1.1 T1 | 新失败证据创建 `legacy_weakness` 任务 | **过期** | 弱点侧停止生长：`sync_review_task_evidence_in_connection` 是显式空操作（`docs/DECISIONS.md` 2026-11-13） |
| §1.1 T7/T8 | `validated → pending` 重开 | **过期** | `legacy_weakness` 的 start/complete/validate 一律 409 `LEGACY_WEAKNESS_READ_ONLY`；`legacy_recall` 不变 |
| §2 F1/F2 | 「一份事实两列两套规则」 | **变更** | `review_tasks` 冻结后，活的状态只剩 `weakness_items.review_status`（三个写者）；见 §2、§3-C1 |
| §3-C1 | 可观测分歧（两列都在动） | **变更** | 分歧不再由「两列都前进」产生，而是「冻结的旧列被旧深链接读到」；见 §3-C1 |
| §3-C3 | 「4 个决定函数、5 个写入原语」 | **收窄** | 弱点侧入口全部拒绝，剩下 `legacy_recall` 一条可写链路；见 §3-C3 |
| §3-C6 | 三个读接口讲三套复习语言 | **变更** | `/weakness` 已改为读 `weakness-items` 的弱点列表，不再是复习队列；见 §3-C6 |
| §4 全文 | 「信封有定义、无调用链、无预算」 | **过期** | 预算与裁决已落在后端 `app/services/agent/learning_context.py`；原 R0–R7 大部分成为实现事实；见 §4 |
| §5.1 / §5.3 | 「本轮不需要迁移」 | **仍成立** | 只更新版本号口径（29 个版本） |

原稿仍然成立的部分：`review_sessions` / `review_schedules` 的状态机与唯一入口、
内容子表 append-only、门禁覆盖缺口（C8）、Agent 与 UI 视野不对称（C9）、死列（C10）、
以及给 #122 的前置清单（§6，P1–P9）。

---

## §1 三对象状态机

### 1.1 `review_tasks`（legacy，一张表两种形态，弱点侧已冻结）

字段（`backend/app/storage/schema.sql` 的 `review_tasks` 段）：`id`、
`weakness_item_id`（`UNIQUE`、可空 → **形态判别器**：`NOT NULL` = `legacy_weakness`，`NULL` = `legacy_recall`）、
`document_id` / `learning_unit_id` / `question_id` / `source_attempt_id`、
`action_type`（CHECK 只允许 `'review_learning_unit'`）、
`status`（CHECK ∈ `pending` / `in_progress` / `awaiting_validation` / `validated`）、
`created_at` / `started_at` / `action_completed_at`、
`validation_attempt_id` / `validation_count` / `validation_result` / `validated_at`。

**当前允许的写入（这是本票与原点最相关的变化）**：

| 形态 | 写入状态 | 唯一写者 | 拒绝方式 |
| --- | --- | --- | --- |
| `legacy_weakness`（`weakness_item_id IS NOT NULL`） | **只读历史** | 无 | `review_task_service.LegacyWeaknessReviewTaskReadOnlyError` → API 409 `LEGACY_WEAKNESS_READ_ONLY`；同键同载荷的验证重放仍返回已记录结果，异载荷冲突 |
| `legacy_recall`（`weakness_item_id IS NULL`） | 可写，由回忆链路拥有 | `recall_service.start_review` / `submit_recall` → 原语 `insert_recall_review_task` / `update_recall_review_task_completed` | 只写 `awaiting_validation` + `validation_result='unknown'` |

仍然成立的转换（`legacy_recall` 与历史行的只读语义）：

| # | 转换 | 唯一写入口 | 触发者 |
| --- | --- | --- | --- |
| T2 | ∅ → `in_progress`（recall 形态） | `recall_service.start_review` → `repositories.insert_recall_review_task` | 复习开始 |
| T3 | `pending` → `in_progress` | `review_task_service.start_review_task`（`WHERE status = 'pending'`） | `POST /api/review-tasks/{id}/start` |
| T4 | `in_progress` → `awaiting_validation` | `complete_review_task_action` | `POST /api/review-tasks/{id}/complete` |
| T5 | `awaiting_validation` → `validated` / `pending` | `review_validation_service._submission_status` + `update_review_task_validation`（守卫 `WHERE status = expected`） | `POST /api/review-tasks/{id}/validate` |
| T6 | recall 收尾：写 `status='awaiting_validation'`、`validation_result='unknown'`、`validated_at=now`、`validation_count=1` | `recall_service.submit_recall` | 回忆提交 |

失效的转换（本基线不再发生）：

- **T1（新失败证据创建 weakness 形态任务）**：`ensure_review_task_for_weakness_in_connection`、
  `get_or_create_review_task` 已改只读；`reconcile_*` 恒 `created=0` 且不再于启动期调用。
- **T7/T8（`validated → pending` 重开，或只推进 `source_attempt_id`）**：
  `sync_review_task_evidence_in_connection` 保留为显式空操作（`reason="legacy_weakness_retired"`），
  让两个调用点把「队列已退役」写在原来写入的位置，而不是悄悄少一步。

仍然成立的限制：没有路径把 recall 形态写成 `validated`，也没有路径给 recall 形态补 `weakness_item_id`；
`review_tasks` 上**没有** append-only 触发器，历史不可删只靠「没有 DELETE 写入点 + FK」。

### 1.2 `review_sessions`（+ 内容子表）—— 原稿结论全部仍成立

主表（`m0006_review_sessions.py`）：`scope_kind` + `scope_json`（判别联合 `concept` / `note` /
`resource_section` / `capability` / `phase`）、`state`（`prepared` / `active` / `completed` / `abandoned`）、
`revision`（每次转换 +1，全部带 `expectedRevision` 守卫）、可选 `activity_id`、`started_at` / `ended_at`
（与 state 由表级 CHECK 绑定）、`idempotency_key` / `request_fingerprint`（同 key 同指纹 → `already_applied`；
同 key 异指纹 → 409）。

| 当前 | 目标 | 唯一入口 | 守卫 |
| --- | --- | --- | --- |
| `prepared` | `active` | `review_session_service.activate_session` → `review_session_repository.transition_session` | 只允许 `from_state='prepared'` + `revision` 匹配，否则 409 `REVISION_CONFLICT` |
| `active` | `completed` | `close_session`（**不代表验证或掌握**） | 同上 |
| `active` / `prepared` | `abandoned` | 同上 | 同上 |
| `completed` / `abandoned` | 终态 | — | `_require_editable` 拒绝再写内容 |

内容子表全部 append-only，触发器在 `m0006` / `m0009`：`review_session_prompts`、`review_session_hints`、
`review_session_responses`（`self_assessment` 3 值、`source_type` 3 值、`observation_id` 必须存在）、
`review_response_feedback`、`review_teaching_segments`（会话必须 `active`，同时只允许一个 `open`）。
`mastery` / `capabilityConclusion` 在会话载荷里是**显式 null**，不是缺省。

### 1.3 `review_schedules` 与 FSRS 卡片（两个排期概念，互不相干）

`review_schedules`（`m0006`）：`id`、`session_id`（可空）、`scope_kind`+`scope_json`（可空）、
`due_at`（可空 = 未知）、`state`、`reason`、`evidence_json`、`revision`、`dedupe_key`+`request_fingerprint`。
状态机在 `review_session_service.SCHEDULE_TRANSITIONS`：`scheduled ⇄ deferred`、
`scheduled|deferred → ignored|reviewed`、`ignored → scheduled`、`reviewed` 为终态。
写入守卫在 `review_session_repository`（`UPDATE ... WHERE id = ? AND revision = ?`，行数 0 → 409）。
`due_at` 未知时保持 NULL，列表把未知排最后，不是「最差」。

**新增**：`fsrs_cards` / `fsrs_review_history`（`0017`，身份规则在 `0289`）是**独立**的卡片与四级训练评分历史，
`0017` 模块 docstring 明说「与 legacy 复习排期表没有关系」。合同不得把两者合并，也不得用 FSRS 状态回答
「本次复习是否掌握」。

---

## §2 所有权矩阵（本基线）

| # | 领域事实 | 存储位置 | 唯一写者 | 现状判定 |
| --- | --- | --- | --- | --- |
| F1 | 「这个未掌握点该复习了」（旧队列） | `review_tasks.status` | 弱点侧**无写者**（只读历史）；recall 形态由 `recall_service` 写 | 单一写者已退化为「只读 + recall 一条可写」 |
| F2 | 「该未掌握点复习到哪一步」（活状态） | `weakness_items.review_status` | `weakness_write_service`（新建时 `pending`）、`answer_service`、`review_validation_service` | **同一事实三个写者、两套规则**（§3-C1） |
| F3 | 「这次复习活动」 | `review_sessions.state` | `review_session_service`（activate/close） | 单一所有者 |
| F4 | 问了什么 / 提示了什么 / 答了什么 | `review_session_prompts` / `_hints` / `_responses` | `review_session_service.record_*` | 单一所有者 + 表级 append-only |
| F5 | 自评 vs 模型判定 | `review_session_responses.self_assessment` / `review_response_feedback.source_type+verdict` | `record_response` / `record_feedback` | 有意拆成两条事实，未合并 |
| F6 | 「本轮验证结果」 | `review_tasks.validation_*` + `review_validation_attempts` | `review_validation_service.submit_review_validation`（弱点侧入口现被拒） | 写入收窄为历史记录 |
| F7 | recall 形态的「已提交但未判定」 | `review_tasks.validated_at` + `review_validation_attempts.result='unknown'` | `recall_service.submit_recall` | 单一写者，字段语义偏（§3-C4） |
| F8 | 「何时再检查」 | `review_schedules.state` + `due_at` | `review_session_service`（§1.3） | 单一所有者 |
| F9 | 「本次复习是否等于掌握」 | 不存在 | — | 恒为 `null`，无字段可写 |
| F10 | Agent 能看到的复习上下文 | 仅 `review_tasks`（legacy 只读投影） | — | `review_queue` 工具只读 legacy，看不到 sessions/schedules |
| F11 | 「下次该练哪张卡」 | `fsrs_cards` + `fsrs_review_history` | `fsrs_card_service` | 与 F8 是**两个**排期概念，不得互相推导 |

---

## §3 冲突与双轨清单（逐条按现状复核）

### C1 复习状态：仍是一份事实两列，但形态变了 —— **仍成立，结论已改写**

- **现象（原稿）**：`review_tasks.status` 只在 `validated` 时翻，`weakness_items.review_status` 被无条件置
  `pending`，两个页面对同一条记录显示不同阶段。
- **现状**：`review_tasks` 弱点侧冻结，不再前进；`review_status` 有三个写者
  （`weakness_write_service`、`answer_service`、`review_validation_service`），是唯一还在动的一列。
  原稿「可观测分歧」的成因（两列各自前进）因此消失，**新的风险**是相反方向：旧的 `legacy_weakness`
  行会永久停在 `validated`/`awaiting_validation`，而 `review_status` 已经回到 `pending`。
  带 `reviewTaskId` 的旧深链接显示为历史只读视图（`409 LEGACY_WEAKNESS_READ_ONLY`），
  所以 UI 不会把它当活队列。
- **结论**：`review_status` 现在是弱点域唯一活状态，`review_tasks.status` 是历史事实。
  任何新读者都不得用 `review_tasks.status` 判断「现在要不要复习」。

### C2 旧任务与新会话之间没有任何绑定（双轨仍未合并）—— **仍成立**

`review_sessions` 没有 `review_task_id`，`review_tasks` 没有 `session_id`；`m0006` 的模块 docstring 明说不
ALTER/UPDATE/回填 legacy；`review_task_service` / `recall_service` 全文不含 `review_session` 引用。
建议仍是：保持双轨（与 `docs/DECISIONS.md` 2026-11-05 条一致），在 `R1_BACKLOG.yaml` 的 R1-005 解封前，
禁止「旧任务 → 新会话」写接口（当前也确实没有）。

### C3 `review_tasks.status` 的多入口 —— **已收窄**

原稿列出的 4 个决定函数（`reconcile_decision`、`start/complete`、`review_validation_service._submission_status`、
`recall_service` 收尾）中，弱点侧三个已不可达（409），只剩 recall 收尾与历史行的只读渲染。
每个原语仍自带 `WHERE status = <expected>` 与 `ReviewTaskTransitionError`。
结论：`ARCHITECTURE_CONTRACT` §4.6.1 的「一列多入口」争议在复习域已随退役收窄，不需要单独立项重构。

### C4 recall 形态把「未判定」写进 `validated_at` —— **仍成立**

`update_recall_review_task_completed` 一次写入 `status='awaiting_validation'`、`validation_result='unknown'`、
`validated_at=now`、`validation_count=1`。合同层面把 `validated_at` 钉为「本轮验证 Attempt 的时间戳」，
判定只看 `status` + `validation_result`；不要新增第五个结论字段。

### C5 安排表缺少「复习真的发生了」的自动翻转 —— **仍成立**

`reviewed` 只能由客户端显式 `POST /api/review-schedules/{id}` 写入；`close_session` 不触碰任何 schedule
（`review_session_service.close_session` 只做会话转换）。后果与建议同原稿：结束一次复习后建议仍是
`scheduled`；在「谁决定 reviewed」写进合同前，UI 不得把 schedule 状态当复习进度。
新增一条边界：FSRS 的到期队列**不得**回填 `review_schedules`，反之亦然。

### C6 三个读接口讲三套复习语言 —— **已收窄为一个活读模型**

- `/weakness` 已从「复习队列」改为「弱点」列表：读 `weakness-items`，卡片只提供「回看对应单元」，
  跳转不带 `reviewTaskId`。
- `/api/review/legacy-tasks` 继续提供 `legacyStatus` + `verification` 的只读投影（`legacy_review_adapter`，
  `mastery: null`、`scope: "this_round"`、`scopeCurrent`）。
- `review_tasks` 的直接读接口仍在，但只对历史行有内容。

结论：**复习队列的唯一读模型是 legacy 投影 + 弱点列表**，不得新增第四个读接口。

### C7 `start_review_task` 的不可达分支 —— **仍然存在，优先级降到最低**

`review_task_service.start_review_task` 第二条判断里的 `AWAITING_VALIDATION` 不可达。
行为正确，属可读性缺陷；弱点侧冻结后该函数只服务历史行，清理时随手改即可。

### C8 门禁覆盖缺口：G3 只保护 `review_tasks` —— **仍成立**

`backend/tests/test_architecture_gate_review_sql.py` 的检测器只匹配 `review_tasks` 的写语句；
`review_sessions` / `review_schedules` / `review_response_feedback` 不在任何门禁里，
`architecture_baseline.json` 的 G3 为空。当前 `backend/app/services/**` 对这些表的裸写为 0，守法靠约定与 review。
建议仍是扩表名集合，但那是治理门禁变更（改动放行条件），属高风险，不在本票授权内。

### C9 Agent 与 UI 看到的复习世界不同 —— **仍成立**

Agent 工具目录里复习只有 `review_queue` → `list_review_tasks_for_document`（`app/services/agent/tools/reads.py`），
读 `review_tasks` 的只读投影；sessions / schedules / FSRS 卡片对 Agent 不可见。
Agent 侧上下文接线（§4）若绕过白名单，这个不对称会直接把双轨带进提示词。

### C10 `weakness_items.review_count` / `last_reviewed_at` 是死列 —— **仍成立**

全仓唯一出现处是 `repositories.insert_weakness_item` 的固定值（`0` / `NULL`），无 UPDATE。
真正的次数在 `review_tasks.validation_count` 与 `review_validation_attempts` 行数里。
合同声明这两列保留但无读者（删除需新迁移号）。

---

## §4 上下文预算 —— 原稿的规则已实现为代码（本节整体改写）

原稿 §4.1 的结论是「信封有定义、无调用链、无预算」。**该结论已过期**。本基线的事实：

| 事实 | 证据 |
| --- | --- |
| 预算与裁决在**后端**，不在前端 | `app/services/agent/learning_context.py`：模块 docstring 声明它拥有「which / how much / preview-send binding」三件事 |
| 客户端**只发稳定 id**，不发正文 | `frontend/src/lib/agent/session-store.ts` 的 `contextPayload()` 只拼 `goalId` / `documentId` / `learningUnitId` / `studyThreadId` 与预览 stamp |
| 素材由 owner 读取，客户端不能注入 | `resolve_learning_context` 经 `document_reading.read_learning_unit` 与 `goal_intent_service` 读取 |
| 预算是一组**显式字符常量**，不是伪造的 token 窗口 | `MAX_MATERIAL_CHARS=1200`、`MAX_GOAL_DESCRIPTION_CHARS=800`、`MAX_SNAPSHOT_*_CHARS`、`MAX_THREAD_NOTE_CHARS=2400`、`MAX_THREAD_CHECKPOINTS=4` 等；模块原话是「this adapter has no measured context limit for the routed model」 |
| 截断是可见的 | 素材保头部；线程笔记保头部**与**尾部，中间写明省略字符数；`truncated` 上报并写进提示词 |
| 预览与发送必须同字节 | 每次上下文携带 stamp（`goalIntentVersionNo`、`contentRevisionId`、`materialFingerprint`）；stamp 不匹配 → `STALE_CONTEXT` |
| 唯一例外是线程绑定 | 线程 stamp 前向移动则采纳（线程 owner 自己推进 revision）；倒退/非整数/换身份仍 `STALE_CONTEXT`/`REVISION_CONFLICT` |
| 前端 `ContextComposer` 仍未挂载 | 只在 `WorkspaceHost.tsx` 的注释里被提到 |

原稿 R0–R7 的去向：

| 原规则 | 现状 |
| --- | --- |
| R0 信封只带引用不带正文 | **已实现**：客户端只发 id + stamp |
| R1 `target` 至多 1 个 | **已实现**：`goalId` / `documentId`+`learningUnitId` / `studyThreadId` 三选一，形状不合法直接拒绝 |
| R2 `relatedRefs` ≤ 8 条 | **被取代**：`relatedRefs` 不再进请求；上下文由服务端按选择解析 |
| R3 `selection.text` ≤ 2000 字符 | **被取代**：客户端已不发送选区文本，没有可截断的自由文本字段 |
| R4 `input` `max_length` | 仍在 API 校验层，形状不变 |
| R5 单请求总预算 | **被取代**：改为按片段（素材/目标/快照/线程）分别设上限 + `MAX_THREAD_CHECKPOINTS` 条数上限 |
| R6 纳白名单，明确排除 mastery/正确率/事件历史 | **已实现**：快照类预算只覆盖目标文本、判断、笔记、复习片段、弱点片段，条数上限 `MAX_SNAPSHOT_ITEMS=5`；不含任何掌握度派生值 |
| R7 预算是纯函数 | **部分成立**：解析函数读库（它必须读素材），但预算应用本身是定长切片，不调模型 |
| 唯一裁剪者 = 后端 API 边界 | **已实现**：裁决点在 `api/agent.py` 的 `create_run` 之前 |

结论：本节不再给「待接线规则」，只保留两条仍然有效的禁令——

1. 不得把笔记正文、资料全文、阅读块或工具结果塞进 `context`；要引用正文只能给稳定 id + revision，
   由后端按需读取。
2. 不得在这里新增领域状态：预算结果只留在 run 的 `context` JSON 里，不得写进 `review_sessions.scope_json` /
   `review_schedules.evidence_json`，也不得为了通过校验去改 `expectedRevision`。

---

## §5 迁移与兼容结论

### 5.1 结论：仍然**不需要**迁移

1. 旧数据继续有效且可读：`legacy_weakness` 行与 `legacy_recall` 行都有唯一读者路径（§2 F1）；
   `m0006` 的「不 ALTER、不 UPDATE、不回填」仍然成立。
2. 迁移等于发明语义：`completed` 与 `validated` 之间没有定义映射；R1-005 仍是 `BLOCKED`
   （`docs/architecture/R1_BACKLOG.yaml`），`validated` 的长期展示方式属阶段 3。
3. 迁移窗口高度受限：DDL/回填只能发生在启动期，每个步骤在单一 `BEGIN IMMEDIATE` 内、带
   `PRAGMA foreign_key_check`、账本带源码 checksum；改已应用步骤（哪怕注释）会**拒绝启动**。
4. 读路径不得写库是硬约束，当前成立：所有 legacy/会话读函数都用只读连接，
   启动期唯一的幂等修复（`reconcile_all_review_tasks`）已改为只读。

### 5.2 legacy 数据的共存规则（已成立的现状，未变）

| 规则 | 事实 |
| --- | --- |
| 旧任务永不自动变成新会话 | 无写接口（§3-C2） |
| 新会话永不改旧任务 | `test_legacy_review_projection.py` 的「完成会话不写 legacy 表」用例通过 |
| 旧任务身份稳定 | `identity.reviewTaskId = review_tasks.id`，无影子 ID |
| 旧 `validated` 只代表「本轮验证通过」 | `legacy_review_adapter` → `scope: "this_round"`、`mastery: null` |
| recall 形态的 `unknown` 原样透出 | `verification.result = row['validation_result']` |
| 过期 revision 的旧任务仍可读但标记 | `scopeCurrent` + `list_current_review_tasks` 过滤 |

### 5.3 如果将来真的要合并（不在本票授权内），硬约束

1. 必须新增迁移号（不能改 `m0006` / `m0009`）；只许启动期执行；失败即拒绝启动。
2. 不许「复制状态到第二列」：那会制造 C1 的同构问题。
3. 必须先有产品决定（R1-005 解封）+ ADR，并同时定义 `completed ↔ validated` 与 `due_at` 的语义。
4. 读取路径仍不得写库；迁移完成前后的两版代码必须都能读同一份数据（或明确拒绝启动，而不是静默降级）。

---

## §6 给 #122 的前置清单（原稿 P1–P9，逐条按现状复核）

| # | 前置语义 | 现状 | 对 #122 的要求 |
| --- | --- | --- | --- |
| P1 | `review_sessions.state='completed'` 只表示活动结束，`mastery` 恒 null | 未变 | 把复习会话排除在 Evidence / 掌握来源之外 |
| P2 | 复习域与事实域的唯一合法连接是 `review_session_responses.observation_id` | 未变；`record_response` 仍只校验 observation 存在，**不校验活动归属** | 不得在 review 表里加第二列「证据」 |
| P3 | prompts/hints/responses append-only 由触发器保证 | 未变 | 把「追加而非改写」写成 v2 不变量 |
| P4 | `review_tasks` 是 legacy 单表双形态 | **加强**：弱点侧已冻结为只读，写入返回 409 | 把 `review_tasks` 列为 legacy-only，v2 事实不得落在其中 |
| P5 | `weakness_items.review_status` 是 C1 的重复事实 | **变更**：它现在是弱点域唯一活状态，`review_tasks.status` 冻结 | 若要引用「现在是否待复习」，引用 `review_status`；引用「本轮验证过」才引用 `review_tasks.status`，并标注 C1 |
| P6 | `review_validation_attempts` 是复习域表，recall 形态故意写 `result='unknown'` | 未变 | 不得当「正确性证据源」，不得用 `validated_at` 判「已判定」 |
| P7 | 复习 scope 的 revision 是调用方断言 | 未变 | Revision 的权威来源在 v2 侧；复习侧不得再造一份真值 |
| P8 | `due_at` 未知 = NULL，且不做掌握推断 | 未变 | 保持「到期 ≠ 掌握」 |
| P9 | 迁移账本 checksum 使已应用迁移不可变 | 未变（现 29 个版本） | v2 的 DDL 走新迁移号、只在启动期执行 |

两条边界提醒（来自本报告的实测，不是推测）：

- L1：分析/弱点页面读 `weakness_items.review_status`，v2 若引入「更准的状态」必须同时处理这个消费者。
- L2：Agent 目前只能读 legacy 队列（§3-C9），v2 上下文接线若绕过 §4 的白名单，双轨会直接进提示词。

---

## §7 本轮真实执行的命令与结果

全部在 worktree `/home/redpoq/code/wt-122-port`（分支 `docs/122-123-contract-port`，基线 `12b77622`）执行；
未改 `backend/app/**`、未改 `frontend/**`、未动 `data/`、未装依赖、未起服务。

| # | 命令 | 结果 |
| --- | --- | --- |
| 1 | `git show 3c098d24:docs/reports/REVIEW_OWNERSHIP_2026-11-09.md` | 取到原稿 337 行，逐段比对 main |
| 2 | `grep -n "def sync_review_task_evidence_in_connection" -A 30 backend/app/services/review_task_service.py` | 确认为显式空操作（`legacy_weakness_retired`） |
| 3 | `grep -rn "CREATE TRIGGER" backend/app/storage/schema.sql backend/app/storage/migrations/*.py` | 复习与笔记的 append-only 触发器清单 |
| 4 | `grep -rn "update_weakness_review_status" backend/app` | 三个写者：`answer_service`、`weakness_write_service`、`review_validation_service` |
| 5 | `grep -n "SCHEDULE_TRANSITIONS" -A 6 backend/app/services/review_session_service.py` | 状态机与终态确认；`close_session` 不触碰 schedule（C5） |
| 6 | `grep -rn "review_queue" backend/app` | 工具仍在（`agent/tools/reads.py`），只读 legacy 队列（C9） |
| 7 | `grep -rn "review_count\|last_reviewed_at" backend/app` | 仅 insert 固定值 → C10 死列 |
| 8 | `grep -n "mastery\|scopeCurrent\|this_round" backend/app/services/legacy_review_adapter.py` | `mastery: null`、`scope: this_round`、`capabilityConclusion: null` |
| 9 | `sed -n '1,40p' backend/app/services/agent/learning_context.py` + `grep MAX_ backend/app/services/agent/learning_context.py` | §4 的预算事实（字符常量、stamp、`STALE_CONTEXT`） |
| 10 | `grep -n "contextPayload" -A 16 frontend/src/lib/agent/session-store.ts` | 客户端只发稳定 id + stamp |
| 11 | `grep -rn "ContextComposer" frontend/src` | 仍未挂载，仅注释引用 |
| 12 | `grep -n "R1-005" -A 6 docs/architecture/R1_BACKLOG.yaml` | 状态仍 `BLOCKED` |
