# 知返 v0.1-alpha 前端开发规格

## 1. 当前实现基线

前端当前不是静态骨架阶段，而是“真实数据链路已接入、UI 仍需重构”的阶段。

当前已接：

- 上传真实 PDF
- 从后端读取 document metadata
- 获取 / 生成 LearningUnit
- 获取 / 生成 Question
- 提交 AnswerAttempt
- 查看 WeaknessItem

当前未接：

- DeepSeek 产品链路
- LLM 版学习单元生成
- LLM 版题目生成
- LLM 版答案判定

## 2. 技术栈

- Vite
- React
- TypeScript
- Tailwind CSS
- react-router-dom
- lucide-react
- Radix Slot

当前文档不得再写成 Next.js。

## 3. 当前真实路由

- `/`
- `/analysis/:documentId`
- `/study/:documentId`
- `/weakness`
- `/weakness/document/:documentId`
- `/weakness/detail/:id`
- `/settings`

路由规则：

- 资料上下文优先来自 URL `documentId`
- 本地 session 只能做兜底，不应覆盖 URL
- `/weakness/detail/:id` 不能按 document 路由解析

## 4. 当前真实 API 依赖

前端当前依赖的真实能力：

- `GET /api/documents`
- `GET /api/documents/{documentId}`
- `GET /api/documents/{documentId}/learning-units`
- `POST /api/documents/{documentId}/generate-learning-units`
- `GET /api/learning-units/{learningUnitId}/questions`
- `POST /api/learning-units/{learningUnitId}/generate-questions`
- `POST /api/questions/{questionId}/answer`
- `GET /api/documents/{documentId}/weakness-items`
- `GET /api/weakness-items/{id}`

## 5. 当前数据要求

前端必须按真实数据对象组织，而不是继续围绕 mock 概念：

- `Document`
- `LearningUnit`
- `Question`
- `AnswerAttempt`
- `WeaknessItem`

`sourceRefs` 必须支持：

- `chunkId`
- `page`
- `excerpt`

## 6. 当前页面要求

### UploadPage

- 上传单个文本型 PDF
- 成功后跳转到 `/analysis/:documentId`

### AnalysisPage

- 必须从 URL `documentId` 读取真实文档 metadata
- 必须展示学习单元概览与原文依据摘要

### StudyWorkbenchPage

- 必须从 URL `documentId` 读取真实文档 metadata
- 必须围绕当前 LearningUnit 展开
- 必须展示检查题、作答、反馈、原文依据

### WeaknessPage

- 必须支持 `/weakness/document/:documentId`
- 当 URL 有 `documentId` 时，必须拉取该资料真实未掌握点

### WeaknessDetailPage

- 必须使用 `item.documentId` 作为回退导航依据

## 7. 下一阶段前端任务

### P1：训练流程重构

目标流程：

```text
理解 → 主动回忆 → 作答 → 反馈 → 原文依据 → 未掌握点
```

要求：

- 压低自由问答存在感
- 强化当前步骤与反馈闭环
- 原文依据与判定结果联动展示

### P2：DeepSeek 接入预留

要求：

- UI 可容纳规则法与 LLM 双路径
- 无 Key 场景仍可工作
- LLM 失败时回退策略明确

## 8. 当前不做

- OCR 页面
- TXT / Markdown 页面
- 多文档工作台
- 向量检索配置台
- 登录 / 通知 / 团队 / 会员

## 9. 验收口径

当前阶段前端验收：

1. 页面必须能根据 URL 恢复资料上下文
2. 学习工作台必须绑定真实 LearningUnit / Question / AnswerAttempt / WeaknessItem
3. 文案必须全中文
4. 不得出现 demo document 硬编码
5. 不得把 `/weakness/detail/:id` 误识别为资料页
