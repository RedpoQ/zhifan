# API 契约 / v0.1-alpha

> **文档状态：部分历史契约，非当前完整 API Source of Truth。** 本文件保留早期 mock API 记录和有限的后续接口说明，尚未完整同步当前真实上传、资料、LearningUnit、Question、AnswerAttempt 与 WeaknessItem API。不得独立以本文件作为当前接口实现依据。
>
> 当前产品范围见 [`CURRENT_PRODUCT_SCOPE.md`](CURRENT_PRODUCT_SCOPE.md)。当前 API 行为应以 FastAPI 路由和请求/响应模型（[`backend/app/main.py`](../backend/app/main.py)、[`backend/app/api/router.py`](../backend/app/api/router.py)）、相关 service / repository 实现及 API 测试（[`backend/tests`](../backend/tests)）为事实来源。完整 API 契约重建是文档债务，不属于四项 Near-Term 产品需求。

## 0. 当前说明

本文件前半部分仍保留早期 mock API 记录，供历史对照。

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

持久化的 `Question.type`、`interaction_mode` 与 `options` 保持历史兼容，但不等于当前可向学习者交付的交互。所有答题前读取、普通作答与 E2 验证都共用最小 Learner Text Contract：可见题干必须是同一持久化 Question 中完整、自包含且不依赖隐藏选项的原始题干，标准文本答案也必须能在同一 Question 内被证明。当前规则生成器没有结构化选项的放行路径；可交付题统一为 `interactionMode: text` 和空 `options`。新规则 judgment 必须使用完整、明确、资料支持且可判断真假的命题，并要求精确输入 `正确` 或 `错误`；名词短语、标题、残句和虚构 fallback 不生成 judgment。历史、损坏或依赖隐藏选项而无法证明契约的题目不会降级或改写为 LearningUnit 通用题干，而是以 `409 QUESTION_TEXT_CONTRACT_UNAVAILABLE` fail closed；不得创建 AnswerAttempt 或更新 ReviewTask。普通训练与 E2 都忽略 `selectedEvidenceKeys`、`selectedOptionKeys`、`selectedChunkIds`、`judgment` 及其他非文本 payload；服务端只判定独立文本，且 option key、evidence key、ChunkId 或 boolean 不得成为正确答案。空文本同样进入共享判定器并记录为 `unknown`。

验证题接口只允许 `awaiting_validation`，且只返回精确关联 Question 的 learner-safe 题干、题型、交互模式、选项和难度；不返回 `answer`、`correctAnswers`、`explanation`、`evaluation`、`sourceRefs` 或其他提交前泄题字段。提交接口创建新的 AnswerAttempt，并在同一 SQLite 事务中写入验证历史、更新 WeaknessItem 复习状态和 ReviewTask：正确进入 `validated`，其他结果回到 `pending`。`validated` 只表示本轮验证通过。

提交请求必须包含 8 到 128 字符的 `idempotencyKey`。客户端仅在结果未知时为相同请求内容复用同一 key；编辑答案或 payload 后必须创建新 key。相同任务、相同 key、相同输入重放时返回同一 Attempt 且 `replayed=true`；相同 key 用于不同输入返回 `409 IDEMPOTENCY_KEY_REUSED`。ReviewTask 的 `sourceAttemptId` 和当前 WeaknessItem 的 `attemptId` 都必须指向该任务 `questionId` 的 Attempt；跨 Question 或缺失关联、非 `awaiting_validation` 状态、已 `validated` 任务的新请求均返回明确 `409`，不创建半完成记录。验证链路复用现有规则判分，不生成题目、不读取 API Key、不调用 LLM。

验证接口不返回任何 API Key、token 或 secret。相同 key 的重放响应描述该历史 Attempt；客户端必须在
`replayed=true` 时核对当前 ReviewTask，不能用历史结果覆盖已经进入其他轮次的任务状态。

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
    "学习单元 01 · 总体复习策略",
    "学习单元 02 · 图像处理基础"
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

### `GET /api/agent/capability`（P0-F）

用途：

- 让 Agent 面板如实区分「runtime 未装配」/「凭证未配置」/「可用」；旧判据只看 `GET /api/desktop/config/status` 的 `configured`（等于“有没有存 Key”），
  于是所有存了 Key 的用户都被显示成已就绪，而 `POST /api/agent/runs` 实际恒返回 `503 MODEL_NOT_CONFIGURED`。
- 只读、无副作用：不创建 run / conversation / 任何行，不读取凭证，只回答“这个构建能做什么”。

响应示例（本次构建的真实形态：有三个事实，运行时为空注册表）：

```json
{
  "runtime_ready": false,
  "profile_ready": false,
  "credential_configured": true,
  "reason": "no_runtime"
}
```

字段语义（三者互相独立，不得合并成一个布尔）：

- `runtime_ready`：进程内是否装配了 agent runtime（`services.runtimes` 非空）。为 `false` 时前端不渲染可发送的输入框。
- `profile_ready`：是否存在 Provider profile（`services.profiles` 非空）。
- `credential_configured`：是否存有凭证，与 `/api/desktop/config/status` 的 `configured` 同一判据。
- `reason`：当前主导的阻塞事实，`no_runtime` / `no_profile` / `no_credential`，全部就绪时为 `null`。

同一区分也出现在 `POST /api/agent/runs` 的 503 响应体里：`code` 仍是冻结码表内的
`MODEL_NOT_CONFIGURED`（不新增错误码），但会带一个 `reason` 字段（`no_runtime` 或 `no_profile`），
前端据此给出中文说明，而不是把后端英文 message 原样显示。

