# 知返 / Zhifan Learning v0.1-alpha 前端设计规范

> **文档状态：历史设计与早期开发阶段快照，非当前 canonical 规格。** 本文保留其原有设计历史；其中“当前”能力、输入范围、设置页和页面职责描述不代表当前代码事实。
>
> 当前产品定位、范围与页面职责以 [`PRODUCT_CHARTER.md`](PRODUCT_CHARTER.md)、[`PRD.md`](PRD.md) 和 [`CURRENT_PRODUCT_SCOPE.md`](CURRENT_PRODUCT_SCOPE.md) 为准；与这些 canonical 文档冲突时，必须以前者为准。

## 1. 设计目标

当前设计目标不是”做聊天工作区”，而是”把训练流程摆到前台”。

界面气质应当是：

- 克制
- 干净
- 轻量
- 专注
- 学习感
- 可解释
- 安静
- 本地学习工具
- 能看出处
- 能做训练

视觉风格：

- 浅灰蓝背景
- 白色圆角卡片
- 深蓝主按钮
- 低饱和状态标签

不要出现：

- 大屏数据图表
- 复杂环形图
- 过多状态色
- AI 味很重的文案
- 复杂知识图谱毛球图

不要 dashboard 化、网盘化、AI 工具化、错题本化、任务管理器化。

## 2. 当前真实页面结构

当前页面：

- `/`：资料中心
- `/analysis/:documentId`：学习地图
- `/study/:documentId`：学习工作台
- `/weakness`：复习队列入口
- `/weakness/document/:documentId`：资料维度复习队列
- `/weakness/detail/:id`：未掌握点详情
- `/settings`：设置页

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

页面职责边界：

```text
资料中心 = 学习资料进入主动学习闭环的入口：上传资料、展示解析状态、最近资料、进入学习地图
学习地图 = 章节分组结构 + 学习单元路径 + 核心概念摘要 + 重难点摘要 + 学习状态 + 优先处理提示 + 训练入口
学习工作台 = 当前学习单元的主动回忆训练、提交答案、反馈、原文依据、未掌握点
复习队列 = 基于未掌握点、前置缺口、难度层级和学习进度生成的优先处理队列
设置 = API Key 与高级设置，P1 低优先级
```

当前已有的 document context 规则：

- 资料页与学习页必须从 URL `documentId` 恢复 metadata
- `weakness/detail/:id` 不能被误识别成 document 路由
- 顶部导航与侧栏不得硬编码 demo document

## 3. 全局布局约束

当前前端仍采用统一壳层，而不是为每个页面各自拼装导航。

基础结构：

```text
AppShell
├── TopNav
├── Sidebar
└── MainContent
    └── Route Page
```

职责约束：

### AppShell

- 承载全局导航与页面内容容器
- 保证上传页、资料页、学习页、未掌握点页、设置页使用统一框架
- 不得在壳层内注入 demo document 或伪造当前资料

### Sidebar

- 提供跨页面主导航
- 跳转目标必须优先绑定当前 URL 中可解析的 `documentId`
- 当当前页面无 `documentId` 时，只能回退到安全入口，不能伪造默认资料

### TopNav

- 提供当前阶段必要的顶层入口
- 与 Sidebar 一样遵守真实 `documentId` 导航规则
- 不得把 `weakness/detail/:id` 错当成 document 路由

document context 原则：

- Analysis / Study / Weakness 页面资料上下文优先来自 URL `documentId`
- 本地 session 只能做兜底，不能覆盖 URL
- 页面刷新后必须能够仅凭 URL 恢复资料上下文
- 前端不得通过 demo-document、硬编码 mock id、假 metadata 伪装“恢复成功”

## 4. 视觉方向

主视觉：

- 浅灰蓝背景
- 白色圆角卡片
- 深蓝主按钮
- 低饱和状态标签
- 深灰文字
- 低饱和边框

统一风格：

- 克制
- 干净
- 轻量
- 专注
- 学习感
- 可解释

禁止：

- 高饱和蓝色
- 黑底科技风
- 大面积渐变
- 聊天产品风格
- 监控后台风格
- 大屏数据图表
- 复杂环形图
- 过多状态色
- AI 味很重的文案
- 复杂知识图谱毛球图

页面视觉原则：

- 资料中心不要像后台上传控制台，不要网盘化
- 学习地图可以承载单元导学，不要做成复杂毛球图
- 学习工作台必须专注答题，不 dashboard 化
- 复习队列不要做成错题本或任务管理器

## 5. 数据流与状态约束

当前真实链路：

```text
PDF upload
→ documents
→ chunks
→ learning_units
→ questions
→ answer_attempts
→ weakness_items
```

设计约束：

