# ARCHITECTURE CONTRACT

> 状态：ACTIVE（Engineering Harness V1）。日期：2026-11-03。基线：`chore/r1-integration-v1` @ `dd830c5`。
> 本文件是**模块所有权、依赖方向、复用规则、状态/事务规则、Desktop IPC 边界**的唯一规范来源。
> 新增代码与评审都对照本文件。

## 1. 这份合同是什么 / 不是什么

**是什么**：一份「谁拥有什么、谁可以改、改动放在哪」的判定表；规则逐条指向当前 HEAD 上的真实路径。
它描述现状约束 + 对新增代码的约束，不描述尚未存在的抽象。§4 把「与目标不符的现状」分成**已登记例外**、
**未清偿债务**、**已复核项**三类，处理方式不同，不能混为一谈。

**不是什么**——下列主题各有唯一来源，本文件不复制：

| 主题 | 唯一来源 |
| --- | --- |
| 静态门禁规则 G1/G2/G3/G6/G8/G9/G10、基线格式、key 粒度、检测边界 | [`ARCHITECTURE_GATE.md`](ARCHITECTURE_GATE.md) |
| 改动面 → 必需验证 | [`TEST_GATE.md`](TEST_GATE.md) |
| 分支、PR、合并、破坏性操作 | [`GIT_WORKFLOW.md`](GIT_WORKFLOW.md) |
| 任务状态、授权矩阵、停止条件、并行判定 | [`architecture/R1_EXECUTION_CHARTER.md`](architecture/R1_EXECUTION_CHARTER.md)、`architecture/R1_BACKLOG.yaml` |
| 学习语义、产品范围、已定决策 | `LEARNING_MODEL_V1.md`、`CURRENT_PRODUCT_SCOPE.md`、`DECISIONS.md` |

**不定义产品语义**。`R1-005`（ReviewTask 双形状）与 `R1-014`（failed 资料是否接管会话）在 BACKLOG 中为 `BLOCKED`；
本合同只记录二者的代码现状，不为它们下结论。

## 2. 模块所有权表

「谁可以改」= 该模块的状态与规则只能由列出的所有者写入；其它模块必须经由「公共接口」列的入口。

### 2.1 后端

