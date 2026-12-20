import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useEffect } from 'react'
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AgentDock } from '@/components/layout/AgentDock'
import { openCoachWith } from '@/lib/study-thread/coach-quote'
import { AGENT_SESSION_STORAGE_KEY, agentSession } from '@/lib/agent/session-store'
import * as agent from '@/lib/clients/agent'
import * as desktopConfig from '@/lib/desktop-config-api'
import { openAgentAndFocus, resetChromeLayout } from '@/lib/chrome/layout-preferences'
import { resetShellRouteFamily } from '@/lib/chrome/shell-route'

/**
 * D-32：线程绑定跟随路由，**卸载也要解绑**。
 *
 * 设置页会把整个 `AgentDock` 卸载（`AppShell`）。如果卸载不清理，面板的线程绑定
 * 会留在一份没有 owner 的会话状态里，回到工作台就会把上一个线程当成发送上下文。
 * 同时反向要求：切线程时新线程的绑定不能被上一任的清理误清。
 */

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

const getAgentCapability = vi.mocked(agent.getAgentCapability)
const getLearningContext = vi.mocked(agent.getLearningContext)
const getConfigStatus = vi.mocked(desktopConfig.getConfigStatus)

const STAMP = {
  goalId: null,
  goalIntentVersionNo: null,
  documentId: null,
  learningUnitId: null,
  contentRevisionId: null,
  materialFingerprint: null,
  contextFingerprint: null,
}

let navigateForTest: ((to: string) => void) | null = null

function NavigateProbe() {
  const navigate = useNavigate()
  useEffect(() => {
    navigateForTest = navigate
  }, [navigate])
  return null
}

function navigateTo(to: string) {
  if (!navigateForTest) throw new Error('router probe not mounted')
  navigateForTest(to)
}

function renderDock(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/" element={<AgentDock />} />
        <Route path="/notes" element={<AgentDock />} />
        <Route path="/threads/:threadId" element={<AgentDock />} />
        <Route path="/settings" element={<h1>设置</h1>} />
      </Routes>
      <NavigateProbe />
    </MemoryRouter>,
  )
}

function boundThreadId(): string | null {
  return agentSession.getSnapshot().context.selection.studyThreadId ?? null
}

beforeEach(() => {
  localStorage.clear()
  resetChromeLayout()
  resetShellRouteFamily()
  agentSession.reset()
  vi.clearAllMocks()
  navigateForTest = null
  getAgentCapability.mockResolvedValue({
    runtime_ready: true,
    profile_ready: true,
    credential_configured: true,
    reason: null,
  })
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
  getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: STAMP })
})

describe('AgentDock 线程绑定（D-32）', () => {
  it('never presents a late global card as a pending thread card', async () => {
    localStorage.setItem(AGENT_SESSION_STORAGE_KEY, JSON.stringify({ conversationId: 'home-a' }))
    vi.mocked(agent.listMessages).mockImplementation(async (conversationId) => ({
      conversationId, messages: [], nextCursor: 0, hasMore: false,
    }))
    let finishHome!: () => void
    const delayed = new Promise<{ artifactId: string }[]>((resolve) => {
      finishHome = () => resolve([{ artifactId: 'home-card' }])
    })
    vi.mocked(agent.listConversationArtifacts).mockImplementation(async (id) =>
      id === 'home-a' ? delayed : [{ artifactId: 'thread-b-card' }],
    )
    try {
      renderDock('/')
      act(() => openAgentAndFocus())
      await waitFor(() => expect(agent.listConversationArtifacts).toHaveBeenCalledWith('home-a'))
      await act(async () => navigateTo('/threads/b'))
      await act(async () => finishHome())
      // The Home request was already in flight. Its data is not B's data.
      expect(agentSession.getSnapshot().artifactIds).toContain('home-card')
      expect(screen.queryByTestId('agent-open-artifact')).not.toBeInTheDocument()
      expect(screen.queryByTestId('agent-artifact-anchors')).not.toBeInTheDocument()
      expect(agent.listConversationArtifacts).not.toHaveBeenCalledWith('home-a', expect.anything())
      await act(() => agentSession.bindStudyThread({ studyThreadId: 'b', conversationId: 'conv-b' }))
      expect(await screen.findByTestId('agent-artifact-anchor-1')).toHaveAttribute('data-artifact-id', 'thread-b-card')
      await act(async () => navigateTo('/'))
      expect(screen.queryByTestId('agent-artifact-anchors')).not.toBeInTheDocument()
      expect(await screen.findByTestId('agent-open-artifact')).toBeInTheDocument()
      expect(boundThreadId()).toBeNull()
      expect(agent.createRun).not.toHaveBeenCalled()
    } finally {
      vi.mocked(agent.listConversationArtifacts).mockResolvedValue([])
    }
  })

  it('unbinds the thread when the dock is unmounted', async () => {
    await agentSession.bindStudyThread({ studyThreadId: 'th_1', conversationId: null })

    const { unmount } = renderDock('/threads/th_1')
    // 挂载时仍在同一线程上，绑定不动（StrictMode 的重复执行也不能清）。
    expect(boundThreadId()).toBe('th_1')

    unmount()

    // 卸载即解绑：设置页之后不再留一份没有 owner 的线程绑定。
    expect(boundThreadId()).toBeNull()
  })

  it('does not clear the binding of the thread the route moved on to', async () => {
    await agentSession.bindStudyThread({ studyThreadId: 'th_1', conversationId: null })
    renderDock('/threads/th_1')

    // 新线程页先挂上自己的绑定，然后路由切换让上一任的清理执行。
    await act(async () => {
      await agentSession.bindStudyThread({ studyThreadId: 'th_2', conversationId: null })
    })
    await act(async () => {
      navigateTo('/threads/th_2')
    })

    expect(boundThreadId()).toBe('th_2')
  })
})

