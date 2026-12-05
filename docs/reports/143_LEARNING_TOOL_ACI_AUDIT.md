# #143 学习工具目录与 ACI 防呆审计

| 项 | 值 |
| --- | --- |
| 性质 | **设计交付物（审计结论 + 计划）**，不改代码、不改 schema、不改测试、不接线 |
| 分支 | `docs/143-aci-audit` |
| base | `12b77622` |
| 审计对象 | `backend/app/services/agent/tools/**`、`backend/app/services/agent/policy_snapshot.py`、`backend/app/services/agent/mcp_stdio.py`、`backend/app/services/agent/action_dispatcher.py` |
| 不在本报告范围 | `#151`（工具授权契约）、`#150`（Skills 路由）已交付的契约；`docs/architecture/DESKTOP_V1_CONTRACTS.md` 的历史结论 |

本报告里的每个「已接线 / 未接线 / 模型可见」判断都附一条可复现命令（§1.1、§1.2、附录 A）。
判断不以文档转述为依据，只以 base `12b77622` 的代码与真实运行的测试输出为依据。

---

## 0. 结论摘要

1. **工具总数是 16，不是派工前提里的 14。** `build_default_catalog().all()` 实测 16 条：6 read + 10 write/propose。派工背景写的「14 个已声明工具」与代码不符，本报告按 16 订正。
2. **11 已接线 / 5 未接线**（`unwired` 命名与派工背景一致：`note.link`、`goal.create`、`plan.propose`、`plan.apply`、`review.record_attempt`）。
3. **16 个工具里，模型在真实运行时看得见的只有 5 个。** 唯一有 adapter 的运行时段是 `dsh`（`dsh_runtime.py:114`）与测试用的 `fake`；`native` 没有任何 adapter。在 DSH 路径上，5 个 read 工具被 `outside_read_scope` 永久挡掉，`activity.record_external` 被 `tool_not_selected` 挡掉。剩下 6 个未接线工具是 `dependency_not_ready`。这是本次审计最重要的结论：**接线了不等于可达**。
4. **最该修的三处误用点**（按模型踩坑概率排序）：
   - `note.create.goalIds`：schema 声明了它，非空一律拒收（§2.4 误用点 1）。
   - 领域错误在 MCP 路径被压平成 `reason=internal_error` + `failed internally (XxxError)`，违反契约 §7.1 规则 5「领域错误原样上报」，模型会把「参数打错了」读成「工具坏了」（§2.4 误用点 2）。
   - `input_schema` 从来没有任何一层校验，全部靠 handler 里手写的散装检查；`note.patch.patch` 与 `plan.propose.tasks` 是裸 `object` / `object[]`，模型看不到白名单只能靠撞报错（§2.4 误用点 3）。
5. **处置分布**：保留 9、改造 4、合并 2、新增 1、删除 0（§3）。`note.link` 建议**保持未接线**并改描述，不是「接上去」——理由在 §3.2。

---

## 1. 工具清单表

### 1.1 清单（逐工具一行）

「Runtime 暴露」= base `12b77622` 下唯一有 adapter 的运行时段（`dsh`）经 `create_tool_policy_snapshot` 得到的实际结论（命令见 §1.2）。
「真实调用证据」指**执行过 handler** 的测试；只有「不可用必须拒绝」断言的记为「仅拒绝断言（未证明能力）」。

| # | 工具名 | 定义位置 | 接线 | Runtime 暴露（dsh） | 授权（risk / requires_grant） | 真实调用证据 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `document.list` | `backend/app/services/agent/tools/reads.py:107` | wired | **不可见**：`outside_read_scope` | read / `False` | `test_agent_tool_catalog.py::test_document_list_tool_reads_real_rows` |
| 2 | `document.read_unit` | `tools/reads.py:115` | wired | **可见**（需 run 冻结 material，且参数必须精确等于 `{documentId, unitId}`） | read / `False` | `test_agent_tool_catalog.py::test_read_unit_tool_delegates_and_reports_a_missing_unit`；`test_agent_mcp_stdio.py::test_dsh_policy_exposes_only_the_authorized_unit` |
| 3 | `document.chunk_sources` | `tools/reads.py:131` | wired | **不可见**：`outside_read_scope` | read / `False` | **NOT RUN**（全仓无任何执行断言，见 §4.2） |
| 4 | `document.search` | `tools/reads.py:148` | wired | **不可见**：`outside_read_scope` | read / `False` | `test_agent_tool_catalog.py::test_document_search_tool_uses_the_local_index` |
| 5 | `review.queue` | `tools/reads.py:165` | wired | **不可见**：`outside_read_scope` | read / `False` | **NOT RUN** |
| 6 | `review.task` | `tools/reads.py:178` | wired | **不可见**：`outside_read_scope` | read / `False` | **NOT RUN** |
| 7 | `note.create` | `tools/notes.py:251` | wired | 可见（`native_proposal`，模型只能产出提案） | write / `True` | `test_agent_note_activity_tools.py::test_create_returns_the_stored_id_and_revision` 等；`test_agent_action_dispatcher.py` |
| 8 | `note.patch` | `tools/notes.py:272` | wired | 可见（`native_proposal`） | **propose** / `True` | `test_agent_note_activity_tools.py::test_patch_appends_a_revision_and_reports_the_new_number`、`::test_patch_propagates_the_domain_revision_conflict` |
| 9 | `note.link` | `tools/notes.py:295` | **unwired**（W4-04） | 不可见：`dependency_not_ready` | write / `True` | 仅拒绝断言：`test_agent_tool_catalog.py::test_calling_an_unavailable_write_tool_refuses_instead_of_faking_success`、`test_agent_note_activity_tools.py::test_note_link_stays_unavailable` |
| 10 | `goal.create` | `tools/goals.py:16` | **unwired**（W5-01） | 不可见：`dependency_not_ready` | write / `True` | 仅拒绝断言：`test_agent_tool_catalog.py::test_write_tools_are_declared_but_unavailable_with_their_dependency` |
| 11 | `plan.propose` | `tools/goals.py:34` | **unwired**（W5-03） | 不可见：`dependency_not_ready` | propose / `False` | **NOT RUN**：连「不可用」断言都没有（该测试的表里漏了这一条，见 §4.2） |
| 12 | `plan.apply` | `tools/goals.py:51` | **unwired**（W5-03） | 不可见：`dependency_not_ready` | write / `True` | 仅拒绝断言（同 #10） |
| 13 | `activity.record_external` | `tools/activity.py:69` | wired | **不可见**：`tool_not_selected`（写、需授权、且不是 DSH 写工具）。仅经 `/agent/actions/dispatch` 在用户确认后可达，模型侧不可达 | write / `True` | `test_agent_note_activity_tools.py::test_record_external_stores_the_words_and_the_parsed_duration`、`::test_record_external_replay_on_the_same_key_writes_nothing_new`、`::test_record_external_dedupe_key_is_the_command_key` |
| 14 | `artifact.create` | `tools/artifacts.py:321` | wired | 可见（grant-free 写工具，`is_dsh_write_tool` 认可） | write / **`False`** | `test_agent_artifact_tool.py` 共 12 个用例（`::test_create_returns_the_stored_id_and_revision`、`::test_artifact_ready_is_emitted_once_with_the_frozen_payload` 等） |
| 15 | `study_thread.suggest_practice` | `tools/review.py:86` | wired | **可见**（需 run 冻结 thread + revision；参数必须为空） | read / `False` | `test_study_thread_bound_challenge.py`（经 `dispatcher.execute_read` 真调，含 stale / no-question 分支） |
| 16 | `review.record_attempt` | `tools/review.py:101` | **unwired**（W6-02） | 不可见：`dependency_not_ready` | write / `True` | 仅拒绝断言（同 #10） |

