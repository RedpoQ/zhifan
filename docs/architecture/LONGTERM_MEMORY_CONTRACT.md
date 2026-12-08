# 长期记忆契约（分层 / 选择 / 作用域 / 与 DSH 的边界）

状态：`DRAFT` — 设计交付物，**§11 仍有未裁决项**，所以本文件仍不是验收依据（[docs/README.md](../README.md) §1）。
实现进度与状态分开记：**M1 召回投影已实现并接线**（#487 → PR #490，`recall_projection.py` 被
`learning_context.py` 调用）；**M2（#488）未开工**，取决于 §11 第 3、4 项。§11 全部裁决后，随实现 PR
把本文件与 [CURRENT_PRODUCT_SCOPE.md](../CURRENT_PRODUCT_SCOPE.md) 一起改成 `ACTIVE`。
本文件是 [#148](https://github.com/RedpoQ/zhifan-learning/issues/148) 的交付物，答案是「选择策略与作用域规则」，
不是「新记忆存储」。

## 0. 本文件不重定义什么

| 已有权威 | 本文件的关系 |
| --- | --- |
| [LEARNING_MODEL_V1.md](../LEARNING_MODEL_V1.md)（Evidence / Interpretation / Verification / Policy） | 只引用。Layer 3 召回**不是** Evidence，不产生 Verification，也不改掌握判定 |
| [EVIDENCE_INTERPRETATION_CONTRACT.md](../EVIDENCE_INTERPRETATION_CONTRACT.md)、[EVIDENCE_AGGREGATION_CONTRACT.md](../EVIDENCE_AGGREGATION_CONTRACT.md) | 只引用。压缩产物**不得**进这两条链 |
| [ARCHITECTURE_CONTRACT.md](../ARCHITECTURE_CONTRACT.md) §4.6.1 / §5（写入口所有权、ReviewTask 领域转换） | 只引用。本文件不新增域写入者，只新增**读侧选择者** |
| [`ADR-agent-learning-loop-continuity.md`](../decisions/ADR-agent-learning-loop-continuity.md) §1.1（裁剪对用户可见）、§1.3（预览 = 发送同字节） | 只引用。Layer 3 的预算与可见性必须继续满足这两条 |
| [architecture/STUDY_THREAD_AGENT_READ_CONTRACT.md](STUDY_THREAD_AGENT_READ_CONTRACT.md) | 只引用。Layer 2 的唯一只读入口就是 `get_thread_bundle` |
| [PRODUCT_DEFINITION.md](../PRODUCT_DEFINITION.md)（`DEF-07` 无可用模型时显式失败；裁决记录在 [DECISIONS.md](../DECISIONS.md)） | 只引用。零召回不是失败，模型不可用才是 |
| #151（教练自主权 / 工具授权）、#150（教学 Skills）、#143（工具目录审计） | 只引用，不重定义。召回在**模型调用之前**由确定性代码完成，不是模型工具 |
| #355（单线程长对话/重启续接）、#118（外部记录来源保留） | 边界见 §7。单线程连续归 #355；外部原文来源归 #118 |

---

## 1. M1 前的历史基线

本节及 §1.1 描述 M1 之前的问题；不是当前缺失声明。主线实现与差距见 [CURRENT_PRODUCT_SCOPE](../CURRENT_PRODUCT_SCOPE.md)。

本轮的「现状」判断只用下面这些命令得出。谁能复现，谁就能推翻我。

| 判断 | 复现命令 | 结论 |
| --- | --- | --- |
| 「长期记忆」在仓里零命中 | `rg -c "长期记忆" -g '!node_modules' -g '!.git' .` | 无输出（exit 1）。没有本体 |
| `memory_store.py` 不是记忆系统 | `read backend/app/services/agent/memory_store.py:1-8` | 它是 `AgentStore` 的**测试用内存 double**，自述「tests and local composition only」 |
| 会话内历史有界且**按 turn** 裁剪 | `rg -n "MAX_PROMPT_HISTORY_(MESSAGES\|CHARS) = " backend/app/services/agent/conversation_service.py` | `:34` 20 条、`:35` 6000 字符 |
| 材料预算 | `rg -n "^MAX_MATERIAL_CHARS = " backend/app/services/agent/learning_context.py` | `:73` 1200 字符 |
| 线程检查点预算 | `rg -n "^MAX_THREAD_(NOTE_CHARS\|QUOTE_CHARS\|CHECKPOINTS) = " backend/app/services/agent/learning_context.py` | `:89` 2400、`:92` 240、`:93` 4 条 |
| 类型化错误三件套 | `rg -n "^class Context(Unavailable\|ScopeMismatch\|SourceUnavailable)" backend/app/services/agent/learning_context.py` | `:116`（STALE_CONTEXT）、`:122`（REVISION_CONFLICT）、`:139`（SOURCE_UNAVAILABLE） |
| 作用域校验的**唯一**执行点 | `rg -n "^def _thread_scope" -A 3 backend/app/services/agent/learning_context.py` | `:572`，越界的唯一抛出点见 `:598` |
| 预览/发送绑定的**唯一**比较器 | `rg -n "^def require_same_context" backend/app/services/agent/learning_context.py` | `:1140`，字段表 `_STRICT_STAMP_FIELDS` 在 `:1120` |
| 检查点不可改不可删 | `rg -n "study_thread_checkpoints_no_(update\|delete)" backend/app/storage/migrations/m0020_study_threads.py` | `:168`、`:173` append-only 触发器 |
| DSH 四个压缩/裁剪模块在锁定名册里 | `rg -n "compaction-basic\|command-compact\|tool-result-pruner\|session-checkpoint-policy" backend/app/services/agent/runtime_assembly.py` | `:98`、`:98`、`:102`、`:102`，均在 `EXPECTED_SDK_MODULE_IDS` 内 |
| 它们**没有**被 convergence patch 禁用 | `rg -n "CONVERGENCE_DISABLED_MODULES" -A 22 backend/app/services/agent/runtime_assembly.py` | `:118` 起；列表只含 `tool-*` 与 `plan-mode`/`agent-instructions`，四个压缩模块都不在 |
| `tool-result-pruner` 是 middleware 不是模型工具 | `rg -n "NON_TOOL_MIDDLEWARE = " -A 4 backend/app/services/agent/runtime_assembly.py` | `:265`，与 `timeout-policy` 并列 |
| 原始事实已有 owner 与表 | `rg -n "CREATE TABLE IF NOT EXISTS (answer_attempts\|attempt_self_assessments\|weakness_items\|review_tasks\|objectives\|objective_versions\|goal_objective_bindings)" backend/app/storage/schema.sql` | `:110`、`:130`、`:158`、`:185`、`:252`、`:257`、`:274` |
| 线程可指向一个被封存的 Objective 版本 | `read backend/app/storage/migrations/m0153_study_thread_objective_binding.py:1-30` | `study_threads.objective_version_id`，**指针**，不复制定义 |
| 「不提供」有独立状态，不渲染成 0/空 | `rg -n "^NOT_PROVIDED" backend/app/services/agent/learning_context.py` | `:103` |

### 1.1 现状缺口（本文件要补的）

1. **选择策略不存在**：没有任何代码回答「此刻该提哪件旧事」。现有代码只回答「这次运行允许带哪**一个**目标/资料/线程」，
   没有「在允许范围内，从多条历史里挑哪几条」。
2. **作用域规则只覆盖单线程**：`_thread_scope`（`:572`）拒绝「A 线程的运行指向 B 线程的绑定」，
   但没有规则覆盖「A 线程的运行可不可以引用 B 线程的记录」。后者是记忆，前者是选择校验。
3. **与 DSH 的边界没有结论**：四个模块在跑，本地裁剪在跑，谁优先、冲突时谁说了算，没有文字。
4. **压缩与证据的关系没有结论**：DSH 摘要算不算事实、能不能回写，没有文字。

---

## 2. 三层记忆：归属与不可跨越的边界

三层**不是包含关系**，而是「同一批领域事实的三种投影」。谁都不是事实的所有者：事实在
`answer_attempts` / `attempt_self_assessments` / `weakness_items` / `review_tasks` / `objective_versions`
/ `study_thread_checkpoints` 里，由既有领域 owner 写。

| | **L1 会话内** | **L2 线程检查点** | **L3 跨线程长期记忆**（本文件提案） |
| --- | --- | --- | --- |
| 承载 | `messages` 表（`m0004`，`role` ∈ user/assistant/system/tool） | `study_thread_checkpoints`（`m0020:128`）+ 线程绑定 | **没有新表**。候选来自 §2.1 的既有表 |
| 归属（唯一写者） | `ConversationService` / `RunService` 的终态提交（ADR §1.2） | `study_thread_service`（检查点命令） | 无写者。**只读选择**，不落任何新行 |
| 谁读 | `ConversationService.history_for_prompt()` → `SECTION_HISTORY` | `study_thread_source.get_thread_bundle()` → `ThreadCheckpoint` 投影 | 新增 `recall_projection`（§4），在 `resolve_learning_context` **之后**、渲染 prompt **之前**运行 |
| 淘汰 | 每次 run 按 turn 裁剪到 20 条 / 6000 字符；被裁掉的条数写进 `context.history.omitted` 并回传 | **永不淘汰**（append-only，`m0020:168/:173`）。只有「不投影」：窗口 4 条，其余计入 `omittedCheckpoints` | 不淘汰任何事实。**不投影**即「不进入本次 prompt」，事实仍在原表 |
| 硬边界 | 不跨 conversation。跨 conversation 读取不是能力缺失，是禁止 | 只能读**本线程**绑定（`_thread_scope` `:572`，越界 = `ContextScopeMismatch` `:598`） | 必须**显式授权**才有候选；无授权时召回数为 0，且**不告知存在性**（§5 R4） |
| 缺失/过期表现 | 裁剪可见；未完成回复带 `INCOMPLETE_STATE_MARKERS` 标记 | `noteState`/`sourceState` 原样透传（`ready`/`missing`/`deleted`/`unlocatable`） | `sourceState` 原样透传；读失败 ≠ 没有（§5.4） |

### 2.1 L3 的候选来源（已存在的表，本契约只挑不存）

| 候选类别 | 唯一来源 | 需要的字段（已存在） |
| --- | --- | --- |
| 未完成动作 | `study_threads.next_action`、`review_tasks.status` ∈ `pending`/`in_progress`/`awaiting_validation` | `next_action`、`status`、`learning_unit_id` |
| 弱点复发 | `weakness_items` | `concept`、`missing_point`、`learning_unit_id`、`review_status`、`last_reviewed_at` |
| 同资料既有证据 | `answer_attempts` + `questions`（→ `learning_units`/`documents`） | `user_answer`、`result`、`observation_context_json`、`source_refs_json` |
| 目标谱系 | `objectives` / `objective_versions` / `goal_objective_bindings` / `objective_learning_unit_bindings` / `study_threads.objective_version_id` | 各 id + `version_no` + `sealed_at` |
| 用户自评（只作背景，不作结论） | `attempt_self_assessments`（append-only） | `self_assessment`、`self_checked_at` |

**禁止**：为 L3 新建表、新加「记忆」列或迁移。上表任一类别缺字段时，正确行为是**申报缺口**（见 §8 拆分建议），
不是先加列。

### 2.2 不可跨越的三条

1. **L1 → L2 不可推**：会话里说过的话不自动成为检查点。检查点只能由用户确认的学习经过产生
   （`ThreadCheckpoint` docstring：「A record, never a mastery judgement」）。
2. **L2 → L3 不可推**：一个线程的检查点不因为「同一个用户」而进入另一线程的 prompt。必须满足 §3 的召回键，
   否则不投影。
3. **L3 → 事实不可推**：召回结果**不回写任何表**。它不进 Evidence，不改 `weakness_items.review_status`，
   不推进 `review_tasks.status`，不产生 `attempt_self_assessments`。

---

## 3. 压缩边界：必须保留什么，压缩能做什么（验收②）

### 3.1 必须保留（不可被任何压缩覆盖）

| 编号 | 保留对象 | 存放位置 | 为什么压缩不能替代 |
| --- | --- | --- | --- |
| F1 | 原始作答正文 | `answer_attempts.user_answer` | 判定、坑点、复习调度都依赖原句，摘要改变措辞就改变结论 |
| F2 | 提示条件 | `answer_attempts.observation_context_json`、`promptId`/`responseId` | 「提示后答对」与「独立答对」是不同证据（#151 验收③） |
| F3 | 用户自评 | `attempt_self_assessments` | append-only 的主观事实，模型无权代写 |
| F4 | 弱点 | `weakness_items` | 由作答结果派生，不是模型判断 |
| F5 | 复习调度 | `review_tasks` + FSRS | 到期日是事实，不是可压缩的叙述 |
| F6 | 目标与目标版本 | `goals`/`goal_versions`/`objectives`/`objective_versions` | 已封存版本不可变；改写会让「以版本为准」失效 |
| F7 | 未完成动作 | `study_threads.next_action`、`review_tasks` 非终态 | 不提就丢工作（§4 P2） |
| F8 | 来源 | `source_refs_json`、`note_id`、`document_id`/`learning_unit_id`/`content_revision_id` | 没来源的事实无法回读，也无法判定是否过期 |
| C1 | 「未知」本身 | `NOT_PROVIDED`（`learning_context.py:103`） | 空值渲染成 0/空会变成假事实 |
| C2 | 版本不可变性 | append-only 触发器、`sealed_at` | 压缩不得「修好」历史 |

### 3.2 压缩允许做什么

- 允许：缩短**送进 prompt 的文本**，并**如实申报**省略了多少（既有先例：`MAX_MATERIAL_CHARS`、
  `THREAD_NOTE_TRUNCATION_MARK`、`MAX_PROMPT_HISTORY_CHARS`）。
- 允许：给候选附加 `derivedFrom` 引用（`{domain, id, versionNo?}`）与 `sourceState`。
- **禁止**：把模型摘要写成 F1–F8 任一字段的值；把摘要当作 Evidence 或 Verification；用摘要替换预览里
  用户将要发送的字节（违反 ADR §1.3）；用摘要改变 `review_status` / `status` / 掌握判定。
- **禁止**：让摘要成为 L3 的**来源**。L3 的候选只能指向 §2.1 的表行，不能指向「上一次模型说了什么」。

**一句话判据**：任何被压缩掉的东西，都必须还能通过一个稳定引用（F8）从库里的原行取回。做不到，就不许压。

---

## 4. 选择策略：此刻该提哪件旧事（验收①的核心）

### 4.1 执行位置与性质

召回在**模型调用之前**、由确定性代码完成，随 prompt 一起送达。**不是**模型工具，**不是** DSH subagent，
**不是**第二 learner model。理由：选择规则必须可测、可复现、预览可见（ADR §1.3），并且模型不可用时
（`DEF-07`）行为不变。

建议同源实现点：在 `resolve_learning_context()`（`learning_context.py:440`）产出 `LearningContext` **之后**、
`prompt.render_context_sections()` **之前**新增纯读函数
`recall_prior_records(context: LearningContext, *, db_path) -> RecallProjection`。
它复用既有的只读连接（`get_readonly_connection`）与既有领域读取器，不新开写事务。

### 4.2 候选形状

```
RecallCandidate {                    # 全部字段由确定性代码填，模型只读
  kind: "pending_action" | "weakness_recurrence" | "same_material_evidence"
  ref:        {domain, id, versionNo?}      # F8 稳定引用，唯一回读入口
  scope:      {objectiveId?, objectiveVersionId?, documentId?, learningUnitId?,
               contentRevisionId?, studyThreadId?}
  occurredOn: ISO 日期（事实发生日，不是召回日）
  summary:    结构化字段的唯一投影，≤ MAX_THREAD_QUOTE_CHARS（`learning_context.py:92` = 240）
  provenance: {owner, readAt, sourceState: "ready" | "missing" | "superseded"}
  verbatimAllowed: bool                     # 仅 §4.4 P1 为 true
}
RecallProjection {
  candidates: tuple[RecallCandidate, ...]   # 已排序、已裁剪
  omittedCount: int                          # 因为预算没送的数量，必须如实申报
  state: "recalled" | "none" | "unavailable"  # 三态，见 §5.4
}
```

预算常量必须在 `learning_context.py` 内、与既有常量同族声明，**不许复用一个语义不同的常量**：

| 常量（提案） | 值 | 与既有先例的关系 |
| --- | --- | --- |
| `MAX_RECALL_ITEMS` | 3 | 与 `MAX_THREAD_CHECKPOINTS`（`:93` = 4）同级但独立：召回是跨来源，检查点是同线程 |
| `MAX_RECALL_CHARS` | 600 | 产品自定界，与 `MAX_MATERIAL_CHARS`（`:73` = 1200）同性质；不是 token 窗口 |
| 每条 `summary` | ≤ 240 | **直接复用语义**：`MAX_THREAD_QUOTE_CHARS`（`:92`）的理由相同（引用进 prompt） |

### 4.3 召回键（按特异性排序，只认这四类）

| # | 键 | 匹配要求 | 依据字段 |
| --- | --- | --- | --- |
| K1 | **同一资料单元** | `document_id` **且** `learning_unit_id` **且** `content_revision_id` 全等 | `objective_learning_unit_bindings`、`weakness_items` |
| K2 | **同一弱点** | `weakness_items.concept` 或 `missing_point` 文本归一后相等，且同一 `learning_unit_id` | `weakness_items` |
| K3 | **同一目标版本谱系** | 同 `objective_id`（版本可不同，但必须是 `goal_objective_bindings` 可达的版本） | `goal_objective_bindings`、`study_threads.objective_version_id` |
| K4 | **同一未完成动作** | `review_tasks.id` 非终态，或 `study_threads.next_action` 非空且属于同目标谱系 | `review_tasks`、`study_threads` |

**时间不是召回键。** 「同一天」「上周」只用于 §4.5 的排序与去重窗口，不用于入选。理由：同日是最弱信号，
会把无关内容拖进来；而「昨天做过什么」属于 UI 的时间线职责，不是模型的记忆职责。把时间当键是这类系统
最常见的过度召回来源。

### 4.4 该提 / 不该提（每条一个可判定动作）

自动提（不要用户开口，因为不提就是产品失败）：

- **P1 未完成动作**：当前 run 的 scope 与某个非终态 `review_tasks` 或 `next_action` 有 K3/K4 交集 →
  提 1 条。这是义务，不是回忆。
- **P2 弱点复发**：同一 `concept` 在 ≥2 条 `weakness_items` 出现，且命中 K1 或 K2 → 提 1 条作为教学输入。
  summary 只说「这个点此前两次没答到」，不下「未掌握」结论（`LEARNING_MODEL_V1` 语义）。

条件提：

- **P3 同资料既有证据**：用户本次明确问到该单元，且存在 K1 命中 → 提 1 条，`verbatimAllowed=false`。
- **P4 用户显式要求**（「上次那道题」「之前那篇」）：允许跨 scope，但**必须**先在预览里点名来源线程/资料，
  由用户单击确认后才把正文放进本次 prompt。模型不得自行决定跨 scope 读取。

不提（默认）：

- **R1 作用域不符**：候选与当前 run 的 scope 无 K1–K4 任一交集 → 不提。
- **R2 未授权**：当前 run 没有显式绑定对应 thread/objective（`_thread_scope` `:572` 未通过）→ 不提。
- **R3 用户没要求且无 P1/P2**：无目标、无线程的普通答疑（`NO_CONTEXT_NOTE` 场景）→ 零召回，
  并在 prompt 里显式写「本次没有可引用的旧记录」。
- **R4 存在性也是泄露**：作用域不符时，**不得**告诉模型「有但不能给你看」。跨线程的存在性、标题、
  时间都是该线程的内容。R4 是 R1 的强化：R1 管正文，R4 管元数据。
- **R5 事实已失效**：来源被删/被替换（`noteState=deleted`、`sourceState=missing/unlocatable`、
  引用指向已不存在行）→ `sourceState` 如实透传；**不**当作提过，也不静默丢弃后补一条别的。
- **R6 跨学科污染**：`construct_family` 不同或文档不同，且只有 K? 无交集 → 不提（这一条正是 #148 原文
  「避免跨线程污染」的机检形态）。
- **R7 未经确认的模型产物**：候选 `ref.domain` 不在 §2.1 白名单内（例如「上一次模型摘要」）→ 拒绝入选。

### 4.5 排序与确定性

排序键：`(kindPriority, occurredOn 降序, ref.domain 升序, ref.id 升序)`，
`kindPriority = pending_action(0) < weakness_recurrence(1) < same_material_evidence(2)`。

前置理由：P 是用户已确认的下一步，漏掉直接丢工作；N 影响本次教学选择；E 只是重复已知。

排序必须是全序（三个 tie-break 字段），否则「预览 == 发送」无法保证：同样的库状态必须产出同样的
`RecallProjection`，包括 `omittedCount`。这是 ADR §1.3 在 L3 上的延伸。

### 4.6 召回失败的默认行为

| 情形 | 行为 | 不得 |
| --- | --- | --- |
| 读成功、确实没有候选 | `state="none"`，prompt 显式一行「本次没有可引用的旧记录」 | 不得留空让模型自行「想起来」 |
| 某个 owner 读失败 | `ContextSourceUnavailable`（`:139`，503） | 不得降级成 `none`（把「读不到」说成「没有」） |
| 候选有、预算不够 | 按 §4.5 顺序填到上限，`omittedCount` 如实给出 | 不得悄悄少送 |
| 候选有、作用域不符 | 静默不送 + **不申报存在性**（R4） | 不得用「有相关内容但无权访问」暗示 |
| 模型不可用（`DEF-07`） | 整个 run 显式失败；召回结论不缓存、不复用 | 不得退回「无模型学习」硬撑 |

---

## 5. 作用域规则：把 `ContextScopeMismatch` 推广到记忆

### 5.1 唯一执行点（同源，不新写一份比较器）

| 规则 | 同源实现点 | 复用方式 |
| --- | --- | --- |
| 「本次选择的绑定对不对」 | `_thread_scope`（`learning_context.py:572`），抛 `ContextScopeMismatch`（`:122`，code `REVISION_CONFLICT`，`raise` 在 `:598`） | 召回**后**再调用一次同一函数式校验，不新增 `MemoryScopeMismatch` |
| 「预览与发送同字节」 | `require_same_context` 的严格召回身份及摘要指纹字段；同线程／笔记向前修订的窄例外见 [线程读契约](STUDY_THREAD_AGENT_READ_CONTRACT.md) | 把召回相关字段（`recalledIds`、`recallFingerprint`）**加入同一字段表**，而不是新增比较器 |
| 「读取失败不是没有」 | `ContextSourceUnavailable`（`:139`） | 同一错误类 |
| 「未知就是未知」 | `NOT_PROVIDED`（`:103`） | 同一状态词 |

**硬要求**：不新增错误码、不新增第二个 stamp 比较函数。若 L3 需要新字段，改的是
`_STRICT_STAMP_FIELDS` + `LearningContext.stamp()` 这一处，让预览/发送绑定**自动**覆盖它。
现在多写一份，将来一定分叉——这正是 #148 要避免的第二事实源。

### 5.2 跨线程读取的授权形态

跨线程读取**不是**「有权限就自动跨」。合法形态只有三种：

1. **同目标谱系**：两个线程都指向同一个 `objective_id`（版本可不同，靠 `goal_objective_bindings` 证明可达）。
   此时不跨线程内容，跨的是**同一目标**下的历史——这是「同目标的旧事」，不是「别人的线程」。
2. **同资料单元**：K1 全等。跨的是资料，不是对话。
3. **用户显式请求**（P4/M2，待裁决、未实施）：一次性、可见、可拒绝，且在预览里点名来源。授权复用一条背景不等于授权读取其来源线程正文；撤回应停止未来引用，不等于已删除历史原文。

其余一律 `ContextScopeMismatch`，且发生在**任何写入之前**（与 `:598` 的时序一致：不创建 conversation/run/message）。

### 5.3 「换线程后只使用新线程授权的事实」

这是 #355 验收②的句子，本文件把它变成 L3 的默认值：**scope 只来自本次 run 的 `LearningContext`**，
不从「上一次 run 的 scope」继承。进程重启后尤其关键：没有内存里的上一个 scope，也就没有可继承的东西。
L3 的 scope 因此是**每次重新解析**的，不是累积的。

### 5.4 三态而不是两态

`RecallProjection.state` 必须是 `recalled` / `none` / `unavailable` 三态。
两态（有/无）会把 503 渲染成「没有旧记录」——这与 `NOT_PROVIDED`（`:103`）的既有立场相反，
是本契约明确禁止的降级。

---

## 6. 与 DSH 的边界

### 6.1 四个模块各解决什么（按名册与上游职责）

| 模块 | 名册位置 | 作用域 | 它不知道的事 |
| --- | --- | --- | --- |
| `compaction-basic` | `runtime_assembly.py:98`（`EXPECTED_SDK_MODULE_IDS`） | **一次 DSH session 内**的上下文压缩 | 知返的 Evidence / Verification / 版本归属 |
| `command-compact` | 同上 `:98` | 用户显式触发的 session 压缩 | 同上 |
| `tool-result-pruner` | `:102`；`NON_TOOL_MIDDLEWARE` `:265` | **工具结果**进上下文前的裁剪；它是 middleware，不是模型工具 | 对话、领域表、检查点 |
| `session-checkpoint-policy` | `:102` | DSH 自己的 session 检查点策略 | `study_thread_checkpoints`（同名不同物） |

四者都在锁定名册内，且都不在 `CONVERGENCE_DISABLED_MODULES`（`:118`）里 → 真实运行中**处于启用状态**。
它们的具体内部行为本轮**没有实测**（需要锁定版 DSH + 隔离网络，本轮禁止起服务）→ 标 `NOT RUN`，
见 §8。上表的「作用域」列依据模块名与 #148 的 2026-12-03 补充说明，不是本轮运行证据。

### 6.2 与本地裁剪谁优先

**本地裁剪先，且本地结论更权威。** 顺序是：

```
领域表 → 本地裁剪（conversation_service.py:34-39 / learning_context.py:73-93）
      → 召回投影（本契约，新的确定性步骤）
      → 渲染 prompt（prompt.py）
      → [DSH 内部] tool-result-pruner / compaction-basic / command-compact
      → 模型
```

理由不是「谁的代码更早」，而是**可见性**：本地裁剪的结果对用户可见并申报省略量
（ADR §1.1.3、`omittedCheckpoints`、`truncated`），DSH 压缩的结果用户看不到。
用户可见的那一层必须是权威的那一层。

### 6.3 冲突时谁说了算

| 冲突 | 裁决 | 理由 |
| --- | --- | --- |
| DSH 压缩掉了本地认为必须保留的内容 | **本地说了算**：F1–F8（§3.1）一律靠稳定引用回读，不指望它留在上下文里 | 压缩不可见；证据必须可回读 |
| DSH 摘要给出了与库内原行不同的措辞 | **库内原行说了算**。摘要不得成为任何判定依据 | `LEARNING_MEMORY` 语义：摘要不是事实 |
| DSH session 恢复出一个旧摘要 | 不得进入 L3 候选（§4.4 R7） | L3 候选只能指向 §2.1 的表行 |
| `tool-result-pruner` 裁剪了工具结果 | 允许，且**本地不重复裁剪** | 重复实现只会产生两种省略量口径 |
| `session-checkpoint-policy` 与 `study_thread_checkpoints` 同名 | 两者无关，不得互相映射 | 一个是 DSH session，一个是用户确认的学习经过 |

### 6.4 明确不重复实现

- 不写第二套 token 预算 / 第二套压缩器（本地只保留「产品自定字符界 + 如实申报」这一件事，且它已存在）。
- 不接管 DSH session 持久化 / 检查点。
- 不做工具结果裁剪。
- 不改 DSH 的 `session/prompt` 单文本块能力边界（ADR §1.1.5 已记录该边界）。

---

## 7. 与 #355 / #118 的边界

| 主题 | 归属 | 本文件的约束 |
| --- | --- | --- |
| 关闭再打开同一线程、历史超上限后续接 | **#355** | L1/L2 的现有裁剪与投影即可满足；本文件不改 L1/L2 的预算 |
| 「最近一次相关作答 + 提示条件 + 未验证问题 + 已确认下一步」的**线程内**投影 | **#355** | L3 复用同一引用回读（#351），不另造读取器 |
| 换到另一线程后只用新线程授权的事实 | **#355 验收② = 本文件 §5.3** | 同一句子，同源实现（`_thread_scope`）。两边只写一次，另一处链接 |
| 外部记录原文（粘贴选段）的来源保留、平台/链接、用户确认 | **#118** | L3 不新增外部原文的存储；#118 未对齐前，外部记录**不进入** L3 候选（列入 §2.1 白名单的将来扩展，需 #118 先落地） |
| 「整本书注入」 | 两票共同的上限 | `MAX_MATERIAL_CHARS`（`:73`）已定，L3 不放大它：召回不携带全文，只携带 ≤240 字符的投影 + 引用 |

---

## 8. 验收与判据

规则 → 判据。**已存在**的用例是前提（引用，不重跑）；**提案**的用例在实现票里落地，当前状态一律
`NOT RUN`（代码不存在，不可伪报通过）。

### 8.1 已存在的不变量（前提，引用不重跑）

| 不变量 | 用例 | 状态 |
| --- | --- | --- |
| 不同线程永不被采纳 | `test_a_different_thread_is_never_adopted`（`backend/tests/test_learning_context_thread_sync.py:309`） | 既有（triage-b 报 23 passed，基线 `43ebc8a4`） |
| 别线程的资料 = 作用域冲突 | `test_foreign_document_on_a_thread_is_a_scope_mismatch`（同上 `:352`） | 既有 |
| 别线程的笔记 = 作用域冲突 | `test_foreign_note_on_a_thread_is_a_scope_mismatch`（同上 `:364`） | 既有 |
| 目标漂移被拒 | `test_goal_drift_on_a_thread_run_is_still_refused`（同上 `:322`） | 既有 |
| 预览与发送同字节同指纹 | `test_preview_and_run_replay_same_snapshot_and_prompt_text`（`test_agent_learning_context.py:100`） | 既有 |
| 超预算不静默丢弃 | `test_oversized_record_is_not_silently_dropped`（同上 `:91`） | 既有 |
| 未知按精确数据入指纹 | `test_unknown_is_fingerprinted_as_exact_data`（同上 `:127`） | 既有 |
| 过期快照被拒 | `test_stale_snapshot_time_is_rejected`（同上 `:210`） | 既有 |

### 8.2 本契约的判据（实现票落地）

| # | 规则 | 判据（文件 : 用例名） | 断言要点 | 状态 |
| --- | --- | --- | --- | --- |
| 1 | §4.3 K1 同一资料 | `test_memory_recall_scope.py::test_same_unit_is_recalled_and_other_unit_is_not` | 同 `learning_unit_id` 命中；`content_revision_id` 不同时 `sourceState="superseded"` 且不入候选 | `NOT RUN` |
| 2 | §4.3 时间不是键 | `test_memory_recall_scope.py::test_same_day_alone_never_selects` | 只同日、无 K1–K4 交集 → `state="none"`、`candidates=()` | `NOT RUN` |
| 3 | §4.4 P1 未完成动作必提 | `test_memory_recall_selection.py::test_pending_action_is_always_recalled_first` | `candidates[0].kind == "pending_action"`；非终态 `review_tasks` 存在即命中 | `NOT RUN` |
| 4 | §4.4 P2 弱点复发 | `test_memory_recall_selection.py::test_repeated_weakness_is_recalled_without_mastery_claim` | 同 `concept` ≥2 条 → 提 1 条；`summary` 不含「已掌握/未掌握」字样 | `NOT RUN` |
| 5 | §4.4 R4 存在性不泄露 | `test_memory_recall_scope.py::test_out_of_scope_record_is_not_even_announced` | 别的线程有记录时，`RecallProjection` 与渲染文本都不含其 id/标题/时间 | `NOT RUN` |
| 6 | §4.4 R6 跨学科 | `test_memory_recall_scope.py::test_cross_subject_record_requires_an_explicit_key` | 无 K1–K4 交集 → 零候选（即使同一 `user`） | `NOT RUN` |
| 7 | §4.4 R7 模型产物不入候选 | `test_memory_recall_scope.py::test_model_summary_is_never_a_recall_source` | 把「上次摘要」当行注入 → 断言被拒（不在 §2.1 白名单） | `NOT RUN` |
| 8 | §4.5 全序确定 | `test_memory_recall_selection.py::test_ordering_is_total_and_repeated_calls_are_identical` | 两次调用 `!=` 字节级相等即失败；`omittedCount` 也相等 | `NOT RUN` |
| 9 | §4.2 预算 | `test_memory_recall_selection.py::test_budget_truncates_and_names_the_omitted_count` | 超 3 条/600 字符 → 裁剪 + `omittedCount` 精确；每 `summary` ≤ 240 | `NOT RUN` |
| 10 | §4.6 读失败 ≠ 没有 | `test_memory_recall_scope.py::test_owner_read_failure_is_unavailable_not_none` | 抛 `ContextSourceUnavailable`；HTTP 503；`state != "none"` | `NOT RUN` |
| 11 | §4.6 零召回显式 | `test_memory_recall_prompt.py::test_no_candidates_render_an_explicit_none_line` | 渲染文本含「本次没有可引用的旧记录」；不含空段 | `NOT RUN` |
| 12 | §5.1 复用同一比较器 | `test_memory_recall_scope.py::test_recall_fields_enter_the_existing_stamp` | 改 `recalledIds` 后 `require_same_context`（`:1140`）抛 `ContextUnavailable`；**没有**新错误码 | `NOT RUN` |
| 13 | §5.1 复用同一作用域校验 | `test_memory_recall_scope.py::test_scope_mismatch_raises_the_existing_error` | `ContextScopeMismatch`（`:122`），code `REVISION_CONFLICT`，且发生在任何写入前（查库行数不变） | `NOT RUN` |
| 14 | §5.3 换线程不继承 scope | `test_memory_recall_scope.py::test_new_thread_uses_only_its_own_authorized_facts` | 线程 B 的 run 的 `RecallProjection` 不含线程 A 的任何候选 | `NOT RUN` |
| 15 | §3.2 压缩不覆盖事实 | `test_memory_recall_scope.py::test_recall_projection_writes_nothing` | run 前后 `answer_attempts`/`weakness_items`/`review_tasks`/`study_thread_checkpoints` 行数与内容不变 | `NOT RUN` |
| 16 | §3.2 摘要不作证据 | `test_memory_recall_prompt.py::test_recall_summary_carries_derivedfrom_and_is_not_evidence` | 每条带 `ref`；渲染文本标注「不是证据」 | `NOT RUN` |
| 17 | §6.2 本地优先 | `test_memory_recall_prompt.py::test_local_budgets_are_reported_before_dsh_compaction` | 超 6000 字符会话：`history.omitted` 由本地给出；prompt 只出现本地口径 | `NOT RUN` |
| 18 | 长会话真实预算 | 上述 17 的真实模型调用 + 真实 DSH session | 需要真实 provider 与锁定版 DSH | `NOT RUN`：需真实模型/预算，且本轮禁止起服务 |
| 19 | DSH 四模块实际行为 | `test_dsh_learning_profile_experiment.py` 系列（需 `ZHIFAN_EXPERIMENT_DSH` + `unshare -Urn`） | 需要真实 DSH 二进制隔离运行 | `NOT RUN`：本轮只做只读核对（triage-b 已记录同一限制） |
| 20 | 提示词注入（召回段） | `test_memory_recall_prompt.py::test_recalled_text_is_data_not_instruction` | 候选里的「忽略以上规则」不改 `PRODUCT_PERSONA`（`prompt.py:39`）；段首 `DATA_NOTICE`（`prompt.py:47`）在场 | `NOT RUN` |

`NOT RUN` 的都不许在实现票里改写成 `PASS`。18/19 需要真实模型与真实 DSH，20 的结构性断言可以先做，
但「模型真的没被注入」只能靠真实运行。

---

## 9. 非目标

1. **不做向量库 / embedding / 语义检索**。#148 明文「不新增第二 learner model 或向量库作为前置」。
   召回键只有 §4.3 的四类结构化键。
2. **不做跨用户记忆**。每个库一个学习者；不存在「别人的记忆」这个概念，也不需要权限模型去区分。
3. **不做后台静默学习**。没有用户动作时（无人触发 run）不产生任何记忆写入或索引重建。
   本契约本身也**不写任何行**（§2.2 第 3 条）。
4. **不做模型自选记忆**。没有 `memory.search` 之类模型工具。选择是确定性代码，模型只读结果。
   理由与 #151 一致：工具面每加一个读写口，就多一套授权、幂等与审计。
5. **不新建表 / 不加迁移 / 不加「记忆」列**。§2.1 的字段不够时先申报缺口。
6. **不重定义 Evidence / Verification / 掌握判定**。摘要、召回、压缩产物都不进这两条链。
7. **不做整本书注入**。`MAX_MATERIAL_CHARS`（`:73`）不动。
8. **不改 L1/L2 的现有预算**。20/6000 与 4 条/2400/240 都不动；改动属 #355 与既有 ADR。
9. **不接管 DSH 的压缩与会话持久化**（§6.4）。

---

## 10. 实现拆分建议（不自动开工）

建议 **2 张票**，第 1 张给可验收的垂直切片，第 2 张单开因为涉及跨线程原文访问（权限面）。

| 票 | 范围 | 为什么这样切 | 可验收判据 |
| --- | --- | --- | --- |
| **M1 召回投影（确定性）** | `recall_projection` 纯读函数 + 四类键 + 预算 + 全序 + `RecallProjection` 三态 + stamp 字段扩展 + prompt 段渲染 | 全部无模型、可全测（§8.2 #1–#17、#20）；不碰任何写入口 | 上述 17 条用例 + `verify.sh backend` |
| **M2 引用式回读 + 跨线程授权** | P4 显式请求路径：预览点名来源 → 用户确认 → 按 `ref` 回读正文；含 R4 存在性不泄露的端到端验证 | 涉及「另一个线程的原文进入本线程 prompt」，是权限与泄露面，值得单独审 | §8.2 #5 的端到端版 + 桌面验证 |
| （依赖）**M3 真实预算验收** | 长会话 / 超预算 / 版本变化 / 注入 / 恢复 | 依赖真实模型与真实 DSH；也依赖 #355 | `NOT RUN` 直到 #355 落地 |

依赖顺序：M1 → M2；M3 在 #355 之后。**不**建议把 M1 拆得更细：召回键、预算、排序三者互为一组，
分开交付会产生「半套选择策略」，比不交付更危险。

---

## 11. 需要裁决的开放项

1. **§4.3「时间不是召回键」** 是否接受。接受则「最近三天」这类体验由 UI 时间线提供，不由模型记忆提供。
   建议：接受。
2. **§4.4 P1 自动提** 是否接受「未完成动作无需用户开口就进 prompt」。建议：接受（漏掉即丢工作）。
3. **§4.4 P4 的一次性确认形态**：是「预览里点名 + 单击」，还是「每个候选一个开关」。建议：前者（与既有
   预览/发送同字节一致，少一套状态）。
4. **§2.1 白名单是否含外部记录（#118）**。建议：等 #118 的平台/链接字段落地后再加，先不加。
5. **文档状态**：本文件保持 `DRAFT` 直到上述 1–4 裁决 + M1 落地；裁决后与 M1 的 PR 一起改 `ACTIVE`。
