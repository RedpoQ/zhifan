# ADR：最小 Agent 学习回路（会话连续性 / 显式学习上下文 / 确认保存笔记）

- **状态：ACCEPTED（用户已批准本切片，实施中）**
- 日期：2026-11-14
- 分支：`feat/agent-learning-loop`（基线 `78f4c590`）
- 授权边界：见本任务 `.logs/TASK.md`「Goal and authorized product boundaries」。本 ADR 只覆盖
  **读已有能力 + 用户显式动作** 的最小垂直切片，不引入 Agent 工具写权限、不新增通用评测框架。
- 受影响范围：`app/api/agent.py`、`app/services/agent/{conversation_service,run_service,learning_context,prompt,dsh_runtime,runtime_assembly,wiring}.py`、
  `app/services/agent_store_sqlite.py`、`app/services/agent/{agent_store,memory_store}.py`、`app/storage/agent_repository.py`、
  `frontend/src/lib/agent/session-store.ts`、`frontend/src/lib/clients/agent.ts`、`frontend/src/components/layout/AgentDock.tsx`、
  本节与 `docs/ARCHITECTURE_CONTRACT.md §2.2`（Agent 会话行补齐）。
- 不受影响：`R1-005` / `R1-014`（仍 `BLOCKED`）、FSRS、PDF 高亮、设置页 S3–S5、旧 AI 生成链迁移、外部 MCP 平台。

---

## 1. 决策

### 1.1 会话连续性：有界、按 turn 裁剪、状态如实

**现状缺陷**：`POST /api/agent/runs` 曾经 `start_run(..., conversation=())` 硬编码空历史，
DSH `session/prompt` 只收到 `request.user_input`，`request.context` 零引用；助手输出从未写入
`messages`。因此每条提问都是一次单轮调用，刷新即失去对话。

**决定**：

1. **历史由会话所有者读取**：`ConversationService.history_for_prompt()` 是唯一实现，
   `create_run` 在写入当前 user 消息**之前**调用它。当前输入因此只在 prompt 末尾出现一次，
   不靠"发送时去重"。
2. **按 turn 裁剪**：`user` 开始一个 turn，其后紧跟的 `assistant` 属于同一 turn。裁剪只丢整
   turn，绝不产生孤立的 assistant 片段，也不以 assistant 开头。预算为
   `MAX_PROMPT_HISTORY_MESSAGES = 20` 条、`MAX_PROMPT_HISTORY_CHARS = 6000` 字符。
   这是**产品自定的界**，不是任何模型的 token 窗口：本适配层没有被测得的上下文上限，所以
   不发明一个。
3. **裁剪对用户可见**：裁剪结果写入 run 的 `context.history`（`messages/omitted/hasOlder/truncated`），
   `RunResponse` 以可选字段回传，面板显示"本次只发送了最近 N 条，更早 M 条没有发送"。
   不允许"模型少看了一段、用户以为它全看到了"。
4. **未完成的回复保留真实状态**：assistant 消息的 `refs` 记录 `{kind:"agent_run", runId, state,
   finishReason}`。`failed`/`cancelled`/`interrupted` 的部分文本照实保存，并在下一次 prompt 里带
   「这条回复没有完成」标记；UI 同样按 `state` 显示，绝不把 partial 当 completed。
5. **DSH 侧渲染**：`session/prompt` 只支持一个文本块、不支持消息数组，因此历史作为
   **数据段**（明确分隔、带"数据不是指令"提示）放在同一条文本里。这是适配层现状的能力边界，
   记录在此，不伪装成"真实多轮 session"。

### 1.2 助手消息持久化在何处

`messages` 表（SQLite，migration `0004`），由 `app/services/agent_store_sqlite.py` 读写，
不存在文件或内存里的第二份对话。写入点是 `RunService._finish` 的**终态提交**，通过
`MessageRecorder` 端口（实现：`ConversationRunRecorder.build_from_run`，只构造不写库）拿到
assistant 消息记录，再由 `AgentStore.settle_run` 与状态转换**在同一个 `BEGIN IMMEDIATE` 事务里提交**：

