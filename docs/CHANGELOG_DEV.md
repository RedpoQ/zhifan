# 开发日志

## 2026-06-10

### TASK 033

- 完成文档一致性审计
- 统一产品主路径为“单文档上传 → 解析 → chunk 切分 → 学习单元生成 → 主动检查 → 答案判定 → 未掌握点 → 复习提示”
- 明确自由问答保留为辅助能力，不再作为 v0.1-alpha 主路径
- 统一核心数据对象：`Document`、`Chunk`、`LearningUnit`、`Question`、`AnswerAttempt`、`WeaknessItem`、`MasteryState`
- 统一学习工作台布局：左侧学习单元列表，中间学习单元内容，右侧 AI 提问 / 用户答题 / 判定反馈
- 将前端技术栈文档描述统一为当前实际方案：`Vite + React + TypeScript`
- 收口 `README.md`、`docs/PRD.md`、`docs/DEV_PLAN.md`、`docs/DESIGN.md`、`docs/FRONTEND_SPEC.md`、`docs/DECISIONS.md`
- `docs/CHANGELOG_DEV.md` 本条仅记录文档校准，不代表相关功能已全部开发完成

## 2026-06-08

### TASK 032-A-R

- 修复 Codex review 指出的 2 个 P1 和 1 个 P2
- **P1-1 修复**：`getSourcePanelStatus` 新增 `hasAsked` 参数，区分"未提问"（`no_question`）和"已提问但无引用"（`no_citations`）
- `handleAnswered` 同时设置 `hasAsked = true`，`handleUploadSuccess` 重置 `hasAsked = false`
- 右侧出处面板：已提问 + citations 为空时正确显示"不含引用依据"，不再回退成"提问后，相关引用依据会显示在这里"
- **P1-2 修复**：`handleUploadSuccess` 根据 `result.status` 设置 `workspaceState`，不再无条件 `setWorkspaceState('ready')`
- `WorkspaceState` 新增 `'processing'` 状态，`processing` 和 `ready` 均渲染 `ProcessingCard` + `DocumentStatusCard`
- `QuestionAnswerCard` 渲染条件收紧为 `document.status === 'ready' && document.id`，非 ready 不显示追问入口
- `mapUploadResultToDocument` 非 ready 时 `parsedPages` 置 0，不再将 `pageCount` 直接赋给 `parsedPages`
- **P2 修复**：`ProcessingCard` 非 ready 时移除伪造进度条和统计数字，改为"处理中，暂无进度信息"脉冲标签
- 移除 `ProcessingCard` 中未使用的 `progress` 计算变量
- `npm run build` 通过
- `npm run lint` 无新增错误（预先存在的 1 个错误非本次引入）
- 未修改 `backend/`
- 未修改 `schema.sql`
- 未写入真实 `data/`
- 未真实调用 DeepSeek
- 未新增学习材料生成 / 出题 / 错题本 / 文档列表 / 用户系统
- 未新增问答历史 / 多轮对话

### TASK 032-A

- 前端真实状态修复，移除误导性 mock 流程
- `WorkspaceProcessingPage` 移除 `getCurrentDocument()` 初始化调用，改为本地状态驱动
- 工作区三态：idle（未上传）→ uploading（上传中）→ ready（文档已就绪）
- 未上传时显示上传卡片 + 空状态"尚未上传资料"，不再显示 mock processing 状态
- 上传中显示"正在上传并解析"，按钮 disabled，不显示问答框和出处面板
- 上传成功后显示 ProcessingCard + DocumentStatusCard + QuestionAnswerCard
- `UploadCard` 新增 `onUploadStart` 回调，上传成功后压缩为简洁状态栏
- `ProcessingCard` ready 状态移除进度条，仅显示状态标签与统计
- `DocumentStatusCard` 根据实际 status 动态显示 pipeline 状态
- `QuestionAnswerCard` 标题从"向资料提问"改为"基于资料追问"，新增说明文案
- `QuestionAnswerCard` 新增 `onAnswered` 回调，向父组件暴露 citations
- `SourcePanel` 重写，移除 `empty`/`description` props，改为 `status` prop
- `SourcePanelStatus` 支持：no_document / uploading / no_question / no_citations / has_citations
- 右侧出处面板根据实际状态显示对应空状态文案，不再展示静态 mock 文案
- `Sidebar` 仅保留"工作区"为可点击入口，其余显示"即将开放"并禁用
- `TopNav` 错题本、设置标记为"即将开放"并禁用
- `AppShell` `sourcePanelRoutes` 收窄为仅 `/workspace/processing`
- `WorkspaceQAPage` / `WorkspaceQuizPage` / `WrongQuestionsPage` / `WrongReviewPage` / `SettingsPage` 重定向回工作区
- 未修改 `backend/`
- 未修改 `schema.sql`
- 未写入真实 `data/`
- 未真实调用 DeepSeek
- 未新增学习材料生成 / 出题 / 错题本 / 文档列表 / 用户系统
- 未新增问答历史 / 多轮对话

