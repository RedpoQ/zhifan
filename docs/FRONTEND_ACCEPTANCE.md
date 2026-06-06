# 前端静态骨架验收报告

## 1. 阶段结论

当前前端静态骨架通过验收。

已完成全局应用外壳、5 个核心页面、右侧原文出处统一展示、设置页高级设置默认折叠，以及 mock 数据集中管理。

## 2. 已实现路由

- `/`
- `/workspace/processing`
- `/workspace/qa`
- `/workspace/quiz`
- `/wrong-questions`
- `/wrong-questions/:id`
- `/settings`

其中 `/` 会重定向到 `/workspace/processing`。

## 3. 已实现页面

- 文档处理中页
- 问答与溯源页
- 知识测验页
- 错题本入口页
- 答题反馈 / 错题复习页
- 设置页

## 4. 已实现组件

- AppShell
- Sidebar
- TopNav
- ProcessingCard
- DocumentStatusCard
- QuestionInput
- AnswerCard
- CitationMarker
- SourcePanel
- SourceCard
- QuizCard
- OptionCard
- AnswerFeedbackCard
- ReviewSuggestionCard
- DeepSeekSettingsCard
- RetrievalModeCard
- AdvancedRetrievalSettings
- DocumentSettingsCard

## 5. mock 数据位置

当前 mock 数据集中在：

`frontend/src/mock/`

## 6. 验收命令

```bash
cd frontend
npm run build
```

## 7. 已知限制

- 当前不接真实后端
- 当前不解析真实 PDF
- 当前不调用 DeepSeek
- 当前不做 SQLite
- 当前不做真实检索
- 当前不保存真实错题
- 当前不做 Electron 打包

## 8. 下一阶段

下一阶段是：

FastAPI mock API 阶段。