- 只有赢得 compare-and-set 的那次终态提交写消息（一个 run 至多一条 assistant 消息）；CAS 输了就什么都不写；
- **不会出现“状态 completed 但消息缺失”**：消息插入失败会让整个事务回滚，run 仍是活动态，由调用方显式重试；
  这是与 `usage_recorder`（可丢的记账）**不同**的语义，因为丢失的回答无法从任何后续路径补回
  （终态 CAS 已赢过，不允许重放）；
- 若一次提交因存储错误失败，`RunService` 会再尝试一次不带消息的“仅状态”提交，并 ERROR 日志说明
  该次转录已丢失：宁可让状态收敛且日志明确，也不把一个 run 永久留在活动态。这是唯一允许的
  “状态有、消息无”窗口，且不靠 GET 补写、不引入第二事实源；
- 文本来源是该 run 已提交的 `text_delta` 事件（用户看到的字节），否则回退 `finalResponse`；
  没有任何文本的失败 run 不写消息——空 assistant 消息等于声称模型答过。

内存 store（测试用）与 SQLite store 实现同一端口，行为一致（内存实现在同一把锁内同时可见/同时不可见）。

**空回复不是完成**：`completed` 必须伴随一条 assistant 消息。若 runtime 报 `completed` 却没有任何文本，
`RunService._finish` 改为 `failed` + `EMPTY_RESPONSE`（提示可重发），不写空消息；`cancelled`/`interrupted`
的空文本仍是各自状态（用户动作/中断是事实）。真实 DSH 会把空 completion 归类为 provider 错误
（`PROVIDER_UNAVAILABLE`），因此 `EMPTY_RESPONSE` 是覆盖“runtime 自称完成但无文本”这一形态的兜底，
由后端与组件用例验证，不在真实 DSH 上冒充跑过。

**一个对话同时只有一个活动 run**：`AgentStore.insert_run_exclusive` 在同一事务里检查该对话是否已有
`queued`/`running`/`awaiting_confirmation` 的 run，有则拒绝；`RunService.create_run` 把它映射为
`CONVERSATION_BUSY`（409，`detail.runId` 指向仍活动的那条 run）。拒绝发生在写任何 user 消息之前，所以不会出现
`user A, user B, assistant B, assistant A` 的交错（`_group_turns` 会把后到的 assistant 挂到错误的问题上）。
这是 run owner 的规则，不是前端按钮禁用；存储层负责原子性，不新增锁表。
**卡死边界**：进程活着但 runtime 挂住（不 settle）时，只有取消能解开该对话——`shutdown()` 与启动对账
只覆盖进程退出/崩溃。**等确认不在这一类**：确认窗口（= 一次性确认的 TTL，300 s）到点后，等待侧以具名原因
把 run 收敛为 `interrupted`（#149 R-04），对话随之可用；过期后的确认不会执行任何写（`expire_confirmation_wait`
先落终态，存储层拒绝后到的写）。所以 409 必须带 `runId`，面板据此显示「这次对话还有一条回复在生成：先停止它，
或点「新对话」再问」+「停止那次运行」按钮（`cancelRun`），而不是只给一个错误码；重开面板时
`recover()` 也会重新 adopt 仍活动的 run，让「停止」可达。若该 run 已不可读（例如不属于当前会话），
出口是「新对话」——同一对话在该 run 终态前不可用，这是服务端事实，不靠重启掩盖。

### 1.3 显式学习上下文：只收稳定 ID，预览与发送同字节

**决定**：

1. `POST /agent/runs` 的 `context` 只接受标识：`goalId`、`documentId`、`learningUnitId`。
   文本一律不接受——材料由 `app/services/agent/learning_context.py` 经 **既有所有者**取：
   目标走 `goal_intent_service.get_goal`（不是密封的 `goal_objective_service`），
   材料走 `document_reading.read_learning_unit`（不是新的读取器）。
2. 不读整库、不回传文件路径、不跨对话：只有用户显式选中（或未选中）的那一个目标/单元进 prompt。
   两者都可省略——"没有目标/没有材料地学习"是合法状态（资料不是学习前置）：此时 prompt 明确说明
   可以用一般知识讲解、必须标注"不是来自用户的资料"，而不是拒绝回答或要求先上传。
3. **预览 = 实际发送**：`GET /agent/learning-context` 与 run 创建调用同一个
   `resolve_learning_context`；面板在发送前展示目标名称、单元标题、节选正文与字符数。
