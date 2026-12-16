# API 契约 / v0.1-alpha

> **文档状态：部分历史契约，非当前完整 API Source of Truth。** 本文件保留有限的后续接口说明，尚未完整同步当前真实上传、资料、LearningUnit、Question、AnswerAttempt 与 WeaknessItem API。不得独立以本文件作为当前接口实现依据。
>
> 当前产品范围见 [`CURRENT_PRODUCT_SCOPE.md`](CURRENT_PRODUCT_SCOPE.md)。当前 API 行为应以 FastAPI 路由和请求/响应模型（[`backend/app/main.py`](../backend/app/main.py)、[`backend/app/api/router.py`](../backend/app/api/router.py)）、相关 service / repository 实现及 API 测试（[`backend/tests`](../backend/tests)）为事实来源。完整 API 契约重建是文档债务，不属于四项 Near-Term 产品需求。

## 0. 当前说明

当前 `main-merge` 已新增两个真实诊断/修复接口：

- `POST /api/documents/{documentId}/reprocess`
- `GET /api/version`

`origin/main@1873074b` 已包含 ReviewTask V1 接口：

- `GET /api/documents/{documentId}/review-tasks`
- `GET /api/review-tasks/{reviewTaskId}`
- `POST /api/review-tasks/{reviewTaskId}/start`
- `POST /api/review-tasks/{reviewTaskId}/complete`

ReviewTask V1 只支持 `review_learning_unit`。状态只允许
`pending → in_progress → awaiting_validation`；不得从 `pending` 跳过开始直接完成，也不得把
`awaiting_validation` 当作已掌握。重复开始 `in_progress` 任务和重复完成
`awaiting_validation` 任务返回当前持久化状态。

列表响应中的每个任务包含 `weaknessItemId`、`documentId`、`learningUnitId`、
`questionId`、`sourceAttemptId`、动作、状态、回看原因、学习单元标题、原文依据和三个时间字段。
任务在失败写事件（`wrong`/`partial` 作答）的同一事务内创建；历史 WeaknessItem 由启动时的幂等 reconcile
补齐；读取列表只读，前置的文档存在性检查与任务列表都使用只读连接，不创建、不改写任何数据，
数据库文件缺失时直接失败而不是隐式建库。数据库唯一约束保证一个 WeaknessItem 只有一个任务。
同一题再次产生错误/部分正确尝试时，WeaknessItem 的最新原因、出处和 `attemptId` 在同一事务内更新，
关联 ReviewTask 的 `sourceAttemptId` 同步指向该最新证据。E1 不定义 `validated`；进入 E2 后，若任务此前
已通过验证，新的普通失败 Attempt 会把同一个长期任务和 WeaknessItem 重开为 `pending`，同时保留验证历史。
重开与创建都是 Review 领域的决策，不是作答领域的副作用：作答域只写 Attempt 与 WeaknessItem 事实并返回
`result`/`attemptId`/`weaknessItemId`，由 Review 领域在同一事务内判定状态（只有 `validated` 翻回 `pending`，
其余状态保留原状态、仅推进 `sourceAttemptId`；`correct`/`unknown` 不改变状态）。作答域不直接写
`review_tasks`。
这些接口不读取 LLM 配置，无 API Key 时仍可使用。

当前功能分支 `feat/review-validation-v1` 增加 E2 接口：

- `GET /api/review-tasks/{reviewTaskId}/validation-question`
- `POST /api/review-tasks/{reviewTaskId}/validate`

所有答题前的 Question 读取（列表、生成结果、下一题与 E2 验证题）都使用 learner-safe 表示：只包含身份/所属单元、题型、固定的 `interactionMode: text`、题干、空 `options` 和难度。不得返回 `answer`、`correctAnswers`、`distractors`、`explanation`、`evaluation`、`sourceRefs` 或可据此推导正确项的内容。`POST /api/questions/{questionId}/answer` 创建 Attempt 成功后才返回 `explanation` 与 `sourceRefs`，供反馈阶段显示。

