import { useState } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  listThreadPracticeQuestions,
  requestThreadChallengeFeedback,
  startThreadChallenge,
  submitThreadChallenge,
  type StudyThread,
  type StudyThreadChallenge,
  type StudyThreadSavedSubmission,
  type SubmitChallengeResult,
  type ThreadPracticeQuestionsResponse,
} from '@/lib/clients/study-threads'
import {
  getReviewSession,
  recordReviewHint,
  scheduleReviewNextCheck,
} from '@/lib/clients/review'
import {
  snapshotFromSaved,
  type ChallengeSnapshot,
} from '@/lib/study-thread/challenge-snapshot'
import { ThreadChallengeSection } from './ThreadChallengeSection'

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    listThreadPracticeQuestions: vi.fn(),
    startThreadChallenge: vi.fn(),
    submitThreadChallenge: vi.fn(),
    requestThreadChallengeFeedback: vi.fn(),
  }
})

vi.mock('@/lib/clients/review', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/review')>()
  return {
    ...actual,
    getReviewSession: vi.fn(),
    recordReviewHint: vi.fn(),
    scheduleReviewNextCheck: vi.fn(),
  }
})

const listCandidatesMock = vi.mocked(listThreadPracticeQuestions)
const startChallengeMock = vi.mocked(startThreadChallenge)
const submitChallengeMock = vi.mocked(submitThreadChallenge)
const feedbackMock = vi.mocked(requestThreadChallengeFeedback)
const getReviewSessionMock = vi.mocked(getReviewSession)
const recordHintMock = vi.mocked(recordReviewHint)
const scheduleNextMock = vi.mocked(scheduleReviewNextCheck)

const THREAD: StudyThread = {
  id: 'thread-subnet',
  title: '子网掩码',
  problemStatement: '讲清 /24 与 /22 的同网判断',
  checkpointSummary: null,
  nextAction: null,
  revision: 2,
  sourceRef: { documentId: 'doc-subnet', learningUnitId: 'unit-subnet' },
  noteId: null,
  conversationId: null,
  reviewSessionId: 'session-subnet',
  objectiveVersionId: null,
  createdAt: '2026-11-18T05:00:00Z',
  updatedAt: '2026-11-18T05:00:00Z',
}

const SUBNET_STEM = '两台主机的网络地址分别是？'

const BOUND_CHALLENGE: StudyThreadChallenge = {
  id: 'challenge-24',
  threadId: THREAD.id,
  reviewSessionId: 'session-subnet',
  promptId: 'prompt-24',
  promptBody: '两台主机 192.168.1.20 与 192.168.2.50 都使用 /24 掩码，各自的网络地址是？',
  interaction: 'text',
  origin: 'user',
  mode: 'manual',
  state: 'active',
  targetSource: null,
  practiceQuestionId: 'question-24',
  practiceChoice: {
    interactionMode: 'multiple_choice',
    options: [
      { key: 'A', text: '192.168.1.0' },
      { key: 'B', text: '192.168.1.32' },
      { key: 'C', text: '192.168.2.0' },
      { key: 'D', text: '192.168.0.0' },
    ],
  },
  createdAt: '2026-11-18T05:00:10Z',
  updatedAt: '2026-11-18T05:00:10Z',
}

function boundSubmission(): SubmitChallengeResult {
  const response = {
    id: 'response-24',
    sessionId: BOUND_CHALLENGE.reviewSessionId,
    promptId: BOUND_CHALLENGE.promptId,
    body: '192.168.1.0\n192.168.2.0',
    selfAssessment: null,
    selfAssessmentSource: null,
    sourceType: 'user_report' as const,
    hintUsed: false,
    occurredAt: '2026-11-18T05:01:00Z',
    observationId: null,
    createdAt: '2026-11-18T05:01:00Z',
    feedbacks: [],
    verification: null,
    capabilityConclusion: null,
  }
  return {
    status: 'applied',
    submission: {
      threadId: THREAD.id,
      reviewSessionId: BOUND_CHALLENGE.reviewSessionId,
      promptId: BOUND_CHALLENGE.promptId,
      response,
      hintUsed: false,
      hints: [],
      formalJudgement: {
        result: 'correct',
        source: 'app_judged',
        reason: null,
        capabilityStatus: 'verified',
        attemptId: 'attempt-24',
        weaknessItemId: null,
        missingPoints: [],
        errorReason: '',
      },
    },
    checkpoint: {
      id: 'cp-24',
      threadId: THREAD.id,
      sequence: 1,
      entryKind: 'challenge_result',
      learnerQuote: response.body,
      source: null,
      evidenceQuote: null,
      checkpointSummary: null,
      nextAction: null,
      noteId: null,
      noteRevision: null,
      reviewSessionId: BOUND_CHALLENGE.reviewSessionId,
      promptId: BOUND_CHALLENGE.promptId,
      responseId: response.id,
      createdAt: response.createdAt,
    },
    thread: { ...THREAD, revision: 3 },
  }
}

