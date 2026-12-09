# 本地数据存储设计 / v0.1-alpha

> 本文主体是 v0.1-alpha 历史设计，不是当前完整 schema 或迁移规范。
> 2026-10-22 对照 `main@a827a59` 修正重处理历史保留规则。
> 当前事实见 [CURRENT_PRODUCT_SCOPE.md](CURRENT_PRODUCT_SCOPE.md)，实际持久化以
> [schema.sql](../backend/app/storage/schema.sql)、[database.py](../backend/app/storage/database.py)
> 和 [history.py](../backend/app/storage/history.py) 为准；下方旧目录/字段示例不可直接用于当前迁移。

## 1. 目标

v0.1-alpha 的本地数据存储服务于以下场景：

- 文档元数据
- PDF 原文页文本
- 文本分片
- 本地检索
- 问答出处
- 题目出处
- 错题复习

第一版的核心目标不是做复杂数据平台，而是让单份文本型 PDF 能在本地完成：

```text
保存文件
→ 保存页文本
→ 保存 chunks
→ 建立 SQLite / FTS5 检索入口
→ 支撑问答出处、题目出处、错题复习
```

## 2. 本地目录规划

建议目录结构如下：

```text
data/
├── documents/
│   └── {document_id}/
│       ├── original.pdf
│       ├── metadata.json
│       ├── pages.jsonl
│       └── chunks.jsonl
├── index/
│   └── zhifan.sqlite3
└── wrong_questions/
    └── wrong_questions.jsonl
```

说明：

- 这个 `data/` 根目录的位置取决于发行形态（`backend/app/storage/database.py`
  `resolve_data_root`）：**便携包**放在可执行文件旁边，跟着文件夹走；**安装包**
  放在用户配置目录（Windows 为 `%APPDATA%\zhifan\data`）。安装包必须这样，因为
  NSIS 卸载段执行 `RMDir /r "$INSTDIR"`，放安装目录里的数据会被卸载连根删掉。
  判断依据是安装目录里有 `Uninstall.exe`（便携包没有）。
- `documents/{document_id}/original.pdf` 保存原始文件；
- `metadata.json` 保存文档级元数据与处理状态；
- `pages.jsonl` 保存逐页文本；
- `chunks.jsonl` 保存分片后的可检索文本；
- `index/zhifan.sqlite3` 作为结构化数据与 FTS5 索引主入口；
- `wrong_questions/wrong_questions.jsonl` 可作为错题导出或调试备份，不替代 SQLite 主表。

## 3. document_id 规则

第一版建议使用 UUID 作为 `document_id`。

建议规则：

- 上传时生成 UUID，例如 `doc_8f8d4e0b9f2a4e7f8a1b0c3d4e5f6789`
- 文件目录、SQLite 主键、问答出处、错题引用统一使用该 ID
- 第一版先不做基于文件内容 hash 的去重

后续可扩展：

- 使用文件内容 hash 的短 ID 作为去重辅助键
- 在不改变主键设计的前提下增加 `content_hash`

结论：

- v0.1-alpha 第一版先 UUID
- 去重延后，不阻塞最小闭环

## 4. SQLite 表设计

### 4.1 documents

用于记录文档元数据、状态与本地路径。

建议字段：

- `id`
- `title`
- `file_name`
- `file_path`
- `page_count`
- `status`
- `created_at`
- `updated_at`

建议补充字段：

- `error_code`
- `error_message`

建议 SQL 草案：