持久化的 `Question.type`、`interaction_mode` 与 `options` 保持历史兼容，但不等于当前可向学习者交付的交互。所有答题前读取、普通作答与 E2 验证都共用最小 Learner Text Contract：可见题干必须是同一持久化 Question 中完整、自包含且不依赖隐藏选项的原始题干，标准文本答案也必须能在同一 Question 内被证明。**题目只来自模型**：本地规则生成器已按「模型是硬要求」删除（[ADR](decisions/ADR-model-is-required.md)），没有可用模型时 `POST /api/learning-units/{id}/generate-questions` 明确失败而不是造题；交付题统一为 `interactionMode: text` 和空 `options`。模型给出的 judgment 必须使用完整、明确、资料支持且可判断真假的命题，并要求精确输入 `正确` 或 `错误`；名词短语、标题、残句一律在候选校验阶段被拒。历史、损坏或依赖隐藏选项而无法证明契约的题目不会降级或改写为 LearningUnit 通用题干，而是以 `409 QUESTION_TEXT_CONTRACT_UNAVAILABLE` fail closed；不得创建 AnswerAttempt 或更新 ReviewTask。普通训练与 E2 都忽略 `selectedEvidenceKeys`、`selectedOptionKeys`、`selectedChunkIds`、`judgment` 及其他非文本 payload；服务端只判定独立文本，且 option key、evidence key、ChunkId 或 boolean 不得成为正确答案。空文本同样进入共享判定器并记录为 `unknown`。单选题与多选题（`single_choice` / `multiple_choice`）的答案空间就是它自己声明的选项集：文本作答只在**逐字等于某个已声明选项文字**时（只做空白归一，多选一行一个选项）把该选项 key 交给已有的闭集判定（`closed_option_set_v1`），命中正确选项得 `correct`，命中错误选项得 `wrong` 且复用闭集的要点与文案；没有对上任何选项时结果为 `unknown`，`errorReason` 说明「本题的答案是一个选项」并因此不建复习卡；若两个已声明选项的文字只在被归一的空白上不同，同一段文字就不指向唯一选项，同样按没有对上任何选项处理，判定不得随选项声明顺序变化。判断题仍只接受精确的 `正确` / `错误`，选项文字不会替代这条可见的二值标准；依据追溯与回忆题仍按学习者自述文本处理，服务端不判定。

验证题接口只允许 `awaiting_validation`，且只返回精确关联 Question 的 learner-safe 题干、题型、交互模式、选项和难度；不返回 `answer`、`correctAnswers`、`explanation`、`evaluation`、`sourceRefs` 或其他提交前泄题字段。提交接口创建新的 AnswerAttempt，并在同一 SQLite 事务中写入验证历史、更新 WeaknessItem 复习状态和 ReviewTask：正确进入 `validated`，其他结果回到 `pending`。`validated` 只表示本轮验证通过。

提交请求必须包含 8 到 128 字符的 `idempotencyKey`。客户端仅在结果未知时为相同请求内容复用同一 key；编辑答案或 payload 后必须创建新 key。相同任务、相同 key、相同输入重放时返回同一 Attempt 且 `replayed=true`；相同 key 用于不同输入返回 `409 IDEMPOTENCY_KEY_REUSED`。ReviewTask 的 `sourceAttemptId` 和当前 WeaknessItem 的 `attemptId` 都必须指向该任务 `questionId` 的 Attempt；跨 Question 或缺失关联、非 `awaiting_validation` 状态、已 `validated` 任务的新请求均返回明确 `409`，不创建半完成记录。验证链路复用现有规则判分，不生成题目、不读取 API Key、不调用 LLM。

验证接口不返回任何 API Key、token 或 secret。相同 key 的重放响应描述该历史 Attempt；客户端必须在
`replayed=true` 时核对当前 ReviewTask，不能用历史结果覆盖已经进入其他轮次的任务状态。

### 笔记的外部学习来源

| 接口 | 请求与结果 |
| --- | --- |
| `POST /api/notes` | 用户确认后提交 `title`、`bodyMarkdown` 和可选的 `externalRecordId`。带来源时必须提供 `idempotencyKey`。 |
| `PUT /api/notes/{note_id}` | 提交 `expectedRevision`、`idempotencyKey`、标题或正文，可同时提供 `externalRecordId`。 |
| `GET /api/notes/{note_id}` | 保留现有笔记字段，新增 `externalSources`。每项包含 `recordId` 和 `status`，状态为 `available` 或 `missing`。无来源或以 `includeDeleted=true` 查看软删笔记时返回空数组。 |
| `PUT /api/notes/{note_id}/external-sources/{record_id}` | 请求体包含正整数 `expectedRevision`。添加指定来源，笔记或来源不存在时返回 `404 RESOURCE_NOT_FOUND`。 |
| `DELETE /api/notes/{note_id}/external-sources/{record_id}` | 查询参数包含正整数 `expectedRevision`。移除指定引用，已缺失的来源引用也可移除。 |
| `GET /api/external-learning-records/{record_id}` | 读取原文和来源元数据。笔记详情只返回引用。 |

