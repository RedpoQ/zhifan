import { useEffect } from 'react'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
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

  it('explain_step 在右栏发起追问且不切走中央视图；教练忙时保留按钮可重试', async () => {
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

    // 当前 run 结束后重试，成功在右栏发送 prompt 且中央留在 explainer
    getRun.mockResolvedValueOnce({
      runId: 'run_other',
      conversationId: 'conv_1',
      state: 'completed',
      runtimeKind: 'dsh',
      finishReason: 'completed',
      errorCode: null,
      errorMessage: null,
      httpStatus: null,
      providerCode: null,
      lastSeq: 1,
      createdAt: '2026-12-03T00:00:00Z',
      updatedAt: '2026-12-03T00:00:01Z',
    })
    await waitFor(() => expect(agentSession.getSnapshot().run?.state).toBe('completed'))

    acceptCoachRecommendation.mockResolvedValue({
      status: 'applied',
      threadId: 'thread_1',
      threadRevision: 4,
      target: { kind: 'explain_step', prompt: '请解释上一步中为什么右边界要减 1。' },
    })

    createRun.mockResolvedValueOnce({
      runId: 'run_explain_1',
      conversationId: 'conv_1',
      state: 'running',
      runtimeKind: 'dsh',
      finishReason: null,
      errorCode: null,
      errorMessage: null,
      httpStatus: null,
      providerCode: null,
      lastSeq: 0,
      createdAt: '2026-12-03T00:00:01Z',
      updatedAt: '2026-12-03T00:00:01Z',
    })
    getRun.mockResolvedValue({
      runId: 'run_explain_1',
      conversationId: 'conv_1',
      state: 'completed',
      runtimeKind: 'dsh',
      finishReason: 'completed',
      errorCode: null,
      errorMessage: null,
      httpStatus: null,
      providerCode: null,
      lastSeq: 1,
      createdAt: '2026-12-03T00:00:01Z',
      updatedAt: '2026-12-03T00:00:02Z',
    })
    getRunEvents.mockResolvedValue({ runId: 'run_explain_1', events: [], nextCursor: 0, hasMore: false })

    fireEvent.click(screen.getByTestId('coach-recommendation-accept-rec_explain'))

    await waitFor(() => {
      expect(createRun).toHaveBeenCalledWith(
        expect.objectContaining({ input: '请解释上一步中为什么右边界要减 1。' }),
        expect.any(AbortSignal),
      )
    })
    expect(threadWorkbenchBridge.getTabForThread('thread_1')).toBe('explainer')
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
