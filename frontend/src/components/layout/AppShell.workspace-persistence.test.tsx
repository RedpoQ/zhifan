/**
 * 工作区布局快照的**接线**测试：`lib/workspace/*` 早就写好了，这一片是把它们真正
 * 实例化到壳上（`docs/architecture/DESKTOP_V1_CONTRACTS.md` §2.1）。
 *
 * 断言的是行为合同（commit message 里的七条），不是实现细节：
 * 1. 启动后从服务端加载一次，成功即用服务端 revision 当保存基线；
 * 2. 布局变化去抖保存（`DEFAULT_SAVE_DEBOUNCE_MS = 800`），多次变化只发一次 PUT；
 * 3. 冲突时本地布局保留，界面出现一处可见、可键盘操作的选择控件；
 * 4. 保存失败是可见但非模态的提示 + 可重试，不阻塞继续改布局；
 * 5. `unavailable` 静默降级为纯本地，界面上不出现任何报错；
 * 6. 卸载 `dispose()`：没有残留定时器、没有残留订阅，晚到的加载回包也不再写 store；
 * 7. 一次保存崩了不丢掉后续保存。
 *
 * 只 mock 传输层（`@/lib/transport`），所以走的是真实的
 * client → `server-snapshot-port` → `workspace-persistence` 链路。
 */

import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'
import { resetRememberedSection } from '@/lib/chrome/nav-selection'
import { snapshotPayload } from '@/lib/workspace/server-snapshot-port'
import { createWorkspacePersistence } from '@/lib/workspace/workspace-persistence'
import { snapshotFromState, type SnapshotPort } from '@/lib/workspace/workspace-snapshot'
import { createWorkspaceStore, workspaceStore } from '@/lib/workspace/workspace-store'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

const transport = vi.hoisted(() => ({
  send: vi.fn(),
  kind: 'http' as const,
}))

vi.mock('@/lib/transport', () => ({
  getTransport: () => transport,
}))

/** 单窗口单 workspace：客户端第一次拿到的就是占位 id（后端 alias）。 */
const SNAPSHOT_PATH = '/api/workspaces/workspace_local/snapshot'
const SAVED_AT = '2026-11-15T10:00:00Z'

type Server = {
  revision: number
  payload: unknown
  /** 让下一次 PUT 直接断网，用来构造保存失败。 */
  nextPutFails: boolean
}

let server: Server
let snapshotRequestsDown: boolean
/** 打开后 GET 回包挂起，用来构造「加载还在路上，壳已经卸载」。 */
let holdSnapshotGet: boolean
let releaseSnapshotGet: (() => void) | null
/** 后端 bootstrap 形状：工作区行还没建立，payload=null 且 resetRequired=false。 */
let bootstrapSnapshot: boolean

function respond(status: number, body: unknown) {
  return { status, contentType: 'application/json', text: JSON.stringify(body) }
}

function calls(method: 'GET' | 'PUT') {
  return transport.send.mock.calls
    .map(([request]) => request as { method: string; path: string; json?: Record<string, unknown> })
    .filter((request) => request.method === method)
}

function gets() {
  return calls('GET').filter((request) => request.path === SNAPSHOT_PATH)
}

function puts() {
  return calls('PUT').filter((request) => request.path === SNAPSHOT_PATH)
}

function workspaceTabs() {
  return Object.values(workspaceStore.getSnapshot().layout.panes).flatMap((pane) =>
    pane.tabs.map((tab) => tab.content),
  )
}

/** 另一台客户端（或上一次会话）已经存下的快照，用来做「服务端已有更新版本」。 */
function remotePayload() {
  const remote = createWorkspaceStore({ workspaceId: 'workspace_remote' })
  remote.openTab({ kind: 'note', id: 'note_remote', revision: 1 })
  remote.split('pane_1', 'vertical')
  return snapshotPayload(snapshotFromState(remote.getSnapshot()))
}

