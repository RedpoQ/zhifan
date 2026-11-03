# ARCHITECTURE CONTRACT

> 状态：ACTIVE（Engineering Harness V1）。日期：2026-11-03。基线：`chore/r1-integration-v1` @ `dd830c5`。
> 本文件是**模块所有权、依赖方向、复用规则、状态/事务规则**的唯一规范来源。新增代码与评审都对照本文件。

## 1. 这份合同是什么 / 不是什么

**是什么**：一份「谁拥有什么、谁可以改、改动放在哪」的判定表；规则逐条指向当前 HEAD 上的真实路径。
它描述现状约束 + 对新增代码的约束，不描述尚未存在的抽象。§4 单列**已知债务**：现状违反本合同但尚未修复的站点，
新增代码不得复制它们。

**不是什么**——下列主题各有唯一来源，本文件不复制：

| 主题 | 唯一来源 |
| --- | --- |
| 静态门禁规则 G1/G2/G3/G6、基线格式、key 粒度、检测边界 | [`ARCHITECTURE_GATE.md`](ARCHITECTURE_GATE.md) |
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
| API 边界 | HTTP 契约、请求/响应模型、错误码 → 状态码、端点选连接 | 不拥有业务状态；拥有 API 形状（多写者见 §4.3） | `api_router` | `app/api/`（7 个域模块 + `routes/mock.py` + `router.py`） |
| 文档摄取与解析 | 上传解析、chunk、sidecar 发布、重处理 | `documents`/`pages`/`chunks` 的写入**经由** storage 原语；sidecar 文件布局。**`documents` 多写者**（见 §4.3） | `process_document`、`reprocess_document`、`ingest_parsed_document`、`replace_document_content` | `app/services/document_processor.py`、`document_ingestion.py`、`document_parsers.py`、`text_chunker.py`、`pdf_parser.py` |
| 题目与作答 | 生成/保存题目、作答写 Attempt、产生 Weakness | 「失败作答产生 WeaknessItem」规则；**`weakness_items` 多写者**（见 §4.3） | `submit_answer`、`submit_answer_in_connection`、`save_questions*`、`generate_*` | `app/services/answer_service.py`、`question_service.py`、`question_llm_service.py`、`instrument_objective_service.py` |
| Review 域 | ReviewTask 创建/重开**决策**、启动 reconcile | `review_tasks` 的状态语义与创建时机；**`review_tasks` 多写者**（见 §4.3） | `sync_review_task_evidence_in_connection`、`reconcile_decision`、`reconcile_*_review_tasks` | `app/services/review_task_service.py` |
| E2 验证 | 验证题交付与提交、验证历史 | `review_validation_attempts` 与任务验证列的转换；也更新 `weakness_items` 与 `review_tasks` | `get_review_validation_question`、`submit_review_validation` | `app/services/review_validation_service.py` |
| 无 Key 回忆 | 来源绑定回忆、自检与历史只读、回忆型任务 | `recall_submissions`、`attempt_self_assessments`；回忆型 `review_tasks`（`weakness_item_id IS NULL`） | `get_recall`、`submit_recall`、`save_self_check`、`start_review`、`list_history`、`get_attempt` | `app/services/recall_service.py` |
| 学习语义层 | 证据解释/聚合、确定性策略、决策轨迹、回路投影、Goal/Objective 版本 | 冻结快照的**读**语义；不写学习者状态 | `interpret_attempt`、`aggregate_evidence`、`evaluate_policy`、`read_learning_loop_projection`、`create_*_version` | `app/services/evidence_interpretation_service.py`、`evidence_aggregation_service.py`、`deterministic_policy_service.py`、`decision_trace_service.py`、`learning_loop_projection_service.py`、`goal_objective_service.py`、`retrieval_contract.py` |
| 阅读与来源追溯 | 学习单元正文装配、来源可定位校验 | 无自有持久状态（只读） | `read_learning_unit`、`get_chunk_sources` | `app/services/document_reading.py`、`source_traceability.py` |
| 桌面配置与凭据 | 配置读写、Provider 模型、密钥存储与迁移 | 配置文件与 secret store 内容；迁移只在启动期发生 | `load_config`、`save_config`、`migrate_legacy_credentials`、`secret_store.*` | `app/services/desktop_config_service.py`、`secret_store.py`、`private_files.py`、`llm_client.py` |
| Storage：连接与迁移 | 连接工厂、schema 初始化与升级 | 数据库文件生命周期；**唯一允许构造 `?mode=ro` 的地方**；`documents.current_content_revision_id` 的迁移回填 | `get_connection`、`get_readonly_connection`、`connection`、`readonly_connection`、`init_database` | `app/storage/database.py` |
| Storage：SQL 原语 | 所有表的读写原语 | **`review_tasks` 的写 SQL 只在这里**（G3）；各表行级写入规则 | `insert_*`、`get_*`、`list_*`、`update_*`、`require_*` | `app/storage/repositories.py` |
| Storage：历史与修订守卫 | revision 判定、冻结快照、观测上下文 | 「当前 revision 才能执行」与快照不可变规则 | `require_current_unit`、`require_current_question`、`ensure_instrument_snapshot`、`observation_context` | `app/storage/history.py` |
| Storage：Goal/Objective | 密封版本集的事务内原语 | 版本集不可变性与 `BEGIN IMMEDIATE` 所有权 | `version_set_transaction`、`get_*_version`、`insert_*` | `app/storage/goal_objective_repository.py` |
| 数据模型与纯契约 | Pydantic API 模型、题型归一、学习者文本契约 | 无持久状态；纯函数/常量 | `app.models.schemas`、`normalize_question_type`、`require_learner_text_contract` | `app/models/`（`schemas.py`、`question_types.py`、`question_delivery.py`、`desktop_config.py`） |

