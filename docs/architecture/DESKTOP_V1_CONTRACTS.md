# Desktop V1 共享契约（A 波次冻结）

> **状态：`SUPERSEDED`（2026-11-22 标注）。** 这是 2026-11-05 W0 波次的跨 Work 接口冻结件，实现已被 `main` 取代。
> **下述代码锚点有 5 处引用了已不存在的路径**（`backend/app/models/agent.py`、`frontend/src/lib/agent-runs.ts`、
> `app/storage/migrations/0012_artifacts.py`、`app/services/agent/tool_catalog.py` ×2）；再把它当契约使用前必须逐条重新对锚。
> 当前所有权看 [ARCHITECTURE_CONTRACT](../ARCHITECTURE_CONTRACT.md)，IPC 看 [DESKTOP_IPC_PROTOCOL](../DESKTOP_IPC_PROTOCOL.md)。
> 原文保留供追溯。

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

`RESOURCE_NOT_FOUND`、`SOURCE_UNAVAILABLE`、`REVISION_CONFLICT`、`STALE_CONTEXT`、`AUTHORIZATION_REQUIRED`、`AUTH_INVALID`、`MODEL_NOT_ENTITLED`（凭据被接受但该模型对它不可用：403/404 且上游 message 提到该模型）、`MODEL_NOT_CONFIGURED`、`PROVIDER_UNAVAILABLE`、`MODEL_CAPABILITY_UNSUPPORTED`、`IDEMPOTENCY_CONFLICT`、`RUN_INTERRUPTED`、`RUN_CANCELLED`、`MIGRATION_REQUIRED`、`MIGRATION_FAILED`、`TRANSCRIPT_PERSIST_FAILED`（run 终态与助手消息同事务提交失败：run 记 `failed`，不冒充 `completed`）、`CONVERSATION_BUSY`（同一对话已有活动 run）、`EMPTY_RESPONSE`（provider 没有返回任何文本：run 记 `failed`，不冒充 `completed`）。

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
3. 新迁移放 `backend/app/storage/migrations/`，命名 `NNNN_<snake_name>.py`，并在 `backend/app/storage/migrations/__init__.py` 的 `_load_registry()` 里追加导入；`database.py` 只是消费 `migrations.registered()` 按版本序执行，它本身没有注册列表。
4. 每个新步骤在**单个** `BEGIN IMMEDIATE` 内完成，提交前执行 `PRAGMA foreign_key_check`；失败回滚该步骤并上抛。
5. 读取路径不迁移、不回填；迁移只在 `init_app_state()` / IPC worker 启动时执行。
6. 新表 DDL 归 W1 写；领域 repository 文件归对应领域 Work（见 §4），W1 只提供活动/观察/外部记录与共享原语。
7. 可写连接启用 **WAL**（`get_connection` 设 `PRAGMA journal_mode = WAL`；#421：运行中轮询 run 状态
   间歇 500 `database is locked`）。journal mode 是数据库文件属性，写连接设一次即持久；只读连接
   `mode=ro` 不设任何 PRAGMA。不改默认数据目录。

8. **迁移账本加校验和**：`schema_migrations` 增加 `checksum TEXT`（可空）。新应用的迁移写入「迁移模块源码
   字节的 sha256」。已应用但 `checksum IS NULL` 的历史行，在引入该列的这次启动中**一次性回填**当前源码的
   校验和——此刻磁盘上的代码就是可信版本；不回填等于让既有安装永远得不到保护。
   checksum 基于源码字节，因此修改一条已应用的迁移（哪怕只改注释）会导致启动失败，这是**有意为之**：
   迁移一经应用即不可变。
9. **启动时校验账本**：已应用且 checksum 非空的行，必须与注册表中该版本的当前校验和一致；注册表里找不到
   某个已应用版本，同样视为不一致。不一致时**拒绝启动**，错误要可诊断（列出 version、记录值、当前值），
   **不自动修复、不静默重放、不自动清账本**。回填是唯一允许的自动写入，且只发生在 `checksum IS NULL` 时。
10. **`busy_timeout`**：通过 `sqlite3.connect(..., timeout=5.0)` 的**连接参数**设置，不发送
    `PRAGMA busy_timeout`。原因：读路径有测试用 authorizer 断言「只发 SELECT/READ/FUNCTION/TRANSACTION」，
    任何 PRAGMA 都会被拒绝；而忙等是连接属性，用参数设置既生效又让读路径保持零 PRAGMA。
    可写与只读连接都在构造处设置，不散落到各 repository。journal mode 只在可写连接工厂设定，
    只读连接保持零 PRAGMA（第 7 条）。

