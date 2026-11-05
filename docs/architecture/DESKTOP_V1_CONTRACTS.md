# Desktop V1 共享契约（A 波次冻结）

状态：W0 于 2026-11-05 冻结，供 W1–W6 并行使用。产品语义以 PRD 与实施计划书为准；本文件只固定**跨 Work 的接口形状、错误码、迁移约定与文件所有权**。

变更规则：任何 Work 需要改变本文件的类型、错误码或所有权，先向 W0 提交差异与原因，由 W0 更新本文件后生效；不得在自己的分支私自定义第二套。

## 1. 共享类型

### 1.1 ContentRef

```ts
export type ContentRef =
  | { kind: note; id: string; revision?: number }
  | { kind: document; id: string; contentRevisionId?: string }
  | { kind: reading; documentId: string; unitId: string; contentRevisionId?: string }
  | { kind: lesson; id: string }
  | { kind: openui; id: string }
  | { kind: practice; id: string }
  | { kind: review; id: string }
```

- `reading` 是计划 §6.1 之外新增的成员：旧路由 `/read/:documentId/:unitId` 需要一个稳定身份，仅靠 `document` 无法定位单元。
- 所有 `id` 必须是领域稳定 ID；**禁止**把文件路径、URL 或 paneId 当资源 ID。
- 序列化必须无损往返；未知 `kind` 在反序列化时降级为不可恢复占位，不抛出整页错误。

### 1.2 ContextEnvelope

```ts
export type ContextEnvelope = {
  schemaVersion: 1
  workspaceId: string
  conversationId: string
  activityId?: string
  goalId?: string
  target?: {
    paneId: string
    tabId: string
    resource: ContentRef
    expectedRevision?: number
  }
  selection?: { text: string; anchor: string; resourceRevision: number }
  relatedRefs: ContentRef[]
}
```

规则：发送时冻结；响应返回时按 `target` 原值校验，不重读当前焦点；原 tab 已关闭或资源已变时返回显式结果，不写入新焦点。

### 1.3 WriteCommand / WriteResult

```ts
export type WriteCommand<T> = {
  commandId: string
  idempotencyKey: string
  target?: { resourceId: string; expectedRevision: number }
  payload: T
  authorizationRef: string
}

export type WriteResult = {
  status: applied | already_applied
  resourceIds: string[]
  revisions: Record<string, number>
  actionId: string
}
```

- `authorizationRef` 由知返控制层签发，模型传入的字符串不构成授权。
- 同 `idempotencyKey` + 同 `request_fingerprint` → 返回原结果且 `status = already_applied`；同 key + 不同指纹 → `IDEMPOTENCY_CONFLICT`。
- `expectedRevision` 不匹配 → `REVISION_CONFLICT`（HTTP 409），保留客户端草稿。

### 1.4 AgentEvent

```ts
export type AgentEvent = {
  runId: string
  seq: number
  type:
    | text_delta | tool_proposed | tool_result | artifact_ready
    | usage | terminal
  timestamp: string
  payload: Record<string, unknown>
}
```

- 每个 run 最多一个 `terminal`；前端按 `runId + seq` 去重，发现缺口重新拉取。
- 单页事件上限 1 MiB；超出改走内容接口，不放大帧上限。

### 1.5 领域错误码

`RESOURCE_NOT_FOUND`、`SOURCE_UNAVAILABLE`、`REVISION_CONFLICT`、`STALE_CONTEXT`、`AUTHORIZATION_REQUIRED`、`AUTH_INVALID`、`MODEL_NOT_CONFIGURED`、`PROVIDER_UNAVAILABLE`、`MODEL_CAPABILITY_UNSUPPORTED`、`IDEMPOTENCY_CONFLICT`、`RUN_INTERRUPTED`、`RUN_CANCELLED`、`MIGRATION_REQUIRED`、`MIGRATION_FAILED`。

后端产生，`src/lib/api-errors.ts` 映射文案，IPC 透传同一 code；Rust 不改写错误分类。

### 1.6 ViewAdapter

```ts
export interface ViewAdapter {
  readonly rendererKey: string
  load(ref: ContentRef): Promise<void>
  readContext(): ContextEnvelope[target] | null
  serializeState(): unknown
  restoreState(state: unknown): void
  isDirty(): boolean
  release(): void
}
```

`release()` 必须在 tab 关闭或换内容时确定性调用；`lib/workspace/**` 不得 import `pages`/`components`，React 注册表放 `components/workspace-host/registry.ts`。

## 2. 活动与观察

- `source_type` 固定为 `user_report` / `app_observed` / `imported_artifact` / `model_inference` 四值，不得新增第五个而不改本文件。
- `learning_observations` 必带：`activity_id`、`resource_ref`、`source_type`、`method`、`hint_used`、`occurred_at`、`observed_revision`、`dedupe_key`、`supersedes_id`（可空）。
- 修正通过追加 `supersedes` 链，不 UPDATE 原值。
- 旧 `answer_attempts` / `attempt_self_assessments` / `recall_submissions` **不复制**；通过 `ObservationRef` adapter 只读引用。
- 工具成功、页面停留、任务勾选不构成「已掌握」证据（计划 §5.3）。

