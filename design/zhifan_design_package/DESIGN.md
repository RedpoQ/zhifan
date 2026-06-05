# 知返 / Local Knowledge Studio v0.1-alpha 前端设计规范

## 1. 产品视觉定位

```text
产品名称：知返 / Local Knowledge Studio
版本：v0.1-alpha
定位：本地知识学习工具
核心任务：PDF 阅读、问答溯源、单题测验、错题复习、回到原文
```

视觉关键词：

```text
本地学习工具
资料阅读
原文可验证
错题复习
安静
克制
长期使用
```

不做：

```text
社交产品
协作空间
知识社区
监控后台
企业 SaaS
云端网盘
会员中心
```

## 2. 颜色规范

主视觉方向：

```text
主色：墨绿
背景色：纸白
卡片色：白色
正文色：深灰
辅助文字：中灰
边框：低饱和浅灰 / 浅绿灰
错误色：低饱和红
正确色：低饱和绿
警告色：低饱和橙
```

参考色值：

```text
paper-bg:        #FAF9F6
card-bg:         #FFFFFF
primary-green:   #0F766E
primary-dark:    #115E59
text-main:       #111827
text-secondary:  #4B5563
text-muted:      #6B7280
border-soft:     #E5E7EB
border-green:    #CCFBF1
success-bg:      #ECFDF5
success-border:  #A7F3D0
success-text:    #047857
error-bg:        #FEF2F2
error-border:    #FECACA
error-text:      #B91C1C
warning-bg:      #FFFBEB
warning-border:  #FDE68A
warning-text:    #92400E
```

禁止：

```text
高饱和蓝色
知乎蓝
大面积渐变
强烈霓虹色
黑底科技风
监控后台风
社交产品风
```

## 3. 字体与排版

字体：

```text
中文：系统默认中文字体，优先 PingFang SC / Microsoft YaHei / Noto Sans CJK
英文：Inter / system-ui
不使用花哨字体
不强依赖外部字体文件
```

字号：

```text
页面主标题：20px–24px，600
卡片标题：16px–18px，600
正文：14px–16px，400
辅助文字：12px–14px，400
按钮文字：14px，500
```

排版密度：

```text
中低密度
留白充足
卡片间距稳定
右侧原文出处不可拥挤
长文本行高不低于 1.6
```

## 4. 全局布局

基础结构：

```text
AppShell
├── TopNav
├── Sidebar
└── MainContent
    ├── 主内容区
    └── SourcePanel
```

布局规则：

```text
左侧导航：固定宽度，约 240px–260px
顶部导航：固定高度，约 56px–64px
主内容区：自适应宽度
右侧原文出处：固定宽度，约 320px–360px
```

右侧原文出处优先级：

```text
问答页：必须显示
测验页：必须显示
错题反馈页：必须显示
处理中页：显示空状态
设置页：不显示
```

## 5. 顶部导航

顶部只保留：

```text
工作区
错题本
设置
```

高亮规则：

```text
/                      → 工作区
/workspace/processing  → 工作区
/workspace/qa          → 工作区
/workspace/quiz        → 工作区
/wrong-questions       → 错题本
/wrong-questions/:id   → 错题本
/settings              → 设置
```

禁止出现：

```text
头像
邮箱
通知铃铛
登录
注册
会员
团队
云同步
Shared
Workspace
Wrong Questions
Settings
```

## 6. 左侧导航

左侧导航：

```text
上传 PDF
全部资料
最近学习
本地归档
帮助
存储位置
```

左侧导航气质：

```text
像本地资料管理工具
不是社交工作台
不是云盘
不是 Notion 工作区
```

高亮建议：

```text
默认工作区：最近学习
文档处理中：最近学习或不强制高亮分类
错题复习：错题本
设置页：不强制左侧高亮
```

## 7. 页面设计

### 7.1 文档处理中页

基准图：

```text
design/screenshots/01_document_processing.png
```

页面目标：

```text
让用户知道 PDF 正在被解析，并看到解析进度。
```

主要元素：

```text
文件名
解析状态
进度条
已解析页数
已生成片段数
处理中提示
右侧原文出处空状态
```

