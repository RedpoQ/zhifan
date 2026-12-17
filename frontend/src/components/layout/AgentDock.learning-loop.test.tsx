import { readFileSync } from 'node:fs'
import path from 'node:path'

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AgentDock } from '@/components/layout/AgentDock'
import { AgentToggle } from '@/components/layout/AgentToggle'
import { TopNav } from '@/components/layout/TopNav'
import { AGENT_SESSION_STORAGE_KEY, agentSession } from '@/lib/agent/session-store'
import * as desktopConfig from '@/lib/desktop-config-api'
import * as agent from '@/lib/clients/agent'
import { AgentApiError } from '@/lib/clients/agent'
import type { AgentCapability, MessageView, RunView } from '@/lib/clients/agent'
import * as goals from '@/lib/clients/goals'
import * as notes from '@/lib/clients/notes'
import * as learningUnits from '@/lib/api'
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
    listConversationArtifacts: vi.fn().mockResolvedValue([]),
    getAgentCapability: vi.fn(),
    listMessages: vi.fn(),
    getLearningContext: vi.fn(),
  }
})

vi.mock('@/lib/desktop-config-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/desktop-config-api')>()
  return { ...actual, getConfigStatus: vi.fn() }
})

vi.mock('@/lib/clients/goals', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/goals')>()
  return { ...actual, listGoals: vi.fn() }
})

vi.mock('@/lib/clients/notes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/notes')>()
  return {
    ...actual,
    createNote: vi.fn(),
    getNote: vi.fn(),
    setNoteGoals: vi.fn(),
  }
})

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return { ...actual, getLearningUnits: vi.fn() }
})

const getAgentCapability = vi.mocked(agent.getAgentCapability)
const createRun = vi.mocked(agent.createRun)
const cancelRun = vi.mocked(agent.cancelRun)
const getRun = vi.mocked(agent.getRun)
const getRunEvents = vi.mocked(agent.getRunEvents)
const listMessages = vi.mocked(agent.listMessages)
const getLearningContext = vi.mocked(agent.getLearningContext)
const listGoals = vi.mocked(goals.listGoals)
const createNote = vi.mocked(notes.createNote)
const getNote = vi.mocked(notes.getNote)
const setNoteGoals = vi.mocked(notes.setNoteGoals)
const getLearningUnits = vi.mocked(learningUnits.getLearningUnits)

const CONVERSATION = 'conv_1'

const STAMP = {
  goalId: 'goal_1',
  goalIntentVersionNo: 1,
  contextFingerprint: 'ctx',
  snapshotAt: '2026-11-14T00:00:00+00:00',
}

function capability(): AgentCapability {
  return {
    runtime_ready: true,
    profile_ready: true,
    credential_configured: true,
    reason: null,
    activeProviderId: 'provider',
    selectionReady: true,
  }
}

function runView(overrides: Partial<RunView> = {}): RunView {
  return {
    runId: 'run_1',
    conversationId: CONVERSATION,
    state: 'completed',
    runtimeKind: 'dsh',
    finishReason: 'completed',
    errorCode: null,
    errorMessage: null,
    httpStatus: null,
    providerCode: null,
    lastSeq: 3,
    createdAt: '2026-11-14T00:00:00Z',
    updatedAt: '2026-11-14T00:00:01Z',
    historyMessages: 2,
    historyOmitted: 0,
    historyHasOlder: false,
    historyTruncated: false,
    ...overrides,
  }
}

const reply: MessageView = {
  id: 'msg_2',
  conversationId: CONVERSATION,
  seq: 2,
  role: 'assistant',
  content: '二分查找每次把区间折半。',
  refs: [
    {
      kind: 'agent_run',
      runId: 'run_1',
      state: 'completed',
      goalId: 'goal_1',
      goalName: '学会二分查找',
      documentId: 'doc_1',
      learningUnitId: 'unit_1',
      contentRevisionId: 'rev_1',
      documentTitle: '算法资料',
      unitTitle: '二分查找',
    },
  ],
  createdAt: '2026-11-14T00:00:01Z',
}

const question: MessageView = {
  id: 'msg_1',
  conversationId: CONVERSATION,
  seq: 1,
  role: 'user',
  content: '解释一下二分查找',
  refs: [{ kind: 'agent_run_input', runId: 'run_1', goalId: 'goal_1' }],
  createdAt: '2026-11-14T00:00:00Z',
}

function mockTranscript(messages: MessageView[]) {
  listMessages.mockResolvedValue({
    conversationId: CONVERSATION,
    messages,
    nextCursor: messages.length ? messages[messages.length - 1]!.seq : 0,
    hasMore: false,
  })
}

function renderDock(entry = '/') {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <TopNav actions={<AgentToggle />} />
      <AgentDock />
    </MemoryRouter>,
  )
}

async function openPanel() {
  const trigger = document.querySelector<HTMLButtonElement>('button[aria-controls="agent-dock"]')!
  fireEvent.click(trigger)
  await screen.findByRole('textbox')
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  // The session store is a module singleton: leaving state behind would leak a
  // restored conversation or an open note draft into the next test.
  agentSession.reset()
  resetChromeLayout()
  getAgentCapability.mockResolvedValue(capability())
  vi.mocked(desktopConfig.getConfigStatus).mockResolvedValue({
    configured: true,
    provider: 'deepseek',
    has_api_key: true,
    base_url: 'https://api.deepseek.com',
    model: 'deepseek-chat',
    llm_enabled: true,
    state: 'configured',
    last_test_message: null,
  })
  getRunEvents.mockResolvedValue({ runId: 'run_1', events: [], nextCursor: 0, hasMore: false })
  listGoals.mockResolvedValue({ goals: [], total: 0 })
  getLearningUnits.mockResolvedValue({ documentId: 'doc_1', units: [], total: 0 })
})