带 `externalRecordId` 的正文保存会在同一个 SQLite 事务内保存版本并追加该引用，已有引用继续保留。省略该字段或发送 `null` 时沿用普通保存语义。来源不存在返回 `404 RESOURCE_NOT_FOUND`，正文版本过期返回 `409 REVISION_CONFLICT`，失败会回滚整次保存。该操作可以在无 Key 环境执行。

保存沿用 `WriteResult`。同键同请求返回 `already_applied` 和当前笔记快照，也保留用户后续做出的解绑或软删。用同一键提交不同内容、版本或来源返回 `409 IDEMPOTENCY_CONFLICT`。客户端通过笔记详情读取当前来源状态。

两个独立关联写接口返回 `recordId` 和 `status`。关系发生变化时为 `applied`，已经是目标状态时为 `already_applied`。服务在写事务内核对笔记当前正文版本，不匹配时返回 `409 REVISION_CONFLICT`。独立关联操作保持正文版本，同一关系上的添加与移除按事务提交顺序生效。软删笔记后拒绝关联写入，原文继续可按 Record ID 读取。

### `POST /api/documents/{documentId}/reprocess`

用途：

- 重新读取 `documents.file_path` 指向的稳定原始文件，并建立新的 content revision
- 只替换当前资料的 `pages`、`chunks` 与 `chunks_fts`；`deletedCounts` 的 `pages` / `chunks` 为实际替换数量，其余保留类别固定为 0（兼容旧响应字段）
- 保留旧 `learning_units / questions / answer_attempts / weakness_items / review_tasks / review_validation_attempts`、追加的自评记录及冻结 Instrument Snapshot；不静默改写旧回答或旧评价
- 旧任务是否仍可执行由各自 revision / frozen-source 合同决定，不等于全部旧任务继续可训练
- 重新生成 `chunks` 与 `learning_units`

成功响应：

```json
{
  "documentId": "doc_xxx",
  "chunksCount": 8,
  "learningUnitsCount": 4,
  "learningUnitTitles": [
    "总体复习策略",
    "图像处理基础"
  ],
  "deletedCounts": {
    "pages": 3,
    "chunks": 8,
    "learningUnits": 0,
    "questions": 0,
    "answerAttempts": 0,
    "weaknessItems": 0,
    "reviewTasks": 0,
    "reviewValidationAttempts": 0
  },
  "retainedCounts": {
    "learningUnits": 4,
    "questions": 4,
    "answerAttempts": 2,
    "weaknessItems": 1,
    "reviewTasks": 1,
    "reviewValidationAttempts": 1
  },
  "contentRevisionId": "revision_xxx",
  "warning": null
}
```

单元标题只取该小节**自身** heading 的文本（不带父级路径、无 `学习单元 NN ·` 前缀、无 `[markdown:N]` 定位符）；同名小节以 `（2）` 作次级区分，定位符只留在 source refs 里。

失败响应：

- `404 DOCUMENT_NOT_FOUND`
- `409 SOURCE_FILE_MISSING`
- `409 CONTENT_REVISION_SUPERSEDED`
- `422 REPROCESS_FAILED`
- `422 NO_CHUNKS`

实现见 [replace_document_content](../backend/app/services/document_ingestion.py) 与
[reprocess_document](../backend/app/services/document_processor.py)。

### `GET /api/version`

用途：

- 确认当前 8010 实际运行的是哪个工作区代码
- 确认当前数据库路径和支持格式

响应示例：

```json
{
  "backendVersion": "0.1-alpha",
  "appModulePath": "D:\\zhifan-wt\\main-merge\\backend\\app\\main.py",
  "backendCwd": "D:\\zhifan-wt\\main-merge\\backend",
  "databasePath": "D:\\zhifan-wt\\main-merge\\data\\index\\zhifan.sqlite3",
  "supportedExtensions": [".pdf", ".md", ".markdown", ".pptx", ".docx"],
  "supportsDocx": true,
  "hasParseDocx": true
}
```

---

### `GET /api/agent/capability`（P0-F，A2 第一阶段已改判据）

用途：

- 让 Agent 面板如实区分「runtime 未装配」/「没有 provider」/「没有选中 provider」/「凭证未配置」/「可用」。
- 返回当前运行时与 provider 状态。读取不会写入数据库或返回凭据。连接结果过期时，触发后台探针。

`credential_configured` 表示不带 `profileId` 的 run 所用 provider 可以认证。
就绪判定与启动均使用 provider 配置的认证规则。