`app/services/` 共 31 个业务模块 + `__init__.py` 桶文件；桶文件只重导出，不承载逻辑。

### 2.2 前端

| 模块 | 职责 | 拥有的状态 | 公共接口 | 路径 |
| --- | --- | --- | --- | --- |
| HTTP 客户端 | 唯一 `fetch` 出口、URL 拼装、错误码 → 文案 | 无 | `getReviewTasks`、`submitAnswer`、`getDocumentById` … | `src/lib/api.ts`（`api-types.ts`、`api-errors.ts`） |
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
| 进程生命周期（启动/健康/停止/端口） | Tauri 壳 | 以 `python -m uvicorn app.main:app --host 127.0.0.1 --port <p>` 拉起后端并注入 `ZHIFAN_DESKTOP_MODE=1`；只做进程管理 | `frontend/src-tauri/src/lib.rs` |
| 业务数据 | Python 后端 | 桌面端与浏览器端共用同一 HTTP API；前端不直接访问 SQLite | `backend/app/main.py`、`backend/app/api/router.py` |
| 桌面配置与凭据 | 后端 `desktop_config` + `desktop_config_service`/`secret_store` | 前端经 `desktop-api.ts`；密钥只以掩码回传 | `backend/app/api/desktop_config.py` |
| 启动期副作用 | 后端启动钩子 | `init_database` → `reconcile_all_review_tasks` → 桌面模式下的凭据迁移与配置应用 | `backend/app/main.py` |

## 3. 依赖方向

合法：

- **api → services → storage / models**。正例：`app/api/questions.py` 调用 `app/services/answer_service.py::submit_answer`；
  `app/services/answer_service.py` 经 `app/storage/repositories.py::insert_answer_attempt` 落库。
- **services → models 的纯契约**。正例：`app/services/answer_service.py:25` 使用 `app/models/question_delivery.py`。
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
- **API 层 ✗→ `app.storage` 直连与原语调用**、**API 层 ✗→ 裸 SQL**、**API 层 ✗→ 自持事务边界**。现状违反，见 §4.1。

模块级环依赖由 G6 拦截；函数体延迟导入不在 G6 内（边界见 `ARCHITECTURE_GATE.md`），只用于打破包初始化期反向依赖。

## 4. 现状债务

**本合同描述目标约束；下列站点当前违反它，属于已知债务。** 增改代码不得新增同类站点；修一处就从这里删一条。

### 4.1 API 层承担了存储职责

| 债务 | 站点 |
| --- | --- |
| API 模块直接 import `app.storage` 并调用列/查询原语 | `app/api/documents.py:16-17`、`app/api/questions.py:22-24`、`app/api/weakness.py:10-12`、`app/api/review_tasks.py:27-28`、`app/api/learning_units.py:14-16`、`app/api/recall.py:9` |
| API 模块自己写 SQL 文本（目前均为 SELECT） | `app/api/documents.py:192-204`（含子查询的列表查询）、`app/api/documents.py:243`（`COUNT(*)`）、`app/api/questions.py:232-241`（Attempt JOIN） |
| API 层自持事务边界（14 处 `conn.execute("BEGIN")`） | 只读连接上再手写 `BEGIN;`：`app/api/weakness.py:58,104`、`app/api/learning_units.py:51`、`app/api/review_tasks.py:245`、`app/api/documents.py:191,241`、`app/api/questions.py:125,224` |
| POST handler 直接打开可写 `connection()` | `app/api/documents.py:304`、`app/api/learning_units.py:100`、`app/api/questions.py:150` |

目标形态：API 层只做「校验入参 → 调用 service → 映射错误码」；连接选择与事务起止属于 service/storage。

### 4.2 reprocess 的跨资源顺序会留下孤儿 revision 目录

`_prepare_revision_sidecars`（`app/services/document_ingestion.py:189-213`）先把 staging `os.replace` 成正式
`revisions/<rev>`；`replace_document_content` 之后才 `BEGIN IMMEDIATE`（`:365`）。DB 失败只 `connection.rollback()`
（`:508-510`），**不删除已发布的 revision 目录** → 磁盘留下没有任何行引用的孤儿目录。首次入库路径相反：
`ingest_parsed_document` 在异常时 `shutil.rmtree(document_dir)`（`:313-316`）。两者顺序不一致，见 §6。