describe('恢复的对话', () => {
  it('restores a saved card after a failed run even when the coach cannot send', async () => {
    getAgentCapability.mockResolvedValue({ ...capability(), runtime_ready: false, reason: 'no_runtime' })
    localStorage.setItem(AGENT_SESSION_STORAGE_KEY, JSON.stringify({ conversationId: CONVERSATION, runId: 'failed_1' }))
    mockTranscript([])
    vi.mocked(agent.listConversationArtifacts).mockResolvedValueOnce([{ artifactId: 'saved_1' }])
    getRun.mockResolvedValue(runView({ runId: 'failed_1', state: 'failed', finishReason: 'error' }))
    renderDock()
    fireEvent.click(screen.getByRole('button', { name: '打开教练' }))

    expect(await screen.findByTestId('agent-runtime-unavailable')).toBeVisible()
    expect(await screen.findByTestId('agent-open-artifact')).toBeVisible()
    expect(agentSession.getSnapshot().artifactIds).toContain('saved_1')
    expect(screen.queryByRole('textbox')).toBeNull()
    expect(createRun).not.toHaveBeenCalled()
    expect(cancelRun).not.toHaveBeenCalled()
  })

  it('reopens the same conversation after a refresh and keeps the reply readable', async () => {
    localStorage.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({ conversationId: CONVERSATION, runId: 'run_1' }),
    )
    mockTranscript([question, reply])
    getRun.mockResolvedValue(runView())
    renderDock()
    await openPanel()

    const transcript = await screen.findByTestId('agent-transcript')
    expect(within(transcript).getByText('解释一下二分查找')).toBeInTheDocument()
    expect(within(transcript).getByText('二分查找每次把区间折半。')).toBeInTheDocument()
    expect(screen.getByTestId('agent-conversation-state')).toHaveTextContent('已恢复这次对话')
  })

  it('keeps assistant actions visible without hover and isolates transcript scrolling', async () => {
    localStorage.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({ conversationId: CONVERSATION, runId: 'run_1' }),
    )
    mockTranscript([
      question,
      {
        ...reply,
        id: 'msg_old',
        seq: 2,
        content: '较早的一条回复',
        refs: [{ kind: 'agent_run', runId: 'run_old', state: 'completed' }],
      },
      { ...reply, id: 'msg_new', seq: 3, content: '最新的一条回复' },
    ])
    getRun.mockResolvedValue(runView())
    renderDock()
    await openPanel()

    const transcript = await screen.findByTestId('agent-transcript')
    const rows = within(transcript).getAllByTestId('agent-message-assistant')
    expect(rows).toHaveLength(2)
    const actionBar = (row: HTMLElement): HTMLElement => {
      const bar = within(row).getByRole('button', { name: '复制' }).parentElement
      if (!(bar instanceof HTMLElement)) throw new Error('message action bar missing')
      return bar
    }
    const older = actionBar(rows[0]!)
    expect(older.className).toContain('opacity-80')
    expect(older.className).not.toContain('opacity-0')
    const latest = actionBar(rows[1]!)
    expect(latest.className).toContain('opacity-100')
    expect(latest.className).not.toContain('opacity-0')
    expect(screen.getByTestId('agent-messages').className).toContain('overscroll-contain')
  })

  it('explains empty-conversation quick prompts and fills the draft from one', async () => {
    mockTranscript([])
    renderDock()
    await openPanel()

    const messages = screen.getByTestId('agent-messages')
    expect(within(messages).getByText('点一项填入输入框，可修改后再发：')).toBeInTheDocument()
    expect(messages.className).toContain('overscroll-contain')
    fireEvent.click(within(messages).getByRole('button', { name: '先诊再讲' }))
    expect(agentSession.getDraft()).toBe('先出一道小问题诊断我对当前内容的理解，再按我的回答讲解。')
  })

  it('renders restored assistant markdown while leaving the user original untouched', async () => {
    localStorage.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({ conversationId: CONVERSATION, runId: 'run_1' }),
    )
    const originalQuestion = '# 原文不是标题\n<script>alert(1)</script>'
    const markdownReply =
      '## 讲解\n\n| 名称 | 值 |\n| --- | --- |\n| 甲 | 1 |\n\n```python\ndef f():\n    return 1\n```'
    mockTranscript([
      { ...question, content: originalQuestion },
      { ...reply, content: markdownReply },
    ])
    getRun.mockResolvedValue(runView())
    renderDock()
    await openPanel()

    const transcript = await screen.findByTestId('agent-transcript')
    const userRow = within(transcript).getByTestId('agent-message-user')
    expect(userRow.textContent).toContain(originalQuestion)
    expect(within(userRow).queryByRole('heading')).not.toBeInTheDocument()
    expect(userRow.querySelector('script')).toBeNull()

    const assistantRow = within(transcript).getByTestId('agent-message-assistant')
    expect(within(assistantRow).getByRole('heading', { level: 2, name: '讲解' })).toBeInTheDocument()
    expect(within(assistantRow).getByRole('table')).toBeInTheDocument()
    expect(within(assistantRow).getByTestId('markdown-code-block').textContent).toBe(
      'def f():\n    return 1',
    )
  })

  it('renders restored assistant formulas while keeping code and currency literal', async () => {
    localStorage.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({ conversationId: CONVERSATION, runId: 'run_1' }),
    )
    const mathReply =
      '结论 $a^2 + b^2 = c^2$\n\n$$\n\\frac{1}{2}\n$$\n\n单价 $12.50：\n\n```python\nprice = "$12.50"\n```'
    mockTranscript([
      { ...question, content: '用公式解释' },
      { ...reply, content: mathReply },
    ])
    getRun.mockResolvedValue(runView())
    renderDock()
    await openPanel()

    const transcript = await screen.findByTestId('agent-transcript')
    const assistantRow = within(transcript).getByTestId('agent-message-assistant')
    expect(within(assistantRow).getByTestId('math-inline')).toHaveAttribute(
      'data-math-source',
      'a^2 + b^2 = c^2',
    )
    expect(within(assistantRow).getByTestId('math-block')).toHaveAttribute(
      'data-math-source',
      '\\frac{1}{2}',
    )
    expect(within(assistantRow).getByTestId('math-fraction').textContent).toBe('12')
    expect(assistantRow.textContent).toContain('单价 $12.50：')
    expect(within(assistantRow).getByTestId('markdown-code-block').textContent).toBe(
      'price = "$12.50"',
    )
  })

  it('marks an unfinished reply instead of presenting it as a finished answer', async () => {
    localStorage.setItem(AGENT_SESSION_STORAGE_KEY, JSON.stringify({ conversationId: CONVERSATION }))
    mockTranscript([
      question,
      {
        ...reply,
        refs: [
          {
            kind: 'agent_run',
            runId: 'run_1',
            state: 'cancelled',
            goalId: 'goal_1',
            documentId: 'doc_1',
            learningUnitId: 'unit_1',
            contentRevisionId: 'rev_1',
          },
        ],
      },
    ])
    renderDock()
    await openPanel()

    expect(await screen.findByTestId('agent-message-incomplete')).toHaveTextContent('没有完成')
    expect(screen.queryByText('保存为笔记…')).not.toBeInTheDocument()
  })

  it('starts a new conversation from the panel, isolating the history', async () => {
    localStorage.setItem(AGENT_SESSION_STORAGE_KEY, JSON.stringify({ conversationId: CONVERSATION }))
    mockTranscript([question, reply])
    renderDock()
    await openPanel()
    await waitFor(() =>
      expect(screen.getByTestId('agent-conversation-state')).toHaveTextContent('已恢复这次对话'),
    )

    fireEvent.click(screen.getByLabelText('教练菜单'))
    fireEvent.click(screen.getByRole('button', { name: '清空本轮对话' }))

    expect(screen.getByTestId('agent-conversation-state')).toHaveTextContent('还没有对话')
    expect(screen.queryByTestId('agent-transcript')).not.toBeInTheDocument()
    expect(localStorage.getItem(AGENT_SESSION_STORAGE_KEY)).toBeNull()
  })

  it('clears the visible thread round and keeps the existing conversation binding', async () => {
    const binding = { studyThreadId: 'thread_1', conversationId: CONVERSATION }
    mockTranscript([question, reply])
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: {} })
    await agentSession.bindStudyThread(binding)
    renderDock('/threads/thread_1')
    await openPanel()
    expect(screen.getByTestId('agent-transcript')).toHaveTextContent(reply.content)

    fireEvent.click(screen.getByLabelText('教练菜单'))
    fireEvent.click(screen.getByRole('button', { name: /^清空本轮对话/ }))
    // The clear itself is synchronous, but a full-suite run with eight workers can
    // deliver React's re-render after this line, so a bare assertion ties the test
    // to CPU pressure rather than to behaviour. Wait for the transcript to leave.
    await waitFor(() => expect(screen.queryByTestId('agent-transcript')).not.toBeInTheDocument())
    expect(agentSession.getSnapshot().conversationId).toBe(CONVERSATION)
    expect(listMessages).toHaveBeenCalledTimes(1)

    const nextQuestion = { ...question, id: 'msg_3', seq: 3, content: '下一轮的问题' }
    mockTranscript([question, reply, nextQuestion])
    await act(() => agentSession.bindStudyThread({ ...binding, forceRefresh: true }))
    expect(screen.getByTestId('agent-transcript')).toHaveTextContent(nextQuestion.content)
    expect(screen.getByTestId('agent-transcript')).not.toHaveTextContent(reply.content)
  })
})

