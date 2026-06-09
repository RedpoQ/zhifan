# AGENTS.md

# 知返 / Zhifan Learning v0.1-alpha

## 1. Project Summary

知返是一个基于资料的 AI 学习训练系统，帮助用户把静态学习资料转化为可交互、可提问、可训练、可复习的学习闭环。

v0.1-alpha 核心闭环：

```text
上传资料
→ 解析文档结构
→ 生成学习单元
→ 用户进入学习单元
→ 系统主动生成检查题
→ 用户作答
→ AI 判定答案（正确/部分正确/错误/不知道）
→ 系统指出遗漏点、错误原因、原文依据
→ 错误内容进入未掌握点
→ 后续进入复习
```

## 2. 产品定位

**知返不是：**
- 普通 RAG 文档聊天工具
- PDF 总结工具
- 文档问答系统

**知返是：**
- 资料学习闭环系统
- 主动检测学习效果的训练工具
- 帮助用户"学会资料"而非"看完资料"

## 3. Current Phase

当前阶段：PRD 重构与开发规划调整。

已完成：

- PRD 重构（从"文档问答工具"调整为"学习训练系统"）
- DEV_PLAN 重构
- AGENTS.md 重构

准备进入：

- 数据库 schema 重构
- 后端服务重构
- 前端页面重构

## 4. Repository Structure

重要目录：

```text
docs/                         项目文档
docs/PRD.md                   产品需求
docs/DESIGN.md                前端设计规范
docs/FRONTEND_SPEC.md         前端开发规格
docs/DEV_PLAN.md              开发计划
docs/DECISIONS.md             产品与技术决策记录
docs/CHANGELOG_DEV.md         开发日志

design/zhifan_design_package/ 前端设计包
frontend/                     React 前端项目
backend/                      FastAPI 后端
data/                         本地文档、索引、学习数据
scripts/                      脚本
tmp/                          临时文件，不要提交
```

## 5. Read Order Before Work

开始任何开发前，先按顺序读取：

1. `docs/PRD.md`
2. `docs/DEV_PLAN.md`
3. `docs/DESIGN.md`
4. `docs/FRONTEND_SPEC.md`
5. `docs/DECISIONS.md`
6. `docs/CHANGELOG_DEV.md`

## 6. Core Data Objects

### Document

保存资料信息。

### Chunk

保存文档切分后的文本块。

### LearningUnit（核心）

保存系统生成的学习单元，是新版本的核心对象。

包含：
- 标题
- 摘要
- 核心要点
- 难点
- 原文引用

### Question

保存每个学习单元下的检查题。

### AnswerAttempt

保存用户每次作答记录。

### WeaknessItem

保存用户未掌握点 / 错题来源。

### MasteryState

保存学习单元掌握状态。

## 7. AI Capabilities

v0.1-alpha 的 AI 能力拆分为 4 类任务：

### 1. 资料结构分析

输入：document chunks

输出：章节结构、学习单元、核心概念、难点、引用

### 2. 学习单元讲解

输入：learning unit + source chunks

输出：简明解释、关键点、例子、原文依据

### 3. 检查题生成

输入：learning unit

输出：回忆题、理解题、解释题、比较题

### 4. 答案判定

输入：题目、参考答案、用户答案、原文 chunks

输出：正确/部分正确/错误/不知道、遗漏点、错误原因、复习建议

## 8. Page Structure

### 新页面结构

- 资料上传页
- 资料分析结果页
- 学习工作台
  - 左侧：学习单元列表
  - 中间：当前学习单元内容
  - 右侧：AI 提问、用户答题、判定反馈
- 未掌握点 / 错题页
- 设置页

### 主页面

主页面从聊天页改为学习工作台。

## 9. Frontend Target

技术栈：

* Next.js + React + TypeScript
* Tailwind CSS
* shadcn/ui
* lucide-react
* react-router-dom
* react-markdown
* KaTeX（P1）

页面：

* `/upload` - 资料上传
* `/documents` - 资料列表
* `/documents/:id/learn` - 学习工作台
* `/documents/:id/weakness` - 未掌握点
* `/settings` - 设置

默认首页 `/` 应进入资料列表。

## 10. UI Language Rules

UI 必须使用中文。

顶部导航只允许：

* 资料库
* 学习工作台
* 未掌握点
* 设置

左侧导航只允许：

* 学习单元列表
* 学习进度
* 未掌握点

核心术语：

* 学习单元
* 检查题
* 核心要点
* 难点
* 原文引用
* 遗漏点
* 错误原因
* 未掌握点
* 掌握状态

禁止出现：

* Workspace
* Wrong Questions
* Settings
* 用户头像
* 通知铃铛
* 邮箱
* 账号
* 登录
* 云同步
* 团队
* 会员

## 11. Visual Direction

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

## 12. Mock Data Rules

mock 数据必须集中放在：

```text
frontend/src/mock/
```

禁止把 mock 文案直接写死在组件里。

后续接真实后端时，应只替换数据来源，不大改组件结构。

## 13. Settings Page Rules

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

## 14. Git Rules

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

## 15. Validation Commands

前端静态骨架完成后必须验证：

```bash
cd frontend
npm install
npm run dev
npm run build
```

至少保证：

* `npm run build` 通过
* 页面可访问
* UI 全中文
* 没有真实 API 调用
* 没有真实 PDF 解析
* 没有账号、通知、云同步、团队、会员

## 16. Development Boundaries

当前阶段不要优化架构到过度复杂。

不要引入：

* Redux
* Zustand
* React Query
* Electron
* Prisma
* Docker
* 向量数据库
* OCR
* 云端认证
* 支付系统

除非文档明确进入对应阶段。

## 17. Acceptance Criteria

v0.1-alpha 验收标准：

1. 用户上传一份资料后，系统能生成学习单元
2. 每个学习单元有原文依据
3. 系统能主动提出检查题
4. 用户回答后，系统能判定正确 / 部分正确 / 错误
5. 系统能指出遗漏点和错误原因
6. 错误内容能进入未掌握点
7. 用户下次能知道该复习什么

## 18. Version Definition

v0.1-alpha 的定义：

```text
基于资料的 AI 学习训练系统最小闭环验证版
```

核心功能：

```text
单文档上传
文档解析
学习单元生成
检查题生成
答案判定
未掌握点记录
```

核心价值：

```text
不是帮用户"存资料"
不是帮用户"问答资料"
而是帮用户"学会资料"
```
