# ADR 草案：ReviewTask 双形状（R1-005）

- **状态：草案（DRAFT）——未生效，需要产品决策**
- 日期：2026-11-13
- 对应条目：`docs/architecture/R1_BACKLOG.yaml:312`（`R1-005`，`status: BLOCKED`）
- 范围：**只新增本文档**。不涉及代码、schema、迁移、已有文档；不改变任何 BLOCKED 状态
- 不受本文影响：`R1-014`（failed 资料是否接管会话）仍为 `BLOCKED`，本文不对它作任何表述
- 谁来决定：产品负责人。本文只把选项、代价与不可逆点摆到可比较的位置，不替产品拍板

本文的每一条现状描述都能落到具体文件与行号；凡是**没有**在本仓库核实的内容，显式标【本仓库未核实】。

---

## 1. 问题陈述

### 1.1 两种形态是什么

`R1-005` 说的"双形状"不是两张同构的表，而是**两个不同语义的对象**恰好都叫"复习任务"：

| | 旧：`review_tasks` | 新：`review_sessions` |
| --- | --- | --- |
| 表 | 单表，`schema.sql:185-215` | 6 张表（`m0006_review_sessions.py:49`：session + prompts + hints + responses + teaching_segments + schedules），反馈在 `m0009_review_feedback.py` |
| 载体 | **一行一条任务，可 UPDATE** | **一行一次活动，状态只能向前走；子记录 append-only 触发器**（`m0006:248-292`） |
| 状态词 | `pending` / `in_progress` / `awaiting_validation` / `validated`（`schema.sql:193-194`） | `prepared` / `active` / `completed` / `abandoned`（`m0006:37`） |
| 状态含义 | **本轮验证结果**：`validated` = E2 验证通过；`wrong`/`partial` 回到 `pending`；新失败证据可把 `validated` 重新打开（`review_task_service.py:101-121`、`review_validation_service.py:103-108`） | **活动是否结束**：`completed` 明确**不等于**验证、也不等于掌握（`m0006:4-8`、`review_session_service.py:617-618`）；终态，不可删除（`m0006:257-292` 的 no-delete 触发器） |
| 指向的对象 | 一道题 + 一个弱点（`question_id NOT NULL`、`weakness_item_id`、`source_attempt_id`） | 一个 scope（`concept`/`note`/`resource_section`/`capability`/`phase`，`review_session_service.py:109-115`），题目是子表里的 prompt 行 |
| 并发手段 | 无 revision；前置状态写在 SQL `WHERE ... AND status = ?` 里 | `revision` 乐观锁（`review_session_repository.py:80-112`），版本不符返回 409 |

**结论：差异不是字段命名，而是"可变的验证结论行"与"不可变的活动日志"两种数据模型。**

### 1.2 旧表内部还有两个形状（同一判别列的两种读法）

`schema.sql:187` 的 `weakness_item_id TEXT UNIQUE` **可为空**（由 `database.py:453` 的 `_upgrade_optional_review_weakness` 把 `NOT NULL UNIQUE` 放宽），于是同一张表承载：

- `legacy_weakness`：`weakness_item_id IS NOT NULL`，弱点驱动的学习单元复习，归 `review_task_service.py`；
- `legacy_recall`：`weakness_item_id IS NULL`，来源绑定的自我复述，归 `recall_service.py`，完成后写 `status='awaiting_validation'` 且 `validation_result='unknown'`，因为它**不做语义判定**（`legacy_review_adapter.py:17-22`、`repositories.py:558-583`）。

判别列是隐式的（是否为空），没有 `shape` 列；`legacy_review_adapter.py:79-81` 用 `weakness_item_id is None` 当场推导。

### 1.3 产生路径（谁写、什么时候写）

旧形状有**四处产生路径、5 个写入函数**；写 SQL 只在 `app/storage`（G3，`ARCHITECTURE_GATE.md:12`），服务层一律经 `repositories.py` 原语：

1. 作答失败产生新证据 → `review_task_service.py:123` `sync_review_task_evidence_in_connection`（调用方：`answer_service.py:546`、`action_session_service.py:155`）；
2. 启动期 reconcile → `main.py:76-78` → `review_task_service.py:440` `reconcile_all_review_tasks`；
3. 显式动作 → `review_task_service.py:490`（start）/ `:518`（complete）；
4. 回忆型 → `recall_service.py:251` `start_review` → `repositories.py:558`（插入即 `in_progress`）。