---

# API 契约 / v0.1-alpha mock API

## 1. 当前阶段

当前只做 mock API。

所有接口返回静态 JSON，用于替代前端本地 mock 文件，便于下一阶段切换到 FastAPI mock API。

## 2. 接口列表

- `GET /health`
- `GET /api/documents/current`
- `GET /api/sources/mock`
- `GET /api/qa/mock`
- `GET /api/quiz/mock`
- `GET /api/wrong-questions/mock`
- `GET /api/wrong-questions/{wrong_question_id}`
- `GET /api/settings/mock`

## 3. 返回字段

### `GET /health`

```json
{
  "status": "ok",
  "service": "zhifan-backend",
  "version": "0.1-alpha"
}
```

### `GET /api/documents/current`

```json
{
  "id": "doc-001",
  "title": "深度学习导论.pdf",
  "totalPages": 64,
  "parsedPages": 12,
  "chunkCount": 48,
  "status": "processing"
}
```

### `GET /api/sources/mock`

```json
[
  {
    "id": "source-001",
    "documentTitle": "深度学习入门：基于 Python 的理论与实现.pdf",
    "page": 87,
    "section": "第四章 神经网络的学习",
    "excerpt": "神经网络的学习中的“指标”称为损失函数（loss function）。这个损失函数可以使用任意函数，但一般用均方误差和交叉熵误差等。"
  }
]
```

### `GET /api/qa/mock`

```json
{
  "question": "请基于《深度学习入门：基于 Python 的理论与实现》第四章的内容，解释一下什么是损失函数，并举例说明。",
  "answer": "在神经网络的学习中，损失函数是衡量当前模型输出与监督数据之间偏差程度的指标，用来判断网络表现是否还需要继续优化。",
  "citationIds": ["source-001", "source-002"]
}
```

### `GET /api/quiz/mock`

```json
{
  "id": "quiz-001",
  "title": "当前测验：认知负荷理论",
  "description": "测试你对多媒体学习原则的理解。",
  "progressText": "第 1 / 5 题",
  "question": "根据斯威勒的认知负荷理论，以下哪种负荷是由学习材料本身的固有复杂性引起的，且在不改变学习目标的情况下无法直接降低？",
  "options": [
    { "key": "A", "text": "外在认知负荷" },
    { "key": "B", "text": "内在认知负荷" },
    { "key": "C", "text": "相关认知负荷" },
    { "key": "D", "text": "交互认知负荷" }
  ],
  "selectedOption": "B",
  "correctAnswer": "B",
  "sourceIds": ["source-quiz-001"]
}
```

### `GET /api/wrong-questions/mock`

```json
[
  {
    "id": "wrong-001",
    "question": "在设计系统架构时，微服务相比单体应用的主要优势是什么？",
    "userAnswer": "A",
    "correctAnswer": "B"
  }
]
```

### `GET /api/wrong-questions/{wrong_question_id}`

```json
{
  "id": "wrong-001",
  "question": "在设计系统架构时，微服务相比单体应用的主要优势是什么？",
  "options": [
    { "key": "A", "text": "降低了系统的整体复杂度，使得部署和维护更加简单直接。" },
    { "key": "B", "text": "提高了系统的可扩展性和独立部署能力，便于按模块独立演进。" },
    { "key": "C", "text": "消除了服务间通信的网络延迟问题。" },
    { "key": "D", "text": "强制所有服务使用相同的编程语言和技术栈。" }
  ],
  "userAnswer": "A",
  "correctAnswer": "B",
  "explanation": "微服务架构并不能降低整体复杂度，相反，它往往会引入分布式系统的复杂性。",
  "reviewSuggestion": "你似乎将微服务的“业务解耦”与“系统复杂度降低”混淆。建议复习单体架构与微服务的对比图表。",
  "relatedPoints": ["CAP 定理", "服务发现", "独立部署"],
  "sourceIds": ["source-review-001"]
}
```

### `GET /api/settings/mock`

```json
{
  "deepseek": {
    "apiBaseUrl": "https://api.deepseek.com",
    "apiKey": "",
    "defaultModel": "deepseek-v4-flash",
    "highQualityModel": "deepseek-v4-pro",
    "thinkingMode": false
  },
  "retrieval": {
    "currentMode": "本地关键词检索",
    "advancedRetrieval": {
      "advancedExpandedByDefault": false,
      "semanticRetrievalEnabled": false,
      "provider": "阿里云百炼 text-embedding-v4",
      "providerOptions": [
        { "id": "bailian", "label": "阿里云百炼 text-embedding-v4" },
        { "id": "doubao", "label": "火山方舟 Doubao-embedding" },
        { "id": "bge-m3", "label": "本地 BGE-M3" }
      ],
      "apiBaseUrl": "https://dashscope.aliyuncs.com/compatible-mode/v1",
      "apiKey": "",
      "modelName": "text-embedding-v4",
      "topK": 6,
      "chunkSize": 800,
      "chunkOverlap": 120
    }
  },
  "documentSettings": {
    "storagePath": "~/Documents/zhifan/documents",
    "localIndexPath": "~/Documents/zhifan/indexes",
    "autoExtractMetadata": true
  }
}
```

## 4. 当前不做

- 不解析真实 PDF
- 不调用 DeepSeek
- 不做 SQLite
- 不做真实检索
- 不保存真实错题
- 不保存真实 API Key

## 5. 下一阶段

下一阶段是：

前端从本地 mock 文件切换到 FastAPI mock API。