### 2.1 工作区快照

```sql
workspace_snapshots(
  workspace_id TEXT PRIMARY KEY,
  revision INTEGER NOT NULL,
  schema_version INTEGER NOT NULL,
  payload_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
)
```

- 单窗口单 workspace；`workspaceId` 由后端在首次保存时生成，客户端不得自造。
- 保存必须带 `expectedRevision`；冲突返回 `REVISION_CONFLICT` 409，客户端保留本地布局并在 UI 上让用户选择。
- `payload_json` 只存布局、tab、尺寸、焦点与各 view 的 `serializeState()`；**不存领域正文**，也不存未保存的笔记正文。
- 坏快照或未知 `schema_version`：返回 `payload = null` + `resetRequired = true`，客户端只重置布局，不触碰领域数据。

API（W3 client，W1 落库）：
`GET /api/workspaces/{workspaceId}/snapshot`、`PUT /api/workspaces/{workspaceId}/snapshot`。

## 3. 迁移约定

1. 现有 `schema.sql` + `_migrate_existing_database` 幂等结构探测保留；不得重写既有补丁。
2. 新增 `schema_migrations(version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)`；现有结构在首次运行标记为 `0001_baseline`，不重放历史补丁。
3. 新迁移放 `backend/app/storage/migrations/`，命名 `NNNN_<snake_name>.py`，由 `database.py` 的注册列表按版本序执行。
4. 每个新步骤在**单个** `BEGIN IMMEDIATE` 内完成，提交前执行 `PRAGMA foreign_key_check`；失败回滚该步骤并上抛。
5. 读取路径不迁移、不回填；迁移只在 `init_app_state()` / IPC worker 启动时执行。
6. 新表 DDL 归 W1 写；领域 repository 文件归对应领域 Work（见 §4），W1 只提供活动/观察/外部记录与共享原语。
7. 本轮不启用 WAL，不改默认数据目录。

## 4. 文件所有权（精确）

| 范围 | 唯一编辑者 | 其他 Work 的方式 |
| --- | --- | --- |
| `backend/app/storage/schema.sql`、`database.py`、`migrations/**`、`activity_repository.py` | W1 | 提交迁移规范与表结构需求 |
| `backend/app/services/activity_service.py`、`backend/app/api/activities.py` | W1 | 调用其公开函数 |
| `backend/app/storage/repositories.py` | W1 协调 | 旧表规则变化须列出全部调用方 |
| `backend/app/api/router.py`、`main.py` 启动钩子 | W0 | 提交路由注册 patch |
| `backend/app/services/agent/**`、`backend/app/api/agent.py`、`backend/app/models/agent.py`、`backend/app/services/document_query_service.py` | W2 | 只经公开函数 |
| `backend/app/services/llm_*` 扩展、`backend/app/api/desktop_config.py`、`backend/app/models/desktop_config.py` | W2 | 不改既有 LLMProviderConfig 的 Key/endpoint/model 语义 |
| `frontend/src/lib/clients/agent.ts`、`frontend/src/lib/agent-runs.ts`、`frontend/src/components/agent/**` | W2 | 不改 api.ts / transport.ts / routes / AppShell |
| `frontend/src/lib/workspace/**`、`components/workspace-host/**` | W3 | 注册 ViewAdapter / renderer |
| `frontend/src/lib/api.ts`、`transport.ts`、`api-types.ts`、`desktop-api.ts` | W0 | 领域 client 放独立文件，提交 facade 注册项 |
| `frontend/src/routes/index.tsx`、`lib/routes.ts`、`components/layout/AppShell.tsx`、`TopNav.tsx`、`Sidebar.tsx` | W0 | 提交挂载点/route manifest 变更请求 |
| `frontend/src/pages/*`、`components/*`（笔记/目标/复习领域） | W4/W5/W6 | 跨域组件先报 W0 |
| `docs/**` canonical、`frontend/package.json`、`package-lock.json`、`backend/pyproject.toml`、`src-tauri/**` | W0 | 提交精确依赖/协议请求 |

## 5. 待授权依赖（未安装）

| 候选 | 用途 | 状态 |
| --- | --- | --- |
| CodeMirror 6 | 笔记编辑器 | 待 W0 依赖 ADR，未安装 |
| `pdfjs-dist` | PDF 原件视图 | 待定；本轮不做原件视图 |
| `@openuidev/react-lang` + `zod` | OpenUI 官方 renderer | 待定；本轮先自研 catalog |
| `deepseek-harness-sdk==0.2.1rc2`（含 `runtime-bin`） | Agent runtime | 2026-11-05 用户授权**隔离试验**；装在 worktree 内独立 venv，不进入仓库依赖与 lockfile，打包决策待实测 |

任何安装都必须由 W0 一次性提交精确版本、用途、替代方案与打包影响。