| 模块 | 职责 | 拥有的数据/状态 | 公共接口 | 路径 |
| --- | --- | --- | --- | --- |
| API 边界 | HTTP 契约、请求/响应模型、错误码 → 状态码、端点选连接 | 不拥有业务状态；拥有 API 形状（多写入口复核见 §4.6.1） | `api_router` | `app/api/`（7 个域模块 + `routes/mock.py` + `router.py`） |
| 文档摄取与解析 | 上传解析、chunk、sidecar 发布、重处理 | `documents`/`pages`/`chunks` 的写入**经由** storage 原语；sidecar 文件布局。**`documents` 多写入口**（复核见 §4.6.1） | `process_document`、`reprocess_document`、`ingest_parsed_document`、`replace_document_content` | `app/services/document_processor.py`、`document_ingestion.py`、`document_parsers.py`、`text_chunker.py`、`pdf_parser.py` |
| 题目与作答 | 生成/保存题目、作答写 Attempt、产生 Weakness | 「失败作答产生 WeaknessItem」规则；**`weakness_items` 多写入口**（复核见 §4.6.1） | `submit_answer`、`submit_answer_in_connection`、`save_questions*`、`generate_*` | `app/services/answer_service.py`、`question_service.py`、`question_llm_service.py`、`instrument_objective_service.py` |
| Review 域 | ReviewTask 创建/重开**决策**、启动 reconcile | `review_tasks` 的状态语义与创建时机；**`review_tasks` 多写入口**（复核见 §4.6.1） | `sync_review_task_evidence_in_connection`、`reconcile_decision`、`reconcile_*_review_tasks` | `app/services/review_task_service.py` |
| E2 验证 | 验证题交付与提交、验证历史 | `review_validation_attempts` 与任务验证列的转换；也更新 `weakness_items` 与 `review_tasks` | `get_review_validation_question`、`submit_review_validation` | `app/services/review_validation_service.py` |
| 无 Key 回忆 | 来源绑定回忆、自检与历史只读、回忆型任务 | `recall_submissions`、`attempt_self_assessments`；回忆型 `review_tasks`（`weakness_item_id IS NULL`） | `get_recall`、`submit_recall`、`save_self_check`、`start_review`、`list_history`、`get_attempt` | `app/services/recall_service.py` |
| 学习语义层 | 证据解释/聚合、确定性策略、决策轨迹、回路投影、Goal/Objective 版本 | 冻结快照的**读**语义；不写学习者状态 | `interpret_attempt`、`aggregate_evidence`、`evaluate_policy`、`read_learning_loop_projection`、`create_*_version` | `app/services/evidence_interpretation_service.py`、`evidence_aggregation_service.py`、`deterministic_policy_service.py`、`decision_trace_service.py`、`learning_loop_projection_service.py`、`goal_objective_service.py`、`retrieval_contract.py` |
| 阅读与来源追溯 | 学习单元正文装配、来源可定位校验 | 无自有持久状态（只读） | `read_learning_unit`、`get_chunk_sources` | `app/services/document_reading.py`、`source_traceability.py` |
| 桌面配置与凭据 | 配置读写、Provider 模型、密钥存储与迁移 | 配置文件与 secret store 内容；迁移只在启动期发生 | `load_config`、`save_config`、`migrate_legacy_credentials`、`secret_store.*` | `app/services/desktop_config_service.py`、`secret_store.py`、`private_files.py`、`llm_client.py` |
| 活动与观察 | 学习活动、外部学习记录、观察事实的追加与只读查询 | `learning_activities` / `activity_resources` / `activity_goals` / `external_learning_records` / `learning_observations` | `start_activity`、`complete_activity`、`record_observation`、`record_external_learning`、`list_observations`、`list_legacy_observation_refs` | `app/services/activity_service.py`、`app/storage/activity_repository.py` |
| Storage：迁移框架 | 版本账本与步骤执行；历史补丁保持原样 | `schema_migrations` | `init_database`、`registered()`、`Migration` | `app/storage/migrations/`、`app/storage/database.py` |
| 新复习会话 | 多颗粒度复习会话、提示/回答记录、下次检查建议；不改写旧 ReviewTask | `review_sessions` / `review_schedules` | `create_session`、`record_hint`、`record_answer`、`complete_session`、`suggest_schedule` | `app/services/review_session_service.py`、`app/storage/review_session_repository.py` |
| 旧复习只读投影 | weakness/recall 两形态的统一只读视图 | 无（只读） | `list_legacy_review_refs` | `app/services/legacy_review_adapter.py`、`app/storage/legacy_review_repository.py` |
| Storage：连接与迁移 | 连接工厂、schema 初始化与升级 | 数据库文件生命周期；**唯一允许构造 `?mode=ro` 的地方**；`documents.current_content_revision_id` 的迁移回填 | `get_connection`、`get_readonly_connection`、`connection`、`readonly_connection`、`init_database` | `app/storage/database.py` |
| Storage：SQL 原语 | 所有表的读写原语 | **`review_tasks` 的写 SQL 只在这里**（G3）；各表行级写入规则 | `insert_*`、`get_*`、`list_*`、`update_*`、`require_*` | `app/storage/repositories.py` |
| Storage：历史与修订守卫 | revision 判定、冻结快照、观测上下文 | 「当前 revision 才能执行」与快照不可变规则 | `require_current_unit`、`require_current_question`、`ensure_instrument_snapshot`、`observation_context` | `app/storage/history.py` |
| Storage：Goal/Objective | 密封版本集的事务内原语 | 版本集不可变性与 `BEGIN IMMEDIATE` 所有权 | `version_set_transaction`、`get_*_version`、`insert_*` | `app/storage/goal_objective_repository.py` |
| 数据模型与纯契约 | Pydantic API 模型、题型归一、学习者文本契约 | 无持久状态；纯函数/常量 | `app.models.schemas`、`normalize_question_type`、`require_learner_text_contract` | `app/models/`（`schemas.py`、`question_types.py`、`question_delivery.py`、`desktop_config.py`） |

`app/services/` 共 31 个业务模块 + `__init__.py` 桶文件；桶文件只重导出，不承载逻辑。

### 2.2 前端

