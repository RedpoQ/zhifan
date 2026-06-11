# 阶段交接说明

## 当前基线

最新基线提交：

`e473665 fix: stabilize document context and documents metadata routes`

当前真实项目路径：

`D:\zhifan`

## 当前真实能力

- 当前系统是真实学习闭环骨架 + 规则法生成 / 判定
- 单个文本型 PDF 上传
- PDF chunks 保存
- `LearningUnit` / `Question` / `AnswerAttempt` / `WeaknessItem` 真实闭环
- `source_refs` 包含 `chunkId` / `page` / `excerpt`
- `GET /api/documents`
- `GET /api/documents/{documentId}`
- 前端通过 URL `documentId` 恢复资料上下文

## 当前未完成

- DeepSeek API Key 尚未接入产品主流程
- LearningUnit 不是 LLM 生成
- Question 不是 LLM 生成
- AnswerJudge 不是 LLM 判定
- 学习工作台仍需重构为训练流程

## 当前明确不做

- DeepSeek 产品接入
- LLM 主路径
- OCR
- TXT / Markdown
- 多文档
- 向量检索
- RAG-Anything
- turbovec
- MinerU
- Docling

## 下一步开发任务

### P1

重构学习工作台为训练流程：

```text
理解 → 主动回忆 → 作答 → 反馈 → 原文依据 → 未掌握点
```

补充约束：

- `StudyWorkbenchPage` 只负责当前训练
- 资料分析页应改为“学习地图”表达，不再停留在泛分析信息页
- “未掌握点” 与 “复习计划” 应合并为“复习队列”
- 一份 PDF 会拆分为多个 `LearningUnit`
- 当前界面中的 `3 / 5` 不是整份 PDF 的全部题数，而是当前训练上下文中的局部进度

### P2

接入：

- `LLMClient`
- `LearningUnitLLMService`
- `QuestionLLMService`
- `AnswerJudgeLLMService`

并保留规则法 fallback。

### P3

抽象：

- `ParserProvider`
- `RetrievalProvider`
- `MemoryProvider`
- `ReviewScheduler`

## 交接注意事项

- 不要把“存在相关代码”误判为“产品已经接入”
- 文档页、学习页、未掌握点页都必须先确认 `documentId` 上下文
- 优先保证训练主路径，不要把自由问答重新做成首页
- 不允许回到旧路径 `C:\Users\20634\Documents\知返\repo` 工作
- 如改动阶段边界，必须同步更新 `README.md`、`docs/PRD.md`、`docs/DEV_PLAN.md`、`docs/CHANGELOG_DEV.md`