describe('运行中的流式回复', () => {
  it('shows the streamed text while the run is active, even though the user row is stored', async () => {
    const userRow = { ...question, refs: [{ kind: 'agent_run_input', runId: 'run_1' }] }
    mockTranscript([userRow])
    createRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    getRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    getRunEvents.mockResolvedValue({
      runId: 'run_1',
      events: [
        {
          runId: 'run_1',
          seq: 1,
          type: 'text_delta',
          timestamp: '2026-11-14T00:00:01Z',
          payload: { text: '正在逐字回答' },
        },
      ],
      nextCursor: 1,
      hasMore: false,
    })
    renderDock()
    await openPanel()

    fireEvent.change(screen.getByRole('textbox'), { target: { value: '解释一下' } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))

    // The element exists from the first frame; wait for the streamed page.
    await waitFor(() =>
      expect(screen.getByTestId('agent-reply')).toHaveTextContent('正在逐字回答'),
    )
  })

  it('renders markdown structure while a reply is still streaming and keeps stop available', async () => {
    const userRow = { ...question, refs: [{ kind: 'agent_run_input', runId: 'run_1' }] }
    mockTranscript([userRow])
    createRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    getRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    getRunEvents.mockResolvedValue({
      runId: 'run_1',
      events: [
        {
          runId: 'run_1',
          seq: 1,
          type: 'text_delta',
          timestamp: '2026-11-14T00:00:01Z',
          payload: { text: '# 标题\n\n```python\nprint(1)' },
        },
      ],
      nextCursor: 1,
      hasMore: false,
    })
    renderDock()
    await openPanel()

    fireEvent.change(screen.getByRole('textbox'), { target: { value: '解释一下' } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))

    const streamed = await screen.findByTestId('agent-reply')
    await waitFor(() =>
      expect(within(streamed).getByRole('heading', { level: 1, name: '标题' })).toBeInTheDocument(),
    )
    expect(within(streamed).getByTestId('markdown-code-block').textContent).toBe('print(1)')
    expect(screen.queryByTestId('agent-stop-streaming')).toBeNull()
    expect(screen.getByTestId('agent-stop-button')).toBeVisible()

    cancelRun.mockResolvedValue(runView({ runId: 'run_1', state: 'cancelled' }))
    fireEvent.click(screen.getByTestId('agent-stop-button'))
    await waitFor(() =>
      expect(screen.getByTestId('agent-run-state')).toHaveAttribute('data-state', 'cancelled'),
    )
    const afterStop = screen.getByTestId('agent-reply')
    expect(within(afterStop).getByRole('heading', { level: 1, name: '标题' })).toBeInTheDocument()
    expect(afterStop).toHaveTextContent('print(1)')
  })

  it('renders a streamed formula once its delimiters arrive and keeps stop available', async () => {
    const userRow = { ...question, refs: [{ kind: 'agent_run_input', runId: 'run_1' }] }
    mockTranscript([userRow])
    createRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    getRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    getRunEvents.mockResolvedValue({
      runId: 'run_1',
      events: [
        {
          runId: 'run_1',
          seq: 1,
          type: 'text_delta',
          timestamp: '2026-11-14T00:00:01Z',
          payload: { text: '结论 $a^2' },
        },
        {
          runId: 'run_1',
          seq: 2,
          type: 'text_delta',
          timestamp: '2026-11-14T00:00:02Z',
          payload: { text: ' + b^2 = c^2$，且 $x^{2$ 保持原文。' },
        },
      ],
      nextCursor: 2,
      hasMore: false,
    })
    renderDock()
    await openPanel()

    fireEvent.change(screen.getByRole('textbox'), { target: { value: '解释一下' } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))

    const streamed = await screen.findByTestId('agent-reply')
    await waitFor(() =>
      expect(within(streamed).getByTestId('math-inline')).toHaveAttribute(
        'data-math-source',
        'a^2 + b^2 = c^2',
      ),
    )
    expect(streamed.textContent).toContain('$x^{2$ 保持原文。')
    expect(screen.queryByTestId('agent-stop-streaming')).toBeNull()
    expect(screen.getByTestId('agent-stop-button')).toBeVisible()

    cancelRun.mockResolvedValue(runView({ runId: 'run_1', state: 'cancelled' }))
    fireEvent.click(screen.getByTestId('agent-stop-button'))
    await waitFor(() =>
      expect(screen.getByTestId('agent-run-state')).toHaveAttribute('data-state', 'cancelled'),
    )
    expect(within(screen.getByTestId('agent-reply')).getByTestId('math-inline')).toHaveAttribute(
      'data-math-source',
      'a^2 + b^2 = c^2',
    )
  })

  it('does not show the stream twice once the reply is a stored message', async () => {
    localStorage.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({ conversationId: CONVERSATION, runId: 'run_1' }),
    )
    mockTranscript([question, reply])
    getRun.mockResolvedValue(runView())
    renderDock()
    await openPanel()

    await screen.findByTestId('agent-transcript')
    // The stored assistant message is the fact; no second copy next to it.
    expect(await screen.findByText('二分查找每次把区间折半。')).toBeInTheDocument()
    expect(screen.queryByTestId('agent-reply')).not.toBeInTheDocument()
  })
})

