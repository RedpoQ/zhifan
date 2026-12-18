import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { CoachReviewAction } from '@/components/study-thread/CoachReviewAction'
import { ThreadOpenUICard } from '@/components/study-thread/ThreadOpenUICard'
import { ThreadPracticePackPane } from '@/components/study-thread/ThreadPracticePackPane'
import { onSubmit, resolveArtifact } from '@/components/layout/openui-host'
import { agentSession } from '@/lib/agent/session-store'
import { getChromeLayout, resetChromeLayout } from '@/lib/chrome/layout-preferences'
import { getArtifact, submitArtifactAnswer, type ArtifactView } from '@/lib/clients/artifacts'
import {
  getPracticePack,
  submitPracticePackItem,
  type PracticePackReadResponse,
} from '@/lib/clients/study-threads'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { workspaceStore } from '@/lib/workspace/workspace-store'

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    getPracticePack: vi.fn(),
    submitPracticePackItem: vi.fn(),
  }
})

vi.mock('@/lib/clients/artifacts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/artifacts')>()
  return {
    ...actual,
    getArtifact: vi.fn(),
    submitArtifactAnswer: vi.fn(),
  }
})

const getPracticePackMock = vi.mocked(getPracticePack)
const submitPracticePackItemMock = vi.mocked(submitPracticePackItem)
const getArtifactMock = vi.mocked(getArtifact)
const submitArtifactAnswerMock = vi.mocked(submitArtifactAnswer)

const PACK_RESPONSE: PracticePackReadResponse = {
  threadId: 'thread_1',
  unitId: 'unit_1',
  status: 'ready',
  pack: {
    packId: 'pack_1',
    hint: '注意右边界闭区间条件',
    items: [
      {
        itemId: 'item_1',
        questionId: 'q_1',
        kind: 'true_false',
        prompt: '二分查找循环结束时一定能取到右边界？',
        options: [
          { key: 'A', label: '对' },
          { key: 'B', label: '错' },
        ],
      },
    ],
  },
  submissions: {},
}

const OPENUI_ARTIFACT: ArtifactView = {
  artifactId: 'art_obs_1',
  kind: 'openui',
  title: '二分查找观察卡',
  rendererKind: 'openui',
  schemaVersion: 1,
  catalogVersion: 1,
  raw: '{"components":[{"id":"q_card","component":"shortAnswer","props":{"prompt":"写出循环终止条件"}}]}',
  document: {
    components: [
      {
        id: 'q_card',
        component: 'shortAnswer',
        props: { prompt: '写出循环终止条件' },
      },
    ],
  },
  sources: [{ kind: 'document', id: 'doc_1' }],
  ephemeral: false,
  revision: 2,
  runId: 'run_art_1',
  createdAt: '2026-12-03T00:00:00Z',
  updatedAt: '2026-12-03T00:00:00Z',
}

beforeEach(() => {
  resetChromeLayout()
  paneContentStore.resetForTests()
  workspaceStore.reset()
  getPracticePackMock.mockReset()
  submitPracticePackItemMock.mockReset()
  getArtifactMock.mockReset()
  submitArtifactAnswerMock.mockReset()
  vi.restoreAllMocks()
})

