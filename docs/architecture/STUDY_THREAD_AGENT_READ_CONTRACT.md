# 学习线程 → Agent 只读接口约定（V1）

状态：A 波次联调约定，2026-11-18 由 `t9x`（Agent 侧）与 `t9z`（thread-service）在 Herdr 对齐。
本文件只固定 **Agent 读取线程时使用的唯一只读入口与其返回形状**，不改变
`docs/architecture/STUDY_THREAD_V1_HANDOFF.md` 的产品语义，也不改变字段所有权。

## 调用点

- 读取方：`backend/app/services/agent/study_thread_source.py`（下游 `learning_context` 投影）。
- 提供方：`backend/app/services/study_thread_service.py`。
- 唯一允许调用的函数：

```python
get_thread_bundle(thread_id: str, *, db_path: Path | str, checkpoint_limit: int = 20, now: str | None = None) -> Mapping[str, object]
```

`now` 冻结 bundle 里的到期投影（`dueReviewCount`/`dueItems`/`nextDueAt`）：预览与 run 都传入同一
`snapshotAt`，同一快照的两次解析逐字节一致；不传时由线程所有者取当前时间。

纯读：不写库、不调用模型、不创建对话或 run、不改线程修订。Agent 侧不缓存、不重试、不修补。
`app.services.study_thread_service` 由 `study_thread_source` **惰性导入**（线程服务未合并时，
带 `studyThreadId` 的请求以 `SOURCE_UNAVAILABLE` 503 显式失败，而不是进程 import 崩溃）。

## 返回形状（选摘，非完整字段表）

```python
{
  "thread": {
    "id", "title", "problemStatement", "revision", "updatedAt", "createdAt",
    "checkpointSummary", "nextAction", "sourceRef", "noteId",
    "conversationId", "reviewSessionId", "objectiveVersionId",
  },
  "artifactNoteState": {"status": "ready" | "missing" | "deleted",
                        "note": {id, title, bodyMarkdown, revision, updatedAt, ...} | None},
  "sourceState":       {"status": "none" | "ready" | "missing" | "unlocatable",
                        "source": {documentId, learningUnitId, chunkId?, contentRevisionId?} | None},
  "checkpoints": [{
    "id", "sequence", "entryKind", "learnerQuote", "source", "evidenceQuote",
    "checkpointSummary", "nextAction", "noteId", "noteRevision",
    "reviewSessionId", "promptId", "responseId", "createdAt",
  }],
  "activeChallenge": {"reviewSessionId", "promptId", "promptBody", "state", "targetSource"} | None,
  "schedule": {"scheduleId", "dueAt", "state"} | None,
}
```

错误由 `StudyThreadError(code, status)`（与 `NoteError`/`ReviewSessionError` 同形）抛出；
`study_thread_source` 转成 Agent 的冻结错误码：`RESOURCE_NOT_FOUND` → 404，其余 → 503
`SOURCE_UNAVAILABLE`（附带 `detail.reason`）。

## Agent 实际读取的字段

| 用途 | 字段 |
| --- | --- |
| 预览与 run stamp | `thread.revision`、`thread.conversationId`、`thread.objectiveVersionId`、`artifactNoteState.note.revision`、`checkpoints[].learnerQuote/evidenceQuote` 的指纹 |
| 精确版本证据（#801） | `thread.objectiveVersionId`：线程自身持久化的精确密封版本指针。`resolve_learning_state` 复用 `evidence_aggregation_service.read_claim_profile` 投影为 `observed.objectiveEvidence`，无显式 Goal 也按该精确版本读取；支持与反证可并存，旧版本只按自身精确 id 读取，不冒充当前版本。没有绑定时明确 `not_provided`，指针无法读取时明确 `missing` |
| 有界作品 | `artifactNoteState.status` + 作品正文（Agent 仍通过 `note_service.get_note` 读**当前**修订，`include_deleted=True`） |
| 有界经过 | `checkpoints[]`（按 `createdAt`、`id` 倒序取最近 4 条；`learnerQuote`/`evidenceQuote`/`checkpointSummary`/`nextAction` 各截断到 240 字） |
| 有界作答（#355） | `latestSubmission`（题目与作答引用；题面截断到 600 字；`answerText` 保留首尾共 1 200 字并注明中间省略字数；`hints[].body` 最多 3 条各 240 字；`formalJudgement.result/source`） |
| 已采纳的讲解建议（#355） | 仅普通续学按本线程最新接受回执及仍可读取、同修订的推荐消息引用回读。与用户填写的 `nextAction` 分开；只说明已采纳，不推断待办、派发或完成。显式作答引用或专项点评不附带。 |
| 当前未提交的题（#743） | `activeChallenge`（题目所有者 `challenge_dict` 的**作答前**投影：`promptId`、`promptBody`、`interaction`、`state`、`practiceQuestionId`、`practiceChoice`；选项集只含 key/text，不含正确键）。进入学习状态快照的 `observed.activeChallenge`，题面按 `MAX_SUBMISSION_PROMPT_CHARS`（600 字）截断并带上截断标记 |
| 真实到期（#743） | bundle 顶层 `dueReviewCount`/`dueItems`/`nextDueAt`（`study_thread_due_review.due_review_for_thread` 的返回值）。进入 `observed.review.due`：数量与 `nextDueAt` 原样透传，`earliestDueAt` 取所有者已排好序的 `dueItems[0].dueAt`，Agent 侧不比较日期、不重排 |
| 作用域校验 | `sourceState.source.documentId/learningUnitId`、`thread.noteId` |