新形状只有一个产生路径：`review_session_service.py:481` `create_session`，当前唯一产品入口是学习地图单元「为这个单元开始复习」（`AnalysisPage.tsx:839`，scope 只用 `resource_section`）；`/review` 只负责 `activate`/`close` 与只读回看（`ReviewPage.tsx:36-45`）。

### 1.4 今天在界面上的实际样子：两个队列并排，不能相加

- `/weakness` → `WeaknessPage.tsx:49` 读`getReviewTasks`，路由标题是**"旧复习队列"**（`routes.ts:167`）；
- `/review` → 只读新会话与排期（`ReviewPage.tsx:36-45`），导航项"复习"指向它并带 `legacyPrefixes: ['/weakness']`（`routes.ts:93`）。

已经有一层**只读联合投影**：`legacy_review_adapter.py` + `GET /api/review/legacy-tasks`（`api/review_sessions.py:323`）+ 前端 client `clients/review.ts:586`。但**目前没有任何页面消费它**（全仓只有 `clients/review.test.ts:199` 调用），所以它是库，不是产品面。

这与 `docs/ux/OBJECT_MODEL.md:218`、`docs/ux/DESIGN_A_TRADEOFFS.md:176`（R4）、`docs/ux/DESIGN_B_TASK_FIRST.md:731`（B-7）一致：两个队列**只能并列显示，不能相加**。

### 1.5 已经存在的"兼容"决定，以及它没有解决什么

`docs/DECISIONS.md:564-580`（2026-11-05）已经决定：旧两形态**显式保留**、只在新视图层打稳定标签、真实身份仍是旧 `review_task_id`、联合视图只读、`completed ≠ mastered`。那一条**没有**回答 R1-005 的问题，只回答了"现在不要动"：

- 它没说 `review_tasks` 未来是否并入新会话；
- 它没说"待处理队列"的权威是哪一边；
- 它没有让 `review.record_attempt` 解锁——该写工具至今"声明但不可用"，理由正是 R1-005 未决（`docs/architecture/DESKTOP_V1_CONTRACTS.md:410-412`）。

### 1.6 需要产品回答的那一个问题（本草案的靶心）

`R1_BACKLOG.yaml:336` 的 `blocked_reason` 写得很具体：**"ReviewTask 完成是否等同 Verification，历史任务如何兼容。"**

拆成三个必须回答的子问题：

1. **一次"复习活动做完"是否等于"这一轮验证通过"？**（旧表说"通过才叫 validated"；新表说"结束就是结束"）
2. **旧任务的"可重开"语义要不要保留？**（`validated → pending` 由新的失败证据触发，是新模型里没有的能力）
3. **用户视野里"待处理"是一个队列还是两个？**（可以是一个**列表**，但不必是同一个**实体**）

---

## 2. 三个候选方案

三方案的差别只有一句话：**"哪一个对象的形状被改变"**——A 改表，B 改产品表述，C 改历史数据。

### 方案 A：一表兼容（保留一张表，可空列 + 判别列共存）

**做法**：把 `review_sessions` 的全部能力搬进 `review_tasks`，用 `shape` 判别列区分 `legacy_weakness` / `legacy_recall` / `session`；新列（`scope_kind`、`scope_json`、`revision`、`activity_id`、`title`、`idempotency_key`）可空；旧列（`question_id`、`action_type`、`source_attempt_id`、`validation_*`）对新形状可空；所有 CHECK 改写成"按 shape 分支"的合取式。

**代价**：

