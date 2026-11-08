# 目标完成确认：为什么必须新增迁移 `m0013`

> 状态：ACCEPTED（证据文档，非契约）。日期：2026-11-07。基线：`dd0b9be`。
> 归属任务：C2-A2-M0013（目标完成确认）。
> 结论先行：**`PROOF_INSUFFICIENT`** —— 现有结构**不能**回答"目标在何时被确认完成，以及当时的完成条件属于
> 哪一个 `goal_intent_versions` 版本"。
>
> 本文是**自包含**的：它内联了复现所需的全部实测值与查询，不依赖任何 git-ignored 文件即可被审阅、被引用。
> 表结构与写入语义的契约登记在 [`DESKTOP_V1_CONTRACTS.md` §10](DESKTOP_V1_CONTRACTS.md)。

## 1. 问题与判定标准

要可靠回答的问题有两个部分：**(a) 何时被确认完成**、**(b) 当时生效的是哪一版完成条件**。
"可靠"的判定标准（五条同时满足才算够）：

| # | 标准 | 现有结构 | 关键证据 |
| --- | --- | --- | --- |
| 1 | 可查询：一次确定性查询，不靠时间戳猜 | **否** | 能查"何时完成"（`occurred_at`），查不到"当时是哪个版本"；唯一"确定性"查询 `MAX(version_no)` 回答的是另一个问题（§3.1） |
| 2 | 有完整性约束：FK / 唯一约束保护版本引用 | **否** | `goal_lifecycle_events` 只有 1 个 FK（`goal_id → goals`），8 列没有一列可承载版本引用；不存在的版本 id 写进 `note` 被接受，`PRAGMA foreign_key_check` 为空（§3.3） |
| 3 | 抗漂移：后续追加版本不改变历史关联 | **否** | `update_goal` 在 `completed` 和 `archived` 状态下仍追加新意图版本（§2.4），`version_no` 从 1 漂到 N；"最新版本"永远指向改后的条件 |
| 4 | 非自由文本：不依赖 `note` / 注释 / JSON 约定 | **否** | `note` 的 CHECK 只要求 `length(trim(note)) > 0`；任意字符串被接受，且写错的 note 无法更正（append-only 触发器，§2.2） |
| 5 | 只读路径不写库 | **是** | 读接口走 `get_readonly_connection`，写被 SQLite 拒绝，多次读取行数不变。这条"是"同时是坏消息：读路径不能、也不应该把缺失的关联补出来 |

综合：问题的一半（"何时完成"）可答，另一半（"那时是哪个版本"）**不可答**，且不是"多写一条 SQL"能解决的
——缺的是列/表，不是查询技巧。

## 2. 现有结构的实测事实

### 2.1 `goal_intent_versions`（append-only，`m0005_goal_planning.py:70-95`）

```
id TEXT PRIMARY KEY, goal_id, version_no INTEGER CHECK(>0), name, short_name,
description, goal_kind, deadline, weekly_budget_minutes, completion_criteria,
source, migration_version, created_at,
UNIQUE(goal_id, version_no),
UNIQUE(id, goal_id),                                   <-- 复合 FK 的父键（已存在）
FOREIGN KEY(goal_id) REFERENCES goals(id) ON DELETE RESTRICT ON UPDATE RESTRICT
```

不可变：`goal_intent_versions_no_update` / `_no_delete`（`m0005:242-253`）；"必须是下一个号"：
`goal_intent_versions_insert_guard`（`m0005:255-263`）。历史本身是可靠的，缺的是"历史中的哪一条被确认"。

### 2.2 `goal_lifecycle_events`（append-only 事件流，`m0005_goal_planning.py:102-126`）

```
id, goal_id, event_kind CHECK(IN ('created','resumed','paused','completed','archived')),
from_status, to_status, note TEXT CHECK(note IS NULL OR length(trim(note)) > 0),
occurred_at, created_at,
FOREIGN KEY(goal_id) REFERENCES goals(id) ON DELETE RESTRICT ON UPDATE RESTRICT
```

`PRAGMA table_info` / `PRAGMA foreign_key_list` 实测：**8 列、FK 只有 1 条**（`goal_id → goals`），
没有任何列能存放意图版本。"完成只发生一次"由结构保证（`insert_guard` 要求 `from_status` 等于当前状态，
而 `completed` 只能去 `archived`），所以"哪一次完成"不是问题——问题只是"那次完成对着哪一份条件"。

### 2.3 `goals` / `goal_versions` 也承载不了

