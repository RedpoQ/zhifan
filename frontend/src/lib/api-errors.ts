import { modelGuidance, type ModelUnavailableReason } from '@/lib/model-guidance'

/**
 * The backend's frozen error-code table (`backend/app/api/agent.py::_ERROR_STATUS`).
 *
 * This is a projection of one table, so it lives in one place: every client that
 * parses an error body filters unknown codes through this set, and none of them
 * keeps its own copy. Adding a backend code is a deliberate edit here (and a red
 * test in `api-errors.test.ts` reminds you), not a silent drift between clients.
 */
export const AGENT_ERROR_CODES: ReadonlySet<string> = new Set([
  'RESOURCE_NOT_FOUND',
  'SOURCE_UNAVAILABLE',
  'REVISION_CONFLICT',
  'STALE_CONTEXT',
  'AUTHORIZATION_REQUIRED',
  // A credential was sent and refused by the gateway (401/403). Distinct from
  // MODEL_NOT_CONFIGURED (nothing configured) and PROVIDER_UNAVAILABLE (down).
  'AUTH_INVALID',
  // The credential was accepted but this model is not available to it (gateway
  // 403/404 naming the model). The action is to pick another model or check the
  // plan, not to re-enter the key (#173).
  'MODEL_NOT_ENTITLED',
  'MODEL_NOT_CONFIGURED',
  'PROVIDER_UNAVAILABLE',
  'MODEL_CAPABILITY_UNSUPPORTED',
  // The tool is known but this run's policy snapshot does not allow it.
  'tool_not_allowed',
  'IDEMPOTENCY_CONFLICT',
  'RUN_INTERRUPTED',
  'RUN_CANCELLED',
  'MIGRATION_REQUIRED',
  'MIGRATION_FAILED',
  // The run ended but its reply could not be saved to the conversation; the run
  // is failed, never completed, so this must not read as "the answer is fine".
  'TRANSCRIPT_PERSIST_FAILED',
  // One conversation has at most one active run.
  'CONVERSATION_BUSY',
  // The provider returned no text at all: failed, not completed.
  'EMPTY_RESPONSE',
  // This process is already running its maximum number of model tasks. Distinct
  // from CONVERSATION_BUSY (one conversation, one active run) and from
  // PROVIDER_UNAVAILABLE (the provider is down): retrying the same request
  // succeeds once one of them finishes (#1228).
  'MODEL_CONCURRENCY_LIMIT',
])

export const CONTENT_REVISION_SUPERSEDED_CODE = 'CONTENT_REVISION_SUPERSEDED'
export const CONTENT_REVISION_SUPERSEDED_MESSAGE =
  '资料已重新解析，旧学习内容不能继续执行，请返回当前资料。'

export class ContentRevisionSupersededError extends Error {
  readonly code = CONTENT_REVISION_SUPERSEDED_CODE

  constructor(message = CONTENT_REVISION_SUPERSEDED_MESSAGE) {
    super(message)
    this.name = 'ContentRevisionSupersededError'
  }
}

/**
 * 资料不存在（`DOCUMENT_NOT_FOUND`）。
 *
 * 分类放在这里而不是各个页面：会话指针的失效判定需要一个可识别的类型，
 * 而不是去匹配文案。`document-session` 只提供「清除」这个动作，谁触发由读到
 * 这个错误的读入口决定（见 `lib/use-document.ts`）。
 */
export const DOCUMENT_NOT_FOUND_CODE = 'DOCUMENT_NOT_FOUND'
export const DOCUMENT_NOT_FOUND_MESSAGE = '文档不存在，请重新上传'

export class DocumentNotFoundError extends Error {
  readonly code = DOCUMENT_NOT_FOUND_CODE

  constructor(message = DOCUMENT_NOT_FOUND_MESSAGE) {
    super(message)
    this.name = 'DocumentNotFoundError'
  }
}

export function isDocumentNotFoundError(
  error: unknown,
): error is DocumentNotFoundError {
  return error instanceof DocumentNotFoundError
    || (
      typeof error === 'object'
      && error !== null
      && 'code' in error
      && error.code === DOCUMENT_NOT_FOUND_CODE
    )
}