| 代价 | 依据 |
| --- | --- |
| 现有 4 条 CHECK（`status` 枚举、`action_type = 'review_learning_unit'`、`validation_result` 枚举、`validation_count >= 0`）都要变成 `CASE WHEN shape=... ` 分支；`review_sessions` 侧还有 4 条互斥 CHECK（3 条时间/状态 + 1 条幂等键成对，`m0006:96-100`）要搬进来 | `schema.sql:192-201`、`m0006:96-100` |
| append-only 触发器必须按 shape 加条件（旧形状今天允许 UPDATE `status`，新形状禁止改写子记录） | `m0006:248-292` vs `repositories.py:675-720` |
| 旧表的 5 个写入入口（§1.3）与新会话写入点全部要在同一张表上分辨形状，`§4.6.1` 判定标准 1（唯一业务不变量）当场不成立；G4（状态推导只在 Review 服务内）本来就没实现，A 会让它更难实现 | `ARCHITECTURE_CONTRACT.md` §4.6.1 表；`ARCHITECTURE_GATE.md:17` |
| 新会话的 5 个子表仍需外键指回这张表，但其中 prompts/responses 的语义只对 `shape='session'` 有意义 → 孤儿子表或可空外键 | `m0006:122-186` |
| 每加一个新 scope kind 都要改这张表的 CHECK，加一次就多一次全表重建迁移 | `m0006:36-40` |

**失败场景**：一条"半新半旧"的行通过分支 CHECK——例如 `shape='session'` 但带着 `validated` 与 `validation_result='correct'`。这种行在读取时会同时被旧投影和会话读路径认领，产生两个界面各显示一次、状态解释互相矛盾，而**没有任何约束能拦住它**（这正是"用假资料/空字段悄悄统一"被 `CURRENT_PRODUCT_SCOPE.md:52` 明令禁止的形态）。

**不可逆点**：CHECK 一旦放宽成"分支式"，收紧回去需要全表重建 + 逐行判定历史行属于哪一支——而历史行本身**不携带足够信息**（1.3 的第 4 条写入路径插入时就没有 `validation_*`）。

**回滚边界**：加列可回滚（`ALTER TABLE ... ADD COLUMN` 无数据损失）；**改写 CHECK 与触发器不可回滚**，只能靠"迁移前备份 + 不提供 down 迁移"。

---

### 方案 B：拆表（老任务与新任务分表，各自状态机）

**做法**：**承认现状为终态**。`review_tasks` 只承载旧两形态，`review_sessions` 只承载新活动，互不迁移、互不设外键（今天就是如此，`OBJECT_MODEL.md:158-160`）。把"兼容"限定在**只读投影**上：`legacy_review_adapter.py` 已经是这份投影，产品决定只有两条——(a) 是否把它接到界面上成为一个**列表**；(b) 列表里两个来源是否允许**相加**成"待处理总数"。

**代价**：

| 代价 | 依据 |
| --- | --- |
| **两套状态词永久并存**。任何"待处理"文案都必须说清是哪一个对象的状态，否则就是第三份语义副本 | `ARCHITECTURE_CONTRACT.md` §8.3 已记录页面文案副本风险 |
| 两个**产生者**永久在跑：启动期 reconcile 与作答失败产生旧任务，学习地图产生新会话；用户可能在两个地方被要求做同一件事 | `main.py:76-78`、`answer_service.py:546` vs `AnalysisPage.tsx:839` |
| `review.record_attempt` **仍然无法解锁**——它必须选一个目标形状，B 只是把"选哪一个"变成显式的产品选择，而不是自动消失 | `DESKTOP_V1_CONTRACTS.md:410-412` |
| 联合列表必须一直是**只读**的；一旦给它加"从这里开始复习"的写动作，就等于偷偷合并两个状态机（`DECISIONS.md:570`） | `legacy_review_adapter.py:7-20` |
| 旧任务的"可重开"（`validated → pending`）与新会话的终态并存，用户看到同一天里一个对象能"重新变回待办"、另一个不能 | `review_task_service.py:101-121`、`m0006:257-292` |

**失败场景**：产品要"一个统一的待处理队列"，实现方在 B 之下用前端 `concat` 把两个列表拼起来并显示一个总数——这是**B 最现实的失败方式**，而且不改任何表，代码评审以外没有门禁能发现（`DESIGN_B_TASK_FIRST.md:731` 已把它标为禁区）。

**不可逆点**：数据层几乎不可逆点为零（不迁移任何行）。真正的不可逆点在**产品表述**：一旦界面让用户相信"这两条是同一类东西"，后续再解释"它们其实是两种对象"的代价高于现在就说清楚。这条不可逆是认知上的，不是数据上的——所以我把它写成"低"，但不写"零"。

**回滚边界**：任何一步都能退回"只并列显示、不显示总数"。这也是三方案里唯一**随时可回滚**的一个。

---

### 方案 C：迁移合并（一次性迁移到统一形状）

