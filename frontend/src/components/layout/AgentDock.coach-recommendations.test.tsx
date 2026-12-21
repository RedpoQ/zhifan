import { useEffect } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AgentDock } from '@/components/layout/AgentDock'
import { agentSession } from '@/lib/agent/session-store'
import { resetChromeLayout, setAgentOpen } from '@/lib/chrome/layout-preferences'
import * as agent from '@/lib/clients/agent'
import * as studyThreads from '@/lib/clients/study-threads'
import { StudyThreadApiError } from '@/lib/clients/study-threads'
import * as desktopConfig from '@/lib/desktop-config-api'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'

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

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    acceptCoachRecommendation: vi.fn(),
    startCoachExplain: vi.fn(),
  }
})

vi.mock('@/lib/desktop-config-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/desktop-config-api')>()
  return { ...actual, getConfigStatus: vi.fn() }
})

const getAgentCapability = vi.mocked(agent.getAgentCapability)
const createRun = vi.mocked(agent.createRun)
const getRun = vi.mocked(agent.getRun)
const getRunEvents = vi.mocked(agent.getRunEvents)
const listMessages = vi.mocked(agent.listMessages)
const getLearningContext = vi.mocked(agent.getLearningContext)
const acceptCoachRecommendation = vi.mocked(studyThreads.acceptCoachRecommendation)
const startCoachExplain = vi.mocked(studyThreads.startCoachExplain)
const getConfigStatus = vi.mocked(desktopConfig.getConfigStatus)

let navigateForTest: ((to: string) => void) | null = null

function DockRouteHarness() {
  const navigate = useNavigate()
  useEffect(() => {
    navigateForTest = navigate
  }, [navigate])
  return <AgentDock />
}

function renderDockAt(initialEntry: string) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/threads/:threadId" element={<DockRouteHarness />} />
        <Route path="*" element={<DockRouteHarness />} />
      </Routes>
    </MemoryRouter>,
  )
}

function runView(runId: string, state: agent.RunState): Awaited<ReturnType<typeof agent.getRun>> {
  const terminal = agent.TERMINAL_RUN_STATES.has(state)
  return {
    runId,
    conversationId: 'conv_1',
    state,
    runtimeKind: 'dsh',
    finishReason: terminal ? state : null,
    errorCode: null,
    errorMessage: null,
    httpStatus: null,
    providerCode: null,
    lastSeq: terminal ? 1 : 0,
    createdAt: '2026-12-03T00:00:00Z',
    updatedAt: terminal ? '2026-12-03T00:00:01Z' : '2026-12-03T00:00:00Z',
  }
}

function recommendationMessage(
  overrides: Partial<agent.CoachRecommendation> = {},
): agent.MessageView {
  return {
    id: 'msg_assistant_1',
    conversationId: 'conv_1',
    seq: 2,
    role: 'assistant',
    content: '你在边界收敛条件上漏掉了等号情形。',
    refs: [{ kind: 'agent_run', runId: 'run_review_1', state: 'completed' }],
    createdAt: '2026-12-03T00:00:00Z',
    recommendations: [
      {
        recommendationId: 'rec_1',
        threadId: 'thread_1',
        threadRevision: 4,
        kind: 'practice_question',
        title: '做一道边界收敛练习题',
        reason: '巩固闭区间 [l, r] 的终止条件。',
        status: 'available',
        ...overrides,
      },
    ],
  }
}

beforeEach(() => {
  navigateForTest = null
  resetChromeLayout()
  setAgentOpen(true)
  agentSession.reset()
  threadWorkbenchBridge.resetForTests()
  getAgentCapability.mockReset()
  createRun.mockReset()
  getRun.mockReset()
  getRunEvents.mockReset()
  listMessages.mockReset()
  getLearningContext.mockReset()
  acceptCoachRecommendation.mockReset()
  startCoachExplain.mockReset()
  getConfigStatus.mockReset()

  getConfigStatus.mockResolvedValue({
    configured: true,
    provider: 'openai',
    has_api_key: true,
    base_url: 'https://api.example.com',
    model: 'gpt-4.1-mini',
    llm_enabled: true,
    state: 'connected',
    last_test_message: null,
  })
  getAgentCapability.mockResolvedValue({
    runtime_ready: true,
    runtime_state: 'ready',
    profile_ready: true,
    credential_configured: true,
    reason: null,
  })
  getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: {} })
})