function renderShell(path = '/learning') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route element={<AppShell />}>
          <Route path="*" element={<p>页面正文</p>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

/** 等启动加载的那一次 GET 落地（之后再切假定时器，避免 waitFor 与假定时器打架）。 */
async function waitForStartLoad() {
  await waitFor(() => expect(gets()).toHaveLength(1))
  // 让 start() 的后续微任务（decode / restore）跑完，状态稳定到 idle。
  await act(async () => {})
}

async function advanceDebounce(ms = 800) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

beforeEach(() => {
  localStorage.clear()
  workspaceStore.reset()
  resetChromeLayout()
  resetRememberedSection()
  transport.send.mockReset()
  server = { revision: 0, payload: null, nextPutFails: false }
  snapshotRequestsDown = false
  holdSnapshotGet = false
  releaseSnapshotGet = null
  bootstrapSnapshot = false

  type SentRequest = { method: string; path: string; json?: Record<string, unknown> }
  transport.send.mockImplementation(async (request: SentRequest) => {
    if (request.path !== SNAPSHOT_PATH) {
      return respond(404, { detail: { code: 'RESOURCE_NOT_FOUND', message: '没有这个路由' } })
    }
    if (snapshotRequestsDown) throw new Error('无法连接本地服务')

    if (request.method === 'GET') {
      if (holdSnapshotGet) {
        await new Promise<void>((resolve) => {
          releaseSnapshotGet = resolve
        })
      }
      if (bootstrapSnapshot) {
        return respond(200, {
          workspaceId: 'workspace_local',
          revision: 0,
          schemaVersion: null,
          updatedAt: null,
          payload: null,
          resetRequired: false,
        })
      }
      if (server.payload === null) {
        return respond(404, { detail: { code: 'RESOURCE_NOT_FOUND', message: '还没有快照' } })
      }
      return respond(200, {
        workspaceId: 'workspace_local',
        revision: server.revision,
        schemaVersion: 1,
        updatedAt: SAVED_AT,
        payload: server.payload,
        resetRequired: false,
      })
    }

    if (server.nextPutFails) {
      server.nextPutFails = false
      throw new Error('网络中断')
    }
    const body = request.json as unknown as { expectedRevision: number; payload: unknown }
    if (body.expectedRevision !== server.revision) {
      return respond(409, {
        detail: {
          code: 'REVISION_CONFLICT',
          message: '工作区已在别处更新。',
          details: { currentRevision: server.revision },
        },
      })
    }
    server.revision += 1
    server.payload = body.payload
    return respond(200, { workspaceId: 'workspace_local', revision: server.revision, updatedAt: SAVED_AT })
  })
})

afterEach(() => {
  vi.useRealTimers()
})

describe('启动加载（合同 1）', () => {
  it('挂载后只读一次服务端快照，并把服务端 revision 当作保存基线', async () => {
    server = { revision: 3, payload: remotePayload(), nextPutFails: false }
    renderShell()
    await waitForStartLoad()

    // 布局真的被恢复成服务端的布局（不是本地空布局）。
    expect(workspaceTabs()).toEqual([{ kind: 'note', id: 'note_remote', revision: 1 }])
    expect(Object.keys(workspaceStore.getSnapshot().layout.panes)).toEqual(['pane_1', 'pane_2'])

    // 第一次保存带的是**服务端**的 revision，而不是本地的 0。
    vi.useFakeTimers()
    workspaceStore.openTab({ kind: 'document', id: 'doc_local' })
    await advanceDebounce()

    expect(puts()).toHaveLength(1)
    expect(puts()[0].json).toMatchObject({ expectedRevision: 3 })
    vi.useRealTimers()

    // 布局变化不会重新读服务端：整个用例只有启动那一次快照 GET
    // （其它 GET 来自新打开的标签自己的内容读取，与布局持久化无关）。
    expect(gets()).toHaveLength(1)
  })
})

describe('首次使用（服务端还没有快照）', () => {
  it('不把「没有快照」当成坏快照重置布局，首次保存从 expectedRevision 0 开始', async () => {
    bootstrapSnapshot = true
    holdSnapshotGet = true
    renderShell()
    await waitFor(() => expect(gets()).toHaveLength(1))

    // 加载还在路上时用户已经打开了内容：这次加载回来后不能把布局清掉。
    workspaceStore.openTab({ kind: 'note', id: 'note_local', revision: 1 })
    await act(async () => {
      releaseSnapshotGet?.()
    })

    await waitFor(() => expect(workspaceStore.getSnapshot().layout.panes.pane_1!.tabs).toHaveLength(1))
    expect(workspaceTabs()).toEqual([{ kind: 'note', id: 'note_local', revision: 1 }])
    // 也没有任何「布局被重置」的提示。
    expect(screen.queryByTestId('workspace-sync-status')).toBeNull()

    vi.useFakeTimers()
    workspaceStore.openTab({ kind: 'document', id: 'doc_1' })
    await advanceDebounce()
    vi.useRealTimers()

    expect(puts()).toHaveLength(1)
    expect(puts()[0].json).toMatchObject({ expectedRevision: 0 })
  })
})

describe('去抖保存（合同 2）', () => {
  it('防抖窗口内的多次变化合并为一次 PUT，window 结束时写入最新布局', async () => {
    renderShell()
    await waitForStartLoad()

    vi.useFakeTimers()
    workspaceStore.openTab({ kind: 'note', id: 'note_1', revision: 1 })
    workspaceStore.openTab({ kind: 'document', id: 'doc_1' })
    workspaceStore.split('pane_1', 'horizontal')

    // 窗口未满：一次请求都不发。
    await advanceDebounce(799)
    expect(puts()).toHaveLength(0)

    // 窗口满了：只发一次，且写的是最新状态。
    await advanceDebounce(1)
    expect(puts()).toHaveLength(1)
    const payload = puts()[0].json?.payload as { panes: { tabs: unknown[] }[] }
    expect(payload.panes).toHaveLength(2)
    expect(payload.panes.flatMap((pane) => pane.tabs)).toHaveLength(2)
    vi.useRealTimers()
  })
})

describe('冲突（合同 3）', () => {
  it('保留本地布局，给出两个动作；「保留本地布局」成功后控件消失', async () => {
    renderShell()
    await waitForStartLoad()

    // 另一个窗口先保存了一版：服务端 revision 领先。
    server.revision = 1
    server.payload = remotePayload()

    vi.useFakeTimers()
    workspaceStore.openTab({ kind: 'note', id: 'note_local', revision: 1 })
    await advanceDebounce()
    vi.useRealTimers()

    const control = await screen.findByRole('group', { name: '工作区布局同步' })
    expect(control).toHaveTextContent('服务端已有更新版本的布局，本地布局已保留。')
    // 本地布局没有被静默覆盖。
    expect(workspaceTabs()).toEqual([{ kind: 'note', id: 'note_local', revision: 1 }])
    // 冲突不会自己重试：那次失败的 PUT 之后没有人再发请求。
    expect(puts()).toHaveLength(1)

    const keepLocal = within(control).getByRole('button', { name: '保留本地布局' })
    expect(within(control).getByRole('button', { name: '采用服务端布局' })).toBeVisible()
    keepLocal.focus()
    expect(keepLocal).toHaveFocus()

    const user = userEvent.setup()
    await user.keyboard('{Enter}')

    await waitFor(() => expect(screen.queryByTestId('workspace-sync-status')).toBeNull())
    expect(puts()).toHaveLength(2)
    expect(puts()[1].json).toMatchObject({ expectedRevision: 1 })
    expect(workspaceTabs()).toEqual([{ kind: 'note', id: 'note_local', revision: 1 }])
  })

  it('「采用服务端布局」把服务端布局装回本地并回到静默', async () => {
    renderShell()
    await waitForStartLoad()

    const remote = remotePayload()
    server.revision = 1
    server.payload = remote

    vi.useFakeTimers()
    workspaceStore.openTab({ kind: 'note', id: 'note_local', revision: 1 })
    await advanceDebounce()
    vi.useRealTimers()

    const control = await screen.findByRole('group', { name: '工作区布局同步' })
    await userEvent.setup().click(within(control).getByRole('button', { name: '采用服务端布局' }))

    await waitFor(() => expect(screen.queryByTestId('workspace-sync-status')).toBeNull())
    expect(workspaceTabs()).toEqual([{ kind: 'note', id: 'note_remote', revision: 1 }])
    // 采用远端之后不再把本地旧布局写回去。
    expect(puts()).toHaveLength(1)
  })
})

describe('保存失败与重试（合同 4、7）', () => {
  it('可见但非模态、可继续编辑，重试写入的是最新布局', async () => {
    renderShell()
    await waitForStartLoad()

    server.nextPutFails = true
    vi.useFakeTimers()
    workspaceStore.openTab({ kind: 'note', id: 'note_1', revision: 1 })
    await advanceDebounce()
    vi.useRealTimers()

    const control = await screen.findByTestId('workspace-sync-status')
    expect(control).toHaveAttribute('data-sync-status', 'failed')
    expect(control).toHaveTextContent('网络中断')
    expect(screen.queryByRole('dialog')).toBeNull()

    // 不阻塞继续改布局：失败之后照常开标签，并且不额外打服务端。
    workspaceStore.openTab({ kind: 'document', id: 'doc_2' })
    expect(workspaceTabs()).toHaveLength(2)
    expect(puts()).toHaveLength(1)

    // 重试把**最新的**布局写上去（失败的这一笔没丢，后面那笔也没丢）。
    await userEvent.setup().click(screen.getByRole('button', { name: '重试保存' }))

    await waitFor(() => expect(screen.queryByTestId('workspace-sync-status')).toBeNull())
    expect(puts()).toHaveLength(2)
    const saved = puts()[1].json?.payload as { panes: { tabs: unknown[] }[] }
    expect(saved.panes.flatMap((pane) => pane.tabs)).toHaveLength(2)
    expect(server.revision).toBe(1)
  })
})

describe('不可用时静默降级（合同 5）', () => {
  it('连不上本地服务时不显示任何报错，布局改动留在本地', async () => {
    snapshotRequestsDown = true
    renderShell()
    await waitForStartLoad()

    // 界面上没有「连接失败」「重试」这类噪声。
    expect(screen.queryByTestId('workspace-sync-status')).toBeNull()
    expect(screen.queryByRole('status')).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
    expect(document.body.textContent).not.toMatch(/无法连接|连接失败|网络中断|保存失败/)

    vi.useFakeTimers()
    workspaceStore.openTab({ kind: 'note', id: 'note_local', revision: 1 })
    await advanceDebounce()
    vi.useRealTimers()

    // 纯本地：布局照常变，一个 PUT 都不发（不必让用户为「没保存」做任何事）。
    expect(workspaceTabs()).toEqual([{ kind: 'note', id: 'note_local', revision: 1 }])
    expect(puts()).toHaveLength(0)
    expect(screen.queryByTestId('workspace-sync-status')).toBeNull()
  })
})

describe('卸载（合同 6）', () => {
  it('dispose 掉订阅与定时器：没有泄漏的保存，也不留下 store 订阅', async () => {
    const subscribersBefore = workspaceStore.subscriberCount()
    const view = renderShell()
    await waitForStartLoad()
    expect(workspaceStore.subscriberCount()).toBeGreaterThan(subscribersBefore)

    vi.useFakeTimers()
    workspaceStore.openTab({ kind: 'note', id: 'note_1', revision: 1 })
    // 防抖窗口还没到就卸载。
    expect(puts()).toHaveLength(0)

    view.unmount()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000)
    })
    vi.useRealTimers()

    expect(puts()).toHaveLength(0)
    expect(workspaceStore.subscriberCount()).toBe(subscribersBefore)
  })

  it('加载回包在卸载之后才到：不写 store、不发保存', async () => {
    holdSnapshotGet = true
    server = { revision: 2, payload: remotePayload(), nextPutFails: false }
    const view = renderShell()
    await waitFor(() => expect(gets()).toHaveLength(1))
    expect(releaseSnapshotGet).not.toBeNull()

    // 加载还没回来时用户已经改了本地布局，随后壳被卸载（切走 / 关闭）。
    vi.useFakeTimers()
    workspaceStore.openTab({ kind: 'note', id: 'note_local', revision: 1 })
    view.unmount()
    await act(async () => {
      releaseSnapshotGet?.()
      await vi.advanceTimersByTimeAsync(5000)
    })
    vi.useRealTimers()

    // 晚到的远端布局没有覆盖本地 store，也没有把待保存状态发出去。
    expect(workspaceTabs()).toEqual([{ kind: 'note', id: 'note_local', revision: 1 }])
    expect(puts()).toHaveLength(0)
  })

  it('「采用服务端布局」的回包在卸载之后才到：不替换本地布局、不触发保存', async () => {
    const view = renderShell()
    await waitForStartLoad()

    // 另一个窗口先存了一版：本地下一次保存必然撞 revision 冲突。
    server.revision = 1
    server.payload = remotePayload()

    vi.useFakeTimers()
    workspaceStore.openTab({ kind: 'note', id: 'note_local', revision: 1 })
    await advanceDebounce()
    vi.useRealTimers()

    const control = await screen.findByRole('group', { name: '工作区布局同步' })
    expect(workspaceTabs()).toEqual([{ kind: 'note', id: 'note_local', revision: 1 }])

    // 用户点了「采用服务端布局」，这次回读还在路上，壳就被卸载了。
    holdSnapshotGet = true
    await userEvent.setup().click(within(control).getByRole('button', { name: '采用服务端布局' }))
    await waitFor(() => expect(gets()).toHaveLength(2))
    expect(releaseSnapshotGet).not.toBeNull()

    view.unmount()

    vi.useFakeTimers()
    await act(async () => {
      releaseSnapshotGet?.()
      await vi.advanceTimersByTimeAsync(5000)
    })
    vi.useRealTimers()

    // 晚到的服务端布局不能覆盖共享 store，也不能顺手把本地布局存回去。
    expect(workspaceTabs()).toEqual([{ kind: 'note', id: 'note_local', revision: 1 }])
    expect(Object.keys(workspaceStore.getSnapshot().layout.panes)).toEqual(['pane_1'])
    expect(puts()).toHaveLength(1)
  })

  /**
   * 控制器级：冲突响应没带 `currentRevision` 时，`keepLocal()` 要先读一次远端确认。
   * 这条用例直接驱动控制器，因为「释放后不再写 status」在卸载后的界面里不可见
   * （订阅者已清空、控件已卸载），只能读 `getStatus()` 才能验到。
   */
  it('「保留本地布局」的确认回包在释放之后才到：不改状态、不触发保存', async () => {
    const store = createWorkspaceStore()
    store.openTab({ kind: 'note', id: 'note_local', revision: 1 })

    const remote = createWorkspaceStore({ workspaceId: 'workspace_remote' })
    remote.openTab({ kind: 'note', id: 'note_remote', revision: 1 })

    let loads = 0
    let saves = 0
    const port: SnapshotPort = {
      async load() {
        loads += 1
        return { status: 'loaded', value: snapshotFromState(remote.getSnapshot()), revision: 7 }
      },
      async save() {
        saves += 1
        // 冲突响应不带 currentRevision → 走「再读一次远端确认」的异常分支。
        return { status: 'conflict', currentRevision: null }
      },
    }

    const persistence = createWorkspacePersistence({ port, store, now: () => SAVED_AT })
    await persistence.flush()
    expect(persistence.getStatus().status).toBe('conflict')
    expect(saves).toBe(1)

    persistence.dispose()

    await persistence.keepLocal()

    // 回包真的读到了远端（说明 await 之后的分支被执行），但状态停在卸载前的 conflict。
    expect(loads).toBe(1)
    expect(persistence.getStatus().status).toBe('conflict')
    // 释放后不再有人把布局写盘。
    expect(saves).toBe(1)
  })
})