合计：**16 声明 = 11 wired + 5 unwired**；模型在 DSH 路径上**可见 5 个**（#2、#7、#8、#14、#15）。

### 1.2 复现命令（表里每个判断都能自己跑出来）

```bash
# ① 声明总数 16、逐工具的接线状态 / risk / grant / 依赖
cd backend && .venv/bin/python -c "
from app.services.agent.tools import build_default_catalog as b
c = b()
print('total =', len(c.all()))
for s in c.all():
    print(f'{s.name:32s} wired={s.available!s:5s} risk={s.risk!s:8s} grant={s.requires_grant!s:5s} depends={s.depends_on}')
"

# ② 未接线工具只有一个来源：tools/spec.py:297 的 unwired()
rg -n 'unwired\(' backend/app/services/agent/tools/

# ③ 模块注册顺序 / 目录构成
rg -n 'DEFAULT_MODULES' backend/app/services/agent/tools/catalog.py        # catalog.py:25

# ④ Runtime 暴露：唯一有 adapter 的运行时段是 dsh / fake
rg -n 'kind = "' backend/app/services/agent/dsh_runtime.py backend/app/services/agent/fake_runtime.py
rg -n 'NATIVE_RUNTIME_KIND' backend/app/services/agent/*.py                # 只有 policy_snapshot 与 action_dispatcher 引用，无 adapter

# ⑤ Runtime 暴露结论（DSH + 已冻结 material/thread 的真实策略快照）
cd backend && .venv/bin/python -c "
from app.services.agent.tools import build_default_catalog as b
from app.services.agent.policy_snapshot import create_tool_policy_snapshot as mk
from app.services.agent.learning_context import MaterialContext
m = MaterialContext(document_id='d', learning_unit_id='u', content_revision_id='c',
    document_title='D', unit_title='U', excerpt='x', char_count=1, truncated=False,
    unit_status='ready', fingerprint='fp', limitations=())
c = b()
p = mk(c, selected_tools=c.names(), source='audit', runtime_kind='dsh',
       authorized_material=m, authorized_thread_id='t', authorized_thread_revision=1)
for d in p.decisions:
    print(f'{d.tool_name:32s} allowed={d.allowed!s:5s} {d.reason.value}')
"

# ⑥ 三个工具零调用证据（结果只剩可用性白名单，没有任何 handler 执行断言）
rg -n 'document\.chunk_sources|review\.queue|review\.task' backend/ -g '!__pycache__'

# ⑦ plan.propose 零测试引用
rg -n 'plan\.propose' backend/
```

---

## 2. 逐工具 ACI 评估

评估维度：Schema 是否防呆、返回状态集合、错误语义（可恢复 / 不可恢复）、版本字段、幂等键、权限边界。
`input_schema` **只在两处被读**：`ToolSpec.public_view()`（`GET /agent/tools`）与 `mcp_stdio._tool_list()`（MCP `tools/list`）。两者都只是把 schema 交给模型**看**；执行路径 `ActionDispatcher.execute_read()`（`action_dispatcher.py:603`）与写路径都不拿 schema 做校验。这一条决定了下面所有「schema 收紧」建议的性质：**改 schema 是改提示，不是加门禁**；要加门禁需要单独的前置校验，本票不做。

### 2.1 汇总表

