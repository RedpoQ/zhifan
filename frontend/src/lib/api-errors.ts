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

export function createApiError(code: string | undefined, message: string): Error {
  if (code === CONTENT_REVISION_SUPERSEDED_CODE) {
    return new ContentRevisionSupersededError()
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
