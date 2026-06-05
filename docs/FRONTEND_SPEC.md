# 知返 v0.1-alpha 前端开发规格

## 1. 当前开发目标

```text
把 Stitch 已确认的 5 个页面做成可运行的 React 前端静态骨架。
```

第一阶段只做：

```text
静态页面
mock 数据
页面状态切换
组件结构
UI 还原
```

不做：

```text
真实 PDF 解析
真实 DeepSeek 调用
真实 SQLite
真实检索
真实后端
Electron 打包
账号系统
通知系统
云同步
```

## 2. 技术栈

```text
React
Vite
TypeScript
Tailwind CSS
shadcn/ui
lucide-react
react-markdown
```

后续接入：

```text
KaTeX
FastAPI
SQLite FTS5
DeepSeek API
```

## 3. 路由清单

```text
/                       工作区默认页，可临时跳转到 /workspace/processing
/workspace/processing   文档处理中状态
/workspace/qa           问答与溯源
/workspace/quiz         知识测验
/wrong-questions        错题本列表，可先做静态空列表或 mock 列表
/wrong-questions/:id    错题反馈 / 错题复习
/settings               设置页
```

第一版允许单页状态切换，但代码结构必须预留路由能力。

## 4. 推荐目录结构

```text
src/
├── app/
│   ├── App.tsx
│   └── routes.tsx
├── components/
│   ├── layout/
│   │   ├── AppShell.tsx
│   │   ├── Sidebar.tsx
│   │   └── TopNav.tsx
│   ├── document/
│   │   ├── DocumentList.tsx
│   │   ├── DocumentStatusCard.tsx
│   │   └── ProcessingCard.tsx
│   ├── qa/
│   │   ├── QuestionCard.tsx
│   │   ├── QuestionInput.tsx
│   │   ├── AnswerCard.tsx
│   │   └── CitationMarker.tsx
│   ├── source/
│   │   ├── SourcePanel.tsx
│   │   └── SourceCard.tsx
│   ├── quiz/
│   │   ├── QuizCard.tsx
│   │   └── OptionCard.tsx
│   ├── review/
│   │   ├── AnswerFeedbackCard.tsx
│   │   └── ReviewSuggestionCard.tsx
│   └── settings/
│       ├── DeepSeekSettingsCard.tsx
│       ├── RetrievalModeCard.tsx
│       ├── AdvancedRetrievalSettings.tsx
│       └── DocumentSettingsCard.tsx
├── pages/
│   ├── WorkspaceProcessingPage.tsx
│   ├── WorkspaceQAPage.tsx
│   ├── WorkspaceQuizPage.tsx
│   ├── WrongQuestionsPage.tsx
│   ├── WrongReviewPage.tsx
│   └── SettingsPage.tsx
├── mock/
│   ├── documents.ts
│   ├── qa.ts
│   ├── quiz.ts
│   ├── sources.ts
│   └── settings.ts
├── styles/
│   └── globals.css
└── main.tsx
```

## 5. 页面实现要求

### 5.1 文档处理中页

路径：

```text
/workspace/processing
```

基准图：

```text
design/screenshots/01_document_processing.png
```

组件：

```text
AppShell
ProcessingCard
SourcePanel
```

数据：

```text
mock/documents.ts
```

必须显示：

```text
正在处理文档
PDF 文件名
进度条
解析中
已解析页数
已生成片段
右侧原文出处空状态
```

空状态文案：

```text
文档解析完成后，这里将显示可追溯的原文出处。
```

### 5.2 问答与溯源页

路径：

```text
/workspace/qa
```

基准图：

```text
design/screenshots/02_qa_workspace.png
```

组件：

```text
AppShell
QuestionCard
AnswerCard
CitationMarker
QuestionInput
SourcePanel
SourceCard
```

数据：

```text
mock/qa.ts
mock/sources.ts
```

必须显示：

