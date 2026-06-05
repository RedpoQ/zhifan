# AGENTS.md

# 知返 / Local Knowledge Studio v0.1-alpha

## 1. Project Summary

知返是一个本地学习工具，面向个人 PDF 资料阅读、原文问答、单选题生成和错题复习。

v0.1-alpha 核心闭环：

上传 PDF
→ 文档解析
→ 本地检索原文
→ DeepSeek 基于原文回答
→ 展示原文出处
→ 生成一道单选题
→ 用户作答
→ 判分
→ 错题复习
→ 回到原文

## 2. Current Phase

当前阶段只做：

前端静态骨架。

允许做：

- React + Vite + TypeScript 前端项目
- Tailwind CSS
- shadcn/ui
- lucide-react
- react-router-dom
- mock 数据
- 页面路由
- 组件拆分
- UI 还原

禁止做：

- 真实 PDF 解析
- 真实 DeepSeek 调用
- 真实 SQLite
- 真实本地检索
- FastAPI 后端
- Electron 打包
- 账号系统
- 通知系统
- 云同步
- 团队协作
- 会员系统

## 3. Repository Structure

重要目录：

```text
docs/                         项目文档
docs/PRD.md                   产品需求
docs/DESIGN.md                前端设计规范
docs/FRONTEND_SPEC.md         前端开发规格
docs/DEV_PLAN.md              开发计划
docs/DECISIONS.md             产品与技术决策记录
docs/CHANGELOG_DEV.md         开发日志
docs/prompts/                 给 coding agent 使用的提示词

design/zhifan_design_package/ 前端设计包
frontend/                     React 前端项目，当前阶段主要开发目录
backend/                      后续 FastAPI 后端，当前不要开发
data/                         后续本地文档、索引、错题数据
scripts/                      后续脚本
tmp/                          临时文件，不要提交
```

## 4. Read Order Before Work

开始任何开发前，先按顺序读取：

1. `docs/PRD.md`
2. `docs/DESIGN.md`
3. `docs/FRONTEND_SPEC.md`
4. `docs/DEV_PLAN.md`
5. `docs/DECISIONS.md`
6. `docs/CHANGELOG_DEV.md`
7. `docs/prompts/CODEX_FRONTEND_STATIC.md`

如果只做前端静态骨架，优先读取：

1. `docs/DESIGN.md`
2. `docs/FRONTEND_SPEC.md`
3. `design/zhifan_design_package/design/screenshots/`
4. `design/zhifan_design_package/mock/`

不要为了理解当前任务扫描整个仓库。

## 5. Frontend Target

技术栈：

* React
* Vite
* TypeScript
* Tailwind CSS
* shadcn/ui
* lucide-react
* react-router-dom

页面：

* `/workspace/processing`
* `/workspace/qa`
* `/workspace/quiz`
* `/wrong-questions/:id`
* `/settings`

默认首页 `/` 应进入工作区。

## 6. Required Components

必须拆分组件：

* AppShell
* Sidebar
* TopNav
* DocumentList
* DocumentStatusCard
* ProcessingCard
* QuestionInput
* AnswerCard
* CitationMarker
* SourcePanel
* SourceCard
* QuizCard
* OptionCard
* AnswerFeedbackCard
* ReviewSuggestionCard
* SettingsPage
* DeepSeekSettingsCard
* RetrievalModeCard
* AdvancedRetrievalSettings
* DocumentSettingsCard

## 7. UI Language Rules

UI 必须使用中文。

顶部导航只允许：

* 工作区
* 错题本
* 设置

左侧导航只允许：

* 上传 PDF
* 全部资料
* 最近学习
* 本地归档
* 帮助
* 存储位置

核心术语：

* 原文出处
* 在阅读器中打开
* 生成一道单选题
* 提交答案
* 跳过此题
* 编辑题目
* 回答错误
* 正确答案
* 原理解析
* 复习建议
* 相关考点

禁止出现：

* Shared
* Workspace
* Wrong Questions
* Settings
* Upload PDF
* All Documents
* Recently Read
* Archives
* Help
* Storage
* 用户头像
* 通知铃铛
* 邮箱
* 账号
* 登录
* 云同步
* 团队
* 会员
* URL 调试文本
* 随机字符串

## 8. Visual Direction

视觉要求：

* 墨绿主色
* 纸白背景
* 白色卡片
* 深灰文字
* 低饱和边框
* 安静、克制、本地学习工具气质

禁止：

* 高饱和蓝色
* 知乎蓝
* 蓝底白字"知"
* 社交产品风格
* 监控后台风格
* 黑底科技风
* 大面积渐变

## 9. Mock Data Rules

mock 数据必须集中放在：

```text
frontend/src/mock/
```

来源参考：

```text
design/zhifan_design_package/mock/
```

禁止把 mock 文案直接写死在组件里。

后续接真实后端时，应只替换数据来源，不大改组件结构。

## 10. Settings Page Rules

设置页默认只要求 DeepSeek API Key。

DeepSeek 默认配置：

* API 地址（API Base URL）：`https://api.deepseek.com`
* 默认模型：`deepseek-v4-flash`
* 高质量模型：`deepseek-v4-pro`
* 思考模式：关闭

资料检索默认：

* 当前模式：本地关键词检索

高级设置名称：

* 高级设置：资料检索增强

高级设置默认折叠。

普通用户不应被迫理解：

* 向量模型
* Embedding
* Vector Search
* 向量数据库

## 11. Git Rules

开发前检查：

```bash
git status
```

开发完成后必须输出：

* 修改文件列表
* 新增文件列表
* 删除文件列表
* 运行过的命令
* 验证结果
* 未实现但刻意不做的功能

不要提交：

* `.env`
* API Key
* node_modules
* dist
* build
* 真实 PDF
* 本地数据库
* 临时文件
* 用户资料

## 12. Validation Commands

前端静态骨架完成后必须验证：

```bash
cd frontend
npm install
npm run dev
npm run build
```

至少保证：

* `npm run build` 通过
* 5 个页面可访问
* UI 全中文
* 没有真实 API 调用
* 没有真实 PDF 解析
* 没有账号、通知、云同步、团队、会员
* 右侧"原文出处"在问答、测验、错题反馈页存在
* 设置页高级检索增强默认折叠

## 13. Development Boundaries

当前阶段不要优化架构到过度复杂。

不要引入：

* Redux
* Zustand
* React Query
* Electron
* FastAPI
* Prisma
* Docker
* 向量数据库
* OCR
* 云端认证
* 支付系统

除非文档明确进入对应阶段。
