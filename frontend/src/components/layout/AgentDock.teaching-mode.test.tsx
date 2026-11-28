import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AgentDock } from '@/components/layout/AgentDock'
import { AgentToggle } from '@/components/layout/AgentToggle'
import { TopNav } from '@/components/layout/TopNav'
import { agentSession } from '@/lib/agent/session-store'
import { resetTeachingModePreferences } from '@/lib/agent/teaching-mode-preference'
import * as agent from '@/lib/clients/agent'
import type { AgentCapability, RunView, TeachingMode } from '@/lib/clients/agent'
import * as desktopConfig from '@/lib/desktop-config-api'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'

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
    listConversationArtifacts: vi.fn(),
    getAgentCapability: vi.fn(),
    getLearningContext: vi.fn(),
  }
})

vi.mock('@/lib/desktop-config-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/desktop-config-api')>()
  return { ...actual, getConfigStatus: vi.fn() }
})

const createRun = vi.mocked(agent.createRun)
const getRun = vi.mocked(agent.getRun)
const getRunEvents = vi.mocked(agent.getRunEvents)
const listMessages = vi.mocked(agent.listMessages)
const listConversationArtifacts = vi.mocked(agent.listConversationArtifacts)
const getAgentCapability = vi.mocked(agent.getAgentCapability)
const getConfigStatus = vi.mocked(desktopConfig.getConfigStatus)
const getLearningContext = vi.mocked(agent.getLearningContext)

function completedRun(runId: string): RunView {
  return {
    runId,
    conversationId: 'conv_modes',
    state: 'completed',
    runtimeKind: 'dsh',
    finishReason: 'completed',
    errorCode: null,
    errorMessage: null,
    httpStatus: null,
    providerCode: null,
    lastSeq: 0,
    createdAt: '2026-11-24T00:00:00Z',
    updatedAt: '2026-11-24T00:00:01Z',
  }
}

function capability(): AgentCapability {
  return {
    runtime_ready: true,
    profile_ready: true,
    credential_configured: true,
    reason: null,
  }
}

function renderDock() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <TopNav actions={<AgentToggle />} />
      <AgentDock />
    </MemoryRouter>,
  )
}

/** 打开面板并等到输入框可用（就绪状态是异步读出来的）。 */
async function openComposer(): Promise<HTMLElement> {
  fireEvent.click(document.querySelector<HTMLButtonElement>('button[aria-controls="agent-dock"]')!)
  return screen.findByRole('textbox')
}

async function sendWith(mode: TeachingMode, text: string): Promise<void> {
  act(() => agentSession.setTeachingMode(mode))
  fireEvent.change(screen.getByRole('textbox'), { target: { value: text } })
  fireEvent.click(screen.getByRole('button', { name: '发送' }))
  await waitFor(() => expect(createRun).toHaveBeenCalledTimes(sentCount + 1))
  sentCount += 1
}

let sentCount = 0

beforeEach(() => {
  vi.clearAllMocks()
  sentCount = 0
  resetChromeLayout()
  resetTeachingModePreferences()
  agentSession.reset()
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
  listMessages.mockResolvedValue({
    conversationId: 'conv_modes',
    messages: [],
    nextCursor: 0,
    hasMore: false,
  })
  listConversationArtifacts.mockResolvedValue([])
  // 线程上下文必须先有预览才允许发送（「没看过的内容不发送」）；这里给最简预览。
  getLearningContext.mockResolvedValue({
    goal: null,
    material: null,
    thread: {
      id: 'th_modes',
      revision: 1,
      updatedAt: null,
      conversationId: 'conv_modes',
      title: '线程',
      problemStatement: null,
      checkpointSummary: null,
      nextAction: null,
      sourceState: 'unbound',
      source: null,
      noteId: null,
      noteState: 'absent',
      note: null,
      checkpoints: [],
      omittedCheckpoints: 0,
      checkpointLimit: 20,
    },
    stamp: { snapshotAt: '2026-11-24T00:00:00Z' },
  })
  getRunEvents.mockResolvedValue({
    runId: 'run_1',
    events: [],
    nextCursor: 0,
    hasMore: false,
  })
  // 每条 run 直接完成：这样下一次发送不会被「还有一条在跑」挡住。
  createRun.mockImplementation(async () => completedRun(`run_${sentCount + 1}`))
  getRun.mockImplementation(async (runId: string) => completedRun(runId))
})

describe('三种教学节奏都进下一次 run', () => {
  it('隐藏模式栏，并把会话当前的三种模式分别传给 run', async () => {
    renderDock()
    await openComposer()

    for (const name of ['先诊后教', '直接拆解', '直接考我']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
    expect(screen.queryByTestId('agent-mode-hint')).not.toBeInTheDocument()

    await sendWith('guided', '先考我一个点')
    await sendWith('direct_answer', '直接给我拆解')
    await sendWith('independent_practice', '出一道题考我')

    expect(createRun.mock.calls.map((call) => call[0].teachingMode)).toEqual([
      'guided',
      'direct_answer',
      'independent_practice',
    ])
    // 三次发送都在同一个对话里：切换没有把对话拆开（也没有新建第二次）。
    expect(createRun.mock.calls.map((call) => call[0].conversationId)).toEqual([
      undefined,
      'conv_modes',
      'conv_modes',
    ])
  })

  it('切换后不发送，下一次 run 仍然用新选中的模式（不是发完就复位）', async () => {
    renderDock()
    await openComposer()

    await sendWith('direct_answer', '直接拆解')
    act(() => {
      agentSession.setTeachingMode('independent_practice')
      agentSession.setTeachingMode('guided')
    })

    fireEvent.change(screen.getByRole('textbox'), { target: { value: '还是先诊断吧' } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))
    await waitFor(() => expect(createRun).toHaveBeenCalledTimes(2))

    expect(createRun.mock.calls.map((call) => call[0].teachingMode)).toEqual([
      'direct_answer',
      'guided',
    ])
  })
})

describe('线程作用域：切节奏同样进下一次 run', () => {
  it('线程内改节奏后，下一次 run 带的是这个线程选中的模式', async () => {
    const store = agentSession
    await store.bindStudyThread({ studyThreadId: 'th_modes', conversationId: 'conv_modes' })

    store.setTeachingMode('independent_practice')
    expect(await store.send('先别给答案，让我试讲')).toBe(true)

    expect(createRun).toHaveBeenCalledTimes(1)
    expect(createRun.mock.calls[0]![0].teachingMode).toBe('independent_practice')
    expect(createRun.mock.calls[0]![0].conversationId).toBe('conv_modes')
    store.detach('panel-closed')
  })
})

describe('独立练习的输入', () => {
  it('隐藏原来的模式出口，程序改变模式时仍保留当前输入', async () => {
    renderDock()
    const input = await openComposer()
    await sendWith('independent_practice', '让我自己试一题')

    expect(screen.queryByRole('button', { name: '结束练习，直接讲解' })).not.toBeInTheDocument()
    fireEvent.change(input, { target: { value: '我想直接听你讲' } })
    act(() => agentSession.setTeachingMode('direct_answer'))
    expect(input).toHaveValue('我想直接听你讲')

    fireEvent.click(screen.getByRole('button', { name: '发送' }))
    await waitFor(() => expect(createRun).toHaveBeenCalledTimes(2))
    expect(createRun.mock.calls[1]?.[0].teachingMode).toBe('direct_answer')
  })
})
