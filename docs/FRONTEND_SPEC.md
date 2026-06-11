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

StudyWorkbenchPage 是当前学习单元的一轮主动训练页面，不是资料 dashboard，也不是文档问答页。

核心流程：

```text
读懂材料 → 主动回忆 → 提交答案 → 查看反馈 → 追溯原文 → 加入复习队列 → 下一题 / 完成本轮
```

#### 页面状态

**答题前状态：**

答题前页面应隐藏具体提示、依据和未掌握点。

允许显示：

- 当前学习单元
- 当前题型
- 本轮进度（如"本轮 3 / 5"）
- 问题
- 答案输入区
- 提交答案按钮
- 查看提示按钮
- 跳过本题按钮

不应默认显示：

- 具体提示正文
- 原文依据
- 具体未掌握点
- 参考答案
- 反馈结果

原因：主动回忆阶段需要先让用户自己提取知识，避免提前泄露线索。

**提交后状态：**

提交答案后，页面进入"查看反馈"状态。

应显示：

- 你的回答
- 结果：正确 / 部分正确 / 错误
- 系统反馈
- 你遗漏了
- 建议复习
- 本题依据（page / chunkId / excerpt）
- 新增未掌握点
- 加入复习队列
- 查看原文上下文

**最后一题提交后状态：**

如果当前题不是本轮最后一题：提交后主操作是"下一题"。

如果当前题是本轮最后一题：提交后不显示"下一题"，主操作改为"完成本轮"。

完成本轮后可引导：

- 查看复习队列
- 返回学习地图
- 继续下一个单元

但主按钮只能是"完成本轮"。

#### 当前单元入口

StudyWorkbenchPage 中应展示：

```text
当前单元 2 / 6 · 查看全部单元
```

含义：在当前学习工作台内打开轻量单元列表或下拉浮层。

右上角按钮应是"返回学习地图"，含义是跳转完整学习地图页面。

不要把"查看全部单元"和"返回学习地图"混用。

#### 按钮状态规则

- 答题前：主操作"提交答案"，辅助"查看提示""跳过本题"
- 提交后（非最后一题）：主操作"下一题"，辅助"查看原文上下文""加入复习队列"
- 提交后（最后一题）：主操作"完成本轮"，辅助"查看复习队列""返回学习地图"
- 加载中 / 无题目时：主操作 disabled

#### QuestionRenderer 预留

P1 前端可预留 `QuestionRenderer` 组件，默认渲染短答 / 回忆题。

后续题型目标（不承诺 P1 已实现）：

- 概念判断题
- 单选题
- 概念理解题
- 应用迁移题
- 依据追溯题

当前不要求这些题型已经全部真实生成。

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

P1 暂不显示学习记录入口。原因：当前后端没有 AnswerAttempt 历史查询 API。等后续补充接口后，再加入学习记录页面。

## 9. 验收口径

当前阶段前端验收：

1. 页面必须能根据 URL 恢复资料上下文
2. 学习工作台必须绑定真实 LearningUnit / Question / AnswerAttempt / WeaknessItem
3. 文案必须全中文
4. 不得出现 demo document 硬编码
5. 不得把 `/weakness/detail/:id` 误识别为资料页
