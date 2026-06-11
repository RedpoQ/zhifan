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

## 6.1 训练层级

```text
Document
  └── 多个 LearningUnit
        └── 每个 LearningUnit 多道 Question
              └── 每次 AnswerAttempt 记录作答
                    └── 错误 / 遗漏生成 WeaknessItem
```

关键规则：

- 一轮训练只围绕当前 LearningUnit 抽取题
- 进度文案"本轮 3 / 5"指的是当前训练轮次的第 3 题、共 5 题，不是整份 PDF 的全部题数
- 每轮训练结束后可进入下一个 LearningUnit 或返回学习地图

## 6.2 题型边界

P1 当前后端 Question 仍主要生成短答 / 回忆题。

不要求 P1 实现真实多题型后端生成，不改 schema。

后续题型目标（不承诺 P1 已实现）：

- 概念判断题
- 单选题
- 概念理解题
- 应用迁移题
- 依据追溯题

P1 前端可预留 `QuestionRenderer` 组件，默认渲染短答 / 回忆题。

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
→ 下一题 / 完成本轮
```

### 7.1 StudyWorkbenchPage 定位

StudyWorkbenchPage 是当前学习单元的一轮主动训练页面，不是资料 dashboard，也不是文档问答页。

核心流程：

```text
读懂材料 → 主动回忆 → 提交答案 → 查看反馈 → 追溯原文 → 加入复习队列 → 下一题 / 完成本轮
```

### 7.2 最后一题逻辑

- 如果当前题不是本轮最后一题：提交后主操作是"下一题"
- 如果当前题是本轮最后一题：提交后不显示"下一题"，主操作改为"完成本轮"
- 完成本轮后可引导：查看复习队列、返回学习地图、继续下一个单元
- 但主按钮只能是"完成本轮"

### 7.3 复习队列

复习队列集中承载 WeaknessItem。

WeaknessItem 生成逻辑：

```text
用户提交答案
→ 系统判定 AnswerAttempt
→ 如果错误 / 部分正确 / 跳过 / 有遗漏
→ 生成或更新 WeaknessItem
→ 进入复习队列
```

不要把未掌握点展示在答题前。

### 7.4 学习记录

P1 暂时不显示学习记录入口。

原因：当前后端没有 AnswerAttempt 历史查询 API。等后续补充历史作答查询接口后，再加入学习记录页面。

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

当前阶段成功标准不是”接了多少技术名词”，而是：

1. 用户能上传单个文本型 PDF
2. 系统能保存 chunks
3. 系统能生成 LearningUnit
4. 系统能生成 Question
5. 用户作答后能形成 AnswerAttempt
6. 错误或部分正确时能形成 WeaknessItem
7. 前端能稳定根据 URL 恢复资料上下文
8. 学习工作台能按”理解 → 回忆 → 作答 → 反馈 → 依据 → 未掌握点”流程推进
9. 最后一题提交后能引导用户完成本轮