- UploadPage 成功后必须落到真实 `documentId`
- Analysis / Study / Weakness 都必须围绕真实 document 数据工作
- `source_refs` 必须包含 `chunkId` / `page` / `excerpt`
- 原文依据展示必须来自真实 `source_refs`，不能由前端拼装假引用
- 学习闭环对象必须按真实后端数据对象组织，不能回退成只展示静态 mock

## 6. 信息层级

学习工作台必须服务于训练流程，而不是平均分配三栏注意力。

页面职责层级：

1. 资料中心：上传、解析状态、最近资料、进入学习地图
2. 学习地图：单元导学、重难点、易错点、原文范围、进入训练
3. 学习工作台：当前单元训练、题目、作答、反馈、依据、未掌握点
4. 复习队列：未掌握点复习

学习工作台推荐层级：

1. 当前学习单元
2. 当前训练步骤
3. 检查题与作答
4. 判定反馈
5. 原文依据
6. 未掌握点沉淀

### 6.1 训练状态视觉区分

StudyWorkbenchPage 有三种核心视觉状态，设计必须明确区分：

**状态一：答题前**

- 显示：学习单元、题型、进度、问题、答案输入区
- 隐藏：具体提示正文、原文依据、未掌握点、参考答案、反馈结果
- 设计目标：让用户先主动回忆，不泄露线索

**状态二：提交后（非最后一题）**

- 显示：回答、判定结果、系统反馈、遗漏点、建议复习、原文依据、新增未掌握点
- 主操作：下一题
- 设计目标：反馈清晰，引导继续

**状态三：提交后（最后一题）**

- 显示：同状态二
- 主操作：完成本轮（不再显示"下一题"）
- 完成后引导：查看复习队列、返回学习地图、继续下一个单元
- 设计目标：明确本轮结束，引导后续动作

### 6.2 不要 dashboard 化

StudyWorkbenchPage 不是资料 dashboard。设计约束：

- 不要把学习单元、题目、反馈、未掌握点平铺成信息卡片堆叠
- 必须有明确的步骤推进感
- 当前步骤应该是视觉焦点，非当前步骤应弱化或折叠
- 进度指示必须清晰（"本轮 3 / 5"，不是整份 PDF 的题数）

### 6.3 不要提前展示答案线索

答题前状态下，以下元素必须隐藏或折叠：

- 具体提示正文（"查看提示"按钮可存在，但默认不展开）
- 原文依据
- 参考答案
- 具体未掌握点
- 反馈结果

原因：主动回忆训练的核心是让用户先自己提取知识。提前看到线索会破坏训练效果。

## 7. 当前学习工作台结构说明

当前工作台仍然是三栏结构，整体更接近“信息面板式学习页”，还不是完整训练流程页。

当前结构：

```text
StudyWorkbench
├── 左侧：学习单元 / 当前资料导航
├── 中间：学习内容 / 重点 / 难点 / 原文依据
└── 右侧：题目 / 作答 / 反馈 / 未掌握点入口
```

当前各区职责：

### 左侧

- 学习单元列表
- 当前资料范围提示
- 当前进度
- 掌握状态

### 中间

- 当前学习单元标题
- 摘要
- 核心要点
- 难点
- 原文依据
- 当前训练前提示与阅读上下文

### 右侧

- 检查题
- 用户作答
- 判定结果
- 遗漏点
- 错误原因
- 原文依据
- 写入未掌握点反馈

约束：

- 当前可以保留三栏结构，但不能继续把三栏做成平均权重的信息堆叠
- 中间区域必须是当前 LearningUnit 的主阅读区
- 右侧区域必须承担 `Question` / `AnswerAttempt` / 判定反馈主链路
- 自由问答只能作为辅助入口，不能盖过训练主路径

下一阶段方向：

- P1 要把当前三栏信息面板重构为训练流程页
- 重构目标不是增加更多卡片，而是强化：

```text
理解 → 主动回忆 → 作答 → 反馈 → 原文依据 → 未掌握点 → 下一题 / 完成本轮
```

- P1 要明确区分三种页面状态（答题前 / 提交后 / 最后一题提交后）
- P1 要让进度指示清晰（"本轮 3 / 5"）
- P1 要让"返回学习地图"和"查看全部单元"职责分离

## 8. 页面级说明

### UploadPage

- 上传单个文本型 PDF
- 调用真实上传接口创建 `document`
- 上传成功后形成真实 `chunks`
- 成功后进入基于真实 `documentId` 的后续页面

### AnalysisPage

- 基于 URL `documentId` 加载 document metadata
- 读取或触发生成 LearningUnit
- 展示学习单元概览、重点、难点、原文依据摘要
- 不得脱离当前 document 单独展示假分析结果

### StudyWorkbenchPage

StudyWorkbenchPage 只负责当前学习单元的训练。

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

