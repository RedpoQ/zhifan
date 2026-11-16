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

export function createApiError(code: string | undefined, message: string): Error {
  if (code === CONTENT_REVISION_SUPERSEDED_CODE) {
    return new ContentRevisionSupersededError()
  }
  if (code === DOCUMENT_NOT_FOUND_CODE) {
    return new DocumentNotFoundError(message)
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
