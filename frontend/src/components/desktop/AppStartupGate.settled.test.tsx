import { act, render, screen, waitFor } from '@testing-library/react'
import { useEffect, useState, type ReactNode } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { START_TIMEOUT_MS } from '@/lib/desktop-startup'

/**
 * #272：`frontend.settled` 的接线。
 *
 * 判据本体在 `lib/startup-settled.test.ts`，这里只钉真实链路
 * 「启动门 → 统一 transport → 记录一次」以及它与 #472 的 `workspace_visible`
 * 的关系：就绪后首批读请求读完、且数据已经画出来才记；失败也记一次带标记；
 * 重复渲染、重复读请求、重试都不产生第二条。
 *
 * 每个用例都换一份模块实例：`frontend.settled` 是「一个进程一次」的状态，
 * 不能在用例之间泄漏。
 */

const mocks = vi.hoisted(() => ({
  getBackendStatus: vi.fn(),
  startBackend: vi.fn(),
  recordWorkspaceVisible: vi.fn(),
  recordFrontendSettled: vi.fn(),
  invokeIpc: vi.fn(),
  cancelIpc: vi.fn(),
}))

vi.mock('@/lib/desktop-api', () => ({
  getBackendStatus: mocks.getBackendStatus,
  startBackend: mocks.startBackend,
  recordWorkspaceVisible: mocks.recordWorkspaceVisible,
  recordFrontendSettled: mocks.recordFrontendSettled,
  // 统一 transport 也从这里取通道；桌面侧计数不关心走 HTTP 还是 IPC，
  // 这里固定成浏览器 HTTP，并用 stub 的 fetch 代替本地服务。
  isDesktopMode: () => false,
  invokeIpc: mocks.invokeIpc,
  cancelIpc: mocks.cancelIpc,
}))

// 就绪前渲染的是工作区框架（含侧栏版本号），测试环境没有 Vite `define` 注入。
vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

type GetTransport = () => {
  send(request: { method: 'GET' | 'POST'; path: string }): Promise<unknown>
}

interface BackendStatusOverrides {
  running?: boolean
  healthy?: boolean
  status?: 'running' | 'starting' | 'stopped' | 'error'
}

function backendStatus(overrides: BackendStatusOverrides = {}) {
  return {
    running: true,
    healthy: true,
    has_child: true,
    controlled_by_desktop: true,
    port: 8010,
    port_in_use: true,
    status: 'running',
    message: '后端服务运行中',
    recent_logs: [],
    last_error: null,
    last_health_error: null,
    last_exit_code: null,
    command: null,
    cwd: null,
    ...overrides,
  }
}

const DOCUMENT_PATHS = ['/api/documents', '/api/review/today'] as const
const NO_READ_PATHS: readonly string[] = []

/**
 * 首屏数据：就绪后发出全部读请求，读完（或失败）才切到对应的界面状态。
 * 用它代表「工作区／今日学习台的首批读请求」。
 */
function FirstScreen({
  getTransport,
  paths = DOCUMENT_PATHS,
}: {
  getTransport: GetTransport
  paths?: readonly string[]
}) {
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading')

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        await Promise.all(paths.map((path) => getTransport().send({ method: 'GET', path })))
        if (!cancelled) setState('ready')
      } catch {
        if (!cancelled) setState('error')
      }
    })()
    return () => {
      cancelled = true
    }
  }, [getTransport, paths])

  return (
    <div data-testid="first-screen" data-state={state}>
      资料库
    </div>
  )
}

/** 与启动门同一代模块实例的 transport：计数状态是模块内的单例。 */
async function loadApp() {
  const [{ AppStartupGate }, transport] = await Promise.all([
    import('./AppStartupGate'),
    import('@/lib/transport'),
  ])
  return { AppStartupGate, getTransport: transport.getTransport as GetTransport }
}

async function renderGate(children: ReactNode) {
  const { AppStartupGate } = await loadApp()
  return render(
    <MemoryRouter initialEntries={['/']}>
      <AppStartupGate>{children}</AppStartupGate>
    </MemoryRouter>,
  )
}

function stubFetch(handler: (path: string) => Promise<Response> | Response) {
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
    return Promise.resolve(handler(new URL(url).pathname))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function ok() {
  return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } })
}

beforeEach(() => {
  vi.resetModules()
  mocks.getBackendStatus.mockResolvedValue(backendStatus())
  mocks.startBackend.mockResolvedValue('started')
  mocks.recordWorkspaceVisible.mockResolvedValue(undefined)
  mocks.recordFrontendSettled.mockResolvedValue(undefined)
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.resetModules()
})