function savedBoundSubmission(): StudyThreadSavedSubmission {
  const result = boundSubmission()
  return {
    ...result.submission,
    challengeId: BOUND_CHALLENGE.id,
    promptBody: BOUND_CHALLENGE.promptBody,
    interaction: 'text',
    challengeState: 'submitted',
    answerText: result.submission.response.body,
    responseId: result.submission.response.id,
    submittedAt: result.submission.response.occurredAt,
    feedbacks: [],
  }
}

function Harness({ initialSnapshot = null }: { initialSnapshot?: ChallengeSnapshot | null }) {
  const [snapshot, setSnapshot] = useState<ChallengeSnapshot | null>(initialSnapshot)
  return (
    <ThreadChallengeSection
      thread={THREAD}
      activeChallenge={initialSnapshot ? null : BOUND_CHALLENGE}
      schedule={null}
      onFlushDraftSave={async () => null}
      onRefreshBundle={async () => {}}
      snapshot={snapshot}
      setSnapshot={setSnapshot}
      onOpenExplainer={() => {}}
    />
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  getReviewSessionMock.mockResolvedValue({
    session: {} as never,
    records: { prompts: [], hints: [], responses: [], feedbacks: [] },
  } as never)
  recordHintMock.mockResolvedValue({ status: 'applied', hint: {} } as never)
  scheduleNextMock.mockResolvedValue({ schedule: {}, suggestion: {} } as never)
})