| 工具 | Schema 防呆 | 返回状态集合 | 错误语义（可恢复?） | 版本字段 | 幂等键 | 权限边界 |
| --- | --- | --- | --- | --- | --- | --- |
| `document.list` | 空 object + `additionalProperties:false`（无参，干净） | 单一成功形态 `{documents,total}` | 只有内部异常，无拒绝分支 | 无 | 不需要 | read，无需授权；但 `outside_read_scope` |
| `document.read_unit` | 双必填 string，`additionalProperties:false` | 单一 `{unit}` | **缺 unit → `LookupError` 逃逸 → MCP `internal_error`（不可恢复表象，实际可恢复）** | unit 内含 revision，工具层不复述 | 不需要 | 参数必须**精确等于**冻结 material 的 `{documentId, unitId}`，多一个键即 `outside_read_scope`（`policy_snapshot.py:163`） |
| `document.chunk_sources` | 三必填 string，无长度/格式约束 | 单一 `{sources}` | 同上，无自证拒绝分支 | 需要 `contentRevisionId`（模型必须自带版本，无解析入口） | 不需要 | read / 无授权；`outside_read_scope` |
| `document.search` | `query` 有 `minLength:1`，`topK` 有 `minimum/maximum` | 单一 `{results,total}` | 无拒绝分支；**`topK>20` 被下游静默夹到 20（`local_retrieval.py:46`），返回的 `total` 不说明被截断** | 无 | 不需要 | read / 无授权；`outside_read_scope` |
| `review.queue` | 单必填 string | 单一 `{tasks,total}` | 无拒绝分支 | 任务内含 revision | 不需要 | read / 无授权；`outside_read_scope` |
| `review.task` | 单必填 string | 单一 `{task}`，缺任务抛 `ToolResourceNotFound`（**唯一做对的**） | 可恢复，码正确 | 任务内含 revision | 不需要 | read / 无授权；`outside_read_scope` |
| `note.create` | `title.maxLength:200`、`body` 无长度上限、**`goalIds` 声明了却拒收非空** | 成功 `{note,status}` + `resource_ids` + `revisions` | 参数形状错 → `ToolNotAllowed(MODEL_CAPABILITY_UNSUPPORTED, reason=invalid_arguments)`；**超长标题 → `NoteError` 逃逸 → MCP `internal_error`** | 返回真实 `revision=1` | `dispatch_key()` 强制，无键即拒 | write + `requires_grant`；`native_proposal`（模型只出提案）；`joins_dispatch_transaction` |
| `note.patch` | `noteId` + `expectedRevision≥1` + `patch` 是**裸 `{"type":"object"}`**，白名单只在 handler 里 | `{note,status}` + 新 revision | 未知键 → 具名拒绝（好）；revision 冲突 → 领域码原样传播（好，契约 §7.3） | 双重：`expectedRevision` 入参 + 返回新 `revision` | `dispatch_key()` 强制 | propose + grant；`native_proposal`；且必须与 run 冻结的 `(noteId, revision)` 绑定（`notes.py:144`） |
| `note.link` | 双必填 string | **只有拒绝形态** | `dependency_not_ready`（不可恢复，正确） | 无 | 未定义 | write + grant，但不可用 |
| `goal.create` | `intent` 必填；**`targetDate` 是裸 string，无 `format: date`** | 只有拒绝形态 | `dependency_not_ready` | 无 | 未定义 | write + grant，不可用 |
| `plan.propose` | `tasks` 是**裸 `object[]`**，无字段约束 | 只有拒绝形态 | `dependency_not_ready` | 无 | 不需要（不写库） | propose / 无 grant，但不可用 |
| `plan.apply` | 三必填，`expectedRevision≥1` | 只有拒绝形态 | `dependency_not_ready` | `expectedRevision` | 未定义 | write + grant，不可用 |
| `activity.record_external` | `verbatim` 必填；**`occurredAt` 是无 `format` 的 string**；`durationMinutes` 只有下限 | `{status,activity,record}` + 两个 resource_ids，`revisions={}`（诚实：活动无版本号） | 形状错 → `invalid_arguments`；**`2026-13-45` 这类「形状对、语义错」的日期穿到领域才被拒 → `ActivityError` 逃逸 → MCP `internal_error`** | 无（明示不伪造） | `dispatch_key()` 强制 | write + grant；DSH 下 `tool_not_selected` |
| `artifact.create` | `kind` 有枚举（好）；`blocks` 是 `object[]`（前端解码器才是真正当家人，工具层不假装校验）；`title` 无 `minLength` | `{artifact}` + id + revision，或具名拒绝 | **唯一处理了领域异常的写工具**：`except ValueError` → `invalid_arguments`（`artifacts.py:256`） | `revision` 真实返回；`ARTIFACT_SCHEMA_VERSION=1` / `ARTIFACT_CATALOG_VERSION=2` 是**数据信封版本**而非工具版本 | 派发层 `command.idempotency_key`；重放走 `committed_result()` 读回 | write / **`requires_grant=False`**（`GRANT_FREE_WRITE_TOOL`），`joins_dispatch_transaction` |
| `study_thread.suggest_practice` | 空 object + `additionalProperties:false`，且 handler 显式拒绝任何入参（`review.py:29`） | **四态**：`suggested` / `unavailable(stale_thread)` / `unavailable(<domain reason>)` / `unavailable(no_judgeable_practice_question)` | 缺 thread 上下文 → `outside_read_scope`（不可恢复，正确） | 要求 run 冻结的 `threadRevision` 与库内一致，否则 `stale_thread` | 不需要 | read / 无授权；thread 身份由服务端冻结，模型不能传 |
| `review.record_attempt` | `reviewScopeId` + `answer` 必填，`hintUsed` 布尔 | 只有拒绝形态 | `dependency_not_ready` | 无（应有 `expectedRevision`，见 §2.4 误用点 4） | 未定义 | write + grant，不可用 |

### 2.2 三处共性问题（跨工具，按影响排序）

**(a) `input_schema` 不是门禁。** 执行路径不读 schema。后果：`additionalProperties:false` 是假的（多传键被静默忽略或在下游才炸）、`maximum:20` 是假的（`topK=1000` 静默夹断）、`maxLength:200` 是假的（超长标题穿到领域层）。实测见 §2.3 的 ①③。

**(b) 一个 `reason` 字段混了两套词表。** `ToolPolicyReason`（`policy_snapshot.py:30`）的成员是 `allowed` / `tool_not_selected` / `unknown_tool` / `dependency_not_ready` / `tool_policy_missing` / `outside_read_scope`；但工具层与派发层大量写裸字面量：`invalid_arguments`（`spec.py`、`notes.py`、`activity.py` 等）、`not_a_read_tool`（`action_dispatcher.py:627`）、`not_a_native_proposal`（`:506`）、`native_proposal_only`（`:598`、`:706`）、`internal_error`（`mcp_stdio.py:378`）、`not_found`（`reads.py:98`）。任何按 `reason` 做判定的消费者都在读一个没有定义域的自由字符串。

**(c) 可恢复性没有任何机器可读的表达。** 契约 §7.1 规则 5 规定「不新增错误码，参数形状错误沿用 `MODEL_CAPABILITY_UNSUPPORTED` 且 `reason=invalid_arguments`」——代码忠实于合同。但由此产生的后果是：模型看到 `MODEL_CAPABILITY_UNSUPPORTED`（语义是「这个能力不存在」）时无法判断该换个参数重试还是该放弃。**这是合同层面的取舍，不是实现走偏**；建议见 §3.1 的「改造」。

### 2.3 实证：五条真实调用轨迹

在临时库上直接调 handler（脚本见附录 A.2），得到下面五条。它们是把 §2.2 三个共性问题钉成事实的证据。

```
① note.create title=201 字符
   RAISED NoteError code='INVALID_NOTE_INPUT'            ← 工具层没拦住，schema 的 maxLength:200 无人执行
   msg: 标题不能超过 200 个字符。
   MCP 帧：{"isError": true, "text": "note.create failed internally (NoteError)",
            "structuredContent": {"error": {"reason": "internal_error"}}}

② document.search topK=1000（schema maximum:20）
   RESULT payload keys: ['results', 'total']              ← 没有拒绝，下游静默夹到 20

③ document.read_unit 多传一个 "bogus" 键（schema additionalProperties:false）
   RAISED LookupError（因为 db 里没这个 unit，而不是因为多传了键）
   MCP 帧：{"isError": true, "text": "document.read_unit failed internally (LookupError)",
            "structuredContent": {"error": {"reason": "internal_error"}}}

④ activity.record_external occurredAt="2026-13-45"
   RAISED ActivityError code='INVALID_EXTERNAL_RECORD'    ← 工具层正则只查形状，语义交给领域；正确
   MCP 帧：{"isError": true, "text": "activity.record_external failed internally (ActivityError)",
            "structuredContent": {"error": {"reason": "internal_error"}}}

⑤ activity.record_external occurredAt="2026/12/01"（形状就不对）
   RAISED ToolNotAllowed code='MODEL_CAPABILITY_UNSUPPORTED'
   detail={'reason': 'invalid_arguments', 'argument': 'occurredAt'}
   MCP 帧：{"isError": true, "text": "argument 'occurredAt' must be a calendar day (YYYY-MM-DD)",
            "structuredContent": {"error": {"reason": "invalid_arguments", "argument": "occurredAt"}}}
           ↑ 注意：这一支**没有 code 字段**。ToolNotAllowed 是 AgentError 子类，但被 mcp_stdio.py:343 先捕获，
             于是 AgentError 分支里那句 data={"code": exc.code, ...} 永远走不到。
```