describe('学习上下文', () => {
  it('shows exactly what will be sent before sending', async () => {
    listGoals.mockResolvedValue({
      goals: [
        {
          id: 'goal_1',
          createdAt: '2026-11-14T00:00:00Z',
          intentStatus: 'current',
          name: '学会二分查找',
          shortName: null,
          goalKind: 'open_learning',
          deadline: null,
          weeklyBudgetMinutes: null,
          intentVersionNo: 1,
          lifecycleStatus: 'active',
          planRevisionNo: null,
          completionConfirmation: {
            status: 'unknown',
            intentVersionId: null,
            confirmedAt: null,
          },
        },
      ],
      total: 1,
    })
    getLearningUnits.mockResolvedValue({
      documentId: 'doc_1',
      total: 1,
      units: [
        {
          id: 'unit_1',
          documentId: 'doc_1',
          title: '二分查找',
          summary: '',
          keyPoints: [],
          difficulties: [],
          sourceRefs: [],
          status: 'ready',
        },
      ],
    })
    getLearningContext.mockResolvedValue({
      goal: {
        id: 'goal_1',
        name: '学会二分查找',
        intentVersionNo: 1,
        goalKind: 'open_learning',
        shortName: null,
        deadline: null,
        lifecycleStatus: 'active',
        description: null,
        descriptionTruncated: false,
      },
      material: {
        documentId: 'doc_1',
        learningUnitId: 'unit_1',
        contentRevisionId: 'rev_1',
        documentTitle: '算法资料',
        unitTitle: '二分查找',
        excerpt: '二分查找只在有序数组上使用。',
        charCount: 13,
        truncated: false,
        unitStatus: 'RESOLVED',
        fingerprint: 'mat',
        limitChars: 1200,
        limitations: [],
      },
      stamp: { goalId: 'goal_1', contextFingerprint: 'ctx' },
    })
    renderDock('/read/doc_1/unit_1')
    await openPanel()

    fireEvent.click(screen.getByTestId('agent-context-toggle'))
    const goalSelect = await screen.findByTestId('agent-context-goal')
    fireEvent.change(goalSelect, { target: { value: 'goal_1' } })
    await waitFor(() => expect(getLearningContext).toHaveBeenCalled())
    const unitSelect = await screen.findByTestId('agent-context-unit')
    await waitFor(() => expect(unitSelect).toBeEnabled())
    fireEvent.change(unitSelect, { target: { value: 'unit_1' } })

    const preview = await screen.findByTestId('agent-context-preview')
    expect(within(preview).getByText(/二分查找只在有序数组上使用。/)).toBeInTheDocument()
    expect(preview).toHaveTextContent('13 字')
    expect(screen.getByTestId('agent-context-summary')).toHaveTextContent('学会二分查找')

    createRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    getRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    fireEvent.change(screen.getByRole('textbox'), { target: { value: '解释这一段' } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))

    await waitFor(() => expect(createRun).toHaveBeenCalledTimes(1))
    const context = createRun.mock.calls[0]![0].context
    expect(context).toMatchObject({
      goalId: 'goal_1',
      documentId: 'doc_1',
      learningUnitId: 'unit_1',
      contextFingerprint: 'ctx',
    })
    expect(JSON.stringify(context)).not.toContain('二分查找只在有序数组上使用。')
  })

  it('shows the bounded segment outline and unread range that will be sent', async () => {
    listGoals.mockResolvedValue({
      goals: [
        {
          id: 'goal_1',
          createdAt: '2026-11-14T00:00:00Z',
          intentStatus: 'current',
          name: '学会二分查找',
          shortName: null,
          goalKind: 'open_learning',
          deadline: null,
          weeklyBudgetMinutes: null,
          intentVersionNo: 1,
          lifecycleStatus: 'active',
          planRevisionNo: null,
          completionConfirmation: {
            status: 'unknown',
            intentVersionId: null,
            confirmedAt: null,
          },
        },
      ],
      total: 1,
    })
    getLearningUnits.mockResolvedValue({
      documentId: 'doc_1',
      total: 1,
      units: [
        {
          id: 'unit_1',
          documentId: 'doc_1',
          title: '二分查找',
          summary: '',
          keyPoints: [],
          difficulties: [],
          sourceRefs: [],
          status: 'ready',
        },
      ],
    })
    const excerpt = '当前段正文'
    getLearningContext.mockResolvedValue({
      goal: null,
      material: {
        documentId: 'doc_1',
        learningUnitId: 'unit_1',
        contentRevisionId: 'rev_1',
        documentTitle: '算法资料',
        unitTitle: '二分查找',
        excerpt,
        charCount: excerpt.length,
        truncated: true,
        unitStatus: 'RESOLVED',
        fingerprint: 'mat',
        limitChars: 1200,
        limitations: [],
        segmentIndex: 1,
        segmentCount: 3,
        segmentCharStart: 0,
        segmentCharEnd: excerpt.length,
        totalChars: 3600,
        nextSegment: 2,
        outline: [
          { index: 1, section: '第一节', sections: ['第一节'], charCount: 5, charStart: 0, charEnd: 5 },
          { index: 2, section: '第二节', sections: ['第二节'], charCount: 1200, charStart: 5, charEnd: 1205 },
          { index: 3, section: '第三节', sections: ['第三节'], charCount: 2395, charStart: 1205, charEnd: 3600 },
        ],
      },
      stamp: {
        goalId: 'goal_1',
        contextFingerprint: 'ctx',
        materialSegmentIndex: 1,
        materialSegmentCount: 3,
        materialReadingFingerprint: 'read-fp',
        snapshotAt: '2026-11-14T00:00:00+00:00',
      },
    })
    renderDock('/read/doc_1/unit_1')
    await openPanel()
    fireEvent.click(screen.getByTestId('agent-context-toggle'))
    const goalSelect = await screen.findByTestId('agent-context-goal')
    fireEvent.change(goalSelect, { target: { value: 'goal_1' } })
    await waitFor(() => expect(getLearningContext).toHaveBeenCalled())
    const unitSelect = await screen.findByTestId('agent-context-unit')
    await waitFor(() => expect(unitSelect).toBeEnabled())
    fireEvent.change(unitSelect, { target: { value: 'unit_1' } })

    const preview = await screen.findByTestId('agent-context-preview')
    expect(preview).toHaveTextContent('第 1/3 段')
    expect(preview).toHaveTextContent('还有 3595 字未发送')
    expect(screen.getByTestId('agent-context-unread')).toHaveTextContent('未读范围：第 2–3 段')
    expect(screen.getByTestId('agent-context-unread')).toHaveTextContent('document.read_unit')
    expect(screen.getByTestId('agent-context-outline')).toHaveTextContent('第二节')
    expect(screen.getByTestId('agent-context-outline')).toHaveTextContent('当前段 第 1 段')

    createRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    getRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    fireEvent.change(screen.getByRole('textbox'), { target: { value: '继续' } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))

    await waitFor(() => expect(createRun).toHaveBeenCalledTimes(1))
    expect(createRun.mock.calls[0]![0].context).toMatchObject({
      documentId: 'doc_1',
      learningUnitId: 'unit_1',
      materialSegmentIndex: 1,
      materialSegmentCount: 3,
      materialReadingFingerprint: 'read-fp',
    })
  })

  it('shows every field that is actually sent (goal details, titles, limits)', async () => {
    listGoals.mockResolvedValue({
      goals: [
        {
          id: 'goal_1',
          createdAt: '2026-11-14T00:00:00Z',
          intentStatus: 'current',
          name: '学会二分查找',
          shortName: '二分',
          goalKind: 'open_learning',
          deadline: '2026-12-31',
          weeklyBudgetMinutes: 120,
          intentVersionNo: 1,
          lifecycleStatus: 'active',
          planRevisionNo: null,
          completionConfirmation: {
            status: 'unknown',
            intentVersionId: null,
            confirmedAt: null,
          },
        },
      ],
      total: 1,
    })
    getLearningUnits.mockResolvedValue({
      documentId: 'doc_1',
      total: 1,
      units: [
        {
          id: 'unit_1',
          documentId: 'doc_1',
          title: '二分查找',
          summary: '',
          keyPoints: [],
          difficulties: [],
          sourceRefs: [],
          status: 'ready',
        },
      ],
    })
    getLearningContext.mockResolvedValue({
      goal: {
        id: 'goal_1',
        name: '学会二分查找',
        intentVersionNo: 1,
        goalKind: 'open_learning',
        shortName: '二分',
        deadline: '2026-12-31',
        lifecycleStatus: 'active',
        description: '把二分查找讲到能给同事讲清楚。',
        descriptionTruncated: true,
      },
      material: {
        documentId: 'doc_1',
        learningUnitId: 'unit_1',
        contentRevisionId: 'rev_1',
        documentTitle: '算法资料',
        unitTitle: '二分查找',
        excerpt: '二分查找只在有序数组上使用。',
        charCount: 13,
        truncated: true,
        unitStatus: 'RESOLVED',
        fingerprint: 'mat',
        limitChars: 1200,
        limitations: ['文本型阅读；表格以基础文本结构展示。'],
      },
      stamp: { goalId: 'goal_1', contextFingerprint: 'ctx' },
    })
    renderDock('/read/doc_1/unit_1')
    await openPanel()

    fireEvent.click(screen.getByTestId('agent-context-toggle'))
    await screen.findByTestId('agent-context-goal')
    fireEvent.change(screen.getByTestId('agent-context-goal'), { target: { value: 'goal_1' } })
    await waitFor(() => expect(getLearningContext).toHaveBeenCalled())
    const unitSelect = await screen.findByTestId('agent-context-unit')
    await waitFor(() => expect(unitSelect).toBeEnabled())
    fireEvent.change(unitSelect, { target: { value: 'unit_1' } })

    await screen.findByTestId('agent-context-preview')
    const preview = screen.getByTestId('agent-learning-context')
    // Every prompt field is visible with the same wording the prompt uses.
    expect(preview).toHaveTextContent('简称')
    expect(preview).toHaveTextContent('二分')
    expect(preview).toHaveTextContent('类型')
    expect(preview).toHaveTextContent('2026-12-31')
    expect(preview).toHaveTextContent('把二分查找讲到能给同事讲清楚。')
    expect(preview).toHaveTextContent('目标说明已截断')
    expect(preview).toHaveTextContent('资料')
    expect(preview).toHaveTextContent('算法资料')
    expect(preview).toHaveTextContent('文本型阅读；表格以基础文本结构展示。')
    expect(preview).toHaveTextContent('节选')
  })

  it('says materials are optional when no document is open', async () => {
    renderDock('/notes')
    await openPanel()
    fireEvent.click(screen.getByTestId('agent-context-toggle'))
    expect(await screen.findByText(/资料不是学习的前置条件/)).toBeInTheDocument()
  })
})

