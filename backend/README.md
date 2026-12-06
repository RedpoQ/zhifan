# 知返后端 / zhifan-backend

最小 FastAPI 后端骨架，服务于“知返 / Local Knowledge Studio v0.1-alpha”后续的 mock API 阶段开发。

## 当前阶段

FastAPI mock API 阶段。

当前提供最小应用入口、健康检查和一组 mock API，不包含真实业务能力。

当前已补充本地存储层最小骨架：

- SQLite schema
- 数据目录初始化
- 数据库初始化函数

但当前仍只初始化 schema，不写真实业务数据。

## Linux development environment

The canonical backend environment is repository-local `backend/.venv`. Its exact
Python version is tracked in `backend/.python-version`; dependency requirements
and the `dev` extra remain in `backend/pyproject.toml`.

From the repository root, using the already installed mise Python matching the
pin, perform setup once:

```bash
python_version="$(cat backend/.python-version)"
python_home="$(mise where "python@$python_version")" || exit 1
"$python_home/bin/python" -m venv backend/.venv
backend/.venv/bin/python -m pip install -e './backend[dev]'
backend/.venv/bin/python -m pip check
```

`mise where` resolves an installed runtime; it does not install Python or change
global configuration. If that runtime is absent, setup is blocked until runtime
installation is separately authorized. Do not reuse a `/tmp` environment or copy
an existing venv: venv paths and installed entrypoints are location-dependent.
Run setup only when `backend/.venv` is absent; inspect an existing environment
before changing it. Dependencies currently use version ranges without a lockfile,
so this pins the interpreter and environment location, not every package version.

For tests and other backend commands, use the entrypoint below. It locates the
repository environment, validates the Python pin, reports executable/version,
and sets the backend working directory:

```bash
bash scripts/backend-python.sh -m pytest tests/test_text_chunker.py
bash scripts/backend-python.sh -m uvicorn app.main:app --host 127.0.0.1 --port 8010 --reload
```

The Windows commands below use the corresponding `backend/.venv/Scripts/python.exe`;
select an installed interpreter matching `backend/.python-version` for setup.

## 安装命令

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

## 启动命令

```powershell
cd <repo-root>\backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8010 --reload
```

当前推荐本地后端端口统一为 `8010`，不再把 `8000` 写成本项目推荐启动端口。

## 当前题目生成边界

当前 v0.1-alpha / P1 的题目生成链路是：

```text
PDF 文本
→ chunks
→ LearningUnit
→ keyPoints / difficulties
→ 规则模板基础回忆题
→ AnswerAttempt
→ WeaknessItem
```

当前 Question 生成说明：

- 不依赖 DeepSeek / LLM
- 不代表成熟智能出题能力
- 主要用于验证 `LearningUnit → Question → AnswerAttempt → WeaknessItem` 主链路
- 无 DeepSeek API Key 也能运行

## 测试命令

```powershell
.\.venv\Scripts\python.exe -m pytest
```

## 本地存储层

默认数据目录：

```text
<repo-root>\data
```

默认 SQLite 路径：

```text
<repo-root>\data\index\zhifan.sqlite3
```

当前提供的最小能力：

- 确保 `data/documents/`
- 确保 `data/index/`
- 确保 `data/wrong_questions/`
- 初始化 SQLite schema

当前说明：

- 只初始化 schema
- 不写真实业务数据
- 不接真实 PDF 解析
- 不接真实检索流程

## PDF 解析最小实现

当前已提供面向 TASK 015 的最小 PDF 文本解析服务：

- 只支持可复制文本型 PDF
- 当前不支持扫描版 PDF
- 当前不做 OCR
- 当前解析入口 `parse_pdf()` 返回 `ParsedPdfDocument`
- 服务层可继续调用 TASK 016 的入库入口写入本地存储

当前解析输出包含：

- 文档标题 `title`
- 原文件名 `fileName`
- 总页数 `pageCount`
- 逐页文本 `pages`

## PDF 解析结果写入流程

当前已补充 TASK 016 的最小服务层入库闭环：

```text
parse_pdf()
→ ingest_parsed_document()
→ 写入 documents
→ 写入 pages
→ 按简单字符规则切 chunks
→ 写入 chunks
→ 写入 chunks_fts
→ 输出 metadata.json / pages.jsonl / chunks.jsonl
```

