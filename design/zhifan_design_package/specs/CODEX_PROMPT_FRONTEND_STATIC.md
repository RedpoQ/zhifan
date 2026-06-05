# 给 Codex 的前端静态骨架开发提示词

```text
你现在负责开发“知返 / Local Knowledge Studio v0.1-alpha”的前端静态骨架。

当前任务不是做完整产品，而是根据已确认的 PRD、DESIGN.md、FRONTEND_SPEC.md 和 5 张 Stitch 基准截图，生成可运行的前端页面骨架。

必须先阅读：

- DESIGN.md
- specs/FRONTEND_SPEC.md
- design/screenshots/01_document_processing.png
- design/screenshots/02_qa_workspace.png
- design/screenshots/03_quiz_answer.png
- design/screenshots/04_wrong_review.png
- design/screenshots/05_settings.png

Stitch 导出的 code.html 只作为视觉参考，不要直接复制成最终工程。

技术栈要求：

- React
- Vite
- TypeScript
- Tailwind CSS
- shadcn/ui
- lucide-react
- react-markdown

第一阶段只实现：

- 前端静态骨架
- 页面状态切换或基础路由
- mock 数据
- 组件结构
- UI 还原

禁止实现：

- 真实 PDF 解析
- 真实 DeepSeek 调用
- 真实 SQLite
- 真实检索
- 真实后端
- Electron 打包
- 账号系统
- 通知系统
- 云同步
- 团队协作
- 会员系统

页面路由：

/                       工作区默认页，可临时跳转到 /workspace/processing
/workspace/processing   文档处理中状态
/workspace/qa           问答与溯源
/workspace/quiz         知识测验
/wrong-questions        错题本列表，可先做 mock 列表
/wrong-questions/:id    错题反馈 / 错题复习
/settings               设置页

顶部导航只保留：

- 工作区
- 错题本
- 设置

左侧导航只保留：

- 上传 PDF
- 全部资料
- 最近学习
- 本地归档
- 帮助
- 存储位置

禁止出现以下内容：

- Shared
- Workspace
- Wrong Questions
- Settings
- Upload PDF
- All Documents
- Recently Read
- Archives
- Help
- Storage
- 用户头像
- 通知铃铛
- 邮箱
- 账号
- 登录
- 云同步
- 团队
- 会员
- URL 调试文本
- 随机字符串

视觉要求：

- 墨绿主色
- 纸白背景
- 白色卡片
- 深灰文字
- 低饱和边框
- 安静、克制、本地学习工具气质
- 不要高饱和蓝色
- 不要知乎式蓝底白字“知”
- 不要社交产品风格
- 不要监控后台风格

统一术语：

- 原文出处
- 在阅读器中打开
- 生成一道单选题
- 提交答案
- 跳过此题
- 编辑题目
- 回答错误
- 正确答案
- 原理解析
- 复习建议
- 相关考点

允许保留的技术英文括号：

- API 地址（API Base URL）
- API 密钥（API Key）
- 检索数量上限（top_k）
- 分片大小（chunk size）
- 分片重叠（chunk overlap）

需要实现的组件：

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

mock 数据集中放在：

src/mock/documents.ts
src/mock/qa.ts
src/mock/quiz.ts
src/mock/sources.ts
src/mock/settings.ts

页面要求：

1. 文档处理中页

路径：/workspace/processing
基准图：design/screenshots/01_document_processing.png

功能：
- 显示文件名
- 显示“正在处理文档”
- 显示进度条
- 显示“解析中”
- 显示已解析页数
- 显示已生成片段数
- 右侧原文出处为空状态

空状态文案：
文档解析完成后，这里将显示可追溯的原文出处。

顶部高亮：工作区

2. 问答与溯源页

路径：/workspace/qa
基准图：design/screenshots/02_qa_workspace.png

功能：
- 显示用户问题
- 显示知返 AI 解析
- 显示引用标记
- 显示“生成一道单选题”
- 底部继续提问输入框
- 右侧显示原文出处
- 原文出处包含页码、文档章节、原文片段
- 必须有“在阅读器中打开”

顶部高亮：工作区

3. 知识测验页

路径：/workspace/quiz
基准图：design/screenshots/03_quiz_answer.png

功能：
- 显示当前测验
- 显示一道单选题
- A/B/C/D 四个选项
- 提交答案
- 跳过此题
- 编辑题目
- 右侧原文出处
- 关联文档
- 在阅读器中打开

顶部高亮：工作区

4. 答题反馈 / 错题复习页

路径：/wrong-questions/:id
基准图：design/screenshots/04_wrong_review.png

功能：
- 显示返回错题本
- 显示错题复习
- 用户错误选项用红色状态
- 正确答案用绿色状态
- 显示原理解析
- 显示下一题
- 右侧原文出处
- 复习建议
- 相关考点
- 在阅读器中打开

顶部高亮：错题本

注意：
- 没有“题库”概念
- 只叫“错题本”

5. 设置页

路径：/settings
基准图：design/screenshots/05_settings.png

功能结构：

智能能力配置
- DeepSeek API 配置
- API 地址：https://api.deepseek.com
- API 密钥
- 默认模型：deepseek-v4-flash
- 高质量模型：deepseek-v4-pro
- 思考模式：关闭

资料检索
- 当前模式：本地关键词检索
- 说明：第一版默认使用本地关键词检索查找原文出处，无需额外配置。

高级设置：资料检索增强
- 默认折叠
- 说明文案：
  资料较长、概念复杂或检索不准时，可开启语义检索。
  开启后可能需要额外 API Key，并产生少量调用费用。
  普通用户可保持关闭。
- 开启语义检索
- 检索模型提供方
- 阿里云百炼 text-embedding-v4
- 火山方舟 Doubao-embedding
- 本地 BGE-M3
- API 地址
- API 密钥
- 检索模型名称
- 检索数量上限（top_k）
- 分片大小（chunk size）
- 分片重叠（chunk overlap）

文档设置
- 文档存储位置
- 本地索引存储位置
- 自动提取元数据

验收标准：

1. npm install 可以安装依赖。
2. npm run dev 可以启动。
3. npm run build 可以通过。
4. 所有页面可以访问或通过状态切换进入。
5. 顶部导航高亮正确。
6. 问答、测验、错题反馈页右侧都有“原文出处”。
7. 设置页高级检索增强默认折叠。
8. UI 全中文。
9. 不出现账号、通知、Shared、Workspace、云同步、团队、会员。
10. 不出现真实 API 调用。
11. 不出现真实 PDF 解析。
12. mock 数据集中管理。
13. 代码组件清晰拆分。
14. 图标统一使用 lucide-react。
15. 不使用 emoji。
16. 不使用蓝色知乎风。
```
