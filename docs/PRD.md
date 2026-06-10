# 知返 / Zhifan Learning v0.1-alpha PRD

## 1. 文档信息

| 项目 | 内容 |
|---|---|
| 产品名称 | 知返 / Zhifan Learning |
| 当前版本 | v0.1-alpha |
| 文档类型 | 产品需求文档 PRD |
| 产品类型 | 基于资料的 AI 学习训练系统 |
| 核心闭环 | 上传资料 → 解析 → 学习单元 → 学习 → 检测 → 判定 → 未掌握点 → 复习 |
| 目标用户 | 大学生、考研/考证用户、职场学习者、长期自学者 |
| 第一优先平台 | Windows |
| v0.1-alpha 开发形态 | React Web 前端 + FastAPI 本地后端 + SQLite + 关键词检索 |
| v0.2 之后形态 | 可封装为 Electron 桌面端 |

## 2. 产品定位

### 2.1 一句话定位

知返是一个基于资料的 AI 学习训练系统，帮助用户把静态学习资料转化为可交互、可提问、可训练、可复习的学习闭环。

### 2.2 产品本质

**知返不是：**
- 普通 RAG 文档聊天工具
- PDF 总结工具
- 文档问答系统

**知返是：**
- 资料学习闭环系统
- 主动检测学习效果的训练工具
- 帮助用户"学会资料"而非"看完资料"

### 2.3 第一版核心价值

v0.1-alpha 不追求完整知识库，而只验证一个最小学习闭环：

```text
用户上传一份学习资料
→ 系统解析文档结构
→ 系统生成学习单元（含标题、摘要、核心要点、难点、原文引用）
→ 用户进入学习单元
→ 系统主动生成检查题
→ 用户作答
→ AI 判定答案（正确/部分正确/错误/不知道）
→ 系统指出遗漏点、错误原因、原文依据
→ 错误内容进入未掌握点
→ 后续进入复习
```

### 2.4 核心区别

| 传统文档问答 | 知返学习系统 |
|---|---|
| 用户主动提问 | 系统主动检测 |
| 只回答问题 | 判断用户是否掌握 |
| 看完就结束 | 错误内容进入复习 |
| 被动阅读 | 主动训练 |

### 2.5 隐私与本地边界

v0.1-alpha 是：

```text
本地资料管理 + 本地索引 + 可配置云端模型调用
```

说明：

- 用户文件默认保存在本地；
- SQLite 默认保存在本地；
- 学习单元生成、检查题生成、答案判定时，相关内容可能会发送给用户配置的模型服务；
- v0.1-alpha 不承诺完全离线运行；
- 后续可支持本地模型，但不作为 v0.1-alpha 目标。

## 3. 版本范围

### 3.1 v0.1-alpha：最小学习闭环

P0 必须完成：

```text
单文档上传
文档解析
chunk 切分
学习单元生成（标题、摘要、核心要点、难点、原文引用）
检查题生成
用户作答
答案判定（正确/部分正确/错误/不知道）
遗漏点和错误原因指出
未掌握点记录
```

### 3.2 v0.1-beta：补齐基础体验

P1 尽量完成：

```text
TXT / Markdown 作为低成本轻量输入的后续补充
多道检查题
流式输出
引用上下文查看
复习建议
模型配置页面
学习单元列表优化
```

### 3.3 v0.1-release：形成可演示版本

P2 可延后完成：

```text
多文档列表优化
引用点击定位到 PDF 页
更完整 Markdown + LaTeX 渲染
知识点标签
错误码完善
基础设置导出 / 导入
```

### 3.4 v0.2 以后

暂不进入 v0.1-alpha：

```text
Electron 打包
PPTX
DOCX
EPUB
扫描版 OCR
复杂知识图谱
多文档知识关联
完整 Obsidian 双链
高级向量数据库
本地大模型
多模型路由
完整间隔复习算法（FSRS/Anki）
多用户协作
企业权限系统
```

## 4. 核心数据对象

### 4.1 Document

保存资料信息。

### 4.2 Chunk

保存文档切分后的文本块。

### 4.3 LearningUnit（核心）

保存系统生成的学习单元，是新版本的核心对象。

### 4.4 Question

保存每个学习单元下的检查题。

