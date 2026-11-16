import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AgentDock } from '@/components/layout/AgentDock'
import { AgentToggle } from '@/components/layout/AgentToggle'
import { TopNav } from '@/components/layout/TopNav'
import * as agent from '@/lib/clients/agent'
import { AgentApiError } from '@/lib/clients/agent'
import type { AgentCapability, RunView } from '@/lib/clients/agent'
import * as desktopConfig from '@/lib/desktop-config-api'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'

// 用 importOriginal 保留真实导出（尤其 TERMINAL_RUN_STATES）：缺它时 tracker.start()
// 会抛错并被 send() 的 catch 吞进错误态，测试就会在“看起来绿”的状态下掩盖真实缺陷（W-3）。
vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return {
    ...actual,
    createRun: vi.fn(),
    getRun: vi.fn(),
    getRunEvents: vi.fn(),
    cancelRun: vi.fn(),
    getAgentCapability: vi.fn(),
  }
})

vi.mock('@/lib/desktop-config-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/desktop-config-api')>()
  return { ...actual, getConfigStatus: vi.fn() }
})

const getConfigStatus = vi.mocked(desktopConfig.getConfigStatus)
const getAgentCapability = vi.mocked(agent.getAgentCapability)
const createRun = vi.mocked(agent.createRun)
const getRun = vi.mocked(agent.getRun)
const getRunEvents = vi.mocked(agent.getRunEvents)
const cancelRun = vi.mocked(agent.cancelRun)

function runView(runId: string, state: RunView['state'] = 'running'): RunView {
  return {
    runId,
    conversationId: 'conv_1',
    state,
    runtimeKind: 'fake',
    finishReason: null,
    errorCode: null,
    errorMessage: null,
    httpStatus: null,
    providerCode: null,
    lastSeq: 0,
    createdAt: '2026-11-05T00:00:00Z',
    updatedAt: '2026-11-05T00:00:00Z',
  }
}

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

function renderDock(entry = '/') {
  // 恢复入口现在在内容顶栏右上角（`AgentToggle`），所以面板与顶栏一起渲染。
  return render(<MemoryRouter initialEntries={[entry]}><TopNav actions={<AgentToggle />} /><AgentDock /></MemoryRouter>)
}

/**
 * 能力端点返回的三元事实。默认“全部就绪”，单个用例只覆盖它关心的那一位，
 * 避免把“有 Key”当成“能跑”（P0-F 的整个问题就在这个等号上）。
 */
function capability(overrides: Partial<AgentCapability> = {}): AgentCapability {
  return {
    runtime_ready: true,
    profile_ready: true,
    credential_configured: true,
    reason: null,
    ...overrides,
  }
}

function configureModel() {
  getAgentCapability.mockResolvedValue(capability())
  getConfigStatus.mockResolvedValue({
    configured: true,
    provider: 'deepseek',
    has_api_key: true,
    base_url: 'https://api.deepseek.com',
    model: 'deepseek-chat',
    llm_enabled: true,
    state: 'configured',
    last_test_message: null,
  })
}

function mockRunningRun(runId = 'run_1') {
  createRun.mockResolvedValue(runView(runId))
  getRun.mockResolvedValue(runView(runId))
  getRunEvents.mockResolvedValue({ runId, events: [], nextCursor: 0, hasMore: false })
}

async function openComposer() {
  fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
  return screen.findByLabelText('给 Agent 的消息')
}

function typeAndSend(text: string) {
  fireEvent.change(screen.getByLabelText('给 Agent 的消息'), { target: { value: text } })
  fireEvent.click(screen.getByRole('button', { name: '发送' }))
}

describe('Agent 面板的当前页面上下文', () => {
  it('shows the page the user is on, using the shared route titles', () => {
    renderDock('/notes')
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    expect(screen.getByTestId('agent-context-page')).toHaveTextContent('当前页面：笔记')
  })

  it('follows a route that has no first-level nav entry instead of guessing one', () => {
    renderDock('/read/doc_1/unit_2')
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    expect(screen.getByTestId('agent-context-page')).toHaveTextContent('当前页面：阅读')
  })
})