响应示例（运行时未装配、但已迁移出 provider 的形态）：

```json
{
  "runtime_ready": false,
  "profile_ready": true,
  "credential_configured": true,
  "reason": "no_runtime",
  "activeProviderId": "deepseek",
  "selectionReady": true
}
```

字段语义（三个旧字段互相独立，不得合并成一个布尔；两个新字段向后兼容）：

- `runtime_ready`：进程内是否装配了 agent runtime（`services.runtimes` 非空）。为 `false` 时前端不渲染可发送的输入框。
- `profile_ready`：runtime 的候选 provider 视图是否非空（生产环境中即 `agent_providers` 的非空投影）。
- `credential_configured`：**当前可解析 provider 能认证**——其凭据引用存在且文件可读，
  **或** provider 允许无 Key 模式且 `credential_ref IS NULL`。
  引用非空但文件缺失/不可读仍为 `false`；没有可解析 provider 时恒为 `false`。
  这与 `GET /agent/providers` 每行的 `credentialConfigured`（「存了凭据吗」）是两个问题：
  keyless 行后者为 `false`，但该 provider 可用（ADR §4.4）。
- `runtime_state`：`assembling`、`ready` 或 `unavailable`。
  装配在后台进行。客户端读到 `assembling` 时应重读，直到状态变化。
- `reason`：当前主导的阻塞事实，顺序固定为
  `no_runtime` → `no_profile` → `no_active_provider` → `no_credential`，
  全部就绪时为 `null`。
  `no_active_provider` 表示“有多个 provider 但没有选中”，与 `no_credential` 是两件事：
  前者要用户选 provider，后者才要用户填 Key。
- `activeProviderId`：`agent_settings.active_provider_id` 的存储值（用户没选过时为 `null`）。
- `selectionReady`：是否存在可路由的选中项（active 命中候选中，或候选恰好只有一个）。
  为 `false` 时不要提示“填 Key”，应提示“选择当前提供商”。
- `providerConnectivity`：所选 provider 的模型列表探针结果，在探针完成后保留一分钟。
  过期后的第一次读取触发后台探针，该次读取返回 `unknown`。

同一区分也出现在 `POST /api/agent/runs` 的 503 响应体里：`code` 仍是冻结码表内的
`MODEL_NOT_CONFIGURED`（不新增错误码），但会带一个 `reason` 字段
（`no_runtime` / `no_profile` / `no_active_provider`），前端据此给出中文说明，
而不是把后端英文 message 原样显示。

---

### `POST /api/agent/runtime/retry`

请求在后台重新装配运行时。响应为 HTTP 202 和 `{"started": true}`。
装配正在进行或运行时已可用时，响应为 HTTP 202 和 `{"started": false}`。
读取 `GET /api/agent/capability` 查看装配结果。

### 「没有可用模型」的统一错误体（所有 AI 调用方）

出题（`POST /api/learning-units/{learningUnitId}/generate-questions`）、AI 学习任务
（`POST /api/documents/{documentId}/learning-units/{learningUnitId}/ai-tasks`）与资料问答
（`POST /api/documents/{documentId}/ask`）在**没有可用模型**时返回同一个体，由
`app/services/model_access.py` 产出、`app/main.py` 的异常处理器统一发出：

```json
{
  "detail": {
    "code": "MODEL_NOT_CONFIGURED",
    "reason": "no_profile",
    "message": "还没有可用的模型：请到设置的「AI 与模型」添加并选中一个可用的提供商，再回到这里重试。",
    "settingsPath": "/settings?tab=settings-learning"
  }
}
```

- 状态码 503，`code` 是冻结码表内的 `MODEL_NOT_CONFIGURED`（不新增错误码），响应 `detail` 含 `reason`、`message`、`settingsPath`。
- 原因词表由 `app/services/agent/settings_service.py::REASONS` 定义。直接模型调用返回
  `no_profile`、`no_active_provider` 或 `no_credential`。Agent 另可返回 `no_runtime`。
- `model_access.py` 从持久化 provider 行与选中项解析模型和凭据。能认证的所选 provider
  可以供直接模型调用使用，无需装配 Agent runtime。
- 允许无 Key 的 provider 发送与 Agent run 路径相同的固定非密占位符
  （`provider_headers.KEYLESS_AUTH_PLACEHOLDER`，由 `provider_headers.keyless_auth_headers()`
  给出）。设置页的连接探测与 Agent run 必须是同一个值：否则「测试连接通过」与侧栏对话 401 会
  同时成立（#695）。直连调用保留自己的既有投递（`Authorization: Bearer <占位符>`，
  `model_access` + `llm_client`）：它在 #695 之前可用，且把可用路径改成另一个头会让「接受无认证
  头、拒绝占位头」的网关退化，因此不改；该值由测试钉住。需要但缺少 Key、存储引用无效或文件不可读
  时返回 `no_credential`。