## 2026-06-08

### TASK 031

- 新增前端问答最小接入
- 在 `frontend/src/lib/api-types.ts` 中新增 `AnswerCitation` 和 `AskDocumentQuestionResponse` 类型
- 在 `frontend/src/lib/api.ts` 中新增 `askDocumentQuestion(documentId, question, topK)` 函数
- 错误码映射：`INVALID_QUESTION` / `DOCUMENT_NOT_FOUND` / `DOCUMENT_NOT_READY` / `LLM_NOT_CONFIGURED` / `LLM_FAILED`
- 新增 `frontend/src/components/workspace/QuestionAnswerCard.tsx` 问答组件
- 组件状态：idle / asking / answered / error
- 空问题时按钮 disabled，asking 时按钮 disabled
- 支持 Enter 快捷提交
- 成功后展示 answer 和 citations
- `no_context` 时显示为业务提示而非系统错误
- citations 非空时展示"引用依据"，每条显示页码、quote、chunkId
- citations 为空时显示"不含引用依据"
- 集成到 `WorkspaceProcessingPage`，仅当 document 存在且 status 为 ready 时显示
- 只保留最近一次问答，不做多轮对话、不做问答历史持久化
- `npm run build` 通过
- `npm run lint` 无新增错误（预先存在的 2 个错误非本次引入）
- 未修改 `backend/`
- 未修改 `schema.sql`
- 未写入真实 `data/`
- 未真实调用 DeepSeek
- 未新增前端 API key 输入框
- 未新增问答历史 / 多轮对话
- 未新增文档列表 / 错题本 / 用户系统

### TASK 031-R

- 修复 Enter 快捷提交在输入法组合态下的误触发保护
- `handleKeyDown` 新增 `event.nativeEvent.isComposing` 判断，中文输入法选词时按 Enter 不触发提交
- 同时增加空问题和 asking 状态的防御性检查

### TASK 029-R2

- 修复上传成功后主工作区文案仍停留在 mock/processing 状态的问题
- `ProcessingCard` 根据 `document.status` 动态显示标题与描述：`ready` 时显示"文档已就绪"+"资料已解析完成，可以进入下一步问答"，否则显示"正在处理文档"+"系统正在解析资料内容"
- `DocumentStatusCard` 移除"不接真实上传"旧 mock 占位文案，根据状态显示"当前文档已完成解析"或"当前文档仍在处理或等待处理"
- 保留已有 `fileName` / `documentId` 字段展示，未删除上传成功后新增内容
- `npm run build` 通过
- `npm run lint` 无新增错误（预先存在的 2 个错误非本次引入）
- 未修改 `backend/`
- 未修改 `schema.sql`
- 未调用 ask API
- 未真实调用 DeepSeek
- 未写入真实 `data/`

### TASK 029-R