当前写入范围：

- `documents`
- `pages`
- `chunks`
- `chunks_fts`

当前说明：

- 只在服务层可调用
- 当前没有上传 API
- 当前没有前端接入
- 当前没有真实检索服务
- 当前不调用 DeepSeek
- 当前不复制原始 PDF 到 `data/documents/{document_id}/`

## 文档处理编排服务

当前已补充 TASK 017 的服务层编排入口：

```python
process_pdf_document(file_path, db_path=..., data_dir=..., title=None)
```

它的职责是：

- 校验本地 PDF 路径
- 调用 `parse_pdf()`
- 调用 `ingest_parsed_document()`
- 成功后把文档状态推进到 `ready`
- 返回结构化处理结果

当前说明：

- 它仍然不是上传接口
- 它仍然只在服务层可调用
- 当前仍然只支持可复制文本型 PDF
- 当前仍然不接前端 / DeepSeek / 检索 API

当前错误场景会统一抛出 `PdfParserError`，用于处理：

- 文件不存在
- 非 PDF 后缀
- PDF 无法打开或内容损坏
- PDF 可打开但没有任何可复制文本

补充说明：

- `ingest_parsed_document` 内部在异常时会回滚 DB 事务并删除已创建的文档目录，然后 re-raise
- `process_pdf_document` 捕获所有异常（包括 `PdfParserError` 和其他运行时异常），统一返回 `status="failed"` 的结构化结果
- 异常不会向调用方传播，不会留下本次处理文档的数据库半写入或文件系统残留

## 当前不做的功能

- 不解析真实 PDF（已实现，但仅限文本型）
- 不接 DeepSeek API
- 不做真实检索（已实现本地 FTS5 检索，但未接 API）
- 不做错题保存
- 不接前端
- 不引入 Docker
- 不引入数据库 ORM

补充说明：

- 当前已具备 PDF 解析、pages/chunks 入库与服务层编排能力，但仍未开放上传 API、检索 API 与问答链路。

## 本地 chunk 检索服务

当前已补充 TASK 019 的最小本地检索服务：

```python
from app.services import search_chunks

results = search_chunks(
    "机器学习",
    db_path=db_path,
    document_id=None,  # None 表示全库搜索
    top_k=5,
)
```

`search_chunks` 的职责：

- 在 `chunks_fts`（FTS5）中执行 MATCH 查询
- JOIN `chunks` 表获取完整 chunk 信息（page_start / page_end / section / content）
- 使用 `bm25(chunks_fts)` 评分，分数越小越相关
- 支持按 `document_id` 过滤
- 支持 `top_k` 限制返回数量（上限 20）

当前检索方案：

- SQLite FTS5，默认 tokenizer
- 用户 query 会被包装为 FTS phrase 查询，并对双引号做转义，避免 `C++`、`AI/ML`、带引号短语触发 MATCH 语法错误
- 默认 tokenizer 按空格和标点分词，英文单词可正常匹配
- 中文检索质量有限：默认 tokenizer 不做中文分词，中文短语无法作为独立 token 匹配
- 后续可能用 embedding 向量检索增强语义理解

当前说明：

- 这是检索服务，不是问答服务
- 不调用 DeepSeek
- 不返回"原文出处"的完整上下文链
- 不做向量检索
- 不接 API / 前端

## 资料内问答 service

当前已补充 TASK 023 的最小资料内问答服务：

```python
from app.services import ask_document_question

result = ask_document_question(
    document_id="doc_001",
    question="什么是机器学习？",
    db_path=db_path,
    top_k=5,
    llm_client=None,  # None 时使用 NotConfiguredLLMClient
)
```

`ask_document_question` 的职责：

- 校验 question 非空
- 调用 `search_chunks()` 获取相关 chunks
- 无结果 → `status="no_context"`，不调用 LLM
- 有结果 → 拼装 context，调用 `llm_client.answer_with_context(..., budget=model_budget.DOCUMENT_ANSWER)`
- LLM 成功 → `status="answered"`
- LLM 失败 → `status="llm_failed"`

返回结构 `DocumentAnswer` 包含：

