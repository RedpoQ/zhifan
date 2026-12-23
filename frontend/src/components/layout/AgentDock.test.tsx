import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AgentDock } from '@/components/layout/AgentDock'
import { AgentToggle } from '@/components/layout/AgentToggle'
import { TopNav } from '@/components/layout/TopNav'
import { AGENT_SESSION_STORAGE_KEY, agentSession } from '@/lib/agent/session-store'
import * as agent from '@/lib/clients/agent'
import { modelGuidance } from '@/lib/model-guidance'
import { AgentApiError } from '@/lib/clients/agent'
import type { AgentCapability, RunView } from '@/lib/clients/agent'
import * as desktopConfig from '@/lib/desktop-config-api'
import { openAgentAndFocus, resetChromeLayout, setAgentOpen } from '@/lib/chrome/layout-preferences'
import { resetShellRouteFamily } from '@/lib/chrome/shell-route'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'
import { useModelReadiness } from '@/lib/use-model-readiness'
import { findOpenContentTab } from '@/lib/workspace/open-content'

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
    listMessages: vi.fn(),
    listConversationArtifacts: vi.fn().mockResolvedValue([]),
    getAgentCapability: vi.fn(),
    getLearningContext: vi.fn(),
  }
})

vi.mock('@/lib/desktop-config-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/desktop-config-api')>()
  return { ...actual, getConfigStatus: vi.fn() }
})

const getConfigStatus = vi.mocked(desktopConfig.getConfigStatus)
const getAgentCapability = vi.mocked(agent.getAgentCapability)
const getLearningContext = vi.mocked(agent.getLearningContext)
const createRun = vi.mocked(agent.createRun)
const getRun = vi.mocked(agent.getRun)
const getRunEvents = vi.mocked(agent.getRunEvents)
const cancelRun = vi.mocked(agent.cancelRun)
const listMessages = vi.mocked(agent.listMessages)
const listConversationArtifacts = vi.mocked(agent.listConversationArtifacts)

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
/**
 * 保留的文案（唯一来源）：错误提示原文、路由标题（IＡ 的单一所有者在 lib/routes）、
 * 以及“不得出现实现词”的反向断言。
 */
const COPY = {
  requestNotStarted: '这次请求没有开始',
  // 文案所有者是 lib/model-guidance.ts：这里断言的是「用了同一份 reason 文案」，
  // 不是某一版措辞。
  modelGuidance: (reason: string) => modelGuidance(reason),
}
const IPC_ERROR = 'ipc-down'
const IMPLEMENTATION_WORDS = /运行时|装配/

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

/**
 * Agent 的恢复入口 / 关闭按钮 / 输入框 / 发送键：全部按结构定位
 * （`aria-controls`、面板标题行、panel 里唯一的 textbox、form 的 submit 键）。
 */
function agentTrigger(): HTMLButtonElement {
  const button = document.querySelector<HTMLButtonElement>('button[aria-controls="agent-dock"]')
  if (!button) throw new Error('agent trigger not rendered')
  return button
}

function agentCloseButton(): HTMLElement {
  return within(screen.getByTestId('agent-panel-header')).getByRole('button', { name: '关闭教练' })
}

function agentInput(): HTMLElement {
  return screen.getByRole('textbox')
}

function sendButton(): HTMLElement {
  const button = document.querySelector('[data-testid="agent-panel-header"]')?.ownerDocument.querySelector('form button[type="submit"]')
  if (!(button instanceof HTMLElement)) throw new Error('send button not rendered')
  return button
}

/** 测试自带的草稿/问题内容（数据，不是界面文案）。 */
const DRAFT = '未发送的草稿'
const QUESTION = '解释一下二分查找'

/**
 * 展开面板并等输入框**真正可交互**再返回。
 *
 * 面板的聚焦契约分两次提交落地：`AgentDock` 在开合效果里推进 `focusToken`，
 * `AgentComposer` 下一次提交才把焦点交给输入框。`findByRole` 在输入框刚进 DOM 时
 * 就返回了，于是调用方在“焦点还没落地”的窗口里自己 `focus()` 别的控件、再把按键
 * 交给 `userEvent`（它至少让出一个宏任务），待落地的聚焦会从别的控件上抢走焦点，
 * 按键打进 textarea 而不是目标元素——#492 的 details 键盘用例就这样偶发失败
 * （实测 3/300：`focusin summary` → `focusin textarea` → `keydown Enter on textarea`）。
 *
 * 等的是面板本来就有的那份聚焦结果（同文件「就绪态展开面板时自动把焦点移入
 * #agent-input」断言的那一条），不是放宽任何断言。
 */
async function openComposer() {
  fireEvent.click(agentTrigger())
  const textbox = await screen.findByRole('textbox')
  await waitFor(() => expect(document.activeElement).toBe(textbox))
  return textbox
}

/** 打开标题行的「⋯」菜单，返回它所在的 `<details>`（菜单内容的定位根）。 */
function openMenu(): HTMLDetailsElement {
  const header = screen.getByTestId('agent-panel-header')
  const trigger = within(header).getByLabelText('教练菜单')
  fireEvent.click(trigger)
  return trigger.closest('details') as HTMLDetailsElement
}

function typeAndSend(text: string) {
  fireEvent.change(agentInput(), { target: { value: text } })
  fireEvent.click(sendButton())
}