11. 本轮改动范围：`backend/app/storage/database.py`、`backend/app/storage/schema.sql`、
`backend/app/storage/migrations/__init__.py` 与其测试。不新增错误码；启动失败沿用既有启动错误通道。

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

## 6. 教学 artifact（2026-11-06 增补，W0）

`artifact.create` 工具、`artifact_ready` 事件和前端 OpenUI 渲染器都已经存在，缺的只是
存储与读取。本节只补这一段，不改 §1 的 `ContentRef`：`lesson` / `openui` 两个成员保持原样。

### 6.1 表结构（迁移 `0012_artifacts`，W1 写）

```sql
CREATE TABLE artifacts (
    id              TEXT PRIMARY KEY,
    kind            TEXT NOT NULL CHECK (kind IN ('openui','lesson')),
    title           TEXT NOT NULL,
    renderer_kind   TEXT NOT NULL,
    schema_version  INTEGER NOT NULL,
    catalog_version INTEGER NOT NULL,
    raw             TEXT NOT NULL,
    document_json   TEXT NOT NULL,
    sources_json    TEXT NOT NULL DEFAULT '[]',
    ephemeral       INTEGER NOT NULL DEFAULT 0 CHECK (ephemeral IN (0,1)),
    revision        INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
    run_id          TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX idx_artifacts_run_id ON artifacts(run_id);
```

规则：

- `id` 是领域稳定 ID，形如 `art_<32 hex>`；禁止文件路径、URL 或 paneId。
- `document_json` 存组件树原样（不在这里做白名单校验），`raw` 存模型原文；校验与降级由前端
  `decodeOpenUIArtifact` 负责，后端不伪装成「已验证」。
- `revision` 从 1 开始。本切片**不提供 `update_artifact`**：一次创建写一次，之后只读。
- `ephemeral=1` 是计划 §6.4 的临时教学标记，本切片只存标记，不实现清理策略。
- 只有 SQLite 单库写入，不涉及 §6 的跨资源（库 + 文件）顺序规则。

### 6.2 HTTP（W3 写，W0 注册路由）

```
GET /api/artifacts/{artifactId}
```

- 200：`ArtifactView`（camelCase）：

```json
{
  "artifactId": "art_…",
  "kind": "openui",
  "title": "教我二分查找",
  "rendererKind": "openui",
  "schemaVersion": 1,
  "catalogVersion": 1,
  "raw": "…模型原文…",
  "document": { "…": "模型给的组件树；形状由 validateOpenUIDocument 决定，后端原样存储与返回" },
  "sources": [],
  "ephemeral": false,
  "revision": 1,
  "runId": "run_…",
  "createdAt": "2026-11-06T01:00:00+00:00",
  "updatedAt": "2026-11-06T01:00:00+00:00"
}
```

- 404：`RESOURCE_NOT_FOUND`。
- 响应必须能被前端 `decodeOpenUIArtifact` 直接解码：`artifactId` / `revision` 存在且合法，
  `schemaVersion` 与 `catalogVersion` 由创建时写入，不能在后端悄悄改写。
- 只读接口：GET 不打开可写连接（§6 读取路径不写库）。
- 后端**不定义、不解构、不改写** `document` 的内部结构：它的合法性、白名单与降级由前端 `validateOpenUIDocument` / `decodeOpenUIArtifact` 负责。后端只保证字段原样往返。

### 6.3 Application 服务（W3 写）

`backend/app/services/artifact_service.py`

- `create_artifact(*, kind, title, document, raw, sources, catalog_version, schema_version, run_id=None, ephemeral=False) -> ArtifactView`
- `get_artifact(artifact_id) -> ArtifactView`，缺失抛 `RESOURCE_NOT_FOUND`。

两者都只经 `artifact_repository.py` 访问 SQLite（API 层不写 SQL、不自持事务）。

### 6.4 工具（W2 写）

`artifact.create` 从「声明但不可用」改为真实处理，`input_schema` 不变：

```json
{ "title": "string", "blocks": "array<object>", "kind": "openui|lesson（可选，默认 openui）",
  "sources": "ContentRef[]（可选）", "ephemeral": "boolean（可选）" }
```

