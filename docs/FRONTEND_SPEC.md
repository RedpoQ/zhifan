# 知返 v0.1-alpha 前端开发规格

## 1. 当前开发目标

```text
做出围绕“单文档学习闭环”的 React 前端骨架，让用户能从上传资料进入学习工作台，并完成最小训练流程。
```

第一阶段只做：

```text
静态页面
mock 数据
页面状态切换
组件结构
学习工作台三栏布局
```

不做：

```text
真实 PDF 解析
真实 DeepSeek 调用
真实 SQLite
真实检索
Electron 打包
账号系统
通知系统
云同步
```

## 2. 技术栈

```text
Vite
React
TypeScript
Tailwind CSS
shadcn/ui
lucide-react
react-router-dom
```

后续接入：

```text
FastAPI
SQLite FTS5
DeepSeek API
```

## 3. 路由清单

```text
/                         上传资料 / 默认入口
/analysis/:documentId     资料分析结果页
/study/:documentId        学习工作台
/weakness                 未掌握点列表
/weakness/:id             未掌握点详情 / 复习反馈
/settings                 设置页
```

自由问答如果保留，应作为 `/study/:documentId` 右侧训练区的辅助模式，而不是单独主页面。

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
│   │   ├── UploadCard.tsx
│   │   ├── DocumentStatusCard.tsx
│   │   └── AnalysisSummaryCard.tsx
│   ├── learning-unit/
│   │   ├── LearningUnitList.tsx
│   │   ├── LearningUnitListItem.tsx
│   │   ├── LearningUnitDetailCard.tsx
│   │   └── SourceReferenceList.tsx
│   ├── practice/
│   │   ├── PracticePanel.tsx
│   │   ├── QuestionCard.tsx
│   │   ├── AnswerComposer.tsx
│   │   └── JudgmentFeedbackCard.tsx
│   ├── weakness/
│   │   ├── WeaknessList.tsx
│   │   └── WeaknessCard.tsx
│   └── settings/
│       ├── DeepSeekSettingsCard.tsx
│       └── AdvancedSettingsCard.tsx
├── pages/
│   ├── UploadPage.tsx
│   ├── AnalysisPage.tsx
│   ├── StudyWorkbenchPage.tsx
│   ├── WeaknessPage.tsx
│   ├── WeaknessDetailPage.tsx
│   └── SettingsPage.tsx
├── mock/
│   ├── documents.ts
│   ├── learningUnits.ts
│   ├── questions.ts
│   ├── answerAttempts.ts
│   ├── weakness.ts
│   └── settings.ts
├── styles/
│   └── globals.css
└── main.tsx
```

## 5. 页面实现要求

### 5.1 上传资料页

路径：

```text
/
```

组件：

```text
AppShell
UploadCard
DocumentStatusCard
```

必须显示：

```text
上传单个资料
文件名
解析状态
chunk 切分状态
学习单元生成状态
开始学习入口
```

### 5.2 资料分析结果页

路径：

```text
/analysis/:documentId
```

组件：

```text
AppShell
AnalysisSummaryCard
LearningUnitList
```

必须显示：

```text
文档标题
学习单元数量
每个学习单元的标题
重点
难点
原文引用摘要
进入学习工作台按钮
```

### 5.3 学习工作台

路径：

```text
/study/:documentId
```

组件：

```text
AppShell
LearningUnitList
LearningUnitDetailCard
SourceReferenceList
PracticePanel
QuestionCard
AnswerComposer
JudgmentFeedbackCard
```

必须显示：

```text
左侧学习单元列表
中间当前学习单元内容
重点 / 难点 / 原文引用
右侧检查题
用户答案输入
判定结果
遗漏点
错误原因
加入未掌握点提示
```

交互要求：

```text
默认由系统主动发起检查题
用户提交答案后显示正确 / 部分正确 / 错误 / 不知道
自由问答如存在，只能是右侧辅助标签页，不得替代主动检查流程
```

### 5.4 未掌握点页

路径：

```text
/weakness
/weakness/:id
```

组件：

```text
AppShell
WeaknessList
WeaknessCard
```

必须显示：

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

### 5.5 设置页

路径：

```text
/settings
```

组件：

```text
AppShell
SettingsPage
DeepSeekSettingsCard
AdvancedSettingsCard
```

必须显示：

```text
DeepSeek API 配置
当前版本只支持单文档学习闭环的说明
高级设置默认折叠
```

## 6. 统一组件 props 建议

### LearningUnitListItem

```ts
export type LearningUnitListItemProps = {
  id: string
  title: string
  masteryState: "not_started" | "learning" | "partial" | "mastered"
  isActive?: boolean
}
```

### QuestionCard

```ts
export type QuestionCardProps = {
  id: string
  type: "recall" | "understanding" | "explanation" | "comparison"
  stem: string
  sourceRefIds: string[]
}
```

### JudgmentFeedbackCard

```ts
export type JudgmentFeedbackCardProps = {
  result: "correct" | "partial" | "wrong" | "unknown"
  missingPoints: string[]
  errorReason?: string
  sourceRefs: {
    page: number
    excerpt: string
  }[]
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
大面积渐变
黑底科技风
聊天软件主界面风格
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
4. 上传页、分析页、学习工作台、未掌握点页、设置页都能访问。
5. 学习工作台必须是左中右三栏结构。
6. 中间区域必须展示学习单元重点、难点、原文引用。
7. 右侧区域必须展示检查题、用户作答、判定反馈。
8. 判定反馈必须包含正确 / 部分正确 / 错误 / 不知道。
9. 部分正确或错误时必须看到遗漏点和错误原因。
10. 未掌握点页面必须能看到待复习内容。
11. UI 全中文。
12. 不出现账号、通知、Shared、Workspace、云同步、团队、会员。
13. 不把自由问答作为主页面。
14. mock 数据集中管理。
15. 图标统一使用 lucide-react。
16. 不使用 emoji。
```
