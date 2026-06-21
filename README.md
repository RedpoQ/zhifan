# 知返 / Zhifan Learning

基于资料的 AI 学习训练系统。

## 当前状态

当前仓库不是“纯规划阶段”，也不是“通用文档问答工具”。截至 `e473665`，已经跑通一条真实的最小学习闭环骨架：

```text
单个文本型 PDF / Markdown / PPTX 上传
→ 提取文本并切 chunks
→ 生成 LearningUnit
→ 生成 Question
→ 用户提交 AnswerAttempt
→ 生成 WeaknessItem
```

当前实现重点：

- 支持单个文本型 PDF、Markdown（.md / .markdown）、PPTX（.pptx）上传
- 不支持旧版 .ppt、OCR、LibreOffice、向量检索、FSRS、知识图谱
- 已保存文档 chunks
- 已落地 `LearningUnit` / `Question` / `AnswerAttempt` / `WeaknessItem`
- `source_refs` 真实包含 `chunkId` / `page` / `excerpt`
- 已补齐 `GET /api/documents` 与 `GET /api/documents/{documentId}` metadata API
- 前端已可通过 URL `documentId` 恢复资料上下文
- 当前 LearningUnit 生成、Question 生成、Answer 判定仍是规则法，不是 LLM

## 当前题目生成边界

当前 v0.1-alpha / P1 的题目生成机制是：

```text
PDF 文本
→ chunks
→ LearningUnit
→ keyPoints / difficulties
→ 规则模板基础回忆题
→ AnswerAttempt
→ WeaknessItem
```

当前题目不是：

- LLM 出题
- DeepSeek 出题
- AI 智能出题
- 高质量个性化出题
- 多题型系统
- 带干扰项的选择题系统
- 根据学习记录动态调题

当前题目生成是：

- 从 LearningUnit 的 `keyPoints` 中取前若干条
- 用规则模板改写成基础回忆题
- `answer` 直接来自 `keyPoint` 原文
- `explanation` 使用固定模板
- `source_refs` 沿用 LearningUnit 来源
- 无 DeepSeek API Key 也能运行

推荐口径：

> v0.1-alpha 的题目为基于资料原文与规则模板生成的基础回忆题，不依赖 LLM。该能力用于验证单文档学习闭环，不代表成熟的智能出题系统。

## 当前未完成

- DeepSeek API Key 配置尚未接入可用产品流程
- 学习单元生成不是 LLM 版本
- 检查题生成不是 LLM 版本
- 答案判定不是 LLM 版本
- 学习工作台 UI 还未完全重构为“训练流程优先”
- OCR / TXT / 多文档不在当前版本范围
- 复杂文档解析和向量检索当前不接入
- 旧版 .ppt 不支持，需转换为 .pptx

## 项目定位

知返不是普通 RAG 文档聊天工具，也不是 PDF 总结器。

知返要验证的是：

```text
把静态资料转成可训练、可检查、可反馈、可复习的学习闭环
```

主路径不是“围绕资料自由提问”，而是：

```text
理解
→ 主动回忆
→ 作答
→ 反馈
→ 原文依据
→ 未掌握点
```

## 当前真实能力

### 后端

- `POST /api/documents/upload`
- `GET /api/documents`
- `GET /api/documents/{documentId}`
- `GET /api/documents/{documentId}/learning-units`
- `POST /api/documents/{documentId}/generate-learning-units`
- `GET /api/learning-units/{learningUnitId}/questions`
- `POST /api/learning-units/{learningUnitId}/generate-questions`
- `POST /api/questions/{questionId}/answer`
- `GET /api/documents/{documentId}/weakness-items`
- `GET /api/weakness-items/{id}`

当前说明：

- 上传后会保存解析结果与 chunks
- LearningUnit / Question / AnswerAttempt / WeaknessItem 是真实数据链路
- `source_refs` 带出处信息，可回溯到具体 chunk
- 规则法服务已接上 API，但还未切换到 DeepSeek

### 前端

当前主要页面与路由：

- `/`：上传页
- `/analysis/:documentId`：资料分析页
- `/study/:documentId`：学习工作台
- `/weakness`：未掌握点汇总入口
- `/weakness/document/:documentId`：指定资料的未掌握点
- `/weakness/detail/:id`：未掌握点详情
- `/settings`：设置页

当前已完成的上下文修复：

- AnalysisPage 从 URL `documentId` 恢复真实 metadata
- StudyWorkbenchPage 从 URL `documentId` 恢复真实 metadata
- WeaknessPage 支持 `/weakness/document/:documentId`
- WeaknessDetailPage 使用 `item.documentId` 回退
- Sidebar / TopNav 不再硬编码 demo document
- `/weakness/detail/:id` 不再被误当作 `documentId`

## 技术栈

### 前端

- Vite
- React
- TypeScript
- Tailwind CSS
- Radix Slot
- react-router-dom
- lucide-react

### 后端

- Python
- FastAPI
- Pydantic
- SQLite
- PyMuPDF

### 当前刻意不接入

- DeepSeek 产品链路
- 通用 LLM 编排
- OCR
- 旧版 .ppt / LibreOffice 转换
- RAG-Anything
- turbovec
- MinerU
- Docling
- 向量检索
- FSRS
- 知识图谱

## 本地运行端口

- backend 固定：`http://127.0.0.1:8010`
- frontend 固定：`http://127.0.0.1:5173`

后端启动：

```powershell
cd D:\zhifan\backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8010 --reload
```

前端启动：

```powershell
cd D:\zhifan\frontend
npm run dev
```

前端端口被占用时会直接失败，不会自动切到 5174。

启动前如遇端口占用，先运行清理脚本：

```powershell
.\scripts\stop_zhifan_dev.ps1
```

当前不再把 `8000` 写成本项目推荐启动端口。

## 下一阶段优先级

### P1

重构学习工作台为训练流程：

```text
理解 → 主动回忆 → 作答 → 反馈 → 原文依据 → 未掌握点
```

### P2

接入 DeepSeek：

- `LLMClient`
- `LearningUnitLLMService`
- `QuestionLLMService`
- `AnswerJudgeLLMService`
- 保留规则法 fallback

### P3

抽象后续扩展接口：

- `ParserProvider`
- `RetrievalProvider`
- `MemoryProvider`
- `ReviewScheduler`

后续再评估：

- MinerU
- Docling
- RAG-Anything
- turbovec
- FSRS

## 借鉴原则

不闭门造车，但也不提前引入重依赖。

当前参考方向见：

- [AGENTS](AGENTS.md)
- [PRD](docs/PRD.md)
- [DEV_PLAN](docs/DEV_PLAN.md)
- [REFERENCE_STACK](docs/REFERENCE_STACK.md)
- [HANDOFF](docs/HANDOFF.md)
- [REVIEW_GUIDE](docs/REVIEW_GUIDE.md)
- [TEST_GATE](docs/TEST_GATE.md)

## 文档导航

- [docs/PRD.md](docs/PRD.md)
- [docs/DEV_PLAN.md](docs/DEV_PLAN.md)
- [docs/DESIGN.md](docs/DESIGN.md)
- [docs/FRONTEND_SPEC.md](docs/FRONTEND_SPEC.md)
- [docs/DECISIONS.md](docs/DECISIONS.md)
- [docs/CHANGELOG_DEV.md](docs/CHANGELOG_DEV.md)
- [docs/REFERENCE_STACK.md](docs/REFERENCE_STACK.md)
- [docs/HANDOFF.md](docs/HANDOFF.md)
- [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md)
- [docs/TEST_GATE.md](docs/TEST_GATE.md)