- 仍走 `ActionDispatcher` 的既有顺序：run 活跃 → 工具可用 → 幂等键 → 授权 → revision → 执行。
- 成功返回真实 `resourceIds=[artifactId]` 与 `revisions={artifactId: 1}`，不得返回「已完成」而没有 id。
- `raw` 由 `JSON.stringify(blocks)` 生成；本切片没有独立原文通道，不得声称保存了模型原文之外的校验结果。
- 失败沿用既有领域码，不新增错误码。
- **`blocks` / `kind` / `sources` / `ephemeral` 的形状只在 schema 声明一次**（#503）：执行边拒绝的
  就是上面这段 `input_schema`，`artifacts.py` 的 handler 不再各自复查一遍。需要新增形状约束时改
  声明并同时给 `tools/spec.py` 的 `SCHEMA_KEYWORDS` 补上对应关键字，否则约束无人执行。
  `questionId` 是例外（非空且去除首尾空白的 id 长度上限）：gate 没有 `pattern`，`maxLength`
  量的是未 trim 的原文，不是同一条规则，因此这个检查留在 handler。

### 6.5 事件（W2 写）

`artifact_ready` 的 payload 固定为：

```json
{ "artifactId": "art_…", "kind": "openui", "rendererKind": "openui", "title": "…", "revision": 1 }
```

前端据此打开 `{ kind: 'openui', id: artifactId }` 的标签；打开内容仍然经 §6.2 读取。

### 6.6 前端（W3 写，W0 加 facade 导出）

- `frontend/src/lib/clients/artifacts.ts`：`getArtifact(artifactId): Promise<ArtifactView>`，经 `Transport` 发请求，不自己 fetch。
- `frontend/src/components/layout/workspace-registry.ts`：`resolveArtifact` 改为调用 `getArtifact`；
  `onSubmit` 本轮**仍然明确拒绝**（Attempt 提交不在本切片）。
- `api.ts` 的再导出由 W0 加，W3 不直接改 `api.ts`。

### 6.7 所有权（对 §4 表的增补）

| 范围 | 唯一编辑者 |
| --- | --- |
| `backend/app/storage/migrations/0012_artifacts.py` | W1 |
| `backend/app/storage/artifact_repository.py`、`backend/app/services/artifact_service.py`、`backend/app/api/artifacts.py` | W3 |
| `backend/app/services/agent/**` 中 `artifact.create` 处理与 `artifact_ready` 事件 | W2 |
| `frontend/src/lib/clients/artifacts.ts`、`frontend/src/components/layout/workspace-registry.ts` | W3 |
| `backend/app/api/router.py`、`frontend/src/lib/api.ts` | W0 |

合并顺序：W1（表）→ W3（领域与前端）→ W2（工具，依赖 `artifact_service` 的公开函数）。W2 可先按本节接口并行开发，合并前以 W3 的实际签名为准。

### 6.8 交互练习的判定与复习跟进（2026-11-16 增补，Worker-1）

`POST /api/artifacts/{artifactId}/submissions` 除了写 `learning_observations`
（`app_observed`），还返回本次反馈 `feedback`，并只经既有入口写入下游事实：

- **绑定**：`artifacts.practice_question_id`（迁移 `0018`，可空）。`artifact.create`
  接受可选 `questionId`；未绑定的卡片仍然合法，只是不能声明任何一道题上的盲区。
- **选项绑定**：`artifacts.practice_choice_json`（迁移 `0019`，可空）。卡片的选项集合
  由 `artifact_service` 在创建时从 Question 行推导并写入，形状只有
  `{"interactionMode", "options": [{"key", "text"}]}`，**不含任何答案信息**；前端
  `decodePracticeChoice` 校验后按它渲染选项。后端不解构 `document_json`（§6.2），
  因此“这个 key 对应卡片上的第几项”由渲染层保证：绑定存在时，渲染的就是绑定里的
  选项，文档里同名组件的 `options` 不参与判定。没有可用闭合选项集合的题目
  （文字题、缺行、畸形旧行）存 `NULL`，卡片仍合法，只是没有可验证的选项集合。
- **判定**：`answer_service.submit_answer`。不在这里复判，分两种提交形状：
  - `short-answer` 使用回答文本，按题目文字判定合同打分；
  - `choice` 只使用**题目 option key**（`answer.selectedOptionKeys`）。`answer.text`
    里的自由文本不是选项集合的成员，`optionIndex/optionIndices` 又依赖服务端没渲染过的
    顺序，两者都**不作为判定依据**（只作为观察记录）。answer service 用 Question 行
    重新推导闭合选项集合（`app/models/choice_criterion.py`），并按 key 集合比较：
    完全相等为 `correct`，漏选或多选都是 `wrong`（失败证据），不产生“部分正确”。
  - 拒绝而不猜：卡片绑定与题目当前选项不一致 → `unknown` +
    `practice_binding_does_not_match_question`；没有绑定却提交 key、key 不属于绑定、
    单选提交多个 key → 显式 `INVALID_OBSERVATION`（422）。题目没有文字判定合同时结果
    是 `unknown`，`unknown` 不产生弱点。
  - **已知边界**：后端不解析组件树，因此无法验证“这张卡确实渲染了这些 key”；能验证的是
    key 属于绑定题目选项、数量符合题型、绑定与题目当前选项一致。练习卡若含 0 个或多个
    `choice` 组件，前端给出降级说明且不提交 key（服务端因此不判定）。