describe('frontend.settled wiring', () => {
  it('records one succeeded event after the first-screen reads land and the data has rendered', async () => {
    const { getTransport } = await loadApp()
    const renderedStates: (string | null)[] = []
    // 记录时刻的 DOM 状态就是「是否已经画出来」的直接证据。
    mocks.recordFrontendSettled.mockImplementation(() => {
      renderedStates.push(screen.getByTestId('first-screen').getAttribute('data-state'))
      return Promise.resolve()
    })
    stubFetch(ok)

    await renderGate(<FirstScreen getTransport={getTransport} />)

    await waitFor(() => expect(mocks.recordFrontendSettled).toHaveBeenCalledTimes(1))
    expect(mocks.recordFrontendSettled).toHaveBeenCalledWith({ ok: true, requests: 2 })
    // 事件不是响应到达那一刻发的：发事件时首屏数据已经在 DOM 上。
    expect(renderedStates).toEqual(['ready'])
    // #472 的下界仍然先到：外壳可见早于 settled。
    expect(mocks.recordWorkspaceVisible).toHaveBeenCalledTimes(1)
  })

  it('does not record a second event for later reads or repeated renders', async () => {
    const { getTransport } = await loadApp()
    stubFetch(ok)

    await renderGate(<FirstScreen getTransport={getTransport} />)
    await waitFor(() => expect(mocks.recordFrontendSettled).toHaveBeenCalledTimes(1))

    // 用户后续的读请求不属于首屏，也不该被算成第二次启动。
    await getTransport().send({ method: 'GET', path: '/api/notes' })
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0))
    })

    expect(mocks.recordFrontendSettled).toHaveBeenCalledTimes(1)
    expect(mocks.recordFrontendSettled).toHaveBeenCalledWith({ ok: true, requests: 2 })
  })

  it('records one failed event when a first-screen read fails', async () => {
    const { getTransport } = await loadApp()
    stubFetch((path) => (path === '/api/review/today' ? Promise.reject(new TypeError('Failed to fetch')) : ok()))

    await renderGate(<FirstScreen getTransport={getTransport} />)

    await waitFor(() => expect(mocks.recordFrontendSettled).toHaveBeenCalledTimes(1))
    expect(mocks.recordFrontendSettled).toHaveBeenCalledWith({ ok: false, requests: 2 })
    expect(screen.getByTestId('first-screen')).toHaveAttribute('data-state', 'error')

    // 失败结论同样只发一次。
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0))
    })
    expect(mocks.recordFrontendSettled).toHaveBeenCalledTimes(1)
  })

  it('records one failed event when the desktop backend never becomes ready', async () => {
    vi.useFakeTimers()
    mocks.getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )
    const { getTransport } = await loadApp()

    await renderGate(<FirstScreen getTransport={getTransport} />)
    expect(mocks.recordFrontendSettled).not.toHaveBeenCalled()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(START_TIMEOUT_MS)
    })

    expect(mocks.recordFrontendSettled).toHaveBeenCalledTimes(1)
    // 没有首屏数据可等：失败结论的读请求计数是 0。
    expect(mocks.recordFrontendSettled).toHaveBeenCalledWith({ ok: false, requests: 0 })

    await act(async () => {
      await vi.advanceTimersByTimeAsync(START_TIMEOUT_MS)
    })
    expect(mocks.recordFrontendSettled).toHaveBeenCalledTimes(1)
  })

  it('records the bounded zero-read outcome instead of never recording when nothing is read', async () => {
    vi.useFakeTimers()
    const { getTransport } = await loadApp()
    const { NO_READ_TIMEOUT_MS } = await import('@/lib/startup-settled')

    // 首屏不需要任何数据请求时也要有结论，否则指标直接缺席。
    await renderGate(<FirstScreen getTransport={getTransport} paths={NO_READ_PATHS} />)
    // 让第一次后端状态轮询落地（就绪后才会开始数首批读请求）。
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(mocks.recordFrontendSettled).not.toHaveBeenCalled()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(NO_READ_TIMEOUT_MS)
    })

    expect(mocks.recordFrontendSettled).toHaveBeenCalledTimes(1)
    expect(mocks.recordFrontendSettled).toHaveBeenCalledWith({ ok: true, requests: 0 })
  })
})