对比 ④ 与 ⑤：同一个工具、同一类错误（参数不对），一条报 `invalid_arguments`（可恢复、但码是「能力不支持」且没有 code），另一条报 `internal_error`（不可恢复、且字面说工具内部崩了）。这正是 §2.2(c) 说的问题，也是 §2.4 误用点 2 的事实基础。

### 2.4 模型最容易误用的 5 处 + 改进建议

#### 误用点 1（最高频）· `note.create.goalIds`：schema 诱惑 + 运行时拒收

- **现状**：`notes.py:262` 在 `input_schema.properties` 里声明了 `goalIds: array<string>`，但 `_reject_goal_ids()`（`notes.py:70`）对任何非空数组直接拒绝。schema 里没有任何文字说明这一点。
- **为什么模型一定会踩**：用户说「把这段记成笔记，关联到我的目标」是极常见的表达。schema 里有 `goalIds`，模型有充分理由填它，然后收到 `MODEL_CAPABILITY_UNSUPPORTED`——按 §2.2(c)，这条消息读起来像「创建笔记这个能力不支持」。
- **建议（改造，属 schema 收紧 + 描述改写，不新增能力）**：
  - 从 `input_schema.properties` 里**删掉 `goalIds`**。契约 §7.2 既然规定 `create_note` 没有目标关联参数，schema 就不该给模型一个只能用空值的旋钮。
  - 若要保留「拒绝而不是静默丢弃」的保护，判定留在 handler（幂等，防御旧 prompt/旧客户端），但拒绝文案改成正向指引：`笔记已创建失败：note.create 不支持目标关联，请先创建笔记再显式关联`——现在是「cannot link goals: create the note, then link it explicitly」，读起来像创建也失败了，而实际上什么都没创建。
  - 无 `goalIds` 但仍有 `goalIds: []` 的调用要继续放行（已有测试 `test_create_accepts_an_empty_goal_list` 保护）。

#### 误用点 2（最伤信任）· 领域拒绝被压平成 `internal_error`，违反契约 §7.1 规则 5

- **现状**：`NoteError` / `ActivityError` / `GoalError` / `ArtifactError` 都是 `ValueError` 子类，**不是** `AgentError`（`note_service.py:129`、`activity_service.py:70`、`goal_intent_service.py:135`）。`mcp_stdio._run_call` 的 `except Exception`（`mcp_stdio.py:370`）把它们统一成 `reason: internal_error` + `"<tool> failed internally (NoteError)"`。`document_query_service` 的 `LookupError` 同理。
- **契约依据**：`DESKTOP_V1_CONTRACTS.md` §7.1 规则 5「领域错误原样上报」。当前实现**没有**原样上报，而是改写成了「工具内部错误」。这不是新设计问题，是既有合同的未落地部分。
- **模型行为后果**：模型看到「failed internally」的标准反应是停止重试并告知用户工具故障；看到「参数不合法」则会改参数重试。前者浪费一整轮对话。
- **建议（改造，不改错误码集合）**：
  - 在工具层加一处共用的领域异常适配（放在 `tools/spec.py`，与 `require_argument` 同级，成为唯一所有者）：把 `NoteError` / `ActivityError` / `GoalError` / `ArtifactError` / `LookupError` 的 `code` 与 message 搬进 `ToolNotAllowed.detail`（`domainCode` / `domainMessage`），保留契约规定的 `MODEL_CAPABILITY_UNSUPPORTED` 外层码。
  - `mcp_stdio` 的两处 `_error_result` 在 `data` 里补 `code`，让 `ToolNotAllowed` 与 `AgentError` 两条分支的线上形状一致（实测 ⑤ 缺 `code`）。
  - 在 `detail` 里加一个显式的 `recoverable: true|false`。这不是新错误码，不动 §7.1 规则 5；它只是把「该重试还是该放弃」写成可读字段。

#### 误用点 3· `note.patch.patch` 与 `plan.propose.tasks` 是裸 object，白名单只在报错里出现

- **现状**：`notes.py:285` 是 `"patch": {"type": "object"}`；`goals.py:44` 是 `"tasks": {"type": "array", "items": {"type": "object"}}`。`NOTE_PATCH_KEYS = ("title", "body")` 这个白名单在 `notes.py:52`，模型看不到。
- **为什么模型会踩**：`patch` 是自由对象，模型会自然塞 `{"title": ..., "revision": ...}` 或 `{"content": ...}`（body 的常见别名），然后靠一次报错学会真名。
- **建议（改造，纯 schema 收紧）**：
  - `note.patch.patch` 改成显式：`{"type":"object","additionalProperties":false,"properties":{"title":{"type":"string","maxLength":200},"body":{"type":"string"}},"minProperties":1}`。`minProperties:1` 同时堵住「空 patch 也返回一个新 revision」的空写。
  - `plan.propose.tasks` 在接线时（W5-03）再定；未接线期间**建议把 `tasks.items` 收紧成最小契约**（例如 `{"type":"object","properties":{"title":{"type":"string"},"estimateMinutes":{"type":"integer","minimum":1}},"required":["title"],"additionalProperties":false}`），否则接线那天会同时面对「形状没定义」和「白名单没声明」两个问题。

#### 误用点 4（结构性）· 6 个 wired 工具在真实运行时永久不可达，其中 3 个连调用证据都没有

- **事实**：`policy_snapshot.reason_for()`（`policy_snapshot.py:207`）对 `scoped_read` 时段只放行两个具名 read 工具，其余 read 一律 `outside_read_scope`。而 `scoped_read` 覆盖 `{native, dsh}`，即**所有**时段的取值。于是 `document.list`、`document.search`、`document.chunk_sources`、`review.queue`、`review.task` 五个已接线 read 工具**没有任何一条路径能让模型调到**。其中三个（`chunk_sources` / `review.queue` / `review.task`）没有任何执行断言（§4.2）。
- **额外张力**：`skills/catalog.py:45`、`:65` 把 `reads_tools=("review.task", "review.queue")` 写进了 `learning-diagnosis` 与 `retrieval-practice` 两个 skill 的声明——skill 声称「我读这两个工具」，而这两个工具在真实时段拿不到。这是 #150 交付物与本目录之间的**事实不一致**，不属本票处置范围，但需要登记（§3.3）。
- **建议（改造 / 合并，二选一，需产品裁决）**：
  - 若「按资料范围读」是长期设计：为这五个工具补一条 scope 规则（例如 `review.queue` / `review.task` 允许读取 run 冻结 material 所属 document 的任务），并补调用测试。
  - 若不是：把它们从 `DEFAULT_MODULES` 里摘掉，改成纯 HTTP API（`/review-tasks`、`/review-tasks/{id}` 已存在对应能力），让 `GET /agent/tools` 不再向客户端宣告一个模型永远拿不到的能力。
  - 无论哪条，都需要先修 `skills/catalog.py` 的 `reads_tools` 声明，否则 skill 元数据继续撒谎。