- `goals` 只有 `(id, created_at)`（`schema.sql:233-236`）；合同 `m0005` 明确该行永不扩张，`completed_at` 无处可放。
- `goal_versions`（`schema.sql:238-250`）属 Slice-1A 严格模型：`sealed_at` 只表示"定义集组装完成"，
  与产品目标的 `lifecycleStatus='completed'` 无关；`change_lifecycle` 从不写它，
  `_strict_model_projection` 只读计数并显式返回 `capabilityModel: not_established`。
  用 `goal_versions` 承载完成确认在语义上是错的。

### 2.4 服务层的两个关键事实

| 位置 | 事实 |
| --- | --- |
| `goal_intent_service.py:119-120` | `_now()` = `datetime.now(UTC).isoformat(timespec="seconds")` → **时间戳只有秒级精度** |
| `goal_intent_service.py:92-98` | `ALLOWED_LIFECYCLE_TRANSITIONS`：`completed → {archived}`，`archived → ∅`；完成不可逆 |
| `goal_intent_service.py:606-676` `change_lifecycle` | 只追加 `(event_kind, from_status, to_status, note, occurred_at)`；`note` 是唯一自由文本位 |
| `goal_intent_service.py:530-601` `update_goal` | 追加新意图版本；**不调用 `_require_writable`** → 已 `completed`/`archived` 的目标仍可改条件（漂移来源） |
| `goal_intent_repository.py:93-104` `current_intent_version` | `ORDER BY version_no DESC LIMIT 1` —— 这是"最新"，不是"确认时" |

### 2.5 迁移执行机制（决定新增步骤必须怎么写）

| 位置 | 事实 |
| --- | --- |
| `migrations/__init__.py:151-158` | `Migration.checksum` = **模块文件字节的 sha256**，每次读取都重算 → 步骤一经应用，该文件一个字节都不能改 |
| `migrations/__init__.py:60-79` | 单 `BEGIN IMMEDIATE` 由 runner 拥有；禁止步骤内 commit；禁止 `executescript`；`PRAGMA foreign_keys` 保持 ON；只进不退 |
| `database.py:524-556` `_run_migration_step` | `BEGIN IMMEDIATE` → `apply()` → 步骤若已不在事务里则失败 → `PRAGMA foreign_key_check` → 写 ledger → commit；违规整体回滚且不记账 |
| `database.py:487-522` | 先校验 ledger（checksum / 未知版本）**再**跑缺失步骤；不一致直接 `LedgerDrift` 拒绝启动 |
| 先例 | `m0008:193-196` 用 `ALTER TABLE ... ADD COLUMN ... REFERENCES`（可空、默认 NULL）；`m0009:84-93` 用 `ALTER ... ADD COLUMN ... CHECK` |

## 3. 三条替代方案全部被证伪

实测环境：Python 3.12.14（`backend/.python-version`）、SQLite 3.53.1，全部在 `tempfile` 隔离库中。

### 3.1 时间戳推断：同一秒并列时静默给出错误版本

场景「完成后追加新版本」，真值是 v1：

```
created  -> version_no=1 | status=active
completed -> applied      | lifecycleStatus=completed
post-completion update_goal -> version_no=2 | lifecycleStatus=completed

naive query A（读时的"最新版本"，即 detail 投影会返回的）-> version_no=2
naive query B（created_at <= occurred_at 取最新）        -> version_no=2
truth（完成时的当前版本）                                 -> version_no=1
```

两条"最自然"的查询都返回 2，真相是 1。`rowid` 也不是跨表时钟：`intent rowid=2` 与 `event rowid=2` 相等，
但 `completed` 事件发生在 v2 插入**之前**。

同一秒内「完成 → 改条件」（`gap=0s`）时，`occurred_at` 与两版的 `created_at` 全部相同，任何启发式都必须
在并列中挑一个；跨秒（`gap=1.2s`）时才碰巧正确。**正确性取决于用户手速**，不可接受。

### 3.2 `note` 里写版本 id：五条约束全部失效

`note` 的 CHECK 只要求非空：任意字符串（含不存在的版本 id、JSON、人类备注）都被接受；
`goal_lifecycle_events_no_update` 使写错后无法更正；它与人类备注同域，无法区分机器引用；
历史存量无法区分"有引用"与"只是备注"。

### 3.3 给 `goal_lifecycle_events` 加列：两个缺陷且不能回补