describe('CoachReviewAction & entry points (#351)', () => {
  it('题包答错后出现「请教练看这次作答」，点击打开右栏并发起点评，不影响原题与判定', async () => {
    getPracticePackMock.mockResolvedValue(PACK_RESPONSE)
    submitPracticePackItemMock.mockResolvedValue({
      status: 'applied',
      itemId: 'item_1',
      questionId: 'q_1',
      unitId: 'unit_1',
      cardId: 'card_1',
      result: 'wrong',
      selectedKey: 'A',
      selectedLabel: '对',
      correctKey: 'B',
      correctLabel: '错',
      correctExplanation: '闭区间 [l, r] 下收敛条件与开区间不同。',
      hintUsed: false,
      wrongOrHint: true,
      review: null,
    })
    const startSpy = vi.spyOn(agentSession, 'startCoachReview').mockResolvedValue({
      ok: true,
      runId: 'run_coach_1',
      conversationId: 'conv_1',
      reviewBasis: 'judged',
    })

    render(
      <MemoryRouter>
        <ThreadPracticePackPane
          threadId="thread_1"
          threadRevision={4}
          checkpoints={[]}
          onAppendToNote={vi.fn()}
        />
      </MemoryRouter>,
    )

    fireEvent.click(await screen.findByRole('button', { name: '对' }))

    const trigger = await screen.findByTestId('coach-review-trigger')
    expect(startSpy).not.toHaveBeenCalled()
    expect(getChromeLayout().agentOpen).toBe(false)

    fireEvent.click(trigger)

    await waitFor(() => {
      expect(startSpy).toHaveBeenCalledWith({
        threadId: 'thread_1',
        threadRevision: 4,
        submissionRef: { kind: 'practice_pack_item', itemId: 'item_1' },
      })
    })
    expect(getChromeLayout().agentOpen).toBe(true)
    expect(await screen.findByTestId('coach-review-started')).toBeInTheDocument()
    expect(screen.getByText(/参考答案：错/)).toBeInTheDocument()
  })

  it('OpenUI 有作答回执但尚未判定时保留「待判断」，恢复后可自行引用或显式发起点评', async () => {
    getArtifactMock.mockResolvedValue(OPENUI_ARTIFACT)
    submitArtifactAnswerMock.mockResolvedValue({
      status: 'applied',
      observation: { id: 'obs_only_1' },
      activityId: 'act_1',
      feedback: {
        judgement: { result: 'unknown', source: 'not_judged', missingPoints: [], errorReason: '', reason: null },
        blindSpot: { kind: 'diagnosis_pending', recorded: false, weaknessItemId: null, missingPoint: '', errorReason: '' },
        review: { sessionId: 'session_obs', scheduleId: null, dueAt: null, state: null, reasons: [], scopeKind: 'concept' },
        notes: ['artifact_not_bound_to_question'],
      },
    })
    const startSpy = vi.spyOn(agentSession, 'startCoachReview').mockResolvedValue({
      ok: true,
      runId: 'run_obs_1',
      conversationId: 'conv_1',
      reviewBasis: 'pending_judgement',
    })

    const firstRender = render(
      <MemoryRouter>
        <ThreadOpenUICard
          artifactId="art_obs_1"
          threadId="thread_1"
          threadRevision={5}
          onSchedulePersist={vi.fn()}
          onFlushPersist={vi.fn()}
        />
      </MemoryRouter>,
    )

    const input = await screen.findByRole('textbox', { name: '写出循环终止条件' })
    fireEvent.change(input, { target: { value: 'left <= right' } })
    fireEvent.click(screen.getByRole('button', { name: '提交回答' }))

    await waitFor(() => {
      expect(screen.getByTestId('openui-feedback-pending-judgement')).toHaveTextContent('待判断')
    })
    expect(startSpy).not.toHaveBeenCalled()

    // 卸载并重新挂载（模拟切换标签或刷新恢复后的 state 还原）
    firstRender.unmount()
    const quote = vi.spyOn(agentSession, 'quoteSubmission').mockResolvedValue()
    const send = vi.spyOn(agentSession, 'send')
    const current = agentSession.getSnapshot()
    vi.spyOn(agentSession, 'getSnapshot').mockReturnValue({
      ...current, context: { ...current.context, selection: { ...current.context.selection, studyThreadId: 'thread_1' } },
    })


    render(
      <MemoryRouter>
        <ThreadOpenUICard
          artifactId="art_obs_1"
          threadId="thread_1"
          threadRevision={5}
          onSchedulePersist={vi.fn()}
          onFlushPersist={vi.fn()}
        />
      </MemoryRouter>,
    )

    expect(await screen.findByTestId('openui-feedback-pending-judgement')).toHaveTextContent('待判断')
    await waitFor(() => expect(screen.getByRole('button', { name: '引用这次作答提问' })).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: '引用这次作答提问' }))
    expect(quote).toHaveBeenCalledWith({ threadId: 'thread_1', submissionObservationId: 'obs_only_1', submissionArtifactId: 'art_obs_1' })
    expect(startSpy).not.toHaveBeenCalled()
    expect(send).not.toHaveBeenCalled()
    fireEvent.click(screen.getByTestId('coach-review-trigger'))

    await waitFor(() => {
      expect(startSpy).toHaveBeenCalledWith({
        threadId: 'thread_1',
        threadRevision: 5,
        submissionRef: {
          kind: 'openui_observation',
          observationId: 'obs_only_1',
          artifactId: 'art_obs_1',
        },
      })
    })
    expect(await screen.findByTestId('coach-review-started')).toHaveTextContent('待判断')
    expect(typeof resolveArtifact).toBe('function')
    expect(typeof onSubmit).toBe('function')
  })

  it('答对且未用提示、没有作答回执时不提供普通引用，也不强推专项点评', async () => {
    getArtifactMock.mockResolvedValue(OPENUI_ARTIFACT)
    submitArtifactAnswerMock.mockResolvedValue({
      status: 'applied', observation: { id: 'obs-correct' }, activityId: 'act-c',
      feedback: {
        judgement: { result: 'correct', source: 'app_judged', missingPoints: [], errorReason: '', reason: null },
        blindSpot: null, review: null, notes: [],
      },
    })
    render(<MemoryRouter><ThreadOpenUICard artifactId="art_obs_1" threadId="thread_1" threadRevision={5} /></MemoryRouter>)
    const answer = await screen.findByRole('textbox', { name: '写出循环终止条件' })
    expect(screen.queryByRole('button', { name: '引用这次作答提问' })).not.toBeInTheDocument()
    fireEvent.change(answer, { target: { value: 'left <= right' } })
    fireEvent.click(screen.getByRole('button', { name: '提交回答' }))
    // Wait for the actual submission acknowledgement to render before checking absence.
    expect(await screen.findByTestId('openui-practice-feedback')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '引用这次作答提问' })).not.toBeInTheDocument()
    expect(screen.queryByTestId('coach-review-trigger')).not.toBeInTheDocument()
  })

  it('开放讨论题：点评完成后说「本来就不判定」，不说「待判断」', async () => {
    const startSpy = vi.spyOn(agentSession, 'startCoachReview').mockResolvedValue({
      ok: true,
      runId: 'run_open_1',
      conversationId: 'conv_1',
      reviewBasis: 'not_judged_by_design',
    })

    render(
      <MemoryRouter>
        <CoachReviewAction
          threadId="thread_1"
          threadRevision={3}
          submissionRef={{
            kind: 'openui_observation',
            observationId: 'obs_open_1',
            artifactId: 'art_open_1',
          }}
        />
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByTestId('coach-review-trigger'))

    const started = await screen.findByTestId('coach-review-started')
    expect(startSpy).toHaveBeenCalledTimes(1)
    expect(started).toHaveTextContent('开放讨论题')
    expect(started).toHaveTextContent('不计入复习')
    // 「等一个永远不来的判定」和「本来就不判定」不能长成同一句话。
    expect(started).not.toHaveTextContent('待判断')
  })

  it('服务端给了本客户端不认识的基准时用通用文案，不崩也不冒充已知基准', async () => {
    vi.spyOn(agentSession, 'startCoachReview').mockResolvedValue({
      ok: true,
      runId: 'run_future_1',
      conversationId: 'conv_1',
      reviewBasis: null,
    })

    render(
      <MemoryRouter>
        <CoachReviewAction
          threadId="thread_1"
          threadRevision={3}
          submissionRef={{ kind: 'practice_pack_item', itemId: 'item_1' }}
        />
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByTestId('coach-review-trigger'))

    const started = await screen.findByTestId('coach-review-started')
    expect(started).toHaveTextContent('已交给右侧教练点评')
    expect(started).not.toHaveTextContent('待判断')
  })

  it('disabled 时触发与重试按钮禁用，点击不发起教练点评请求', async () => {
    const startSpy = vi.spyOn(agentSession, 'startCoachReview').mockResolvedValue({
      ok: false,
      kind: 'busy',
      message: '教练正在回复上一条。',
      reason: 'conversation_busy',
      blockedRunId: 'run_busy',
    })

    const view = render(
      <MemoryRouter>
        <CoachReviewAction
          threadId="thread_1"
          threadRevision={2}
          submissionRef={{ kind: 'practice_pack_item', itemId: 'item_1' }}
        />
      </MemoryRouter>,
    )
    fireEvent.click(screen.getByTestId('coach-review-trigger'))
    await screen.findByTestId('coach-review-error')
    expect(startSpy).toHaveBeenCalledTimes(1)

    view.rerender(
      <MemoryRouter>
        <CoachReviewAction
          threadId="thread_1"
          threadRevision={2}
          submissionRef={{ kind: 'practice_pack_item', itemId: 'item_1' }}
          disabled
        />
      </MemoryRouter>,
    )
    const trigger = screen.getByTestId('coach-review-trigger')
    const retry = screen.getByTestId('coach-review-retry')
    expect(trigger).toBeDisabled()
    expect(retry).toBeDisabled()
    fireEvent.click(trigger)
    fireEvent.click(retry)
    expect(startSpy).toHaveBeenCalledTimes(1)
  })

  it('disabled 时刷新线程按钮禁用，点击不触发刷新回调', async () => {
    const startSpy = vi.spyOn(agentSession, 'startCoachReview').mockResolvedValue({
      ok: false,
      kind: 'thread_revision_stale',
      message: '线程版本已过期。',
      reason: 'thread_revision_stale',
    })
    const refreshMock = vi.fn().mockResolvedValue(undefined)

    const view = render(
      <MemoryRouter>
        <CoachReviewAction
          threadId="thread_1"
          threadRevision={2}
          submissionRef={{ kind: 'practice_pack_item', itemId: 'item_1' }}
          onRefreshThread={refreshMock}
        />
      </MemoryRouter>,
    )
    fireEvent.click(screen.getByTestId('coach-review-trigger'))
    await screen.findByTestId('coach-review-error')
    expect(screen.getByTestId('coach-review-refresh')).toBeEnabled()

    view.rerender(
      <MemoryRouter>
        <CoachReviewAction
          threadId="thread_1"
          threadRevision={2}
          submissionRef={{ kind: 'practice_pack_item', itemId: 'item_1' }}
          disabled
          onRefreshThread={refreshMock}
        />
      </MemoryRouter>,
    )
    const refresh = screen.getByTestId('coach-review-refresh')
    const trigger = screen.getByTestId('coach-review-trigger')
    const retry = screen.getByTestId('coach-review-retry')
    expect(refresh).toBeDisabled()
    expect(trigger).toBeDisabled()
    expect(retry).toBeDisabled()
    fireEvent.click(refresh)
    fireEvent.click(trigger)
    fireEvent.click(retry)
    expect(refreshMock).not.toHaveBeenCalled()
    expect(startSpy).toHaveBeenCalledTimes(1)
  })

  it('反例：教练忙 / 未配置模型 / 线程版本过期 / 错题不属于线程 时在原处报错并支持刷新与重试', async () => {
    const refreshMock = vi.fn().mockResolvedValue(undefined)
    const startSpy = vi
      .spyOn(agentSession, 'startCoachReview')
      .mockResolvedValueOnce({
        ok: false,
        kind: 'busy',
        message: '教练正在回复上一条。',
        reason: 'conversation_busy',
        blockedRunId: 'run_busy',
      })
      .mockResolvedValueOnce({
        ok: false,
        kind: 'model_not_configured',
        message: '尚未配置可用模型。',
        reason: 'no_credential',
      })
      .mockResolvedValueOnce({
        ok: false,
        kind: 'thread_revision_stale',
        message: '线程版本已过期。',
        reason: 'thread_revision_stale',
      })
      .mockResolvedValueOnce({
        ok: false,
        kind: 'submission_not_in_thread',
        message: '这次作答不属于当前学习线程。',
        reason: 'submission_not_in_thread',
      })

    render(
      <MemoryRouter>
        <CoachReviewAction
          threadId="thread_1"
          threadRevision={2}
          submissionRef={{ kind: 'practice_pack_item', itemId: 'item_1' }}
          onRefreshThread={refreshMock}
        />
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByTestId('coach-review-trigger'))
    const busyAlert = await screen.findByTestId('coach-review-error')
    expect(busyAlert).toHaveAttribute('data-error-kind', 'busy')
    expect(screen.getByTestId('coach-review-retry')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('coach-review-retry'))
    const modelAlert = await screen.findByTestId('coach-review-error')
    expect(modelAlert).toHaveAttribute('data-error-kind', 'model_not_configured')
    expect(screen.getByTestId('model-guidance')).toHaveAttribute('data-model-reason', 'no_credential')

    fireEvent.click(screen.getByTestId('coach-review-retry'))
    const staleAlert = await screen.findByTestId('coach-review-error')
    expect(staleAlert).toHaveAttribute('data-error-kind', 'thread_revision_stale')
    fireEvent.click(screen.getByTestId('coach-review-refresh'))
    await waitFor(() => expect(refreshMock).toHaveBeenCalledTimes(1))

    fireEvent.click(screen.getByTestId('coach-review-trigger'))
    const mismatchAlert = await screen.findByTestId('coach-review-error')
    expect(mismatchAlert).toHaveAttribute('data-error-kind', 'submission_not_in_thread')
    expect(screen.queryByTestId('coach-review-retry')).not.toBeInTheDocument()
    expect(startSpy).toHaveBeenCalledTimes(4)
  })
})
