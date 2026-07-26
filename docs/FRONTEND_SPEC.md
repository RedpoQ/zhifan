# 知返 v0.1-alpha 前端开发规格

> **文档状态：历史设计与早期开发阶段快照，非当前 canonical 规格。** 本文保留其原有实现历史；其中“当前”能力、输入范围、设置页和页面职责描述不代表当前代码事实。
>
> 当前产品定位、范围与页面职责以 [`PRODUCT_CHARTER.md`](PRODUCT_CHARTER.md)、[`PRD.md`](PRD.md) 和 [`CURRENT_PRODUCT_SCOPE.md`](CURRENT_PRODUCT_SCOPE.md) 为准；与这些 canonical 文档冲突时，必须以前者为准。

## 0. 当前 E2 PR candidate 补充

- 普通训练与 E2 都只消费 learner-safe Question 字段；提交前不渲染反馈、解析或题目来源，`POST answer` 成功后才显示其解释与 `sourceRefs`；
- `interactionMode` 由服务端 delivery mode 决定：旧题、LLM/未知来源、无安全标记或标记校验失败的结构化题按 `text` 与空选项渲染；只有当前规则生成并经服务端确认的安全判断、单选和多选保留原有选择交互。判断题也必须按 API 返回的安全选项顺序渲染，不得在客户端重建固定顺序；
- `evidence_tracing` 即使持久化为该题型，也按 `interactionMode: text` 渲染独立文本输入，不渲染证据选项或键选择交互；
- `awaiting_validation` 任务卡显示“开始验证”和“需要重新回答相关问题，以确认本轮复习效果”；
- 验证入口保留 `reviewTaskId`，只加载任务精确关联的原始 Question，不调用普通题目生成接口；
- 验证提交前不显示答案、解释、判分 rubric 或原文依据；依据追溯题在验证时改为独立文本作答，不回显会从选项文案推导正确项的依据选项；
- API 成功后，正确显示“本轮验证通过”，错误显示“仍需复习”；不得出现“永久掌握”；
- API 失败保留当前页面、输入和同一幂等键，避免不确定网络结果产生第二次 Attempt；
- `validated` 或错误后 `pending` 状态及最近验证结果均从后端恢复，不用 React 临时状态伪造。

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

当前题目生成边界：

```text
PDF 文本
→ chunks
→ LearningUnit
→ keyPoints / difficulties
→ 规则模板基础回忆题
→ AnswerAttempt
→ WeaknessItem
```

推荐口径：

> v0.1-alpha 的题目为基于资料原文与规则模板生成的基础回忆题，不依赖 LLM。该能力用于验证单文档学习闭环，不代表成熟的智能出题系统。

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
- `/analysis`：学习地图兜底入口（从本地 session 恢复最近资料，否则显示空状态）
- `/analysis/:documentId`：学习地图
- `/study`：学习工作台兜底入口（从本地 session 恢复最近资料，否则显示空状态）
- `/study/:documentId`：学习工作台
- `/weakness`：复习队列入口
- `/weakness/document/:documentId`：资料维度复习队列
- `/weakness/detail/:id`：未掌握点详情
- `/settings`：设置

左侧导航 P1 统一为：

```text
资料中心
学习地图
学习工作台
复习队列
设置
```

P1 不出现：

```text
学习记录
登录
用户头像
云同步
Premium
会员
订阅
收藏
星标
```

路由规则：

- 资料上下文优先来自 URL `documentId`
- 本地 session 只能做兜底，不应覆盖 URL
- 无 `documentId` 的学习地图 / 学习工作台入口必须尝试从本地 session 恢复最近资料；恢复失败时进入明确空状态，不能表现为点击无反应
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

资料中心 = 学习资料进入主动学习闭环的入口。

资料中心不是：

- 网盘
- 复杂文件管理器
- 知识库问答入口
- AI 总结页

P1 做：

- 上传文本型 PDF
- 展示上传状态
- 展示解析状态：解析中 / 已解析 / 解析失败
- 展示最近资料
- 进入学习地图
- 进入学习工作台
- 说明当前能力边界
- 成功后跳转到 `/analysis/:documentId`
- 不显示：本轮进度、当前单元、返回学习地图等训练页元素

P1 不做：

- OCR
- AI 总结
- 文档问答
- 多文档合并
- 向量搜索
- RAG
- 复杂文件夹管理
- 分享权限
- 云同步

上传完成后的主路径：资料中心 → 查看学习地图 → 选择学习单元 → 进入学习工作台

### 学习地图（AnalysisPage）

学习地图 = 章节分组结构 + 学习单元路径 + 核心概念摘要 + 重难点摘要 + P1 状态标记 + 训练入口。

学习地图不是：

- 资料中心的重复列表
- 普通章节目录
- 完整 Obsidian 知识图谱
- 复杂毛球图

P1 学习地图主对象是 LearningUnit / 学习单元。

P1 学习地图应包含：

- 章节 / 分组折叠
- 学习单元路径
- 核心概念摘要
- 重难点摘要
- 来源页码 / chunkId
- 学习状态（前端辅助标记）
- 未掌握点数量
- 进入学习工作台按钮
- 结构视图 / 待复习提示
- 右侧当前单元详情