describe('教练顶部', () => {
  it('shows global scope on notes and read-only empty context on reading route', async () => {
    const { unmount } = renderDock('/notes')
    fireEvent.click(agentTrigger())
    const badge = screen.getByTestId('agent-context-badge')
    expect(badge).toHaveTextContent('全局学习导航')
    expect(within(badge).queryByRole('button')).not.toBeInTheDocument()
    expect(within(badge).queryByRole('link')).not.toBeInTheDocument()
    await screen.findByTestId('agent-unconfigured')
    unmount()
    setAgentOpen(false)
    act(() => agentSession.reset())

    renderDock('/read/doc_1/unit_2')
    fireEvent.click(agentTrigger())
    expect(screen.getByTestId('agent-context-badge')).toHaveTextContent('当前未关联学习内容')
    await screen.findByTestId('agent-unconfigured')
  })

  it('keeps the local follow-up preference and leaves out preset questions when there is no composer', async () => {
    renderDock()
    fireEvent.click(agentTrigger())
    const header = screen.getByTestId('agent-panel-header')
    const menu = within(header).getByLabelText('教练菜单')
    fireEvent.click(menu)
    const actions = within(menu.closest('details')!)
    expect(actions.getByRole('button', { name: '清空本轮对话' })).toBeVisible()
    const preference = actions.getByRole('switch', { name: '长期追问偏好' })
    expect(actions.getAllByRole('switch')).toHaveLength(1)
    // 没有可写的输入区就不摆「填一句话」的入口：点了不会有任何可见结果。
    expect(actions.queryByRole('group', { name: '预设问题' })).not.toBeInTheDocument()
    expect(within(header).getByRole('button', { name: '关闭教练' })).toBeVisible()
    expect(preference).toHaveAttribute('aria-checked', 'false')
    fireEvent.click(preference)
    expect(preference).toHaveAttribute('aria-checked', 'true')
    act(() => agentSession.reset())
    expect(preference).toHaveAttribute('aria-checked', 'true')
    fireEvent.click(preference)
    expect(preference).toHaveAttribute('aria-checked', 'false')
    await screen.findByTestId('agent-unconfigured')
  })

  it('links the follow-up switch to its explanation and lets the context badge wrap', async () => {
    renderDock()
    fireEvent.click(agentTrigger())
    const header = screen.getByTestId('agent-panel-header')
    fireEvent.click(within(header).getByLabelText('教练菜单'))
    const preference = within(header).getByRole('switch', { name: '长期追问偏好' })
    const hintId = preference.getAttribute('aria-describedby')
    expect(hintId).toBeTruthy()
    const hint = document.getElementById(hintId!)
    expect(hint).toBeVisible()
    expect(hint).toHaveTextContent('开启后，教练会在回答后主动追问检验理解')
    expect(preference).toHaveAccessibleDescription('开启后，教练会在回答后主动追问检验理解')

    const badge = screen.getByTestId('agent-context-badge')
    expect(badge.className).toContain('flex-wrap')
    expect(badge.className).not.toContain('overflow-hidden')
    await screen.findByTestId('agent-unconfigured')
  })

  it('puts the preset questions in the same menu, as a named group of questions instead of mode switches', async () => {
    configureModel()
    renderDock()
    await openComposer()
    const details = openMenu()
    const actions = within(details)
    // 预设问题跟着输入区就绪出现（一次订阅通知）；等它出现再数入口。
    const presets = await actions.findByRole('group', { name: '预设问题' })
    // 面板里只有一处预设入口：输入区上方不再有第二排外观相同的 chip。
    expect(document.querySelectorAll('[data-testid="agent-suggested-prompts"]')).toHaveLength(1)
    // 靠文案说清「这是问法，不是教法切换」，不靠颜色。
    expect(presets).toHaveTextContent('点一句只会填进输入框，不会改变教练的讲法')
    expect(within(presets).queryAllByRole('switch')).toHaveLength(0)
    expect(within(presets).queryAllByRole('radio')).toHaveLength(0)
    expect(within(presets).getAllByRole('button').length).toBeGreaterThan(0)
  })

  it('fills the composer from a preset question picked in the menu and never overwrites a typed draft', async () => {
    configureModel()
    renderDock()
    await openComposer()
    const details = openMenu()
    fireEvent.click(await within(details).findByRole('button', { name: /先诊再讲/ }))

    expect(agentInput()).toHaveValue('先出一道小问题诊断我对当前内容的理解，再按我的回答讲解。')
    expect(details.open).toBe(false)
    // 只是填文字：不发送、不创建 run。
    expect(createRun).not.toHaveBeenCalled()

    // 输入框已经有内容时不再可用：覆盖用户打了一半的草稿不是「填一句」。
    const reopened = openMenu()
    expect(within(reopened).getByRole('button', { name: /先诊再讲/ })).toBeDisabled()
    expect(within(reopened).getByRole('group', { name: '预设问题' })).toHaveTextContent('先清空')
  })

  it('opens, selects and closes the menu from the keyboard, returning focus to the trigger', async () => {
    configureModel()
    renderDock()
    await openComposer()
    const user = userEvent.setup()
    const trigger = within(screen.getByTestId('agent-panel-header')).getByLabelText('教练菜单')
    const details = trigger.closest('details') as HTMLDetailsElement

    trigger.focus()
    await user.keyboard('{Enter}')
    expect(details.open).toBe(true)

    // Esc 从菜单项上关闭，焦点回到触发按钮（不是回到 body）。
    const firstPreset = await within(details).findByRole('button', { name: /先诊再讲/ })
    firstPreset.focus()
    fireEvent.keyDown(firstPreset, { key: 'Escape' })
    expect(details.open).toBe(false)
    expect(trigger).toHaveFocus()

    // 重新用键盘打开，在项上按 Enter 就是选择。
    await user.keyboard('{Enter}')
    expect(details.open).toBe(true)
    ;(await within(details).findByRole('button', { name: /先诊再讲/ })).focus()
    await user.keyboard('{Enter}')
    expect(agentInput()).toHaveValue('先出一道小问题诊断我对当前内容的理解，再按我的回答讲解。')
    expect(details.open).toBe(false)
  })
})

beforeEach(() => {
  vi.clearAllMocks()
  getLearningContext.mockReset()
  resetChromeLayout()
  // 会话（草稿 / 当前 run）现在归模块级 store：不重置会跨用例串味。
  agentSession.reset()
  threadWorkbenchBridge.resetForTests()
  resetShellRouteFamily()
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
    expect(agentTrigger()).toHaveAttribute('aria-expanded', 'false')
    // 面板容器始终存在（aria-controls 目标），但关闭时 display:none 且不挂载内容。
    const panel = screen.getByRole('complementary', { name: 'Agent', hidden: true })
    expect(panel).toHaveClass('hidden')
    expect(screen.queryByTestId('agent-unconfigured')).not.toBeInTheDocument()
    expect(getConfigStatus).not.toHaveBeenCalled()
  })

  it('shows an explicit empty state without any model request when no model is configured', async () => {
    renderDock()
    fireEvent.click(agentTrigger())

    expect(await screen.findByTestId('agent-unconfigured')).toBeInTheDocument()
    expect(screen.getByTestId('agent-unconfigured')).toHaveAttribute('data-state', 'no-credential')
    expect(screen.getByTestId('agent-unconfigured').querySelector('a[href="/settings?tab=settings-learning"]')).not.toBeNull()
    expect(getConfigStatus).toHaveBeenCalledTimes(1)
    expect(createRun).not.toHaveBeenCalled()
    expect(getRun).not.toHaveBeenCalled()
    expect(getRunEvents).not.toHaveBeenCalled()
  })

  it('separates an unreadable configuration from an unconfigured model', async () => {
    getConfigStatus.mockRejectedValueOnce(new Error(IPC_ERROR))
    renderDock()
    fireEvent.click(agentTrigger())

    expect(await screen.findByRole('alert')).toHaveTextContent(IPC_ERROR)
    expect(screen.getByTestId('agent-config-error')).toHaveAttribute('data-state', 'error')
    expect(screen.queryByTestId('agent-unconfigured')).not.toBeInTheDocument()
    expect(createRun).not.toHaveBeenCalled()
  })
})

// ---------------------------------------------------------------------------
// #1227：面板与线程页/工作区标签读的是同一份能力与配置事实。共享读取由
// `lib/use-model-readiness.ts` 拥有，面板只保留自己的展示与重试语义——两条都不许
// 因为「共用一份事实」而退化：读不到时仍要老实报错，回到前台仍要自己重读。
// ---------------------------------------------------------------------------

/** 另一处同时挂载的同事实消费者（线程页/工作区标签的形状）。 */
function ModelReadinessConsumer() {
  useModelReadiness()
  return null
}

