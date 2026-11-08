import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  WorkspaceApiError,
  getWorkspaceSnapshot,
  putWorkspaceSnapshot,
  snapshotPath,
} from './workspaces'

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

beforeEach(() => {
  transport.send.mockReset()
})

describe('工作区快照 client', () => {
  it('GET 解码 revision / schemaVersion / payload / resetRequired', async () => {
    transport.send.mockResolvedValueOnce(
      respond(200, {
        workspaceId: 'ws_1',
        revision: 4,
        schemaVersion: 1,
        updatedAt: '2026-11-05T10:00:00Z',
        payload: { layout: { kind: 'pane', paneId: 'pane_1' } },
        resetRequired: false,
      }),
    )

    const snapshot = await getWorkspaceSnapshot('ws_1')

    expect(transport.send).toHaveBeenCalledWith({
      method: 'GET',
      path: '/api/workspaces/ws_1/snapshot',
    })
    expect(snapshot).toEqual({
      workspaceId: 'ws_1',
      revision: 4,
      schemaVersion: 1,
      updatedAt: '2026-11-05T10:00:00Z',
      payload: { layout: { kind: 'pane', paneId: 'pane_1' } },
      resetRequired: false,
    })
  })

  it('坏快照用 resetRequired + payload=null 表达', async () => {
    transport.send.mockResolvedValueOnce(
      respond(200, {
        workspaceId: 'ws_1',
        revision: 9,
        schemaVersion: 99,
        updatedAt: null,
        payload: null,
        resetRequired: true,
      }),
    )

    const snapshot = await getWorkspaceSnapshot('ws_1')
    expect(snapshot.payload).toBeNull()
    expect(snapshot.resetRequired).toBe(true)
    expect(snapshot.revision).toBe(9)
  })

  it('404 变成带状态码的领域错误（首次使用由上层判定）', async () => {
    transport.send.mockResolvedValueOnce(
      respond(404, { detail: { code: 'RESOURCE_NOT_FOUND', message: '没有工作区快照' } }),
    )

    await expect(getWorkspaceSnapshot('ws_1')).rejects.toMatchObject({
      name: 'WorkspaceApiError',
      status: 404,
      code: 'RESOURCE_NOT_FOUND',
    })
  })

  it('PUT 带 expectedRevision 与 payload，路径对 id 做编码', async () => {
    transport.send.mockResolvedValueOnce(
      respond(200, { workspaceId: 'ws/1', revision: 5, updatedAt: '2026-11-05T10:05:00Z' }),
    )

    const saved = await putWorkspaceSnapshot('ws/1', {
      revision: 5,
      expectedRevision: 4,
      schemaVersion: 1,
      payload: { panes: [] },
    })

    expect(transport.send).toHaveBeenCalledWith({
      method: 'PUT',
      path: '/api/workspaces/ws%2F1/snapshot',
      json: {
        revision: 5,
        expectedRevision: 4,
        schemaVersion: 1,
        payload: { panes: [] },
      },
    })
    expect(saved).toEqual({
      workspaceId: 'ws/1',
      revision: 5,
      updatedAt: '2026-11-05T10:05:00Z',
    })
  })

  it('409 保留 REVISION_CONFLICT 与 currentRevision，不静默改写', async () => {
    transport.send.mockResolvedValueOnce(
      respond(409, {
        detail: {
          code: 'REVISION_CONFLICT',
          message: '布局已在其它窗口更新',
          details: { currentRevision: 7 },
        },
      }),
    )

    await expect(
      putWorkspaceSnapshot('ws_1', {
        revision: 5,
        expectedRevision: 4,
        schemaVersion: 1,
        payload: {},
      }),
    ).rejects.toMatchObject({
      status: 409,
      code: 'REVISION_CONFLICT',
      details: { currentRevision: 7 },
      message: '布局已在其它窗口更新',
    })
  })

  it('响应格式不对时给出可读错误，而不是把坏数据传下去', async () => {
    transport.send.mockResolvedValueOnce(respond(200, { revision: 'four' }))

    const error = await getWorkspaceSnapshot('ws_1').catch((reason: unknown) => reason)
    expect(error).toBeInstanceOf(WorkspaceApiError)
    expect((error as Error).message).toContain('格式不正确')
  })

  it('非 JSON 响应体同样被拒绝', async () => {
    transport.send.mockResolvedValueOnce(respond(200, '<html>oops</html>'))

    await expect(getWorkspaceSnapshot('ws_1')).rejects.toThrow('不是合法 JSON')
  })

  it('传输层错误原样抛出（上层据此判定可重试）', async () => {
    transport.send.mockRejectedValueOnce(new TypeError('Failed to fetch'))

    await expect(getWorkspaceSnapshot('ws_1')).rejects.toBeInstanceOf(TypeError)
  })

  it('snapshotPath 只接受稳定 id 形式', () => {
    expect(snapshotPath('ws_1')).toBe('/api/workspaces/ws_1/snapshot')
  })
})