| 模块 | 职责 | 拥有的状态 | 公共接口 | 路径 |
| --- | --- | --- | --- | --- |
| 传输层 | 唯一 `fetch` 出口、HTTP／IPC 传输选择、URL 拼装、超时与取消 | 无 | `Transport`、`getTransport`、`API_BASE_URL` | `src/lib/transport.ts` |
| API 客户端 | 业务函数、错误码 → 文案 | 无 | `getReviewTasks`、`submitAnswer`、`getDocumentById` … | `src/lib/api.ts`（`api-types.ts`、`api-errors.ts`） |
| current-document 会话 | 会话记录的**唯一写入点**与订阅 | `localStorage['zhifan.current-document']` 内容与写事件 | `saveCurrentDocument`、`saveCurrentDocumentId`、`subscribeCurrentDocument`、`getCurrentDocumentFromStorage` | `src/lib/document-session.ts` |
| 资料身份判定 | 唯一身份规则：URL > weakness/detail state > 会话 | 无（订阅会话写入） | `useCurrentDocumentId()`、`extractDocumentId()` | `src/lib/use-current-document-id.ts` |
| Document 读取 | 当前资料的**唯一**读取者与 `ready`/`processing` 会话投影 | 读取结果、loading/error、轮询预算 | `useDocument()`、`toCurrentDocumentRecord()`、`syncDocumentSession()` | `src/lib/use-document.ts` |
| 答题会话 | 单元/题目加载与选择、草稿、提交、请求代次守卫、E2 幂等键 | 上述会话状态；`submitRequestIdRef`/`nextRequestIdRef`/`nextQuestionInFlightRef`、`idempotencyRequest` | `useStudySession()`、`useReviewValidationSession()` | `src/lib/use-study-session.ts` |
| 路由形状 | 承载资料的路由前缀、路由→标题、导航激活 | 无 | `DOCUMENT_ID_ROUTE_PREFIXES`、`pageTitleForPath`、`isLearningMapPath` … | `src/lib/routes.ts` |
| 队列状态文案 | 队列卡片的标签/徽章/按钮文案与动作 | ReviewTask 状态的**队列展示语义**（不是状态机） | `REVIEW_TASK_LABELS`、`reviewTaskCta`、`reviewTaskAction` | `src/lib/review-task-status.ts` |
| 桌面 API | 桌面配置 + 后端进程生命周期（唯一 `invoke` 出口） | 无 | `getDesktopConfig`、`startBackend`、`getBackendStatus`、`checkBackendHealth` | `src/lib/desktop-api.ts` |
| 页面 | 组合布局与页面局部视图状态；不持有资料读取状态 | 部分页面仍有状态文案副本（§8.3） | 各页面组件 | `src/pages/`（15 个页面） |
| 组件 | 纯展示与交互回调 | 无业务状态 | props | `src/components/`（`layout`/`study`/`reading`/`settings`/`ui`/…） |

前端分层单向：`pages`/`components` → `lib`；`src/lib/*` 中无 `from '@/pages` / `from '@/components'`。页面与组件里没有
直接 `fetch(`/`invoke(` 调用。

### 2.3 桌面壳与后端进程

| 边界 | 归属 | 说明 | 路径 |
| --- | --- | --- | --- |
| 进程生命周期（启动/健康/停止）与 IPC 转发 | Tauri 壳 | 以 `python -u -m app.ipc_worker` 拉起后端并注入 `ZHIFAN_DESKTOP_MODE=1`，经 stdio NDJSON 转发请求；正式桌面不启动 uvicorn、不绑定业务端口；只做进程、请求关联、超时与取消 | `frontend/src-tauri/src/lib.rs` |
| 业务数据 | Python 后端 | 桌面端与浏览器端共用同一 FastAPI 应用（桌面经 IPC stdio，浏览器经 HTTP）；前端不直接访问 SQLite | `backend/app/main.py`、`backend/app/api/router.py` |
| 桌面配置与凭据 | 后端 `desktop_config` + `desktop_config_service`/`secret_store` | 前端经 `desktop-api.ts`；密钥只以掩码回传 | `backend/app/api/desktop_config.py` |
| 启动期副作用 | 后端启动钩子 | `init_database` → `reconcile_all_review_tasks` → 桌面模式下的凭据迁移与配置应用 | `backend/app/main.py` |

## 3. 依赖方向

合法：

- **api → services → storage / models**。正例：`app/api/questions.py` 调用 `app/services/answer_service.py::submit_answer`；
  `app/services/answer_service.py` 经 `app/storage/repositories.py::insert_answer_attempt` 落库。
- **api → Application 公开查询函数**。API 读接口向 `app/services/` 要领域结论，而不是自己选连接、拼 SQL、读行。
  Application 层**不要求 Service 类**：一个模块级公开函数就够（例如
  `app/services/document_reading.py::read_learning_unit`）。不要为单个查询新建类、转发层或中间对象。
- **services → models 的纯契约**。正例：`app/services/answer_service.py:25` 使用 `app/models/question_delivery.py`。
- **services → services 的公开函数**。Application 之间可以协作：工具 handler 调用领域服务，只允许调用模块级公开函数；
  禁止跨模块调用 `_` 前缀私有符号（G7 未实现，靠评审）。正例：Agent 工具目录调用 `document_reading.read_learning_unit`。
