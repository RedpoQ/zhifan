# 知返 / Zhifan Learning v0.1-alpha PRD

## 1. 文档目的

本版 PRD 只记录仓库当前真实状态与下一阶段目标，不再把“计划接入”写成“已经具备”。

## 2. 产品定位

知返是基于资料的 AI 学习训练系统。

知返不是：

- 普通 RAG 文档聊天工具
- PDF 总结工具
- 通用知识库

知返要验证的是：

```text
用户能否围绕资料完成一次最小训练闭环
```

目标路径：

```text
理解
→ 主动回忆
→ 作答
→ 反馈
→ 原文依据
→ 未掌握点
→ 下次复习
```

## 3. 当前真实能力

### 3.1 输入范围

- 当前只支持单个文本型 PDF
- 当前不支持扫描版 PDF
- 当前不支持 OCR
- 当前不支持 TXT / Markdown / 多文档

### 3.2 已完成闭环骨架

当前真实闭环：

```text
PDF chunks
→ LearningUnit
→ Question
→ AnswerAttempt
→ WeaknessItem
```

当前已具备：

- PDF 逐页文本提取与 chunk 保存
- 规则法 LearningUnit 生成
- 规则法 Question 生成
- 规则法 Answer 判定
- WeaknessItem 生成与读取
- `source_refs` 真实落到 `chunkId` / `page` / `excerpt`

### 3.3 已完成上下文能力

已补齐：

- `GET /api/documents`
- `GET /api/documents/{documentId}`

前端已支持：

- AnalysisPage 从 URL `documentId` 恢复真实 metadata
- StudyWorkbenchPage 从 URL `documentId` 恢复真实 metadata
- WeaknessPage 支持 `/weakness/document/:documentId`
- WeaknessDetailPage 使用 `item.documentId` 回退
- Sidebar / TopNav 不再硬编码 demo document

## 4. 当前未完成

- DeepSeek API Key 尚未接入可用产品流程
- LearningUnit 不是 LLM 生成
- Question 不是 LLM 生成
- AnswerAttempt 判定不是 LLM 生成
- 学习工作台 UI 仍偏“三栏信息展示”，还不是完整训练流
- OCR / TXT / Markdown / 多文档不做
- 复杂文档解析和向量检索暂不接入

## 5. 当前版本定义

v0.1-alpha 当前定义：

```text
基于单个文本型 PDF 的最小学习闭环骨架版
```

它强调：

- 数据链路真实
- 引用可回溯
- 上下文不丢失
- 训练主路径明确

它不强调：

- LLM 质量
- 复杂文档解析
- 多资料知识管理

## 6. 核心对象

### Document

保存资料 metadata 与状态。

### Chunk

保存文档切分后的文本块。

### LearningUnit

当前最核心的学习载体，包含：

- 标题
- 摘要
- 核心要点
- 难点
- 原文引用

### Question

当前针对单个 LearningUnit 生成的检查题。

### AnswerAttempt

保存用户一次作答与系统判定结果。

### WeaknessItem

保存未掌握点及其出处。

## 7. 用户主流程

当前真实主流程：

```text
上传单个文本型 PDF
→ 解析并切 chunks
→ 生成学习单元
→ 进入学习工作台
→ 生成检查题
→ 用户作答
→ 系统给出判定
→ 展示遗漏点 / 错误原因 / 原文依据
→ 写入未掌握点
```

## 8. 页面定义

当前页面：

- `/`：上传页
- `/analysis/:documentId`：资料分析页
- `/study/:documentId`：学习工作台
- `/weakness`：未掌握点入口
- `/weakness/document/:documentId`：资料维度未掌握点
- `/weakness/detail/:id`：未掌握点详情
- `/settings`：设置

## 9. AI 能力定义

当前状态：

- 已有规则法版本
- 未有产品可用的 LLM 版本

后续 AI 能力拆分保持为 4 类：

1. 资料结构分析
2. 学习单元生成
3. 检查题生成
4. 答案判定

## 10. 下一阶段优先级

### P1：学习工作台重构

将当前页面重构为训练流程：

```text
理解 → 主动回忆 → 作答 → 反馈 → 原文依据 → 未掌握点
```

### P2：DeepSeek 接入

目标模块：

- `LLMClient`
- `LearningUnitLLMService`
- `QuestionLLMService`
- `AnswerJudgeLLMService`

要求：

- 保留规则法 fallback
- 规则法可继续支撑无 Key 场景

### P3：扩展抽象层

预留但不提前接入：

- `ParserProvider`
- `RetrievalProvider`
- `MemoryProvider`
- `ReviewScheduler`

## 11. 非目标范围

当前不做：

- OCR
- 扫描版 PDF
- TXT / Markdown 主路径
- 多文档联学
- 向量数据库
- RAG-Anything
- turbovec
- MinerU
- Docling
- FSRS 实装
- 登录 / 团队 / 会员 / 云同步

## 12. 成功标准

当前阶段成功标准不是“接了多少技术名词”，而是：

1. 用户能上传单个文本型 PDF
2. 系统能保存 chunks
3. 系统能生成 LearningUnit
4. 系统能生成 Question
5. 用户作答后能形成 AnswerAttempt
6. 错误或部分正确时能形成 WeaknessItem
7. 前端能稳定根据 URL 恢复资料上下文
