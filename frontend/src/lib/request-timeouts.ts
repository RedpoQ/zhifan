/**
 * 前端等待上限：每条慢路由的「后端预算 + 一个固定余量」。
 *
 * 为什么需要它（#149 R-02）：传输层默认上限只是「调用方没声明」时的兜底，不是
 * 任何一条路由的预算——HTTP 与 IPC 的兜底同为 60 s，见
 * `transport.ts::HTTP_DEFAULT_TIMEOUT_MS` 与 `src-tauri/src/lib.rs::IPC_DEFAULT_TIMEOUT`。
 * 解释器生成要 120 s、练习包生成要做两次模型调用、run 启动要等 launch 握手——
 * 这些请求如果吃默认值，就是**前端先判死、后端还在跑**：
 * 用户看到「响应超时，请重试」，而后端的写和模型调用照旧发生，重试即第二次执行。
 *
 * 所有者约定：**时长归后端**。这里不出现独立设定的数字，只做
 * 「后端预算 × 尝试次数 + {@link REQUEST_BUDGET_MARGIN_MS}」的推导，每个动作的
 * 超时与尝试次数来自 `model-budgets.generated.ts`，而它是
 * `backend/app/services/model_budget.py` 生成出来的（#527）。动作的预算变了，改的是
 * 那个登记表，再跑 `python3 backend/scripts/generate_model_budgets.py`；这里不重新推导。
 *
 * 不在这里的办法：把所有请求都拉到 120 s。默认值要覆盖的是「一次 30 s 模型调用」，
 * 拉长它只会让真正挂住的请求更晚报错。
 */

import { MODEL_ACTION_BUDGETS, type ModelAction } from '@/lib/model-budgets.generated'

/** 本地进程、序列化与 IPC 帧往返要给后端预算留的余量。 */
export const REQUEST_BUDGET_MARGIN_MS = 10_000

/**
 * 一条路由的等待上限：最多 {@link ModelAction} 次尝试，每次吃满后端超时，再加余量。
 */
export function requestWindowMs(action: ModelAction): number {
  const row = MODEL_ACTION_BUDGETS[action]
  return row.timeoutSeconds * 1000 * row.attempts + REQUEST_BUDGET_MARGIN_MS
}

/**
 * `POST /api/artifacts/explainers` —— 一次解释器模型调用（`explainer`）。
 */
export const EXPLAINER_GENERATION_TIMEOUT_MS = requestWindowMs('explainer')

/**
 * `POST /api/study-threads/{threadId}/practice-pack` —— 一次请求最多两次模型调用
 * （`practice_pack` 的 `attempts`：第一次加一次带规则反馈的重试）。
 */
export const PRACTICE_PACK_TIMEOUT_MS = requestWindowMs('practice_pack')

/**
 * `POST /api/learning-units/{id}/generate-questions` —— 一次模型调用
 * （`question_generation`；实测 33.9 s / 42.6 s，旧路径吃传输默认值时前端先判超时，#522）。
 */
export const QUESTION_GENERATION_TIMEOUT_MS = requestWindowMs('question_generation')

/**
 * `POST /api/agent/runs`
 *
 * 不是模型动作：这是 `backend/app/services/agent/dsh_launch.py::initialize_timeout_seconds = 30`
 * 的 launch 握手上限（run 本身是 202 + 轮询，不占这个窗口）。它留在前端是因为它不属于
 * 模型预算登记表；改动时同时改这两处。
 */
export const AGENT_RUN_START_TIMEOUT_MS = 30_000 + REQUEST_BUDGET_MARGIN_MS

/**
 * 下面三条是**前端声明**的窗口，不是从后端推导出来的（#538）。
 *
 * 它们都不是模型动作（本地解析 / 本地抽取 / 本地整库复制），所以推导不到
 * `model-budgets.generated.ts`；后端也没有对应的上限可以引用——
 * `backend/app/services/document_ingestion.py`、`pdf_parser.py`、`backup_service.py`
 * 里都没有 timeout 常量，请求会在后端一直跑下去，直到前端这一侧超时放弃。这正是
 * 「前端先判死、后端还在写」的形状（#149 R-02），所以窗口只能由前端声明，并在这里
 * 写明它的依据。
 *
 * 三条都**不低于**传输层兜底（`transport.ts::HTTP_DEFAULT_TIMEOUT_MS = 60_000`）：
 * 兜底是「调用方忘了声明」时的值，不是任何一条路由的预算。倍数关系与「不低于兜底」
 * 由 `request-timeouts.test.ts` 钉住——兜底变了，那里会红。
 */

/**
 * `POST /api/documents/{id}/reprocess` —— 用本地 PDF 解析器把一份资料重新解析一遍
 * （`backend/app/api/documents.py:722` → `document_processor.reprocess_document`）。
 * 它慢的原因很直接：这条路由本身就是一次解析——页数多、扫描版、要重新抽文本与结构时，
 * 几十秒是常态。
 *
 * 数字依据：后端没有上限，这是前端声明的窗口，取 60 s 兜底的 2 倍。一次单份资料的
 * 解析不会比一次整份上传（`HTTP_UPLOAD_TIMEOUT_MS = 180_000`，只算传输）更久，但它
 * 明确会超过 60 s，所以不能继续吃兜底。
 */
export const DOCUMENT_REPROCESS_TIMEOUT_MS = 120_000

/**
 * `POST /api/documents/{id}/generate-learning-units` —— 本地抽取 + 教学单元切分的
 * 显式组织动作（`frontend/src/lib/api.ts::generateLearningUnits`），不调用模型。
 *
 * 数字依据：后端没有上限，这是前端声明的窗口，取 60 s 兜底的 3 倍：它比 reprocess 多做
 * 一步（在解析结果上做抽取与单元切分），因此窗口严格大于
 * {@link DOCUMENT_REPROCESS_TIMEOUT_MS}，并与整份文档上传的窗口
 * （`HTTP_UPLOAD_TIMEOUT_MS = 180_000`）同量级。
 */
export const LEARNING_UNIT_GENERATION_TIMEOUT_MS = 180_000

/**
 * `POST /api/backups/{snapshotId}/restore` —— 从本机备份恢复（#713：
 * `backend/app/services/backup_restore_service.py::restore_backup`）：校验清单与每个
 * 文件哈希、复制整份数据根到数据目录、重写资料路径并跑启动迁移，规模和创建备份同一量级。
 *
 * 数字依据：后端没有上限，与 {@link BACKUP_CREATE_TIMEOUT_MS} 同取 60 s 兜底的 6 倍：
 * 它同样复制整个数据根（另一方向），且多了哈希校验与迁移，不能吃默认兜底。
 */
export const BACKUP_RESTORE_TIMEOUT_MS = 360_000

/**
 * `POST /api/backups` —— 发布一次备份快照（`backend/app/services/backup_service.py::create_backup`）：
 * 把整个数据根（SQLite 库 + 每个资料原文件）逐个 `shutil.copy2` 进 staging，再写清单、
 * 逐文件算 sha256、写 `integrity_check` 结果，最后发布。
 *
 * 数字依据：后端没有上限，这是前端声明的窗口，取 60 s 兜底的 6 倍。它比另两条大是
 * 有理由的：那两条的时长跟**一份**资料走，这条跟**整个数据根**走——资料越多、文件越大，
 * 复制 + 哈希的总量线性增长。三个数字不拍成同一个，就是为了让这个差别留在注释里。
 */
export const BACKUP_CREATE_TIMEOUT_MS = 360_000