- **弱点**：失败判定（`wrong`/`partial`）经既有性能弱点路径写入，`weakness_items.evidence_type`
  （迁移 `0019`，可空）在写入时明确记下这条弱点是 `failed_criterion` 还是
  `hint_dependency`；在此之前的行保持 `NULL`，读取方按历史语句规则兼容，不做回填。
  `hintUsed=true`
  且未产生失败弱点时，由 `answer_service.record_hint_dependency_weakness_in_connection`
  写独立的「提示依赖」弱点（不改写 Attempt 的表现结果）。该题**已有失败弱点**时，
  原 `missing_point` / `error_reason` / `attempt_id` 一律保留，只把 `review_status`
  置回 `pending`，返回 `evidence="preserved_failed_criterion"`。没有可比较文字的提交
  （只带 optionIndex）走 `answer_service.record_hint_only_evidence`：写一条
  `result="unknown"`、`criterionApplicable=false` 的 Attempt 作为提示证据的引用，
  绝不伪造判定。`review_tasks` 不写入。
- **复习排期**：`review_session_service` 的 `review_sessions` + `review_schedules`
  （`scope_kind=concept`，`conceptId` 为 `practice:<questionId>` 或 `openui:<artifactId>`）。
  `due_at` 恒为 `null`（未指定日期），不引入 FSRS。
- **幂等**：观察去重键、作答幂等键、复习会话幂等键与响应/排期去重键都由
  `artifact + revision + component` 推导；重试返回同一条观察、同一个 Attempt、同一个弱点、
  同一个复习会话与同一条排期。复习域拒绝或并发插入冲突不使提交失败——观察已提交，
  拒绝原因写进 `feedback.notes`，重试可恢复。

## 7. 剩余写工具：第一批（2026-11-06 增补，W0）

范围只到 `note.create`、`note.patch`、`note.link`、`activity.record_external`。
`goal.*`、`plan.*`、`review.record_attempt` 另起一节，不随本批授权。

### 7.1 通用规则

1. 写工具只能由 `tool_catalog._WRITE_IMPLEMENTATIONS` 接通，经 `ActionDispatcher` 既有顺序执行；
   MCP stdio 路径一律拒绝（`mcp_stdio.is_write_tool`；该路径已于 2026-11-15 移除，见 `docs/DECISIONS.md`，规则对任何新传输仍适用）。
2. **幂等键只有一个来源**：`command.idempotency_key`。领域层已有 `idempotency_key` / `dedupe_key`
   参数时，用同一个值传下去，不要在工具层另造键。
3. 成功必须返回领域写入后的**真实 id 与 revision**；「已完成但没有 id」是缺陷，不是风格问题。
4. 本批**不新增事件类型**。`tool_result` 已经让 UI 知道结果；只有产生可独立打开的产物
   （`artifact_ready`）才需要额外事件。
5. 不新增错误码。领域错误原样上报；参数形状错误沿用 `MODEL_CAPABILITY_UNSUPPORTED`
   且 `reason=invalid_arguments`。
6. 工具层只校验「参数形状 + 本层能判定的约束」，领域服务已有的校验不重复实现。

### 7.2 `note.create`

- `title` / `body` 必填，`body` 映射到领域参数 `body_markdown`。
- `goalIds` → **拒绝**（`invalid_arguments`，`field=goalIds`，`rule=additionalProperties`）。
  `create_note` 没有目标关联参数，静默丢弃会让调用方以为关联成功。schema 从 #479 起就不声明
  该键，执行边按 `additionalProperties` 拒绝任何 `goalIds`（空数组同样拒绝）；#503 删掉了 handler
  里的 `_reject_goal_ids`，因为那道 gate 让它在任何入口都收不到输入——规则现在只有 schema 一份。
- 成功返回 `resource_ids=[noteId]`、`revisions={noteId: revision}`。

### 7.3 `note.patch`

- `patch` 只接受 `title` / `body` 两个键，其他键 → 拒绝（`invalid_arguments`，
  `field=patch.<key>`，`rule=additionalProperties`）。白名单的唯一所有者是声明的 `patch`
  schema（`additionalProperties: false` + `minProperties: 1`）；#503 删掉了 handler 里的键白名单与
  `patch` / `patch.title` 的类型检查。