### 4.5 AnswerAttempt

保存用户每次作答记录。

### 4.6 WeaknessItem

保存用户未掌握点 / 错题来源。

### 4.7 MasteryState

保存学习单元掌握状态。

## 5. 核心用户场景

### 5.1 期末复习

用户上传一份老师课件或教材 PDF，系统自动：

1. 解析文档结构
2. 生成学习单元（按章节/知识点）
3. 展示每个学习单元的核心要点和难点
4. 主动提出检查题
5. 用户作答后判定是否掌握
6. 错误内容记录为未掌握点
7. 用户知道该复习什么

### 5.2 自学技术文档

用户上传技术文档后，系统帮助用户：

- 理解文档结构
- 识别核心概念
- 通过检查题验证理解
- 发现理解偏差
- 记录需要复习的内容

### 5.3 考证 / 考研学习

用户上传资料后，系统帮助用户：

- 拆分学习单元
- 主动检测学习效果
- 记录错误和未掌握点
- 针对性复习

## 6. v0.1-alpha 功能模块

v0.1-alpha 只包含 5 个模块：

```text
资料解析
学习单元生成
检查题生成与判定
未掌握点记录
学习闭环
```

## 7. 模块一：资料解析

### 7.1 支持格式

| 格式 | v0.1-alpha | v0.1-beta | 说明 |
|---|---:|---:|---|
| PDF | 必须支持 | 必须支持 | v0.1-alpha 当前支持单个文本型 PDF |
| Markdown | 不支持 | 可补充 | 低成本轻量输入候选，当前未支持 |
| TXT | 不支持 | 可补充 | 低成本轻量输入候选，当前未支持 |
| PPTX | 不支持 | 不支持 | 后续版本 |
| DOCX | 不支持 | 不支持 | 后续版本 |
| EPUB | 不支持 | 不支持 | 后续版本 |
| 扫描版 OCR | 不支持 | 不支持 | 不进入第一版主路径 |

### 7.2 文件限制

v0.1-alpha 限制：

| 限制项 | 标准 |
|---|---:|
| 单文件大小 | ≤ 50MB |
| PDF 页数 | ≤ 200 页 |
| 单文档 chunk 数 | ≤ 1000 |
| 并发处理文档 | 1 个 |

### 7.3 文档状态

| 状态 | 含义 |
|---|---|
| uploaded | 已上传 |
| parsing | 正在解析文本 |
| parsed | 文本解析完成 |
| chunking | 正在切分 chunk |
| chunked | chunk 切分完成 |
| generating_units | 正在生成学习单元 |
| ready | 可学习 |
| failed | 解析 / 切分 / 生成失败 |
| deleted | 已删除 |

## 8. 模块二：学习单元生成

### 8.1 功能目标

系统自动分析文档结构，将内容拆分为可学习的单元。

### 8.2 学习单元生成规则

每个学习单元必须满足：

- 有明确的标题
- 有简洁的摘要（1-3 句话）
- 有 3-5 个核心要点
- 有 0-3 个难点
- 有 1-3 条原文引用（source_refs）
- 引用必须真实存在于原文

## 9. 模块三：检查题生成与判定

### 9.1 功能目标

系统主动检测用户是否掌握了学习单元的内容。

### 9.2 检查题类型

| 题型 | v0.1-alpha | 说明 |
|---|---:|---|
| 回忆题 | 支持 | 检验用户是否记住关键概念 |
| 理解题 | 支持 | 检验用户是否理解概念含义 |
| 解释题 | 支持 | 检验用户能否解释原理 |
| 比较题 | 支持 | 检验用户能否区分相似概念 |

### 9.3 答案判定规则

| 判定结果 | 条件 |
|---|---|
| correct | 用户答案完全正确 |
| partial | 用户答案部分正确，有遗漏 |
| wrong | 用户答案错误 |
| unknown | 用户表示不知道 |

## 10. 模块四：未掌握点记录

### 10.1 功能目标

记录用户未掌握的内容，便于后续针对性复习。

## 11. 模块五：学习闭环

### 11.1 功能目标

确保用户能够完成完整的学习闭环。

## 12. 用户流程

### 12.1 上传与解析流程