- **无法表达"completed 必须有版本"**：已有 `completed` 行时，跨列 CHECK 的
  `ALTER TABLE ... ADD COLUMN ... CHECK(...)` 直接被拒（`CHECK constraint failed`）；
  可空 + 形状 CHECK 可以加，但历史 `completed` 行仍为 NULL，约束因此并不完整。
- **单列 FK 允许跨目标引用**：把目标 A 的完成确认指向目标 B 的版本 → `ACCEPTED`，
  `PRAGMA foreign_key_check` 为空（FK 看不到 `goal_id`）。
- 事件表是 append-only 的"story"，加列改的是已完成事实的形状；且确认是**用户断言**，
  不是生命周期事件，混进事件流会让"状态机唯一入口"承担第二种含义。

（对照：重建 `goal_lifecycle_events` 加复合 FK + CHECK 能把约束做最强，但需要 DROP/RENAME 一张
append-only 历史表，风险最高，而既有 `completed` 行仍须 NULL —— 最强约束并不完全成立，故未采用。）

## 4. 结论

**`PROOF_INSUFFICIENT`**：现有结构不能可靠回答"完成时的条件是哪个版本"。没有发现"不改 schema 也能可靠"
的方案（§3 的三种均为否证或有更高代价）。由此确认 `m0013` 的"最小必要增量"前提成立，且**不必**改状态枚举、
`ALLOWED_LIFECYCLE_TRANSITIONS` 或 `event_kind` 枚举即可满足"派生读标记"方向。

## 5. 采用的最小 schema 及其理由

新表 `goal_completion_confirmations`（迁移 `0013_goal_completion_confirmations`，表结构登记见
[`DESKTOP_V1_CONTRACTS.md` §10](DESKTOP_V1_CONTRACTS.md)）。选择理由逐条对应 §1：

| 标准 | 该表如何满足 |
| --- | --- |
| 1 可查询 | 一次 `WHERE goal_id = ? ORDER BY confirmation_no DESC LIMIT 1` 即得"最新确认"，不涉及时间戳 |
| 2 完整性约束 | 复合 FK `(intent_version_id, goal_id) → goal_intent_versions(id, goal_id)` 复用 `m0005:89` 已声明的 `UNIQUE(id, goal_id)`：不存在的版本与跨目标引用都被 SQLite 拒绝 |
| 3 抗漂移 | 确认行指向写入当时的版本 id；之后 `update_goal` 追加版本不会改写它，只是让派生态变成 `reconfirm_required` |
| 4 非自由文本 | 版本是外键列，不是 `note`；`UNIQUE(goal_id, intent_version_id)` 让"重复确认同一版"变冲突 |
| 5 只读路径不写库 | 迁移零回填；`unknown` 是读取时计算出来的，不落库 |

两条关键取舍：

- **顺序由数字决定**：`confirmation_no` 每目标递增（`insert_guard` 强制必须是下一个号），
  `MAX(confirmation_no)` 决定最新；`confirmed_at` 只记录挂钟时间，**不参与任何比较或排序**。
  这直接消掉 §3.1 的整类歧义。
- **历史不回填**：历史完成从未发生"用户看着某版条件按下完成"这个动作，回填写入的是一条伪造的用户断言，
  而 append-only 触发器让写错的断言无法更正；且 §3.1 已证明当时版本不可确定。因此升级后新表对历史目标
  保持空表，读取为 `unknown`。

## 6. 本文未覆盖（NOT RUN）

- 三项产品决策已于 2026-11-08 定下（见 [`DECISIONS.md`](../DECISIONS.md) 同日条目）：
  历史 `completed` 目标**不回填、不推断**（`unknown` 只允许用户显式首次确认，`confirmed_at` 记为当时而非旧完成时间）；
  `reconfirm_required` **不阻断** `completed → archived`；重新确认采用新增 additive 端点
  `POST /api/goals/{goal_id}/completion-confirmation`，不复用 `change_lifecycle`。
  本文写作时这三项标为 `PENDING_APPROVAL`，现已消解，正文其余结论不受影响。
- 未在生产库上统计历史 `completed` 目标的分布；未验证多进程并发首启时 0013 写入的竞争。
- 数字来自 2026-11-07 的隔离临时库实测（Python 3.12.14 / SQLite 3.53.1）。原始命令输出曾按项目规则留在
git-ignored 的 `.logs/` 作交付附件，但本文的结论**不依赖**它：上文已逐条内联复述所需数字，
任何读者按 §3 的场景即可在临时库中重建。