describe('对话忙碌的出路', () => {
  it('shows the executable message and a stop control for the blocking run', async () => {
    mockTranscript([])
    createRun.mockRejectedValue(
      new AgentApiError('busy', 'CONVERSATION_BUSY', 409, null, 'run_blocking'),
    )
    cancelRun.mockResolvedValue(runView({ runId: 'run_blocking', state: 'cancelled' }))
    renderDock()
    await openPanel()

    fireEvent.change(screen.getByRole('textbox'), { target: { value: '再来一条' } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('先停止它'),
    )
    expect(screen.getByRole('alert')).toHaveTextContent('新对话')

    fireEvent.click(screen.getByTestId('agent-stop-blocked'))
    await waitFor(() =>
      expect(cancelRun).toHaveBeenCalledWith('run_blocking', 'user'),
    )
  })
})

describe('空回复的显示', () => {
  it('shows the run error instead of pretending the empty run finished', async () => {
    mockTranscript([])
    createRun.mockResolvedValue(
      runView({
        state: 'failed',
        finishReason: 'error',
        errorCode: 'EMPTY_RESPONSE',
        errorMessage: '模型这次没有返回任何内容，所以这次运行没有完成。可以直接重新发送这一问。',
      }),
    )
    getRun.mockResolvedValue(
      runView({
        state: 'failed',
        finishReason: 'error',
        errorCode: 'EMPTY_RESPONSE',
        errorMessage: '模型这次没有返回任何内容，所以这次运行没有完成。可以直接重新发送这一问。',
      }),
    )
    renderDock()
    await openPanel()

    fireEvent.change(screen.getByRole('textbox'), { target: { value: '空回复' } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))

    const error = await screen.findByTestId('agent-run-error')
    expect(error).toHaveTextContent('没有返回任何内容')
    expect(screen.getByTestId('agent-run-state')).toHaveAttribute('data-state', 'failed')
  })
})

describe('stale 上下文的解除入口', () => {
  it('offers an explicit confirm action instead of a dead end', async () => {
    listGoals.mockResolvedValue({
      goals: [
        {
          id: 'goal_1',
          createdAt: '2026-11-14T00:00:00Z',
          intentStatus: 'current',
          name: '学会二分查找',
          shortName: null,
          goalKind: 'open_learning',
          deadline: null,
          weeklyBudgetMinutes: null,
          intentVersionNo: 1,
          lifecycleStatus: 'active',
          planRevisionNo: null,
          completionConfirmation: {
            status: 'unknown',
            intentVersionId: null,
            confirmedAt: null,
          },
        },
      ],
      total: 1,
    })
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: STAMP })
    getLearningContext.mockResolvedValue({
      goal: {
        id: 'goal_1',
        name: '学会二分查找',
        intentVersionNo: 1,
        goalKind: 'open_learning',
        shortName: null,
        deadline: null,
        lifecycleStatus: 'active',
        description: null,
        descriptionTruncated: false,
      },
      material: null,
      stamp: STAMP,
    })
    mockTranscript([])
    createRun.mockRejectedValue(new AgentApiError('stale', 'STALE_CONTEXT', 409, null))
    renderDock()
    await openPanel()
    fireEvent.click(screen.getByTestId('agent-context-toggle'))
    await screen.findByTestId('agent-context-goal')
    fireEvent.change(screen.getByTestId('agent-context-goal'), { target: { value: 'goal_1' } })
    await screen.findByTestId('agent-context-goal-preview')

    fireEvent.change(screen.getByRole('textbox'), { target: { value: '第一次' } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))
    await waitFor(() => expect(screen.getByTestId('agent-context-confirm')).toBeEnabled())
    expect(screen.getByRole('button', { name: '发送' })).toBeDisabled()

    createRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    fireEvent.click(screen.getByTestId('agent-context-confirm'))
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '发送' })).toBeEnabled(),
    )
  })

  it('in a thread, the stale copy points at the confirm control that exists, not at a preview the panel never renders', async () => {
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: STAMP })
    mockTranscript([])
    await agentSession.bindStudyThread({ studyThreadId: 'thread_1', conversationId: CONVERSATION })
    createRun.mockRejectedValue(new AgentApiError('stale', 'STALE_CONTEXT', 409, null))
    renderDock('/threads/thread_1')
    await openPanel()

    fireEvent.change(screen.getByRole('textbox'), { target: { value: '第一次' } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))

    const stale = await screen.findByTestId('agent-context-stale')
    expect(stale).toHaveTextContent('确认后才能继续发送')
    expect(stale).not.toHaveTextContent('发送预览')
    // 线程模式不渲染学习记录预览（下面那个 details 不在），所以两处提示都不能拿它当确认对象。
    expect(screen.queryByTestId('agent-learning-state-prepared')).not.toBeInTheDocument()
    const blocked = screen.getByTestId('agent-send-blocked')
    expect(blocked).toHaveTextContent('先在上方确认')
    expect(blocked).not.toHaveTextContent('发送预览')
    expect(screen.getByTestId('agent-context-confirm')).toBeEnabled()
  })
})