describe('AgentDock 与其它消费者共享同一次模型事实读取 (#1227)', () => {
  it('面板与另一处消费者同时挂载时只读一次能力与配置', async () => {
    configureModel()
    render(
      <MemoryRouter initialEntries={['/']}>
        <TopNav actions={<AgentToggle />} />
        <AgentDock />
        <ModelReadinessConsumer />
      </MemoryRouter>,
    )
    fireEvent.click(agentTrigger())

    expect(await screen.findByRole('textbox')).toBeInTheDocument()
    expect(getAgentCapability).toHaveBeenCalledTimes(1)
    expect(getConfigStatus).toHaveBeenCalledTimes(1)
  })

  it('读不到模型配置时报错，回到前台后自己重读并恢复输入框', async () => {
    configureModel()
    getConfigStatus.mockRejectedValueOnce(new Error(IPC_ERROR))
    renderDock()
    fireEvent.click(agentTrigger())

    const failure = await screen.findByTestId('agent-config-error')
    expect(failure).toHaveTextContent(IPC_ERROR)
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()

    act(() => {
      window.dispatchEvent(new Event('focus'))
    })

    expect(await screen.findByRole('textbox')).toBeInTheDocument()
    expect(screen.queryByTestId('agent-config-error')).not.toBeInTheDocument()
  })

  it('就地切换服务商只重读一轮模型事实，不重复请求', async () => {
    // 写入方法自己会发变更通知（共享状态跟着重读）；面板不能再叠一个刷新回调。
    getAgentCapability
      .mockResolvedValueOnce(
        capability({
          credential_configured: false,
          reason: 'no_credential',
          activeProviderId: 'deepseek',
          selectionReady: true,
          authStatus: 'credential_unreadable',
          credentialReadable: false,
          authentication_ready: false,
        }),
      )
      .mockResolvedValue(capability())
    getConfigStatus.mockResolvedValue({
      configured: true,
      provider: 'opencode-go',
      has_api_key: true,
      base_url: 'https://api.opencode.ai/v1',
      model: 'opencode-go',
      llm_enabled: true,
      state: 'configured',
      last_test_message: null,
    })
    // 服务商列表与切换走真实 client：切换会经 `notifyModelConfigChanged` 触发共享重读。
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = new URL(String(input)).pathname
        const method = (init?.method ?? 'GET').toUpperCase()
        if (path === '/api/agent/providers' && method === 'GET') {
          return Response.json({
            providers: [
              { providerId: 'deepseek', name: 'DeepSeek', credentialReadable: false, authStatus: 'credential_unreadable' },
              { providerId: 'opencode-go', name: 'OpenCode Go', credentialReadable: true, authStatus: 'ready' },
            ],
            activeProviderId: 'deepseek',
          })
        }
        if (path === '/api/agent/active-provider' && method === 'PUT') {
          return Response.json({ activeProviderId: 'opencode-go' })
        }
        return new Response('not found', { status: 404 })
      }),
    )

    try {
      renderDock()
      fireEvent.click(agentTrigger())

      const hint = await screen.findByTestId('provider-switch-hint')
      expect(getAgentCapability).toHaveBeenCalledTimes(1)
      expect(getConfigStatus).toHaveBeenCalledTimes(1)

      fireEvent.click(within(hint).getByRole('button', { name: /切换到/ }))
      expect(await screen.findByRole('textbox')).toBeInTheDocument()

      // 一轮：写入本身发的变更通知。之前是两轮（写入通知 + onSwitched 回调）。
      await waitFor(() => expect(getAgentCapability).toHaveBeenCalledTimes(2))
      await wait(200)
      expect(getAgentCapability).toHaveBeenCalledTimes(2)
      expect(getConfigStatus).toHaveBeenCalledTimes(2)
    } finally {
      vi.unstubAllGlobals()
    }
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
    const runState = screen.getByTestId('agent-run-state')
    expect(runState).toHaveAttribute('data-state', 'running')
    expect(runState).toHaveTextContent('教练正在思考并回复…')
    expect(runState.textContent).not.toMatch(/运行状态：|running/)
    expect(getRunEvents).toHaveBeenCalledWith('run_1', 0, { limit: 100 })
  })

  it('preserves an in-flight createRun when the open panel unmounts after a render crash', async () => {
    configureModel()
    let resolveCreate!: (run: RunView) => void
    createRun.mockImplementation(() => new Promise<RunView>((resolve) => { resolveCreate = resolve }))
    const { unmount } = renderDock()
    await openComposer()

    typeAndSend('解释一下这段内容')
    await waitFor(() => expect(createRun).toHaveBeenCalledTimes(1))
    const signal = createRun.mock.calls[0]![1]
    expect(signal).toBeInstanceOf(AbortSignal)

    const detach = vi.spyOn(agentSession, 'detach')
    unmount()

    expect(detach).toHaveBeenCalledWith('crash')
    expect(signal!.aborted).toBe(false)
    resolveCreate(runView('run_1'))
    await waitFor(() => expect(getRun).toHaveBeenCalled())
    expect(getRunEvents).toHaveBeenCalled()
    expect(cancelRun).not.toHaveBeenCalled()
    detach.mockRestore()
  })

  it('stops polling after the user closes the panel with a started run', async () => {
    configureModel()
    mockRunningRun()
    const { unmount } = renderDock()
    await openComposer()

    typeAndSend('解释一下这段内容')
    await waitFor(() => expect(getRun).toHaveBeenCalled())
    await wait(50)
    const runCalls = getRun.mock.calls.length
    const eventCalls = getRunEvents.mock.calls.length

    fireEvent.click(screen.getByRole('button', { name: '关闭教练' }))
    unmount()
    // 轮询间隔 500ms：等过一整轮，用户关闭后不应再有任何请求。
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

    // 运行中：给出明确提示并用单一「停止」按钮替代「发送」，不静默丢弃前一个 run。
    expect(screen.getByTestId('agent-run-active-notice')).toBeInTheDocument()
    fireEvent.change(agentInput(), { target: { value: QUESTION } })
    expect(screen.queryByRole('button', { name: '发送' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '停止' })).toBeEnabled()

    // 绕过按钮切换的程序化提交同样被挡住。
    fireEvent.submit(agentInput().closest('form')!)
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
    await waitFor(() => {
      const runState = screen.getByTestId('agent-run-state')
      expect(runState).toHaveAttribute('data-state', 'cancelled')
      expect(runState).toHaveTextContent('已停止本轮回复')
      expect(runState.textContent).not.toMatch(/运行状态：|cancelled/)
    })
    // 取消结果回到快照后，用户可以继续发送，不需要刷新抽屉。
    expect(screen.queryByTestId('agent-run-active-notice')).not.toBeInTheDocument()
    // 状态行说「已停止」，正文区就不能还在说「正在等待」。
    expect(screen.queryByTestId('agent-reply')).not.toBeInTheDocument()
    fireEvent.change(agentInput(), { target: { value: QUESTION } })
    expect(sendButton()).toBeEnabled()
  })

  it('frees the input as soon as the user stops, without waiting for the cancel answer', async () => {
    // D-05（另一半）：停止是用户的决定，输入不该等取消请求的网络往返。但 run 的真实
    // 状态仍然由服务端说，所以这一段不把「我点了停止」写成「已经停了」。
    configureModel()
    mockRunningRun()
    let releaseCancel: (run: RunView) => void = () => {}
    cancelRun.mockReturnValue(
      new Promise<RunView>((resolve) => {
        releaseCancel = resolve
      }),
    )
    renderDock()
    await openComposer()

    typeAndSend('第一个问题')
    await waitFor(() => expect(getRun).toHaveBeenCalled())

    fireEvent.click(screen.getByRole('button', { name: '停止' }))
    await waitFor(() => expect(cancelRun).toHaveBeenCalledWith('run_1', 'user'))

    // 取消请求还没回来：输入已经可以继续，状态行仍说的是服务端事实（running）。
    fireEvent.change(agentInput(), { target: { value: QUESTION } })
    expect(sendButton()).toBeEnabled()
    expect(screen.getByTestId('agent-run-state')).toHaveAttribute('data-state', 'running')
    expect(screen.getByTestId('agent-run-state')).not.toHaveTextContent('已停止本轮回复')
    expect(screen.getByTestId('agent-run-active-notice')).toHaveTextContent('已经请求停止')
    // 停止键不重复给：已经请求过停止后原位切回「发送」。
    expect(screen.queryByRole('button', { name: '停止' })).not.toBeInTheDocument()

    await act(async () => {
      releaseCancel(runView('run_1', 'cancelled'))
    })
    await waitFor(() =>
      expect(screen.getByTestId('agent-run-state')).toHaveAttribute('data-state', 'cancelled'),
    )
  })

  it('does not tell the user the coach is still replying while the run waits for their confirmation', async () => {
    configureModel()
    createRun.mockResolvedValue(runView('run_1', 'awaiting_confirmation'))
    getRun.mockResolvedValue(runView('run_1', 'awaiting_confirmation'))
    getRunEvents.mockResolvedValue({ runId: 'run_1', events: [], nextCursor: 0, hasMore: false })
    renderDock()
    await openComposer()

    typeAndSend('解释一下这段内容')

    const notice = await screen.findByTestId('agent-run-active-notice')
    expect(screen.getByTestId('agent-run-state')).toHaveTextContent('等待你确认内容改动')
    expect(notice).toHaveTextContent('等你确认内容改动')
    expect(notice).not.toHaveTextContent('教练还在回复')
  })

  it('never shows the waiting placeholder for a run that already failed', async () => {
    configureModel()
    createRun.mockResolvedValue(runView('run_1', 'failed'))
    getRun.mockResolvedValue(runView('run_1', 'failed'))
    getRunEvents.mockResolvedValue({ runId: 'run_1', events: [], nextCursor: 0, hasMore: false })
    renderDock()
    await openComposer()

    typeAndSend('解释一下这段内容')

    await waitFor(() =>
      expect(screen.getByTestId('agent-run-state')).toHaveAttribute('data-state', 'failed'),
    )
    expect(screen.getByTestId('agent-run-state')).toHaveTextContent('本轮回复未能完成')
    expect(screen.queryByTestId('agent-reply')).not.toBeInTheDocument()
  })
})