- **storage → storage**。正例：`app/storage/repositories.py` 复用 `app/storage/history.py::require_current_question`。
- **frontend pages/components → lib → api/desktop-api**。正例：`src/pages/WeaknessPage.tsx` 使用
  `src/lib/review-task-status.ts` 与 `src/lib/use-document.ts`。

非法（G1/G2/G3 硬约束）：

- **storage ✗→ services**（G1）。反例：`app/storage/repositories.py` 里 `from app.services.question_service import …`。
  基线仅余 1 条历史豁免（`app/storage/repositories.py -> app.services.instrument_objective_service`，
  见 `backend/tests/architecture_baseline.json`），只许收缩（`R1-012` 进行中）。
- **services ✗→ api**（G2，基线为空）。反例：`app/services/answer_service.py` 导入 `app/api/documents.py`。
- **services 里写 `review_tasks` 裸 SQL**（G3，基线为空）。合法写法是调用 `app/storage/repositories.py::insert_review_task`
  等原语；反例是在 `app/services/review_task_service.py` 里直接 `conn.execute("UPDATE review_tasks …")`。
- **服务层自建只读连接**。合法：`app/storage/database.py::get_readonly_connection`；反例：服务里自己
  `sqlite3.connect(... "?mode=ro")`（`R1-013` 已清除全部此类站点）。
- **前端 lib ✗→ pages/components**。反例：`src/lib/use-document.ts` 导入 `src/pages/UploadPage.tsx`。
- **前端组件 ✗→ 业务读取 hook**。反例：`src/components/quiz/QuizCard.tsx` 里调用 `useDocument()`。
- **API 层 ✗→ `app.storage` 直连与原语调用**、**API 层 ✗→ 裸 SQL**、**API 层 ✗→ 自持事务边界**。
  这是**对新增代码的硬约束**：API 层只做协议适配 → 请求校验 → 调用 Application 层 → 错误码映射。
  其中第一条由 G10 机械拦截（`app/api/**` 新增 `app.storage` 导入即失败）；后两条没有静态规则，靠评审。
  存量站点不因这条规则立即重写：见 §4.1（已登记例外，只许收缩）与 §4.2（未清偿债务，不得复制）。

模块级环依赖由 G6 拦截；函数体延迟导入不在 G6 内（边界见 `ARCHITECTURE_GATE.md`），只用于打破包初始化期反向依赖。

## 4. 已登记例外、未清偿债务与已复核项

本节把「与目标不符的现状」分成三类。**处理方式不同，不能混为一谈**：

| 类别 | 含义 | 新增代码能否照抄 | 何时处理 |
| --- | --- | --- | --- |
| 已登记例外（§4.1） | 经决策保留、位置精确、有静态基线保护的存量站点 | 不能 | 相关模块下次修改时择机迁移；**不以清零为目标** |
| 未清偿债务（§4.2–§4.5） | 未被批准保留、但也不在本轮修复范围的站点 | 不能 | 出现真实改动需求时一并处理 |
| 已复核项（§4.6） | 曾被当成缺陷、经判定不构成缺陷的现状 | 可以按它写 | 不需要整改 |

三类都**不是**「可以照抄的样板」；区别只在于前两类有历史上的既成位置，第三类本身合规。

### 4.1 已登记例外：API 层只读查询直连 storage

**决策**：新代码的 API 层不得依赖 Storage、不得写 SQL、不得管理数据库事务（§3）。存量中已通过 R1 只读治理、
且没有对应 Application 查询函数的 API 读路径，作为**精确登记的例外**保留。

登记口径是「一个 import 站点」：6 个模块、14 个 `from app.storage…` 导入点。下表就是
`architecture_baseline.json` 的 `G10` 段：

| 模块 | 基线 key 的目标侧 | 行 |
| --- | --- | --- |
| `app/api/documents.py` | `app.storage.database`、`app.storage.repositories` | 16–17 |
| `app/api/learning_units.py` | `app.storage.database`、`app.storage.history`、`app.storage.repositories` | 14–16 |
| `app/api/questions.py` | `app.storage.database`、`app.storage.history`、`app.storage.repositories` | 22–24 |
| `app/api/recall.py` | `app.storage.database` | 9 |
| `app/api/review_tasks.py` | `app.storage.database`、`app.storage.repositories` | 27–28 |
| `app/api/weakness.py` | `app.storage.database`、`app.storage.history`、`app.storage.repositories` | 10–12 |

`from app.storage import connection, database, readonly_connection` 里的 `database` 是真实子模块，
按 key 规则取子模块名而不是包名（见 `ARCHITECTURE_GATE.md`「key 粒度」）。