/**
 * 重新解析的两种「文件本身的结论」（#581）。
 *
 * 这两种结局的下一步与「稍后再试」完全不同：一个要换文件，一个要找回原始文件。
 * 所以码值要跟着错误走，页面才能选对文案，而不是去读服务端英文 message 或
 * 匹配中文串。码值本身不进用户可见文案。
 */
export const REPROCESS_NO_CHUNKS_CODE = 'NO_CHUNKS'
export const REPROCESS_SOURCE_FILE_MISSING_CODE = 'SOURCE_FILE_MISSING'

export class DocumentReprocessError extends Error {
  readonly code: string | undefined

  constructor(code: string | undefined, message: string) {
    super(message)
    this.name = 'DocumentReprocessError'
    this.code = code
  }
}

export function isDocumentReprocessError(
  error: unknown,
): error is DocumentReprocessError {
  return error instanceof DocumentReprocessError
}

/**
 * 重新解析失败的分类点：唯一入口是这里，不是各页面。
 *
 * 「资料不存在」继续用全站同一个类型（会话指针失效判定认它）；其余码值都随
 * {@link DocumentReprocessError} 返回，交给调用方决定下一步。
 */
export function createReprocessError(
  code: string | undefined,
  message: string,
): Error {
  if (code === DOCUMENT_NOT_FOUND_CODE) return new DocumentNotFoundError(message)
  return new DocumentReprocessError(code, message)
}

/**
 * 「没有可用模型」的唯一码值。
 *
 * `reason` 才是可执行的那一半：同一个码对应「没配置」「没选择」「没凭据」等
 * 不同动作，文案在 `lib/model-guidance.ts`。新代码只产生这一个码。
 */
export const MODEL_NOT_CONFIGURED_CODE = 'MODEL_NOT_CONFIGURED'

/**
 * 旧码值 → 同一件事。保留它们只为不炸掉旧客户端/旧缓存响应；**只在这里映射**，
 * 任何新代码都不得再产生这些码值。
 */
const LEGACY_MODEL_CODES: Record<string, ModelUnavailableReason> = {
  AI_DISABLED: 'ai_disabled',
  API_KEY_MISSING: 'no_credential',
  PROVIDER_NOT_CONFIGURED: 'no_profile',
  LLM_NOT_CONFIGURED: 'no_profile',
}

export class ModelNotConfiguredError extends Error {
  readonly code = MODEL_NOT_CONFIGURED_CODE
  readonly reason: ModelUnavailableReason

  constructor(reason: unknown, message?: string) {
    const guidance = modelGuidance(reason)
    super(message || guidance.detail)
    this.name = 'ModelNotConfiguredError'
    this.reason = guidance.reason
  }
}

export function isModelNotConfiguredError(
  error: unknown,
): error is ModelNotConfiguredError {
  return error instanceof ModelNotConfiguredError
    || (
      typeof error === 'object'
      && error !== null
      && 'code' in error
      && error.code === MODEL_NOT_CONFIGURED_CODE
    )
}

export function createApiError(
  code: string | undefined,
  message: string,
  reason?: string,
): Error {
  if (code === CONTENT_REVISION_SUPERSEDED_CODE) {
    return new ContentRevisionSupersededError()
  }
  if (code === DOCUMENT_NOT_FOUND_CODE) {
    return new DocumentNotFoundError(message)
  }
  if (code === MODEL_NOT_CONFIGURED_CODE) {
    return new ModelNotConfiguredError(reason, message)
  }
  if (code !== undefined && code in LEGACY_MODEL_CODES) {
    return new ModelNotConfiguredError(reason ?? LEGACY_MODEL_CODES[code], message)
  }
  return new Error(message)
}

export function isContentRevisionSupersededError(
  error: unknown,
): error is ContentRevisionSupersededError {
  return error instanceof ContentRevisionSupersededError
    || (
      typeof error === 'object'
      && error !== null
      && 'code' in error
      && error.code === CONTENT_REVISION_SUPERSEDED_CODE
    )
}
