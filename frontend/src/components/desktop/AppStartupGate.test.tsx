import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import * as desktopApi from '@/lib/desktop-api'
import { resetForTests as resetWorkspaceVisibleForTests } from '@/lib/workspace-visible'
import {
  POLL_BACKOFF_SCHEDULE_MS,
  POLL_INTERVAL_MS,
  SLOW_THRESHOLD_MS,
  STARTUP_EXIT_DURATION_MS,
  STARTUP_REVEAL_DELAY_MS,
  START_TIMEOUT_MS,
  deriveStartupView,
  nextPollDelayMs,
} from '@/lib/desktop-startup'
import { AppStartupGate } from './AppStartupGate'

vi.mock('@/lib/desktop-api', () => ({
  getBackendStatus: vi.fn(),
  startBackend: vi.fn(),
  recordWorkspaceVisible: vi.fn(),
  // #272：`frontend.settled` 的接线在 `AppStartupGate.settled.test.tsx` 里单独钉；
  // 这里只需要一个可调用桩，既有启动用例的行为不受影响。
  recordFrontendSettled: vi.fn(),
}))

// 就绪前渲染的是工作区框架（含侧栏版本号），测试环境没有 Vite `define` 注入。
vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

const getBackendStatus = vi.mocked(desktopApi.getBackendStatus)
const startBackend = vi.mocked(desktopApi.startBackend)
const recordWorkspaceVisible = vi.mocked(desktopApi.recordWorkspaceVisible)