**理由**：这些读接口在建库时就是 API 直连 storage。R1-004 / R1-013 的治理目标是「只读安全 + 连接生命周期」，
已把它们全部收敛到 `get_readonly_connection` / `readonly_connection`，并确认不建库、不写库、不自留连接。
把它们改成 Application 查询函数等于重写读取路径，超出 R1 授权，且当前没有对应 service 可调用。

**约束**：

- 由门禁 **G10** 固定：`app/api/**` 新增任何 `app.storage` 导入都会失败；基线里就是上表这 14 个 key。
- 只许收缩：某个模块整体迁移后必须删除它对应的基线条目，否则门禁因「过期条目」失败。
- 不以「把例外清零」作为开发目标；也不因为「反正有例外」在旧模块里继续加 import —— 两者都由 G10 挡住。

### 4.2 未清偿债务：API 层自持事务与可写连接

§4.1 的例外只覆盖「只读查询」。下面这些**没有被批准保留**，只是不在本轮修复范围内：

| 债务 | 站点 |
| --- | --- |
| API 层直接打开可写连接 | `app/api/documents.py:304,430`、`app/api/learning_units.py:100,161`、`app/api/questions.py:150,186,332`（7 处） |
| 只读连接上再手写 `BEGIN;`（不改变数据，但仍是 API 层在管理事务） | `app/api/documents.py:191,241`、`app/api/learning_units.py:51`、`app/api/questions.py:125,224`、`app/api/review_tasks.py:245`、`app/api/weakness.py:58,104`（8 处） |
| 可写连接上自持 `BEGIN;` | `app/api/documents.py:431`、`app/api/learning_units.py:101,162`、`app/api/questions.py:151,187,333`（6 处） |
| API 模块自己写 SQL 文本（目前均为 SELECT） | `app/api/documents.py:192-204`（含子查询的列表查询）、`app/api/documents.py:243`（`COUNT(*)`）、`app/api/questions.py:232-241`（Attempt JOIN） |

目标形态：API 层只做「协议适配 → 校验入参 → 调用 Application 层 → 映射错误码」；连接选择与事务起止属于
Application / Storage。迁移这些站点时，**先抽出 Application 查询函数，再删 API 里的连接与 SQL**，一步完成；
不要出现「API 里保留连接、service 里也开一次」的中间态。

### 4.3 reprocess 的跨资源顺序会留下孤儿 revision 目录

`_prepare_revision_sidecars`（`app/services/document_ingestion.py:189-213`）先把 staging `os.replace` 成正式
`revisions/<rev>`；`replace_document_content` 之后才 `BEGIN IMMEDIATE`（`:365`）。DB 失败只 `connection.rollback()`
（`:508-510`），**不删除已发布的 revision 目录** → 磁盘留下没有任何行引用的孤儿目录。首次入库路径相反：
`ingest_parsed_document` 在异常时 `shutil.rmtree(document_dir)`（`:313-316`）。两者顺序不一致，见 §6。

### 4.4 跨模块私有符号引用（G7 未实现）

`app/services/goal_objective_service.py:22`（`_build_learning_unit_evidence_scope`）、
`app/services/ai_learning_service.py:15-16`（`_parse_candidates`、`_now`、`readonly`、`delivery`）、
`app/services/action_session_service.py:83-84,127`（`traces._decode_trace`/`_decode_event`/`_read_connection`）、
`app/services/instrument_objective_service.py:209`（`questions._build_llm_context_chunks`）、
`app/services/source_traceability.py:22`（`_docx_paragraph_text`）。

### 4.5 前端硬编码与取消能力

- 后端端口 `8010` 硬编码：`src/lib/transport.ts:31`（HTTP 传输默认基址）、`src/lib/desktop-api.ts:102,108,126`
  （健康检查与状态默认值）。IPC 路径不使用该端口。
- 取消能力停在传输层：`src/lib/transport.ts` 已支持 `AbortSignal` 与 `cancelIpc`，但 `useDocument`/`useStudySession`
  仍用 `cancelled` 标志丢弃结果，没有把 signal 传到 Transport；页面切换仍不中止在途请求。

### 4.6 已复核、不构成架构缺陷

下面这些现状曾被列为债务。按「唯一业务不变量 / 修改权限 / 跨模块调用边界」三条标准复核后判定**不构成本合同的
缺陷**，不需要为它们发起整改。规则变化时这三条结论要重新检查。

### 4.6.1 同一实体有多个写入口

判定标准（三条同时看，**不看写入口个数**）：

1. **唯一业务不变量**：该实体是否存在必须由单一模块决定的状态机 / 版本 / 唯一性规则；若有，只有决定转换的
   那处代码算所有者。