it('可查看并移除本条消息的作答引用，不发送、不丢草稿', async () => {
  const thread = {
    id: 'th-chip', revision: 1, updatedAt: null, conversationId: null,
    title: '题卡引用', problemStatement: null, checkpointSummary: null, nextAction: null,
    sourceState: 'absent', source: null, noteId: null, noteState: 'missing', note: null,
    checkpoints: [], omittedCheckpoints: 0, checkpointLimit: 4,
  }
  getLearningContext.mockImplementation(async (selection) => ({
    goal: null, material: null, thread: { ...thread, referencedSubmission: selection.submissionObservationId
      ? { artifactId: 'card', observationId: 'obs', componentId: 'q', observedRevision: 1, text: '实际保存的选项 #1' }
      : null }, stamp: { snapshotAt: '2026-12-08T00:00:00Z', submissionFingerprint: selection.submissionObservationId ? 'fp' : null },
  }))
  await agentSession.bindStudyThread({ studyThreadId: thread.id, conversationId: null })
  agentSession.setDraft('我只想问这一步')
  renderDock('/threads/th-chip')
  act(() => openAgentAndFocus())
  const composer = await screen.findByRole('textbox', { name: '给教练的消息' })
  await act(() => agentSession.quoteSubmission({ threadId: thread.id, submissionArtifactId: 'card', submissionObservationId: 'obs' }))
  fireEvent.click(screen.getByText('本条消息引用的作答'))
  expect(screen.getByText('实际保存的选项 #1')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: '移除作答引用' }))
  await waitFor(() => expect(screen.queryByText('本条消息引用的作答')).not.toBeInTheDocument())
  expect(composer).toHaveValue('我只想问这一步')
  expect(agent.createRun).not.toHaveBeenCalled()
})


