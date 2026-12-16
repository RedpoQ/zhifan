import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ModelNotConfiguredError } from '@/lib/api-errors'

import {
  ArtifactApiError,
  artifactPath,
  getArtifact,
  getUnitExplanation,
  submitArtifactAnswer,
} from './artifacts'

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

const VIEW = {
  artifactId: 'art_0123456789abcdef0123456789abcdef',
  kind: 'openui',
  title: '教我二分查找',
  rendererKind: 'openui',
  schemaVersion: 1,
  catalogVersion: 1,
  raw: '{"root":{"components":[]}}',
  document: { root: { components: [] } },
  sources: [{ kind: 'document', id: 'doc_1' }],
  ephemeral: false,
  revision: 1,
  runId: 'run_1',
  createdAt: '2026-11-06T01:00:00+00:00',
  updatedAt: '2026-11-06T01:00:00+00:00',
}

beforeEach(() => {
  transport.send.mockReset()
})

describe('artifact client', () => {
  it('GET 走传输层，路径对 id 做编码', async () => {
    transport.send.mockResolvedValueOnce(respond(200, VIEW))

    const view = await getArtifact('art_1')

    expect(transport.send).toHaveBeenCalledWith({
      method: 'GET',
      path: '/api/artifacts/art_1',
    })
    expect(view).toEqual(VIEW)
  })

  it('把组件树原样交给调用方，不在这里校验或改写', async () => {
    const nonsense = { not: 'a component tree', nested: [1, null, { deep: true }] }
    transport.send.mockResolvedValueOnce(respond(200, { ...VIEW, document: nonsense }))

    const view = await getArtifact('art_1')

    expect(view.document).toEqual(nonsense)
  })

  it('404 变成带冻结错误码与状态的领域错误', async () => {
    transport.send.mockResolvedValueOnce(
      respond(404, { detail: { code: 'RESOURCE_NOT_FOUND', message: '交互内容不存在。' } }),
    )

    const error = await getArtifact('art_1').catch((reason: unknown) => reason)

    expect(error).toBeInstanceOf(ArtifactApiError)
    expect(error).toMatchObject({
      name: 'ArtifactApiError',
      status: 404,
      code: 'RESOURCE_NOT_FOUND',
      message: '交互内容不存在。',
    })
  })

  it('文案映射复用既有实现，不在 client 里重写 code 表', async () => {
    transport.send.mockResolvedValueOnce(
      respond(500, { detail: { code: 'PROVIDER_UNAVAILABLE', message: '模型服务不可用' } }),
    )

    await expect(getArtifact('art_1')).rejects.toMatchObject({
      status: 500,
      code: 'PROVIDER_UNAVAILABLE',
      message: '模型服务不可用',
    })
  })

  it('非 JSON 错误体只保留 HTTP 状态，不回显原始文本', async () => {
    transport.send.mockResolvedValueOnce(respond(502, '<html>bad gateway</html>'))

    const error = await getArtifact('art_1').catch((reason: unknown) => reason)

    expect(error).toBeInstanceOf(ArtifactApiError)
    expect((error as ArtifactApiError).code).toBeNull()
    expect((error as ArtifactApiError).message).toContain('HTTP 502')
    expect((error as ArtifactApiError).message).not.toContain('bad gateway')
  })

  it('响应不是合法 JSON 时给出可读错误', async () => {
    transport.send.mockResolvedValueOnce(respond(200, '<html>oops</html>'))

    await expect(getArtifact('art_1')).rejects.toThrow('不是合法 JSON')
  })

  it('空响应体同样被拒绝', async () => {
    transport.send.mockResolvedValueOnce(respond(200, ''))

    await expect(getArtifact('art_1')).rejects.toBeInstanceOf(ArtifactApiError)
  })

  it('传输层错误原样抛出（不含自己的一层分类）', async () => {
    transport.send.mockRejectedValueOnce(new TypeError('Failed to fetch'))

    await expect(getArtifact('art_1')).rejects.toBeInstanceOf(TypeError)
  })

  it('按工作台请求检查模型，并保留服务端的配置失败原因', async () => {
    transport.send.mockResolvedValueOnce(respond(503, {
      detail: {
        code: 'MODEL_NOT_CONFIGURED',
        reason: 'no_credential',
        message: '还没有可用的模型。',
        settingsPath: '/settings?tab=settings-learning',
      },
    }))
    const check = getUnitExplanation({ studyThreadId: 'thread-1', checkModel: true })
    await expect(check).rejects.toBeInstanceOf(ModelNotConfiguredError)
    await expect(check).rejects.toMatchObject({ reason: 'no_credential' })
    expect(transport.send).toHaveBeenLastCalledWith({
      method: 'GET',
      path: '/api/artifacts/explainers',
      query: { studyThreadId: 'thread-1', checkModel: 'true' },
    })

    transport.send.mockResolvedValueOnce(respond(404, {
      detail: { code: 'RESOURCE_NOT_FOUND', message: '该章节还没有生成讲解。' },
    }))
    await expect(getUnitExplanation({ studyThreadId: 'thread-1' })).rejects.toMatchObject({ status: 404 })
    expect(transport.send).toHaveBeenLastCalledWith({
      method: 'GET',
      path: '/api/artifacts/explainers',
      query: { studyThreadId: 'thread-1' },
    })
  })

  it('artifactPath 对 id 做百分号编码', () => {
    expect(artifactPath('art_1')).toBe('/api/artifacts/art_1')
    expect(artifactPath('art/1')).toBe('/api/artifacts/art%2F1')
  })
})

describe('artifact submission hint payload', () => {
  it('sends explicit hintUsed booleans', async () => {
    transport.send.mockResolvedValue({
      status: 200,
      contentType: 'application/json',
      text: JSON.stringify({ status: 'applied', observation: {}, activityId: 'a', feedback: {} }),
    })
    await submitArtifactAnswer({
      artifactId: 'art_1',
      revision: 1,
      componentId: 'q1',
      answer: { kind: 'short-answer', text: '答' },
      submittedAt: '2026-11-16T12:00:00Z',
    })
    expect(transport.send).toHaveBeenLastCalledWith(
      expect.objectContaining({
        json: expect.objectContaining({ hintUsed: false }),
      }),
    )
    await submitArtifactAnswer({
      artifactId: 'art_1',
      revision: 1,
      componentId: 'q1',
      answer: { kind: 'short-answer', text: '答' },
      hintUsed: true,
      submittedAt: '2026-11-16T12:00:00Z',
    })
    expect(transport.send).toHaveBeenLastCalledWith(
      expect.objectContaining({
        json: expect.objectContaining({ hintUsed: true }),
      }),
    )
  })
})