- 单选中的既有规则同样适用：只有一个 provider 且未显式选择时用它；多个且未选中是
  `no_active_provider`（不按 id 顺序猜）。
- 旧码值 `AI_DISABLED` / `API_KEY_MISSING` / `PROVIDER_NOT_CONFIGURED` /
  `LLM_NOT_CONFIGURED` 不再产生；前端只在 `src/lib/api-errors.ts` 一处把它们映射到同一个
  可识别错误。`NO_KEY_POINTS` 已随规则生成器删除。
- 模型可用但结果为空时不再有本地兜底：
  - 模型返回的候选全部未通过结构与来源校验 → `422 CANDIDATES_REJECTED`，不写库；
  - 调用失败 / 无上下文 / 解析失败 → `502 LLM_FAILED`，不写库。
- 失败不写库：失败时数据库中该单元的题目数不变（不存在半批题目）。

### Agent 错误状态码补充

`backend/app/api/agent.py::_ERROR_STATUS` 将 `RUN_INTERRUPTED` 映射为 HTTP 409。工具策略拒绝由 `ActionDispatcher` 的 `ToolPolicyDenied` 使用错误码 `tool_not_allowed`，映射为 HTTP 400；该码值保持不变。其 `reason` 来自 `ToolPolicyReason`，表示策略原因：未知工具为 `unknown_tool`，未选中为 `tool_not_selected`，依赖未就绪为 `dependency_not_ready`，缺少策略快照为 `tool_policy_missing`。工具目录拒绝使用 `MODEL_CAPABILITY_UNSUPPORTED`（可带 `reason: unknown_tool` 或 `dependency_not_ready`），同样映射为 HTTP 400（`backend/app/services/agent/action_dispatcher.py::ToolPolicyDenied`、`backend/app/services/agent/tools/spec.py::ToolNotAllowed`）。错误码与策略原因属于不同词表。工具策略拒绝 reason 不写入持久事件；历史记录无需迁移。

### `POST /api/agent/runs` 的 provider 选择（A2 第一阶段）

请求体 `profileId` 可选。选择规则只有一处（`app/services/agent/settings_service.py`）：

1. 显式 `profileId`：覆盖本次 run，**不改变** active；
2. 未传：使用 `agent_settings.active_provider_id`；
3. 未传且 active 为空：候选恰好一个时回退到它（明确规则）；
4. 未传、候选多于一个且 active 为空：**拒绝**，返回 503 `MODEL_NOT_CONFIGURED` +
   `reason: "no_active_provider"`，且不创建 run / conversation、不启动 runtime。

**不得**按 id 字典序或首行兜底（旧实现取 `profiles[0]`）。

### `PUT /api/agent/active-provider`

- 请求体：`{"providerId": "<id>"}`；响应：`{"activeProviderId": "<id>"}`。
- 这是“当前使用哪个 provider”的**唯一写入口**。`PUT` 在写事务内校验 provider 存在
  （未知 id → 404 `RESOURCE_NOT_FOUND`，且不写入任何行）。
- 删除 provider 时由外键 `ON DELETE SET NULL` 清空选中，不额外写；
  创建第一个 provider 时同一事务内把它设为 active（条件 UPDATE，不会抢占已有选择）。
- `GET /api/agent/providers` 的响应新增 `activeProviderId`，设置页据此标记当前项，
  不要从列表顺序推断。

---

### `/api/desktop/config*`（A2 第一阶段：兼容入口，`llm` 段只作迁移源）

`~/.zhifan/config.json` 的 `llm` 段不再被任何请求路径写入，也不再是“已配置”的判据。它只作为
一次性迁移来源与回滚备份保留，**不删不改**（启动期既有的明文 Key 迁移除外）。

- `GET /api/desktop/config`：`llm` 段由统一 provider 配置**投影**（active provider 的
  `provider` / `base_url` / `model` / 凭据可读性）。没有可解析 provider 时回落到
  `provider: "deepseek"` + 空 `base_url` / `model` + `enabled: false` + `has_api_key: false`。
  `last_test_success` / `last_test_message` 恒为 `null`（统一模型不持久化探测结果）。
  `provider` 字段是字符串（provider id 由用户决定，不再限 `deepseek|mimo`）。