it('只在原学习线程展示及发送引文，预填与切换不会发送', async () => {
  const quote = 'DDIA：超时不代表事务未提交'
  const sqlDraft = 'SQL：为什么这里用 HAVING？'
  const bind = (id: string) => agentSession.bindStudyThread({ studyThreadId: id, conversationId: null })
  await bind('ddia')
  renderDock('/threads/ddia')
  await act(async () => { openCoachWith({ quote, sourceTitle: '事务' }) })
  const input = await screen.findByRole('textbox', { name: '给教练的消息' })
  const quotedDraft = (input as HTMLTextAreaElement).value
  expect(quotedDraft).toContain(quote)
  // 路由先到达，新线程的 bundle 仍未到；不能在旧／空上下文输入、发送。
  await act(async () => { navigateTo('/threads/sql') })
  expect(input).toHaveValue('')
  expect(input).toBeDisabled()
  expect(screen.getByRole('button', { name: '发送' })).toBeDisabled()
  await act(() => bind('sql'))
  expect(input).toBeEnabled()
  expect(input).toHaveValue('')
  fireEvent.change(input, { target: { value: sqlDraft } })
  await act(async () => { await bind('ddia'); navigateTo('/threads/ddia') })
  expect(input).toHaveValue(quotedDraft)
  expect(agent.createRun).not.toHaveBeenCalled()
  expect(JSON.stringify(localStorage)).not.toContain(quote)
  vi.mocked(agent.createRun).mockRejectedValue(new Error('测试：请求不出网'))
  fireEvent.click(screen.getByRole('button', { name: '发送' }))
  await waitFor(() => expect(agent.createRun).toHaveBeenCalledTimes(1))
  expect(vi.mocked(agent.createRun).mock.calls[0][0]).toMatchObject({
    input: quotedDraft, context: { studyThreadId: 'ddia' },
  })
  await act(async () => { await bind('sql'); navigateTo('/threads/sql') })
  expect(input).toHaveValue(sqlDraft)
  fireEvent.click(screen.getByRole('button', { name: '发送' }))
  await waitFor(() => expect(agent.createRun).toHaveBeenCalledTimes(2))
  expect(vi.mocked(agent.createRun).mock.calls[1][0]).toMatchObject({
    input: sqlDraft, context: { studyThreadId: 'sql' },
  })
})


it('等待路由线程绑定时也不提供可能写进普通工作台的预设问题', async () => {
  renderDock('/threads/ddia')
  act(() => openAgentAndFocus())
  const input = await screen.findByRole('textbox', { name: '给教练的消息' })
  expect(input).toBeDisabled()
  expect(screen.queryByTestId('agent-suggested-prompts')).not.toBeInTheDocument()
  await act(() => agentSession.bindStudyThread({ studyThreadId: 'ddia', conversationId: null }))
  expect(await screen.findByTestId('agent-suggested-prompts')).toBeInTheDocument()
  await act(async () => { navigateTo('/threads/sql') })
  expect(input).toBeDisabled()
  expect(screen.queryByTestId('agent-suggested-prompts')).not.toBeInTheDocument()
  expect(agentSession.getDraft()).toBe('')
  expect(agent.createRun).not.toHaveBeenCalled()
})