推荐结构：

```text
主内容区
├── ProcessingCard
│   ├── 文件图标
│   ├── 标题：正在处理文档
│   ├── 文件名
│   ├── 进度条
│   ├── 状态：解析中
│   ├── 已解析页数
│   └── 已生成片段数

右侧
└── SourcePanel
    └── 空状态：文档解析完成后，这里将显示可追溯的原文出处。
```

状态样例：

```text
文件名：深度学习导论.pdf
状态：解析中
已解析页数：12
已生成片段：48
```

验收：

```text
顶部高亮：工作区
右侧标题：原文出处
无账号、无通知、无 URL、无英文污染
```

### 7.2 问答与溯源页

基准图：

```text
design/screenshots/02_qa_workspace.png
```

页面目标：

```text
让用户基于 PDF 提问，并看到答案来自哪些原文片段。
```

主要元素：

```text
用户问题
知返 AI 解析
引用标记
生成一道单选题按钮
继续提问输入框
右侧原文出处
```

推荐结构：

```text
主内容区
├── QuestionCard
│   └── 用户问题
├── AnswerCard
│   ├── 知返 AI 解析
│   ├── CitationMarker
│   └── 生成一道单选题
└── QuestionInput

右侧
└── SourcePanel
    ├── SourceCard
    └── SourceCard
```

SourceCard 必须包含：

```text
出处编号
页码
章节
原文片段
在阅读器中打开
```

引用标记格式：

```text
1
2
```

最终 React 实现中建议渲染为：

```text
[出处 1]
[出处 2]
```

禁止使用：

```text
Source 1
Reference
Citation
```

### 7.3 知识测验页

基准图：

```text
design/screenshots/03_quiz_answer.png
```

页面目标：

```text
让用户基于原文回答一道单选题。
```

主要元素：

```text
当前测验
题干
A/B/C/D 选项
提交答案
跳过此题
编辑题目
右侧原文出处
关联文档
在阅读器中打开
```

推荐结构：

```text
主内容区
└── QuizCard
    ├── 当前测验
    ├── 题干
    ├── OptionCard A
    ├── OptionCard B
    ├── OptionCard C
    ├── OptionCard D
    ├── 提交答案
    ├── 跳过此题
    └── 编辑题目

右侧
└── SourcePanel
    └── SourceCard
```

选项状态：

```text
默认
悬停
已选择
禁用
```

### 7.4 答题反馈 / 错题复习页

基准图：

```text
design/screenshots/04_wrong_review.png
```

页面目标：

```text
让用户知道错在哪里，并能回到原文复习。
```

主要元素：

```text
回答错误
用户错误选项
正确答案
原理解析
复习建议
相关考点
下一题
返回错题本
右侧原文出处
```

推荐结构：

```text
主内容区
├── 返回错题本
├── AnswerFeedbackCard
│   ├── 题干
│   ├── 用户选择
│   ├── 正确答案
│   └── 原理解析
├── ReviewSuggestionCard
│   ├── 复习建议
│   └── 相关考点
└── 下一题

右侧
└── SourcePanel
    ├── SourceCard
    └── ReviewSuggestionCard 或相关考点卡片
```

颜色规则：

```text
错误选项：低饱和红
正确答案：低饱和绿
解释内容：正常正文色
复习建议：浅色卡片
```

禁止：

```text
题库
考试中心
排行榜
得分 PK
```

### 7.5 设置页

基准图：

```text
design/screenshots/05_settings.png
```

页面目标：

```text
让用户只配置 DeepSeek API Key，同时把复杂检索能力藏到高级设置。
```

主要结构：

```text
设置页
├── 智能能力配置
│   └── DeepSeekSettingsCard
├── 资料检索
│   └── RetrievalModeCard
├── 高级设置：资料检索增强
│   └── AdvancedRetrievalSettings
└── 文档设置
    └── DocumentSettingsCard
```

DeepSeekSettingsCard：

```text
API 地址（API Base URL）
API 密钥（API Key）
默认模型
高质量模型
思考模式
```

默认值：