**做法**：启动期一次性把 `review_tasks` 的历史行迁进 `review_sessions`（+ prompts/responses/schedules 子表），旧状态词映射到新状态词，然后 `review_tasks` 冻结/删除；此后只有一套对象。

**代价**：

| 代价 | 依据 |
| --- | --- |
| **身份会被改写**：`review_tasks.id` 被两处外键直接引用——`recall_submissions.review_task_id`（`schema.sql:154`）与 `review_validation_attempts.review_task_id`（`schema.sql:225`）。换 id 就换掉了历史 Attempt 的可解释性锚点 | `schema.sql:154,225`；`DECISIONS.md:576,578` 已把这一点列为否决理由 |
| **验证列无处安放**：`validation_attempt_id`/`validation_count`/`validation_result`/`validated_at` 在新模型里没有对应列；要保留只能塞 `scope_json` 或新造列，要丢掉就是**改写历史事实** | `schema.sql:196-201` vs `m0006:76-102` |
| **子表要造行**：新会话的题目在 `review_session_prompts`，旧任务只有 `question_id`。迁移时要么为历史任务造 prompt 行（凭空生成内容 = 假数据），要么留下空会话（空字段统一 = 空壳） | `m0006:122-143`；`CURRENT_PRODUCT_SCOPE.md:52` |
| **重开语义无家可归**：新状态机是单向终态；旧的 `validated → pending` 要么丢能力，要么在新表上加一条反向边——等于把旧状态机塞回新表 | `review_task_service.py:114-115`、`review_session_service.py:638` |
| **迁移只能在启动期跑完一个长事务**，失败必须整体回滚；`review_tasks` 参与外键，drop 前要 `PRAGMA foreign_keys` 编排，与既有两次手写重建同类 | `ARCHITECTURE_CONTRACT.md` §6、§4.3；`database.py:367`、`:453` |
| 27 个后端测试文件、448 处 `review_task` 引用会同时失效或需重写 | `backend/tests/`（`test_review_tasks.py` 73 处、`test_architecture_gate_review_sql.py` 70 处、`test_review_validation.py` 56 处…） |

**失败场景**：迁移成功但语义被抹平——历史 `validated` 行变成 `completed`，用户看到"已结束"的旧任务在同一天再次出现（因为新的失败证据又造了一条新会话），于是同一道题的历史被切成两段互不相认的记录，而旧 Attempt 仍指向一个已冻结的旧 id。

**不可逆点（这是三方案里唯一真正的一次性决定）**：迁移一旦提交，**旧状态词与验证列就永久消失**，没有任何"读旧列还原旧语义"的退路；`review_tasks` 若被 drop，连反向读取都不可能。回滚边界只有"迁移前的数据库备份"，且**不提供 down 迁移**（与仓库现有迁移框架一致：`schema_migrations` 只记已执行版本，`database.py:632-645`）。

---

## 3. 三方案对照

| 维度 | A 一表兼容 | B 拆表（承认现状） | C 迁移合并 |
| --- | --- | --- | --- |
| **迁移成本** | 中高：一次全表重建（放宽 4 条 CHECK、搬 4 条互斥 CHECK、触发器按 shape 分支），之后每次加 scope kind 再重建一次 | **低**：零 schema 改动；成本全在产品表述与文案所有权 | **最高**：一次性重放全部历史行 + 造子表行 + 改写两处外键 + 重写大量测试 |
| **读取路径是否写库** | 否（仍可 SELECT-only，与 `get_readonly_connection` 一致） | 否（现状已是：`legacy_review_repository` 与 `review_session_service.py:553-576` 都走只读连接） | 迁移本身是启动期写（合规，§6），但**风险是有人后来把它做成"读时懒迁移"** —— 那会违反不变量 4 |
| **是否破坏"一个实体一个状态转换入口"（§4.6.1）** | **破坏**：一张表上要同时满足两套不变量，判定标准 1 不成立 | **不破坏**：两套状态机各自有唯一入口（旧：`review_task_service.py:101,490,518` + `review_validation_service.py:283-293` + `recall_service.py:251`；新：`review_session_service.py:582,617`） | **部分破坏**：入口数量下降，但旧的"重开"能力要么丢失（能力倒退），要么在新表上新增反向边（新的第二套不变量） |
| **哪个决定不可逆** | 放宽后的 CHECK / 触发器（历史行不足以判定归属） | 只有**产品表述**（界面把两类算作一类），数据层随时可退 | **迁移本身**：旧状态词与验证列永久消失，只有数据库备份可退 |
| **失败后能否回到今天** | 能（加列可撤，但一旦写入混合行就不能） | 能 | **不能**（无 down 迁移） |
| **是否触碰 `R1-014`** | 否 | 否 | **可能间接触碰**：若迁移同时处理 failed 资料的会话接管，就越界了 |
| **能否解锁 `review.record_attempt`** | 能，但要先定义 shape 选择规则 | 不能自动解锁，需要显式产品选择（推荐：工具只写新会话，旧任务仍由领域事件产生） | 能（只剩一个目标） |