it('today opens in global scope without a left thread history, and returning to the thread restores it', async () => {
  const THREAD_CONVERSATION = 'conv_52'
  const GLOBAL_STAMP = { snapshotAt: '2026-12-15T00:00:00Z', contextFingerprint: 'global-ctx' }
  const threadPreview = {
    goal: null, material: null,
    thread: {
      id: 'th_52', revision: 2, updatedAt: null, conversationId: THREAD_CONVERSATION,
      title: '5.2 TCP 连接管理', problemStatement: null, checkpointSummary: null, nextAction: null,
      sourceState: 'absent', source: null, noteId: null, noteState: 'missing', note: null,
      checkpoints: [], omittedCheckpoints: 0, checkpointLimit: 4,
    },
    stamp: { snapshotAt: '2026-12-15T00:00:00Z', threadRevision: 2 },
  }
  const threadMessage = {
    id: 'msg_52', conversationId: THREAD_CONVERSATION, seq: 1, role: 'assistant',
    content: '5.2 线程的旧回答', refs: [{ kind: 'agent_run', runId: 'run_52', state: 'completed' }],
    createdAt: '2026-12-15T00:00:00Z',
  }
  getLearningContext.mockImplementation(async (selection) => selection.scope === 'global'
    ? { goal: null, material: null, thread: null, learningState: { observed: { scope: { kind: 'global' } } }, stamp: GLOBAL_STAMP }
    : threadPreview as never)
  vi.mocked(agent.listMessages).mockImplementation(async (conversationId) => ({
    conversationId,
    messages: conversationId === THREAD_CONVERSATION ? [threadMessage] : [],
    nextCursor: 1, hasMore: false,
  }))
  vi.mocked(agent.listConversationArtifacts).mockImplementation(async (conversationId) =>
    conversationId === THREAD_CONVERSATION ? [{ artifactId: 'thread-card' }] : [])
  await agentSession.bindStudyThread({ studyThreadId: 'th_52', conversationId: THREAD_CONVERSATION })

  renderDock('/threads/th_52')
  act(() => openAgentAndFocus())
  expect(await screen.findByTestId('agent-artifact-anchor-1')).toHaveAttribute('data-artifact-id', 'thread-card')

  await act(async () => navigateTo('/'))
  await waitFor(() => expect(boundThreadId()).toBeNull())
  expect(agentSession.getSnapshot().conversationId).toBeNull()
  expect(agentSession.getSnapshot().messages).toEqual([])
  expect(agentSession.getSnapshot().artifactIds).toEqual([])
  expect(screen.queryByText('5.2 线程的旧回答')).not.toBeInTheDocument()
  await waitFor(() => expect(
    screen.getByTestId('agent-context-badge'),
  ).toHaveTextContent('全局学习导航'))
  expect(screen.getByTestId('agent-global-scope')).toBeInTheDocument()
  await waitFor(() => expect(getLearningContext).toHaveBeenCalledWith(
    expect.objectContaining({ scope: 'global' }), expect.anything(),
  ))

  vi.mocked(agent.createRun).mockResolvedValue({
    runId: 'run_global', conversationId: 'conv_global', state: 'completed', runtimeKind: 'dsh',
    finishReason: 'completed', errorCode: null, errorMessage: null, httpStatus: null,
    providerCode: null, lastSeq: 0, createdAt: '2026-12-15T00:00:00Z',
    updatedAt: '2026-12-15T00:00:01Z',
  } as never)
  const input = await screen.findByRole('textbox', { name: '给教练的消息' })
  await waitFor(() => expect(input).toBeEnabled())
  fireEvent.change(input, { target: { value: '下一步学什么' } })
  await waitFor(() => expect(screen.getByRole('button', { name: '发送' })).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: '发送' }))
  await waitFor(() => expect(agent.createRun).toHaveBeenCalledTimes(1))
  const payload = vi.mocked(agent.createRun).mock.calls[0]![0]
  expect(payload.conversationId).toBeUndefined()
  expect(payload.context).toMatchObject({ scope: 'global', ...GLOBAL_STAMP })
  expect(payload.context).not.toHaveProperty('studyThreadId')

  // 显式回到原线程：恢复该线程原有对话、作品与预览（不是重新绑定到全局）。
  await act(async () => navigateTo('/threads/th_52'))
  await act(() => agentSession.bindStudyThread({ studyThreadId: 'th_52', conversationId: THREAD_CONVERSATION }))
  expect(agentSession.getSnapshot().conversationId).toBe(THREAD_CONVERSATION)
  expect(agentSession.getSnapshot().messages.map((item) => item.content)).toContain('5.2 线程的旧回答')
  expect(agentSession.getSnapshot().artifactIds).toContain('thread-card')
  expect(await screen.findByTestId('agent-artifact-anchor-1')).toHaveAttribute('data-artifact-id', 'thread-card')
  expect(agent.createRun).toHaveBeenCalledTimes(1)
})

