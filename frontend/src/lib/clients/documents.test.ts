import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { isModelNotConfiguredError } from '@/lib/api-errors'
import { ASK_TOP_K, askDocument, type AskResponse } from './documents'

const transport = vi.hoisted(() => ({
  send: vi.fn(),
  kind: 'http' as const,
}))

vi.mock('@/lib/transport', () => ({
  getTransport: () => transport,
}))

function respond(status: number, body: unknown): { status: number; contentType: string; text: string } {
  return {
    status,
    contentType: 'application/json',
    text: typeof body === 'string' ? body : JSON.stringify(body),
  }
}

const ANSWER: AskResponse = {
  documentId: 'doc_1',
  question: '资料讲了什么',
  answer: '资料讲了三步训练流程。',
  citations: [{ pageNumber: 3, chunkId: 'chunk_1', quote: '三步训练流程' }],
  status: 'answered',
  errorMessage: null,
}

beforeEach(() => {
  transport.send.mockReset()
})

afterEach(() => {
  vi.clearAllMocks()
})

describe('askDocument', () => {
  it('POST 到资料的 ask 接口，并按后端形状原样返回引用', async () => {
    transport.send.mockResolvedValueOnce(respond(200, ANSWER))

    const result = await askDocument('doc_1', '资料讲了什么')

    expect(transport.send).toHaveBeenCalledWith({
      method: 'POST',
      path: '/api/documents/doc_1/ask',
      json: { question: '资料讲了什么', topK: ASK_TOP_K },
    })
    expect(result).toEqual(ANSWER)
    // 引用只用后端的真实字段，不由前端补写。
    expect(result.citations[0]).toEqual({ pageNumber: 3, chunkId: 'chunk_1', quote: '三步训练流程' })
  })

  it('把 503 MODEL_NOT_CONFIGURED 映射成共用的未配置错误（带 reason）', async () => {
    transport.send.mockResolvedValueOnce(
      respond(503, {
        detail: {
          code: 'MODEL_NOT_CONFIGURED',
          reason: 'no_profile',
          message: '还没有可用的模型。',
          settingsPath: '/settings?tab=settings-learning',
        },
      }),
    )

    const error = await askDocument('doc_1', '资料讲了什么').catch((reason: unknown) => reason)

    expect(isModelNotConfiguredError(error)).toBe(true)
    expect(isModelNotConfiguredError(error) && error.reason).toBe('no_profile')
  })

  it('422 空问题透出后端可读文案，而不是吞成通用失败', async () => {
    transport.send.mockResolvedValueOnce(
      respond(422, { detail: { code: 'INVALID_QUESTION', message: '问题不能为空。' } }),
    )

    await expect(askDocument('doc_1', '   ')).rejects.toThrow('问题不能为空。')
  })

  it('非 JSON 的错误体退回一句可读文案', async () => {
    transport.send.mockResolvedValueOnce(respond(500, 'boom'))

    await expect(askDocument('doc_1', '资料讲了什么')).rejects.toThrow('提问失败，请稍后重试')
  })
})
