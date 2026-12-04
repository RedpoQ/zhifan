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

- `busy_timeout` 通过 `sqlite3.connect(..., timeout=5.0)` 的连接参数设置，不发 `PRAGMA busy_timeout`（读路径有
  authorizer 断言只发 SELECT/READ/FUNCTION/TRANSACTION）。journal mode 自 #421 起由可写连接工厂设为 WAL：
  `DELETE` journal 下提交中的写者会持 PENDING 锁住所有新读者，运行中轮询 run 状态因此间歇 500。
  WAL 下读者看快照，读写不再互相等待。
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

## 产品层借鉴（2026-11-13）

本节补的是**功能与交互层**的对照：知返的「组织 → 理解 → 训练 → 复习」向谁学、学什么、哪条不学。
判据不是「这家产品做得好不好」，而是它落到本仓库时**是否新增状态所有者或写入入口**
（`AGENTS.md` 不变量 1、`docs/ARCHITECTURE_CONTRACT.md` §4.6.1），以及是否符合 `docs/LEARNING_MODEL_V1.md`。

素材来源（只记「是什么 / 能不能用 / 来源在哪」，不复制原文）：

- `docs/ux/COMPETITOR_UX_RESEARCH.md`、`docs/ux/UX_PATTERN_MATRIX.md`：2026-11-12 的竞品机制与逐字证据（`E-*` 编号）；
- 本轮（2026-11-13）新抓：Anki 官方手册 `docs.ankiweb.net`（deck options、packaged decks）、
  SuperMemo `super-memory.com/help/il.htm`、Logseq 官方文档仓库 `logseq/docs`、SiYuan 变更日志、
  GitHub 仓库元数据（SiYuan、Logseq、Khoj、AnythingLLM、PrivateGPT、coss.com/ui、Kibo）。

每一条仍按本文件口径标【已核实】/【未核实】，并给「现在 / 以后 / 不借」的判断。

### 一、值得学的 6 个

#### 1. Anki（2023.10 起内置 FSRS）【已核实】

- **是什么**：单卡单屏的间隔重复复习器；旧算法是 SM-2，现役调度可用 FSRS（Free Spaced Repetition Scheduler）。
- **值得学的具体设计**：
  1. **复习是单焦点流程**：一屏一卡 + 固定位置的评分按钮 + 剩余进度。落到 `ReviewPage` 与
     `review_session_service`——「作答只在 `active`、`prepared` 必须先开始」这种状态机形态，本质上就是「一屏只做一件事」。
  2. **调度参数是可解释项**：`desired retention`（默认 90%）是「今天为什么这么多」的唯一旋钮；
     `Reschedule cards on change` **默认关闭**——换参数不改写既有到期日。落到本文件桌面端 §一.4 的调度纯函数：
     参数集与版本必须随任务持久化，切换不得静默改写历史到期日。
  3. **到期数量是事实，不是目标**：导航上一个数字即可，没有 streak 门槛。
- **现在**：借布局（单焦点复习）与「到期数量作为导航事实」；
  **以后**：接 FSRS 纯函数（必须带 `params_version`）；
  **不借**：Easy 档、`.apkg` 导入、note / notetype / card 三层模型（理由见§二）。

#### 2. SuperMemo 增量阅读（incremental reading）【已核实】

- **是什么**：把长文一篇篇放进同一队列，读一点、摘一段，再把摘录逐步提炼成问答，全部并入同一复习队列。
- **值得学的具体设计**：
  1. **两级对象 + 显式提炼**：先有 topic（摘录片段），再有 item（问答）；「提炼」是人工步骤而不是一键生成，
     摘录必须带 reference（来源可回溯）。落到 `ReadingPage` 划重点 → 候选卡（与已确认实体**分开显示**）→ `ReviewTask`。
  2. **topic 与 item 分开计数**：阅读进度与复习进度是两件事，不要用「每日 N 张卡」统一度量。
  3. **overload 有显式语义**：材料读不完时系统会排序/延后，但用户能看到「被延后了什么」。
