# 参考栈与借鉴边界

## 目的

记录当前项目可以借鉴什么，以及为什么当前不直接接入。

## 当前直接借鉴原则

- 先借鉴工作方法和架构边界
- 不提前复制重依赖
- 不把“候选方案”写成“当前依赖”

## 工作流与工程治理

### Codex

借鉴：

- `AGENTS.md`
- review gate
- handoff
- compaction / 阶段收口

当前用途：

- 规范开发边界
- 规范文档同步
- 规范交接与评审

## 前端参考

### TanStack Query

借鉴：

- server state 管理心智
- 加载 / 错误 / 失效策略

当前状态：

- 只参考，不接入

### shadcn/ui / Radix

借鉴：

- 组件拆分方式
- 低耦合 UI 组合思路

当前状态：

- 组件系统参考

## 解析与检索候选

### RAG-Anything

借鉴：

- 复杂文档与多模态 RAG 架构视角

当前状态：

- 只做架构参考
- 当前不接入

### turbovec

借鉴：

- 本地向量索引候选

当前状态：

- 当前不接入

### MinerU / Docling

借鉴：

- 后续 `ParserProvider` 候选

当前状态：

- 当前不接入

## 学习与记忆候选

### FSRS

借鉴：

- 后续复习算法候选

当前状态：

- 当前不实装

### Mem0 / Zep / Letta

借鉴：

- 后续学习记忆与长期状态管理

当前状态：

- 当前不接入

## LLM 评测与观测候选

### Ragas / DeepEval / promptfoo / Langfuse

借鉴：

- LLM 评测
- prompt 回归
- 观测与调试

当前状态：

- 当前不接入

## 当前结论

知返 v0.1-alpha 的策略不是“什么流行就接什么”，而是：

1. 先跑通单个文本型 PDF 学习闭环
2. 再接 DeepSeek
3. 再做 Provider 抽象
4. 最后评估复杂解析、记忆、检索和复习算法

## 桌面端（Desktop V1）参考（2026-11-06）

本节补上 v0.1-alpha 时期缺的一块：桌面壳、agent 运行时与本地数据层。**只记「借鉴做法」，
不记「引入依赖」**——每条要么能落到具体模块，要么不写。证据分级沿用调研时的标记：

- 【已核实】打开过官方文档或源码并读到对应内容；
- 【未核实】凭印象或只读到二手描述，采用前需再查。

### 一、按优先级排列的可借鉴项

**1. 待审批工具调用的字段与状态词汇（借鉴 OpenAI Agents SDK、AI SDK、LangGraph，MIT / Apache-2.0）【已核实】**

- 字段参考 `ToolApprovalItem`：`toolCallId`、`tool`、`arguments`、**`argumentsDigest`**、`expiresAt`。
  摘要与过期时间是防止「批准的是 A、执行的是 B」的最小手段。
- 状态词汇：`proposed → approved → executing → succeeded / failed / denied / expired / unknown`。
  `unknown`（副作用可能已发生但结果未落盘）**只能人工核对，不自动重试**。
- 落点：`tool_proposed` 事件与 action 记录。不引入 LangGraph 的 checkpointer——它每个 superstep
  写检查点，会与 action 记录形成两个状态权威，且让恢复路径写库。

**2. 迁移账本（借鉴 Alembic 的表结构，不引入 Alembic）【已核实】**

- `schema_migrations(version, checksum, applied_at, app_version)`；已应用迁移的 checksum 变化即拒绝启动。
- 现状是靠「列是否存在 / 表 SQL 是否包含某字符串」判断，能工作但**不可审计**：无法回答「这个库上跑过哪些迁移」。
- Alembic 的 batch（move-and-copy）本仓库已经手写了两处
  （`_upgrade_review_tasks_for_validation`、`_upgrade_optional_review_weakness`），可抽成一个内部 helper，
  减少重复步骤漂移。**autogenerate 不引入**——它会以 ORM 模型为 schema 真源，而我们的真源是
  `schema.sql` + 手写迁移。

**3. SQLite 连接与备份（借鉴 SQLite 官方文档）【已核实】**

- `busy_timeout` 本仓库**实测未设置**（`grep busy_timeout backend/app` 无结果），也未启用 WAL。
  可写连接应设置它，让瞬时锁竞争自动重试，而不是立刻 `SQLITE_BUSY`。
- 备份用标准库 `Connection.backup`（一次性全量会长时间持读锁；分页复制只在读页时短暂加锁），
  写到临时文件 → `fsync` → 原子 rename → 对副本跑 `PRAGMA integrity_check`。这与既有的
  「先 staging → 原子命名 → 再提交数据库」一致。
- **不要**用复制 `.sqlite3` 文件当备份：那不一致。

**4. 复习调度做成纯函数（借鉴 py-fsrs，MIT）【已核实】**