- `document_id`
- `question`
- `answer`
- `citations`（由 service 根据检索 chunks 自动生成，不依赖模型）
- `context_chunks`
- `status`：`answered` | `no_context` | `llm_failed`
- `error_message`

LLM 客户端协议：

- `LLMClient`：Protocol，定义 `answer_with_context(*, question, context, budget: Budget) -> str`；
  `budget` 是必填关键字参数，没有默认值，取 `app/services/model_budget.py` 的一行
- `LLMClientError`：调用失败时抛出
- `NotConfiguredLLMClient`：未配置时抛出 `LLMClientError`，避免误以为已接入真实模型

当前说明：

- 不做向量检索
- 不接 API / 前端
- 不保存问答历史

## DeepSeek 客户端

当前已补充 TASK 025 的 DeepSeekClient 实现：

```python
from app.services import DeepSeekClient, model_budget

# 从环境变量创建
client = DeepSeekClient.from_env()

# 或直接构造
client = DeepSeekClient(api_key="sk-xxx")

# 调用：budget 必填，取登记表里适合这次动作的那一行
answer = client.answer_with_context(
    question="什么是机器学习？",
    context="...",
    budget=model_budget.DOCUMENT_ANSWER,
)
```

`DeepSeekClient` 的职责：

- 实现 `LLMClient` Protocol
- 调用 DeepSeek Chat Completions API
- 只返回 answer 字符串
- 不生成 citations
- 不读写数据库

默认配置：

- API 地址：`https://api.deepseek.com`
- 默认模型：`deepseek-v4-flash`
- 高质量模型：`deepseek-v4-pro`（需通过环境变量或构造参数指定）
- 超时：**每个动作自己声明**，见 `app/services/model_budget.py`
- 最大 token：**每个动作自己声明**，见 `app/services/model_budget.py`
- temperature：0.2
- 思考模式：关闭（`thinking.type=disabled`）
- 流式：关闭（`stream=false`）

环境变量：

- `DEEPSEEK_API_KEY`（必填）
- `DEEPSEEK_BASE_URL`（默认 `https://api.deepseek.com`）
- `DEEPSEEK_MODEL`（默认 `deepseek-v4-flash`）
- `DEEPSEEK_TEMPERATURE`（默认 0.2）

超时与完成预算**没有**环境变量（`DEEPSEEK_TIMEOUT_SECONDS` / `DEEPSEEK_MAX_TOKENS` /
`ZHIFAN_LLM_*` 于 #527 移除）：它们属于发起调用的那个动作，
`answer_with_context(..., budget=...)` 必须传入 `app/services/model_budget.py` 的一行。
`ZHIFAN_LLM_MAX_COMPLETION_TOKENS` 仍可设置，但只切换请求键
（`max_completion_tokens` 代替 `max_tokens`，MiMo 需要），不再决定数值。

错误层级：

- `LLMClientError`：基类
- `LLMConfigurationError`：配置错误（如缺少 API Key）
- `LLMRequestError`：请求阶段错误（timeout / network / HTTP 4xx/5xx）
- `LLMResponseError`：响应解析错误（非 JSON / 字段缺失）

当前说明：

- 需要有效的 `DEEPSEEK_API_KEY` 才能真实调用
- `DEEPSEEK_TEMPERATURE` 解析失败或取值越界时，统一抛 `LLMConfigurationError`
- 测试使用 mock httpx，不真实调用 DeepSeek
- 当前还没有问答 API 和前端接入
- 不保存问答历史

## 当前接口

### `GET /health`

返回后端服务状态：

```json
{
  "status": "ok",
  "service": "zhifan-backend",
  "version": "v0.2-alpha.1"
}
```

### `POST /api/documents/upload`

上传 PDF 文件，完成解析、切块与入库。

请求：`multipart/form-data`

- `file`：PDF 文件（必填）
- `title`：文档标题（可选，从 multipart form 读取）

限制：

- 仅支持 PDF 文件
- 文件大小上限 10MB
- 当前仅支持可复制文本型 PDF，不支持扫描版

成功响应 `200`：

```json
{
  "documentId": "...",
  "title": "...",
  "fileName": "...",
  "status": "ready",
  "pageCount": 1,
  "chunkCount": 3,
  "errorMessage": null
}
```