- 修复 `DeepSeekClient.from_env()` 对 `DEEPSEEK_TIMEOUT_SECONDS` / `DEEPSEEK_MAX_TOKENS` / `DEEPSEEK_TEMPERATURE` 的解析边界
- 非法数值或越界配置统一抛 `LLMConfigurationError`，避免问答 API 漏成 500
- 新增 `backend/tests/test_llm_client.py` 用例，覆盖非法值与越界值
- 修复 `POST /api/documents/{document_id}/ask` 在 `llm_failed` 时的对外错误文案
- `502 LLM_FAILED` 现固定返回 `failed to generate answer`，不透传内部异常细节
- 补充 `backend/tests/test_documents_ask_api.py`，断言响应不暴露内部错误文本
- 收紧 `POST /api/documents/upload` 的 `DOCUMENT_PROCESSING_FAILED` 对外错误文案
- `500 DOCUMENT_PROCESSING_FAILED` 现固定返回 `document processing failed`，不透传内部处理错误
- 补充 `backend/tests/test_documents_upload_api.py`，断言响应不暴露内部错误文本
- `UploadCard` 新增上传成功回调，`WorkspaceProcessingPage` 在上传成功后用返回结果覆盖初始 mock/current 文档展示
- 工作区主视图现可同步显示刚上传文档的 `documentId` / `title` / `fileName` / `status` / `pageCount` / `chunkCount`
- 未修改 `schema.sql`
- 未调用 ask API 前端
- 未真实调用 DeepSeek
- 未写入真实 `data/`

### TASK 023

- 新增 `backend/app/services/llm_client.py`
- 新增 `LLMClient` Protocol、`LLMClientError`、`NotConfiguredLLMClient`
- 新增 `backend/app/services/question_answering.py`
- 新增资料内问答服务 `ask_document_question()`
- 返回结构 `DocumentAnswer`，包含 `status` / `citations` / `context_chunks` / `error_message`
- citations 由 service 根据检索 chunks 自动生成，quote 取前 160 字符
- context 拼装格式：`[chunk_id: xxx | page: 1]` + 正文
- 无检索结果时返回 `status=no_context`，不调用 LLM
- LLM 失败时返回 `status=llm_failed`
- 新增 `backend/tests/test_question_answering.py`，8 个测试用例全部通过
- 全量 pytest 63 个测试用例全部通过（原有 55 + 新增 8）
- 未修改 `schema.sql`
- 未修改 `frontend/`
- 未接入真实 DeepSeek
- 未写入真实 `data/`

### TASK 025

- 在 `backend/app/services/llm_client.py` 中新增 `DeepSeekClient`
- 新增错误层级：`LLMConfigurationError` / `LLMRequestError` / `LLMResponseError`，均继承 `LLMClientError`
- `DeepSeekClient` 实现 `LLMClient` Protocol，调用 DeepSeek Chat Completions API
- 默认模型 `deepseek-v4-flash`，默认 `stream=false`，`thinking.type=disabled`
- 提供 `from_env()` 从环境变量读取配置，`DEEPSEEK_API_KEY` 缺失时抛 `LLMConfigurationError`
- 请求使用 httpx，POST `{base_url}/chat/completions`
- 响应解析 `choices[0].message.content`，字段缺失抛 `LLMResponseError`
- 请求错误（timeout / network / HTTP 4xx/5xx）抛 `LLMRequestError`
- 将 `httpx` 从 dev 依赖提升为运行时依赖
- 新增 `backend/tests/test_llm_client.py`，24 个测试用例全部通过
- 测试使用 monkeypatch 替换 `httpx.Client`，不真实调用 DeepSeek
- 全量 pytest 87 个测试用例全部通过（原有 63 + 新增 24）
- 更新 `backend/app/services/__init__.py` 导出新符号
- 更新 `backend/README.md` 说明 DeepSeekClient
- 未修改 `schema.sql`
- 未修改 `frontend/`
- 未真实调用 DeepSeek
- 未写入真实 `data/`

### TASK 027

- 在 `backend/app/api/documents.py` 中新增 `POST /api/documents/{document_id}/ask`
- 请求体：`question`（必填）+ `topK`（可选，默认 5，范围 1～10）
- 校验 question strip 后非空，topK 在 1～10 范围内
- 查询 document 存在性和 status，不存在返回 404，非 ready 返回 409
- 调用 `DeepSeekClient.from_env()` 创建 LLM client
- 调用 `ask_document_question()` 获取结构化回答
- `answered` → 200，返回 answer + citations
- `no_context` → 200，返回预设提示文案，citations 为空
- `llm_failed` → 502
- `LLMConfigurationError` → 503
- API 响应不暴露 `contextChunks`
- 新增 `backend/tests/test_documents_ask_api.py`，12 个测试用例全部通过
- 测试 monkeypatch `DeepSeekClient.from_env()` / `ask_document_question()` / `get_document()`
- 全量 pytest 99 个测试用例全部通过（原有 87 + 新增 12）
- 更新 `backend/README.md` 说明问答 API
- 未修改 `schema.sql`
- 未修改 `frontend/`
- 未修改 `question_answering.py`
- 未修改 `llm_client.py`
- 未真实调用 DeepSeek
- 未写入真实 `data/`