```text
API 地址：https://api.deepseek.com
默认模型：deepseek-v4-flash
高质量模型：deepseek-v4-pro
思考模式：关闭
```

资料检索：

```text
当前模式：本地关键词检索
第一版默认使用本地关键词检索查找原文出处，无需额外配置。
```

高级设置默认折叠：

```text
高级设置：资料检索增强
```

说明文案：

```text
资料较长、概念复杂或检索不准时，可开启语义检索。
开启后可能需要额外 API Key，并产生少量调用费用。
普通用户可保持关闭。
```

高级设置字段：

```text
开启语义检索
检索模型提供方
阿里云百炼 text-embedding-v4
火山方舟 Doubao-embedding
本地 BGE-M3
API 地址
API 密钥
检索模型名称
检索数量上限（top_k）
分片大小（chunk size）
分片重叠（chunk overlap）
```

文档设置：

```text
文档存储位置
本地索引存储位置
自动提取元数据
```

## 8. 组件规格

```text
AppShell
Sidebar
TopNav
DocumentList
DocumentStatusCard
ProcessingCard
QuestionInput
QuestionCard
AnswerCard
CitationMarker
SourcePanel
SourceCard
QuizCard
OptionCard
AnswerFeedbackCard
ReviewSuggestionCard
SettingsPage
DeepSeekSettingsCard
RetrievalModeCard
AdvancedRetrievalSettings
DocumentSettingsCard
```

### AppShell

职责：

```text
提供全局布局。
包含顶部导航、左侧导航、主内容区。
```

不负责：

```text
业务逻辑
真实数据请求
PDF 解析
API 调用
```

### SourcePanel

职责：

```text
统一展示原文出处。
```

必须支持：

```text
空状态
单条出处
多条出处
页码
章节
原文片段
打开阅读器按钮
```

### SourceCard

字段：

```ts
type SourceCardProps = {
  index: number
  documentTitle: string
  page: number
  section?: string
  excerpt: string
}
```

显示文案：

```text
出处 1
第 12 页
第二章 工作记忆
原文片段
在阅读器中打开
```

### QuizCard

字段：

```ts
type QuizCardProps = {
  question: string
  options: {
    key: "A" | "B" | "C" | "D"
    text: string
  }[]
  selectedOption?: string
}
```

### AnswerFeedbackCard

字段：

```ts
type AnswerFeedbackCardProps = {
  question: string
  userAnswer: string
  correctAnswer: string
  explanation: string
}
```

## 9. mock 数据规格

建议目录：

```text
src/mock/documents.ts
src/mock/qa.ts
src/mock/quiz.ts
src/mock/sources.ts
src/mock/settings.ts
```

当前包中已经提供 mock 参考文件：

```text
mock/documents.ts
mock/qa.ts
mock/quiz.ts
mock/sources.ts
mock/settings.ts
```

## 10. 禁止项

```text
Shared
Workspace
Wrong Questions
Settings
Upload PDF
All Documents
Recently Read
Archives
Help
Storage
用户头像
通知铃铛
邮箱
账号
登录
云同步
团队
会员
URL 调试文本
随机字符串
真实 API 调用
真实 PDF 解析
真实 SQLite
真实后端
```

## 11. 验收标准

```text
1. 5 个页面都能在前端访问或通过状态切换进入。
2. 顶部导航只有：工作区 / 错题本 / 设置。
3. 顶部导航高亮正确。
4. 左侧导航只有：上传 PDF / 全部资料 / 最近学习 / 本地归档 / 帮助 / 存储位置。
5. 问答页、测验页、错题反馈页右侧都有“原文出处”。
6. 文档处理中页右侧有“原文出处”空状态。
7. 设置页“高级设置：资料检索增强”默认折叠。
8. UI 全中文，允许产品副标题 Local Knowledge Studio。
9. 不出现账号、通知、Shared、Workspace、云同步、团队、会员。
10. 不出现真实 API 调用。
11. 不出现真实 PDF 解析。
12. mock 数据集中管理。
13. 代码组件清晰拆分。
14. 图标统一使用 lucide-react。
15. 不使用 emoji。
16. 不使用知乎蓝。
```