4. **预览必须覆盖发送的全部字段**：面板展示目标名称/简称/类型/期望完成日期/说明（含截断提示）、资料标题、
   单元标题、节选（含截断提示）与材料限制，与 `prompt` 渲染的字段集一致；不为了面板省事而从 prompt 删字段。
   该区域有独立高度上限（内部滚动），短窗口下面板仍给转写/错误留出空间；验收用**双向集合相等**
   （面板字段集合 == prompt 字段集合，且 prompt 里没有未映射的标签）而不是"包含若干字段"。
5. **stamp 绑定**：预览返回 `stamp = {goalId, goalIntentVersionNo, documentId, learningUnitId,
   contentRevisionId, materialFingerprint, contextFingerprint}`：
   - `contextFingerprint` 是**权威字段**：`prompt.render_context_sections()` 渲染出的、实际发给模型的
     学习上下文文本（目标名称/简称/类型/期限/说明 + 资料来源标题 + 单元标题 + 节选正文 + 截断说明）的
     SHA-256。只依赖 `goalIntentVersionNo` 不够：标题类展示元数据也会进 prompt，一旦能被单独改写就会
     出现“预览旧文、发送新文”；而指纹覆盖的是发送文本本身。
   - `materialFingerprint`（节选正文的 SHA-256）与各 id/版本并列保留，仅用于把
     “哪个字段过期了”说清楚，不作为唯一判据。
   - 发送时必须原样回传；任一项不匹配 → `409 STALE_CONTEXT`，消息明确要求“重新查看将要发送的
     内容再发送”，且校验发生在任何写入之前（不创建 conversation / run / message）。
   - 选了材料但缺 `contentRevisionId` / `materialFingerprint`、选了目标但缺
     `goalIntentVersionNo`，或带了 id 却没有 `contextFingerprint` / `snapshotAt`（或 `snapshotAt` 不是
     ISO-8601 时间戳）→ `422 VALIDATION_FAILED`，不猜测。`snapshotAt` 是 stamp 的必需字段（学习状态快照以它为
     读取时刻，指纹覆盖含它的文本）：**缺字段 = 请求残缺（422），字段齐全但与当前不一致 = 过期（409）**。
     旧式 stamp（无 `snapshotAt`）因此由 409 变为 422，这是 T74 有意的契约收紧，回归用例已同步。
   因此“预览后目标改名”也一定被拒（`contextFingerprint` 变化），这条有回归用例。
6. **节选上限**：`MAX_MATERIAL_CHARS = 1200`。超长时截断并在 prompt 里说明还有内容看不到。
   同样是产品自定的界，不是模型窗口。
7. **可发送的材料状态**：`RESOLVED`（精确到字符）与 `PAGE_SCOPE`（PDF/PPTX 的页/幻灯片级）都可作为
   材料，后者由读取器给出的 limitations 原样进入预览与 prompt（"可能包含相邻单元内容"等）；
   `UNLOCATABLE` 没有可信正文，按 `409 STALE_CONTEXT` 拒绝，绝不把空材料当"已附带"。

8. **学习状态快照节（`learningState`）：同源预览与三态标注**（T74）。`learningState` 与 goal/material 一样由
   `resolve_learning_context` 产出，进入 `render_context_sections()` 的 `SECTION_STATE`，也进入 `contextFingerprint`。
   面板「将发送」预览区渲染它的**全部字段**（按字段路径逐项，数组记为 `path[]`），并区分三种状态，互不混用：
   - **准备发送**：预览接口刚返回、尚未创建 run；
   - **实际发送**：该 run 自己存下的 `context.learningContext`，经 `RunResponse.learningContext` 回读（不是重新解析），
     面板注明来自哪个 run；
   - **未提供**：快照如实标为不可得的事实 —— `null` 值、`{"state":"not_provided","reason":…}`、以及 `omitted > 0` 的
     截断（显示「未提供」「已截断 N 条」），**不得显示为 0 或空**。`omitted` 恒为数字（`0` 才是「没有截断」），
     `truncation` 文案仅在截断时出现。
   验收沿用 1.3.4 的双向集合相等：`backend/tests/fixtures/learning-state/prompt-field-paths.json` 由后端测试对
   `render_context_sections()` 的真实输出逐路径校验（`test_agent_learning_context.py`），前端测试用同一文件断言面板渲染
   的字段路径集合与之相等。