页面行为：

- 围绕当前 document 的 LearningUnit 展开
- 基于当前 LearningUnit 获取或生成 Question
- 提交用户答案形成 AnswerAttempt
- 展示判定反馈，并在需要时引导进入未掌握点
- 页面内展示"当前单元 2 / 6 · 查看全部单元"，打开轻量单元列表或下拉浮层
- 右上角"返回学习地图"按钮跳转完整学习地图页面
- 不要把"查看全部单元"和"返回学习地图"混用

### WeaknessPage

- 基于 URL `documentId` 展示该资料的未掌握点
- 无 `documentId` 时只允许进入汇总入口或空状态
- 不得把 detail id、mock id 或旧 session 误当成当前资料

### WeaknessDetailPage

- 展示单个 WeaknessItem 的内容、错误原因、原文依据
- 回退路径优先使用 `item.documentId`
- 应回到 `/weakness/document/:documentId`，而不是任意默认资料页

### SettingsPage

- 承载后续 DeepSeek API Key 与高级设置入口
- 当前只能表达“后续接入”与“当前规则法边界”
- 不得写成 DeepSeek 已完成或 LLM 已是默认主路径

## 9. 关键组件职责边界

### AppShell

- 统一应用壳层、主导航和内容区
- 保持页面切换时导航语义一致

### Sidebar

- 承载资料、学习、未掌握点、设置等主入口
- 链接必须与真实 `documentId` 同步

### TopNav

- 提供全局级别的当前页和主路径切换
- 不承载资料数据生成逻辑

### StudyWorkbench

- 负责组织三栏结构与学习单元切换
- 不应自己伪造 document 或 question 数据

### PracticePanel 或等价答题区域

- 承载检查题、作答、判定结果、遗漏点、错误原因
- 负责把 AnswerAttempt 结果反馈给用户
- 需要提供进入未掌握点的明确入口或提示

### SourceReferenceList 或等价引用展示区域

- 统一展示 `source_refs`
- 每条引用必须能表达页码与原文片段
- 只展示真实出处，不展示伪造引用

### WeaknessList / WeaknessDetail

- 展示 WeaknessItem 列表与详情
- 保留与 document / learning unit / question 的关联

### API client 层

- 统一封装 documents、learning-units、questions、weakness-items 等接口访问
- 前端页面通过 API client 获取真实数据，不直接拼装后端对象
- 错误状态必须显式暴露，不能 silently fallback 到 demo 数据

## 10. 当前设计问题

当前主要问题不是“缺少组件”，而是“训练流程感不够强”。

待解决：

- 三栏更像信息面板，不像训练流程
- 原文依据与反馈联动还不够强
- 用户不容易感知“下一步该做什么”
- 自由问答仍容易干扰训练主路径

## 11. UI 文案规则

必须全中文。

允许的核心术语：

- 学习单元
- 检查题
- 核心要点
- 难点
- 原文依据
- 遗漏点
- 错误原因
- 未掌握点
- 掌握状态

禁止出现：

- Workspace
- Wrong Questions
- Settings
- Shared
- 账号
- 登录
- 团队
- 会员

## 12. 当前能力边界

当前真实状态：

- LearningUnit 生成当前仍是规则法
- Question 生成当前仍是规则法
- Answer judge 当前仍是规则法
- DeepSeek / LLM 尚未接入产品主路径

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

设计口径必须明确：

- 当前题目是基于资料原文与规则模板生成的基础回忆题
- 不依赖 DeepSeek / LLM
- 用于验证 `LearningUnit → Question → AnswerAttempt → WeaknessItem` 主链路
- 不代表成熟的智能出题系统

当前不在版本范围：

- OCR
- TXT / Markdown
- 多文档
- RAG-Anything
- turbovec
- MinerU
- Docling

当前对这些能力的处理方式：

- 可以保留为后续参考
- 不得写成当前已接入
- 不得在设计稿中把它们做成当前主流程入口

## 13. 设置页设计边界

设置页当前只应表达：

- DeepSeek API Key 将在后续阶段接入
- 当前版本默认仍是规则法
- 高级检索增强只作为后续能力预留

不要在当前版本把复杂检索配置做成主流程入口。

## 14. 当前不做的设计方向

- OCR 上传体验
- 多文档知识图谱
- 向量检索控制台
- 聊天首页
- 社交式资料库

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

## 15. 当前阶段设计验收

1. 用户能明确知道当前资料是谁
2. 用户能明确知道当前学习单元是谁
3. 用户能明确知道当前训练进行到哪一步
4. 用户能看到判定结果、遗漏点、错误原因
5. 用户能看到真实原文依据
6. 用户能知道错题已进入未掌握点

## 16. 设计资产路径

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
