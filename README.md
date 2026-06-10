# 知返 / Zhifan Learning

基于资料的 AI 学习训练系统

## 项目定位

知返不是普通 RAG 文档聊天工具，也不是单纯的 PDF 总结工具。

它的目标是：
用户上传学习资料后，系统自动解析资料结构，生成学习单元，提炼重点、难点和原文引用，然后主动向用户提问，判断用户回答是否掌握，并把错误内容记录为未掌握点，后续进入复习闭环。

**一句话：**
把静态学习资料变成一个可交互、可提问、可训练、可复习的 AI 学习系统。

## 核心流程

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

## 与传统工具的区别

| 传统文档问答 | 知返学习系统 |
|---|---|
| 用户主动提问 | 系统主动检测 |
| 只回答问题 | 判断用户是否掌握 |
| 看完就结束 | 错误内容进入复习 |
| 被动阅读 | 主动训练 |

## v0.1-alpha 范围

### 必须做

- 单文档上传
- 文档解析
- chunk 切分
- 学习单元生成
- 学习单元重点 / 难点 / 原文引用展示
- 检查题生成
- 用户作答
- 答案判定
- 未掌握点记录

### 暂时不做

- 复杂知识图谱
- 多文档知识关联
- 完整 Obsidian 双链
- 高级向量数据库
- 本地大模型
- 多模型路由
- 完整间隔复习算法
- 多用户协作
- 企业权限系统

## 技术栈

### 前端

- Vite + React + TypeScript
- Tailwind CSS
- shadcn/ui
- lucide-react
- react-router-dom

### 后端

- Python + FastAPI + Pydantic
- SQLite

### 文档解析

- v0.1-alpha 当前支持单个文本型 PDF
- TXT / Markdown 属于低成本轻量输入候选，后续可补充，但当前未支持
- PDF 文本提取优先使用 PyMuPDF 或 pdfplumber
- 扫描版 PDF、OCR、复杂版式解析不进入第一版主路径
- 后续再调研 Docling、PaddleOCR

### AI

- 默认 DeepSeek API
- 用户填写自己的 API Key
- 向量检索作为高级设置，不作为第一版主路径

### 检索

- v0.1 先用关键词检索 / chunk 匹配 / 章节级引用
- 后续再做 embedding、向量数据库、rerank

## 核心数据对象

- **Document**：保存资料信息
- **Chunk**：保存文档切分后的文本块
- **LearningUnit**：保存系统生成的学习单元（核心）
- **Question**：保存每个学习单元下的检查题
- **AnswerAttempt**：保存用户每次作答记录
- **WeaknessItem**：保存用户未掌握点 / 错题来源
- **MasteryState**：保存学习单元掌握状态

**重要判断：**
项目不能只围绕 Document 和 Chunk 做问答。
必须从 v0.1 开始引入 LearningUnit、AnswerAttempt、WeaknessItem，否则后续会很难从"文档聊天工具"升级成"学习系统"。

## AI 能力

AI 能力不能只写成"调用大模型回答问题"，需要拆成 4 类任务：

1. **资料结构分析**
   - 输入：document chunks
   - 输出：章节结构、学习单元、核心概念、难点、引用

2. **学习单元讲解**
   - 输入：learning unit + source chunks
   - 输出：简明解释、关键点、例子、原文依据

3. **检查题生成**
   - 输入：learning unit
   - 输出：回忆题、理解题、解释题、比较题

4. **答案判定**
   - 输入：题目、参考答案、用户答案、原文 chunks
   - 输出：正确 / 部分正确 / 错误 / 不知道、遗漏点、错误原因、复习建议

## 页面结构

新版页面中心不应该是聊天框，而应该是学习工作台。

- **资料上传页**：用户上传单个文本型 PDF
- **资料分析结果页**：展示文档结构、学习单元、重点、难点、原文依据
- **学习工作台**：
  - 左侧：学习单元列表
  - 中间：当前学习单元内容（重点 / 难点 / 原文引用）
  - 右侧：AI 提问、用户答题、判定反馈
- **未掌握点 / 错题页**：展示错误题目、用户答案、标准要点、错误原因、原文引用、复习状态

自由问答可以保留在学习工作台右侧，作为辅助入口，但不能作为产品主路径。
主路径应是：学习单元 → 主动检测 → 答案判定 → 未掌握点。

## 验收标准

v0.1-alpha 只做一件事：单文档学习闭环。

1. 用户上传一份资料后，系统能生成学习单元
2. 每个学习单元有原文依据
3. 系统能主动提出检查题
4. 用户回答后，系统能判定正确 / 部分正确 / 错误
5. 系统能指出遗漏点和错误原因
6. 错误内容能进入未掌握点
7. 用户下次能知道该复习什么

只要这条链路跑通，v0.1-alpha 就成立。

## 可借鉴方向

### NotebookLM 类产品

SurfSense、Open Notebook、InsightsLM

### RAG / 文档问答

Kotaemon、AnythingLLM、Dify、Onyx

### 文档解析 / OCR

Docling、PaddleOCR、PyMuPDF、pdfplumber

### 复习算法

FSRS / Anki

### AI Tutor 方向

DeepTutor

**原则：**
通用能力尽量借鉴或复用开源。
自研重点只放在：
1. 资料转学习单元
2. 主动检查提问
3. 答案判定
4. 未掌握点记录
5. 学习闭环

## 项目目录

```text
docs/                         项目文档
docs/PRD.md                   产品需求
docs/DEV_PLAN.md              开发计划
docs/DESIGN.md                前端设计规范

design/zhifan_design_package/ 前端设计包
frontend/                     React 前端项目
backend/                      FastAPI 后端
data/                         本地文档、索引、学习数据
```

## 开始开发

```bash
# 克隆项目
git clone https://github.com/RedpoQ/zhifan-learning.git

# 进入前端目录
cd frontend

# 安装依赖
npm install

# 启动开发服务器
npm run dev

# 构建
npm run build
```

## 文档导航

- [PRD](docs/PRD.md) - 产品需求文档
- [DEV_PLAN](docs/DEV_PLAN.md) - 开发计划
- [DESIGN](docs/DESIGN.md) - 前端设计规范
- [FRONTEND_SPEC](docs/FRONTEND_SPEC.md) - 前端开发规格
- [DECISIONS](docs/DECISIONS.md) - 产品与技术决策记录
- [CHANGELOG_DEV](docs/CHANGELOG_DEV.md) - 开发日志

## 版本定义

v0.1-alpha 的定义：

```text
基于资料的 AI 学习训练系统最小闭环验证版
```

核心价值：

```text
不是帮用户"存资料"
不是帮用户"问答资料"
而是帮用户"学会资料"
```

---

*文档版本：v2.1*
*最后更新：2026-06-10*