describe('保存为笔记', () => {
  it('previews, saves with the frozen goal, and reports the saved note', async () => {
    localStorage.setItem(AGENT_SESSION_STORAGE_KEY, JSON.stringify({ conversationId: CONVERSATION }))
    mockTranscript([question, reply])
    createNote.mockResolvedValue({
      status: 'applied',
      resourceIds: ['note-from-run-run_1'],
      revisions: { 'note-from-run-run_1': 1 },
      note: {
        id: 'note-from-run-run_1',
        title: '学习笔记',
        bodyMarkdown: 'x',
        revision: 1,
        createdAt: '2026-11-14T00:00:00Z',
        updatedAt: '2026-11-14T00:00:00Z',
        deletedAt: null,
        folderId: null,
        goalIds: [],
      },
    })
    setNoteGoals.mockResolvedValue({
      id: 'note-from-run-run_1',
      title: '学习笔记',
      bodyMarkdown: 'x',
      revision: 1,
      createdAt: '2026-11-14T00:00:00Z',
      updatedAt: '2026-11-14T00:00:00Z',
      deletedAt: null,
      folderId: null,
      goalIds: ['goal_1'],
    })
    renderDock()
    await openPanel()

    fireEvent.click(await screen.findByRole('button', { name: '保存为笔记…' }))

    const editor = await screen.findByTestId('agent-note-draft')
    expect(editor).toHaveAttribute('role', 'dialog')
    expect(editor).toHaveAttribute('aria-modal', 'true')
    expect((within(editor).getByLabelText('标题') as HTMLInputElement).value).toContain(
      '学会二分查找',
    )
    fireEvent.change(within(editor).getByLabelText('正文'), {
      target: { value: '我确认后的笔记正文' },
    })
    fireEvent.click(within(editor).getByRole('button', { name: '确认保存' }))

    await waitFor(() => expect(createNote).toHaveBeenCalledTimes(1))
    expect(createNote.mock.calls[0]![0]).toMatchObject({
      noteId: 'note-from-run-run_1',
      idempotencyKey: 'note-from-run-run_1',
      bodyMarkdown: '我确认后的笔记正文',
    })
    await waitFor(() => expect(setNoteGoals).toHaveBeenCalledWith('note-from-run-run_1', ['goal_1']))
    expect(await screen.findByTestId('agent-note-state')).toHaveTextContent('已保存到笔记')
    expect(screen.getByTestId('agent-note-saved-toast')).toBeVisible()
    expect(screen.getByTestId('agent-note-open')).toBeInTheDocument()
  })

  // D-04：旧实现里关联失败也写 `savedNoteId`，于是按钮文案说「重试关联目标」而
  // 按钮自己被禁用了。文案与可点性必须讲同一件事。
  it('keeps 重试关联目标 clickable when only the goal link failed', async () => {
    localStorage.setItem(AGENT_SESSION_STORAGE_KEY, JSON.stringify({ conversationId: CONVERSATION }))
    mockTranscript([question, reply])
    createNote.mockResolvedValue({
      status: 'applied',
      resourceIds: ['note-from-run-run_1'],
      revisions: { 'note-from-run-run_1': 1 },
      note: {
        id: 'note-from-run-run_1',
        title: '学习笔记',
        bodyMarkdown: 'x',
        revision: 1,
        createdAt: '2026-11-14T00:00:00Z',
        updatedAt: '2026-11-14T00:00:00Z',
        deletedAt: null,
        folderId: null,
        goalIds: [],
      },
    })
    setNoteGoals.mockRejectedValueOnce(new Error('网络中断'))
    renderDock()
    await openPanel()

    fireEvent.click(await screen.findByRole('button', { name: '保存为笔记…' }))
    const editor = await screen.findByTestId('agent-note-draft')
    fireEvent.click(within(editor).getByRole('button', { name: '确认保存' }))

    const retry = await within(editor).findByRole('button', { name: '重试关联目标' })
    expect(retry).toBeEnabled()
    expect(await screen.findByTestId('agent-note-state')).toHaveTextContent('关联目标待重试')

    getNote.mockResolvedValue({
      id: 'note-from-run-run_1',
      title: '学习笔记',
      bodyMarkdown: 'x',
      revision: 1,
      createdAt: '2026-11-14T00:00:00Z',
      updatedAt: '2026-11-14T00:00:00Z',
      deletedAt: null,
      folderId: null,
      goalIds: [],
    })
    setNoteGoals.mockResolvedValue({
      id: 'note-from-run-run_1',
      title: '学习笔记',
      bodyMarkdown: 'x',
      revision: 1,
      createdAt: '2026-11-14T00:00:00Z',
      updatedAt: '2026-11-14T00:00:00Z',
      deletedAt: null,
      folderId: null,
      goalIds: ['goal_1'],
    })
    fireEvent.click(retry)

    await waitFor(() => expect(setNoteGoals).toHaveBeenCalledTimes(2))
    // 重试只补关联：不重复创建笔记。
    expect(createNote).toHaveBeenCalledTimes(1)
    await waitFor(() =>
      expect(screen.getByTestId('agent-note-state')).toHaveTextContent('已保存到笔记'),
    )
    expect(screen.getByTestId('agent-note-open')).toBeInTheDocument()
  })
})

