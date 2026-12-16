import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  ArtifactApiError,
  editArtifactRevision,
  getArtifact,
  listArtifactRevisions,
  listArtifactSubmissions,
  restoreArtifactRevision,
} from './artifacts'

const transport = vi.hoisted(() => ({
  send: vi.fn(),
  kind: 'http' as const,
}))

vi.mock('@/lib/transport', () => ({
  getTransport: () => transport,
}))

function respond(status: number, body: unknown) {
  return {
    status,
    contentType: 'application/json',
    text: JSON.stringify(body),
  }
}

const VIEW = {
  artifactId: 'art_1',
  kind: 'openui',
  title: '同图修改卡',
  rendererKind: 'openui',
  schemaVersion: 1,
  catalogVersion: 2,
  raw: '[]',
  document: { components: [] },
  sources: [],
  ephemeral: false,
  revision: 2,
  runId: null,
  createdAt: 't',
  updatedAt: 't',
}

beforeEach(() => {
  transport.send.mockReset()
})

describe('artifact revision client', () => {
  it('按修订读取与读取历史都不绕过传输层', async () => {
    transport.send.mockResolvedValueOnce(respond(200, VIEW))
    await getArtifact('art_1', undefined, 1)
    expect(transport.send).toHaveBeenLastCalledWith({
      method: 'GET',
      path: '/api/artifacts/art_1',
      query: { revision: '1' },
    })

    transport.send.mockResolvedValueOnce(respond(200, { artifactId: 'art_1', currentRevision: 2, revisions: [] }))
    await listArtifactRevisions('art_1')
    expect(transport.send).toHaveBeenLastCalledWith({
      method: 'GET',
      path: '/api/artifacts/art_1/revisions',
    })

    transport.send.mockResolvedValueOnce(respond(200, { artifactId: 'art_1', revision: 1, submissions: [] }))
    await listArtifactSubmissions('art_1', 1)
    expect(transport.send).toHaveBeenLastCalledWith({
      method: 'GET',
      path: '/api/artifacts/art_1/submissions',
      query: { revision: '1' },
    })
  })

  it('增量编辑与恢复都走追加写入口', async () => {
    const document = [{ id: 'q1', component: 'shortAnswer', props: { prompt: '新题面' } }]
    transport.send.mockResolvedValueOnce(respond(200, VIEW))
    await editArtifactRevision('art_1', {
      expectedRevision: 1,
      document,
      title: '新标题',
    })
    expect(transport.send).toHaveBeenLastCalledWith({
      method: 'POST',
      path: '/api/artifacts/art_1/revisions',
      json: { expectedRevision: 1, document, title: '新标题' },
    })

    transport.send.mockResolvedValueOnce(respond(200, VIEW))
    await restoreArtifactRevision('art_1', 1, 2)
    expect(transport.send).toHaveBeenLastCalledWith({
      method: 'POST',
      path: '/api/artifacts/art_1/revisions/1/restore',
      json: { expectedRevision: 2 },
    })
  })

  it('旧修订冲突映射冻结错误码，不另写文案表', async () => {
    transport.send.mockResolvedValueOnce(
      respond(409, { detail: { code: 'REVISION_CONFLICT', message: '交互内容版本已变化。' } }),
    )
    const error = await editArtifactRevision('art_1', {
      expectedRevision: 1,
      document: [],
    }).catch((reason: unknown) => reason)
    expect(error).toBeInstanceOf(ArtifactApiError)
    expect(error).toMatchObject({
      status: 409,
      code: 'REVISION_CONFLICT',
      message: '交互内容版本已变化。',
    })
  })
})