### TASK 029

- 前端框架：Vite + React + TypeScript + Tailwind CSS
- 在 `frontend/src/lib/api-types.ts` 中新增 `UploadDocumentResponse` 类型
- 在 `frontend/src/lib/api.ts` 中新增 `uploadDocument(file, title)` 函数
- 使用 FormData，字段名 `file` + `title`，不手动设置 Content-Type
- 错误码映射：`UNSUPPORTED_FILE_TYPE` / `FILE_TOO_LARGE` / `NO_TEXT_EXTRACTED` / `DOCUMENT_PROCESSING_FAILED`
- 新增 `frontend/src/components/workspace/UploadCard.tsx` 上传组件
- 前端校验：只允许 .pdf，最大 10MB
- UI 状态：idle / uploading / success / error
- 上传成功后显示 documentId / title / fileName / status / pageCount / chunkCount
- 集成到 `WorkspaceProcessingPage`，上传卡片在页面顶部
- `npm run build` 通过
- `npm run lint` 无新增错误（预先存在的 2 个错误非本次引入）
- 未修改 `backend/`
- 未修改 `schema.sql`
- 未调用 ask API
- 未真实调用 DeepSeek
- 未写入真实 `data/`

## 2026-06-07

### review 修复

- 修复 `POST /api/documents/upload` 的 `title` 读取方式，改为从 multipart form 接收可选字段
- 补充上传接口测试，显式校验 multipart form 传入的 `title` 会原样传给 `process_pdf_document()`
- 修复 `process_pdf_document()` 在 ready finalization 失败时的清理逻辑，失败返回不再留下同一文档的 `status="ready"`
- 新增 finalization 失败测试，验证只清理本次文档，不影响已有文档目录
- 修复 `search_chunks()` 对 `C++`、`AI/ML`、带引号短语等特殊字符查询的 MATCH 构造方式
- 新增本地检索测试，覆盖 `C++`、`AI/ML`、带引号 query、普通英文 query 与 `document_id` 过滤
- 未修改 `schema.sql`

## 2026-06-05

### 已完成

- v0.1-alpha PRD 收缩
- 前端 5 个核心页面设计确认
- Stitch 页面导出
- 设计包整理
- 默认技术路线确定：
  - DeepSeek API
  - 本地关键词检索 / SQLite FTS5
- 语义检索确定为高级设置

### 当前状态

准备进入前端静态骨架开发。

### 下一步

- 初始化 Git 仓库
- 整理项目目录
- 提交初始文档
- 使用 Codex 生成 frontend 静态骨架

## 2026-06-06

### 已完成

- 前端静态骨架已完成
- 5 个核心页面已完成
- 顶部导航、左侧导航、右侧原文出处、设置页高级设置已统一收口
- `npm run build` 已通过
- 新增前端静态骨架验收报告：`docs/FRONTEND_ACCEPTANCE.md`
- 初始化 FastAPI 后端骨架
- 新增 `/health`
- 新增 pytest 健康检查
- 当前未接真实 PDF / DeepSeek / SQLite
- 新增 FastAPI mock API
- 新增 `API_CONTRACT.md`
- 新增 mock API 测试
- 当前仍未接真实 PDF / DeepSeek / SQLite

### 下一步

- 进入 FastAPI mock API 阶段

### TASK 011

- 前端数据来源从本地 mock 文件切换到 FastAPI mock API
- 新增前端 API client
- 新增加载 / 错误状态
- 当前仍未接真实 PDF / DeepSeek / SQLite

### TASK 012

