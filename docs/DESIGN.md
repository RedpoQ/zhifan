# 知返 / Zhifan Learning v0.1-alpha 前端设计规范

## 1. 产品视觉定位

```text
产品名称：知返 / Zhifan Learning
版本：v0.1-alpha
定位：基于资料的 AI 学习训练系统
核心任务：单文档上传、学习单元生成、主动检查、答案判定、未掌握点沉淀、复习闭环
```

视觉关键词：

```text
学习工作台
主动训练
原文可验证
掌握度反馈
安静
克制
长期使用
```

不做：

```text
聊天产品
社交产品
协作空间
知识社区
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
大面积渐变
强烈霓虹色
黑底科技风
监控后台风
社交产品风
聊天软件风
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
长文本行高不低于 1.6
右侧练习区信息分层清楚
```

## 4. 全局布局

基础结构：

```text
AppShell
├── TopNav
├── Sidebar
└── MainContent
    └── PageContent
```

学习工作台布局：

```text
StudyWorkbench
├── 左侧：LearningUnitList
├── 中间：LearningUnitDetail
└── 右侧：PracticePanel
```

布局规则：

```text
顶部导航：固定高度，约 56px–64px
全局侧栏：固定宽度，约 220px–240px
学习单元列表：约 260px–300px
学习单元内容区：主阅读区，自适应宽度
右侧练习区：约 360px–420px
```

关键原则：

```text
聊天框不能占据中心位置
学习单元内容必须占据中间主区域
原文依据必须可见，但服务于学习内容和判定反馈
右侧区域优先承载主动提问、作答、判定与反馈
```

## 5. 顶部导航

顶部只保留：

```text
工作台
未掌握点
设置
```

高亮规则：

```text
/                       → 工作台
/analysis               → 工作台
/study/:documentId      → 工作台
/weakness               → 未掌握点
/weakness/:id           → 未掌握点
/settings               → 设置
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
上传资料
当前资料
未掌握点
设置
```

左侧导航气质：

```text
像本地学习工具
不是云盘
不是 Notion 工作区
不是聊天应用
```

## 7. 页面设计

### 7.1 上传与解析页

页面目标：

```text
让用户上传单个文本型 PDF，并清楚看到解析、chunk 切分、学习单元生成状态。
```

主要元素：

```text
上传区域
文件名
解析状态
学习单元生成状态
chunk 数量
开始学习按钮
```

### 7.2 资料分析结果页

页面目标：

```text
让用户在开始训练前先看到文档结构、学习单元概览、重点、难点和原文依据。
```

主要元素：

```text
文档概览
学习单元列表
学习单元标题
核心要点
难点提示
原文引用摘要
进入学习工作台
```

### 7.3 学习工作台

页面目标：

```text
让用户围绕单个学习单元完成“阅读理解 → 主动检测 → 答案判定 → 错误沉淀”。
```

主要结构：

```text
左侧
├── 学习单元列表
├── 掌握状态标签
└── 当前进度

中间
├── 学习单元标题
├── 摘要
├── 核心要点
├── 难点
└── 原文引用

右侧
├── AI 主动检查题
├── 用户作答输入区
├── 判定结果
├── 遗漏点
├── 错误原因
└── 加入未掌握点提示
```

要求：

```text
右侧是训练区，不是自由聊天主面板
自由问答如保留，只能作为辅助入口
判定反馈必须直接关联当前学习单元
```

### 7.4 未掌握点页

页面目标：

```text
让用户知道自己哪里没掌握，以及下次该复习什么。
```

主要元素：

```text
未掌握点列表
来源学习单元
对应题目
用户答案
遗漏点
错误原因
原文依据
复习状态
```

### 7.5 设置页

页面目标：

```text
让用户完成最小模型配置，并看到当前版本的边界。
```

主要结构：

```text
设置页
├── DeepSeek 配置
├── 文档处理说明
└── 高级设置（默认折叠）
```

## 8. 组件规格

```text
AppShell
Sidebar
TopNav
UploadCard
DocumentStatusCard
LearningUnitList
LearningUnitListItem
LearningUnitDetailCard
SourceReferenceList
PracticePanel
QuestionCard
AnswerComposer
JudgmentFeedbackCard
WeaknessList
WeaknessCard
SettingsPage
DeepSeekSettingsCard
AdvancedSettingsCard
```

### PracticePanel

职责：

```text
承载主动检查题、用户作答、判定反馈。
```

必须支持：

```text
系统出题
用户输入答案
显示正确 / 部分正确 / 错误 / 不知道
显示遗漏点和错误原因
提示已记录到未掌握点
```

### SourceReferenceList

职责：

```text
统一展示当前学习单元或判定反馈关联的原文依据。
```

必须支持：

```text
单条引用
多条引用
页码
章节
原文片段
```

## 9. mock 数据规格

建议目录：

```text
src/mock/documents.ts
src/mock/learningUnits.ts
src/mock/questions.ts
src/mock/answerAttempts.ts
src/mock/weakness.ts
src/mock/settings.ts
```

## 10. 禁止项

```text
聊天框居中主导页面
问答页作为首页
多文档知识图谱
Obsidian 双链主界面
企业协作入口
账号、通知、团队、会员
真实 API 调用
真实 PDF 解析
真实 SQLite
```

## 11. 验收标准

```text
1. 用户能上传单个资料并进入解析状态。
2. 资料解析完成后，用户能看到学习单元概览。
3. 学习工作台必须是三栏结构：左侧学习单元，中间学习内容，右侧训练反馈。
4. 中间区域必须展示重点、难点、原文引用。
5. 右侧区域必须展示检查题、用户作答、判定反馈。
6. 判定结果必须包含正确 / 部分正确 / 错误 / 不知道。
7. 错误或部分正确时，必须能看到遗漏点和错误原因。
8. 未掌握点页面必须能看到待复习内容。
9. UI 全中文。
10. 不出现账号、通知、Shared、Workspace、云同步、团队、会员。
11. 不把自由问答作为首页或主路径。
12. 不使用 emoji。
```