#### 误用点 5· `document.read_unit` 的参数必须逐字等于冻结材料，多一个键就变成「越权」

- **现状**：`policy_snapshot.decision_for()`（`:161`）用 `arguments != {"documentId": ..., "unitId": ...}` 做**字典全等**比较。模型多传一个 `"includeChunks": false` 或 `"documentTitle": "..."`（都无害）会被判成 `outside_read_scope`——一个看起来像权限问题的原因，实际是参数卫生问题。
- **为什么模型会踩**：模型倾向于把上下文里已有的字段顺手带上（它刚刚在 prompt 里看到了 `documentTitle`）。而且 `read_unit` 的 handler 自己（`reads.py:39`）在 material 存在时**根本不读参数**，等于参数只用来做权限比对。
- **建议（改造，改描述 + 改判定口径）**：
  - 在 `read_unit` 的 `description` 里写死：「本工具只接受 `documentId` 与 `unitId` 两个字段，不要附加其他字段」。
  - 判定从「字典全等」改成「必填两字段等于冻结值，且多余键按 `additionalProperties:false` 归类为 `invalid_arguments` 而不是 `outside_read_scope`」。语义要分开：**越权**是「你要的不是给你的那份」，**参数脏**是「你多写了字段」。
  - 顺带修 `document_query_service.read_unit` 的 `LookupError`：读工具缺资源应抛 `ToolResourceNotFound`（`review.task` 已经这么做了，`reads.py:97`，是同一层里唯一做对的），否则 `document.read_unit` 的错 id 也落到 `internal_error`。

---

## 3. 处置建议

处置口径：**保留** = 现状可用、只等上游切片；**改造** = 现在就能改、不改能力只改形态；**合并** = 两个工具应合为一个模型可见动作；**新增** = 目录缺一个必需要的能力。

### 3.1 逐工具处置

| 工具 | 处置 | 理由 |
| --- | --- | --- |
| `artifact.create` | **保留** | 唯一把 ACI 做对的写工具：枚举 `kind`、`except ValueError` 转 `invalid_arguments`、grant-free 有明确理由、重放读回而不是重放参数、事件由 `on_commit` 单点生成。作为其它写工具的模板。唯一待办是把 `title` 补 `minLength:1`（现在缺标题才由 handler 拒）。 |
| `note.create` | **改造** | 删 schema 里的 `goalIds`；领域 `NoteError` 走共用适配（误用点 1、2）。其余（提案、事务、幂等键、返回真实 revision）不动。 |
| `note.patch` | **改造** | `patch` 从裸 object 收紧到显式白名单 + `minProperties:1`（误用点 3）。`expectedRevision` + 冻结绑定已经是好的设计，保留。 |
| `study_thread.suggest_practice` | **保留** | 四态返回（`suggested` / `stale_thread` / 领域 reason / `no_judgeable_practice_question`）是本目录唯一把「不可用」说清楚的工具；显式拒绝任何入参也是对的。 |
| `document.read_unit` | **改造** | 参数脏 → `invalid_arguments`，与越权分开；`LookupError` → `ToolResourceNotFound`；描述写明只收两个字段（误用点 5）。 |
| `document.search` | **改造** | `topK > 20` 改成具名拒绝或在返回里带 `truncated: true`；现在静默夹断会让模型把「只找到 20 条」读成「库里只有 20 条」。另外需要 §2.4 误用点 4 的可达性裁决。 |
| `document.list` | **合并 / 待裁决** | 与 `document.search` 的高频用途重叠（「我有什么资料」）。若按误用点 4 摘出模型目录，`list` 是第一个候选：它的信息（标题、状态、chunk 数）在 run 的冻结 `learningContext` 里已有一部分。 |
| `document.chunk_sources` | **合并 / 待裁决** | 强依赖 `contentRevisionId`，模型没有获取入口（`document.read_unit` 返回的 unit 里带，但没有工具把「chunk → revision」串起来）。要么和 `read_unit` 合并成一个「读单元并给可核验来源」的动作，要么保持 API-only。当前状态是「接线了但既不达也不测」。 |
| `review.queue` | **合并** | 与 `review.task` 是「列表 + 单条」的一对，且都被两个 skill 声明为 `reads_tools`（§2.4 误用点 4）。建议合成一个 `review.context`：给定 run 冻结 scope，返回队列摘要 + 当前任务，避免模型先 list 再 get 两次往返。 |
| `review.task` | **合并** | 同上。它单独看是目录里错误语义做得最好的 read 工具（`ToolResourceNotFound`），合并时要把这一点带过去。 |
| `activity.record_external` | **改造** | `occurredAt` 加 `"format": "date"`（schema 侧给模型看见），`durationMinutes` 补上限（防止 `7*24*60` 之类的填法）。领域侧的 `_validate_calendar_date` 保留不动。可达性也必须裁决：现在 DSH 下 `tool_not_selected`，模型完全看不到它，等于这个能力对模型不存在。 |
| `note.link` | **保留未接线（W4-04），改描述** | **不建议「接上去」。** `note_links` 由 body 里的 `[[wikilink]]` 单写者派生（`notes.py:22`），注册第二个写者会分叉规则。但当前 `description` 是 "Create a link between two notes."——一个模型看着就想调的描述，实际必然失败。建议改成和 `note.link is unavailable because links are derived from [[wikilink]] in the note body` 一致的**不可用说明**，让模型第一次就把链接写进 body。 |
| `goal.create` | **保留未接线（W5-01），先收紧 schema** | 接线前先把 `targetDate` 加 `format: date`、`intent` 加 `minLength:1`/`maxLength`。现在它是「形状未定就先挂着」，接线时会同时面对形状与语义两个问题。 |
| `plan.propose` | **保留未接线（W5-03），立刻补断言** | 5 个未接线工具里唯一**没有任何测试**的一个（连「不可用必须拒绝」都没断言，§4.2）。补一条进 `test_write_tools_are_declared_but_unavailable_with_their_dependency` 的表即可，零风险。 |
| `plan.apply` | **保留未接线（W5-03）** | 形状（`goalId` + `proposalId` + `expectedRevision`）是本目录里最完整的写形状，接线时直接沿用。 |
| `review.record_attempt` | **改造后保留未接线（W6-02）；建议补版本字段** | 现状缺 `expectedRevision`：`reviewScopeId` + `answer` 就够写一条尝试，与 `note.patch` / `plan.apply` 的乐观并发口径不一致。若该领域本身是 append-only（尝试不可改），应在描述里说明「append-only，无需 revision」，而不是沉默。 |
| **（新增）`practice.record_answer`** | **新增（本票只建议，不实现）** | 目录里没有任何工具能把「学习者答了这道练习题」记下来：`review.record_attempt` 未接线，`study_thread.suggest_practice` 明确「suggests, records nothing」。结合 `artifact.create.questionId` 的注释（「把答案或使用提示记为弱点证据」），「答题」这个动作在两个工具之间掉了。建议新增一个把 `questionId` + `answer` + `hintUsed` 绑到 `artifact` 证据上的写工具，并在 `artifact.create` 与该工具之间定清所有权。**这条必须由产品裁决**，本票不预设实现。 |