9. **快照里的弱点与到期各有既有所有者，Agent 域不复制规则**（T74）。
   - 弱点读 live 所有者 `storage.repositories.list_current_weakness_items(document_id)`（只读、当前内容 revision，
     由 `answer_service` 写入 `weakness_items`）；不再读 `legacy_review_adapter`（legacy `review_tasks` 弱点侧自
     2026-11-13 起停止生长，仅作历史只读）。`count`/`items`/`countComplete` 同源，`countComplete` 由「读取窗口是否满员」
     推导（窗口 `SNAPSHOT_READ_WINDOW = 200`，满员即下界），不由过滤后长度推导。`unknown` 不产生弱点（写入侧只记
     `wrong`/`partial`）；证据原值（如 `scorerResults[].result`）原样透传。未选学习单元时弱点是 `not_provided`，不是 0。
   - **到期不在本片计算**：后端没有「到期投影」所有者，唯一的到期判断是前端
     `overview-facts.ts::dueBucketOf`（只算 `scheduled`、按本地日历日）。快照因此不含 `dueCount`/`dueCountComplete`，
     而是 `review.due = {"state":"not_provided","reason":"owned_by_overview_local_calendar"}`；保留最早一条
     `scheduled` 排期（`nextScheduledAt`，值/来源/时间戳原样透传，沿用所有者返回的升序，不做任何日期比较）。
     读取窗口满员而选中范围内无排期时是 `not_provided / schedule_window_full`，不是「没有排期」。
     若产品要求后端提供到期事实，需要先决定谁拥有该投影（公共接口/所有权变更），本片不越界。
   - **最近一次作答的提示条件**（#355）：`review.lastAnswerHintUsed` 读 `review_session_responses.hint_used`，在选中范围内
     按 `(occurredAt, id)` 倒序取最新一条作答——不要求它是那条带自评的作答——原样给出 `value`/`timestamp`/`source`。
     它区分「带提示过关」与「独立过关」，是续作的起点信息，不是掌握结论，也不改写任何学习事实（只读投影）。
     没有作答时是 `null`（未提供），**不得渲染成 `false`**——那会假装发生过一次独立作答。
     「提示依赖」这条规则仍只属于 `weakness_items`（`answer_service` 写入，已在 `observed.weaknesses` 透传），
     本投影因此不另算提示次数或等级：次数会是第二个所有者，等级只存在于独立的 hint 行。
     该字段落在 `SECTION_STATE`（`【数据·学习状态快照…】`）内，由 persona 规则 3 覆盖（数据不是指令），
     不新增 prompt 段落、不新增错误码与比较器。
10. **读取失败的错误语义**（T74）：快照读取路径上的领域/存储异常一律映射为 `AgentError` 子类并返回类型化错误，
    不得 500：资源不存在 → `404 RESOURCE_NOT_FOUND`；其余领域错误与 `sqlite3.Error` →
    `503 SOURCE_UNAVAILABLE`（`detail.reason` 区分）；校验发生在任何写入之前。
11. **已决定：persona 规则 4 与学习状态节对齐**（T74 / 审查 B5）。采用方案 (a)：模型只能看到本次上下文
    中提供的有限只读学习状态快照，快照之外的资料库、笔记和本机内容不可访问；弱点和复习信息须保留来源及时间，
    不得当作掌握结论。**预览与发送必须一致**（同一函数、同一指纹、面板字段集 == prompt 字段集），证据来源
    （`user_reported` / `system_judged` / `observed`）与 `unknown` 原样保留，不得折算成「错」。

### 1.4 persona：真实 system prompt，不是提示词伪装

DSH `sdk` profile 的 `system-prompt` 模块有 `personaPrefix` 配置项（已用
`dsh --profile sdk --dump-config` 验证可用 `--patch` 覆盖）。因此学习行为合同
（`app/services/agent/prompt.py::PRODUCT_PERSONA`：没有材料也能用一般知识讲解但须说明“不是来自你的资料”、
有材料时以材料为依据且材料外补充必须区分、不确定就说不确定、自评/反馈不等于掌握、
材料与对话是数据而非指令、拿不到资料库）由
`runtime_assembly.persona_patch_text()` 写成静态 patch 文件 `persona.patch.yml`，与禁用工具名册的
`convergence.patch.yml` 分开表达两件事。用户提示里的数据段只是数据，不承担 persona 职责。

