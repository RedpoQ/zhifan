# 知返 v0.1-alpha 开发计划

## 当前阶段

设计收口阶段。

当前已完成：

- 前端静态骨架
- FastAPI mock API
- 前后端 mock API 联调验收

当前准备进入：

- 本地文档解析
- 本地数据存储
- SQLite FTS5 检索

## 已完成阶段

### 阶段 1：前端静态骨架

已完成目标：

- React + Vite + TypeScript
- Tailwind CSS
- shadcn/ui
- lucide-react
- react-router-dom
- mock 数据
- 5 个核心页面

### 阶段 2：FastAPI mock API

已完成目标：

- 建立 FastAPI 项目
- 提供 mock API
- 前端从 mock 文件切换到 API 请求
- 完成联调验收

## 下一阶段任务

### TASK 014：初始化本地存储层与 SQLite schema

目标：

- 初始化 `data/index/zhifan.sqlite3`
- 建立 `documents`、`pages`、`chunks`、`wrong_questions` 基础表
- 建立 `chunks_fts` 虚拟表

### TASK 015：PDF 文本解析最小实现

目标：

- 接收文本型 PDF
- 提取逐页文本
- 识别空文本 PDF
- 正确更新文档状态

### TASK 016：写入 pages/chunks

目标：

- 输出 `pages.jsonl`
- 输出 `chunks.jsonl`
- 写入 `pages` 表
- 写入 `chunks` 表

### TASK 017：SQLite FTS5 本地检索

目标：

- 用 FTS5 检索 chunks
- 返回 `source id`、页码、片段、分数
- 支撑前端原文出处展示

### TASK 018：文档上传 mock 替换为真实解析

目标：

- 用真实上传与解析流程替代当前 mock 状态
- 前端读取真实文档状态
- 失败时展示明确错误

### TASK 019：基于原文检索的问答前置上下文

目标：

- 用户问题先走本地检索
- 组装 top_k chunks
- 把检索结果作为问答前置上下文
- 问答结果必须返回 `sourceIds`

### TASK 020：DeepSeek 接入

目标：

- 配置真实 DeepSeek API Key
- 基于原文检索结果回答
- 基于原文出处生成一道单选题
- 保持无依据拒答

## 阶段性路线

### 阶段 3：本地文档解析

目标：

- 上传文本型 PDF
- 提取逐页文本
- 保留页码
- 生成 chunks

### 阶段 4：SQLite FTS5 检索

目标：

- 保存 chunk
- 建立本地全文索引
- 根据问题检索原文片段
- 返回原文出处

### 阶段 5：DeepSeek 接入

目标：

- 配置 API Key
- 基于检索片段回答
- 生成一道单选题
- 生成解释

### 阶段 6：错题本本地保存

目标：

- 保存错题
- 展示错题
- 支持回到原文