- `GET /api/desktop/config/status`：`configured` / `has_api_key` 同上（Provider 侧判据）。
  `state` 只返回 `configured` / `unconfigured`；`connected` / `failed` 不再产生。
- `PUT /api/desktop/config`：请求体带 `llm` 字段（哪怕 `{}`）→ **409**，`detail.code =
  "llm_config_moved"`，`detail.movedTo = "/api/agent/providers"`。仅带 `backend_port`
  时仍可用：只改该值，`llm` 段与未知键保持**逐字节不变**；文件存在但无法解析时
  **拒绝**（409，`detail.code = "desktop_config_unreadable"`），绝不覆盖原文件。
- `PUT /api/desktop/config/llm`：同样 409 `llm_config_moved`（不再写旧存储）。
- `POST /api/desktop/config/test-connection`、`POST /api/desktop/models/fetch`：
  不写任何存储（响应里 `applied` 恒为 `false`）；默认目标改为统一配置里的当前 provider，
  没有可用 provider 时明确返回“尚未配置 Provider”（`success: false`），**不回退**旧 `llm`。
  统一后的探针是 `POST /api/agent/providers/{id}/test`。

---

### `/api/backups`（创建 / 列出 / 查看 / 恢复）

用途：

- `POST /api/backups`：创建一致性备份。请求体为空；先 staging、校验后再原子命名，最后才写账本行，失败会清理已命名产物。
- `GET /api/backups`：只读列出磁盘上的备份，并标注账本状态（`inLedger`）与目录是否还在（`artifactPresent`）；不修复、不补记录。
- `GET /api/backups/{snapshotId}`：只读逐项核对一个备份（清单、每个文件哈希、`integrity_check`、行 ↔ 目录一致性）。
- `POST /api/backups/{snapshotId}/restore`：用指定快照恢复当前数据根（#713 打开）。请求体必须带 `{"confirm": true}`；缺失或 `false` 返回 `400 BACKUP_CONFIRM_REQUIRED`，不改动任何文件或数据库。恢复是独占写动作：有活跃写入进程时返回 `409 BACKUP_WRITER_ACTIVE`，另一个备份/恢复正持有数据根锁时返回 `409 BACKUP_BUSY`；恢复前校验清单、全部哈希、`integrity_check`、行 ↔ 目录一致性、外键与迁移版本，核对有任何问题（`verified=false`：`BACKUP_MISSING_SOURCE` / `BACKUP_UNCOVERED_PATH` / `BACKUP_DRIFT` / `BACKUP_ANCHOR_INVALID` / `BACKUP_UNKNOWN_DATA_ROOT` / `BACKUP_FOREIGN_KEYS`）返回 `422`（`BACKUP_UNVERIFIED`，外键为 `BACKUP_FOREIGN_KEYS`）且数据根不变；恢复中途失败会回滚到恢复前状态（`500 BACKUP_RESTORE_FAILED` / `507 BACKUP_NO_SPACE`，回滚未完成时 `details` 带 `problems` 与 `residue`）。恢复窗口内普通写入被明确拒绝（`409 BACKUP_MAINTENANCE_ACTIVE`）；恢复前打开的可写连接对已被替换的数据库提交也被拒绝（`409 DATABASE_REPLACED`），不存在「写入返回成功但被恢复覆盖」。恢复后 `documents.file_path` 按目标数据根重写，因此旧源目录删除或移走仍可读取资料与附件。

创建成功响应（示例）：

```json
{
  "snapshotId": "backup_20261115T101500_ab12cd34",
  "createdAt": "2026-11-15T10:15:00+00:00",
  "artifactPath": "<数据根>/backups/backup_20261115T101500_ab12cd34",
  "fileCount": 12,
  "totalBytes": 5242880,
  "consistent": true,
  "schemaVersions": ["0001_baseline", "0011_backups"],
  "rejectedLinks": [],
  "missingSourceFiles": [],
  "problems": []
}
```

列出成功响应（示例）：

```json
{
  "backupRoot": "<数据根>/backups",
  "databasePresent": true,
  "backups": [
    {
      "snapshotId": "backup_20261115T101500_ab12cd34",
      "createdAt": "2026-11-15T10:15:00+00:00",
      "formatVersion": 1,
      "fileCount": 12,
      "totalBytes": 5242880,
      "artifactPath": "<数据根>/backups/backup_20261115T101500_ab12cd34",
      "artifactPresent": true,
      "inLedger": true
    }
  ]
}
```