it('settings unmount releases a thread binding and its history before Today re-enters global scope', async () => {
  const THREAD_CONVERSATION = 'conv_52_settings'
  getLearningContext.mockImplementation(async (selection) => selection.scope === 'global'
    ? { goal: null, material: null, thread: null, learningState: { observed: { scope: { kind: 'global' } } }, stamp: { snapshotAt: '2026-12-15T00:00:00Z', contextFingerprint: 'global-ctx' } }
    : {
        goal: null, material: null,
        thread: {
          id: 'th_52', revision: 1, updatedAt: null, conversationId: THREAD_CONVERSATION,
          title: '5.2 TCP', problemStatement: null, checkpointSummary: null, nextAction: null,
          sourceState: 'absent', source: null, noteId: null, noteState: 'missing', note: null,
          checkpoints: [], omittedCheckpoints: 0, checkpointLimit: 4,
        },
        stamp: { snapshotAt: '2026-12-15T00:00:00Z', threadRevision: 1 },
      } as never)
  vi.mocked(agent.listMessages).mockImplementation(async (conversationId) => ({
    conversationId,
    messages: conversationId === THREAD_CONVERSATION
      ? [{ id: 'm52', conversationId, seq: 1, role: 'assistant', content: '线程旧历史', refs: [], createdAt: null }]
      : [],
    nextCursor: 1, hasMore: false,
  }))
  await agentSession.bindStudyThread({ studyThreadId: 'th_52', conversationId: THREAD_CONVERSATION })
  renderDock('/threads/th_52')
  act(() => openAgentAndFocus())
  expect(await screen.findByText('线程旧历史')).toBeInTheDocument()

  await act(async () => navigateTo('/settings'))
  await waitFor(() => expect(screen.queryByTestId('agent-panel-header')).not.toBeInTheDocument())
  expect(boundThreadId()).toBeNull()
  expect(agentSession.getSnapshot().conversationId).toBeNull()
  expect(agentSession.getSnapshot().messages).toEqual([])
  expect(localStorage.getItem(AGENT_SESSION_STORAGE_KEY)).toBeNull()

  await act(async () => navigateTo('/'))
  await waitFor(() => expect(screen.getByTestId('agent-context-badge')).toHaveTextContent('全局学习导航'))
  expect(screen.queryByText('线程旧历史')).not.toBeInTheDocument()
  expect(agentSession.getSnapshot().context.selection.studyThreadId ?? null).toBeNull()
  expect(agent.createRun).not.toHaveBeenCalled()
})

it('navigating from a thread to notes clears thread context and labels preserved global history (#1056)', async () => {
  const HOME_CONV = 'conv_global_notes'
  const THREAD_CONV = 'conv_thread_notes'
  localStorage.setItem(AGENT_SESSION_STORAGE_KEY, JSON.stringify({ conversationId: HOME_CONV }))
  getLearningContext.mockImplementation(async (selection) => selection.scope === 'global'
    ? { goal: null, material: null, thread: null, learningState: { observed: { scope: { kind: 'global' } } }, stamp: { snapshotAt: '2026-12-20T00:00:00Z', contextFingerprint: 'global-notes' } }
    : {
        goal: null, material: null,
        thread: {
          id: 'th_a', revision: 1, updatedAt: null, conversationId: THREAD_CONV,
          title: '线程 A：二分查找', problemStatement: null, checkpointSummary: null, nextAction: null,
          sourceState: 'absent', source: null, noteId: null, noteState: 'missing', note: null,
          checkpoints: [], omittedCheckpoints: 0, checkpointLimit: 4,
        },
        stamp: { snapshotAt: '2026-12-20T00:00:00Z', threadRevision: 1 },
      } as never)
  vi.mocked(agent.listMessages).mockImplementation(async (conversationId) => ({
    conversationId,
    messages: conversationId === HOME_CONV
      ? [{ id: 'm_global', conversationId, seq: 1, role: 'assistant', content: '全局历史回答', refs: [], createdAt: null }]
      : conversationId === THREAD_CONV
        ? [{ id: 'm_a', conversationId, seq: 1, role: 'assistant', content: '线程 A 的回答', refs: [], createdAt: null }]
        : [],
    nextCursor: 1, hasMore: false,
  }))
  vi.mocked(agent.listConversationArtifacts).mockImplementation(async (conversationId) =>
    conversationId === THREAD_CONV ? [{ artifactId: 'card-a' }] : [])

  renderDock('/')
  act(() => openAgentAndFocus())
  expect(await screen.findByText('全局历史回答')).toBeInTheDocument()
  expect(await screen.findByTestId('agent-global-history-note')).toHaveTextContent('全局历史对话')

  await act(async () => navigateTo('/threads/th_a'))
  expect(await screen.findByTestId('agent-thread-switching')).toBeInTheDocument()
  expect(screen.queryByText('全局历史回答')).not.toBeInTheDocument()
  expect(screen.getByTestId('agent-context-switching')).toBeInTheDocument()

  await act(() => agentSession.bindStudyThread({ studyThreadId: 'th_a', conversationId: THREAD_CONV }))
  expect(await screen.findByText('线程 A 的回答')).toBeInTheDocument()
  expect(screen.getByTestId('agent-context-badge')).toHaveTextContent('线程 A：二分查找')
  expect(screen.queryByText('全局历史回答')).not.toBeInTheDocument()

  await act(async () => navigateTo('/notes'))
  await waitFor(() => expect(boundThreadId()).toBeNull())
  await waitFor(() => expect(screen.getByTestId('agent-context-badge')).toHaveTextContent('全局学习导航'))
  expect(screen.queryByText('线程 A 的回答')).not.toBeInTheDocument()
  expect(screen.queryByTestId('agent-artifact-anchors')).not.toBeInTheDocument()
  expect(await screen.findByText('全局历史回答')).toBeInTheDocument()
  expect(screen.getByTestId('agent-global-history-note')).toBeInTheDocument()
})