- `expectedRevision` 是正整数：由 schema 的 `"type": "integer", "minimum": 1` 与执行边保证，handler
  不再复查（bool 由 gate 按 JSON 语义当作非整数拒绝）。
- 映射到 `note_service.update_note(expected_revision=expectedRevision, ...)`；
  版本冲突由领域抛既有码，工具层不改写、不吞掉。
- 仍留在 handler 的两条（schema 表达不了）：`noteId` 非空白（`minLength: 1` 会放过一串空格，gate
  没有 `pattern`），以及 Native 提案路径的 `(noteId, expectedRevision)` 必须等于该 run 服务端认证的
  绑定（`learningContext.stamp`）。后者不是参数规则，是作用域规则。
- 成功返回最新的 `revision`。

### 7.4 `note.link`

**本轮保持不可用。** `note_links` 的唯一写入者是 `note_service._sync_note_links`——链接由正文里的
`[[wikilink]]` 推导。直接插链会成为第二个写入者，违反不变量 6（同一业务规则只有一个所有者）。

若产品需要「显式建链」，先决定链接是「由正文推导」还是「显式登记」，写 ADR 后再改；
不得在本轮用工具层绕过推导。

### 7.5 `activity.record_external`

- `verbatim` 原样进入 `raw_text`，保留学习者自己的话。
- `occurredAt` 只接受 `YYYY-MM-DD`；其他格式拒绝（`invalid_arguments`）。**这条留在 handler**：gate
  的 `SCHEMA_KEYWORDS` 没有 `pattern`，而 `occurredAt` 的真伪（该日是否存在）本来就是领域的事。
  该拒绝的 `detail` 只有 `reason` / `field` / `message` / `fix`，不带 `rule`——这正是它和 schema 拒绝的区别。
- `durationMinutes` 放进领域参数 `parsed`；正整数由 schema 的 `"type": "integer", "minimum": 1`
  与执行边保证，#503 删掉了 handler 里的 `optional_positive_int`。
- 去重键：`command.idempotency_key` → 领域参数 `dedupe_key`。
- `user_report` 标记与「未经验证」语义由领域负责；工具层不得声称已核验。

### 7.6 所有权

本批仍只由 W2 改 `backend/app/services/agent/**` 与其测试；本节由 W0 维护。

### 7.7 参数形状检查的唯一所有者（2026-12-06 增补，#503）

同一条参数规则只能有一份（§5 第 2 条）：声明在 `input_schema` 里、由执行边的
`validate_tool_arguments` 执行（`dispatch` / `execute_live_proposal` / `complete_native_proposal` /
`execute_read` / MCP transport 五处都调它）。handler 不再各写一份同义检查。

- **错误码不变**：被删掉的每一处检查都抛 `ToolNotAllowed` + `reason=invalid_arguments`，与 gate 相同，
  因此 `code` / `reason` 都没有变化；改动只在 `detail` 的形状：
  - `argument` 变成精确路径：`patch` → `patch.folderId`；`blocks` → `blocks[0]`；
  - 新增 `rule` / `message` / `nextStep`（gate 独有，handler 的拒绝从不带 `rule`）；
  - 删掉了 `keys`（handler 曾一次性列出所有非法键），改成只报第一个违规键。
  - #762 把 `argument` / `nextStep` 定名为 `field` / `fix`，并在**每个** handler 拒绝里都补齐：
    被拒调用必须说出改哪个参数、怎么改，否则模型只能原样重试（`long` 场景 7 次调用被拒 3 次）。
    嵌套参数的精确路径由工具层拼（`practiceQuestion.stem`）：写入口只说它判的是哪一部分（
    `LearnerTextContractError.field` / `CoachQuestionRefused.field`），不认工具参数的名字。
    领域拒绝（`domain_refusal_detail`）只有 `fix`，没有 `field`。
  前端不按这些值分支：`frontend/src/lib/agent/tool-actions.ts` 只按 `error.message` → `error.code`
  → `error.reason` 的顺序取一条可显示文案，`frontend/src` 里没有 `invalid_arguments` / `note_error` /
  `activity_error` 的字面量。消费方只有后端测试。
- **能进 schema 的必须进 schema**（`additionalProperties` / `enum` / `maximum` / `minimum` /
  `maxLength` / `minItems` / `minProperties` / `required` / `type` 与嵌套）。
- **schema 表达不了的留在 handler**，并在代码里写明为什么：非空白字符串（没有 `pattern`）、
  `occurredAt` 的日历形状、`questionId` 的去空白长度上限、以及一切作用域绑定。

## 8. agent 工具模块结构（2026-11-06 增补，W0）

