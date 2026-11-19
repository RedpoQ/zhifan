# 学习线程 → Agent 只读接口约定（V1）

状态：A 波次联调约定，2026-11-18 由 `t9x`（Agent 侧）与 `t9z`（thread-service）在 Herdr 对齐。
本文件只固定 **Agent 读取线程时使用的唯一只读入口与其返回形状**，不改变
`docs/architecture/STUDY_THREAD_V1_HANDOFF.md` 的产品语义，也不改变字段所有权。

## 调用点

- 读取方：`backend/app/services/agent/study_thread_source.py`（下游 `learning_context` 投影）。
- 提供方：`backend/app/services/study_thread_service.py`。
- 唯一允许调用的函数：

```python
get_thread_bundle(thread_id: str, *, db_path: Path | str, checkpoint_limit: int = 20) -> Mapping[str, object]
```

纯读：不写库、不调用模型、不创建对话或 run、不改线程修订。Agent 侧不缓存、不重试、不修补。
`app.services.study_thread_service` 由 `study_thread_source` **惰性导入**（线程服务未合并时，
带 `studyThreadId` 的请求以 `SOURCE_UNAVAILABLE` 503 显式失败，而不是进程 import 崩溃）。

## 返回形状

```python
{
  "thread": {
    "id", "title", "problemStatement", "revision", "updatedAt", "createdAt",
    "checkpointSummary", "nextAction", "sourceRef", "noteId",
    "conversationId", "reviewSessionId",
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
| 预览与 run stamp | `thread.revision`、`thread.conversationId`、`artifactNoteState.note.revision`、`checkpoints[].learnerQuote/evidenceQuote` 的指纹 |
| 有界作品 | `artifactNoteState.status` + 作品正文（Agent 仍通过 `note_service.get_note` 读**当前**修订，`include_deleted=True`） |
| 有界经过 | `checkpoints[]`（按 `createdAt`、`id` 倒序取最近 4 条；`learnerQuote`/`evidenceQuote`/`checkpointSummary`/`nextAction` 各截断到 240 字） |
| 作用域校验 | `sourceState.source.documentId/learningUnitId`、`thread.noteId` |

`activeChallenge` 与 `schedule` 由前端工作室从 bundle 直接读取，Agent 本轮不投影它们。

## 变异点与边界

- Agent **不会**写线程：不追加 checkpoint、不改 `noteId`/`conversationId`/`revision`。
- Agent 只读一次 bundle，一次请求一次读取；预览与 run 复用同一解析函数（`learning_context.resolve_learning_context`），
  所以「看到的」与「发出去的」由同一个 `contextFingerprint` 绑定。
- 线程绑定是 run 的作用域：带 `studyThreadId` 的请求若携带与之矛盾的
  `documentId`/`learningUnitId`/`noteId`，在**任何写入之前**返回 `409 REVISION_CONFLICT`
  （`detail.mismatchedFields`）；预览过期（作品修订、经过、线程修订变化）返回 `409 STALE_CONTEXT`
  （`detail.staleFields`）；`conversationId` 与线程绑定不符同样在写入前 409。
- 需要新字段时先改本文件，再改 `study_thread_source` + `learning_context` 投影；不得在 Agent 侧另建线程读表。