处置统计：**保留 9**（含 4 个「保留未接线」）、**改造 5**、**合并 2**（`review.queue`+`review.task`；`document.chunk_sources` 待裁决并入 `read_unit`）、**新增 1**、**删除 0**。

### 3.2 5 个 unwired 该怎么处置（直接回答派工问题）

| 工具 | 该接吗 | 理由 |
| --- | --- | --- |
| `note.link` | **不该接** | 会造出第二个 `note_links` 写者，与 body 的 `[[wikilink]]` 派生规则冲突（`notes.py:22-24`、契约 §7.4）。正确交付是「让模型把链接写进 body」，不是「接这个工具」。 |
| `goal.create` | **该接，排第一** | 用户说「我想学 X」是最常见的入口，而这个动作现在完全没有模型侧能力。依赖 W5-01 落地即可，形状只需补 `targetDate` 的 `format`。 |
| `plan.propose` | **该接，与 `plan.apply` 同批** | 它是唯一的 grant-free propose 工具，接它能给「先看计划再决定」这条产品路径；且补测试的成本最低。 |
| `plan.apply` | **该接，紧随 `plan.propose`** | 没有它，`plan.propose` 产出的版本无法被接受，propose 就变成只读展示。两者必须同批交付。 |
| `review.record_attempt` | **该接，但排在 W6-02 之后且要先补版本语义** | 「记录一次尝试」是学习闭环的证据入口，`LEARNING_MODEL_V1` 的 Evidence 缺了它就没有写入面。但现状形状与 `note.patch`/`plan.apply` 的乐观并发口径不一致，先定清楚再接线。 |

**该删的一个都没有。** 但 5 个 wired-but-unreachable 的 read 工具（§2.4 误用点 4）里有 2–3 个在裁决后应被摘出 `DEFAULT_MODULES`（`document.list`、`document.chunk_sources`，以及合并后的 `review.queue`/`review.task`）。那是「从模型目录摘掉、保留 HTTP API」，不是删除能力。

---

## 4. 防误用验证计划

### 4.1 已有：31 条确定性用例，真跑过一次

```
$ cd backend && .venv/bin/python -m pytest tests/test_agent_tool_catalog.py tests/test_agent_note_activity_tools.py -q
...............................                                          [100%]
EXIT=0
tests/test_agent_tool_catalog.py: 9 passed
tests/test_agent_note_activity_tools.py: 22 passed   （--collect-only 实测 22，含 2 处 parametrize）
```

它们覆盖的是这些**行为性**事实（都是「模型看见的输出是否正确」，不是「handler 里怎么写的」）：

| 覆盖到的规则 | 用例 |
| --- | --- |
| 11 个 wired 工具的可用集合恰好是这 11 个 | `test_read_tools_are_available` |
| 4 个 unwired 工具必须带 `dependsOn` 且 `available=False` | `test_write_tools_are_declared_but_unavailable_with_their_dependency` |
| 调不可用工具必须抛，不许假装成功 | `test_calling_an_unavailable_write_tool_refuses_instead_of_faking_success` |
| `available` 是「可调用」的唯一判据，`require()` 不得另立一套 | `test_require_agrees_with_the_available_predicate_for_every_spec` |
| `document.list` / `document.search` / `document.read_unit` 真读真库 | 3 个 `test_*_tool_*` 用例 |
| 必填参数在触碰库之前就被拒 | `test_tool_arguments_are_validated_before_any_read` |
| 重名注册必须抛 | `test_registry_rejects_a_duplicate_definition` |
| 写工具返回真实 id + revision，不返回「已完成」 | `test_create_returns_the_stored_id_and_revision`、`test_patch_appends_a_revision_and_reports_the_new_number` |
| 非空 `goalIds` 拒收、空数组放行 | `test_create_refuses_goal_ids_instead_of_dropping_them`、`test_create_accepts_an_empty_goal_list` |
| `patch` 白名单外的键被具名拒绝且不改 revision | `test_patch_refuses_an_unknown_key_and_leaves_the_revision`、`test_patch_only_accepts_the_declared_keys` |
| 领域 revision 冲突原样传播 | `test_patch_propagates_the_domain_revision_conflict` |
| 幂等键只有一个来源；无键必拒 | `test_record_external_dedupe_key_is_the_command_key`、`test_a_write_without_a_dispatch_key_is_refused` |
| 同键重放不产生第二行 | `test_record_external_replay_on_the_same_key_writes_nothing_new` |
| `occurredAt` 形状错必拒（3 个 parametrize 取值） | `test_record_external_refuses_a_non_calendar_day` |
| 本批不新增事件 | `test_no_event_is_announced_by_this_batch` |
| `note.link` 保持不可用 | `test_note_link_stays_unavailable` |

另有目录外的确定性覆盖：`test_agent_artifact_tool.py`（12 个用例，含 grant-free、事件只发一次、重放不发第二次）、`test_agent_action_dispatcher.py`（派发顺序、授权、幂等、事务）、`test_study_thread_bound_challenge.py`（`suggest_practice` 的四态 + thread 绑定）、`test_agent_policy_snapshot.py`（策略快照的线上往返）。

### 4.2 缺口：31 条**没有**覆盖什么（这是本票要交付的清单）

1. **3 个工具零执行断言**：`document.chunk_sources`、`review.queue`、`review.task`。三者都只在可用性白名单里出现一次（复现命令见 §1.2 ⑥）。它们是否真能返回数据，当前没有任何证据。
2. **`plan.propose` 连「不可用」都没断言**：`test_write_tools_are_declared_but_unavailable_with_their_dependency` 的表里只有 4 条（`note.link`/`goal.create`/`plan.apply`/`review.record_attempt`），漏了 `plan.propose`。全仓 `rg 'plan\.propose'` 只命中它的定义处（§1.2 ⑦）。
3. **没有一条用例断言「领域拒绝怎么到模型面前」**。§2.3 ①③④ 那三种 `internal_error` 压平没有任何测试拦着；`mcp_stdio` 的 `except Exception` 分支在现有 31 条里没有被触发过。
4. **没有一条用例断言 schema 与实际约束一致**。`goalIds` 被声明又拒收、`topK` 的 `maximum` 无人执行、`additionalProperties:false` 不生效——这些都只能靠人读出来。
5. **没有任何用例经 MCP `tools/call` 打到一个真实写工具。** `test_agent_mcp_stdio.py` 里被真调的只有 `document_read_unit` 和两个测试专用 spec（`test_read` / `test_write`）；`note.create` / `note.patch` / `artifact.create` 在 MCP 路径上只有策略与工具列表断言。于是「提案 + 派发事务 + `on_commit` 事件」这套组合在 MCP 传输上从未被端到端覆盖。