beforeEach(() => {
  vi.clearAllMocks()
  resetChromeLayout()
  getAgentCapability.mockResolvedValue(
    capability({ credential_configured: false, reason: 'no_credential' }),
  )
  getConfigStatus.mockResolvedValue({
    configured: false,
    provider: null,
    has_api_key: false,
    base_url: null,
    model: null,
    llm_enabled: false,
    state: 'unconfigured',
    last_test_message: null,
  })
})

describe('AgentDock readiness', () => {
  it('stays closed by default and does not read configuration while closed', () => {
    renderDock()
    expect(screen.getByRole('button', { name: '打开 Agent' })).toHaveAttribute('aria-expanded', 'false')
    // 面板容器始终存在（aria-controls 目标），但关闭时 display:none 且不挂载内容。
    const panel = screen.getByRole('complementary', { name: 'Agent', hidden: true })
    expect(panel).toHaveClass('hidden')
    expect(screen.queryByTestId('agent-unconfigured')).not.toBeInTheDocument()
    expect(getConfigStatus).not.toHaveBeenCalled()
  })

  it('shows an explicit empty state without any model request when no model is configured', async () => {
    renderDock()
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))

    expect(await screen.findByTestId('agent-unconfigured')).toBeInTheDocument()
    expect(screen.getByText('尚未配置模型')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '去设置配置模型' })).toHaveAttribute('href', '/settings')
    expect(getConfigStatus).toHaveBeenCalledTimes(1)
    expect(createRun).not.toHaveBeenCalled()
    expect(getRun).not.toHaveBeenCalled()
    expect(getRunEvents).not.toHaveBeenCalled()
  })

  it('separates an unreadable configuration from an unconfigured model', async () => {
    getConfigStatus.mockRejectedValueOnce(new Error('本地服务不可用'))
    renderDock()
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('本地服务不可用')
    expect(screen.getByText('无法读取模型配置')).toBeInTheDocument()
    expect(screen.queryByTestId('agent-unconfigured')).not.toBeInTheDocument()
    expect(createRun).not.toHaveBeenCalled()
  })
})

describe('AgentDock run lifecycle', () => {
  it('starts polling after send without an error state (TERMINAL_RUN_STATES is real)', async () => {
    configureModel()
    mockRunningRun()
    renderDock()
    await openComposer()

    typeAndSend('解释一下这段内容')

    await waitFor(() => expect(getRun).toHaveBeenCalled())
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByTestId('agent-run-state')).toHaveTextContent('运行状态：running')
    expect(getRunEvents).toHaveBeenCalledWith('run_1', 0, { limit: 100 })
  })

  it('stops polling after unmount and does not start a run for a discarded in-flight createRun', async () => {
    configureModel()
    let resolveCreate!: (run: RunView) => void
    createRun.mockImplementation(() => new Promise<RunView>((resolve) => { resolveCreate = resolve }))
    const { unmount } = renderDock()
    await openComposer()

    typeAndSend('解释一下这段内容')
    await waitFor(() => expect(createRun).toHaveBeenCalledTimes(1))
    const signal = createRun.mock.calls[0]![1]
    expect(signal).toBeInstanceOf(AbortSignal)

    unmount()

    // 关闭抽屉/卸载：在途 createRun 被中止，即使它随后 resolve 也不得创建 tracker。
    expect(signal!.aborted).toBe(true)
    resolveCreate(runView('run_1'))
    await wait(150)
    expect(getRun).not.toHaveBeenCalled()
    expect(getRunEvents).not.toHaveBeenCalled()
    expect(cancelRun).not.toHaveBeenCalled()
  })

  it('stops polling for a started run after unmount', async () => {
    configureModel()
    mockRunningRun()
    const { unmount } = renderDock()
    await openComposer()

    typeAndSend('解释一下这段内容')
    await waitFor(() => expect(getRun).toHaveBeenCalled())
    await wait(50)
    const runCalls = getRun.mock.calls.length
    const eventCalls = getRunEvents.mock.calls.length

    unmount()
    // 轮询间隔 500ms：等过一整轮，卸载后不应再有任何请求。
    await wait(650)
    expect(getRun.mock.calls.length).toBe(runCalls)
    expect(getRunEvents.mock.calls.length).toBe(eventCalls)
  })
})