`backend/app/services/agent/tool_catalog.py` 已 961 行，装着类型定义、读工具、写工具声明、写实现与目录构建五类职责，
且所有新工具只能往同一个文件里加。这既不可维护，也堵死了「允许工具组合」这条路——插件本质就是「一个模块提供一批工具规格」，
而当前结构里没有「模块」这个东西。

### 8.1 目标结构

```
backend/app/services/agent/tools/
  __init__.py     # 只导出公共类型与 build_default_catalog
  spec.py         # ToolGroup / ToolRisk / ToolSpec / ToolResult / ToolContext / CommittedEvent / 错误类（无 handler）
  reads.py        # 只读工具
  artifacts.py    # artifact.create 与其 on_commit
  notes.py        # note.create / note.patch / note.link 的声明
  goals.py        # goal.create / plan.propose / plan.apply 的声明
  activity.py     # activity.record_external
  review.py       # review 相关工具
  catalog.py      # ToolCatalog 与 build_default_catalog()：只做汇总，不含任何 handler
```

### 8.2 扩展缝（插件的第一块基石）

- 每个工具模块暴露一个统一的注册入口（形如 `register(catalog)` 或 `SPECS` 元组，二选一，全仓一致）。
- `build_default_catalog()` 等价于 `build_catalog(DEFAULT_MODULES)`；`DEFAULT_MODULES` 是模块元组。
- **新增一个工具 = 新增一个模块并加入 `DEFAULT_MODULES`**，不得在既有模块里继续堆。
- 这一层只解决「工具从哪来」。插件的**加载、清单、权限隔离、可信度分级**不在本节范围内，
  仍按 `docs/PRODUCT_EVOLUTION_PLAN.md` C02/C03「单独评估」。

### 8.3 约束

1. **行为不变**：注册顺序、工具的可用性语义（`depends_on` / `unavailable_reason` / `available`）、
   错误码、事件（`artifact_ready` 的 payload 与发送时机）都不得改变。
2. **不留兼容 shim**：删除 `backend/app/services/agent/tool_catalog.py`，所有引用改到新路径。
   两个入口就是两个所有者。
3. 既有测试**除 import 行外不得修改**；测试仍然全部通过是这次重构的验收标准。
4. 单个模块超过约 250 行或承担两类以上职责时，必须再拆。
5. 新增依赖不允许。

## 9. 剩余写工具：第二批（goals，2026-11-06 增补，W0）

### 9.1 范围与排除

本批只接 `goal.create`、`plan.propose`、`plan.apply`。

**`review.record_attempt` 不在本批**：它最终要落到 ReviewTask 的形态上，而 R1-005（ReviewTask 双形状）在
`docs/architecture/R1_BACKLOG.yaml` 中仍为 `BLOCKED`，产品语义未定。工具层不得替产品决定这条语义，
因此它继续保持「声明但不可用」，直到 R1-005 解冻。

### 9.2 `goal.create`

工具参数与领域参数的三处对不上，按下表映射（这是本节的**决定**，不是建议）：

| 工具参数 | 领域参数 | 说明 |
| --- | --- | --- |
| `title`（**改为必填**） | `name` | 领域要求非空名称；工具原来把它写成可选，等于允许创建一个没有名字的目标 |
| `intent` | `description` | 学习者原话原样存，不改写、不总结 |
| `targetDate`（可选） | `deadline` | 只接受 `YYYY-MM-DD` |
| 新增可选 `kind` | `goal_kind` | 枚举 `exam` / `project` / `open_learning`，**默认 `open_learning`**；缺省不得猜成考试或作品 |

- 成功返回 `resource_ids=[goalId]`、`revisions={goalId: 1}`——这里的 1 是目标的 `intent_version.version_no`，
  创建后本工具不再改动它。

### 9.3 `plan.propose`

- 它写的是**提案**，不是计划本身（领域：`propose_plan` 只落一条 revision，目标内容不变）。
  因此 `risk=PROPOSE`、`requires_grant=False` 保持现状。
- 工具参数新增**可选** `title`，缺省取该目标当前的名称；不必要的提问应由模型自己决定，而不是由工具强制。
- `tasks` 原样传给领域的 `tasks`。
- 成功返回 `resource_ids=[proposalId]`（即 `plan_revision_*` 的 id），`revisions` 为空——提案不是目标的版本。

### 9.4 `plan.apply`

- 工具参数里的 `expectedRevision` **删除**。领域 `accept_plan` 没有这个约束，保留一个被忽略的字段，
  会让调用方以为并发冲突会被拦住，而实际不会。
- `proposalId` → 领域的 `proposal_revision_id`。
- 重复采纳：领域返回 `already_applied` 并给出它已经变成的那条 revision，工具**原样返回同一条**，
  不报错、不新建。