function backendStatus(overrides: Partial<desktopApi.BackendStatus> = {}): desktopApi.BackendStatus {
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

function renderGate() {
  // 真实桌面里启动门始终在 Router 内（`DesktopPage` 由路由渲染）：就绪前的外壳
  // 需要路由上下文来渲染导航，所以这里也必须包一层，而不是给门开一个测试专用口子。
  return render(
    <MemoryRouter initialEntries={['/']}>
      <AppStartupGate>
        <div data-testid="workspace">资料库</div>
      </AppStartupGate>
    </MemoryRouter>,
  )
}

async function flush() {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
}

/**
 * 启动门的三个阶段用结构判定，不靠文案：每个阶段都有自己的 `data-testid` /
 * 元素形状（splash 的 status 区、诊断的 details、失败卡片的 h1）。
 */
function gate(): HTMLElement {
  return screen.getByTestId('desktop-startup-gate')
}

/** 启动/慢启动闪屏的状态区；只有闪屏阶段才有它。 */
function splashStatus(): HTMLElement | null {
  return screen.queryByTestId('startup-status')
}

/** 诊断面板（`<details>`）；两个阶段里只有当它被挂载时才存在。 */
function diagnostics(): HTMLElement | null {
  const element = document.querySelector('details')
  return element instanceof HTMLElement ? element : null
}

/**
 * 启动门里的动作按钮：恢复卡片是 [重试, 查看诊断]，慢启动闪屏只有 [查看诊断]，
 * 其余阶段没有按钮。按角色 + 顺序取，不靠按钮文案。
 */
function gateButtons(): HTMLElement[] {
  return within(gate()).queryAllByRole('button')
}

function retryButton(): HTMLElement {
  const [first] = gateButtons()
  if (!first) throw new Error('retry button not rendered')
  return first
}

function diagnosticsButton(): HTMLElement {
  const last = gateButtons().at(-1)
  if (!last) throw new Error('diagnostics button not rendered')
  return last
}

beforeEach(() => {
  getBackendStatus.mockResolvedValue(backendStatus())
  startBackend.mockResolvedValue('started')
  recordWorkspaceVisible.mockResolvedValue(undefined)
  recordWorkspaceVisible.mockClear()
  // `frontend.workspace_visible` 是「一个进程一次启动」的状态（#493）：
  // 同一个测试文件里有多个用例会渲染框架，必须逐用例清掉。
  resetWorkspaceVisibleForTests()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('deriveStartupView', () => {
  it('maps the same facts to initializing, slow, ready and error in one place', () => {
    expect(deriveStartupView({ status: null, slow: false, timedOut: false, failure: null }).phase).toBe(
      'initializing',
    )
    expect(
      deriveStartupView({ status: backendStatus({ running: false, healthy: false, status: 'starting' }), slow: true, timedOut: false, failure: null }).slow,
    ).toBe(true)
    expect(deriveStartupView({ status: backendStatus(), slow: true, timedOut: true, failure: null }).phase).toBe(
      'ready',
    )
    expect(deriveStartupView({ status: null, slow: false, timedOut: true, failure: null }).phase).toBe('error')
    expect(deriveStartupView({ status: null, slow: false, timedOut: false, failure: 'read' }).phase).toBe('error')
  })
})

describe('AppStartupGate', () => {
  it('renders the workspace as soon as the desktop backend is running and healthy', async () => {
    renderGate()

    expect(await screen.findByTestId('workspace')).toBeInTheDocument()
    expect(splashStatus()).not.toBeInTheDocument()
    expect(startBackend).not.toHaveBeenCalled()
  })

  it('enters the workspace without asking for or reading AI configuration', async () => {
    renderGate()

    expect(await screen.findByTestId('workspace')).toBeInTheDocument()
    // The gate only consumes getBackendStatus/startBackend; the mocked module has no
    // getConfigStatus, so any config read would have thrown instead of reaching ready.
    expect(screen.queryByText(/API Key/)).not.toBeInTheDocument()
  })

  it('shows a recovery screen instead of the workspace when the status read fails', async () => {
    getBackendStatus.mockRejectedValue(new Error('ipc unavailable'))

    renderGate()

    await screen.findByTestId('desktop-startup-gate')
    // 阶段与失败分类由 `deriveStartupView` 派生，测试读结构而不是读文案。
    //
    // `findBy*` 只保证门存在，而门在「启动中」就已经渲染了：失败分类要等
    // `getBackendStatus` 的 rejection 被消费之后才派生。CI 上三个 job 抢一台机器时，
    // 这条断言曾经读到还没翻转的初始状态而变红（同代码重跑即绿）。等的必须是
    // 状态的**到达**，不是元素的出现。
    await waitFor(() => {
      const gate = screen.getByTestId('desktop-startup-gate')
      expect(gate).toHaveAttribute('data-state', 'error')
      expect(gate).toHaveAttribute('data-reason', 'backend-unavailable')
    })
    // The recovery screen keeps the existing desktop card, retry and diagnostics.
    // 失败页是与启动中不同的子树（启动中多一层工作区框架），所以这里取**当前**
    // 节点，不能沿用启动阶段抓到的那个已经脱离文档的元素。
    const recovery = screen.getByTestId('desktop-startup-gate')
    expect(recovery.querySelector('details')).not.toBeNull()
    expect(screen.queryByTestId('workspace')).not.toBeInTheDocument()
    expect(retryButton()).toBeInTheDocument()
    expect(diagnosticsButton()).toBeInTheDocument()
  })

  it('starts with a lightweight full-screen splash, not a card page with diagnostics', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    renderGate()
    await flush()

    expect(screen.getByTestId('desktop-startup-gate')).toBeInTheDocument()
    expect(splashStatus()).not.toBeNull()
    expect(screen.getByTestId('startup-indicator')).toBeInTheDocument()
    expect(screen.getByTestId('startup-status')).toHaveAttribute('aria-busy', 'true')
    expect(screen.queryByRole('heading', { level: 1 })).not.toBeInTheDocument()
    expect(diagnostics()).toBeNull()
    expect(gateButtons()).toHaveLength(0)
    expect(screen.queryByTestId('workspace')).not.toBeInTheDocument()
  })

  it('reports a classified backend failure from the status contract', async () => {
    getBackendStatus.mockResolvedValue(
      backendStatus({
        running: false,
        healthy: false,
        status: 'error',
        message: null,
        last_error: 'Address already in use (os error 10048)',
        last_health_error: null,
      }),
    )

    renderGate()

    await waitFor(() => expect(gate()).toHaveAttribute('data-reason', 'port-conflict'))
    expect(screen.queryByTestId('workspace')).not.toBeInTheDocument()
  })

  it('does not start or restart the backend while it is already starting', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    renderGate()
    await flush()
    expect(splashStatus()).not.toBeNull()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(SLOW_THRESHOLD_MS + 4000)
    })

    expect(startBackend).not.toHaveBeenCalled()
    expect(getBackendStatus.mock.calls.length).toBeGreaterThan(1)
  })

  it('starts a stopped backend exactly once and keeps polling', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(backendStatus({ running: false, healthy: false, status: 'stopped' }))

    renderGate()
    await flush()
    expect(startBackend).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS * 3)
    })

    expect(startBackend).toHaveBeenCalledTimes(1)
    expect(getBackendStatus.mock.calls.length).toBeGreaterThan(1)
    expect(screen.queryByTestId('workspace')).not.toBeInTheDocument()
  })

  it('switches to the slow hint after the slow threshold and never fakes progress', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    renderGate()
    await flush()
    expect(gateButtons()).toHaveLength(0)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(SLOW_THRESHOLD_MS)
    })

    // Still the same lightweight splash: one extra line and the diagnostics entry.
    expect(splashStatus()).not.toBeNull()
    expect(screen.getByTestId('startup-indicator')).toBeInTheDocument()
    // 慢启动只多一条提示和一个诊断入口：按钮从 0 变 1，阶段仍是 initializing。
    expect(gateButtons()).toHaveLength(1)
    expect(gate()).toHaveAttribute('data-state', 'initializing')
    expect(diagnosticsButton()).toBeInTheDocument()
    expect(diagnostics()).toBeNull()
    expect(screen.queryByRole('heading', { level: 1 })).not.toBeInTheDocument()

    fireEvent.click(diagnosticsButton())

    expect(diagnostics()).not.toBeNull()
    expect(diagnostics()).toHaveTextContent('starting')
    expect(screen.queryByTestId('workspace')).not.toBeInTheDocument()
  })

  it('fails with a retry action after the startup timeout and does not auto-retry forever', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    renderGate()
    await flush()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(START_TIMEOUT_MS)
    })

    expect(gate()).toHaveAttribute('data-state', 'error')
    expect(gate()).toHaveAttribute('data-reason', 'backend-unavailable')
    expect(retryButton()).toBeInTheDocument()
    expect(startBackend).not.toHaveBeenCalled()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(START_TIMEOUT_MS * 2)
    })
    expect(startBackend).not.toHaveBeenCalled()
  })

  it('retries a failed start once and enters the workspace when the backend recovers', async () => {
    getBackendStatus
      .mockResolvedValueOnce(
        backendStatus({ running: false, healthy: false, status: 'error', last_error: 'spawn failed' }),
      )
      .mockResolvedValue(backendStatus())

    renderGate()
    // 同 diagnostics 那处：等按钮真的渲染出来再点，不要只等容器出现。
    // 而且必须先等到失败页取代启动中的框架，再在**当前**门里取按钮。
    await waitFor(() => expect(gate()).toHaveAttribute('data-state', 'error'))
    const retryEntry = within(gate()).getAllByRole('button')[0]
    if (!retryEntry) throw new Error('retry button not rendered')
    fireEvent.click(retryEntry)

    expect(await screen.findByTestId('workspace')).toBeInTheDocument()
    expect(startBackend).toHaveBeenCalledTimes(1)
  })

  it('does not issue concurrent start requests on repeated retry clicks', async () => {
    let resolveStart: ((message: string) => void) | undefined
    startBackend.mockReturnValue(
      new Promise<string>((resolve) => {
        resolveStart = resolve
      }),
    )
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'error', last_error: 'spawn failed' }),
    )

    renderGate()
    const retry = await screen.findByTestId('desktop-startup-gate').then(() => retryButton())
    fireEvent.click(retry)
    fireEvent.click(retry)
    await flush()

    expect(startBackend).toHaveBeenCalledTimes(1)

    await act(async () => {
      resolveStart?.('started')
    })
  })

  /**
   * R-11：重试必须是**一次全新的尝试**。
   *
   * 第一次尝试「自动拉起后端一次」这个事实若记在组件级 ref 上，它就会跨过重试继续
   * 生效：点重试时 Rust 还报 `starting`（`shouldStart` 为假，不重复 start），随后它掉回
   * `stopped`，轮询里的自动拉起又因为「本次尝试已经拉过」而被跳过。结果是后端明明已经
   * 停了，闸门却再也拉不起它，只能在闪屏与超时页之间循环 15 s。
   */
  it('starts a stopped backend again after a retry instead of reusing the previous attempt’s single start', async () => {
    vi.useFakeTimers()
    // 第一次尝试：后端 stopped，闸门自动拉起一次；之后一直停在 starting。
    getBackendStatus.mockResolvedValueOnce(
      backendStatus({ running: false, healthy: false, status: 'stopped' }),
    )
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    renderGate()
    await flush()
    expect(startBackend).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(START_TIMEOUT_MS)
    })
    expect(gate()).toHaveAttribute('data-state', 'error')

    // 报的是 starting，实际已经死了：重试之后它应当再被拉起一次。
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'stopped' }),
    )
    fireEvent.click(retryButton())
    await flush()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS * 2)
    })

    expect(startBackend).toHaveBeenCalledTimes(2)
  })

  /**
   * R-11：一笔永远不回话的状态读取不能把后续每一次重试都堵死。
   *
   * 桌面端的状态读取是一次没有截止时间的 Tauri 命令（`desktop-api.ts::getBackendStatus`）。
   * 「读在途」若记在组件级 ref 上，第一次读到一半丢失，本次尝试的每一轮轮询都只能看见
   * 「还在读」并跳过一次真正的读取；重试开的新尝试同样被它拦住，于是闸门再也读不到
   * 后端状态，后端明明已就绪也进不去工作台。
   */
  it('keeps reading backend status after a retry when the previous read never answered', async () => {
    vi.useFakeTimers()
    let reads = 0
    getBackendStatus.mockImplementation(() => {
      reads += 1
      // 第一笔永远不结束；之后的读取都正常。
      if (reads === 1) return new Promise<desktopApi.BackendStatus>(() => undefined)
      return Promise.resolve(backendStatus())
    })

    renderGate()
    await flush()
    expect(reads).toBe(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(START_TIMEOUT_MS)
    })
    expect(gate()).toHaveAttribute('data-state', 'error')

    fireEvent.click(retryButton())
    await flush()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS * 2)
    })

    expect(getBackendStatus.mock.calls.length).toBeGreaterThan(1)
    await flush()
    expect(screen.getByTestId('workspace')).toBeInTheDocument()
  })

  it('shows the real status and recent logs in diagnostics', async () => {
    getBackendStatus.mockResolvedValue(
      backendStatus({
        running: false,
        healthy: false,
        status: 'error',
        last_error: 'spawn failed',
        recent_logs: ['[auto-start] failed to spawn backend'],
      }),
    )

    renderGate()
    // 必须先等到「按钮真的渲染出来」再点击。原来的写法只 `findByTestId` 等容器出现，
    // 随即同步取按钮；全量并行跑时 React 慢一拍就取不到按钮而抛错
    // （单跑 5/5 绿、全量稳定红，就是这种竞态）。
    await waitFor(() => expect(gate()).toHaveAttribute('data-state', 'error'))
    const buttons = within(gate()).getAllByRole('button')
    const diagnosticsEntry = buttons.at(-1)
    if (!diagnosticsEntry) throw new Error('diagnostics button not rendered')
    fireEvent.click(diagnosticsEntry)

    expect(diagnostics()).toHaveTextContent('error')
    expect(diagnostics()).toHaveTextContent('[auto-start] failed to spawn backend')
    // 持久日志已移出可执行文件目录：诊断面板指向应用日志目录，不写本机绝对路径。
    expect(diagnostics()).toHaveTextContent(/应用日志目录/)
    expect(diagnostics()).not.toHaveTextContent(/desktop-startup\.log/)
  })

  it('stops polling and clears the slow/timeout timers once the workspace is ready', async () => {
    vi.useFakeTimers()

    renderGate()
    await flush()
    expect(screen.getByTestId('workspace')).toBeInTheDocument()
    const callsWhenReady = getBackendStatus.mock.calls.length

    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS * 5 + SLOW_THRESHOLD_MS + START_TIMEOUT_MS)
    })

    expect(getBackendStatus.mock.calls.length).toBe(callsWhenReady)
    expect(screen.getByTestId('workspace')).toBeInTheDocument()
    // The cleared timers must not push a late slow hint or timeout error over the app.
    expect(screen.queryByTestId('desktop-startup-gate')).not.toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('clears polling timers on unmount', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    const { unmount } = renderGate()
    await flush()
    const callsBeforeUnmount = getBackendStatus.mock.calls.length

    unmount()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS * 5)
    })

    expect(getBackendStatus.mock.calls.length).toBe(callsBeforeUnmount)
  })

  it('computes front-loaded fast backoff schedule before falling back to 2s polling', () => {
    expect(POLL_BACKOFF_SCHEDULE_MS).toEqual([200, 400, 800, 1600, 2000])
    expect(nextPollDelayMs(0)).toBe(200)
    expect(nextPollDelayMs(1)).toBe(400)
    expect(nextPollDelayMs(2)).toBe(800)
    expect(nextPollDelayMs(3)).toBe(1600)
    expect(nextPollDelayMs(4)).toBe(2000)
    expect(nextPollDelayMs(99)).toBe(2000)
  })

  it('polls on fast backoff intervals (200ms -> 400ms -> 800ms) during cold start', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    renderGate()
    await flush()
    expect(getBackendStatus).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(200)
    })
    expect(getBackendStatus).toHaveBeenCalledTimes(2)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(400)
    })
    expect(getBackendStatus).toHaveBeenCalledTimes(3)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(800)
    })
    expect(getBackendStatus).toHaveBeenCalledTimes(4)
  })

  it('renders formal vector BrandLogo and 2px progress bar, suppresses splash <150ms, and fades in/out around 150ms', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    renderGate()
    await flush()

    // <150ms: splash stays invisible to avoid flash
    expect(gate()).toHaveAttribute('data-splash-visible', 'false')
    // 启动中现在同时有侧栏（另一个品牌标记），所以这两条按「启动面」取，而不是全局。
    expect(within(gate()).getByTestId('brand-logo').tagName.toLowerCase()).toBe('svg')
    expect(within(gate()).getByTestId('startup-indicator')).toHaveClass('h-[2px]')
    expect(screen.queryByText('知')).not.toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(STARTUP_REVEAL_DELAY_MS)
    })
    expect(gate()).toHaveAttribute('data-splash-visible', 'true')

    // Transition to ready on the next poll (at t=200ms, 50ms after reveal) -> mounts workspace + 150ms fade-out overlay
    getBackendStatus.mockResolvedValue(backendStatus())
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    expect(screen.getByTestId('workspace')).toBeInTheDocument()
    const exitOverlay = screen.getByTestId('startup-exit-overlay')
    expect(exitOverlay).toBeInTheDocument()
    expect(exitOverlay).toHaveClass('zhifan-startup-exit')
    expect(exitOverlay).not.toHaveClass('opacity-0')

    await act(async () => {
      await vi.advanceTimersByTimeAsync(STARTUP_EXIT_DURATION_MS)
    })
    expect(screen.queryByTestId('startup-exit-overlay')).not.toBeInTheDocument()
  })

  it('renders minimal single-column error screen with clipboard copy, Enter retry, and Esc diagnostics collapse', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    })

    // Keep the error phase stable until Enter; a background poll must not win the race.
    getBackendStatus.mockResolvedValue(
      backendStatus({
        running: false,
        healthy: false,
        status: 'error',
        last_error: 'Address already in use (os error 10048)',
        recent_logs: ['[auto-start] port 8010 busy'],
      }),
    )
    startBackend.mockImplementation(async () => {
      getBackendStatus.mockResolvedValue(backendStatus())
      return 'started'
    })

    renderGate()
    await waitFor(() => expect(gate()).toHaveAttribute('data-state', 'error'))
    const recovery = gate()
    expect(recovery.querySelector('header')).toBeNull()
    expect(screen.queryByText('本地优先的个人主动学习工作台')).not.toBeInTheDocument()
    expect(screen.queryByText('知返桌面版')).not.toBeInTheDocument()
    expect(screen.getByTestId('brand-logo')).toBeInTheDocument()

    // Open diagnostics & copy
    fireEvent.click(diagnosticsButton())
    expect(diagnostics()).toHaveAttribute('open')
    const copyBtn = screen.getByTestId('copy-diagnostics-button')
    fireEvent.click(copyBtn)
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1))
    expect(writeText.mock.calls[0]?.[0]).toContain('[auto-start] port 8010 busy')
    expect(copyBtn).toHaveTextContent('已复制')

    // Esc collapses diagnostics
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(diagnostics()).not.toHaveAttribute('open')

    // Enter triggers retry and enters workspace
    fireEvent.keyDown(window, { key: 'Enter' })
    expect(await screen.findByTestId('workspace')).toBeInTheDocument()
  })
})