2. **修改权限**：每个写入口是否只改自己领域事件产生的那部分列，且不改别人的列。
3. **跨模块调用边界**：写入口使用的是 storage 公开原语，还是别的模块的私有符号 / 裸 SQL。

按此标准复核：

| 实体 | 结论 | 依据 |
| --- | --- | --- |
| `review_tasks` | 合规 | 写入点（`app/services/review_task_service.py:165,287,508,536`、`review_validation_service.py:290`、`recall_service.py:220,260`）全部经 `app/storage/repositories.py` 原语（G3 强制）；每处对应各自的领域事件（reconcile 决策 / 动作 start·complete / E2 验证结论 / 回忆完成）。转换的前置条件**有三种写法并存**，不是都有 `expected_status` 参数：① `update_review_task_validation`（`repositories.py:788-824`）显式收 `expected_status`；② `update_review_task_started` / `update_review_task_completed`（`:625-656`）把前置状态写死在 SQL `WHERE ... AND status = ?` 里；③ `update_recall_review_task_completed`（`:659-685`）只按 `id` 更新，靠调用方在同一写事务内先读并校验 `in_progress`（`recall_service.py:199-205`）。状态**决策**也不只有一个位置：reconcile 决策在 `review_task_service::reconcile_decision`，start/complete 的转换判断在同模块的对应动作里，E2 转换在 `review_validation_service::submit_review_validation`。 |
| `weakness_items` | 合规 | 写入口分属「作答失败产生 weakness」（`answer_service.py:331,348,357`）与「验证结论更新 review_status」（`review_validation_service.py:265,302`）两个领域事件，各自经原语、各自在自己的事务内。 |
| `documents` | 合规 | `document_ingestion.py:432`（元数据）、`:505`（`current_content_revision_id`）、`document_processor.py:89`（`status`）各写不同列；`storage/database.py:276` 的迁移只在 `current_content_revision_id IS NULL` 时回填，属于升级边界，不与运行期写入竞争。 |

**结论**：多写入口本身不是整改理由。真正的风险是「不变量被绕开」——将来若某处绕过状态前置条件直接改 `status`，
那就是缺陷，评审按第 1 条判定。G3 只保证写 SQL 在 storage 内，**不保证前置条件存在**。

### 4.6.2 `app/services/__init__.py` 未重导出全部模块

判定标准：facade 的意义是「给外部一个稳定入口」，不是「必须镜像内部目录」。只要没有调用方依赖未导出的内部
符号，未导出就不构成缺陷。

现状：31 个业务模块中 12 个被重导出，其余 19 个由调用方按完整路径导入，两种风格并存。这是**风格不统一，
不是架构缺陷，也不作为门禁目标**。真正的边界问题在 §4.4（跨模块引用 `_` 私有符号），那条按债务处理。
新增代码按现有多数风格写（`from app.services.<module> import <symbol>`），不为「补齐 facade」批量改导出。

## 5. 复用规则

1. **先找所有者，再动手**。按 §2 定位归属；同一职责已有所有者时改所有者，不另起一份。
2. **不复制业务状态机**。ReviewTask 的 reconcile 决策只在
   `app/services/review_task_service.py::reconcile_decision`，动作 start/complete 的转换只在同模块的对应动作里；
   E2 转换只在 `app/services/review_validation_service.py::submit_review_validation`；队列文案只在
   `src/lib/review-task-status.ts`；资料身份规则只在 `src/lib/use-current-document-id.ts`。
   （写入口与前置条件的完整清单见 §4.6.1，别按「只有一个决策点」去简化。）
3. **不因形似而抽象**。`useDocument`（单资料读取）与 `useStudySession`（答题会话）职责不同，保持独立；
   `UploadPage` 的上传相位机形状相近但语义不同，仍留在页面内。抽象前提是有第二个真实调用方。
4. **不造没有调用方的通用工具**。新增 `lib/*`、`services/*` 模块必须当场有使用点。
5. **不新增第二套同义入口**。只读连接、HTTP 客户端、桌面命令、会话读写、路由形状各自只能有一个入口。

## 6. 状态与事务

- **唯一权威来源**：持久事实只在 SQLite（`app/storage/schema.sql`）。`localStorage` 的 current-document 会话只是
  UI 会话记忆，由 `src/lib/document-session.ts` 独占，`src/lib/use-document.ts` 是它唯一的业务投影者。
- **写事务的合法形态**：调用方用 `app/storage/database.py::connection()`（commit/rollback/close 由它负责）；或由拥有
  整个工作单元的服务显式 `BEGIN IMMEDIATE`（`app/services/review_task_service.py`、`recall_service.py`、
  `review_validation_service.py`、`document_ingestion.py`、`question_service.py`、`learning_unit_service.py`）。
  API 层自持事务是债务（§4.2），不是合法形态。