```text
用户问题
知返 AI 解析
引用标记
生成一道单选题
继续提问输入框
右侧原文出处
页码
章节
原文片段
在阅读器中打开
```

### 5.3 知识测验页

路径：

```text
/workspace/quiz
```

基准图：

```text
design/screenshots/03_quiz_answer.png
```

组件：

```text
AppShell
QuizCard
OptionCard
SourcePanel
SourceCard
```

数据：

```text
mock/quiz.ts
mock/sources.ts
```

必须显示：

```text
当前测验
题干
A/B/C/D 四个选项
提交答案
跳过此题
编辑题目
右侧原文出处
关联文档
在阅读器中打开
```

交互：

```text
点击选项后显示已选择状态
提交按钮暂时不接真实判分
```

### 5.4 答题反馈 / 错题复习页

路径：

```text
/wrong-questions/:id
```

基准图：

```text
design/screenshots/04_wrong_review.png
```

组件：

```text
AppShell
AnswerFeedbackCard
ReviewSuggestionCard
SourcePanel
SourceCard
```

数据：

```text
mock/quiz.ts
mock/sources.ts
```

必须显示：

```text
返回错题本
错题复习
用户错误选项
正确答案
原理解析
下一题
右侧原文出处
复习建议
相关考点
在阅读器中打开
```

状态：

```text
顶部高亮：错题本
错误选项：红色状态
正确答案：绿色状态
```

### 5.5 设置页

路径：

```text
/settings
```

基准图：

```text
design/screenshots/05_settings.png
```

组件：

```text
AppShell
SettingsPage
DeepSeekSettingsCard
RetrievalModeCard
AdvancedRetrievalSettings
DocumentSettingsCard
```

数据：

```text
mock/settings.ts
```

必须显示：

```text
智能能力配置
DeepSeek API 配置
API 地址
API 密钥
默认模型
高质量模型
资料检索
当前模式：本地关键词检索
高级设置：资料检索增强
文档设置
文档存储位置
本地索引存储位置
自动提取元数据
```

高级设置：

```text
默认折叠
点击后展开
普通用户可以保持关闭
```

## 6. 统一组件 props 建议

### SourceCard

```ts
export type SourceCardProps = {
  index: number
  documentTitle: string
  page: number
  section?: string
  excerpt: string
}
```

### QuizCard

```ts
export type QuizOption = {
  key: 'A' | 'B' | 'C' | 'D'
  text: string
}

export type QuizCardProps = {
  title?: string
  question: string
  options: QuizOption[]
  selectedOption?: QuizOption['key']
  onSelect?: (key: QuizOption['key']) => void
}
```

### AnswerFeedbackCard

```ts
export type AnswerFeedbackCardProps = {
  question: string
  options: QuizOption[]
  userAnswer: QuizOption['key']
  correctAnswer: QuizOption['key']
  explanation: string
}
```

## 7. 样式约束

```text
主色：墨绿
背景：纸白
卡片：白色
文字：深灰
边框：低饱和浅灰
错误：低饱和红
正确：低饱和绿
```

禁止：

```text
高饱和蓝色
知乎蓝
大面积渐变
黑底科技风
```

## 8. 验收命令

```bash
npm install
npm run dev
npm run build
```

## 9. 验收标准

```text
1. npm install 可以安装依赖。
2. npm run dev 可以启动。
3. npm run build 可以通过。
4. 5 个页面都能访问。
5. 顶部导航高亮正确。
6. 问答、测验、错题反馈页右侧都有“原文出处”。
7. 设置页高级检索增强默认折叠。
8. UI 全中文。
9. 不出现账号、通知、Shared、Workspace、云同步、团队、会员。
10. 不出现真实 API 调用。
11. 不出现真实 PDF 解析。
12. mock 数据集中管理。
13. 组件清晰拆分。
14. 图标统一使用 lucide-react。
15. 不使用 emoji。
16. 不使用蓝色知乎风。
```