```sql
CREATE TABLE documents (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  file_name TEXT NOT NULL,
  file_path TEXT NOT NULL,
  page_count INTEGER DEFAULT 0,
  status TEXT NOT NULL,
  error_code TEXT,
  error_message TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

### 4.2 pages

用于保存逐页文本，作为出处与分片上游数据。

建议字段：

- `id`
- `document_id`
- `page_number`
- `text`
- `created_at`

建议补充字段：

- `char_count`

建议 SQL 草案：

```sql
CREATE TABLE pages (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL,
  page_number INTEGER NOT NULL,
  text TEXT NOT NULL,
  char_count INTEGER DEFAULT 0,
  created_at TEXT NOT NULL,
  FOREIGN KEY (document_id) REFERENCES documents(id)
);
```

### 4.3 chunks

用于保存检索与问答使用的文本分片。

建议字段：

- `id`
- `document_id`
- `page_start`
- `page_end`
- `section`
- `content`
- `token_count`
- `created_at`

建议补充字段：

- `chunk_index`
- `char_count`

建议 SQL 草案：

```sql
CREATE TABLE chunks (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL,
  chunk_index INTEGER NOT NULL,
  page_start INTEGER NOT NULL,
  page_end INTEGER NOT NULL,
  section TEXT,
  content TEXT NOT NULL,
  char_count INTEGER DEFAULT 0,
  token_count INTEGER DEFAULT 0,
  created_at TEXT NOT NULL,
  FOREIGN KEY (document_id) REFERENCES documents(id)
);
```

### 4.4 wrong_questions

用于保存用户答错后的本地复习记录。

建议字段：

- `id`
- `document_id`
- `question`
- `options_json`
- `user_answer`
- `correct_answer`
- `explanation`
- `source_ids_json`
- `review_suggestion`
- `related_points_json`
- `created_at`
- `review_count`
- `last_reviewed_at`

建议 SQL 草案：

```sql
CREATE TABLE wrong_questions (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL,
  question TEXT NOT NULL,
  options_json TEXT NOT NULL,
  user_answer TEXT NOT NULL,
  correct_answer TEXT NOT NULL,
  explanation TEXT NOT NULL,
  source_ids_json TEXT NOT NULL,
  review_suggestion TEXT,
  related_points_json TEXT,
  created_at TEXT NOT NULL,
  review_count INTEGER DEFAULT 0,
  last_reviewed_at TEXT,
  FOREIGN KEY (document_id) REFERENCES documents(id)
);
```

### 4.5 review_tasks

`review_tasks` 把 WeaknessItem 描述的知识缺口转换成用户下一步执行的动作。V1 只支持回看学习单元，
不承载 FSRS、到期算法或掌握度判断。

关键字段：

- `id`
- `weakness_item_id`（唯一）
- `document_id`
- `learning_unit_id`
- `question_id`
- `source_attempt_id`
- `action_type`（V1 固定为 `review_learning_unit`）
- `status`（`pending / in_progress / awaiting_validation`）
- `created_at / started_at / action_completed_at`

唯一性由 `UNIQUE(weakness_item_id)` 保证。初始化通过 `CREATE TABLE/INDEX IF NOT EXISTS`
幂等升级旧 SQLite。当前资料重处理只替换当前 Pages/Chunks/FTS 并建立新 revision；
必须保留旧 LearningUnit、Question、AnswerAttempt、WeaknessItem、ReviewTask、
ReviewValidationAttempt、冻结 Instrument Snapshot 及追加自评的历史关系。
不得通过删除学习历史绕过外键约束，也不得用当前资料或新规则改写旧回答/评价。
实现见 [replace_document_content](../backend/app/services/document_ingestion.py)。
旧任务是否可执行由各自 revision / frozen-source 合同决定，不等于保留后全部仍可普通训练。
当前 ReviewTask 还支持 `validated`；手动来源绑定复习允许无 WeaknessItem，不能把上方
旧字段/状态列表当完整当前合同。升级和重处理须在隔离数据上验证历史可访问及快照不变。

ReviewTask 展示 WeaknessItem 当前的遗漏点、错误原因和出处，因此 `source_attempt_id` 也必须与
WeaknessItem 的 `attempt_id` 保持同一证据版本。同一题再次作答时，两者在写 AnswerAttempt 的事务中
同步更新。是否改变 `review_tasks.status` 由 Review 领域单独判定（`review_task_service`），作答域只提供
Attempt / WeaknessItem 事实：只有此前已 `validated` 的任务在新的失败观察下翻回 `pending`，其余状态保留；
重开只改状态与来源证据，保留验证历史列与 `review_validation_attempts` 行，不构成掌握判断。

任务创建也发生在该失败写事件事务内（同一入口）；历史 WeaknessItem 缺少任务时，由启动时的
幂等 reconcile（`reconcile_all_review_tasks`）补齐。reconcile 只补新建，不重写已有任务，
也不为已被 superseded 的 revision 建任务，可重复执行。任务列表读取是纯读：使用只读连接，
不创建、不改写任何行。

## 5. FTS5 设计

第一版默认使用 SQLite FTS5 做本地关键词检索，不上向量检索。

建议建立 `chunks_fts` 虚拟表。

字段建议：

- `chunk_id`
- `document_id`
- `content`

建议 SQL 草案：

```sql
CREATE VIRTUAL TABLE chunks_fts USING fts5(
  chunk_id UNINDEXED,
  document_id UNINDEXED,
  content
);
```

同步策略建议：

- `chunks` 写入成功后，同步插入 `chunks_fts`
- 删除文档时，同时删除对应 `chunks` 与 `chunks_fts`
- 第一版不引入复杂触发器，可以先在应用层维护一致性

## 6. 数据流

第一版建议数据流如下：

```text
PDF 上传
→ 保存 original.pdf
→ 提取 pages
→ 切 chunks
→ 写入 SQLite
→ 写入 FTS5
→ 问答/出题时检索 chunks
→ 返回 sourceIds
→ 前端展示原文出处
```

进一步展开：

```text
用户上传 PDF
→ 生成 document_id
→ 保存到 data/documents/{document_id}/original.pdf
→ 写入 documents 表，status=uploaded
→ 解析页文本
→ 写入 pages.jsonl 与 pages 表
→ 按规则切分 chunks
→ 写入 chunks.jsonl 与 chunks 表
→ 同步写入 chunks_fts
→ 文档状态更新为 indexed
→ 用户提问时用 FTS5 检索 chunks
→ QA / Quiz / Wrong Question 仅引用已命中的 chunks
```

## 7. 当前不做

v0.1-alpha 第一版明确不做：

- OCR
- 扫描版 PDF 支持
- 向量数据库
- 默认语义检索
- 云同步
- 账号系统
- 团队协作
- DOCX / PPTX / EPUB
- 复杂表格还原
- 公式结构化重建
- 自动复习计划

补充说明：

- 语义检索仍保留为后续高级设置方向，但不是默认路径；
- 错题以本地保存为目标，不设计云端同步或多人共享。