错误响应：

- `400` `UNSUPPORTED_FILE_TYPE`：非 PDF 文件
- `413` `FILE_TOO_LARGE`：超过 10MB
- `422` `NO_TEXT_EXTRACTED`：PDF 无可提取文本或未生成 chunk
- `500` `DOCUMENT_PROCESSING_FAILED`：处理异常

说明：

- 原始 PDF 不持久化，处理完成后临时文件即删除
- 只保存解析结果（pages / chunks / chunks_fts）
- 只有 metadata.json 与 SQLite 状态都完成更新后，文档才会进入 `ready`
- `500 DOCUMENT_PROCESSING_FAILED` 的对外文案固定为 `document processing failed`，不透传内部异常细节
- 不接前端 / DeepSeek / 问答服务

### `POST /api/documents/{document_id}/ask`

资料内问答接口。

请求体：

```json
{
  "question": "什么是机器学习？",
  "topK": 5
}
```

- `question`：问题文本（必填，strip 后不能为空）
- `topK`：检索返回的最大 chunk 数（可选，默认 5，范围 1～10）

成功响应 `200`（answered）：

```json
{
  "documentId": "...",
  "question": "...",
  "answer": "...",
  "citations": [
    {
      "pageNumber": 1,
      "chunkId": "...",
      "quote": "..."
    }
  ],
  "status": "answered",
  "errorMessage": null
}
```

成功响应 `200`（no_context）：

```json
{
  "documentId": "...",
  "question": "...",
  "answer": "资料中没有检索到足够相关内容，无法基于当前资料回答。",
  "citations": [],
  "status": "no_context",
  "errorMessage": null
}
```

错误响应：

- `404` `DOCUMENT_NOT_FOUND`：文档不存在
- `409` `DOCUMENT_NOT_READY`：文档尚未就绪（status 不是 ready）
- `422` `INVALID_QUESTION`：问题为空
- `422`：topK 超出 1～10 范围
- `502` `LLM_FAILED`：模型调用失败
- `503` `MODEL_NOT_CONFIGURED`：没有可用模型（`detail` 带 `reason` / `message` / `settingsPath`，
  与出题、AI 学习任务同一个响应体；见 `docs/API_CONTRACT.md`）

说明：

- 模型来自设置页配置的 provider（当前选中 + 可读凭据）。只有数据库里**完全没有** provider 时
  才回落到环境变量客户端（迁移前安装 / 开发与 CI），此时读 `DEEPSEEK_API_KEY` /
  `ZHIFAN_LLM_API_KEY`（以及可选的 `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL`）
- 环境变量解析失败（如 `DEEPSEEK_TEMPERATURE` 非法）不再有自己的码值：该路径视为无可用模型，
  与其它情况一样返回 `503 MODEL_NOT_CONFIGURED`（`reason` 说明是「没配置」还是「没凭据」）
- 旧码值 `LLM_NOT_CONFIGURED` 不再产生（前端只在 `src/lib/api-errors.ts` 一处做兼容映射）
- 需要文档存在且 status 为 `ready`
- API 响应不暴露 `contextChunks`
- `502 LLM_FAILED` 的对外文案固定为 `failed to generate answer`，不透传内部异常细节
- 测试不真实调用 DeepSeek
- 前端入口：`src/components/workspace/QuestionAnswerCard.tsx`（挂载在
  `src/pages/WorkspaceProcessingPage.tsx`）；没有可用模型时复用 `ModelGuidance` 引导，不显示错误框

## mock API 访问说明

启动服务后，可直接访问以下 mock 接口：

- `GET /api/documents/current`
- `GET /api/sources/mock`
- `GET /api/qa/mock`
- `GET /api/quiz/mock`
- `GET /api/wrong-questions/mock`
- `GET /api/wrong-questions/{wrong_question_id}`
- `GET /api/settings/mock`

这些接口返回静态 JSON，用于与当前前端 `frontend/src/mock/` 中的数据结构对齐。

## 本地开发跨域

当前已允许以下前端开发地址访问：

- `http://127.0.0.1:5173`
- `http://localhost:5173`
- `http://127.0.0.1:4173`
- `http://localhost:4173`