---

## 4. Anki 的参考：`review_log` 只追加不改写，是否让"不拆表"走得通

### 4.1 先把这条参考的事实边界说清

本仓库**只记录了两条**与 Anki/FSRS 相关的可借鉴内容（`docs/REFERENCE_STACK.md:169-176`）：

- 调度做成**纯函数**，签名 `(memory_state, rating, now, params_version) -> (next_state, interval_days, due_at, review_log)`，不碰数据库；
- **不把 `Card` 当持久化实体**——"那会和 `review_tasks` 形成两套状态机"（同文件 `:206` 的"明确不照搬"表）。

也就是说：**"卡片形状可以变，但 `review_log` 只追加不改写"这句话本身不在本仓库的记录里**【本仓库未核实】。`REFERENCE_STACK.md:218` 只核对了 Anki 的主许可证（AGPL-3.0，代码不可复制），`docs/` 全文没有 `revlog` 的结构描述。采用前必须回到上游文档重新确认，否则就是拿印象当依据。

### 4.2 如果这条成立，它能支持"不拆表"到什么程度

它等价于一条设计规则：**可变的是"对象当前状态"，不可变的是"每次复习的日志行"**。按这条规则，"一表兼容"（方案 A）在原理上可行——只要满足两个前提：

1. **状态行的列形状可以演进，但历史行不被重写**（加列、加 shape 都只影响新行）；
2. **每一次复习都留一条只追加的日志**，读历史时从日志重建，而不是依赖状态列曾经的样子。

对照现状：

| 前提 | 现状 | 差距 |
| --- | --- | --- |
| 日志只追加 | 部分成立：`review_session_*` 有 no-update/no-delete 触发器（`m0006:248-292`）、`review_validation_attempts` 逐条追加（`schema.sql:217-230`）、`answer_attempts` 是事实表 | 旧 `review_tasks` **自己没有日志**——它是一行被反复 UPDATE 的状态 |
| 状态可从日志重建 | **不成立**：没有"状态转换日志"表。`review_tasks` 只能看到当前值；`review_validation_attempts` 记录的是验证结论，不记录 `pending→in_progress` 这类转换 | 需要新增一张按 `(task_id, at)` 追加的转换/尝试日志，或把 `answer_attempts` 提升为唯一日志 |
| 重开是"派生"而非"改写" | **不成立**：`reconcile_decision` 直接改写 `status`，并覆盖 `source_attempt_id`（`repositories.py:857-860` 的 `CASE WHEN next_status='pending'`） | 要改成"读时按最新证据派生本轮结论"，这会动 §4.6.1 判定标准 1 与 §5.2 的"决策只在一处"表述 |

### 4.3 这条参考能不能单独救 A

**不能"单独"救。** 它能把 A 从"两个模型硬塞进一张表"变成"一张状态表 + 一份只追加日志"，但那要求先接受两个契约变更：

1. `review_tasks` **不再承载"本轮验证结论"这个事实**（改为从日志/证据派生）——这直接改写 `DECISIONS.md:564-580` 的语义基础（旧 `validated` 由验证服务写入）；
2. 新增一张跨两种形状的转换日志表，并按 `review_task_id` 统一键空间（`review_validation_attempts` 与 `review_session_responses` 的键今天是不同的）。

这两条都是**改事务语义与状态所有权**，按 `ARCHITECTURE_CONTRACT.md` §7 与 `AGENTS.md`「Stop and ask」必须先有产品决定；它们**不是** `R1-005` 的附带产物，而是 `R1-005` 一旦选 A 之后必须连带的第二个决定。这也是本文不建议 A 的主要理由：**A 的真实成本不在加列，而在这两个契约变更。**

