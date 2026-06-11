# AGENTS.md

## 项目定位

知返是基于资料的 AI 学习训练系统，不是普通 RAG 聊天工具。

当前 v0.1-alpha 要验证的是：

```text
单个文本型 PDF
→ chunks
→ LearningUnit
→ Question
→ AnswerAttempt
→ WeaknessItem
```

## 当前范围

已完成：

- 单个文本型 PDF 上传
- PDF chunks 保存
- LearningUnit / Question / AnswerAttempt / WeaknessItem 真实闭环
- `source_refs` 包含 `chunkId` / `page` / `excerpt`
- document metadata API 补齐
- 前端可通过 URL `documentId` 恢复资料上下文

未完成：

- DeepSeek API Key 接入产品流程
- LLM 版 LearningUnit / Question / AnswerJudge
- 训练流程优先的学习工作台 UI

## 明确禁止

当前阶段不要做：

- 修改范围外业务代码
- OCR
- TXT / Markdown / 多文档主路径
- RAG-Anything / turbovec / MinerU / Docling 接入
- 向量数据库
- 云同步 / 登录 / 团队 / 会员
- 过度抽象和大规模重构

## 先读这些文档

1. `docs/PRD.md`
2. `docs/DEV_PLAN.md`
3. `docs/DESIGN.md`
4. `docs/FRONTEND_SPEC.md`
5. `docs/DECISIONS.md`
6. `docs/CHANGELOG_DEV.md`

## 测试命令

文档改动：

- `Get-Location`
- `git status`

前端改动：

- `cd frontend`
- `npm install`
- `npm run build`

后端改动：

- `cd backend`
- `python -m pytest`

## Review 规则

- 先看真实实现，再写文档或方案
- 先指出状态偏差，再决定是否改代码
- review 优先找：状态不一致、越范围扩展、假功能、错误主路径
- 不要把“后续计划”写成“已经完成”

## 不闭门造车

可以借鉴成熟项目，但当前只借鉴，不直接接入：

- Codex：review gate / handoff / compaction
- TanStack Query：server state 心智
- shadcn/ui / Radix：组件系统
- FSRS：后续复习调度
- Mem0 / Zep / Letta：后续学习记忆
- Ragas / DeepEval / promptfoo / Langfuse：后续评测与观测