describe('AgentDock coach recommendations (#351)', () => {
  it('主线：回读带 recommendations 的完成消息并点击接受，切换来源线程中央到正式练习且双击幂等', async () => {
    const refreshBundleMock = vi.fn().mockResolvedValue(undefined)
    listMessages.mockResolvedValue({
      conversationId: 'conv_1',
      messages: [recommendationMessage()],
      nextCursor: 2,
      hasMore: false,
    })

    await agentSession.bindStudyThread({ studyThreadId: 'thread_1', conversationId: 'conv_1' })
    threadWorkbenchBridge.setActiveThread({
      threadId: 'thread_1',
      threadRevision: 4,
      title: '二分边界',
      onRefreshBundle: refreshBundleMock,
    })
    threadWorkbenchBridge.switchTab('thread_1', 'explainer')

    renderDockAt('/threads/thread_1')

    const acceptBtn = await screen.findByTestId('coach-recommendation-accept-rec_1')
    expect(acceptBtn).toHaveTextContent('做一道针对练习')

    let resolveAccept!: (value: studyThreads.AcceptCoachRecommendationResult) => void
    acceptCoachRecommendation.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveAccept = resolve
        }),
    )

    // 双击只发出一次在途请求
    fireEvent.click(acceptBtn)
    fireEvent.click(acceptBtn)
    expect(acceptCoachRecommendation).toHaveBeenCalledTimes(1)

    await act(async () => {
      resolveAccept({
        status: 'applied',
        threadId: 'thread_1',
        threadRevision: 5,
        target: { kind: 'challenge', challengeId: 'ch_2', promptId: 'prompt_2' },
      })
    })

    await waitFor(() => {
      expect(threadWorkbenchBridge.getTabForThread('thread_1')).toBe('challenge')
    })
    expect(refreshBundleMock).toHaveBeenCalledTimes(1)
    expect(threadWorkbenchBridge.getSnapshot().acceptedChallengeFocus?.challengeId).toBe('ch_2')

    // 已采纳后再次点击可幂等打开同一道题（already_applied）
    acceptCoachRecommendation.mockResolvedValueOnce({
      status: 'already_applied',
      threadId: 'thread_1',
      threadRevision: 5,
      target: { kind: 'challenge', challengeId: 'ch_2', promptId: 'prompt_2' },
    })
    fireEvent.click(screen.getByTestId('coach-recommendation-accept-rec_1'))
    await waitFor(() => {
      expect(screen.getByTestId('coach-recommendation-feedback-rec_1')).toHaveTextContent(
        '已回到这条建议对应的正式练习',
      )
    })
  })

  it('反例：用户切到别的线程时，不抢夺当前线程中央焦点', async () => {
    listMessages.mockResolvedValue({
      conversationId: 'conv_1',
      messages: [recommendationMessage()],
      nextCursor: 2,
      hasMore: false,
    })

    await agentSession.bindStudyThread({ studyThreadId: 'thread_1', conversationId: 'conv_1' })
    threadWorkbenchBridge.setActiveThread({
      threadId: 'thread_1',
      threadRevision: 4,
      title: '线程一',
    })
    threadWorkbenchBridge.switchTab('thread_1', 'explainer')

    renderDockAt('/threads/thread_1')

    let resolveAccept!: (value: studyThreads.AcceptCoachRecommendationResult) => void
    acceptCoachRecommendation.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveAccept = resolve
        }),
    )

    fireEvent.click(await screen.findByTestId('coach-recommendation-accept-rec_1'))

    // 请求返回前切到 thread_2
    await act(async () => {
      navigateForTest?.('/threads/thread_2')
      threadWorkbenchBridge.setActiveThread({
        threadId: 'thread_2',
        threadRevision: 1,
        title: '线程二',
      })
      threadWorkbenchBridge.switchTab('thread_2', 'source')
      await agentSession.bindStudyThread({ studyThreadId: 'thread_2', conversationId: 'conv_2' })
    })

    await act(async () => {
      resolveAccept({
        status: 'applied',
        threadId: 'thread_1',
        threadRevision: 5,
        target: { kind: 'challenge', challengeId: 'ch_9', promptId: 'prompt_9' },
      })
    })

    expect(threadWorkbenchBridge.getTabForThread('thread_1')).toBe('explainer')
    expect(threadWorkbenchBridge.getTabForThread('thread_2')).toBe('source')
    expect(threadWorkbenchBridge.getSnapshot().acceptedChallengeFocus).toBeNull()
  })

  it('explain_step：教练忙时保留按钮可重试，既不接受也不发起', async () => {
    listMessages.mockResolvedValue({
      conversationId: 'conv_1',
      messages: [
        recommendationMessage({
          recommendationId: 'rec_explain',
          kind: 'explain_step',
          title: '继续解释这一步理由',
          reason: '原题边界尚不明确，先走一步分解。',
        }),
      ],
      nextCursor: 2,
      hasMore: false,
    })

    await agentSession.bindStudyThread({ studyThreadId: 'thread_1', conversationId: 'conv_1' })
    threadWorkbenchBridge.setActiveThread({
      threadId: 'thread_1',
      threadRevision: 4,
      title: '线程一',
    })
    threadWorkbenchBridge.switchTab('thread_1', 'explainer')

    renderDockAt('/threads/thread_1')

    // 若当前已有活动 run（教练正在忙），点击「继续这一步解释」应报错并保留可重试
    createRun.mockResolvedValueOnce({
      runId: 'run_other',
      conversationId: 'conv_1',
      state: 'running',
      runtimeKind: 'dsh',
      finishReason: null,
      errorCode: null,
      errorMessage: null,
      httpStatus: null,
      providerCode: null,
      lastSeq: 0,
      createdAt: '2026-12-03T00:00:00Z',
      updatedAt: '2026-12-03T00:00:00Z',
    })
    getRun.mockResolvedValue({
      runId: 'run_other',
      conversationId: 'conv_1',
      state: 'running',
      runtimeKind: 'dsh',
      finishReason: null,
      errorCode: null,
      errorMessage: null,
      httpStatus: null,
      providerCode: null,
      lastSeq: 0,
      createdAt: '2026-12-03T00:00:00Z',
      updatedAt: '2026-12-03T00:00:00Z',
    })
    getRunEvents.mockResolvedValue({ runId: 'run_other', events: [], nextCursor: 0, hasMore: false })
    await act(async () => {
      await agentSession.send('先聊一句')
    })

    fireEvent.click(await screen.findByTestId('coach-recommendation-accept-rec_explain'))
    const busyFeedback = await screen.findByTestId('coach-recommendation-feedback-rec_explain')
    expect(busyFeedback).toHaveAttribute('data-feedback-reason', 'conversation_busy')
    expect(screen.getByTestId('coach-recommendation-accept-rec_explain')).toBeEnabled()
    expect(acceptCoachRecommendation).not.toHaveBeenCalled()

    expect(startCoachExplain).not.toHaveBeenCalled()

    // 收尾：让跟踪中的 run 进入终态，不留下未结束的轮询
    getRun.mockResolvedValue(runView('run_other', 'completed'))
    await waitFor(() => expect(agentSession.getSnapshot().run?.state).toBe('completed'))
  })

  it('explain_step：先接受回执再发起这一步解释，不经 createRun，中央留在 explainer', async () => {
    listMessages.mockResolvedValue({
      conversationId: 'conv_1',
      messages: [
        recommendationMessage({
          recommendationId: 'rec_explain',
          kind: 'explain_step',
          title: '继续解释这一步理由',
          reason: '原题边界尚不明确，先走一步分解。',
        }),
      ],
      nextCursor: 2,
      hasMore: false,
    })

    await agentSession.bindStudyThread({ studyThreadId: 'thread_1', conversationId: 'conv_1' })
    threadWorkbenchBridge.setActiveThread({
      threadId: 'thread_1',
      threadRevision: 4,
      title: '线程一',
    })
    threadWorkbenchBridge.switchTab('thread_1', 'explainer')

    renderDockAt('/threads/thread_1')

    const callOrder: string[] = []
    acceptCoachRecommendation.mockImplementation(async () => {
      callOrder.push('accept')
      return {
        status: 'applied',
        threadId: 'thread_1',
        threadRevision: 5,
        target: { kind: 'explain_step', prompt: '请解释上一步中为什么右边界要减 1。' },
      }
    })
    startCoachExplain.mockImplementation(async () => {
      callOrder.push('explain')
      return {
        status: 'applied',
        threadId: 'thread_1',
        recommendationId: 'rec_explain',
        conversationId: 'conv_1',
        runId: 'run_explain_1',
      }
    })
    getRun.mockResolvedValue(runView('run_explain_1', 'completed'))
    getRunEvents.mockResolvedValue({ runId: 'run_explain_1', events: [], nextCursor: 0, hasMore: false })

    fireEvent.click(await screen.findByTestId('coach-recommendation-accept-rec_explain'))

    await waitFor(() => {
      expect(startCoachExplain).toHaveBeenCalledWith('thread_1', 'rec_explain', {
        signal: expect.any(AbortSignal),
        context: {
          centralWorkbench: { threadId: 'thread_1', tab: 'source', artifact: null },
        },
      })
    })
    expect(callOrder).toEqual(['accept', 'explain'])
    expect(createRun).not.toHaveBeenCalled()
    expect(threadWorkbenchBridge.getTabForThread('thread_1')).toBe('explainer')
  })

  it('explain_step：发起失败可重试，状态只来自回读', async () => {
    listMessages.mockResolvedValue({
      conversationId: 'conv_1',
      messages: [
        recommendationMessage({
          recommendationId: 'rec_explain',
          kind: 'explain_step',
          title: '继续解释这一步理由',
          reason: '原题边界尚不明确，先走一步分解。',
        }),
      ],
      nextCursor: 2,
      hasMore: false,
    })

    await agentSession.bindStudyThread({ studyThreadId: 'thread_1', conversationId: 'conv_1' })
    renderDockAt('/threads/thread_1')

    acceptCoachRecommendation.mockResolvedValue({
      status: 'applied',
      threadId: 'thread_1',
      threadRevision: 5,
      target: { kind: 'explain_step', prompt: '请解释上一步中为什么右边界要减 1。' },
    })
    startCoachExplain.mockRejectedValueOnce(
      new StudyThreadApiError(
        'model not configured',
        'MODEL_NOT_CONFIGURED',
        503,
        undefined,
        'no_active_provider',
      ),
    )

    fireEvent.click(await screen.findByTestId('coach-recommendation-accept-rec_explain'))

    const failure = await screen.findByTestId('coach-recommendation-feedback-rec_explain')
    expect(failure).toHaveAttribute('data-feedback-reason', 'model_not_configured')
    const retryBtn = screen.getByTestId('coach-recommendation-accept-rec_explain')
    expect(retryBtn).toBeEnabled()
    expect(retryBtn).toHaveTextContent('重试这一步解释')

    // 服务端事实仍是「已接受、但这步解释没发出去」：刷新回读后按钮依旧可重试
    listMessages.mockResolvedValue({
      conversationId: 'conv_1',
      messages: [
        recommendationMessage({
          recommendationId: 'rec_explain',
          kind: 'explain_step',
          title: '继续解释这一步理由',
          reason: '原题边界尚不明确，先走一步分解。',
          status: 'accepted',
          explainRunId: null,
        }),
      ],
      nextCursor: 2,
      hasMore: false,
    })
    await act(async () => {
      await agentSession.refreshTranscript()
    })

    expect(screen.getByTestId('coach-recommendation-accept-rec_explain')).toBeEnabled()
    expect(screen.getByTestId('coach-recommendation-accept-rec_explain')).toHaveTextContent(
      '重试这一步解释',
    )
    expect(screen.getByTestId('coach-recommendation-rec_explain')).toHaveAttribute(
      'data-recommendation-status',
      'accepted',
    )
  })

  it('explain_step：重试成功只再发一次，回读带 explainRunId 后按钮禁用为已发起', async () => {
    listMessages.mockResolvedValue({
      conversationId: 'conv_1',
      messages: [
        recommendationMessage({
          recommendationId: 'rec_explain',
          kind: 'explain_step',
          title: '继续解释这一步理由',
          reason: '原题边界尚不明确，先走一步分解。',
          status: 'accepted',
          explainRunId: null,
        }),
      ],
      nextCursor: 2,
      hasMore: false,
    })

    await agentSession.bindStudyThread({ studyThreadId: 'thread_1', conversationId: 'conv_1' })
    threadWorkbenchBridge.setActiveThread({
      threadId: 'thread_1',
      threadRevision: 4,
      title: '线程一',
    })
    threadWorkbenchBridge.switchTab('thread_1', 'explainer')

    renderDockAt('/threads/thread_1')

    const retryBtn = await screen.findByTestId('coach-recommendation-accept-rec_explain')
    expect(retryBtn).toBeEnabled()
    expect(retryBtn).toHaveTextContent('重试这一步解释')

    // 已接受：重试不再重复 accept
    startCoachExplain.mockRejectedValueOnce(
      new StudyThreadApiError(
        'model not configured',
        'MODEL_NOT_CONFIGURED',
        503,
        undefined,
        'no_active_provider',
      ),
    )
    fireEvent.click(retryBtn)
    await screen.findByTestId('coach-recommendation-feedback-rec_explain')
    expect(acceptCoachRecommendation).not.toHaveBeenCalled()

    // 服务端记录下了这次 run：重试前把回读切到带 explainRunId 的投影
    listMessages.mockResolvedValue({
      conversationId: 'conv_1',
      messages: [
        recommendationMessage({
          recommendationId: 'rec_explain',
          kind: 'explain_step',
          title: '继续解释这一步理由',
          reason: '原题边界尚不明确，先走一步分解。',
          status: 'accepted',
          explainRunId: 'run_explain_1',
        }),
      ],
      nextCursor: 2,
      hasMore: false,
    })
    startCoachExplain.mockResolvedValueOnce({
      status: 'applied',
      threadId: 'thread_1',
      recommendationId: 'rec_explain',
      conversationId: 'conv_1',
      runId: 'run_explain_1',
    })
    getRun.mockResolvedValue(runView('run_explain_1', 'completed'))
    getRunEvents.mockResolvedValue({ runId: 'run_explain_1', events: [], nextCursor: 0, hasMore: false })

    const secondClick = screen.getByTestId('coach-recommendation-accept-rec_explain')
    fireEvent.click(secondClick)
    fireEvent.click(secondClick)

    await waitFor(() => {
      expect(screen.getByTestId('coach-recommendation-accept-rec_explain')).toBeDisabled()
    })
    expect(startCoachExplain).toHaveBeenCalledTimes(2)
    expect(acceptCoachRecommendation).not.toHaveBeenCalled()
    expect(screen.getByTestId('coach-recommendation-accept-rec_explain')).toHaveTextContent(
      '已发起这一步解释',
    )
    expect(screen.getByTestId('coach-recommendation-rec_explain')).toHaveAttribute(
      'data-recommendation-status',
      'accepted',
    )
    expect(screen.getByText('已发起')).toBeInTheDocument()
  })

  it('labels recommendation kinds and quiets expired cards', async () => {
    const baseRecommendation = recommendationMessage().recommendations![0]!
    listMessages.mockResolvedValue({
      conversationId: 'conv_1',
      messages: [
        {
          ...recommendationMessage(),
          recommendations: [
            { ...baseRecommendation, recommendationId: 'rec_practice', kind: 'practice_question', title: '做一道边界收敛练习' },
            { ...baseRecommendation, recommendationId: 'rec_explain', kind: 'explain_step', title: '继续解释这一步理由' },
            {
              ...baseRecommendation,
              recommendationId: 'rec_expired',
              kind: 'explain_step',
              title: '已经过期的建议',
              status: 'expired',
            },
          ],
        },
      ],
      nextCursor: 2,
      hasMore: false,
    })

    await agentSession.bindStudyThread({ studyThreadId: 'thread_1', conversationId: 'conv_1' })
    renderDockAt('/threads/thread_1')

    const practice = await screen.findByTestId('coach-recommendation-rec_practice')
    expect(practice).toHaveTextContent('针对练习')
    const explain = screen.getByTestId('coach-recommendation-rec_explain')
    expect(explain).toHaveTextContent('分步解释')
    expect(explain.className).toContain('bg-[var(--brand-blue-soft)]')
    const expired = screen.getByTestId('coach-recommendation-rec_expired')
    expect(expired.className).toContain('opacity-80')
    expect(expired.className).toContain('bg-[var(--surface)]')
    expect(expired.className).toContain('border-[var(--border)]')
    expect(expired.className).not.toContain('bg-[var(--brand-blue-soft)]')
    expect(within(expired).getByText('已过期')).toBeInTheDocument()
    expect(screen.getByTestId('coach-recommendation-accept-rec_expired')).toBeDisabled()
  })

  it('刷新后重绑定线程可从持久化消息恢复 recommendation 及状态', async () => {
    listMessages.mockResolvedValue({
      conversationId: 'conv_1',
      messages: [recommendationMessage({ status: 'accepted' })],
      nextCursor: 2,
      hasMore: false,
    })

    await agentSession.bindStudyThread({ studyThreadId: 'thread_1', conversationId: 'conv_1' })
    renderDockAt('/threads/thread_1')

    const restoredBtn = await screen.findByTestId('coach-recommendation-accept-rec_1')
    expect(restoredBtn).toHaveTextContent('打开建议练习')
    expect(screen.getByTestId('coach-recommendation-rec_1')).toHaveAttribute(
      'data-recommendation-status',
      'accepted',
    )
  })

  it('精确区分 active_challenge_conflict 与 recommendation_expired 两种 409 原因', async () => {
    const refreshBundleMock = vi.fn().mockResolvedValue(undefined)
    listMessages.mockResolvedValue({
      conversationId: 'conv_1',
      messages: [recommendationMessage()],
      nextCursor: 2,
      hasMore: false,
    })

    await agentSession.bindStudyThread({ studyThreadId: 'thread_1', conversationId: 'conv_1' })
    threadWorkbenchBridge.setActiveThread({
      threadId: 'thread_1',
      threadRevision: 4,
      title: '线程一',
      onRefreshBundle: refreshBundleMock,
    })
    threadWorkbenchBridge.switchTab('thread_1', 'explainer')

    renderDockAt('/threads/thread_1')

    acceptCoachRecommendation
      .mockRejectedValueOnce(
        new StudyThreadApiError(
          'active challenge conflict',
          'REVISION_CONFLICT',
          409,
          undefined,
          'active_challenge_conflict',
        ),
      )
      .mockRejectedValueOnce(
        new StudyThreadApiError(
          'recommendation expired',
          'REVISION_CONFLICT',
          409,
          undefined,
          'recommendation_expired',
        ),
      )

    fireEvent.click(await screen.findByTestId('coach-recommendation-accept-rec_1'))
    const activeConflict = await screen.findByTestId('coach-recommendation-feedback-rec_1')
    expect(activeConflict).toHaveAttribute('data-feedback-reason', 'active_challenge_conflict')
    expect(screen.getByTestId('coach-recommendation-view-active-rec_1')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('coach-recommendation-accept-rec_1'))
    const expiredNotice = await screen.findByTestId('coach-recommendation-feedback-rec_1')
    expect(expiredNotice).toHaveAttribute('data-feedback-reason', 'recommendation_expired')
    expect(screen.getByTestId('coach-recommendation-accept-rec_1')).toBeDisabled()
    fireEvent.click(screen.getByTestId('coach-recommendation-refresh-rec_1'))
    await waitFor(() => expect(refreshBundleMock).toHaveBeenCalledTimes(1))
  })
})