- **现在**：两级对象已有雏形（笔记 + 候选卡，P-27 试验）；
  **以后**：只做「读不完的事实展示 + 用户自己排序」；
  **不借**：auto-postpone / auto-sort（它直接改写到期日 = 第二个调度器），也不把阅读页改造成刷题队列。

#### 3. RemNote【已核实，证据编号见 `COMPETITOR_UX_RESEARCH.md` §4】

- **是什么**：大纲笔记 + 内置卡片的学习工具，任何 bullet 可转卡，复习时卡片带大纲祖先作为上下文。
- **值得学的具体设计**：
  1. **上下文回显**：复习条目展示「属于哪段资料/哪个大纲」但不回显答案（E-RN-2）→ `ReviewPage` 条目头部。
  2. **划重点即带锚点引用**：划完可粘成能点回原文的引用（E-RN-7）→ `source_traceability` + 笔记引用块渲染。
  3. **到期数量在导航上**（E-RN-3）→ `OverviewPage` 的「今天的复习事实」块。
  4. **动作入口唯一**：omnibar 覆盖全部动作、菜单只作用于当前块（E-RN-9、E-RN-10）→ 命令面板只做导航（P-04）。
- **现在**：P-24 / P-25 / P-26 / P-04 试验；
  **以后**：AI 候选卡逐条采纳（P-27，必须与已确认实体区分显示）；
  **不借**：笔记条目与卡片同体（E-RN-1，触碰 `R1-005` BLOCKED）、streak 打卡（E-RN-11）、生成式调度（E-RN-5）。

#### 4. SiYuan 思源【已核实】

- **是什么**：隐私优先、自托管、块级粒度的本地知识库（AGPL-3.0，47k★），内置闪卡。
- **值得学的具体设计**：
  1. **块是身份，卡片是引用**：变更日志明确「支持将引用块制作为闪卡」「支持将标注块制作为闪卡」——
     任意块可制卡，但卡与块不共享身份。这正是 `R1-005` 反过来要求我们做的事：实体分开、引用单向。
  2. **引用锚点稳定到块**：块 ID 不随标题/路径变化，`sourceRefs` 的粒度选择可参照这一条（引用失效要能显式降级）。
  3. **本地优先 + 无账号**与知返存储形态同构（SQLite + 原文件 + revision sidecar），没有「必须上云才能用」的功能。
- **现在**：借「引用锚点稳定、卡与内容分离」，作为 P-24 的判据；
  **以后**：块级粒度笔记（需先定笔记与学习单元的关系）；
  **不借**：AGPL 代码（只读文档与行为）、全量反链视图、插件式扩展点（第二写入路径）。
  【未核实】SiYuan 的调度算法是否为 FSRS——本轮只在其变更日志读到「闪卡」，未见 FSRS 字样。

#### 5. Logseq journal（日记页）【已核实】

- **是什么**：以「今天」这一页为默认入口的大纲式知识库；卡片就是一个（加了 `#card` 的）块。
- **值得学的具体设计**（`logseq/docs` 的 `Getting started with the Journals page`、`Flashcards`）：
  1. **打开即今天**：每次打开落在当天日记页，午夜自动新建当天页——「从哪里开始输入」不需要用户决定。
  2. **日记页的 linked references 会显示提到该日期的笔记**，官方文档明说这是「给未来的自己留提醒 / TODO」的手段。
     落到 `OverviewPage`：首页应能回答「今天要做什么、上次停在哪里」（S4 恢复工作）。
  3. **卡片就是块**：加 `#card` 即卡——这一条是反例，见下。
- **现在**：借「首页 = 今天的事实」（与 Anki 的到期数量合并成一块，不新增页面）；**以后**：按日聚合的追加式输入；
  **不借**：把调度状态写在内容块上——Logseq 把 `card-next-schedule` / `card-repeats` / `card-ease-factor`
  存在块属性里，于是「改笔记」会顺带改动调度，与 `review_tasks` 形成两个状态权威（与本文件桌面端 §二同类冲突）。

#### 6. Polar（Polar Bookshelf / getpolarized.io）【已核实：上游已消失】