---

## 5. 推荐

### 推荐：**方案 B（拆表 / 承认现状）**，并把"兼容"限定为只读联合投影

理由（按权重）：

1. **唯一不碰历史事实的选项**。A 与 C 都要么放宽约束让混合行成为可能（A），要么改写 `validated`/`validation_*` 这些已落库的事实（C）。旧 `validated` 的含义是 `DECISIONS.md:576,578` 明确保护的对象，B 是唯一不需要重新解释它的方案。
2. **唯一不破坏 §4.6.1 的选项**。今天两套状态机各自有唯一决策点（见 §3 第三行）；A 会让"一张表两套不变量"成为常态，而 G4（`review_tasks` 状态推导只在 Review 服务内）本来就**未实现**（`ARCHITECTURE_GATE.md:17`），没有门禁兜底。
3. **成本最低且可回滚**。B 的数据层不可逆点为零；A/C 都有"做完就回不去"的环节。
4. **与已有决定一致**。`DECISIONS.md:564-580` 已经是 B 的数据面决定；选 B 等于把它确认成长期方向，而不是今天的临时妥协——这样"临时妥协"就不会被误当成"还没想清楚"。
5. **不动 `R1-014`**。B 只谈复习域，不触碰 failed 资料是否接管会话。

### 推荐方案下还需要产品逐条确认的 5 件事（缺一条 B 也无法生效）

| # | 问题 | 建议默认（供选择，不是已决） |
| --- | --- | --- |
| B-1 | "待处理"在界面上是一个**列表**还是两个入口？ | 一个列表，但**标明来源**（"旧弱点复习"/"旧自主回忆复习"/"本次复习会话"），不显示跨来源总数 |
| B-2 | 两个来源的任务允许**相加**成"共 N 条"吗？ | 不允许。相加即暗示同一实体（`DESIGN_B_TASK_FIRST.md:731`） |
| B-3 | `review.record_attempt` 写哪一边？ | 只写新会话（`create_session` + `record_response`）；旧任务继续只由领域事件产生，不给工具层开第二个写入口 |
| B-4 | 旧任务的"可重开"是否保留？ | 保留（它是现有语义，`review_task_service.py:114-115`）；这是 B 下**不需要改代码**的默认 |
| B-5 | "复习活动结束"是否等同"本轮验证通过"？ | 不等同。这是 B 与现状一致的答案：新 `completed` 已经明确为非验证（`m0006:4-8`），旧 `validated` 继续只由 E2 验证产生 |

### 如果产品最终要"一个统一对象"（即否决 B 的推荐）

那么正确的进入顺序是 **A 的前置契约变更 → 再评估 C**，而不是先做 A 或 C：

1. 先决定"验证结论是否从状态列移出、改为派生"（§4.2 前提 3）；
2. 再决定"是否新增统一转换日志表并统一键空间"（§4.2 前提 2）；
3. 这两条落地之后，A 与 C 的差别才只剩"是否迁移历史行"，届时再比一次。**在 1 与 2 未定之前，A 和 C 都不具备实施条件。**

### 本草案的效力

**本草案需要产品决策，未生效。** 它不改变 `R1-005` 的 `BLOCKED` 状态，不产生代码或 schema 改动，也不构成对 `DECISIONS.md:564-580` 的修订。产品答复后，正确的落地顺序是：先按答复修订 `DECISIONS.md`（新增一条带日期的决定），再视结论更新 `CURRENT_PRODUCT_SCOPE.md` §5 与 `R1_BACKLOG.yaml` 的 R1-005 条目，最后才谈实施。

---

## 6. 三条路线共同的失败场景与回滚边界（R1-005 验收要求）