describe('历史预算', () => {
  it('tells the user how much of the conversation was not sent', async () => {
    getRun.mockResolvedValue(
      runView({ historyMessages: 6, historyOmitted: 4, historyHasOlder: true }),
    )
    createRun.mockResolvedValue(
      runView({ state: 'running', finishReason: null, historyMessages: 6, historyOmitted: 4, historyHasOlder: true }),
    )
    mockTranscript([])
    renderDock()
    await openPanel()

    fireEvent.change(screen.getByRole('textbox'), { target: { value: '接着问' } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))

    const notice = await screen.findByTestId('agent-history-budget')
    expect(notice).toHaveTextContent('最近 6 条')
    expect(notice).toHaveTextContent('4 条以上没有发送')
  })
})

// ---------------------------------------------------------------------------
// 学习状态快照：准备发送 / 实际发送 / 未提供（T74 B1）
// ---------------------------------------------------------------------------

// The backend test `test_prompt_state_field_paths_match_the_committed_panel_contract`
// proves this file equals the paths of the real `render_context_sections()` output.
// Vitest runs with the frontend directory as cwd (vitest.config.ts root).
const PROMPT_FIELD_PATHS: string[] = (
  JSON.parse(
    readFileSync(
      path.resolve(process.cwd(), '../backend/tests/fixtures/learning-state/prompt-field-paths.json'),
      'utf-8',
    ),
  ) as { promptFieldPaths: string[] }
).promptFieldPaths

/** Rebuild a state object that has every path of the prompt's real field set. */
function stateWithPaths(paths: string[]): Record<string, unknown> {
  const root: Record<string, unknown> = {}
  for (const fieldPath of paths) {
    const segments = fieldPath.split('.')
    let cursor: Record<string, unknown> = root
    segments.forEach((segment, index) => {
      const isArray = segment.endsWith('[]')
      const key = isArray ? segment.slice(0, -2) : segment
      const last = index === segments.length - 1
      if (!isArray) {
        if (last) cursor[key] = 'v'
        else cursor = (cursor[key] ??= {}) as Record<string, unknown>
        return
      }
      const list = (cursor[key] ??= []) as unknown[]
      if (last) return
      if (list.length === 0) list.push({})
      cursor = list[0] as Record<string, unknown>
    })
  }
  return root
}

const GOAL_VIEW = {
  id: 'goal_1',
  name: '学会二分查找',
  intentVersionNo: 1,
  goalKind: 'open_learning',
  shortName: null,
  deadline: null,
  lifecycleStatus: 'active',
  description: null,
  descriptionTruncated: false,
}

