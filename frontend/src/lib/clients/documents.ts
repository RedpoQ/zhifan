/**
 * 资料域 client：本切片只放**资料内问答**（`POST /api/documents/{document_id}/ask`）。
 *
 * 边界：
 * - 只经 `lib/transport.ts` 的 `getTransport()`（浏览器走 HTTP，桌面走 IPC），本文件
 *   不 `fetch`、不 `invoke`（gate G9 / 架构契约 §2.2）；
 * - 错误码到文案的映射留在 `lib/api-errors.ts`：这里只把后端的
 *   `{ detail: { code, message, reason } }` 取出来交给 `createApiError`，所以
 *   `503 MODEL_NOT_CONFIGURED` 在这里就变成 `ModelNotConfiguredError`（带 `reason`），
 *   调用方不需要自己比状态码，也不会把「没配模型」误读成「没检索到」；
 * - 形状按后端冻结模型手写（`backend/app/api/documents.py` 的 `AskRequest` /
 *   `CitationItem` / `AskResponse`）：引用是**后端检索结果**，不由前端拼装
 *   （`DESIGN.md` §5「原文依据展示必须来自真实 source_refs」）。
 *
 * 不做流式、不做会话历史、不做多轮：一次一问，一问一答。
 */
import { createApiError } from '@/lib/api-errors'
import { getTransport, type TransportResponse } from '@/lib/transport'

/** 单条原文出处（后端 `CitationItem`，`quote` 是 chunk 前 160 字）。 */
export type AskCitation = {
  /** 引用所在页；后端给的是 chunk 的真实 `page_start`，不是前端推算。 */
  pageNumber: number
  chunkId: string
  quote: string
}

/**
 * 后端 `DocumentAnswer.status` 的三个取值：
 * - `answered`：有引用也有模型回答；
 * - `no_context`：检索没有命中，后端把 `answer` 换成一句说明，不调用模型；
 * - `llm_failed`：检索到了但模型失败，接口本身返回 502。
 */
export type AskStatus = 'answered' | 'no_context' | 'llm_failed'

export type AskResponse = {
  documentId: string
  /** 后端回显的是**去空白后**的问题。 */
  question: string
  answer: string
  citations: AskCitation[]
  status: AskStatus
  errorMessage: string | null
}

/**
 * 检索条数：后端允许 1–10（`AskRequest.topK: ge=1, le=10`，默认 5）。
 *
 * 固定取后端默认值 5，不做成用户可调项：本切片一次一问，条数调大只会让引用列表
 * 盖住正文，而「多找几条」并不能让引用更可信。
 */
export const ASK_TOP_K = 5

const FALLBACK_MESSAGE = '提问失败，请稍后重试'

type ErrorDetail = { code?: unknown; message?: unknown; reason?: unknown }

function readError(response: TransportResponse): {
  code: string | undefined
  message: string
  reason: string | undefined
} {
  let parsed: unknown
  try {
    parsed = JSON.parse(response.text)
  } catch {
    return { code: undefined, message: FALLBACK_MESSAGE, reason: undefined }
  }

  const detail = (parsed as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string' && detail) {
    return { code: undefined, message: detail, reason: undefined }
  }
  const record = (detail && typeof detail === 'object' ? detail : null) as ErrorDetail | null

  return {
    code: typeof record?.code === 'string' ? record.code : undefined,
    message:
      typeof record?.message === 'string' && record.message ? record.message : FALLBACK_MESSAGE,
    reason: typeof record?.reason === 'string' ? record.reason : undefined,
  }
}

/**
 * 问这份资料一个问题。
 *
 * 空问题由界面先拦下（不发请求）；这里不重复判定，只负责把后端的
 * `422 INVALID_QUESTION` 原样映射成可读错误。
 */
export async function askDocument(
  documentId: string,
  question: string,
  topK: number = ASK_TOP_K,
): Promise<AskResponse> {
  const response = await getTransport().send({
    method: 'POST',
    path: `/api/documents/${encodeURIComponent(documentId)}/ask`,
    json: { question, topK },
  })

  if (response.status < 200 || response.status >= 300) {
    const { code, message, reason } = readError(response)
    // 不包一层领域错误：`MODEL_NOT_CONFIGURED` 的类型身份由 `api-errors.ts` 给出，
    // 包一层会让 `isModelNotConfiguredError` 失效。
    throw createApiError(code, message, reason)
  }

  return JSON.parse(response.text) as AskResponse
}