describe('AgentDock single active run', () => {
  it('refuses a second send while the first run is active and keeps tracking it', async () => {
    configureModel()
    mockRunningRun()
    renderDock()
    await openComposer()

    typeAndSend('第一个问题')
    await waitFor(() => expect(getRun).toHaveBeenCalled())

    // 运行中：给出明确提示并禁用发送，不静默丢弃前一个 run。
    expect(screen.getByTestId('agent-run-active-notice')).toHaveTextContent('上一个运行仍在进行中')
    fireEvent.change(screen.getByLabelText('给 Agent 的消息'), { target: { value: '第二个问题' } })
    const submit = screen.getByRole('button', { name: '发送' })
    expect(submit).toBeDisabled()

    // 绕过 disabled 的程序化提交同样被挡住。
    fireEvent.submit(screen.getByLabelText('给 Agent 的消息').closest('form')!)
    await wait(50)

    expect(createRun).toHaveBeenCalledTimes(1)
    expect(cancelRun).not.toHaveBeenCalled()
    // 唯一被跟踪的 run 始终是第一个：不存在“第二个 run 抢走跟踪”的路径。
    expect(getRun.mock.calls.every(([runId]) => runId === 'run_1')).toBe(true)
    expect(getRunEvents.mock.calls.every(([runId]) => runId === 'run_1')).toBe(true)
  })

  it('cancels the server-side run when the user stops, then allows sending again', async () => {
    configureModel()
    mockRunningRun()
    cancelRun.mockResolvedValue(runView('run_1', 'cancelled'))
    renderDock()
    await openComposer()

    typeAndSend('第一个问题')
    await waitFor(() => expect(getRun).toHaveBeenCalled())

    fireEvent.click(screen.getByRole('button', { name: '停止' }))

    await waitFor(() => expect(cancelRun).toHaveBeenCalledWith('run_1', 'user'))
    await waitFor(() => expect(screen.getByTestId('agent-run-state')).toHaveTextContent('运行状态：cancelled'))
    // 取消结果回到快照后，用户可以继续发送，不需要刷新抽屉。
    expect(screen.queryByTestId('agent-run-active-notice')).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('给 Agent 的消息'), { target: { value: '第二个问题' } })
    expect(screen.getByRole('button', { name: '发送' })).toBeEnabled()
  })
})

describe('AgentDock shell layout contract', () => {
  it('keeps an unsent draft across close and reopen without starting a run', async () => {
    configureModel()
    renderDock()

    fireEvent.change(await openComposer(), { target: { value: '未发送的草稿' } })
    fireEvent.click(screen.getByRole('button', { name: '关闭 Agent' }))
    // 关闭 = 面板内容卸载：不保留后台轮询，也没有发出去的 run。
    expect(screen.queryByLabelText('给 Agent 的消息')).not.toBeInTheDocument()
    expect(createRun).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    expect(await screen.findByLabelText('给 Agent 的消息')).toHaveValue('未发送的草稿')
    expect(createRun).not.toHaveBeenCalled()
  })

  it('puts the close control at the right end of the panel title row', async () => {
    configureModel()
    renderDock()
    await openComposer()

    const panel = screen.getByRole('complementary', { name: 'Agent' })
    const header = within(panel).getByTestId('agent-panel-header')
    expect(within(header).getByText('知返 Agent')).toBeInTheDocument()
    const close = within(header).getByRole('button', { name: '关闭 Agent' })
    expect(header.lastElementChild).toBe(close)
  })

  it('closes on Escape', async () => {
    configureModel()
    renderDock()
    const textarea = await openComposer()

    fireEvent.keyDown(textarea, { key: 'Escape' })
    expect(screen.queryByLabelText('给 Agent 的消息')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '打开 Agent' })).toHaveAttribute('aria-expanded', 'false')
  })
})

// ---------------------------------------------------------------------------
// P0-F: 就绪判据不能只看“有没有 Key”。运行时未装配、凭证未配置、可用是三种
// 不同状态，面板必须如实区分；Key 已配但 runtime 未装配时不允许发送。
// ---------------------------------------------------------------------------

