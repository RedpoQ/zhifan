import { describe, expect, it, vi } from 'vitest'

import {
  WorkspaceApiError,
  type PutWorkspaceSnapshotInput,
  type SavedWorkspaceSnapshot,
  type WorkspaceSnapshotResponse,
} from '@/lib/clients/workspaces'
import {
  createServerSnapshotPort,
  snapshotPayload,
  WORKSPACE_NOT_INITIALIZED_MESSAGE,
  type WorkspaceSnapshotClient,
} from './server-snapshot-port'
import { emptyWorkspaceSnapshot } from './workspace-snapshot'

const DEFAULT_RESPONSE: WorkspaceSnapshotResponse = {
  workspaceId: 'ws_1',
  revision: 1,
  schemaVersion: 1,
  updatedAt: null,
  payload: null,
  resetRequired: false,
}

const DEFAULT_SAVED: SavedWorkspaceSnapshot = {
  workspaceId: 'ws_1',
  revision: 1,
  updatedAt: null,
}

function clientStub(
  overrides: {
    get?: () => Promise<WorkspaceSnapshotResponse>
    put?: (workspaceId: string, input: PutWorkspaceSnapshotInput) => Promise<SavedWorkspaceSnapshot>
  } = {},
) {
  return {
    getSnapshot: vi.fn(overrides.get ?? (async () => DEFAULT_RESPONSE)),
    putSnapshot: vi.fn(overrides.put ?? (async () => DEFAULT_SAVED)),
  } satisfies WorkspaceSnapshotClient
}

describe('服务端端口：读取', () => {
  it('没有 workspaceId 时不发请求，返回 unavailable', async () => {
    const client = clientStub()
    const port = createServerSnapshotPort({ workspaceId: null, client })

    const loaded = await port.load()

    expect(loaded).toEqual({
      status: 'unavailable',
      message: WORKSPACE_NOT_INITIALIZED_MESSAGE,
      retryable: false,
    })
    expect(client.getSnapshot).not.toHaveBeenCalled()
  })

  it('404 视为首次使用（absent）', async () => {
    const client = clientStub({
      get: async () => {
        throw new WorkspaceApiError('RESOURCE_NOT_FOUND', '没有快照', 404)
      },
    })
    const port = createServerSnapshotPort({ workspaceId: 'ws_1', client })

    expect(await port.load()).toEqual({ status: 'absent' })
  })

  it('resetRequired 变成 reset-required，不把 payload 交给上层', async () => {
    const client = clientStub({
      get: async () => ({
        workspaceId: 'ws_1',
        revision: 3,
        schemaVersion: 99,
        updatedAt: null,
        payload: null,
        resetRequired: true,
      }),
    })
    const port = createServerSnapshotPort({ workspaceId: 'ws_1', client })

    const loaded = await port.load()
    expect(loaded.status).toBe('reset-required')
  })

  it('读取时把路径上的 workspaceId 补回 payload（codec 需要它校验身份）', async () => {
    const client = clientStub({
      get: async () => ({
        workspaceId: 'ws_1',
        revision: 2,
        schemaVersion: 1,
        updatedAt: null,
        payload: { schemaVersion: 1, layout: { kind: 'pane', paneId: 'pane_1' }, panes: [] },
        resetRequired: false,
      }),
    })
    const port = createServerSnapshotPort({ workspaceId: 'ws_1', client })

    const loaded = await port.load()
    expect(loaded.status).toBe('loaded')
    if (loaded.status !== 'loaded') throw new Error(loaded.status)
    expect(loaded.revision).toBe(2)
    expect((loaded.value as { workspaceId?: string }).workspaceId).toBe('ws_1')
  })

  it('网络错误 → unavailable 且可重试；4xx → 不可重试', async () => {
    const network = createServerSnapshotPort({
      workspaceId: 'ws_1',
      client: clientStub({
        get: async () => {
          throw new TypeError('Failed to fetch')
        },
      }),
    })
    expect(await network.load()).toMatchObject({
      status: 'unavailable',
      retryable: true,
      message: 'Failed to fetch',
    })

    const forbidden = createServerSnapshotPort({
      workspaceId: 'ws_1',
      client: clientStub({
        get: async () => {
          throw new WorkspaceApiError('AUTHORIZATION_REQUIRED', '没有权限', 403)
        },
      }),
    })
    expect(await forbidden.load()).toMatchObject({
      status: 'unavailable',
      retryable: false,
      message: '没有权限',
    })
  })
})