`activeChallenge`、排期与线程到期字段来自 bundle。当前题与到期（#743）由 `learning_state_projection` 投影成 `observed.activeChallenge` 与 `observed.review.due`，并在 `ThreadContext` 上以非 wire 字段携带（`activeChallenge`/`dueReview`）：Agent 侧不为此另开线程读表，快照内容是它与前端面板的唯一发送形态。范围内「最近一次」的自评或提示与用户指定的提交不是同一回事。专项复盘可按提交引用解析真源；详见 [CURRENT_PRODUCT_SCOPE](../CURRENT_PRODUCT_SCOPE.md)。

在线程 bundle 中，`latestSubmission` 是唯一自动带入的作答（#355）：普通线程投影带它，作为 `ThreadContext.submission` 进入 run 的非可信上下文，由 `app/services/agent/thread_submission.py` 投影与渲染。接受条件只有一条：属于本线程、`challengeState == "submitted"`、题目与作答引用和正文都存在；否则状态是 `unavailable`（不发任何原文，也不把 240 字的经过引用当成原答）。点评命令（coach review）用 `include_thread_submission=False` 解析，因为它自己发送精确的作答点评段，两段作答不能争同一个「点评依据」角色。

普通提问可以显式引用当前线程的已提交 OpenUI 作答。预览与发送都只接收卡片、观察的标识，由已有点评读路径校验两者归属，并核对应用保存的同版作答回执；按观察所记录的原修订与组件读出有界材料。未显式选择时不自动猜测最近一张卡；选中时不同时带入默认 Challenge 作答。预览凭证固定这条引用及其内容，线程或笔记的向前修订不能放宽该校验。引用仅提供非可信资料，不改教学模式，不运行点评命令或写学习事实；观察仍不是正式判定。 没有对应应用作答回执的卡片不提供此普通引用入口；不为引用补造复习记录。 该回执的保留写入标识归卡片提交入口所有，不由通用活动或复习接口代写。

## 统一工作区投影（#1161）

`LearningContext.workspaceProjection` 取自
`app.services.learning_workspace_projection.read_learning_workspace_projection`：与侧栏、
Concept Map 读的是同一个 owner 的同一个函数，Agent 侧只按字段枚举裁剪，保留
`revision`、`stamp` 与子投影 stamp，不重建第二套投影、不复制 Concept / Overlay / 来源
派生规则。

这次解析因此比 bundle 多读一次线程记录，边界是三条：

- **同修订**：投影的 `workspace.identity` 必须等于已解析的 `thread.id`/`thread.revision`，
  否则 `REVISION_CONFLICT`（409，任何写入之前拒绝）；两次读之间发生的并发写入因此不会把两个
  修订混进同一个 prompt。
- **读失败显式**：owner 抛错时状态是 `unavailable` 并带 owner 的 code（不含任何工作区内容），
  不是看起来像「空工作区」的成功。
- **撤销优先**：线程被撤销（`study_threads:<threadId>`）时不读投影，理由与
  `learning_context` 丢弃该线程 checkpoints 相同 —— 投影会用经过与笔记重建 Concept 标签，
  照读等于把被撤销的原文放回 prompt。

stamp 增补 `workspaceProjectionWorkspaceId`、`workspaceProjectionRevision`、
`workspaceProjectionStamp`。revision 与 `threadRevision` 同源（同一行），按既有「只向前」
规则采纳；stamp 是内容摘要，与 `contextFingerprint` 一样随内容移动，不能严格比。
下一步 Activity 是 overlay 所有者已有的只读建议（带 `objectiveAligned` 与限制说明），
Agent 只是据此决定是否发起，不据此判掌握、不跨目标版本。

## 上下文选择原则（已裁决，非交付状态）

先识别用户指向的资料／修订、题、提交或活动，优先给当前意图及能改变教法或防止误判的最小事实；其余在授权范围内按需读取。不同入口复用领域身份、来源、版本和条件，不强求相同 prompt 或把 bundle 整包发送。明确区分缺失、未知、截断、过期及未授权；无权时不能泄露来源存在。固定窗口不能承载持久学习状态，摘要不得替代事实。这里只定原则，不冻结切片大小、压缩机制或新的上下文管理模块。

## 变异点与边界

- Agent **不会**写线程：不追加 checkpoint、不改 `noteId`/`conversationId`/`revision`。
- Agent 每次解析只读一次 bundle（统一工作区投影另按上一节读一次，并由同修订校验约束）；预览与 run 复用 `learning_context.resolve_learning_context`，
  并用 `require_same_context` 校验身份与修订。合法向前修订的窄例外可以改变派生 `contextFingerprint`，不承诺同一指纹。
- 线程绑定是 run 的作用域：带 `studyThreadId` 的请求若携带与之矛盾的
  `documentId`/`learningUnitId`/`noteId`，在**任何写入之前**返回 `409 REVISION_CONFLICT`
  （`detail.mismatchedFields`）；预览过期按 `require_same_context` 返回 `409 STALE_CONTEXT`，但同一线程和同一笔记身份的合法向前修订可按该函数的窄例外采纳
  （`detail.staleFields`）；`conversationId` 与线程绑定不符同样在写入前 409。
- 需要新字段时先改本文件，再改 `study_thread_source` + `learning_context` 投影；不得在 Agent 侧另建线程读表。