查看成功响应额外带 `verified`、`documents`、`schemaVersions`、`problems`、`rejectedLinks`；`verified` 只有在清单、全部哈希与一致性检查都通过时才为 `true`，核对失败不会改写备份本身。

恢复成功响应（示例）：

```json
{
  "snapshotId": "backup_20261115T101500_ab12cd34",
  "restoredFrom": "<数据根>/backups/backup_20261115T101500_ab12cd34",
  "documents": 2,
  "schemaVersions": ["0001_baseline", "0011_backups"],
  "migratedTo": ["0001_baseline", "0011_backups"],
  "rebasedDocumentPaths": 2,
  "verified": true,
  "problems": []
}
```

`rebasedDocumentPaths` 是按目标数据根重写的 `documents.file_path` 行数；`problems` 是快照本身的核对问题，成功恢复时恒为空（核对有问题的快照会在改动前以 `422 BACKUP_UNVERIFIED` 被拒绝）。

失败响应（`detail` 形如 `{"code": ..., "message": ..., "details": ...}`）：

- 创建：`409 SOURCE_UNAVAILABLE`（数据库不存在）、`409 BACKUP_DRIFT`（备份期间原文件变化）、`500 BACKUP_FAILED`、`500 BACKUP_IO_ERROR`、`507 BACKUP_NO_SPACE`
- 查看：`422 INVALID_BACKUP_ID`、`404 BACKUP_NOT_FOUND`、`422 BACKUP_INVALID`、`422 BACKUP_UNSUPPORTED`、`422 BACKUP_INCONSISTENT`
- 恢复：`400 BACKUP_CONFIRM_REQUIRED`（未显式确认）、`422 INVALID_BACKUP_ID`、`404 BACKUP_NOT_FOUND`、`422 BACKUP_INVALID` / `BACKUP_UNSUPPORTED` / `BACKUP_INCONSISTENT` / `BACKUP_UNVERIFIED` / `BACKUP_FOREIGN_KEYS` / `BACKUP_VERSION_INCOMPATIBLE`、`409 BACKUP_RESTORE_PENDING` / `BACKUP_WRITER_ACTIVE` / `BACKUP_BUSY`、`500 BACKUP_RESTORE_FAILED` / `BACKUP_IO_ERROR`、`507 BACKUP_NO_SPACE`
- 其它写接口（如 `POST /api/notes` 等）：恢复窗口内被拒绝 `409 BACKUP_MAINTENANCE_ACTIVE`；恢复前打开的可写连接在数据库文件被恢复替换后提交被拒绝 `409 DATABASE_REPLACED`（两者都不是成功响应，也不会被恢复静默覆盖）

```json
{
  "detail": {
    "code": "BACKUP_CONFIRM_REQUIRED",
    "message": "恢复会覆盖当前数据，需要显式确认。"
  }
}
```

实现见 [backups API](../backend/app/api/backups.py) 与 [backup_service](../backend/app/services/backup_service.py)。

---

### 自由探索旅程：`/api/objectives*`（#288 P2）

用途：让「提问 → 教练讲解 → 形成能力目标 → 练习 → Evidence」这条旅程通过 HTTP 走通，
**全程不创建 Document、不创建 LearningUnit**。目标与仪器的语义归 #285 / #286，这里只暴露入口；
请求/响应模型见 [`app/models/schemas.py`](../backend/app/models/schemas.py)，规则留在服务层。

| 接口 | 行为 |
| --- | --- |
| `POST /api/objectives` | 从候选创建并密封一个 Objective 版本。请求体对齐 `prepare_objective`：`actionText`、`contentText`、`condition`、`criterion`、可选 `constructFamily`（默认 `retrieval_access`）、`sources`。**`sources: []` 合法**：零素材目标是定义，不是降级的资料范围（`grounding.sourceMode = "no_material"`）。响应与 `GET` 同一表示。 |
| `GET /api/objectives/{objectiveVersionId}` | 复用 `read_objective_version`，含冻结 `grounding` 与派生 `freshness`（零素材时 `freshness.overall = "not_applicable"`）与 `learningUnitBindings`。 |
| `POST /api/objectives/{objectiveVersionId}/instruments` | 为该版本生成并保存一件仪器。请求体 `learningUnitId`（零素材目标必须为 `null`）与 `maxQuestions`（默认 1）。响应只含提交前可交付字段：`id`、`objectiveVersionId`、`learningUnitId`、`type`、`interactionMode`、`stem`、`options`、`difficulty`；**不返回 `answer`、`explanation`、`sourceRefs`**。 |
| `GET /api/objectives/{objectiveVersionId}/evidence` | 复用 `read_evidence_ledger`，返回 `{objectiveVersionId, records}`，每个 Attempt 一条，绝不 latest-wins。 |
| `GET /api/objectives/{objectiveVersionId}/claim-profile` | 复用 `read_claim_profile`，返回 `zhifan_warranted_claim_profile_v1`（#286 的完整形状，本层不改写任何字段）。 |