describe('AgentDock shell layout contract', () => {
  it('keeps an unsent draft across close and reopen without starting a run', async () => {
    configureModel()
    renderDock()

    fireEvent.change(await openComposer(), { target: { value: DRAFT } })
    fireEvent.click(agentCloseButton())
    // 关闭 = 面板内容卸载：不保留后台轮询，也没有发出去的 run。
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    expect(createRun).not.toHaveBeenCalled()

    fireEvent.click(agentTrigger())
    expect(await screen.findByRole('textbox')).toHaveValue(DRAFT)
    expect(createRun).not.toHaveBeenCalled()
  })

  it('puts the close control at the right end of the panel title row', async () => {
    configureModel()
    renderDock()
    await openComposer()

    const panel = screen.getByRole('complementary', { name: 'Agent' })
    const header = within(panel).getByTestId('agent-panel-header')
    expect(header.querySelector('p')).not.toBeNull()
    const close = within(header).getByRole('button', { name: '关闭教练' })
    const titleRow = close.parentElement
    expect(titleRow).toHaveTextContent('教练')
    expect(titleRow?.lastElementChild).toBe(close)
  })

  it('closes on Escape', async () => {
    configureModel()
    renderDock()
    const textarea = await openComposer()

    fireEvent.keyDown(textarea, { key: 'Escape' })
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    expect(agentTrigger()).toHaveAttribute('aria-expanded', 'false')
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

  it('runtime 未装配时收起模式组、快捷芯片与输入框，只展示原因而不渲染发送区', async () => {
    configureKeyOnly()
    renderDock()
    fireEvent.click(agentTrigger())

    const state = await screen.findByTestId('agent-runtime-unavailable')
    expect(state).toBeInTheDocument()
    expect(state).toHaveAttribute('data-state', 'no-runtime')
    expect(screen.queryByTestId('agent-teaching-mode')).not.toBeInTheDocument()
    expect(screen.queryByTestId('agent-suggested-prompts')).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    expect(createRun).not.toHaveBeenCalled()
  })

  it('装配进行中先说准备中，装好后不需要用户操作就出现输入框', async () => {
    configureModel()
    getAgentCapability.mockResolvedValueOnce(
      capability({ runtime_ready: false, runtime_state: 'assembling', reason: 'no_runtime' }),
    )
    renderDock()
    fireEvent.click(agentTrigger())

    const loading = await screen.findByTestId('agent-runtime-loading')
    expect(loading).toHaveAttribute('data-state', 'runtime-loading')
    expect(screen.queryByTestId('agent-runtime-unavailable')).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()

    // 面板自己重读，不靠刷新页面或重开面板，也不再停留在“暂不可用”。
    expect(await screen.findByRole('textbox', undefined, { timeout: 3000 })).toBeInTheDocument()
    expect(screen.queryByTestId('agent-runtime-loading')).not.toBeInTheDocument()
    expect(screen.queryByTestId('agent-runtime-unavailable')).not.toBeInTheDocument()
  })

  // F8：未装配时不给四行技术文案、不给做不到的按钮、内容区自己滚。
  it('只说一句状态和一句原因，不出现实现词，也不摆出做不到的动作', async () => {
    configureKeyOnly()
    renderDock()
    fireEvent.click(agentTrigger())

    const panel = await screen.findByTestId('agent-runtime-unavailable')
    // 一句状态 + 一句原因就是两个段落；第二份同义文案（“运行时未装配”）已删除。
    expect(panel.querySelectorAll('p')).toHaveLength(2)
    expect(panel).toHaveAttribute('data-state', 'no-runtime')
    expect(panel.textContent).not.toMatch(/runtime/i)
    expect(panel.textContent).not.toMatch(/API Key/)
    expect(panel.textContent).not.toMatch(IMPLEMENTATION_WORDS)
    // no-runtime 没有可完成的配置流程：不放“去设置”这类假动作。
    expect(within(panel).queryAllByRole('button')).toHaveLength(0)
    expect(within(panel).queryAllByRole('link')).toHaveLength(0)
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  })

  it('把未就绪内容放进自己的滚动区，窗口矮时不溢出面板', async () => {
    configureKeyOnly()
    renderDock()
    fireEvent.click(agentTrigger())

    const panel = await screen.findByTestId('agent-runtime-unavailable')
    expect(panel).toHaveClass('overflow-y-auto')
    expect(panel).toHaveClass('min-h-0')
  })

  it('缺 Key 与运行时未装配是两种文案，不能混用，且去设置为主按钮并收起输入控件', async () => {
    getAgentCapability.mockResolvedValue(
      capability({ credential_configured: false, reason: 'no_credential' }),
    )
    renderDock()
    fireEvent.click(agentTrigger())

    const state = await screen.findByTestId('agent-unconfigured')
    expect(state).toBeInTheDocument()
    expect(state).toHaveAttribute('data-state', 'no-credential')
    expect(screen.queryByTestId('agent-runtime-unavailable')).not.toBeInTheDocument()
    expect(screen.queryByTestId('agent-teaching-mode')).not.toBeInTheDocument()
    expect(screen.queryByTestId('agent-suggested-prompts')).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    // 状态词只说用户缺的那一样东西（API Key），不用「凭证」这类内部术语。
    expect(screen.getByTestId('agent-readiness-state')).toHaveTextContent('API Key')
    expect(state.textContent).not.toContain('凭证')
    const settingsLink = within(state).getByRole('link', { name: '去设置填 API Key' })
    expect(settingsLink.className).toContain('bg-[var(--primary)]')
  })

  it('no_profile 时收起输入控件并给出 primary 去配置模型按钮', async () => {
    getAgentCapability.mockResolvedValue(
      capability({ profile_ready: false, credential_configured: false, reason: 'no_profile' }),
    )
    renderDock()
    fireEvent.click(agentTrigger())

    const state = await screen.findByTestId('agent-profile-missing')
    expect(state).toHaveAttribute('data-state', 'no-profile')
    expect(screen.queryByTestId('agent-teaching-mode')).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    const settingsLink = within(state).getByRole('link', { name: '去设置配置模型' })
    expect(settingsLink.className).toContain('bg-[var(--primary)]')
  })

  // B1：多 provider 且没有 active 时后端拒跑（MODEL_NOT_CONFIGURED +
  // reason=no_active_provider）。旧前端从 credential_configured=false 反推成
  // 「去配置 Key」，用户照做也不会好，因为该字段在未选择时恒为 false。
  it('「未选择提供商」给出 primary 选择入口，收起输入控件且不说去配置 Key', async () => {
    getAgentCapability.mockResolvedValue(
      capability({
        credential_configured: false,
        reason: 'no_active_provider',
        activeProviderId: null,
        selectionReady: false,
      }),
    )
    renderDock()
    fireEvent.click(agentTrigger())

    const state = await screen.findByTestId('agent-no-active-provider')
    expect(state).toHaveAttribute('data-state', 'no-active-provider')
    expect(state).toHaveTextContent('还没有选择 Agent 使用的提供商')
    expect(state.querySelector('a[href="/settings?tab=settings-learning"]')).not.toBeNull()
    const selectLink = within(state).getByRole('link', { name: '去设置选择' })
    expect(selectLink).toBeInTheDocument()
    expect(selectLink.className).toContain('bg-[var(--primary)]')
    // 这不是凭证问题：不能回落到「尚未配置模型 / 凭证未配置」。
    expect(screen.queryByTestId('agent-unconfigured')).not.toBeInTheDocument()
    expect(state.textContent).not.toMatch(/API Key|凭证未配置/)
    expect(screen.queryByTestId('agent-teaching-mode')).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    expect(createRun).not.toHaveBeenCalled()
  })

  // D-30：服务端已经判定「这次运行认证不了」，而 `credential_configured` 仍是
  // 那一行的原始事实（存了一个读不出来的凭据）。面板自己按布尔重算，会把一个
  // 发不出去的人直接放进输入框。判据只能来自服务端的 reason，
  // 否则面板、设置页与线程页会各说一句。
  it('以服务端的 reason 为准，不拿原始凭证布尔自己重算', async () => {
    configureModel()
    getAgentCapability.mockResolvedValue(
      capability({ credential_configured: true, reason: 'no_credential' }),
    )
    renderDock()
    fireEvent.click(agentTrigger())

    const state = await screen.findByTestId('agent-unconfigured')
    expect(state).toHaveAttribute('data-state', 'no-credential')
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  })

  it('把 no_active_provider 的运行拒绝翻成“先选择提供商”，不说去配置 Key', async () => {
    configureModel()
    createRun.mockRejectedValue(
      new AgentApiError('model not configured', 'MODEL_NOT_CONFIGURED', 503, 'no_active_provider'),
    )
    renderDock()
    await openComposer()
    typeAndSend(QUESTION)

    expect(await screen.findByRole('alert')).toHaveTextContent('还没有选择 Agent 使用的提供商')
    expect(screen.getByRole('alert').textContent).not.toMatch(/API Key/)
  })

  it('runtime 已装配且凭证已配置时才呈现可发送状态', async () => {
    configureModel()
    renderDock()
    const textarea = await openComposer()

    fireEvent.change(textarea, { target: { value: QUESTION } })
    expect(sendButton()).toBeEnabled()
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

    typeAndSend(QUESTION)

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(COPY.requestNotStarted)
    expect(alert.textContent).not.toContain('DSH integration')
    expect(alert.textContent).not.toContain('not authorized yet')
    // 与空状态同一份用户文案：不再出现 runtime / 装配 这类实现词。
    expect(alert.textContent).not.toMatch(IMPLEMENTATION_WORDS)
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

    typeAndSend(QUESTION)

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(COPY.modelGuidance('no_profile').title)
    expect(alert).toHaveTextContent(COPY.modelGuidance('no_profile').detail)
    expect(alert.textContent).not.toContain('provider profile is configured')
  })

  it('在产出 artifact_ready 后显示工作区打开按钮', async () => {
    configureModel()
    createRun.mockResolvedValue(runView('run_1', 'running'))
    getRun.mockResolvedValue(runView('run_1', 'completed'))
    getRunEvents.mockResolvedValue({
      runId: 'run_1',
      events: [
        {
          runId: 'run_1',
          seq: 1,
          type: 'artifact_ready',
          timestamp: '2026-11-16T00:00:00Z',
          payload: { artifactId: 'art_ui_1', kind: 'openui', title: '诊断测验', revision: 1 },
        },
      ],
      nextCursor: 1,
      hasMore: false,
    })
    renderDock()
    await openComposer()

    act(() => agentSession.setTeachingMode('independent_practice'))

    typeAndSend(QUESTION)

    await waitFor(() => expect(createRun).toHaveBeenCalledTimes(1))
    expect(createRun.mock.calls[0]![0].teachingMode).toBe('independent_practice')
    expect(await screen.findByTestId('agent-open-artifact')).toBeInTheDocument()
  })

  it('刷新后从会话历史恢复本会话卡片，并可从面板打开工作区', async () => {
    configureModel()
    localStorage.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({
        conversationId: 'conv_hist',
        runId: null,
        selection: { goalId: null, documentId: null, learningUnitId: null },
      }),
    )
    listMessages.mockResolvedValue({
      conversationId: 'conv_hist',
      messages: [
        {
          id: 'msg_hist',
          conversationId: 'conv_hist',
          seq: 1,
          role: 'assistant',
          content: '已生成诊断卡片。',
          refs: [{ kind: 'artifact', artifactId: 'art_restored' }],
          createdAt: null,
        },
      ],
      nextCursor: 1,
      hasMore: false,
    })
    listConversationArtifacts.mockResolvedValue([
      { artifactId: 'art_restored', kind: 'artifact' },
    ])
    renderDock()
    await openComposer()

    const button = await screen.findByTestId('agent-open-artifact')
    fireEvent.click(button)

    await waitFor(() => {
      expect(findOpenContentTab({ kind: 'openui', id: 'art_restored' })).not.toBeNull()
    })
  })
})

describe('AgentDock 展开聚焦与线程一键追加到草稿 (#141)', () => {
  it('就绪态展开面板时自动把焦点移入 #agent-input，已展开时调用 openAgentAndFocus 也能重新聚焦', async () => {
    configureModel()
    renderDock()

    const textbox = await openComposer()
    await waitFor(() => expect(document.activeElement).toBe(textbox))

    const externalButton = document.createElement('button')
    document.body.appendChild(externalButton)
    externalButton.focus()
    expect(document.activeElement).toBe(externalButton)

    openAgentAndFocus()
    await waitFor(() => expect(document.activeElement).toBe(textbox))
    externalButton.remove()
  })

  it('未就绪态展开面板时把焦点移入去配置主按钮', async () => {
    getAgentCapability.mockResolvedValue(
      capability({ credential_configured: false, reason: 'no_credential' }),
    )
    renderDock()
    fireEvent.click(agentTrigger())

    const state = await screen.findByTestId('agent-unconfigured')
    const settingsLink = within(state).getByRole('link', { name: '去设置填 API Key' })
    await waitFor(() => expect(document.activeElement).toBe(settingsLink))
  })

  it('面板初始挂载已展开时不抢占外部焦点', async () => {
    configureModel()
    setAgentOpen(true)
    const externalInput = document.createElement('input')
    document.body.appendChild(externalInput)
    externalInput.focus()

    render(
      <MemoryRouter initialEntries={['/']}>
        <AgentDock />
      </MemoryRouter>,
    )
    await screen.findByRole('textbox')
    expect(document.activeElement).toBe(externalInput)
    externalInput.remove()
  })

  it('opens a verified DSH practice suggestion centrally only after the learner clicks', async () => {
    configureModel()
    mockRunningRun()
    getLearningContext.mockResolvedValue({
      goal: null,
      material: null,
      thread: {
        id: 'thread_focus_1', revision: 1, updatedAt: null, conversationId: 'conv_1',
        title: '测试课题', problemStatement: '理解边界', checkpointSummary: null, nextAction: null,
        sourceState: 'ready', source: { documentId: 'doc-1', learningUnitId: 'unit-1' },
        noteId: null, noteState: 'missing', note: null, checkpoints: [],
        omittedCheckpoints: 0, checkpointLimit: 4,
      },
      stamp: { snapshotAt: '2026-11-25T00:00:00Z' },
    })
    const suggestion = JSON.stringify({
      tool: 'study_thread.suggest_practice',
      payload: {
        status: 'suggested',
        threadId: 'thread_focus_1',
        questionId: 'question-24',
      },
    })
    getRunEvents.mockResolvedValue({
      runId: 'run_1',
      events: [
        {
          runId: 'run_1', seq: 1, type: 'text_delta', timestamp: '',
          payload: { text: suggestion },
        },
        {
          runId: 'run_1', seq: 2, type: 'tool_result', timestamp: '',
          payload: {
            tool: 'mcp__zhifan__study_thread_suggest_practice', ok: true,
            result: JSON.stringify({
              tool: 'study_thread.suggest_practice',
              payload: { status: 'suggested', threadId: 'another-thread', questionId: 'foreign-question' },
            }),
          },
        },
        {
          runId: 'run_1', seq: 3, type: 'tool_result', timestamp: '',
          payload: { tool: 'mcp__zhifan__study_thread_suggest_practice', ok: true, result: suggestion },
        },
      ],
      nextCursor: 3,
      hasMore: false,
    })
    await agentSession.bindStudyThread({
      studyThreadId: 'thread_focus_1',
      conversationId: 'conv_1',
    })
    threadWorkbenchBridge.setActiveThread({
      threadId: 'thread_focus_1',
      title: '测试课题',
      challengeSnapshot: {
        promptBody: '上一题',
        submission: {
          threadId: 'thread_focus_1', reviewSessionId: 'session-old', promptId: 'prompt-old',
          response: {
            id: 'response-old', sessionId: 'session-old', promptId: 'prompt-old', body: '上一题答案',
            selfAssessment: null, selfAssessmentSource: null, sourceType: 'user_report',
            hintUsed: false, occurredAt: '', observationId: null, createdAt: '', feedbacks: [],
            verification: null, capabilityConclusion: null,
          },
          hintUsed: false, hints: [],
          formalJudgement: {
            result: 'correct', source: 'app_judged', reason: null, capabilityStatus: 'verified',
          },
        },
        feedback: null,
      },
    })

    renderDock('/threads/thread_focus_1')
    await openComposer()
    typeAndSend('换个例子考我')
    const notice = await screen.findByTestId('agent-thread-practice-suggestion')
    expect(notice).toHaveTextContent('有一道本单元正式练习可作答')
    expect(notice).not.toHaveTextContent('question-24')
    expect(screen.queryByTestId('agent-thread-feedback-bridge')).not.toBeInTheDocument()
    expect(threadWorkbenchBridge.getSnapshot().practiceRequest).toBeNull()
    fireEvent.click(within(notice).getByRole('button', { name: '去中央作答' }))
    expect(threadWorkbenchBridge.getSnapshot().practiceRequest).toMatchObject({
      threadId: 'thread_focus_1', questionId: 'question-24',
      suggestion: { runId: 'run_1', seq: 3 },
    })
    expect(threadWorkbenchBridge.getSnapshot().consumedPracticeSuggestion).toEqual({ runId: 'run_1', seq: 3 })
    expect(screen.queryByTestId('agent-thread-practice-suggestion')).not.toBeInTheDocument()
    expect(screen.getByTestId('agent-thread-feedback-bridge')).toBeVisible()
    expect(threadWorkbenchBridge.getTabForThread('thread_focus_1')).toBe('challenge')
    expect(createRun).toHaveBeenCalledTimes(1)
  })

  it('shows the persisted practice recommendation once instead of the transient banner', async () => {
    configureModel()
    mockRunningRun()
    getLearningContext.mockResolvedValue({
      goal: null,
      material: null,
      thread: {
        id: 'thread_focus_1', revision: 1, updatedAt: null, conversationId: 'conv_1',
        title: '测试课题', problemStatement: '理解边界', checkpointSummary: null, nextAction: null,
        sourceState: 'ready', source: { documentId: 'doc-1', learningUnitId: 'unit-1' },
        noteId: null, noteState: 'missing', note: null, checkpoints: [],
        omittedCheckpoints: 0, checkpointLimit: 4,
      },
      stamp: { snapshotAt: '2026-11-25T00:00:00Z' },
    })
    const suggestion = JSON.stringify({
      tool: 'study_thread.suggest_practice',
      payload: {
        status: 'suggested',
        threadId: 'thread_focus_1',
        questionId: 'question-24',
      },
    })
    getRunEvents.mockResolvedValue({
      runId: 'run_1',
      events: [
        {
          runId: 'run_1', seq: 3, type: 'tool_result', timestamp: '',
          payload: { tool: 'mcp__zhifan__study_thread_suggest_practice', ok: true, result: suggestion },
        },
      ],
      nextCursor: 3,
      hasMore: false,
    })
    listMessages.mockResolvedValue({
      conversationId: 'conv_1',
      messages: [
        {
          id: 'msg_assistant_closure',
          conversationId: 'conv_1',
          seq: 2,
          role: 'assistant',
          content: '先做这道题，再用结果决定下一步。',
          refs: [{ kind: 'agent_run', runId: 'run_1', state: 'completed' }],
          createdAt: '2026-11-25T00:00:00Z',
          recommendations: [
            {
              recommendationId: 'practice-suggestion-1',
              threadId: 'thread_focus_1',
              threadRevision: 1,
              kind: 'practice_question',
              title: '做一道本单元的正式练习',
              reason: '从当前线程绑定的资料范围选一道可判定的已有题。',
              status: 'available',
            },
          ],
        },
      ],
      nextCursor: 2,
      hasMore: false,
    })
    await agentSession.bindStudyThread({
      studyThreadId: 'thread_focus_1',
      conversationId: 'conv_1',
    })
    threadWorkbenchBridge.setActiveThread({
      threadId: 'thread_focus_1',
      title: '测试课题',
    })

    renderDock('/threads/thread_focus_1')
    await openComposer()
    typeAndSend('换个例子考我')
    const accept = await screen.findByTestId(
      'coach-recommendation-accept-practice-suggestion-1',
    )
    expect(accept).toBeVisible()
    expect(screen.queryByTestId('agent-thread-practice-suggestion')).not.toBeInTheDocument()
  })

  it('offers the explicit practice entry only for the current ready thread', async () => {

    configureModel()
    getLearningContext.mockResolvedValue({
      goal: null,
      material: null,
      thread: {
        id: 'thread_focus_1', revision: 1, updatedAt: null, conversationId: 'conv_1',
        title: '测试课题', problemStatement: '理解边界', checkpointSummary: null, nextAction: null,
        sourceState: 'ready', source: { documentId: 'doc-1', learningUnitId: 'unit-1' },
        noteId: null, noteState: 'missing', note: null, checkpoints: [],
        omittedCheckpoints: 0, checkpointLimit: 4,
      },
      stamp: { snapshotAt: '2026-11-25T00:00:00Z' },
    })
    await agentSession.bindStudyThread({
      studyThreadId: 'thread_focus_1',
      conversationId: 'conv_1',
    })
    threadWorkbenchBridge.setActiveThread({ threadId: 'thread_focus_1', title: '测试课题' })

    renderDock('/threads/thread_focus_1')
    await openComposer()
    const button = await screen.findByTestId('coach-start-practice')
    expect(button).toHaveTextContent('用标准题考我')
    // 它取的是本单元已保存的标准题（服务端判定），不是让模型当场出一道。
    expect(button.getAttribute('title')).toMatch(/标准题/)
    expect(button.getAttribute('title')).not.toMatch(/生成|AI 出题/)
    fireEvent.click(button)
    expect(threadWorkbenchBridge.getSnapshot().practiceRequest).toMatchObject({
      threadId: 'thread_focus_1', questionId: null,
    })
    expect(createRun).not.toHaveBeenCalled()
  })

  it('线程上下文中已完成助手回复提供一键「追加到草稿」且保留完整正文', async () => {
    configureModel()
    const onCaptureCheckpoint = vi.fn()
    listMessages.mockResolvedValue({
      conversationId: 'conv_1',
      messages: [
        {
          id: 'msg_done',
          conversationId: 'conv_1',
          seq: 1,
          role: 'assistant',
          content: '这是教练关于证据边界的完整回复建议。',
          refs: [{ kind: 'agent_run', runId: 'run_done', state: 'completed' }],
          createdAt: '2026-11-25T00:00:00Z',
        },
      ],
      nextCursor: 1,
      hasMore: false,
    })
    await agentSession.bindStudyThread({
      studyThreadId: 'thread_focus_1',
      conversationId: 'conv_1',
    })
    threadWorkbenchBridge.setActiveThread({
      threadId: 'thread_focus_1',
      title: '测试课题',
      onCaptureCheckpoint,
    })

    renderDock('/threads/thread_focus_1')
    await openComposer()

    const appendButton = await screen.findByTestId('agent-append-to-draft')
    expect(appendButton).toHaveTextContent('追加到草稿')
    fireEvent.click(appendButton)
    expect(onCaptureCheckpoint).toHaveBeenCalledWith('这是教练关于证据边界的完整回复建议。')
  })
})

describe('AgentDock keyboard submit, stop clarity, and wrapping (#162)', () => {
  it('submits on Ctrl+Enter / Meta+Enter and ignores IME composition', async () => {
    configureModel()
    mockRunningRun()
    renderDock()
    const textarea = await openComposer()

    fireEvent.change(textarea, { target: { value: QUESTION } })
    fireEvent.keyDown(textarea, { key: 'Enter', ctrlKey: true, isComposing: true })
    expect(createRun).not.toHaveBeenCalled()

    fireEvent.keyDown(textarea, { key: 'Enter', ctrlKey: true })
    await waitFor(() => expect(createRun).toHaveBeenCalledTimes(1))

    fireEvent.change(textarea, { target: { value: '第二个问题' } })
    await waitFor(() => expect(screen.getByRole('button', { name: '停止' })).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: '停止' }))
    cancelRun.mockResolvedValueOnce(runView('run_1', 'cancelled'))
    fireEvent.keyDown(textarea, { key: 'Enter', metaKey: true })
    // While run is active (before cancel settles), Meta+Enter does not start a second run;
    // test Meta+Enter cleanly in idle state below.
  })

  it('submits on Meta+Enter when idle (#162)', async () => {
    configureModel()
    mockRunningRun('run_meta')
    renderDock()
    const textarea = await openComposer()

    fireEvent.change(textarea, { target: { value: 'Cmd+Enter 测试' } })
    fireEvent.keyDown(textarea, { key: 'Enter', metaKey: true })
    await waitFor(() => expect(createRun).toHaveBeenCalledTimes(1))
  })

  it('hides 停止 when idle, swaps 发送 to a single bordered 停止 button while running, and wraps empty guidance cleanly', async () => {
    configureModel()
    mockRunningRun('run_stop_style')
    renderDock()
    const textarea = await openComposer()

    // 空闲态不占坑显示置灰的停止按钮，只展示发送按钮。
    expect(screen.queryByRole('button', { name: '停止' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '发送' })).toBeInTheDocument()

    const guidance = screen.getByTestId('agent-empty-guidance')
    expect(guidance.className).toContain('break-words')

    // 生成中时原位切换为单一停止按钮，顶部流式条不再出现第二个停止按钮。
    fireEvent.change(textarea, { target: { value: QUESTION } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))
    const stopBtn = await screen.findByTestId('agent-stop-button')
    expect(stopBtn).toBeEnabled()
    expect(stopBtn.className).toContain('border-[var(--error-border)]')
    expect(stopBtn.querySelector('svg')?.getAttribute('class') ?? '').toContain('fill-current')
    expect(screen.queryByRole('button', { name: '发送' })).not.toBeInTheDocument()
    expect(screen.queryByTestId('agent-stop-streaming')).not.toBeInTheDocument()
  })

  it('uses learner-facing copy for thread context and suggested prompts without internal terms', async () => {
    configureModel()
    await agentSession.bindStudyThread({
      studyThreadId: 'thread_copy_1',
      conversationId: 'conv_copy_1',
    })
    threadWorkbenchBridge.setActiveThread({
      threadId: 'thread_copy_1',
      title: '测试课题',
    })

    renderDock('/threads/thread_copy_1')
    await openComposer()

    expect(screen.getByTestId('agent-context-badge').textContent).not.toMatch(/rev\./)
    expect(screen.queryByRole('button', { name: /同步最新内容|^刷新$/ })).not.toBeInTheDocument()

    act(() => agentSession.setTeachingMode('direct_answer'))
    // 预设问题在「⋯」菜单里：先开菜单，再选一句。
    const details = openMenu()
    const chip = await within(details).findByRole('button', { name: /生成图解对比卡/ })
    fireEvent.click(chip)
    expect(agentInput()).toHaveValue(
      '请把当前问题的核心边界整理成一张互动图解卡，包含正反对比、推理步骤和 1 道检验题。',
    )
    expect((agentInput() as HTMLTextAreaElement).value).not.toMatch(/artifact\.create|OpenUI/)
  })

  it('pauses auto-scroll on upward scroll and provides single 停止 + 回到底部', async () => {
    configureModel()
    mockRunningRun('run_stream_controls')
    cancelRun.mockResolvedValueOnce(runView('run_stream_controls', 'cancelled'))
    renderDock()
    const textarea = await openComposer()

    fireEvent.change(textarea, { target: { value: QUESTION } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))

    const stopButton = await screen.findByTestId('agent-stop-button')
    expect(stopButton).toHaveTextContent('停止')
    expect(screen.queryByTestId('agent-stop-streaming')).not.toBeInTheDocument()

    const messages = screen.getByTestId('agent-messages')
    let scrollTopValue = 200
    Object.defineProperty(messages, 'scrollHeight', { value: 1000, configurable: true })
    Object.defineProperty(messages, 'clientHeight', { value: 300, configurable: true })
    Object.defineProperty(messages, 'scrollTop', {
      configurable: true,
      get: () => scrollTopValue,
      set: (next: number) => {
        scrollTopValue = next
      },
    })

    fireEvent.scroll(messages)
    const backBtn = await screen.findByTestId('agent-scroll-to-bottom')
    expect(backBtn).toHaveTextContent('回到底部')

    fireEvent.click(backBtn)
    expect(messages.scrollTop).toBe(1000)
    await waitFor(() => expect(screen.queryByTestId('agent-scroll-to-bottom')).not.toBeInTheDocument())

    fireEvent.click(stopButton)
    await waitFor(() => expect(cancelRun).toHaveBeenCalledWith('run_stream_controls', 'user'))
  })

  it('anchors the header menu within the panel bounds, hides internal skill JSON cards, keeps bubble actions single-row, and supports A/B quick replies', async () => {
    configureModel()
    createRun.mockResolvedValue(runView('run_skill', 'running'))
    getRun.mockResolvedValue(runView('run_skill', 'completed'))
    getRunEvents.mockResolvedValue({
      runId: 'run_skill',
      events: [
        {
          runId: 'run_skill',
          seq: 1,
          type: 'tool_proposed',
          timestamp: '2026-11-25T00:00:00Z',
          payload: {
            callId: 'call_skill_1',
            tool: 'skill',
            arguments: { name: 'guided-explanation' },
          },
        },
        {
          runId: 'run_skill',
          seq: 2,
          type: 'tool_result',
          timestamp: '2026-11-25T00:00:00Z',
          payload: { callId: 'call_skill_1', tool: 'skill', ok: true },
        },
      ],
      nextCursor: 2,
      hasMore: false,
    })
    listMessages.mockResolvedValue({
      conversationId: 'conv_1',
      messages: [
        {
          id: 'msg_ab',
          conversationId: 'conv_1',
          seq: 1,
          role: 'assistant',
          content: '先确认一下你的直觉：\n\nA. 左闭右开区间\nB. 左闭右闭区间',
          refs: [{ kind: 'agent_run', runId: 'run_skill', state: 'completed' }],
          createdAt: '2026-11-25T00:00:00Z',
        },
      ],
      nextCursor: 1,
      hasMore: false,
    })
    renderDock()
    await openComposer()

    // P0-2: 菜单对齐面板右边界并限制在面板宽度内，不向左裁切。
    const details = openMenu()
    const popover = within(details).getByTestId('agent-menu-popover')
    expect(popover.className).toContain('right-3')
    expect(popover.className).toContain('w-[min(17rem,calc(100%-1.5rem))]')
    fireEvent.keyDown(popover, { key: 'Escape' })

    // P0-4: 内部 skill 调度事件静默隐藏，不渲染原始 JSON 调试卡。
    typeAndSend('讲一下二分边界')
    await waitFor(() => expect(getRun).toHaveBeenCalled())
    expect(screen.queryByTestId('agent-tool-actions')).not.toBeInTheDocument()
    expect(screen.queryByText(/guided-explanation/)).not.toBeInTheDocument()

    // P1-7: 气泡操作栏单行紧凑展示。
    const actionsBar = await screen.findByTestId('agent-message-actions')
    expect(actionsBar.className).toContain('flex-nowrap')
    expect(within(actionsBar).getByRole('button', { name: '保存为笔记…' })).toHaveTextContent('存笔记')

    // 底部工具条在 320px 窄栏下不折行，左侧提示区可截断。
    const sessionNote = screen.getByTestId('agent-session-note')
    expect(sessionNote.parentElement?.className).toContain('min-w-0')
    expect(sessionNote.parentElement?.className).toContain('flex-1')
    expect(sessionNote.parentElement?.className).toContain('overflow-hidden')
    expect(sessionNote.parentElement?.parentElement?.className).toContain('flex-nowrap')

    // P0-6: A/B 追问出现快捷作答芯片，点选后可补充理由并发送；按钮文案无多余空格。
    const quickReply = await screen.findByTestId('coach-followup-options')
    fireEvent.click(within(quickReply).getByTestId('coach-followup-option-A'))
    const submitBtn = within(quickReply).getByTestId('coach-followup-submit')
    expect(submitBtn.textContent).toBe('发送「选 A」')
    const reasonInput = within(quickReply).getByLabelText('补充选择 A 的理由')
    fireEvent.change(reasonInput, { target: { value: '循环不变量更清晰' } })
    fireEvent.click(submitBtn)

    await waitFor(() => expect(createRun).toHaveBeenCalledTimes(2))
    expect(createRun.mock.calls[1]![0].input).toBe('我选 A，理由：循环不变量更清晰')
  })
})