/**
 * #428：后端就绪前显示的是**已经打开的桌面工作区框架**，不是整屏启动画布。
 * 这里钉住四件事：框架已在、数据未读取时不能渲染成空、依赖后端的写入口不可用
 * 且有原因、交付的启动失败仍然给重试入口（不永远停在「加载中」）。
 */
describe('AppStartupGate workspace frame', () => {
  function startingBackend() {
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )
  }

  it('shows the shell frame while the backend is still starting, with a loading surface instead of empty data', async () => {
    vi.useFakeTimers()
    startingBackend()

    renderGate()
    await flush()

    // 外壳已在：导航、顶栏、内容外框都按正常形态出现。
    expect(screen.getByTestId('desktop-workspace-frame')).toBeInTheDocument()
    expect(screen.getByTestId('workspace-frame-topbar')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '开始新学习' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '目标' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '资料库' })).toBeInTheDocument()

    // 内容区是加载态，不是空态；真正的路由内容还没挂载。
    expect(splashStatus()).toHaveAttribute('aria-busy', 'true')
    expect(screen.queryByTestId('workspace')).not.toBeInTheDocument()
    expect(screen.queryByText(/还没有任何学习内容/)).not.toBeInTheDocument()
    expect(screen.queryByText(/还没有资料/)).not.toBeInTheDocument()
    expect(screen.queryByText(/还没有笔记/)).not.toBeInTheDocument()
    expect(screen.queryByLabelText('我的学习')).not.toBeInTheDocument()
  })

  it('keeps backend-dependent write entries unavailable with a reason while the backend is starting', async () => {
    vi.useFakeTimers()
    startingBackend()

    renderGate()
    await flush()

    // 未就绪时不提供可点击的写入口：不是点了没反应，而是明确不可用 + 说明原因。
    expect(screen.queryByRole('button', { name: '导入或新建' })).not.toBeInTheDocument()
    const importEntry = screen.getByTestId('sidebar-import-trigger')
    expect(importEntry).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByTestId('sidebar-pending-hint')).toHaveTextContent(
      '本地服务启动中，导入与新建暂不可用。',
    )
  })

  it('records one workspace-visible diagnostic event when the frame renders', async () => {
    vi.useFakeTimers()
    startingBackend()

    renderGate()
    await flush()

    expect(recordWorkspaceVisible).toHaveBeenCalledTimes(1)

    // 慢启动、超时都不该重复记录：一个进程一次启动只有一个「框架已可见」。
    await act(async () => {
      await vi.advanceTimersByTimeAsync(START_TIMEOUT_MS)
    })
    expect(recordWorkspaceVisible).toHaveBeenCalledTimes(1)
  })

  it('records the frame-visible event before the readiness read lands, and does not re-record once the backend is ready', async () => {
    // 热启动形状：后端在首帧之前就已经就绪（Rust 在 setup 里记 `backend.ready`，
    // 渲染进程稍后才提交首帧）。事件的含义是「框架首帧」，所以它既不能等就绪结论，
    // 也不能因为首个结论是 ready 就缺席。
    const order: string[] = []
    let resolveStatus: (value: desktopApi.BackendStatus) => void = () => undefined
    getBackendStatus.mockImplementation(() => {
      order.push('status_read')
      return new Promise<desktopApi.BackendStatus>((resolve) => {
        resolveStatus = resolve
      })
    })
    recordWorkspaceVisible.mockImplementation(() => {
      order.push('workspace_visible')
      return Promise.resolve()
    })

    renderGate()

    // 首帧提交即记录：此时后端状态的第一次读取还没有结论。
    expect(recordWorkspaceVisible).toHaveBeenCalledTimes(1)
    expect(order).toEqual(['workspace_visible', 'status_read'])
    expect(gate()).toHaveAttribute('data-state', 'initializing')

    // 读请求已经确认后端就绪：框架让位给真实工作台，事件不因此重记一次。
    await act(async () => {
      resolveStatus(backendStatus())
      await Promise.resolve()
    })
    expect(await screen.findByTestId('workspace')).toBeInTheDocument()
    expect(screen.queryByTestId('desktop-workspace-frame')).not.toBeInTheDocument()
    expect(recordWorkspaceVisible).toHaveBeenCalledTimes(1)
  })

  it('replaces the frame with the routed workspace once the backend is ready', async () => {
    startingBackend()

    renderGate()

    // 先看到外壳，再看到真实工作台：同一个窗口里换内容，不是先白屏再整个出现。
    expect(await screen.findByTestId('desktop-workspace-frame')).toBeInTheDocument()

    getBackendStatus.mockResolvedValue(backendStatus())

    expect(await screen.findByTestId('workspace')).toBeInTheDocument()
    expect(screen.queryByTestId('desktop-workspace-frame')).not.toBeInTheDocument()
    expect(screen.queryByTestId('desktop-startup-gate')).not.toBeInTheDocument()
  })

  it('still fails visibly with a retry action after the startup timeout instead of loading forever', async () => {
    vi.useFakeTimers()
    startingBackend()

    renderGate()
    await flush()
    expect(screen.getByTestId('desktop-workspace-frame')).toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(START_TIMEOUT_MS)
    })

    expect(gate()).toHaveAttribute('data-state', 'error')
    expect(retryButton()).toBeInTheDocument()
    // 失败页面不再保留「加载中」的外壳，也不留一份读失败的错误态在数据区。
    expect(screen.queryByTestId('desktop-workspace-frame')).not.toBeInTheDocument()
    expect(screen.queryByTestId('startup-status')).not.toBeInTheDocument()
  })
})