### 9.5 通用

- 幂等键仍只有一个来源：`command.idempotency_key`。
- 不新增错误码；领域码原样上报。
- 本批不发事件。

### 9.6 所有权

仅由 W2 改 `backend/app/services/agent/tools/goals.py`（必要时 `spec.py` 的共享参数校验）与其测试。
API、领域服务、前端、迁移均不改。

## 10. 目标完成确认（2026-11-07 增补，C2-A2-M0013）

本表存在的原因：`goal_lifecycle_events` 能回答"何时完成"，不能回答"当时生效的是哪一版完成条件"——
它没有承载版本的列，单列 FK 挡不住跨目标引用，秒级时间戳在同一秒内"完成→改条件"时会并列，
`note` 是自由文本且 append-only 不可更正。完整证明见
[`GOAL_COMPLETION_CONFIRMATION_PROOF.md`](GOAL_COMPLETION_CONFIRMATION_PROOF.md)（结论 `PROOF_INSUFFICIENT`）。

### 10.1 表结构（迁移 `0013_goal_completion_confirmations`）

DDL（`backend/app/storage/migrations/m0013_goal_completion_confirmations.py`）：

```sql
CREATE TABLE IF NOT EXISTS goal_completion_confirmations (
  id TEXT PRIMARY KEY NOT NULL,                 -- goal_confirmation_<32 hex>
  goal_id TEXT NOT NULL,
  confirmation_no INTEGER NOT NULL              -- 每目标 1..N，决定"最新"
    CHECK(typeof(confirmation_no) = 'integer' AND confirmation_no > 0),
  intent_version_id TEXT NOT NULL,              -- 确认时被视为"当前"的意图版本
  confirmed_at TEXT NOT NULL,                   -- 用户按完成的挂钟时间，仅作记录
  created_at TEXT NOT NULL,
  UNIQUE(goal_id, confirmation_no),             -- 排序键
  UNIQUE(goal_id, intent_version_id),           -- 同一版本的重复确认是冲突
  FOREIGN KEY(intent_version_id, goal_id)
    REFERENCES goal_intent_versions(id, goal_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  FOREIGN KEY(goal_id) REFERENCES goals(id)
    ON DELETE RESTRICT ON UPDATE RESTRICT
)
```

触发器：`goal_completion_confirmations_no_update` / `_no_delete`（append-only）、
`goal_completion_confirmations_insert_guard`（id 不重复 + `confirmation_no` 必须是该目标的下一个号）。

| 规则 | 由谁保证 |
| --- | --- |
| 版本必须存在且属于同一目标 | 复合 FK；父键是 `m0005` 已声明的 `UNIQUE(id, goal_id)` |
| "最新确认" = `MAX(confirmation_no)` | 数字列 + 唯一约束；`confirmed_at` 不参与排序或比较 |
| 历史不可改写 | 两个 append-only 触发器 |
| 迁移不回填 | 步骤只 `CREATE ... IF NOT EXISTS`，不写任何行 |

### 10.2 写入点

**两个**写入点，职责边界固定（ADR 2026-11-08 方案 A）：

| 写入点 | 负责 | 不负责 |
| --- | --- | --- |
| `goal_intent_service.change_lifecycle` | 状态**确实转换**为 `completed` 时的首次确认：在同一个 `BEGIN IMMEDIATE` 内用事务内 `current_intent_version` 的 id 写一行 | 重复完成（`completed → completed`）、事后确认 |
| `goal_intent_service.confirm_completion`（`POST /api/goals/{goal_id}/completion-confirmation`） | 用户**显式追加**一次确认：绑定事务内当前最新 intent version，`confirmation_no = MAX + 1` | 任何状态转换；不写 lifecycle event |

两者共享同一确认决策规则与同一存储原语（`insert_completion_confirmation` / `next_confirmation_no` /
`latest_completion_confirmation` / `find_completion_confirmation`）。`change_lifecycle` 的 `UNCHANGED` 分支
原样保留：重复完成不写第二行；之后 `update_goal` 追加意图版本不改写、不补写旧确认。目标没有任何
intent version（仅严格模型目标）时完成动作照常成功、写 0 行，显式确认端点则返回 422 且**不**新建版本。

`lifecycleStatus`、`LIFECYCLE_STATUSES`、`ALLOWED_LIFECYCLE_TRANSITIONS`、`event_kind` 枚举均未因本表改动。

### 10.3 响应字段 `completionConfirmation`

`GET /api/goals/{id}` 与 `GET /api/goals`（列表投影）各新增一个 additive 字段，既有字段不变：

