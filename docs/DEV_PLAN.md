# 知返 v0.1-alpha 开发计划

## 当前阶段

单文档学习闭环文档收口阶段。

当前已完成：

- 前端静态骨架
- FastAPI mock API
- 前后端 mock API 联调验收
- PRD 主方向重构

当前准备进入：

- 数据库 schema 重构
- 后端服务重构
- 前端页面从问答中心转为学习工作台

## 项目定位变更

### 旧定位

类 NotebookLM 的资料问答工具

核心流程：上传 → 解析 → 总结 → 问答 → 出题

### 新定位

基于资料的 AI 学习训练系统

核心流程：上传 → 解析 → 学习单元 → 学习 → 检测 → 判定 → 未掌握点 → 复习

### 核心区别

| 旧版本 | 新版本 |
|---|---|
| 用户主动提问 | 系统主动检测 |
| 只回答问题 | 判断用户是否掌握 |
| 看完就结束 | 错误内容进入复习 |
| 被动阅读 | 主动训练 |

## 已完成阶段

### 阶段 1：前端静态骨架

已完成目标：

- React + Vite + TypeScript
- Tailwind CSS
- shadcn/ui
- lucide-react
- react-router-dom
- mock 数据
- 5 个核心页面

### 阶段 2：FastAPI mock API

已完成目标：

- 建立 FastAPI 项目
- 提供 mock API
- 前端从 mock 文件切换到 API 请求
- 完成联调验收

## 重构任务

### TASK 021：PRD 重构

目标：

- 将 PRD 从"文档问答工具"调整为"学习训练系统"
- 重新定义产品定位
- 重新定义核心流程
- 重新定义数据对象
- 重新定义 AI 能力
- 重新定义验收标准

状态：已完成

### TASK 022：数据库 schema 重构

目标：

- 移除 qa_sessions、qa_messages 表
- 移除 quiz_questions、quiz_attempts、wrong_questions 表
- 新增 learning_units 表
- 新增 questions 表
- 新增 answer_attempts 表
- 新增 weakness_items 表
- 新增 mastery_states 表
- 保留 documents、chunks、app_settings 表

### TASK 023：后端服务重构

目标：

- 移除 qa_service
- 移除 quiz_service
- 移除 study_flow_service
- 新增 learning_unit_service
- 新增 question_service
- 新增 answer_service
- 新增 weakness_service
- 保留 document_service、parser_service、chunker_service

### TASK 024：API 重构

目标：

- 新增学习单元 API
- 新增检查题 API
- 新增未掌握点 API
- 保留文档 API、设置 API
- 自由问答仅保留为辅助 API，不作为主路径 API

### TASK 025：前端页面重构

目标：

- 新增资料分析结果页
- 新增学习工作台页面
- 新增学习单元列表
- 新增学习单元内容展示
- 新增右侧练习区（AI 提问、用户作答、判定反馈）
- 新增未掌握点页面
- 保留上传页面、设置页面
- 自由问答作为学习工作台内的辅助入口保留

## 新开发阶段

### 阶段 3：数据库与存储层

目标：

- 初始化 SQLite schema（新表结构）
- 实现 documents、chunks CRUD
- 实现 learning_units CRUD
- 实现 questions CRUD
- 实现 answer_attempts CRUD
- 实现 weakness_items CRUD
- 实现 mastery_states CRUD

### 阶段 4：文档解析

目标：

- 当前支持单个文本型 PDF
- TXT / Markdown 作为低成本轻量输入候选，后续可补充，但当前未支持
- 提取逐页文本
- 识别空文本 PDF
- 正确更新文档状态
- 生成 chunks

### 阶段 5：学习单元生成

目标：

- 分析文档结构
- 按知识点切分学习单元
- 生成标题、摘要、核心要点、难点
- 绑定原文引用
- 校验引用真实性
- 保存学习单元

### 阶段 6：检查题生成与判定

目标：

- 基于学习单元生成检查题
- 校验题目结构
- 校验题目出处
- 用户作答
- 判定答案（正确/部分正确/错误/不知道）
- 指出遗漏点和错误原因
- 保存作答记录

### 阶段 7：未掌握点记录

目标：

- 答错后自动创建未掌握点
- 记录错误原因和遗漏点
- 关联原文出处
- 支持复习状态更新
- 查询未掌握点列表

### 阶段 8：前端学习工作台

目标：