- 完成前后端 mock API 联调验收
- 前端页面主数据来源已切换到 FastAPI mock API
- 后端 pytest 通过
- 前端 build 通过
- 下一步进入本地文档解析与数据存储设计阶段

### TASK 013

- 完成本地文档解析与数据存储设计
- 明确 SQLite FTS5 作为默认检索方案
- 明确第一版只支持可复制文本型 PDF
- 下一步进入本地存储层与 SQLite schema 初始化

### TASK 013-A

- 补充开源方案评估与复用边界
- 明确不重复造 PDF/OCR/RAG 底层轮子
- 明确第一版集成优先、产品闭环自研

### TASK 014

- 初始化本地 SQLite 存储层
- 新增 schema.sql
- 新增 database.py
- 新增 storage schema 测试
- 当前仍未解析真实 PDF / 未接 DeepSeek / 未做真实检索

### TASK 015

- 新增 PyMuPDF 依赖
- 新增 PDF 文本解析服务
- 新增 PDF parser 测试
- 当前仍不写入 SQLite / 不做 FTS5 / 不接 DeepSeek

### TASK 016

- 新增 `backend/app/services/text_chunker.py`
- 新增 `backend/app/services/document_ingestion.py`
- 新增 `backend/app/storage/repositories.py`
- 支持将 `ParsedPdfDocument` 写入 `documents` / `pages` / `chunks` / `chunks_fts`
- 支持输出 `metadata.json` / `pages.jsonl` / `chunks.jsonl`
- 新增 text chunker 与 document ingestion pytest 测试
- 当前仍未接上传接口 / 前端 / DeepSeek / 检索服务

### TASK 017

- 新增 `backend/app/services/document_processor.py`
- 新增文档处理编排服务 `process_pdf_document()`
- 支持从本地 PDF 路径完成解析、入库与 `ready` 状态推进
- 新增 document processor pytest 测试
- 当前仍刻意未接 API / 前端 / OCR / 检索服务 / DeepSeek

### TASK 017 补充验收修复

- `process_pdf_document` 新增通用 `except Exception` 捕获，处理 `ingest_parsed_document` 抛出的非 `PdfParserError` 异常
- 异常时返回 `status="failed"` 结构化结果，不再向调用方传播未处理异常
- 新增测试 `test_process_pdf_document_returns_failed_when_ingest_raises_midway`
- 测试验证：异常时返回 failed、DB 无半写入残留、文件系统无残留目录、已有文档目录不被删除

### TASK 019

- 新增 `backend/app/services/local_retrieval.py`
- 新增本地 chunk 检索服务 `search_chunks()`
- 基于 SQLite FTS5 默认 tokenizer 实现关键词检索
- 支持 `document_id` 过滤和 `top_k` 限制
- 使用 `bm25(chunks_fts)` 评分排序
- 未修改 `schema.sql`，使用 FTS5 默认 tokenizer
- 默认 tokenizer 按空格和标点分词，英文可正常匹配，中文短语匹配有限
- 新增 `backend/tests/test_local_retrieval.py`，12 个测试用例全部通过
- 当前刻意未做 API / 前端 / DeepSeek / embedding 向量检索 / 问答服务

### TASK 021

- 新增 `backend/app/api/documents.py`
- 新增 `POST /api/documents/upload` 上传接口
- 接收 multipart/form-data（file + 可选 title）
- 调用 `process_pdf_document()` 完成解析、切块、入库
- 临时 PDF 保存到 `data/uploads/tmp/`，使用 UUID 文件名
- 无论成功或失败，临时 PDF 均在 finally 中清理
- 文件大小限制 10MB
- 错误码：UNSUPPORTED_FILE_TYPE (400) / FILE_TOO_LARGE (413) / NO_TEXT_EXTRACTED (422) / DOCUMENT_PROCESSING_FAILED (500)
- 新增 `python-multipart` 依赖
- 新增 `backend/tests/test_documents_upload_api.py`，8 个测试用例全部通过
- 全量 pytest 51 个测试用例全部通过
- 更新 `backend/README.md` 说明上传接口
- 当前刻意未做前端 / 问答 / DeepSeek / OCR / 原始 PDF 持久化