- **是什么**：把 PDF/epub 阅读、标注与间隔重复放进一个本地应用的「阅读型」学习工具。
- **值得学的那一条**：**标注在阅读视图内产生，并带着原文定位直接进入复习**——不用在阅读器、笔记、复习三处搬内容。
  落到 `ReadingPage` → `NotesPage` → `ReviewPage` 的链路：等于要求「划重点」的产物天生带 `sourceRef`。
- **现状核实（2026-11-13，这条必须写清楚）**：`getpolarized.io` 现解析到一个博彩站点；
  `github.com/burtonator/polar-bookshelf` 与 `burtonator` 账号均返回 404；只剩 2018 年停更的 fork
  `SilverHoodCorp/polar-bookshelf`（MIT，18★）。**因此它的现行功能形态【未核实】**，不能当参考实现引用。
- **现在**：不借实现（无上游可参照）；**以后**：也不借（同一设计已被 P-08「键盘优先阅读 + 标注固定边距」覆盖）；
  **不借**：代码、链接与依赖——文档里只保留「标注即带定位」这一条原则，不再引用其 URL 当证据源。

### 二、明确不借鉴

| 方案 | 冲突点 | 说明 |
| --- | --- | --- |
| Khoj / AnythingLLM / PrivateGPT（AGPL-3.0 / MIT / Apache-2.0）【已核实：仓库元数据】 | 与 Evidence-first 冲突 | 三者默认交付物都是「检索 + 聊天答案」：命中靠相似度，不区分「证据」与「解释」，也不承担「来源不足要拒答」。知返 S5 要求逐段引用 + 越界固定文案（P-18、P-19），这是判据层的差异，不是 UI 差异。另：三者的会话/记忆层会引入第二套状态所有者。只借「本地模型可替换」，已在 Provider 抽象里 |
| Obsidian 插件生态 | 单一所有者；写入必须并入既有入口 | 插件是第三方直接改 vault 文件与 `workspace.json` 的写入路径，无法在事务里先校验当前状态；「可扩展」这一层本质是把写入权交出去。只借 P-01（布局持久化）、P-03（钉住面板）、P-04（命令面板）三种模式，不借插件架构 |
| Anki `.apkg` 导入 | 外部调度器决定 `review_tasks` 状态 | Anki 手册原文：包内可能携带他人的调度信息与复习历史，而「导入别人分享的牌组时，通常不想采纳他们的间隔与复习历史」。导入即让别人的到期日进入我们的状态机；且 `.apkg` 的实体是 deck / note / notetype / card，映射过来会把知返压成卡片队列（`docs/PRODUCT_CHARTER.md` 明确不做 Anki 克隆）。可做**导出**，不做导入 |
| SRS 的「Easy」档 | 评分档位必须有真实输入来源 | 本文件桌面端 §一.4 已写「如果 UI 只有对错，就不要假装有 Easy」；Anki 手册进一步说明：忘记时按 Hard 而不是 Again，会让 FSRS 把间隔估得过高。伪造档位不只是 UI 失真，它会**污染参数**。规则收紧为：评分档位只能来自当前界面真能判定出的交互，多出来的档位宁可没有 |

### 三、两处纠正（2026-11-13 复检）

上一轮调研里有两处名字已过期，沿用旧名会 404 或被误导。

**1. Origin UI 已改名并入 `coss.com/ui`【已核实】**

- `originui.com` 301 → `https://coss.com/ui`；GitHub `origin-space/originui` 301 → `github.com/cosscom/ui`。
  README 首行即「coss.com/ui (**formerly Origin UI**)」，自述为 Cal.com 官方设计系统；旧组件保留在 `apps/origin/`
  （README 称 "Legacy Origin UI components (pre-acquisition)"）。
- 许可 **MIT**（`LICENSE`：Copyright (c) 2025 coss.com and Origin UI）。
- 数量级：`apps/origin/registry.json` 共 **646** 个 registry item —— **600** 个 `registry:component`
  （编号 comp-01…，即「区块/示例」）+ **40** 个 `registry:ui` 原语 + 5 hook + 1 lib；
  `apps/origin/registry/default/ui/` 实际 43 个 tsx。基于 **shadcn schema**
  （`components.json` 的 `$schema` 指向 `ui.shadcn.com/schema.json`）。