it('switching directly from thread A to thread B hides stale context until thread B binds (#1056)', async () => {
  const CONV_HOME = 'conv_home_ab'
  const CONV_A = 'conv_a_ab'
  const CONV_B = 'conv_b_ab'
  localStorage.setItem(AGENT_SESSION_STORAGE_KEY, JSON.stringify({ conversationId: CONV_HOME }))
  getLearningContext.mockImplementation(async (selection) => {
    if (selection.scope === 'global') {
      return { goal: null, material: null, thread: null, stamp: { snapshotAt: '2026-12-20T00:00:00Z', contextFingerprint: 'g' } } as never
    }
    const id = selection.studyThreadId
    return {
      goal: null, material: null,
      thread: {
        id, revision: 1, updatedAt: null, conversationId: id === 'a' ? CONV_A : CONV_B,
        title: id === 'a' ? '线程 A 标题' : '线程 B 标题',
        problemStatement: null, checkpointSummary: null, nextAction: null,
        sourceState: 'absent', source: null, noteId: null, noteState: 'missing', note: null,
        checkpoints: [], omittedCheckpoints: 0, checkpointLimit: 4,
      },
      stamp: { snapshotAt: '2026-12-20T00:00:00Z', threadRevision: 1 },
    } as never
  })
  vi.mocked(agent.listMessages).mockImplementation(async (conversationId) => ({
    conversationId,
    messages: [{
      id: `m_${conversationId}`,
      conversationId,
      seq: 1,
      role: 'assistant',
      content: conversationId === CONV_HOME ? '全局旧话' : conversationId === CONV_A ? 'A 专属回复' : 'B 专属回复',
      refs: [],
      createdAt: null,
    }],
    nextCursor: 1, hasMore: false,
  }))
  vi.mocked(agent.listConversationArtifacts).mockImplementation(async (conversationId) =>
    conversationId === CONV_A ? [{ artifactId: 'card-a' }] : conversationId === CONV_B ? [{ artifactId: 'card-b' }] : [])

  renderDock('/')
  act(() => openAgentAndFocus())
  expect(await screen.findByText('全局旧话')).toBeInTheDocument()

  await act(async () => navigateTo('/threads/a'))
  await act(() => agentSession.bindStudyThread({ studyThreadId: 'a', conversationId: CONV_A }))
  expect(await screen.findByText('A 专属回复')).toBeInTheDocument()
  expect(screen.getByTestId('agent-context-badge')).toHaveTextContent('线程 A 标题')
  expect(await screen.findByTestId('agent-artifact-anchor-1')).toHaveAttribute('data-artifact-id', 'card-a')

  await act(async () => navigateTo('/threads/b'))
  expect(await screen.findByTestId('agent-thread-switching')).toBeInTheDocument()
  expect(screen.queryByText('全局旧话')).not.toBeInTheDocument()
  expect(screen.queryByText('A 专属回复')).not.toBeInTheDocument()
  expect(screen.queryByTestId('agent-artifact-anchors')).not.toBeInTheDocument()
  expect(screen.getByTestId('agent-context-switching')).toBeInTheDocument()

  await act(() => agentSession.bindStudyThread({ studyThreadId: 'b', conversationId: CONV_B }))
  expect(await screen.findByText('B 专属回复')).toBeInTheDocument()
  expect(screen.getByTestId('agent-context-badge')).toHaveTextContent('线程 B 标题')
  expect(await screen.findByTestId('agent-artifact-anchor-1')).toHaveAttribute('data-artifact-id', 'card-b')
  expect(screen.queryByText('A 专属回复')).not.toBeInTheDocument()
  expect(screen.queryByText('全局旧话')).not.toBeInTheDocument()
})