describe('AgentDock 三态就绪', () => {
  function configureKeyOnly() {
    // 用户已存 Key（旧判据会在这里直接放行），但本次构建没有装配 runtime。
    getAgentCapability.mockResolvedValue(
      capability({ runtime_ready: false, reason: 'no_runtime' }),
    )
  }

  it('runtime 未装配时即使有 Key 也不提供可发送的输入框', async () => {
    configureKeyOnly()
    renderDock()
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))

    const state = await screen.findByTestId('agent-runtime-unavailable')
    expect(state).toBeInTheDocument()
    expect(screen.getByTestId('agent-readiness-state')).toHaveTextContent('Agent 暂不可用')
    expect(screen.queryByLabelText('给 Agent 的消息')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '发送' })).not.toBeInTheDocument()
    expect(createRun).not.toHaveBeenCalled()
  })

  // F8：未装配时不给四行技术文案、不给做不到的按钮、内容区自己滚。
  it('只说一句状态和一句原因，不出现实现词，也不摆出做不到的动作', async () => {
    configureKeyOnly()
    renderDock()
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))

    const panel = await screen.findByTestId('agent-runtime-unavailable')
    // 一句状态 + 一句原因就是两个段落；第二份同义文案（“运行时未装配”）已删除。
    expect(panel.querySelectorAll('p')).toHaveLength(2)
    expect(panel.textContent).toContain('Agent 暂不可用')
    expect(panel.textContent).not.toMatch(/runtime/i)
    expect(panel.textContent).not.toMatch(/API Key/)
    expect(panel.textContent).not.toMatch(/运行时|装配/)
    // no-runtime 没有可完成的配置流程：不放“去设置”这类假动作。
    expect(within(panel).queryAllByRole('button')).toHaveLength(0)
    expect(within(panel).queryAllByRole('link')).toHaveLength(0)
    expect(screen.queryByLabelText('给 Agent 的消息')).not.toBeInTheDocument()
  })

  it('把未就绪内容放进自己的滚动区，窗口矮时不溢出面板', async () => {
    configureKeyOnly()
    renderDock()
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))

    const panel = await screen.findByTestId('agent-runtime-unavailable')
    expect(panel).toHaveClass('overflow-y-auto')
    expect(panel).toHaveClass('min-h-0')
  })

  it('凭证未配置与运行时未装配是两种文案，不能混用', async () => {
    getAgentCapability.mockResolvedValue(
      capability({ credential_configured: false, reason: 'no_credential' }),
    )
    renderDock()
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))

    expect(await screen.findByTestId('agent-unconfigured')).toBeInTheDocument()
    expect(screen.getByTestId('agent-readiness-state')).toHaveTextContent('凭证未配置')
    expect(screen.queryByTestId('agent-runtime-unavailable')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('给 Agent 的消息')).not.toBeInTheDocument()
  })

  it('runtime 已装配且凭证已配置时才呈现可发送状态', async () => {
    configureModel()
    renderDock()
    const textarea = await openComposer()

    expect(screen.getByTestId('agent-readiness-state')).toHaveTextContent('可用')
    fireEvent.change(textarea, { target: { value: '解释一下二分查找' } })
    expect(screen.getByRole('button', { name: '发送' })).toBeEnabled()
    expect(screen.queryByTestId('agent-runtime-unavailable')).not.toBeInTheDocument()
  })

  it('把后端英文的 “DSH integration is not authorized yet” 换成人能看懂的说明', async () => {
    configureModel()
    // 竞态：能力端点说“可用”，但真正创建 run 时后端仍然没有 runtime。
    createRun.mockRejectedValue(
      new AgentApiError(
        'no agent runtime is configured; DSH integration is not authorized yet',
        'MODEL_NOT_CONFIGURED',
        503,
        'no_runtime',
      ),
    )
    renderDock()
    await openComposer()

    typeAndSend('解释一下二分查找')

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('这次请求没有开始')
    expect(alert.textContent).not.toContain('DSH integration')
    expect(alert.textContent).not.toContain('not authorized yet')
    // 与空状态同一份用户文案：不再出现 runtime / 装配 这类实现词。
    expect(alert.textContent).not.toMatch(/runtime|装配/)
  })

  it('消费 reason=no_profile，而不是把服务端英文原样显示', async () => {
    configureModel()
    createRun.mockRejectedValue(
      new AgentApiError(
        'no provider profile is configured for agent runs',
        'MODEL_NOT_CONFIGURED',
        503,
        'no_profile',
      ),
    )
    renderDock()
    await openComposer()

    typeAndSend('解释一下二分查找')

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('模型路由')
    expect(alert.textContent).not.toContain('provider profile is configured')
  })
})
