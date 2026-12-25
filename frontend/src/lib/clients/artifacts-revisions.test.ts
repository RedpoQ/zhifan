import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getArtifact, listArtifactSubmissions } from './artifacts'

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
  it('按修订读取与历史作答都不绕过传输层', async () => {
    transport.send.mockResolvedValueOnce(respond(200, VIEW))
    await getArtifact('art_1', undefined, 1)
    expect(transport.send).toHaveBeenLastCalledWith({
      method: 'GET',
      path: '/api/artifacts/art_1',
      query: { revision: '1' },
    })

    transport.send.mockResolvedValueOnce(respond(200, { artifactId: 'art_1', revision: 1, submissions: [] }))
    await listArtifactSubmissions('art_1', 1)
    expect(transport.send).toHaveBeenLastCalledWith({
      method: 'GET',
      path: '/api/artifacts/art_1/submissions',
      query: { revision: '1' },
    })
  })
})