- 签名取 `(memory_state, rating, now, params_version) -> (next_state, interval_days, due_at, review_log)`，
  不碰数据库。调用方只拿到「建议到期时间」；`review_tasks` 的状态转换仍由既有唯一入口决定。
- 参数集与 FSRS 版本必须随任务一起持久化：更换参数不能静默改写既有到期日。
- 评分映射：`wrong → Again`、`partial → Hard`、`correct → Good`；`unknown` **不参与更新**。
  如果 UI 只有对错，就不要假装有 Easy。
- **不把 `Card` 当持久化实体**——那会和 `review_tasks` 形成两套状态机。

**5. 教学产物的组件目录校验时机（借鉴 OpenUI、A2UI，MIT / Apache-2.0）【已核实】**

- 组件 manifest 作为**单一 schema 源**，同时驱动后端允许的产物、前端渲染注册表、未来的提示生成。
- 当前后端「原样存取」可以保留，但应在**入库时**用 catalog 做校验：未知组件 / 未知 prop 直接拒绝或标记，
  而不是等到渲染时才报错。
- A2UI 的「扁平列表 + 稳定 ID」比深层嵌套树更适合 diff 与存储；若将来要增量更新，这是方向。
- **只引入一份组件定义**。同时引入 OpenUI Lang 与 A2UI catalog 会产生两套 schema 所有者。

**6. sidecar 监督的几个细节（借鉴 Tauri 官方文档与一个参考实现）【已核实】**

- 现有 Rust supervisor 已超出官方文档范围（`CREATE_NO_WINDOW`、Job Object `KILL_ON_JOB_CLOSE`、
  关闭 stdin 后 `wait()`、ready 帧带 protocol）。把官方文档当**一致性检查表**，不要为了「用官方 API」迁移。
- 可补三点：退出时先发关闭信号再超时强杀；把 supervisor 状态（down / restarting / failed）作为事件推给 UI；
  清理残留进程时按「进程映像名 + PID」**双匹配**，避免 PID 复用误杀。
- 一条关键语义：**读超时 ≠ 进程挂了**。IPC 请求超时后不要立刻重启 worker，否则同一 action 可能执行两次；
  应返回明确的超时错误，并让幂等键在 worker 重启后仍能命中。
- 不要改用 JS 的 `Command.sidecar` 启动 Python worker：那会把生命周期交给 shell 插件，与现有 supervisor
  形成两个所有者。

### 二、明确不照搬（与不变量的冲突）

| 方案 | 冲突 | 说明 |
| --- | --- | --- |
| LangGraph checkpointer | 读取路径不写库；单一所有者 | 每步写检查点，运行状态与 action 记录双权威 |
| Litestream 常驻复制 | 读取路径不写库；单一所有者 | 向源库写 `_litestream_lock` 并抢 checkpoint 写锁 |
| AI SDK 客户端审批状态 | 单一所有者 | 审批是否成立由客户端消息历史决定，后端授权退化为建议 |
| OpenAI Agents `RunState` | 单一所有者 | 持久审批决定与 action 记录重复；只借字段不借存储 |
| Alembic autogenerate | 单一所有者 | ORM 模型成为 schema 真源 |
| FSRS `Card` 直接持久化 | 单一所有者 | 与 `review_tasks` 两套状态机并存 |
| PyTauri 同进程嵌入 | 破坏可替换性 | Python 崩溃会拖死 WebView，worker 不再可独立重启 |
| MCP Apps 的 HTML + iframe | 后端只原样存取 | 会把「存组件树」变成「托管可执行内容」，打开 XSS 面 |
| 新增 Radix / Base UI / React Aria 包 | 不新增依赖 | 只借模式（data 属性表达交互状态、APG 键盘清单），不安装 |

### 三、未核实项（采用前需再查）

- PyTauri 的进程生命周期与退出清理：README 未覆盖，未读源码。
- LangGraph「每个 superstep 都写 checkpointer」：由文档与概念推断，未逐字确认写入频率。
- OpenUI 宣称的 token 节省比例（约 52%，作者自测）：未复现。
- A2UI 用户操作回传的具体消息格式：只读到搜索摘要，未读规范原文。
- `tauri-python-sidecar`：0 star、单作者、明确不承诺维护，只当模式快照，不能当依赖。
- 各项目的传递依赖许可证与专利条款：只核对了主仓库/官方页面的主许可证（Anki 为 AGPL-3.0，
  代码不可复制，只能读文档与行为）。

### 四、本轮结论

这些借鉴**不改变已合入的实现**：artifact 链路与 tool dispatcher 的顺序本来就是按本仓库不变量推出来的，
调研反过来印证了「先记意图、再执行、最后记结果」和「幂等键在授权与执行之前」是对的。

真正的新增量是四处：迁移账本、`busy_timeout`、调度纯函数、审批记录的字段与状态词汇。
它们都需要单独决策，不在本轮改动范围内。