- **失败即回滚**：服务 `except` 后 `rollback()` 再原样抛出（`app/services/review_task_service.py:347,429,499`）。
  读接口不写库：`app/api/**` 的 26 个 GET handler 无一个打开可写连接；全仓只有 `app/storage/database.py` 构造
  `?mode=ro`，任何只读读取都经同一实现。
- **跨资源副作用**（SQLite + 文件系统）没有分布式事务。现有两条路径顺序不同：
  - 首次入库：先写 `documents/<id>/` 下 sidecar，失败 `shutil.rmtree` 整个目录
    （`app/services/document_ingestion.py:313-316`）→ 文件与库不会各留一半；
  - reprocess：先 `os.replace` 发布 `revisions/<rev>`（`:189-213`），再 `BEGIN IMMEDIATE`（`:365`）；DB 失败只回滚库
    （`:508-510`），已发布目录成为孤儿（§4.3）。
  新增跨资源写入**必须采用「先 staging → 原子命名 → 再提交数据库，且失败时清理已命名产物」的顺序**，
  不得复制 reprocess 的现状顺序。
- **启动期写入是显式的**：`app/main.py` 启动钩子依次 `init_database`、`reconcile_all_review_tasks`、桌面模式下的
  `migrate_legacy_credentials` + `apply_saved_config_to_env`；读取路径不承担这些副作用（`R1-010`/`R1-011` 已把历史
  上藏在 GET 里的迁移移到这里）。

## 7. 变更影响范围

- **默认在单个模块内完成**；需要同时改两个 §2 行时，先判断能否扩展一条现有接口。
- **必须跨领域时，说明里写清三件事**：触及的所有者（§2 行名 + 路径）、新增或改变的公共接口、受影响的持久化语义或
  API 形状。任一缺失视为范围未说清，评审应退回而不是猜测。
- **数据所有权变更要改本文件**：把状态或写入权从一个模块挪到另一个，同一 PR 内更新 §2 与 §3/§4。
- **验证按 `TEST_GATE.md` 行判定**；跨前后端契约或持久化语义的改动不是「跑一下相关 pytest」就够。
- **门禁基线只许收缩**：新增 `backend/tests/architecture_baseline.json` 条目属于架构变更，需评审说明理由。

## 8. 尚未自动覆盖的架构风险

只能靠语义审查，门禁与测试全绿不代表这些没问题：

1. **ReviewTask 双形状语义**（`R1-005` BLOCKED）：一表承载历史复习任务与新学习任务，合并/兼容方案未定。
2. **failed 资料是否接管 current-document 会话**（`R1-014` BLOCKED）：现状是读取 failed 资料不写会话
   （`src/lib/use-document.ts::toCurrentDocumentRecord` 对非 ready/processing 返回 `null`），是当前行为而非已批准合同。
3. **ReviewTask 展示语义仍有多份页面副本**：`src/lib/review-task-status.ts` 只拥有队列卡片；`src/pages/WeaknessDetailPage.tsx`
   与 `src/pages/StudyWorkbenchPage.tsx` 各有自己的「等待再次验证 / 本轮验证通过」文案表，没有门禁能发现新增的第三份。
4. **API 层的裸 SQL 与自持事务**（§4.2）没有静态规则覆盖：G10 只挡「新增 `app.storage` 导入」，已经在
   §4.1 基线里的 6 个模块再写裸 SQL、再开可写事务，门禁看不见。
5. **跨模块私有符号引用**（§4.4）：G7 未实现，`_` 前缀符号被跨模块调用不会被门禁发现。
6. **事务所有权**没有静态检查：谁 `BEGIN`、谁 `commit`、异常是否回滚，只能靠评审读代码；G1–G3、G6、G8–G10 都看不见。
7. **状态机前置条件**（§4.6.1）：多写入口本身合规，但「写入前是否校验当前状态」只能靠评审；G3 只保证写 SQL 在
   storage 内。
8. **跨资源一致性**（§4.3）：SQLite 与 sidecar 文件不共享事务，孤儿目录/孤儿文件的窗口只能靠顺序约定 + 评审。
9. **前端分层单向性**没有门禁：`lib → pages` 反向导入只能靠评审发现。
10. **函数体延迟导入**绕过 G6（`ARCHITECTURE_GATE.md` 已声明该边界），可用来隐藏常态依赖。

## 9. Desktop IPC 工程约束（新增实现强制）