- 对知返的意义：前端视觉参考按 `coss.com/ui` 找，**不要再引用 originui.com 的链接**；借的是「区块示例」这一层，
  不装包（与 shadcn/ui 条目同一策略）。另：旧 Origin 的 Layouts 在 `origin-space/ui-experiments`，
  该仓库**无 LICENSE 文件（API `license=null`）**，不能默认可复制。

**2. Kibo UI 的真实仓库是 `shadcnblocks/kibo`【已核实】**

- `haydenbleasel/kibo` 与 `kibo-ui/kibo-ui` 均 301/404 至 `github.com/shadcnblocks/kibo`；
  站点为 `www.kibo-ui.com`。**MIT**（`license.md`：Copyright (c) 2023—Present shadcnblocks），约 4k★。
- 形态：monorepo 下 **41** 个组件包目录（kanban、gantt、editor、dropzone、tree、rating、status…；
  README 口径的 40 个组件包之外还有 `patterns` / `shadcn-ui` / `typescript-config` 三个非组件目录），
  另有 `packages/patterns` 里 **55** 个 shadcn 原语的成套变体（约 1100 个变体 tsx）。
- **定位是「复杂组件 registry」，不是设计系统**：它用 shadcn 的 CSS 变量，并封装 Radix 之外的 headless 库来省样板代码。
  对知返：借「成套变体」当视觉参照（例如我们自己手写的 `pill` / `status` / `spinner` 是否漏了状态），
  不引入组件包，也不把它当 token 来源。

### 四、证据与未核实项

**本轮实际读到并核实**（2026-11-13）：

- Anki 手册：FSRS 自 23.10 起内置；`desired retention` 默认 90%；`Reschedule cards on change` 默认关闭；
  「忘记时按 Hard」会让间隔偏高；`.apkg` 可能携带他人调度信息与复习历史。
- SuperMemo 官方 Incremental learning 页：五个基本技能（导入文章 → 阅读 → 摘录片段/问答 → 复习 → 应对大流量），
  topics 与 items 分开，以及 auto-postpone / overload 语义。
- Logseq 官方文档仓库：日记页是默认入口、午夜新建当天页、linked references 显示当日提及；
  卡片 = 带 `#card` 的块，调度属性（`card-next-schedule` / `card-repeats` / `card-ease-factor`）存在块上。
- SiYuan 变更日志：引用块 / 标注块可制作为闪卡、结构化闪卡、折叠块闪卡答案显示。
- 仓库元数据与许可证：SiYuan 与 Logseq 均 AGPL-3.0；Khoj AGPL-3.0、AnythingLLM MIT、PrivateGPT Apache-2.0；
  `cosscom/ui` 与 `shadcnblocks/kibo` 均 MIT；`origin-space/ui-experiments` 无许可证文件。

**未核实（采用前需再查）**：

- Polar Bookshelf 的现行功能与调度语义（站点已被占用，原仓库与作者账号均 404，只剩 2018 fork）。
- SiYuan 的调度算法是否为 FSRS（只在变更日志读到「闪卡」）。
- RemNote 的增量阅读机制（帮助中心与官网无原文，见 `COMPETITOR_UX_RESEARCH.md` §8 U1）。
- Khoj / AnythingLLM / PrivateGPT 的引用与拒答行为：只读了仓库描述与许可证，未逐条读其回答契约；
  本文对它们的判断建立在「默认交付物是聊天答案」这一公开定位上。
- SuperMemo `auto-postpone` 的具体触发条件与提示形态：只读到章节标题与概念。

**一条给 UI skill 的记录**【已核实】：`anthropics/skills` 的 `skills/frontend-design`（Apache-2.0；仓库根无 LICENSE，
各 skill 目录内有 `LICENSE.txt`）全文 **71 行、全为散文**，仓库内没有可执行 lint / checklist / 脚本。
它只能当**范例与反面清单**（反模板默认值、行长 < 80 字符、主动语态等文案规则），**不能当机检门禁**；
要变成门禁必须自己落成二值检查（本仓库落在 `.claude/skills/zhifan-ui-design` 与 WCAG 2.2 的阈值上）。