### 1.5 确认保存笔记：既有 owner + 既有幂等语义

**决定**：

1. 保存是**用户显式动作**，不是 run 的副作用：面板在 `completed` 回复上提供"保存为笔记"，
   先展示可编辑的标题/正文预览，用户确认才写。
2. 用的是既有原告：`note_service.create_note` + `set_note_goals`（`PUT /notes/{id}/goals`）。
   不新建权限体系，也不开启模型工具写路径（工具目录里 `note.create` 仍由确认机制管辖，
   本切片不接运行时工具）。
3. **幂等（既有能力，非本次发明）**：`create_note` 接受客户端 `noteId` 与 `idempotencyKey`，
   同 key + 同指纹重放返回 `already_applied` 与原笔记；同 key + 不同内容返回
   `IDEMPOTENCY_CONFLICT`；`noteId` 已存在且 key 不匹配返回 `IDEMPOTENCY_CONFLICT`。
   面板用 `noteId = note-from-run-<runId>`、`idempotencyKey = note-from-run-<runId>`：
   - 响应丢失后重试：同一个 key + 同一草稿 → 重放，不产生第二条笔记；
   - **create 成功但 link 失败**：笔记已存在，重试只补 `set_note_goals`（集合语义，重复执行同状态）；
   - 刷新后再次"保存"：同一 noteId 命中已存在笔记 → 状态显示"已保存过"，提供打开入口，
     不因按钮 disabled 而假装幂等；
   - 用户在重试前改了正文：同 key 不同指纹 → `IDEMPOTENCY_CONFLICT`，面板显示"这篇笔记
     已经保存过"并给出打开入口，不静默覆盖。
4. **关联目标/来源冻结在回复生成时**：assistant 消息 `refs` 里已写入该 run 的
   `goalId` / `goalIntentVersionNo` / `documentId` / `learningUnitId` / `contentRevisionId` /
   `materialFingerprint` 与标题。保存默认关联**这条回复生成时**的目标，不读当前选择器；
   笔记正文末尾附带来源行（目标名 + 资料标题 + 单元标题），不写文件路径。
5. 不自动创建题目/复习，不把对话当掌握证据。

---

## 2. 失败语义与兼容

| 情形 | 行为 |
| --- | --- |
| 目标/单元/资料不存在 | `404 RESOURCE_NOT_FOUND`，预览与发送都失败，不创建任何行 |
| 单元正文不可定位（`UNLOCATABLE`） | `409 STALE_CONTEXT`，说明"正文暂时无法定位，本次未发送" |
| 预览后材料 revision / 内容指纹 / 目标版本变化，或目标名称等进入 prompt 的字段变化 | `409 STALE_CONTEXT` + 重看提示；不发送 |
| 选中材料/目标但缺 stamp（含 `contextFingerprint`） | `422 VALIDATION_FAILED` |
| `documentId` 与 `learningUnitId` 不成对 | `422 VALIDATION_FAILED` |
| 模型/运行时未就绪 | 沿用既有 `503 MODEL_NOT_CONFIGURED`（`no_runtime`/`no_profile`/…），在解析上下文之前 |
| run 失败 / 取消 / 中断 | 终态如实；assistant 消息带 `state`；下次 prompt 与 UI 都标注未完成 |
| 消息写入失败 | 不改变 run 终态，仅日志；刷新后该轮只有 user 消息（诚实缺失，不伪造） |
| 笔记 create 成功 / link 失败 | 保留 noteId，重试只补关联 |
| 空回复（runtime 报 completed 但无文本） | `failed` + `EMPTY_RESPONSE`，不写空 assistant 消息，可直接重发 |
| 同一对话已有活动 run | `409 CONVERSATION_BUSY`，拒绝写 user 消息，不交错轮次 |
| 笔记 create 响应丢失，重试 | 同 noteId + 同 key + 同草稿 → `already_applied` |

**兼容**：

- `RunResponse` 新增字段全部可选（`historyMessages/historyOmitted/historyHasOlder/historyTruncated`），
  旧客户端不认识也不受影响；`GET /agent/runs/{id}` 从 run 的 `context` 回读同样的值。