| 失败场景 | 触发条件 | 现状能不能发现 | 回滚边界 |
| --- | --- | --- | --- |
| 混合行同时被两个读路径认领 | 选 A，且分支 CHECK 写漏一支 | 不能。G3 只保证写 SQL 在 storage 内，不保证前置条件 | 只能回退到迁移前备份 |
| 界面把两个来源相加成"待处理总数" | 选 B，前端 `concat` | 不能。没有门禁检查"跨来源计数" | 撤销该次前端改动即可 |
| 迁移后历史 `validated` 被显示为"已结束" | 选 C | 不能。旧列已删除，无从对账 | 只有数据库备份 |
| 启动期迁移失败留下半迁移库 | 选 C，长事务中断 | 能部分发现：`PRAGMA foreign_key_check`（`database.py:471`）会在重建路径上抛错 | 事务回滚 + 备份 |
| 读路径被写成"懒迁移" | 任一方案，实现走捷径 | 能：不变量 4（`ARCHITECTURE_CONTRACT.md` §6）与既有只读连接测试覆盖 | 代码回退 |

---

## 7. 明确不在本草案范围内

- **不改任何代码、schema、迁移**；不新增表、不新增列。
- **不改任何已有文档**（包括 `DECISIONS.md`、`CURRENT_PRODUCT_SCOPE.md`、`R1_BACKLOG.yaml`）。
- **不推进 `R1-014`**（failed 资料是否接管会话）：本文任何一段都不构成对它的暗示。
- **不给 `review.record_attempt` 的最终形状下结论**：B-3 只是选项，等产品答复。
- **不评价 FSRS 是否接入**：`REFERENCE_STACK.md:89-101` 现状是"当前不实装"，本文不改变它，只引用其"纯函数 + 不持久化 Card"的约束作为 §4 的边界。

---

## 附录：本文引用到的现状证据

| 主张 | 证据 |
| --- | --- |
| 旧表单表四状态、`weakness_item_id` 可空 | `backend/app/storage/schema.sql:185-215`、`database.py:453` |
| 旧状态转换的三个决策位置 | `review_task_service.py:101-121,490-543`、`review_validation_service.py:103-108,283-293`、`recall_service.py:251-268` |
| 旧表的产生路径与写入函数 | `review_task_service.py:123,301,440,490,518`、`recall_service.py:251`、`repositories.py:520,558,675,692,709,838` |
| 旧表没有转换日志、reopen 直接改状态列 | `repositories.py:838-880`（`expected_status` + `CASE WHEN 'pending'`） |
| 新会话 6 表 + append-only 触发器 | `backend/app/storage/migrations/m0006_review_sessions.py:49,76,122,144,165,192,219,248-292` |
| 新会话状态与 revision 乐观锁 | `m0006:37,81-82`、`review_session_repository.py:80-112` |
| 新会话读路径只读 | `review_session_service.py:553-576` |
| 两个界面入口 | `frontend/src/pages/WeaknessPage.tsx:49`、`frontend/src/pages/ReviewPage.tsx:36-45`、`frontend/src/lib/routes.ts:93,167` |
| 只读联合投影已存在但无页面消费 | `legacy_review_adapter.py`、`api/review_sessions.py:323-339`、`frontend/src/lib/clients/review.ts:586`（仅 `review.test.ts:199` 调用） |
| 2026-11-05 兼容决定 | `docs/DECISIONS.md:564-580` |
| `review.record_attempt` 因未决而不可用 | `docs/architecture/DESKTOP_V1_CONTRACTS.md:410-412` |
| 外键引用旧任务 id | `backend/app/storage/schema.sql:154,225` |
| G3 已实现（基线为空）、G4/G5 未实现 | `docs/ARCHITECTURE_GATE.md:12,17,18` |
| §4.6.1 判定标准与旧表多写入口复核结论 | `docs/ARCHITECTURE_CONTRACT.md` §4.6.1 表、§5.2、§8.1 |
| 队列文案所有权与页面副本风险 | `docs/ARCHITECTURE_CONTRACT.md` §2.2、§8.3；`frontend/src/lib/review-task-status.ts` |
| FSRS 纯函数签名 / 不持久化 Card | `docs/REFERENCE_STACK.md:169-176,206` |
| 两队列不能相加 | `docs/ux/OBJECT_MODEL.md:218`、`docs/ux/DESIGN_A_TRADEOFFS.md:176`、`docs/ux/DESIGN_B_TASK_FIRST.md:731` |
| 迁移只有 up、无 down | `backend/app/storage/database.py:632-645,795` 与 `schema_migrations`（`schema.sql:554`） |
| Anki `review_log` 只追加的原始表述 | 【本仓库未核实】`docs/` 无 `revlog` 结构记录，采用前需回上游核对（`REFERENCE_STACK.md:218` 只核对了许可证） |
