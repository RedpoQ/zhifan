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

- `/`：资料中心
- `/analysis/:documentId`：学习地图
- `/study/:documentId`：学习工作台
- `/weakness`：复习队列入口
- `/weakness/document/:documentId`：资料维度复习队列
- `/weakness/detail/:id`：未掌握点详情
- `/settings`：设置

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

### 资料中心（UploadPage）

- 上传单个文本型 PDF
- 展示解析状态：解析中 / 已解析 / 解析失败
- 展示最近资料
- 进入学习地图
- 开始学习
- 成功后跳转到 `/analysis/:documentId`
- 不显示：本轮进度、当前单元、返回学习地图等训练页元素

### 学习地图（AnalysisPage）

- 必须从 URL `documentId` 读取真实文档 metadata
- 必须展示学习单元概览与原文依据摘要
- 每个学习单元应包含：单元标题、单元目标、原文范围、核心概念、重难点、易错点、学习化说明、原文依据、进入训练按钮
- 学习化说明：P1 可先使用规则提取 / 原文片段 / 基础结构化说明，P2 再接入 LLM 生成更自然的同源改写导学内容
- 不要把单元导学塞进学习工作台

### StudyWorkbenchPage

StudyWorkbenchPage 只负责当前学习单元的训练，不是资料 dashboard，也不是文档问答页。

应该聚焦：

```text
当前单元标题
当前题目
用户作答
提交答案
系统反馈
原文依据 source_refs
新增未掌握点 WeaknessItem
下一题 / 完成本轮
```

不应该大面积展示：

```text
核心要点
难点提醒
完整单元导学说明
```

这些应该放在学习地图 / 单元详情 / 训练前导学中。

核心流程：

```text
主动回忆 → 提交答案 → 查看反馈 → 追溯原文 → 加入复习队列 → 下一题 / 完成本轮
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

#### 单元完成逻辑

一个学习单元包含一轮 3 到 5 道题。完成本单元题目后，不应该立即强制跳转复习队列。

单元完成后应该提供：

- 继续下一单元
- 查看本单元未掌握点
- 返回学习地图

主线学习应该继续推进，复习队列持续积累。

#### 全资料完成逻辑

最后一个单元完成后，不要自动进入复习队列。

应该进入本资料学习完成页，该页面显示：

- 已完成学习单元数量
- 已完成题目数量
- 新增未掌握点数量
- 掌握较好的单元
- 需要复习的单元
- 建议下一步

如果有未掌握点：主按钮"开始复习队列"，次按钮"返回学习地图""重新训练薄弱单元"

如果没有明显未掌握点：主按钮"返回学习地图"，次按钮"上传新资料""再来一轮巩固训练"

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

#### 题型规划

理想题型分为四类：

```text
概念判断题：判断说法是否正确，并解释原因
单选题：从相近选项中识别正确概念
概念理解题：用自己的话解释概念
应用迁移题：在新场景中应用刚学概念
```

但当前 P1 真实链路不要强行实现完整多题型后端。

必须写清楚：

- P1 默认真实链路仍以短答 / 回忆题为主
- QuestionRenderer 可以预留多题型结构
- 完整多题型生成、选项字段、判断题字段、应用题场景字段放到 P2
- 不要在 P1 前端硬造后端不存在的数据

### WeaknessPage

- 必须支持 `/weakness/document/:documentId`
- 当 URL 有 `documentId` 时，必须拉取该资料真实未掌握点

### WeaknessDetailPage

- 必须使用 `item.documentId` 作为回退导航依据

## 7. 下一阶段前端任务

### P1：页面职责修正与学习流程完善

任务顺序：

1. 先修正 StudyWorkbenchPage 页面职责与视觉
2. 再完善学习地图 / 单元导学
3. 再做单元完成页
4. 再做全资料完成页
5. 最后扩展多题型和 LLM 导学生成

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