P1 不做：

- 完整知识图谱
- 跨文档概念网络
- 自由拖拽节点
- Obsidian 毛球图
- ConceptRelation 正式图谱
- 复杂学习路径算法

补充约束：

- 页面中的学习状态只允许使用：`待学习 / 已练习 / 有未掌握点`
- 这些状态属于 P1 前端辅助标记，不代表后端真实学习进度系统
- 不展示百分比式“整体进度”，除非后端后续提供真实进度字段
- “待复习提示”只允许表达为 P1 弱提示，不写成真实优先级调度

必须从 URL `documentId` 读取真实文档 metadata。不要把单元导学塞进学习工作台。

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
- P1 默认真实链路仍以规则模板基础回忆题为主
- 当前题目从 LearningUnit 的 `keyPoints` 中取前若干条并改写
- `answer` 直接来自 `keyPoint` 原文，`explanation` 使用固定模板
- `source_refs` 沿用 LearningUnit 来源
- 无 DeepSeek API Key 也能运行
- QuestionRenderer 可以预留多题型结构
- 完整多题型生成、选项字段、判断题字段、应用题场景字段放到 P2
- 不要在 P1 前端硬造后端不存在的数据

同时不要把当前题目写成：

- LLM 出题
- DeepSeek 出题
- AI 智能出题
- 高质量个性化出题
- 带干扰项的选择题系统
- 根据学习记录动态调题

### WeaknessPage

复习队列 = 基于已有 WeaknessItem 的基础复习入口。

复习队列不是：

- 错题本
- 未掌握点列表
- 学习记录
- 任务管理器
- 后台 dashboard

一句话解释：复习队列当前不是调度系统，而是把已有未掌握点整理成可进入处理的列表页。

P1 页面可以保留前端标签，但必须明确这些标签来自基础字段组合，不代表后端真实字段：

```text
缺少关键点 = 来自 missingPoint 的基础组合标签
理解偏差 = 来自 errorReason 的基础组合标签
回看概念 = 来自 concept / missingPoint 的基础组合标签
重新练习 = 缺口已定位，需要再次训练
稍后回顾 = 来自 reviewStatus 的基础组合标签
```

P1 页面允许做前端弱排序，但必须这样表达：

```text
根据当前未掌握点的基础信息进行前端弱排序，仅供 P1 复习入口使用。
```

补充约束：

- 不展示：推荐原因、阻塞后续、遗忘规律、真实优先级调度、L1-L5 难度跟踪
- 如果需要显示难度，只能写 `暂未评估`
- 空状态统一为：`暂无未掌握点。完成学习工作台练习后，这里会显示需要回顾的内容。`

必须支持 `/weakness/document/:documentId`。当 URL 有 `documentId` 时，必须拉取该资料真实未掌握点。

### WeaknessDetailPage

- 必须使用 `item.documentId` 作为回退导航依据

### SettingsPage

设置页在 P1 只做说明，不做真实配置。

页面允许展示：

- 当前版本：`v0.1-alpha 本地版`
- 当前能力边界：本地上传、解析、学习单元、答题、未掌握点
- 暂未开放：模型配置、向量检索、高级同步、账号系统

页面禁止展示：

- DeepSeek provider、embedding provider、API Key、模型切换、语义检索开关
- 任何会让用户误以为“当前已经可配置、且保存到后端”的表单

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

P1 不做范围（统一）：

```text
不做登录
不做云同步
不做会员体系
不做学习记录页面
不做收藏 / 星标
不做完整知识图谱
不做完整 FSRS
不做主观心理推断
不做 AI 智能推荐路径
不做完整个性化调度
不做跨文档 Obsidian 图谱
不做 DeepSeek / LLM 实时接入
不做 OCR
不做向量搜索
不做 RAG
不做多文档学习
不改 schema
```

P1 暂不显示学习记录入口。原因：当前后端没有 AnswerAttempt 历史查询 API。等后续补充接口后，再加入学习记录页面。

## 9. 验收口径

当前阶段前端验收：

1. 页面必须能根据 URL 恢复资料上下文
2. 学习工作台必须绑定真实 LearningUnit / Question / AnswerAttempt / WeaknessItem
3. 文案必须全中文
4. 不得出现 demo document 硬编码
5. 不得把 `/weakness/detail/:id` 误识别为资料页

## 10. 设计资产路径

P1 前端设计资产：

```text
docs/design-assets/document-center/p1-upload-flow/
docs/design-assets/learning-map/p1-path-view/
docs/design-assets/study-workbench/p1-active-learning-flow/
docs/design-assets/review-queue/p1-priority-review/
```

对应：

```text
资料中心 P1 上传流
学习地图 P1 路径视图
学习工作台 P1 主动学习流
复习队列 P1 优先处理视图
```

说明：

```text
screen.png = 最终视觉参考
code.html = Stitch 静态布局 / 样式参考，不允许直接复制到 frontend/src
DESIGN.md = 局部页面设计说明
```