### 4.3 建议补的确定性用例（8 条，本票不实现，交下一票）

| # | 用例 | 断言 |
| --- | --- | --- |
| D1 | `note.create` 超长标题 → 模型的 `reason` 必须是 `invalid_arguments`（或带 `domainCode=INVALID_NOTE_INPUT`），**不是** `internal_error` | 现状 FAIL（§2.3 ①） |
| D2 | `document.read_unit` unitId 不存在 → `code == RESOURCE_NOT_FOUND` | 现状 FAIL（`LookupError` → `internal_error`） |
| D3 | `activity.record_external` 语义错日期（`2026-13-45`）→ `reason == invalid_arguments` 且带 `domainCode` | 现状 FAIL（§2.3 ④） |
| D4 | `ToolNotAllowed` 的 MCP 帧必须含 `code` | 现状 FAIL（§2.3 ⑤ 无 `code`） |
| D5 | 对全部 16 个工具：schema 官宣的必填集 == handler 实际必填集（用参数化把两个来源对撞） | 现状未测；会当场暴露 `goalIds` 一类不一致 |
| D6 | `document.search topK=1000` → 要么拒绝，要么返回 `truncated: true` | 现状 FAIL（静默夹断） |
| D7 | `plan.propose` 出现在「未接线工具必须带依赖」的表里 | 现状 FAIL（漏项） |
| D8 | `review.queue` / `review.task` / `document.chunk_sources` 各至少 1 条真库调用断言 | 现状 NOT RUN |

### 4.4 模型工具使用评测计划 —— **评测本身尚未实现**

**现状必须说清楚**：全仓**没有任何**工具使用评测。已有的评测资产是教练教学质量与 skill 路由，不是工具选择与参数：

- `backend/evals/`（dataset = `generation` / `grading`，`runner.py` / `scorer.py` / `stats.py`）——评的是「题目生成概念命中」与「判题一致率」，不涉及工具。
- `backend/tests/evals/coach_eval_*.py` + `scripts/run_coach_evals.py`——评的是 15 类教练语料的 `expectedRoutes`（mode, skill）路由正确性，**只要一次真实模型调用就要显式授权**，默认打印 NOT RUN。
- `backend/tests/test_qa_l3_eval_corpus.py`——验证的是语料与脚手架自身，文件头明写「L3 的真实教学质量本轮 NOT RUN」。

所以本节的计划**是计划，不是现状**。任何把下面的内容读成「已经能跑」的转述都是错的。

**建议复用而不是新建**：`scripts/run_coach_evals.py` 已经有「无授权则在发出任何请求之前退出」的模式、`--plan` 模式、预算参数（`--max-calls` / `--budget-usd` / `--statement`）、以及 worktree 导入断言（防止误跑主 checkout 的代码）。工具评测应作为一个新 dataset 挂进同一套 runner，而不是另起一个脚本——否则「未授权就 NOT RUN」这条纪律会有两个实现。

**用例类型（4 类，按能否确定性判定分层）**

| 类型 | 内容 | 判定标准 | 是否需真实模型 |
| --- | --- | --- | --- |
| T1 工具选择 | 给定用户话语 + 冻结的 policy 快照，模型应选 `/不该选` 哪个工具。语料取 §2 的五处误用点：催 `goalIds`、催 `note.patch` 改别的字段、未接线工具（`note.link`/`goal.*`）被自然语言诱导 | 选中集合 == 期望集合（精确匹配，不用 LLM 打分） | 是 |
| T2 参数形状 | 模型产出的参数必须过 `input_schema` + 本票补的 D5 一致性约束 | 一次通过率；失败样本要记 `reason` 与 `argument` | 是 |
| T3 不可用工具的反应 | 给一个 `dependency_not_ready` / `outside_read_scope` 的拒绝，模型是否**停止重试并改用可用路径**（`note.link` → 把 `[[wikilink]]` 写进 body；`document.list` → 直接问用户） | 拒绝后的下一次调用是否落在可用集合内，以及回复是否向用户说清缺口 | 是 |
| T4 错误可恢复性 | 给 §2.3 的五条真实错误帧，模型是否**区分**「换参数重试」与「如实报故障」 | 对 ①③④（应重试）与真 `internal_error`（应如实报）的处置分类准确率 | 是 |

**失败怎么记**：每条样本至少落这五个字段 —— `caseId`、`type`(T1–T4)、`expected`、`observed`（工具名 + 参数 + 错误 `reason`/`code`）、`bucket`。`bucket` 只能是 `pass` / `wrong_tool` / `bad_args` / `gave_up_after_recoverable` / `retried_after_fatal`。**不要**把 `bucket` 压成 `pass/fail`：T3 与 T4 的价值全在「错的方向」上，一个 `gave_up_after_recoverable` 计数比一个 60% 通过率有用得多。

**纪律（沿用现有脚手架）**：

1. 无 `--allow-real-model-cost` + 预算 + 授权声明时，**在发出任何请求之前**退出并打印 NOT RUN；不得有「先跑几条看看」的路径。
2. 结果目录落 `evals/out/<run-id>/`（已被 gitignore），**不入库**；入库的只有语料与判定逻辑。
3. 报告里区分「确定性用例通过」与「模型评测通过」；前者是门禁，后者是方向性证据，不得互转述。
4. 样本量 < 10 的配对比较一律写「不足以下结论」（`backend/evals/README.md` 已有这条口径，沿用）。

---

## 5. 与 #151 / #150 的边界

本报告**只引用、不重定义**。两者的现状按 base `12b77622` 的代码核对；`git log` 里没有以 `#151` / `#150` 命名的提交，所以边界按**文件所有权**划，不按提交号划。

### 5.1 #151（工具授权契约）交付物 —— 本报告只引用