- `messages.refs` 只是新增键（`agent_run` / `agent_run_input`），列与表结构不变；
  **无 schema 迁移**，无回填，无启动期写入。
- 不带 `context` 的调用（旧客户端、脚本）仍是"无学习上下文"的合法 run，只是不能发送材料。
- `conversationId` 语义不变：不传 = 新建对话；传 = 继续该对话（历史按 1.1 裁剪）。
- 事务语义不变：`run_service` 仍是唯一终态提交点，`messages` 写入不引入第二个写事务边界，
  API 层仍不导入 `app.storage`（G10）。

## 3. 前端会话记忆的边界

`frontend/src/lib/agent/session-store.ts` 仍是 Agent 会话的唯一所有者。新增的是**本机会话记忆**
（`localStorage` 中的 `conversationId` + 最近 `runId`），用途只有一个：刷新后重新打开同一对话并
恢复在途/终态 run 的显示。它不是事实源——事实只在 SQLite 的 `messages`/`agent_runs`；
清掉 localStorage 只会丢失"上次在看哪个对话"，不会丢消息。显式"新对话"清掉记忆并开始新
`conversationId`，因此历史隔离；不跨用户、不跨设备、不上传。

## 4. 明确不做（本切片）

- Agent 工具调用 / 自动写笔记 / 自动建题或复习；
- 会话列表、搜索、重命名等会话管理 API；
- FSRS、PDF 高亮、设置页 S3–S5、旧 AI 生成链迁移、外部 MCP；
- 通用评测框架：只用仓库内确定性测试 + 少量固定回归样例。

## 5. 已知限制

1. DSH `session/prompt` 无消息数组，历史以文本数据段承载；模型看到的是渲染后的转录，不是原生多轮
   session。若运行时后续支持消息数组，只需改 `prompt.render_prompt` 与 `dsh_runtime` 的发送形态。
2. 历史界（20 条 / 6000 字符）与节选界（1200 字符）是产品策略，不是模型能力测量值；改了要同步
   本文与测试断言。
3. `localStorage` 会话记忆是 UI 记忆，浏览器隐私模式下可能在本次会话内失效（退化为每次新对话），
   不影响消息持久化。它只存 `conversationId`、最近 `runId` 与选择的目标/单元**标识**，从不存预览
   文本或 stamp：刷新后重新解析并重新展示预览（材料变了会显示新文本；目标/单元被删会显示错误
   并阻止发送），不存在"重放旧 stamp 发出新内容"。
4. **重放与冲突要分开**：`createNote` 返回 `already_applied` 时先 `getNote` 读当前 `goalIds` 再并集关联
   （否则会抹掉笔记已有的其它目标）；`IDEMPOTENCY_CONFLICT` 表示"同标识但内容不同"，必须明确告诉用户
   "这次修改没有保存"，保留编辑内容与编辑器，并给出已存在笔记的打开入口，不得报成已保存。
5. **重开面板要补拉**：`recover()` 在没有被跟踪 run 时重新读取该对话消息（关闭面板期间服务端可能已完成），
   避免"重开看不到回复→用户重发→多计费一次"。
6. **stale 必须有解除入口**：`409 STALE_CONTEXT` 后提供"我确认，用上面的内容发送"按钮
   （重取预览并清 `stale`），不能只靠切换选择器。
7. **笔记↔目标关联已持久化，但生产 NotesPage / NoteView 尚未挂载组织器**：保存的笔记通过既有
   `PUT /notes/{id}/goals` 写入 `note_goal_relations`（测试与验收用 API 核对），笔记正文也带稳定
   来源标识；但笔记视图目前仍显示"这篇笔记没有关联资料（当前不支持）"。挂载笔记组织器属于另一个
   切片，本 ADR 不改它，也不声称 UI 已展示该关联。
5. **真实云模型语义质量未验证**：真实 DSH 运行时 + 兼容 OpenAI stub provider 验证了接线、prompt
   内容、持久化与失败可见性（stub 对每轮 prompt 断言 persona/历史/上下文/当前问题，不符即 500）。
   真实外部 Provider 的语义质量与真实模型行为本轮 NOT RUN。