```json
"completionConfirmation": {
  "intentVersionId": "goal_intent_…",
  "confirmedAt": "2026-11-07T00:00:00+00:00",
  "status": "confirmed"
}
```

`status` 只有三态，全部在读取时计算、不落库：

| 值 | 条件 | 字段取值 |
| --- | --- | --- |
| `unknown` | 没有任何确认行：尚未完成，或 0013 之前完成的历史数据 | `intentVersionId` / `confirmedAt` 为 `null` |
| `confirmed` | 最新确认的版本 == 当前最新 intent version | 均为确认行的值 |
| `reconfirm_required` | 有确认行，但当前最新 intent version 已不是被确认的那一版 | 均为确认行的值 |

**`unknown` 是承诺，不是待办**：历史 `completed` 目标不回填、不推断。当时的版本在现有结构里不可证明
（见证明文档 §3），伪造一条用户断言又无法更正。

**重新确认动作已提供 HTTP 端点**（ADR 2026-11-08 方案 A，已批准）：

```
POST /api/goals/{goal_id}/completion-confirmation
body: { "expectedIntentVersionNo": int,      // 必填；缺失 → 422 INVALID_COMPLETION_CONFIRMATION，不写行
        "expectedConfirmationNo": int }     // 可选；给了就在追加前校验当前 MAX(confirmation_no)
→ 200 { "status": "applied" | "already_confirmed",
        "confirmation": { id, goalId, confirmationNo, intentVersionId, confirmedAt, createdAt },
        "goal": { …与 GET /api/goals/{id} 相同的 Detail } }
```

判定顺序在**一个** `BEGIN IMMEDIATE` 内固定，不得颠倒：目标存在（404）→ 生命周期为 `completed`（422）→
请求的 `expectedIntentVersionNo` 是否**已有**确认行（有则 200 `already_confirmed` 并跳过后面两项前置校验，
这是重放身份判定）→ 该版本 == 事务内当前最新 intent version（否则 409 `REVISION_CONFLICT`）→
`expectedConfirmationNo`（若给出）== 当前 `MAX(confirmation_no)`（否则 409）→ 追加 `MAX + 1`。
错误码复用既有：`RESOURCE_NOT_FOUND` 404 / `REVISION_CONFLICT` 409 /
`INVALID_LIFECYCLE_TRANSITION` 422（非 `completed`，或无 intent version）/ `INVALID_COMPLETION_CONFIRMATION` 422。

- 幂等：同目标 + 同 intent version 重复请求不新增行，返回首次那一行（`confirmationNo` / `confirmedAt` 一致）；
  正常路径靠事务内显式读，不靠捕获唯一约束异常。响应丢失后的原样重试（含已过期的 `expectedConfirmationNo`）
  仍是 200 `already_confirmed`。
- `unknown`（零确认行，含 0013 之前完成的历史目标）**允许显式首次确认**：`confirmation_no = 1`、绑定当前
  最新版本、`confirmed_at` = 现在。这是新发生的用户断言，不是回填，也不改写旧完成时间（旧时间仍在
  lifecycle event 里）。读取与迁移路径仍然永不写确认行。
- 无 intent version 的严格模型目标：422、不写行、不新建版本。
- 只有 `UNIQUE(goal_id, intent_version_id)` 冲突且事务内重读到该行、目标仍合格时才允许翻 `already_confirmed`；
  `UNIQUE(goal_id, confirmation_no)`、复合 FK、`CHECK`、主键失败一律回滚并按 500 报出并记录。
- `reconfirm_required` **不阻断** `completed → archived`（维持现状，独立决定才可改变）。

### 10.4 所有权

存储原语在 `app/storage/goal_intent_repository.py`（`insert_completion_confirmation`、
`next_confirmation_no`、`latest_completion_confirmation`、`find_completion_confirmation`——最后一个是
"这一版是否已被确认"的身份查询，`latest_*` 只回答"哪一版最新"）；决策与派生投影在
`app/services/goal_intent_service.py`（`change_lifecycle` 的首次确认与 `confirm_completion` 的显式追加）。
API 层只做「校验入参 → 调用 Application → 映射错误码」：`app/api/goals.py` 新增
`POST /api/goals/{goal_id}/completion-confirmation`，其余路由未变。前端「重新确认」按钮已随前端批次落地：`components/goals/CompletionConfirmationNotice.tsx` 只在 `reconfirm_required` 渲染动作（`unknown` / `confirmed` 无按钮也无禁用占位），请求与状态由 `pages/GoalsPage.tsx` 拥有——先读 Detail 取 `intent.versionNo`、再以 `expectedIntentVersionNo` 提交，409 保持 pending 并重读。