describe('ThreadChallengeSection bound practice question', () => {
  it('saves two same-tick clicks as one answer', async () => {
    submitChallengeMock.mockResolvedValue(boundSubmission())
    render(<Harness />)
    fireEvent.click(within(screen.getByRole('group', { name: '冻结选项' })).getByRole('checkbox', { name: /A\./ }))
    const save = screen.getByRole('button', { name: '保存本次作答' })
    act(() => {
      fireEvent.click(save)
      fireEvent.click(save)
    })

    expect(await screen.findByText('作答已保存')).toBeInTheDocument()
    expect(submitChallengeMock).toHaveBeenCalledTimes(1)
    expect(submitChallengeMock.mock.calls[0][2].idempotencyKey).toBeTruthy()
  })

  it('submits frozen option keys (never text) and shows the app verdict from the shared snapshot', async () => {
    submitChallengeMock.mockResolvedValue(boundSubmission())
    feedbackMock.mockRejectedValue(new Error('模型网关暂时超时'))

    render(<Harness />)
    expect(await screen.findByText(/本单元标准题/)).toBeInTheDocument()
    // The options come from the server-side frozen binding, no correct key shown.
    const group = screen.getByRole('group', { name: '冻结选项' })
    expect(within(group).getAllByRole('checkbox')).toHaveLength(4)
    expect(screen.queryByLabelText('独立作答')).not.toBeInTheDocument()

    fireEvent.click(within(group).getByRole('checkbox', { name: /A\./ }))
    fireEvent.click(within(group).getByRole('checkbox', { name: /C\./ }))
    fireEvent.click(screen.getByRole('button', { name: '保存本次作答' }))

    await waitFor(() => {
      expect(submitChallengeMock).toHaveBeenCalledWith(
        THREAD.id,
        BOUND_CHALLENGE.promptId,
        expect.objectContaining({ selectedOptionKeys: ['A', 'C'] }),
      )
    })
    const payload = submitChallengeMock.mock.calls[0][2]
    expect(payload.answerText).toBeUndefined()
    expect(JSON.stringify(payload)).not.toContain('correct')

    // The same saved snapshot the reload / explainer / HTML read.
    expect(await screen.findByText('作答已保存')).toBeInTheDocument()
    expect(screen.getByText('这道题独立通过')).toBeInTheDocument()
    expect(screen.getAllByText(/192\.168\.1\.0/).length).toBeGreaterThan(0)

    // A failing model commentary never removes the answer or its formal verdict.
    fireEvent.click(screen.getByRole('button', { name: '生成 AI 点评' }))
    expect(await screen.findByText(/模型网关暂时超时/)).toBeInTheDocument()
    expect(screen.getByText('这道题独立通过')).toBeInTheDocument()
    expect(screen.getAllByText(/192\.168\.2\.0/).length).toBeGreaterThan(0)
  })

  it('restores the persisted app_judged answer after a reload', async () => {
    const snapshot = snapshotFromSaved(savedBoundSubmission())
    expect(snapshot).not.toBeNull()
    render(<Harness initialSnapshot={snapshot} />)
    expect(await screen.findByText('作答已保存')).toBeInTheDocument()
    expect(screen.getByText('这道题独立通过')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '保存本次作答' })).not.toBeInTheDocument()
  })

  it('consumes one explicit central request and starts the first judgeable stored question', async () => {
    listCandidatesMock.mockResolvedValue({
      threadId: THREAD.id,
      learningUnitId: 'unit-subnet',
      sourceStatus: 'ready',
      reason: null,
      questions: [
        {
          questionId: 'question-unjudgeable',
          stem: '没有冻结标准的题',
          questionType: 'text',
          interactionMode: 'text',
          options: [],
          judgeable: false,
          reason: 'no_frozen_rubric',
        },
        {
          questionId: 'question-24',
          stem: SUBNET_STEM,
          questionType: 'multiple_choice',
          interactionMode: 'multiple_choice',
          options: [],
          judgeable: true,
          reason: null,
        },
      ],
    })
    startChallengeMock.mockResolvedValue({
      status: 'applied',
      challenge: BOUND_CHALLENGE,
      thread: THREAD,
    })
    const onHandled = vi.fn()

    render(
      <ThreadChallengeSection
        thread={THREAD}
        activeChallenge={null}
        schedule={null}
        onFlushDraftSave={async () => null}
        onRefreshBundle={async () => {}}
        snapshot={null}
        setSnapshot={() => {}}
        onOpenExplainer={() => {}}
        practiceRequest={{ id: 7, threadId: THREAD.id, questionId: null }}
        onPracticeRequestHandled={onHandled}
      />,
    )

    await waitFor(() => expect(startChallengeMock).toHaveBeenCalledTimes(1))
    expect(startChallengeMock).toHaveBeenCalledWith(
      THREAD.id,
      expect.objectContaining({ mode: 'manual', practiceQuestionId: 'question-24' }),
    )
    expect(startChallengeMock.mock.calls[0][1].promptBody).toBeUndefined()
    await waitFor(() => expect(onHandled).toHaveBeenCalledExactlyOnceWith(7))
  })

  it('saves the chosen self-assessment with the answer, not as a verdict', async () => {
    submitChallengeMock.mockResolvedValue(boundSubmission())
    render(<Harness />)
    const group = screen.getByRole('group', { name: '冻结选项' })
    fireEvent.click(within(group).getByRole('checkbox', { name: /A\./ }))
    fireEvent.click(screen.getByRole('radio', { name: '记得' }))
    fireEvent.click(screen.getByRole('button', { name: '保存本次作答' }))

    await waitFor(() => expect(submitChallengeMock).toHaveBeenCalledTimes(1))
    expect(submitChallengeMock.mock.calls[0][2]).toMatchObject({
      selfAssessment: 'understood',
    })
  })

  it('shows self-assessment apart from the model commentary and formal verdict', async () => {
    const base = boundSubmission().submission
    const modelFeedback = {
      id: 'feedback-24',
      responseId: base.response.id,
      sourceType: 'model_inference' as const,
      verdict: null,
      body: '模型要点：先按掩码分块，再判断同网。',
      modelRef: 'stub-model',
      producedAt: '2026-11-18T05:02:00Z',
      createdAt: '2026-11-18T05:02:00Z',
      mastery: null,
      capabilityConclusion: null,
    }
    const snapshot: ChallengeSnapshot = {
      promptBody: BOUND_CHALLENGE.promptBody,
      submission: {
        ...base,
        response: {
          ...base.response,
          selfAssessment: 'understood',
          selfAssessmentSource: 'user_report',
        },
      },
      feedback: modelFeedback,
    }
    render(<Harness initialSnapshot={snapshot} />)

    expect(await screen.findByTestId('challenge-facts-self-assessment')).toHaveTextContent(
      '我的自评（用户自报）：记得',
    )
    expect(screen.getByText('模型要点：先按掩码分块，再判断同网。')).toBeInTheDocument()
    expect(screen.getByText('这道题独立通过')).toBeInTheDocument()
  })

  it('labels a legacy model-inferred self-assessment by its source in the heading', async () => {
    const base = boundSubmission().submission
    const snapshot: ChallengeSnapshot = {
      promptBody: BOUND_CHALLENGE.promptBody,
      submission: {
        ...base,
        response: {
          ...base.response,
          selfAssessment: 'partial',
          selfAssessmentSource: 'model_inference',
        },
      },
      feedback: null,
    }
    render(<Harness initialSnapshot={snapshot} />)

    expect(
      await screen.findByText('其它来源自评（模型推断，仅记录，不是判定）'),
    ).toBeInTheDocument()
    expect(screen.getByTestId('challenge-facts-self-assessment')).toHaveTextContent(
      '其它来源自评（模型推断）：部分记得',
    )
  })

  it('starts a bound challenge from the unit question list by id only', async () => {
    const candidates: ThreadPracticeQuestionsResponse = {
      threadId: THREAD.id,
      learningUnitId: 'unit-subnet',
      sourceStatus: 'ready',
      reason: null,
      questions: [
        {
          questionId: 'question-24',
          stem: '两台主机的网络地址分别是？',
          questionType: 'multiple_choice',
          interactionMode: 'multiple_choice',
          options: [{ key: 'A', text: '192.168.1.0' }],
          judgeable: true,
          reason: null,
        },
      ],
    }
    listCandidatesMock.mockResolvedValue(candidates)
    startChallengeMock.mockResolvedValue({
      status: 'applied',
      challenge: BOUND_CHALLENGE,
      thread: THREAD,
    })

    render(
      <ThreadChallengeSection
        thread={THREAD}
        activeChallenge={null}
        schedule={null}
        onFlushDraftSave={async () => null}
        onRefreshBundle={async () => {}}
        snapshot={null}
        setSnapshot={() => {}}
        onOpenExplainer={() => {}}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: '用本单元标准题检验' }))
    expect(await screen.findByText('两台主机的网络地址分别是？')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '用这道题' }))

    await waitFor(() => {
      expect(startChallengeMock).toHaveBeenCalledWith(
        THREAD.id,
        expect.objectContaining({
          mode: 'manual',
          practiceQuestionId: 'question-24',
        }),
      )
    })
    const payload = startChallengeMock.mock.calls[0][1]
    expect(payload.promptBody).toBeUndefined()
    expect(JSON.stringify(payload)).not.toContain('correct')
  })

  it('submits free-text answer on Ctrl+Enter and ignores IME composition', async () => {
    submitChallengeMock.mockResolvedValue(boundSubmission())
    const textChallenge: StudyThreadChallenge = {
      ...BOUND_CHALLENGE,
      practiceQuestionId: null,
      practiceChoice: null,
    }
    render(
      <ThreadChallengeSection
        thread={THREAD}
        activeChallenge={textChallenge}
        schedule={null}
        onFlushDraftSave={async () => null}
        onRefreshBundle={async () => {}}
        snapshot={null}
        setSnapshot={() => {}}
        onOpenExplainer={() => {}}
      />,
    )

    const textarea = screen.getByLabelText('独立作答')
    fireEvent.change(textarea, { target: { value: '我的独立回答' } })
    fireEvent.keyDown(textarea, { key: 'Enter', ctrlKey: true, isComposing: true })
    expect(submitChallengeMock).not.toHaveBeenCalled()

    fireEvent.keyDown(textarea, { key: 'Enter', ctrlKey: true, isComposing: false })
    await waitFor(() => expect(submitChallengeMock).toHaveBeenCalledTimes(1))
  })
})