- 学习单元列表
- 学习单元内容展示
- 重点 / 难点 / 原文引用展示
- 检查题展示
- 答案提交
- 判定结果展示
- 遗漏点和错误原因展示
- 未掌握点页面
- 设置页面

### 阶段 9：DeepSeek 接入

目标：

- 配置 DeepSeek API Key
- 实现资料结构分析
- 实现学习单元讲解
- 实现检查题生成
- 实现答案判定

## 技术栈

### 前端

- Vite + React + TypeScript
- Tailwind CSS
- shadcn/ui
- lucide-react
- react-router-dom
- react-markdown（Markdown 渲染）
- KaTeX（公式渲染，P1）

### 后端

- Python + FastAPI + Pydantic
- SQLite
- PyMuPDF / pdfplumber（PDF 解析）

### AI

- DeepSeek API（OpenAI-compatible）
- 用户填写自己的 API Key
- 向量检索作为高级设置，不作为第一版主路径

### 检索

- v0.1 先用关键词检索 / chunk 匹配 / 章节级引用
- 后续再做 embedding、向量数据库、rerank

## 核心数据对象

### Document

保存资料信息。

### Chunk

保存文档切分后的文本块。

### LearningUnit（核心）

保存系统生成的学习单元。

### Question

保存每个学习单元下的检查题。

### AnswerAttempt

保存用户每次作答记录。

### WeaknessItem

保存用户未掌握点 / 错题来源。

### MasteryState

保存学习单元掌握状态。

## AI 能力拆分

### 1. 资料结构分析

输入：document chunks

输出：章节结构、学习单元、核心概念、难点、引用

### 2. 学习单元讲解

输入：learning unit + source chunks

输出：简明解释、关键点、例子、原文依据

### 3. 检查题生成

输入：learning unit

输出：回忆题、理解题、解释题、比较题

### 4. 答案判定

输入：题目、参考答案、用户答案、原文 chunks

输出：正确/部分正确/错误/不知道、遗漏点、错误原因、复习建议

## 页面结构

### 旧页面

- 工作区（问答）
- 错题本
- 设置

### 新页面

- 资料上传页
- 资料分析结果页
- 学习工作台
  - 左侧：学习单元列表
  - 中间：当前学习单元内容（重点 / 难点 / 原文引用）
  - 右侧：AI 提问、用户答题、判定反馈
- 未掌握点 / 错题页
- 设置页

## 验收标准

### 旧验收标准

以"能否问答"为核心

### 新验收标准

以"能否完成一个最小学习闭环"为核心

1. 用户上传一份资料后，系统能生成学习单元
2. 每个学习单元有原文依据
3. 系统能主动提出检查题
4. 用户回答后，系统能判定正确 / 部分正确 / 错误
5. 系统能指出遗漏点和错误原因
6. 错误内容能进入未掌握点
7. 用户下次能知道该复习什么

## 开发优先级

### 第一阶段：数据库与存储层

```text
SQLite schema 重构
documents、chunks CRUD
learning_units CRUD
questions CRUD
answer_attempts CRUD
weakness_items CRUD
mastery_states CRUD
```

### 第二阶段：文档解析

```text
PDF 文本解析
chunk 切分
文档状态更新
```

### 第三阶段：学习单元生成

```text
分析文档结构
生成学习单元
绑定原文引用
```

### 第四阶段：检查题生成与判定

```text
生成检查题
用户作答
答案判定
指出遗漏点和错误原因
```

### 第五阶段：未掌握点记录

```text
创建未掌握点
更新复习状态
查询未掌握点
```

### 第六阶段：前端学习工作台

```text
学习单元列表
学习单元内容
检查题展示
答案提交
判定结果
未掌握点页面
设置页面
```

## 项目可借鉴方向

### NotebookLM 类产品

SurfSense、Open Notebook、InsightsLM

### RAG / 文档问答

Kotaemon、AnythingLLM、Dify、Onyx

### 文档解析 / OCR

Docling、PaddleOCR、PyMuPDF、pdfplumber

### 复习算法

FSRS / Anki

### AI Tutor 方向

DeepTutor

### 原则

通用能力尽量借鉴或复用开源。

自研重点只放在：

1. 资料转学习单元
2. 主动检查提问
3. 答案判定
4. 未掌握点记录
5. 学习闭环

---

*文档版本：v2.1*
*最后更新：2026-06-10*
*更新说明：从"文档问答工具"调整为"学习训练系统"*