```text
用户打开知返
→ 上传学习资料
→ 后端保存文件
→ 自动进入 parsing
→ 自动生成 blocks
→ 自动进入 chunking
→ 自动生成 chunks
→ 自动生成学习单元
→ 文档状态变为 ready
→ 用户可以开始学习
```

### 12.2 学习流程

```text
用户选择文档
→ 系统展示学习单元列表
→ 用户进入学习单元
→ 系统展示学习单元内容
→ 系统生成检查题
→ 用户作答
→ 系统判定答案
→ 系统指出遗漏点和错误原因
→ 如果答错，进入未掌握点
→ 用户继续学习下一个单元
```

## 13. 页面设计

### 13.1 整体布局

v0.1-alpha 使用学习工作台布局：

```text
左侧：学习单元列表
中间：当前学习单元内容（摘要、核心要点、难点、原文引用）
右侧：AI 提问、用户作答、答案判定反馈
```

说明：

- 原文引用必须存在，但作为学习单元内容和判定反馈的一部分展示；
- 右侧区域优先承载“系统主动提问 → 用户作答 → AI 判定”的交互；
- 自由问答可以保留为辅助能力，但不能替代学习单元驱动的主路径。

## 14. 技术架构

### 14.1 v0.1-alpha 总体架构

```text
React Web 前端
  ├── 文档上传
  ├── 学习工作台
  ├── 未掌握点页面
  └── 设置页面

FastAPI 本地后端
  ├── document_service
  ├── parser_service
  ├── chunker_service
  ├── learning_unit_service
  ├── question_service
  ├── answer_service
  └── weakness_service

数据层
  ├── SQLite
  └── 本地文件目录
```

### 14.2 推荐技术选型

| 层级 | v0.1-alpha 推荐 |
|---|---|
| 前端框架 | Vite + React |
| UI 组件 | shadcn/ui |
| 样式 | Tailwind CSS |
| 本地后端 | FastAPI |
| 数据库 | SQLite |
| PDF 解析 | PyMuPDF / pdfplumber |
| LLM 接入 | DeepSeek API（OpenAI-compatible） |
| 检索 | 关键词检索 / chunk 匹配 |

## 15. AI 能力设计

### 15.1 AI 能力分类

v0.1-alpha 的 AI 能力拆分为 4 类任务：

| 任务 | 输入 | 输出 |
|---|---|---|
| 资料结构分析 | document chunks | 章节结构、学习单元、核心概念、难点、引用 |
| 学习单元讲解 | learning unit + source chunks | 简明解释、关键点、例子、原文依据 |
| 检查题生成 | learning unit | 回忆题、理解题、解释题、比较题 |
| 答案判定 | 题目、参考答案、用户答案、原文 chunks | 正确/部分正确/错误/不知道、遗漏点、错误原因、复习建议 |

## 16. 数据库设计

### 16.1 documents