失败响应（`detail` 形如 `{code, message}`）：

- `404 OBJECTIVE_VERSION_NOT_FOUND`：版本不存在或未密封（五个接口一致，含 instruments）。没有 latest 版本回落。
- `422 INVALID_OBJECTIVE`：候选不合法或资料区间在密封时无法解析。**失败不落库**，`objectives` / `objective_versions` 行数不变。
- `422 no_executable_instrument`：该版本没有可执行的仪器。`reason` 直接取 #286 的理由（例如 `unsupported retrieval task scope`、`coverage_unproven`、`criterion text exceeds the bounded instrument scope`），不返回空成功，也不保存题目。
- `422 instrument_admission_failed`：生成的仪器未通过 #286 准入校验；写事务回滚，未保存任何题目。

没有可执行仪器的版本读 `claim-profile` 仍返回 `200`：`coverageStatus = "unknown"`、
`coverageReasonCodes = ["no_executable_instrument"]`、`requiredDimensions` 为 `null`，
绝不把「没有仪器」写成失败或已掌握。

读端点一律只读：不产生 `provider_calls`、不创建 Attempt、不写任何行。整条零素材旅程的
`documents` / `learning_units` / `provider_calls` 增量为 0，由
[`tests/test_objectives_journey_api.py`](../backend/tests/test_objectives_journey_api.py) 断言。

实现见 [objectives API](../backend/app/api/objectives.py)。前端接线不属于本片。

---

### 教练点评的判定基准：`reviewBasis`（#351、#518）

`POST /api/agent/coach-reviews` 返回的 `reviewBasis`，以及同名字段写进这次 run 的
`coachReview` 运行上下文（由 `app/services/study_thread_coach_review.py` 生成）。它回答
一个问题：**这次点评能不能引用一个正式判定**。三个值互不替代，任何一个都不得用来
顶替另一个：

| 值 | 含义 | 谁产出 |
| --- | --- | --- |
| `judged` | 已有一份随作答保存的正式判定，点评引用它 | 题包作答的回执自带判定；OpenUI 观察记录对应的 Attempt 已提交且结果为 `correct` / `partial` / `wrong` |
| `pending_judgement` | **本该判定，但拿不到判定**：只有观察记录；题面不可判（没有冻结标准、作答没有对上任何选项）；判定被拒 | 观察记录存在、但读不到可引用的判定 |
| `not_judged_by_design` | **按设计不判定**：题目类型声明「没有东西比较这个作答」（`open_discussion`，即开放讨论题），它不计入复习 | `app.models.question_types.counts_toward_review` 判为假，且没有可引用的判定 |

两者的差别是契约，不是措辞：

- `pending_judgement` 表示**还欠一个判定**。按它排待办、提示「换一道标准题确认这一步」
  是成立的，因为这一步确实没有被确认。
- `not_judged_by_design` 表示**判定这件事根本不会发生**。等下去没有意义，也不能说
  「这一步没确认」——没有「确认」这件事。点评的下一步建议因此不承诺任何「补一次确认」，
  只说这是一道开放讨论题、本来就不判定。

常量与集合的唯一所有者是 [`app/services/agent/coach_review.py`](../backend/app/services/agent/coach_review.py)
（`BASIS_JUDGED` / `BASIS_PENDING_JUDGEMENT` / `BASIS_NOT_JUDGED_BY_DESIGN`、
`REVIEW_BASES`）；运行上下文的 marker 只接受这三个值，其它值按「读不懂」丢弃。

前端按同一份三值联合类型解码（`frontend/src/lib/clients/agent.ts` 的
`decodeCoachReviewBasis`）：读到本客户端还不认识的值时降级为 `null`，界面因此不给具体
断言，而不是把未知值当成「待判断」或「已判定」说出去。

证据：`backend/tests/test_coach_review_request.py`（三个基准各自的 HTTP 回执与 marker，
开放讨论题不新写 Attempt、不新写 practice 范围排期）与
`backend/tests/test_coach_practice_binding.py`（开放讨论题不产出「确认这一步」的文案，
普通练习题无判定时仍是 `pending_judgement`）。