describe('服务端端口：保存', () => {
  it('负载不含 workspaceId 与 savedAt，字段固定', () => {
    const snapshot = emptyWorkspaceSnapshot('ws_local', 'pane_1')
    const payload = snapshotPayload({ ...snapshot, savedAt: '2026-11-05T10:00:00Z' })

    expect(Object.keys(payload).sort()).toEqual(
      ['focusedPaneId', 'layout', 'panes', 'revision', 'schemaVersion', 'viewStates'].sort(),
    )
    expect(payload).not.toHaveProperty('workspaceId')
    expect(payload).not.toHaveProperty('savedAt')
  })

  it('保存带 expectedRevision，成功后返回服务端 revision 与时间', async () => {
    const client = clientStub({
      put: async () => ({ workspaceId: 'ws_1', revision: 6, updatedAt: '2026-11-05T10:10:00Z' }),
    })
    const port = createServerSnapshotPort({
      workspaceId: 'ws_1',
      client,
      now: () => 'ignored',
    })
    const snapshot = { ...emptyWorkspaceSnapshot('ws_local'), revision: 6 }

    const result = await port.save(snapshot, { expectedRevision: 5 })

    expect(result).toEqual({ status: 'saved', revision: 6, savedAt: '2026-11-05T10:10:00Z' })
    const [, input] = client.putSnapshot.mock.calls[0]
    expect(input).toMatchObject({ revision: 6, expectedRevision: 5, schemaVersion: 1 })
    expect(input.payload).not.toHaveProperty('workspaceId')
  })

  it('409 → conflict 并带上 currentRevision', async () => {
    const client = clientStub({
      put: async () => {
        throw new WorkspaceApiError('REVISION_CONFLICT', '冲突', 409, { currentRevision: 9 })
      },
    })
    const port = createServerSnapshotPort({ workspaceId: 'ws_1', client })

    const result = await port.save(emptyWorkspaceSnapshot(), { expectedRevision: 5 })
    expect(result).toEqual({ status: 'conflict', currentRevision: 9 })
  })

  it('冲突响应没带 currentRevision 时保持 null（上层会再读一次）', async () => {
    const client = clientStub({
      put: async () => {
        throw new WorkspaceApiError('REVISION_CONFLICT', '冲突', 409)
      },
    })
    const port = createServerSnapshotPort({ workspaceId: 'ws_1', client })

    expect(await port.save(emptyWorkspaceSnapshot(), { expectedRevision: 0 })).toEqual({
      status: 'conflict',
      currentRevision: null,
    })
  })

  it('5xx → failed 可重试；4xx → failed 不可重试；没有 workspaceId 时不发请求', async () => {
    const server = createServerSnapshotPort({
      workspaceId: 'ws_1',
      client: clientStub({
        put: async () => {
          throw new WorkspaceApiError(null, '内部错误', 503)
        },
      }),
    })
    expect(await server.save(emptyWorkspaceSnapshot(), { expectedRevision: 0 })).toMatchObject({
      status: 'failed',
      retryable: true,
    })

    const badRequest = createServerSnapshotPort({
      workspaceId: 'ws_1',
      client: clientStub({
        put: async () => {
          throw new WorkspaceApiError(null, '请求不合法', 400)
        },
      }),
    })
    expect(await badRequest.save(emptyWorkspaceSnapshot(), { expectedRevision: 0 })).toMatchObject({
      status: 'failed',
      retryable: false,
    })

    const noWorkspace = clientStub()
    const port = createServerSnapshotPort({ workspaceId: null, client: noWorkspace })
    expect(await port.save(emptyWorkspaceSnapshot(), { expectedRevision: 0 })).toMatchObject({
      status: 'failed',
      message: WORKSPACE_NOT_INITIALIZED_MESSAGE,
    })
    expect(noWorkspace.putSnapshot).not.toHaveBeenCalled()
  })
})