```sql
CREATE TABLE documents (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  file_path TEXT NOT NULL,
  file_type TEXT NOT NULL,
  file_size INTEGER,
  page_count INTEGER,
  status TEXT NOT NULL,
  error_code TEXT,
  error_message TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

### 16.2 chunks

```sql
CREATE TABLE chunks (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL,
  page INTEGER,
  text TEXT NOT NULL,
  char_start INTEGER,
  char_end INTEGER,
  token_count INTEGER,
  created_at TEXT NOT NULL
);
```

### 16.3 learning_units

```sql
CREATE TABLE learning_units (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL,
  title TEXT NOT NULL,
  summary TEXT,
  key_points_json TEXT,
  difficulties_json TEXT,
  source_refs_json TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

### 16.4 questions

```sql
CREATE TABLE questions (
  id TEXT PRIMARY KEY,
  learning_unit_id TEXT NOT NULL,
  type TEXT NOT NULL,
  stem_md TEXT NOT NULL,
  options_json TEXT NOT NULL,
  answer TEXT NOT NULL,
  explanation_md TEXT NOT NULL,
  source_refs_json TEXT NOT NULL,
  difficulty TEXT,
  created_at TEXT NOT NULL
);
```

### 16.5 answer_attempts

```sql
CREATE TABLE answer_attempts (
  id TEXT PRIMARY KEY,
  question_id TEXT NOT NULL,
  user_answer TEXT NOT NULL,
  result TEXT NOT NULL,
  missing_points_json TEXT,
  error_reason TEXT,
  source_refs_json TEXT,
  created_at TEXT NOT NULL
);
```

### 16.6 weakness_items

```sql
CREATE TABLE weakness_items (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL,
  learning_unit_id TEXT NOT NULL,
  question_id TEXT NOT NULL,
  attempt_id TEXT NOT NULL,
  concept TEXT,
  missing_point TEXT,
  error_reason TEXT,
  source_refs_json TEXT,
  review_status TEXT NOT NULL DEFAULT 'pending',
  review_count INTEGER DEFAULT 0,
  last_reviewed_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

### 16.7 mastery_states

```sql
CREATE TABLE mastery_states (
  id TEXT PRIMARY KEY,
  learning_unit_id TEXT NOT NULL,
  total_questions INTEGER DEFAULT 0,
  correct_count INTEGER DEFAULT 0,
  partial_count INTEGER DEFAULT 0,
  wrong_count INTEGER DEFAULT 0,
  mastery_level TEXT NOT NULL DEFAULT 'not_started',
  last_studied_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

### 16.8 app_settings

```sql
CREATE TABLE app_settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

## 17. API 草案

### 17.1 文档 API

```http
POST /documents/upload
GET /documents
GET /documents/{document_id}
GET /documents/{document_id}/status
DELETE /documents/{document_id}
```

### 17.2 学习单元 API

```http
GET /documents/{document_id}/learning-units
GET /learning-units/{learning_unit_id}
POST /documents/{document_id}/generate-learning-units
```

### 17.3 检查题 API

```http
POST /learning-units/{learning_unit_id}/generate-questions
GET /learning-units/{learning_unit_id}/questions
POST /questions/{question_id}/answer
```

### 17.4 未掌握点 API

```http
GET /documents/{document_id}/weakness-items
GET /weakness-items/{weakness_item_id}
PUT /weakness-items/{weakness_item_id}/review
```

### 17.5 设置 API

```http
GET /settings
PUT /settings
```

## 18. 错误码设计

### 18.1 文件错误

| 错误码 | 含义 | 用户提示 |
|---|---|---|
| FILE_TOO_LARGE | 文件过大 | 文件超过 50MB，v0.1-alpha 暂不支持 |
| UNSUPPORTED_FILE_TYPE | 文件类型不支持 | 当前仅支持单个文本型 PDF |
| PDF_PAGE_LIMIT_EXCEEDED | 页数超限 | PDF 超过 200 页，v0.1-alpha 暂不支持 |
| FILE_SAVE_FAILED | 文件保存失败 | 文件保存失败，请重试 |

### 18.2 解析错误

| 错误码 | 含义 | 用户提示 |
|---|---|---|
| PDF_TEXT_EMPTY | PDF 无文本层 | 该 PDF 没有可提取文本，可能是扫描版 PDF |
| PDF_PARSE_FAILED | PDF 解析失败 | PDF 解析失败，请更换文件或重试 |
| CHUNK_FAILED | chunk 切分失败 | 文档切分失败，请重试 |
| LEARNING_UNIT_GENERATION_FAILED | 学习单元生成失败 | 学习单元生成失败，请重试 |

### 18.3 模型错误

| 错误码 | 含义 | 用户提示 |
|---|---|---|
| LLM_API_KEY_MISSING | 缺少 API Key | 请先在设置中配置模型 API Key |
| LLM_REQUEST_FAILED | 模型请求失败 | 模型服务请求失败，请检查配置 |
| LLM_TIMEOUT | 模型超时 | 模型响应超时，请稍后重试 |

### 18.4 学习闭环错误

| 错误码 | 含义 | 用户提示 |
|---|---|---|
| DOCUMENT_NOT_READY | 文档未就绪 | 文档还在处理中，请稍后 |
| LEARNING_UNIT_NOT_FOUND | 学习单元不存在 | 学习单元不存在 |
| QUESTION_GENERATION_FAILED | 检查题生成失败 | 检查题生成失败，请重试 |
| ANSWER_JUDGMENT_FAILED | 答案判定失败 | 答案判定失败，请重试 |

## 19. 准确性策略

### 19.1 核心原则

准确性靠：

```text
解析质量
学习单元质量
检查题质量
答案判定质量
引用约束
人工可验证
```

## 20. 非目标范围

v0.1-alpha 明确不做：

```text
不做扫描版 PDF
不做完整 OCR
不做 PPTX
不做 DOCX
不做 EPUB
不做代码文件分析
不做复杂知识图谱
不做多文档知识关联
不做完整 Obsidian 双链
不做高级向量数据库
不做本地大模型
不做多模型路由
不做完整间隔复习算法（FSRS/Anki）
不做浏览器插件
不做音频摘要
不做自动更新
不做云同步
不做企业权限系统
不做复杂学习报告
不做多用户协作
不做用户系统
不做登录
不做账号
不承诺支持所有 PDF
不承诺完全本地隐私
不做 Electron 打包
```

## 21. v0.1-alpha 验收标准

### 21.1 资料解析验收

| 验收项 | 标准 |
|---|---|
| 单文档上传 | 能上传 1 个文本型 PDF |
| 文件限制 | 超过大小 / 页数限制时明确失败 |
| 状态显示 | uploaded / parsing / chunking / generating_units / ready / failed 状态清晰 |
| 失败提示 | PDF 无文本层时显示明确错误 |
| chunks 生成 | 解析成功后生成 chunks |
| 删除文档 | 删除后同步清理相关数据 |

### 21.2 学习单元验收

| 验收项 | 标准 |
|---|---|
| 自动生成 | 系统能自动生成学习单元 |
| 内容完整 | 每个学习单元有标题、摘要、核心要点 |
| 原文引用 | 每个学习单元有原文引用 |
| 引用真实 | 引用真实存在于原文 |
| 数量合理 | 学习单元数量合理 |

### 21.3 检查题验收

| 验收项 | 标准 |
|---|---|
| 自动生成 | 系统能自动生成检查题 |
| 题目完整 | 题目有题干、选项、答案、解析 |
| 出处绑定 | 题目有 source_refs |
| 答案可验证 | 正确答案来自原文 |
| 用户可作答 | 前端能提交答案 |

### 21.4 答案判定验收

| 验收项 | 标准 |
|---|---|
| 判定结果 | 系统能判定正确/部分正确/错误/不知道 |
| 遗漏点 | 系统能指出遗漏点 |
| 错误原因 | 系统能指出错误原因 |
| 原文依据 | 系统能提供原文依据 |

### 21.5 未掌握点验收

| 验收项 | 标准 |
|---|---|
| 自动创建 | 答错后自动创建未掌握点 |
| 内容完整 | 未掌握点包含错误原因和遗漏点 |
| 出处关联 | 未掌握点关联原文出处 |
| 列表可见 | 用户能看到未掌握点列表 |

### 21.6 学习闭环验收

| 验收项 | 标准 |
|---|---|
| 上传资料 | 用户能上传资料 |
| 生成学习单元 | 系统能生成学习单元 |
| 展示内容 | 用户能看到学习单元内容 |
| 生成检查题 | 系统能生成检查题 |
| 用户作答 | 用户能作答 |
| 判定答案 | 系统能判定答案 |
| 指出问题 | 系统能指出遗漏点和错误原因 |
| 记录未掌握 | 答错后能进入未掌握点 |
| 知道复习 | 用户能知道该复习什么 |

## 22. 项目成功标准

v0.1-alpha 成功不是功能多，而是学习闭环跑通。

### 22.1 最小成功标准

```text
用户上传一份学习资料
系统能解析
系统能生成学习单元
每个学习单元有原文依据
系统能主动提出检查题
用户回答后，系统能判定正确/部分正确/错误
系统能指出遗漏点和错误原因
错误内容能进入未掌握点
用户下次能知道该复习什么
```

### 22.2 不合格情况

以下任一情况出现，v0.1-alpha 不合格：

```text
学习单元没有原文依据
检查题没有出处
系统不能判定答案
系统不能指出遗漏点和错误原因
答错后不能进入未掌握点
用户不知道该复习什么
文档状态混乱
解析失败没有提示
```

## 23. 最终版本定义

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

---

*文档版本：v2.1*
*最后更新：2026-06-10*
*更新说明：从"文档问答工具"调整为"学习训练系统"*