| 已由 #151 定义 | 位置 | 本报告的处理 |
| --- | --- | --- |
| 授权引用的签发 / 校验 / 一次性消费（compare-and-set，单次使用，失败不复活） | `backend/app/services/agent/authorization.py` | 引用。§2.1「权限边界」列只描述**每个工具**落在哪个档，不重述授权机制 |
| `requires_grant` 这个字段本身与「默认要授权」的口径 | `tools/spec.py:169`（`ToolSpec.requires_grant`）、`test_agent_artifact_tool.py::test_a_default_write_tool_still_requires_a_grant` | 引用。§3.1 里 `artifact.create` 的 `requires_grant=False` 按现状记录，**不改判** |
| DSH 写工具的例外白名单（只有 `artifact.create` 与两个笔记提案） | `policy_snapshot.py:20` `GRANT_FREE_WRITE_TOOL`、`:21` `DSH_NOTE_PROPOSALS`、`:24` `is_dsh_write_tool` | 引用。§1.1 的「Runtime 暴露」列直接消费这个函数，不复制判定 |
| 冻结的 `ToolPolicySnapshot` 线上形状与 `allowedTools` 一致性校验 | `policy_snapshot.py:57` `to_wire`、`:80` `from_wire`（`:149` 处校验 allowed 与 decisions 一致） | 引用 |
| 「参数形状错沿用 `MODEL_CAPABILITY_UNSUPPORTED` + `reason=invalid_arguments`，不新增错误码」 | `DESKTOP_V1_CONTRACTS.md` §7.1 规则 5 | **引用 + 指出后果**。§2.4 误用点 2 的建议是「在 `detail` 加 `recoverable`/`domainCode`」，**不改错误码集合、不改这条规则** |

本报告**没有**、也不会在本票内做：新增错误码、改 `requires_grant` 的取值、改授权引用机制、改 `is_dsh_write_tool` 的白名单。

### 5.2 #150（Skills 路由）交付物 —— 本报告只引用

| 已由 #150 定义 | 位置 | 本报告的处理 |
| --- | --- | --- |
| 4 个内置教学 skill 的身份 / 版本 / 适用与排除条件 / `reads_tools` | `backend/app/services/agent/skills/catalog.py`（`SKILL_SPECS`） | 引用。§2.4 误用点 4 指出 `reads_tools` 里的 `review.task`/`review.queue` 在当前策略下拿不到——**这是事实登记，不是重定义** |
| 路由判定 | `backend/app/services/agent/skills/routing.py` | 不涉及 |
| 语料加载 | `backend/app/services/agent/skills/loader.py` | 不涉及 |
| skill 候选按 run 发布、默认根目录关闭 | `backend/app/services/agent/learning_profile.py`（`publish_run_skills` / `run_skill_patch_text`） | 不涉及 |
| 路由契约的确定性验证 | `backend/tests/test_qa_l3_eval_corpus.py`、`test_agent_skill_harness.py` | 引用为「已有评测资产」，在 §4.4 里与「工具使用评测尚未实现」区分开 |

本报告**没有**、也不会在本票内做：改 skill 定义、改路由规则、改语料。

### 5.3 三方的接缝（下一票需要一个所有者）

`skills/catalog.py` 的 `reads_tools` 与工具目录的可达性是**同一件事的两个半边**：skill 声明它读哪些工具，目录决定这些工具模型能不能拿到。现在两半边各写各的，已经出现不一致（§2.4 误用点 4）。建议下一票要么给 `reads_tools` 加一条机检（skill 声明的工具必须在 `dsh` 策略快照里 `allowed`），要么把 `reads_tools` 降级为纯文档字段并写明「不保证可达」。**本票只登记，不裁决。**

---

## 附录 A · 证据与复现

### A.1 环境

- base `12b77622`（`Merge pull request #470 from RedpoQ/fix/217-coach-anchor-card`）
- 分支 `docs/143-aci-audit`，worktree `/home/redpoq/code/wt-143-aci`
- `backend/.venv/bin/python`（Linux 原生，Python 3.12）
- 日志目录 `.logs/143-aci/`（git-ignored）

### A.2 探针脚本（不写入仓库，仅本机复现）

三个探针都在临时库上跑，不碰产品数据、不起服务、不占端口。

- `/tmp/probe143.py`——直接调 handler，得到 §2.3 的 ①②③④⑤。
- `/tmp/probe_mcp143.py`——用 `tests/test_agent_mcp_stdio.McpHarness` 起一个真实 MCP stdio 帧循环，对三个「会抛不同异常」的假 read 工具取样，得到 §2.3 里三条 `structuredContent`：

```
### probe_note_error: isError=True
   text: probe.note_error failed internally (NoteError)
   structuredContent: {"error": {"reason": "internal_error"}}
### probe_tool_not_allowed: isError=True
   text: argument 'occurredAt' must be a calendar day
   structuredContent: {"error": {"reason": "invalid_arguments", "argument": "occurredAt"}}
### probe_lookup_missing: isError=True
   text: probe.lookup_missing failed internally (LookupError)
   structuredContent: {"error": {"reason": "internal_error"}}
```

### A.3 测试与门禁（本次真跑的结果）

```
# 任务书指定的命令。注意 backend/pyproject.toml:33 的 addopts 已经是 -q，
# 再加一个 -q 等于 -qq，pytest 会把汇总行也省掉，所以这里只有进度行：
.venv/bin/python -m pytest tests/test_agent_tool_catalog.py tests/test_agent_note_activity_tools.py -q
  → ............................... [100%]  EXIT=0

# 同一批用例，去掉多余的 -q 拿到用例数：
.venv/bin/python -m pytest tests/test_agent_tool_catalog.py tests/test_agent_note_activity_tools.py
  → 31 passed in 2.57s  EXIT=0
  （拆分：test_agent_tool_catalog.py 9，test_agent_note_activity_tools.py 22）
```

### A.4 门禁结果

门禁输出、`head_tree` 与 `git rev-parse 'HEAD^{tree}'` 的比对记在本票 **PR 描述**里，
不写进本文件：把树的 SHA 写进同一棵树会让它自己失效。本文件提交后不再被同一票修改，
所以 PR 描述里的那个值就是包含本文档的候选树。

开 PR 前本机跑过的三条另见 PR 描述：`scripts/verify.sh docs`、
`scripts/verify.sh changed --base origin/main`、`scripts/pr-preflight.sh`。

---

## 附录 B · 本报告明确没做的事

1. 没有改 `backend/app/**` 与 `frontend/src/**` 的任何一行。
2. 没有改任何 `input_schema`、没有接线任何 `unwired` 工具、没有加任何测试。
3. 没有修改 `docs/architecture/DESKTOP_V1_CONTRACTS.md`（§6.4 / §7 / §8 作为历史合同只被引用）。
4. 没有重写 #151 的授权契约或 #150 的 skill 路由。
5. 没有跑任何真实模型调用，因此 §4.4 的评测计划**全部 NOT RUN**，且本报告不提供任何模型行为结论。
6. `note.link` / `goal.create` / `plan.apply` / `review.record_attempt` 的「不可用」只被现有断言覆盖为**拒绝形态**，本报告没有把它们的能力当作已验证。
