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
 * 「后端预算 + {@link REQUEST_BUDGET_MARGIN_MS}」的推导，且每个常量旁边写明它的
 * Python 出处；后端预算变了，改的是那个常量，这里是重新推导一次。
 *
 * 不在这里的办法：把所有请求都拉到 120 s。默认值要覆盖的是「一次 30 s 模型调用」，
 * 拉长它只会让真正挂住的请求更晚报错。
 */

/** 本地进程、序列化与 IPC 帧往返要给后端预算留的余量。 */
export const REQUEST_BUDGET_MARGIN_MS = 10_000

/**
 * `POST /api/artifacts/explainers`
 *
 * 后端：`backend/app/services/explainer_model_call.py::EXPLAINER_TIMEOUT_SECONDS = 120`
 * （一次解释器模型调用）。
 */
export const EXPLAINER_GENERATION_TIMEOUT_MS = 120_000 + REQUEST_BUDGET_MARGIN_MS

/**
 * `POST /api/study-threads/{threadId}/practice-pack`
 *
 * 后端：`backend/app/services/study_thread_pack_generation.py::MAX_GENERATION_ATTEMPTS = 2`，
 * 每次调用的 `timeout_seconds=120.0`（`study_thread_coaching.generate_structured_pack`）。
 * 一次请求最多两次模型调用，所以预算是 2 × 120 s。
 */
export const PRACTICE_PACK_TIMEOUT_MS = 2 * 120_000 + REQUEST_BUDGET_MARGIN_MS

/**
 * `POST /api/learning-units/{id}/generate-questions`
 *
 * 后端：`backend/app/services/question_llm_service.py::QUESTION_GENERATION_TIMEOUT_SECONDS = 120`
 * （一次模型调用；实测 33.9 s / 42.6 s。旧路径吃传输默认值，后端还在跑、
 * 前端先判超时，用户拿不到那一题 —— #522）。
 */
export const QUESTION_GENERATION_TIMEOUT_MS = 120_000 + REQUEST_BUDGET_MARGIN_MS

/**
 * `POST /api/agent/runs`
 *
 * 后端：`backend/app/services/agent/dsh_launch.py::initialize_timeout_seconds = 30`
 * （launch 握手上限；run 本身是 202 + 轮询，不占这个窗口）。
 */
export const AGENT_RUN_START_TIMEOUT_MS = 30_000 + REQUEST_BUDGET_MARGIN_MS