R1 之后的下一阶段是 Desktop IPC。本节只规定**新增实现必须守住的边界**，不定义 IPC 协议本身（报文格式、
通道划分属于落地设计）。现状锚点用来判断兼容性，不是要求现在改。

### 9.1 六条硬约束

| # | 约束 | 现状锚点 | 检查方式 |
| --- | --- | --- | --- |
| 1 | React 不得直接依赖 Tauri `invoke` | 全仓唯一的 Tauri 动态导入在 `src/lib/desktop-api.ts:63`；`src/lib` 之外没有 `@tauri-apps/api` 导入 | G9（硬门禁） |
| 2 | Transport 必须有清晰的公共接口 | `src/lib/transport.ts` 是唯一 `fetch` 出口与 HTTP／IPC 选择点；业务模块只调用 `api.ts` 导出的函数，不自己拼 URL | 评审 + §5 第 5 条 |
| 3 | Rust 不得重实现 Python 业务逻辑 | `frontend/src-tauri/src/lib.rs` 只有 6 个 `#[tauri::command]`（进程生命周期与 IPC 转发，`:1368-1403`：`start_backend`/`stop_backend`/`check_backend_health`/`get_backend_status`/`ipc_send`/`ipc_cancel`），没有领域规则 | 评审 |
| 4 | Python core 不得依赖 transport | `app/services/**`、`app/storage/**` 不导入 `app/api/**`（G2），也不导入任何 IPC/HTTP 类型 | G2（硬门禁） |
| 5 | HTTP dev adapter 与 IPC adapter 共存 | `src/lib/transport.ts` 按 `isTauri` 选择：浏览器走 HTTP `127.0.0.1:<port>`，桌面走 `desktop-api.ts` 的 IPC；两者并存不是过渡态 | 评审 + 运行验证 |
| 6 | 权限、进程生命周期、错误、取消各有唯一 owner | 见 §9.3 | 评审 |

### 9.2 新增能力时的写法

- **先定后端契约，再定传输**：在 `app/api/` 加 Pydantic 模型 + Application 函数，在 `src/lib/api.ts` 加一个导出函数。
  不要为 IPC 另写一套数据结构，也不要新增第二个 `fetch` / `invoke` 站点。
- **传输选择只允许出现在一处**：HTTP 在 `transport.ts` 的 HTTP 实现，桌面命令在 `desktop-api.ts::invokeIpc`（底层是 `tauriInvoke`）。
  页面、hook、组件都不得出现 `invoke(`、`@tauri-apps/api`、`window.__TAURI__`（G9 挡前两者）。
- **IPC adapter 落地时的最小形状**：一个与 `api.ts` 同签名的传输实现，由 `api.ts` 在启动时按 `isTauri` 选择；
  业务模块看到的仍然是 `api.ts` 导出的函数。**不要让页面或 hook 感知传输方式。**
- **注意 `isTauri` 的求值时机**：`src/lib/desktop-api.ts:12` 在模块导入期求值，新增传输选择不要依赖
  「运行时才注入的全局」——要么同样在导入期确定，要么显式传参，二者选一并在实现里写明。
- **不再新增硬编码端口**：`8010` 目前硬编码在 `src/lib/transport.ts:31` 与 `src/lib/desktop-api.ts:102,108,126`（§4.5）。
  IPC 路径不使用端口；新代码不得再加第三处硬编码。

### 9.3 四个语义的 owner

| 语义 | 唯一 owner | 规则 |
| --- | --- | --- |
| 权限（前端能调哪些能力） | Tauri 壳 | 命令白名单在 `src-tauri/src/lib.rs::invoke_handler`（`:1616`）与 `src-tauri/capabilities/default.json`。新增命令只能加在这两处，不得在前端用字符串拼命令名绕过白名单。 |
| 进程生命周期（启动 / 健康 / 停止） | Tauri 壳 | Python 后端不管理父进程，也不感知桌面模式之外的启动方式；IPC 模式下 `check_backend_health` 只查子进程状态，不探测端口。 |
| 错误语义 | 后端定义，前端只映射 | 领域错误码由 `app/api/` 产生，`src/lib/api-errors.ts` 负责 → 文案。**IPC adapter 必须透传同一错误码**，不得引入第二套错误分类；Rust 只搬运，不改写。 |
| 取消 | 发起方持有 signal，传输层透传 | 传输层已支持 `AbortSignal` 与 `cancelIpc`，页面尚未接管（§4.5）。新增可取消操作时：hook 持有 `AbortSignal` → Transport 透传 → 后端在连接断开后不得留下半成品（与 §6 的事务规则一致）。**不得用超时冒充取消**，也不得只在前端丢弃结果。 |