### 4.3 同一实体有多个写入口

| 实体 | 写入口 |
| --- | --- |
| `weakness_items` | `app/services/answer_service.py:331`（insert）、`:348,357`（update + review_status）；`app/services/review_validation_service.py:265,302`（update + review_status） |
| `review_tasks` | 7 处，跨 3 个服务：`app/services/review_task_service.py:165,287,508,536`；`app/services/review_validation_service.py:290`；`app/services/recall_service.py:220,260` |
| `documents` | `app/services/document_ingestion.py:432,505`、`app/services/document_processor.py:89`、迁移 `app/storage/database.py:276` |

这些写入目前都是「经 storage 原语、在某个服务自己的事务里」完成的，尚未收敛成唯一所有者。

### 4.4 跨模块私有符号引用（G7 未实现）

`app/services/goal_objective_service.py:22`（`_build_learning_unit_evidence_scope`）、
`app/services/ai_learning_service.py:15-16`（`_parse_candidates`、`_now`、`readonly`、`delivery`）、
`app/services/action_session_service.py:83-84,127`（`traces._decode_trace`/`_decode_event`/`_read_connection`）、
`app/services/instrument_objective_service.py:209`（`questions._build_llm_context_chunks`）、
`app/services/source_traceability.py:22`（`_docx_paragraph_text`）。

### 4.5 facade 不完整

`app/services/__init__.py` 只重导出 31 个业务模块中的 12 个，**19 个未被 facade 导出**
（`review_task_service`、`recall_service`、`decision_trace_service`、`evidence_*`、`document_reading` …），
调用方因此混用 `from app.services import X` 与 `from app.services.<module> import Y` 两种风格。
`__all__` 只存在于两个包 `__init__.py`（`app/services/__init__.py`、`app/storage/__init__.py`），31 个业务模块都没有。

### 4.6 前端硬编码与取消能力

- 后端端口 `8010` 硬编码：`src/lib/api.ts:35`、`src/lib/desktop-api.ts:7,227,233,239,246`（`checkBackendHealth` 默认值）。
- 业务请求无取消：全仓唯一 `AbortController` 在 `src/lib/desktop-api.ts:104`，只用于超时；`src/lib/api.ts` 的请求没有
  signal，页面切换无法中止在途请求（`useDocument`/`useStudySession` 用 `cancelled` 标志丢弃结果，不取消网络请求）。

## 5. 复用规则

1. **先找所有者，再动手**。按 §2 定位归属；同一职责已有所有者时改所有者，不另起一份。
2. **不复制业务状态机**。ReviewTask 状态决策只在 `app/services/review_task_service.py::reconcile_decision`；
   E2 转换只在 `app/services/review_validation_service.py::submit_review_validation`；队列文案只在
   `src/lib/review-task-status.ts`；资料身份规则只在 `src/lib/use-current-document-id.ts`。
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
  API 层自持事务是债务（§4.1），不是合法形态。
- **失败即回滚**：服务 `except` 后 `rollback()` 再原样抛出（`app/services/review_task_service.py:347,429,499`）。
  读接口不写库：`app/api/**` 的 26 个 GET handler 无一个打开可写连接；全仓只有 `app/storage/database.py` 构造
  `?mode=ro`，任何只读读取都经同一实现。
- **跨资源副作用**（SQLite + 文件系统）没有分布式事务。现有两条路径顺序不同：
  - 首次入库：先写 `documents/<id>/` 下 sidecar，失败 `shutil.rmtree` 整个目录
    （`app/services/document_ingestion.py:313-316`）→ 文件与库不会各留一半；
  - reprocess：先 `os.replace` 发布 `revisions/<rev>`（`:189-213`），再 `BEGIN IMMEDIATE`（`:365`）；DB 失败只回滚库
    （`:508-510`），已发布目录成为孤儿（§4.2）。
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
4. **API 层的裸 SQL、`app.storage` 直连与自持事务**（§4.1）没有任何静态规则覆盖——G2 只禁止 services→api，方向相反。
5. **跨模块私有符号引用**（§4.4）：G7 未实现，`_` 前缀符号被跨模块调用不会被门禁发现。
6. **facade 不完整**（§4.5）：同一模块存在两种导入风格，无法用门禁判定「应当从 facade 进来」。
7. **事务所有权**没有静态检查：谁 `BEGIN`、谁 `commit`、异常是否回滚，只能靠评审读代码；G1–G6 都看不见。
8. **跨资源一致性**（§4.2）：SQLite 与 sidecar 文件不共享事务，孤儿目录/孤儿文件的窗口只能靠顺序约定 + 评审。
9. **前端分层单向性**没有门禁：`lib → pages` 反向导入只能靠评审发现。
10. **函数体延迟导入**绕过 G6（`ARCHITECTURE_GATE.md` 已声明该边界），可用来隐藏常态依赖。
