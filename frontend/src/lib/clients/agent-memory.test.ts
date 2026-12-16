import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  getMemoryControls,
  grantMemorySource,
  revokeMemorySource,
} from './agent'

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
    text: typeof body === 'string' ? body : JSON.stringify(body),
  }
}

const CONTROL = {
  id: 'memctl_1',
  action: 'grant',
  scopeKey: 'scope-1',
  sourceRef: 'weakness_items:w-1',
  createdAt: '2026-01-02T00:00:00+00:00',
}

beforeEach(() => {
  transport.send.mockReset()
})

describe('agent memory control client', () => {
  it('lists controls for the exact selected scope', async () => {
    transport.send.mockResolvedValueOnce(
      respond(200, { scopeKey: 'scope-1', grants: [CONTROL], revocations: [] }),
    )

    await expect(
      getMemoryControls({
        documentId: 'doc-1',
        learningUnitId: 'unit-1',
        studyThreadId: 'thr-1',
      }),
    ).resolves.toEqual({ scopeKey: 'scope-1', grants: [CONTROL], revocations: [] })

    expect(transport.send).toHaveBeenCalledWith({
      method: 'GET',
      path: '/api/agent/memory/controls',
      query: {
        documentId: 'doc-1',
        learningUnitId: 'unit-1',
        studyThreadId: 'thr-1',
      },
    })
  })

  it('grants a source only for the resolved scope payload', async () => {
    transport.send.mockResolvedValueOnce(respond(200, CONTROL))

    await grantMemorySource({
      documentId: 'doc-1',
      learningUnitId: 'unit-1',
      sourceRef: 'weakness_items:w-1',
    })

    expect(transport.send).toHaveBeenCalledWith({
      method: 'POST',
      path: '/api/agent/memory/grant',
      json: {
        documentId: 'doc-1',
        learningUnitId: 'unit-1',
        sourceRef: 'weakness_items:w-1',
      },
    })
  })

  it('revokes a source by stable ref', async () => {
    transport.send.mockResolvedValueOnce(
      respond(200, { ...CONTROL, action: 'revoke', scopeKey: '*' }),
    )

    await revokeMemorySource('weakness_items:w-1')

    expect(transport.send).toHaveBeenCalledWith({
      method: 'POST',
      path: '/api/agent/memory/revoke',
      json: { sourceRef: 'weakness_items:w-1' },
    })
  })
})