async function selectGoalAndPreview(learningState: Record<string, unknown>) {
  listGoals.mockResolvedValue({
    goals: [
      {
        id: 'goal_1',
        createdAt: '2026-11-14T00:00:00Z',
        intentStatus: 'current',
        name: '学会二分查找',
        shortName: null,
        goalKind: 'open_learning',
        deadline: null,
        weeklyBudgetMinutes: null,
        intentVersionNo: 1,
        lifecycleStatus: 'active',
        planRevisionNo: null,
        completionConfirmation: { status: 'unknown', intentVersionId: null, confirmedAt: null },
      },
    ],
    total: 1,
  })
  getLearningContext.mockResolvedValue({
    goal: GOAL_VIEW,
    material: null,
    learningState,
    stamp: STAMP,
  })
  renderDock('/notes')
  await openPanel()
  fireEvent.click(screen.getByTestId('agent-context-toggle'))
  const goalSelect = await screen.findByTestId('agent-context-goal')
  await waitFor(() => expect(within(goalSelect).getByText('学会二分查找')).toBeInTheDocument())
  fireEvent.change(goalSelect, { target: { value: 'goal_1' } })
  return screen.findByTestId('agent-learning-state-prepared')
}

function fieldPaths(container: HTMLElement): string[] {
  return Array.from(container.querySelectorAll<HTMLElement>('[data-field-path]'))
    .map((node) => node.dataset.fieldPath!)
    .sort()
}

describe('学习状态快照预览', () => {
  it('renders exactly the field set the prompt carries (bidirectional equality)', async () => {
    const panel = await selectGoalAndPreview(stateWithPaths(PROMPT_FIELD_PATHS))

    const shown = fieldPaths(panel)
    expect(PROMPT_FIELD_PATHS.length).toBeGreaterThan(50)
    // No prompt field is missing from the panel ...
    expect(PROMPT_FIELD_PATHS.filter((field) => !shown.includes(field))).toEqual([])
    // ... and the panel shows nothing the prompt does not carry.
    expect(shown.filter((field) => !PROMPT_FIELD_PATHS.includes(field))).toEqual([])
    expect(shown).toEqual([...PROMPT_FIELD_PATHS].sort())
  })

  it('labels not-provided and truncated facts instead of rendering them as 0 or empty', async () => {
    const panel = await selectGoalAndPreview({
      user_reported: { source: 'goal_intent_service.get_goal', completionCriteria: null },
      system_judged: { source: 'goal_progress_service.read_goal_progress' },
      observed: {
        review: {
          due: { state: 'not_provided', reason: 'owned_by_overview_local_calendar' },
          nextScheduledAt: { state: 'not_provided', reason: 'schedule_window_full' },
          lastSelfAssessment: null,
        },
        weaknesses: { state: 'not_provided', reason: 'requires_selected_learning_unit' },
        relatedNotes: { items: [], omitted: 3, truncation: '笔记已截断，还有 3 条未显示' },
        done: { items: [], omitted: 0, count: 0, countComplete: true },
        partial: { count: 200, countComplete: false },
      },
    })

    const row = (field: string) =>
      panel.querySelector<HTMLElement>(`[data-field-path="${field}"]`)!

    // not_provided / null → visible "未提供", flagged as not provided, never "0".
    for (const field of [
      'observed.review.due.state',
      'observed.review.nextScheduledAt.state',
      'observed.review.lastSelfAssessment',
      'observed.weaknesses.state',
      'user_reported.completionCriteria',
    ]) {
      expect(row(field)).toHaveTextContent('未提供')
      expect(row(field)).toHaveAttribute('data-field-provided', 'no')
      expect(row(field).textContent).not.toMatch(/(^|[^\d])0([^\d]|$)/)
    }
    expect(row('observed.review.due.reason')).toHaveTextContent('owned_by_overview_local_calendar')

    // Truncation says how many were cut; an empty list that was cut is not "empty".
    expect(row('observed.relatedNotes.omitted')).toHaveTextContent('已截断 3 条未显示')
    expect(row('observed.relatedNotes.items[]')).toHaveTextContent('未提供（已截断 3 条）')
    // A real, complete zero stays a zero and is not flagged as missing.
    expect(row('observed.done.omitted')).toHaveTextContent('未截断')
    expect(row('observed.done.count')).toHaveTextContent('0')
    expect(row('observed.done.items[]')).toHaveTextContent('（空）')
    expect(row('observed.done.count')).toHaveAttribute('data-field-provided', 'yes')
    // A full read window is a lower bound, not an exact number.
    expect(row('observed.partial.count')).toHaveTextContent('下界')
  })

  it('keeps ready-to-send and actually-sent apart, naming the run for the latter', async () => {
    const preparedState = {
      user_reported: { source: 'goal_intent_service.get_goal', completionCriteria: '准备发送的标准' },
      system_judged: {},
      observed: {},
    }
    const sentState = {
      user_reported: { source: 'goal_intent_service.get_goal', completionCriteria: '实际发送的标准' },
      system_judged: {},
      observed: {},
    }
    const prepared = await selectGoalAndPreview(preparedState)

    // Before any run exists there is only the "准备发送" block, collapsed by default inside <details>.
    expect(screen.queryByTestId('agent-learning-state-sent')).not.toBeInTheDocument()
    expect(prepared.tagName).toBe('DETAILS')
    expect(prepared).not.toHaveAttribute('open')
    expect(prepared.textContent).not.toMatch(/学习状态快照|尚未创建运行/)
    expect(within(prepared).getByTestId('agent-learning-state-prepared-title')).toHaveTextContent(
      '准备发送',
    )
    expect(prepared).toHaveTextContent('准备发送的标准')

    const sentRun = runView({
      state: 'running',
      finishReason: null,
      learningContext: {
        goal: GOAL_VIEW,
        material: null,
        learningState: sentState,
        stamp: STAMP,
      },
    })
    createRun.mockResolvedValue(sentRun)
    getRun.mockResolvedValue(sentRun)
    fireEvent.change(screen.getByRole('textbox'), { target: { value: '解释这一段' } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))
    await waitFor(() => expect(createRun).toHaveBeenCalledTimes(1))
    // The run echoes the stamp's snapshotAt back, so the server can bind it.
    expect(createRun.mock.calls[0]![0].context).toMatchObject({ snapshotAt: STAMP.snapshotAt })

    const sent = await screen.findByTestId('agent-learning-state-sent')
    expect(sent.tagName).toBe('DETAILS')
    expect(sent).not.toHaveAttribute('open')
    expect(sent.textContent).not.toMatch(/学习状态快照|来自运行/)
    expect(within(sent).getByTestId('agent-learning-state-sent-title')).toHaveTextContent(
      '本轮实际发送（记录编号 run_1）',
    )
    expect(sent).toHaveTextContent('实际发送的标准')
    expect(sent).not.toHaveTextContent('准备发送的标准')
  })
})
