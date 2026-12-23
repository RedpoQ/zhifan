import { useEffect, useState } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  listThreadPracticeQuestions,
  requestThreadChallengeFeedback,
  startThreadChallenge,
  StudyThreadApiError,
  submitThreadChallenge,
  type RequestFeedbackResult,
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
import type { ModelUnavailableReason } from '@/lib/model-guidance'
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

type SnapshotProbe = { current: ChallengeSnapshot | null }

function Harness({
  initialSnapshot = null,
  activeChallenge,
  onSnapshot,
  modelBlockedReason = null,
  modelCapabilityLoading = false,
}: {
  initialSnapshot?: ChallengeSnapshot | null
  activeChallenge?: StudyThreadChallenge | null
  onSnapshot?: (snapshot: ChallengeSnapshot | null) => void
  modelBlockedReason?: ModelUnavailableReason | null
  modelCapabilityLoading?: boolean
}) {
  const [snapshot, setSnapshot] = useState<ChallengeSnapshot | null>(initialSnapshot)
  useEffect(() => {
    onSnapshot?.(snapshot)
  }, [onSnapshot, snapshot])
  return (
    <ThreadChallengeSection
      thread={THREAD}
      activeChallenge={activeChallenge !== undefined ? activeChallenge : initialSnapshot ? null : BOUND_CHALLENGE}
      schedule={null}
      onFlushDraftSave={async () => null}
      onRefreshBundle={async () => {}}
      snapshot={snapshot}
      setSnapshot={setSnapshot}
      onOpenExplainer={() => {}}
      modelBlockedReason={modelBlockedReason}
      modelCapabilityLoading={modelCapabilityLoading}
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
    expect(screen.getByRole('button', { name: '查看解析图解' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '在中央查看校验图解' })).not.toBeInTheDocument()
    const disclosure = screen.getByTestId('challenge-advanced-disclosure')
    expect(disclosure).not.toHaveAttribute('open')
    expect(disclosure).toHaveTextContent('换题 / 进阶检验')
    expect(disclosure).toHaveTextContent('复查排期：未排期')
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

    expect(screen.getByText('我的自评（仅自我记录，不是判定）')).toBeInTheDocument()
    expect(await screen.findByTestId('challenge-facts-self-assessment')).toHaveTextContent(/^记得$/)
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

const TRANSFER_ID = 'question-transfer-abc'
const TRANSFER_PROMPT = '换成 /26，192.168.1.62 与 192.168.1.65 的网络地址各是什么？'
const CORRECTION_BODY = [
  '错因：把 /24 的块大小当成 256，漏了主机位边界。',
  '纠正：先算块大小 2^(32-24)=256，再从 0 起分段。',
  `迁移题（同知识点、新情境，作答后自动判定）：${TRANSFER_PROMPT}`,
  `迁移题题目标识：${TRANSFER_ID}`,
].join('\n')

function wrongBoundSubmission(): SubmitChallengeResult {
  const result = boundSubmission()
  return {
    ...result,
    submission: {
      ...result.submission,
      formalJudgement: {
        ...result.submission.formalJudgement,
        result: 'wrong',
        capabilityStatus: 'not_yet',
      },
    },
  }
}

function correctionFeedback(): RequestFeedbackResult {
  const base = boundSubmission().submission
  return {
    status: 'applied',
    feedback: {
      id: 'feedback-correction',
      responseId: base.response.id,
      sourceType: 'model_inference',
      verdict: null,
      body: CORRECTION_BODY,
      modelRef: 'stub-model',
      producedAt: '2026-11-18T05:02:00Z',
      createdAt: '2026-11-18T05:02:00Z',
      mastery: null,
      capabilityConclusion: null,
    },
    transferQuestionId: TRANSFER_ID,
  }
}

function wrongCorrectionSnapshot(): ChallengeSnapshot {
  const base = wrongBoundSubmission().submission
  return {
    promptBody: BOUND_CHALLENGE.promptBody,
    submission: base,
    feedback: correctionFeedback().feedback,
  }
}

const TRANSFER_CHALLENGE: StudyThreadChallenge = {
  id: 'challenge-transfer',
  threadId: THREAD.id,
  reviewSessionId: BOUND_CHALLENGE.reviewSessionId,
  promptId: 'prompt-transfer',
  promptBody: TRANSFER_PROMPT,
  interaction: 'choice',
  origin: 'model',
  mode: 'manual',
  state: 'active',
  targetSource: null,
  practiceQuestionId: TRANSFER_ID,
  practiceChoice: {
    interactionMode: 'single_choice',
    options: [
      { key: 'A', text: '192.168.1.0 与 192.168.1.64' },
      { key: 'B', text: '192.168.0.0 与 192.168.0.64' },
    ],
  },
  createdAt: '2026-11-18T05:03:00Z',
  updatedAt: '2026-11-18T05:03:00Z',
}

function transferSubmission(): SubmitChallengeResult {
  const base = boundSubmission()
  const response = {
    ...base.submission.response,
    id: 'response-transfer',
    promptId: TRANSFER_CHALLENGE.promptId,
    body: 'A',
  }
  return {
    ...base,
    submission: {
      ...base.submission,
      promptId: TRANSFER_CHALLENGE.promptId,
      response,
      formalJudgement: {
        ...base.submission.formalJudgement,
        result: 'correct',
        source: 'app_judged',
      },
      practiceChoice: TRANSFER_CHALLENGE.practiceChoice,
      selectedOptionKeys: ['A'],
    },
  }
}

describe('ThreadChallengeSection 错因、纠正与迁移题（#709）', () => {
  it('shows cause, correction and transfer after one wrong answer without rewriting the answer', async () => {
    submitChallengeMock.mockResolvedValue(wrongBoundSubmission())
    feedbackMock.mockResolvedValue(correctionFeedback())
    render(<Harness />)

    fireEvent.click(within(screen.getByRole('group', { name: '冻结选项' })).getByRole('checkbox', { name: /A\./ }))
    fireEvent.click(screen.getByRole('button', { name: '保存本次作答' }))

    expect(await screen.findByText('作答已保存')).toBeInTheDocument()
    expect(screen.getByTestId('challenge-facts-judgement')).toHaveAttribute('data-tone', 'wrong')
    expect(screen.getAllByText(/192\.168\.1\.0/).length).toBeGreaterThan(0)

    fireEvent.click(screen.getByRole('button', { name: '生成错因与纠正' }))
    const correction = await screen.findByTestId('challenge-correction')
    expect(correction).toHaveTextContent('错因：把 /24 的块大小当成 256，漏了主机位边界。')
    expect(correction).toHaveTextContent('纠正：先算块大小 2^(32-24)=256，再从 0 起分段。')
    expect(screen.getByTestId('challenge-transfer-prompt')).toHaveTextContent(TRANSFER_PROMPT)
    expect(screen.queryByText('模型点评（仅供参考，错因推测待确认）')).not.toBeInTheDocument()
    // The saved answer and its formal verdict stay as submitted.
    expect(screen.getByTestId('challenge-facts-judgement')).toHaveAttribute('data-tone', 'wrong')
    expect(screen.getAllByText(/192\.168\.2\.0/).length).toBeGreaterThan(0)
  })

  it('answers the transfer question through the existing bound-question path and shows its verdict', async () => {
    startChallengeMock.mockResolvedValue({
      status: 'applied',
      challenge: TRANSFER_CHALLENGE,
      thread: THREAD,
    })
    submitChallengeMock.mockResolvedValue(transferSubmission())

    function TransferHarness() {
      const [snapshot, setSnapshot] = useState<ChallengeSnapshot | null>(wrongCorrectionSnapshot())
      const [active, setActive] = useState<StudyThreadChallenge | null>(null)
      return (
        <ThreadChallengeSection
          thread={THREAD}
          activeChallenge={active}
          schedule={null}
          onFlushDraftSave={async () => null}
          onRefreshBundle={async () => {
            setActive(TRANSFER_CHALLENGE)
          }}
          snapshot={snapshot}
          setSnapshot={setSnapshot}
          onOpenExplainer={() => {}}
        />
      )
    }

    render(<TransferHarness />)
    fireEvent.click(await screen.findByRole('button', { name: '做这道迁移题' }))

    await waitFor(() => {
      expect(startChallengeMock).toHaveBeenCalledWith(
        THREAD.id,
        expect.objectContaining({ mode: 'manual', practiceQuestionId: TRANSFER_ID }),
      )
    })
    const startPayload = startChallengeMock.mock.calls[0][1]
    expect(startPayload.promptBody).toBeUndefined()
    expect(JSON.stringify(startPayload)).not.toContain('correct')

    const options = await screen.findByRole('group', { name: '冻结选项' })
    expect(within(options).getAllByRole('radio')).toHaveLength(2)
    // The new active transfer question no longer shows the previous wrong-answer snapshot.
    expect(screen.queryByTestId('challenge-correction')).not.toBeInTheDocument()
    expect(screen.queryByText('作答已保存')).not.toBeInTheDocument()
    expect(screen.queryByText(/192\.168\.2\.0/)).not.toBeInTheDocument()
    fireEvent.click(within(options).getByRole('radio', { name: /A\./ }))
    fireEvent.click(screen.getByRole('button', { name: '保存本次作答' }))

    await waitFor(() => {
      expect(submitChallengeMock).toHaveBeenCalledWith(
        THREAD.id,
        TRANSFER_CHALLENGE.promptId,
        expect.objectContaining({ selectedOptionKeys: ['A'] }),
      )
    })
    const submitPayload = submitChallengeMock.mock.calls[0][2]
    expect(submitPayload.answerText).toBeUndefined()
    expect(JSON.stringify(submitPayload)).not.toContain('correct')

    expect(await screen.findByText('作答已保存')).toBeInTheDocument()
    expect(screen.getByTestId('challenge-facts-judgement')).toHaveTextContent('这道题独立通过')
    expect(screen.getByTestId('challenge-facts-judgement')).toHaveAttribute('data-tone', 'correct')
  })

  it('fails explicitly when no model is configured and invents no fake correction', async () => {
    submitChallengeMock.mockResolvedValue(wrongBoundSubmission())
    feedbackMock.mockRejectedValue(
      new StudyThreadApiError('还没有可用的模型，请先在设置中配置。', 'MODEL_NOT_CONFIGURED', 503),
    )
    const probe: SnapshotProbe = { current: null }
    render(<Harness onSnapshot={(next) => { probe.current = next }} />)

    fireEvent.click(within(screen.getByRole('group', { name: '冻结选项' })).getByRole('checkbox', { name: /A\./ }))
    fireEvent.click(screen.getByRole('button', { name: '保存本次作答' }))
    expect(await screen.findByText('作答已保存')).toBeInTheDocument()
    await waitFor(() => expect(probe.current).not.toBeNull())
    const saved = probe.current
    expect(saved).not.toBeNull()
    expect(saved?.feedback).toBeNull()
    expect(saved?.submission.response.feedbacks).toHaveLength(0)

    fireEvent.click(screen.getByRole('button', { name: '生成错因与纠正' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('还没有可用的模型，请先在设置中配置。')
    expect(feedbackMock).toHaveBeenCalledTimes(1)
    expect(probe.current).toBe(saved)
    expect(probe.current?.feedback).toBeNull()
    expect(probe.current?.submission.response.feedbacks).toHaveLength(0)
    expect(probe.current?.submission.response.body).toBe(saved?.submission.response.body)
    const commentary = screen.getByText('模型点评（仅供参考，错因推测待确认）').parentElement
    expect(commentary).toHaveTextContent('暂无模型点评。')
    expect(commentary).not.toHaveTextContent('错因：')
    expect(commentary).not.toHaveTextContent('纠正：')
    expect(screen.queryByTestId('challenge-correction')).not.toBeInTheDocument()
    expect(screen.queryByTestId('challenge-correction-cause')).not.toBeInTheDocument()
    expect(screen.queryByTestId('challenge-transfer-start')).not.toBeInTheDocument()
    expect(screen.getByTestId('challenge-facts-judgement')).toHaveAttribute('data-tone', 'wrong')
    expect(screen.getAllByText(/192\.168\.2\.0/).length).toBeGreaterThan(0)
  })

  it('shows the correction validation rejection with a retry and keeps the saved answer', async () => {
    submitChallengeMock.mockResolvedValue(wrongBoundSubmission())
    const message = '模型返回的错因与纠正未通过校验，没有保存；已保存的作答不受影响，可稍后重试。'
    feedbackMock.mockRejectedValue(
      new StudyThreadApiError(message, 'MODEL_COMMENTARY_FAILED', 503),
    )
    const probe: SnapshotProbe = { current: null }
    render(<Harness onSnapshot={(next) => { probe.current = next }} />)

    fireEvent.click(within(screen.getByRole('group', { name: '冻结选项' })).getByRole('checkbox', { name: /A\./ }))
    fireEvent.click(screen.getByRole('button', { name: '保存本次作答' }))
    expect(await screen.findByText('作答已保存')).toBeInTheDocument()
    await waitFor(() => expect(probe.current).not.toBeNull())
    const saved = probe.current

    fireEvent.click(screen.getByRole('button', { name: '生成错因与纠正' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(message)
    expect(screen.getByRole('button', { name: '重试错因与纠正' })).toBeEnabled()
    expect(probe.current?.feedback).toBeNull()
    expect(probe.current?.submission.response.feedbacks).toHaveLength(0)
    expect(probe.current?.submission.response.body).toBe(saved?.submission.response.body)
    expect(screen.queryByTestId('challenge-correction')).not.toBeInTheDocument()
    expect(screen.getByTestId('challenge-facts-judgement')).toHaveAttribute('data-tone', 'wrong')
  })

  it('keeps the saved history when a feedback request is refused', async () => {
    submitChallengeMock.mockResolvedValue(wrongBoundSubmission())
    feedbackMock.mockRejectedValue(
      new StudyThreadApiError('这条作答的点评正在生成，请稍候再读取。', 'IDEMPOTENCY_CONFLICT', 409),
    )
    const probe: SnapshotProbe = { current: null }
    render(<Harness onSnapshot={(next) => { probe.current = next }} />)

    fireEvent.click(within(screen.getByRole('group', { name: '冻结选项' })).getByRole('checkbox', { name: /A\./ }))
    fireEvent.click(screen.getByRole('button', { name: '保存本次作答' }))
    expect(await screen.findByText('作答已保存')).toBeInTheDocument()
    await waitFor(() => expect(probe.current).not.toBeNull())
    const saved = probe.current
    expect(saved?.feedback).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '生成错因与纠正' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('这条作答的点评正在生成，请稍候再读取。')
    expect(probe.current).toBe(saved)
    expect(probe.current?.feedback).toBeNull()
    expect(probe.current?.submission.response.feedbacks).toHaveLength(0)
    expect(probe.current?.submission.response.body).toBe(saved?.submission.response.body)
    expect(screen.getByText('模型点评（仅供参考，错因推测待确认）').parentElement).toHaveTextContent(
      '暂无模型点评。',
    )
    expect(screen.queryByTestId('challenge-correction')).not.toBeInTheDocument()
    expect(screen.getByTestId('challenge-facts-judgement')).toHaveTextContent('答错')
    expect(screen.getAllByText(/192\.168\.1\.0/).length).toBeGreaterThan(0)
  })

  it('keeps an existing correction and the saved answer untouched when a new submission is refused with a conflict', async () => {
    const existing = wrongCorrectionSnapshot()
    submitChallengeMock.mockRejectedValue(
      new StudyThreadApiError('这条作答与已有记录冲突，未重复判定。', 'IDEMPOTENCY_CONFLICT', 409),
    )
    const probe: SnapshotProbe = { current: null }
    const { rerender } = render(
      <Harness initialSnapshot={existing} activeChallenge={TRANSFER_CHALLENGE} onSnapshot={(next) => { probe.current = next }} />,
    )

    // The active transfer question hides the previous question snapshot, while
    // the saved history stays in state untouched.
    expect(await screen.findByText(TRANSFER_PROMPT)).toBeInTheDocument()
    expect(screen.queryByTestId('challenge-correction')).not.toBeInTheDocument()
    expect(screen.queryByTestId('challenge-facts-judgement')).not.toBeInTheDocument()
    expect(screen.queryByText(/192\.168\.2\.0/)).not.toBeInTheDocument()
    await waitFor(() => expect(probe.current).toBe(existing))

    const options = screen.getByRole('group', { name: '冻结选项' })
    fireEvent.click(within(options).getByRole('radio', { name: /A\./ }))
    fireEvent.click(screen.getByRole('button', { name: '保存本次作答' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('这条作答与已有记录冲突，未重复判定。')
    expect(probe.current).toBe(existing)
    expect(probe.current?.feedback).toBe(existing.feedback)
    expect(probe.current?.submission.response.feedbacks).toHaveLength(0)
    expect(probe.current?.submission.response.body).toBe(existing.submission.response.body)
    expect(screen.queryByTestId('challenge-correction')).not.toBeInTheDocument()

    // Once no challenge is active, the historical snapshot is still readable unchanged.
    rerender(<Harness initialSnapshot={existing} activeChallenge={null} onSnapshot={(next) => { probe.current = next }} />)
    expect(await screen.findByTestId('challenge-correction')).toHaveTextContent(
      '错因：把 /24 的块大小当成 256，漏了主机位边界。',
    )
    expect(screen.getByTestId('challenge-correction')).toHaveTextContent(
      '纠正：先算块大小 2^(32-24)=256，再从 0 起分段。',
    )
    expect(screen.getByTestId('challenge-transfer-prompt')).toHaveTextContent(TRANSFER_PROMPT)
    expect(screen.queryByText('模型点评（仅供参考，错因推测待确认）')).not.toBeInTheDocument()
    expect(screen.getByTestId('challenge-facts-judgement')).toHaveTextContent('答错')
    expect(screen.getAllByText(/192\.168\.2\.0/).length).toBeGreaterThan(0)
  })

  it('keeps a lightweight reroll button visible while a challenge is open before submitting', async () => {
    const onRefreshBundle = vi.fn().mockResolvedValue(undefined)
    startChallengeMock.mockResolvedValue({
      status: 'applied',
      challenge: {
        ...BOUND_CHALLENGE,
        promptId: 'prompt-reroll-2',
        promptBody: '新生成的演练题面',
      },
      thread: THREAD,
    })

    render(
      <ThreadChallengeSection
        thread={THREAD}
        activeChallenge={{
          ...BOUND_CHALLENGE,
          promptId: 'prompt-open-1',
          promptBody: '当前演练题面',
          mode: 'new_condition',
          practiceQuestionId: null,
          practiceChoice: null,
        }}
        schedule={null}
        onFlushDraftSave={vi.fn().mockResolvedValue(null)}
        onRefreshBundle={onRefreshBundle}
        snapshot={null}
        setSnapshot={vi.fn()}
        onOpenExplainer={vi.fn()}
      />,
    )

    const reroll = screen.getByTestId('challenge-reroll-button')
    expect(reroll).toHaveTextContent('换一题')
    fireEvent.click(reroll)

    await waitFor(() => expect(startChallengeMock).toHaveBeenCalledTimes(1))
    expect(startChallengeMock).toHaveBeenCalledWith(
      THREAD.id,
      expect.objectContaining({
        expectedThreadRevision: THREAD.revision,
        mode: 'new_condition',
      }),
    )
    expect(onRefreshBundle).toHaveBeenCalledTimes(1)
  })
})

describe('ThreadChallengeSection 无模型降级（#946 复审）', () => {
  it('模型明确阻塞时不渲染 AI 出题与换新情境，保留手动和本单元标准题入口', async () => {
    render(<Harness activeChallenge={null} modelBlockedReason="no_profile" />)

    expect(screen.queryByRole('button', { name: 'AI 出题检验' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '换新情境出题' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '手动出题继续' })).toBeEnabled()
    expect(screen.getByRole('button', { name: '用本单元标准题检验' })).toBeEnabled()
  })

  it('模型明确阻塞时手动出题仍发起 mode=manual 请求，不请求模型出题', async () => {
    const manualChallenge: StudyThreadChallenge = {
      ...BOUND_CHALLENGE,
      id: 'challenge-manual-blocked',
      promptId: 'prompt-manual-blocked',
      promptBody: '无模型时的手动演练题',
      interaction: 'text',
      mode: 'manual',
      practiceQuestionId: null,
      practiceChoice: null,
    }
    startChallengeMock.mockResolvedValue({
      status: 'applied',
      challenge: manualChallenge,
      thread: { ...THREAD, revision: 3 },
    })

    render(<Harness activeChallenge={null} modelBlockedReason="no_active_provider" />)
    fireEvent.click(screen.getByRole('button', { name: '手动出题继续' }))
    fireEvent.change(screen.getByLabelText('手动题面（无模型时同样可保存演练记录）'), {
      target: { value: '只靠本地也能演练的题面' },
    })
    fireEvent.click(screen.getByRole('button', { name: '启动手动演练题' }))

    await waitFor(() => expect(startChallengeMock).toHaveBeenCalledTimes(1))
    expect(startChallengeMock).toHaveBeenCalledWith(
      THREAD.id,
      expect.objectContaining({
        mode: 'manual',
        promptBody: '只靠本地也能演练的题面',
      }),
    )
    expect(
      startChallengeMock.mock.calls.some(([, body]) => body.mode === 'model' || body.mode === 'new_condition'),
    ).toBe(false)
  })

  it('已有作答在模型阻塞时不留下模型点评按钮，仍可查看解析', async () => {
    const snapshot = snapshotFromSaved(savedBoundSubmission())
    expect(snapshot).not.toBeNull()
    render(
      <Harness
        initialSnapshot={snapshot}
        modelBlockedReason="no_credential"
      />,
    )

    expect(await screen.findByText('作答已保存')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '查看解析图解' })).toBeEnabled()
    expect(screen.queryByRole('button', { name: '生成 AI 点评' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '重试模型点评' })).not.toBeInTheDocument()
  })

  it('模型阻塞时已有错题不提供生成错因入口，本地迁移题仍可发起', async () => {
    const wrongSnapshot: ChallengeSnapshot = {
      promptBody: BOUND_CHALLENGE.promptBody,
      submission: wrongBoundSubmission().submission,
      feedback: null,
    }
    const first = render(
      <Harness initialSnapshot={wrongSnapshot} modelBlockedReason="no_credential" />,
    )
    expect(await screen.findByText('作答已保存')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '生成错因与纠正' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '生成 AI 点评' })).not.toBeInTheDocument()
    first.unmount()

    render(
      <Harness initialSnapshot={wrongCorrectionSnapshot()} modelBlockedReason="no_profile" />,
    )
    expect(await screen.findByTestId('challenge-correction')).toHaveTextContent('错因：')
    expect(screen.getByTestId('challenge-transfer-start')).toBeEnabled()
  })

  it('已有进行中的挑战在模型阻塞时不渲染换一题，仍可作答', async () => {
    render(<Harness modelBlockedReason="no_profile" />)

    expect(screen.queryByTestId('challenge-reroll-button')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '保存本次作答' })).toBeInTheDocument()
  })

  it('能力读取中不先渲染可点击的模型出题入口，手动入口仍可用', () => {
    render(<Harness activeChallenge={null} modelCapabilityLoading />)

    expect(screen.queryByRole('button', { name: 'AI 出题检验' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '换新情境出题' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '手动出题继续' })).toBeEnabled()
  })
})

describe('ThreadChallengeSection 资料状态一致性（#1060）', () => {
  it('资料已失效时隐藏可运行的标准题按钮，说明阻断原因并提供重新绑定入口', () => {
    const onBindMaterial = vi.fn()
    render(
      <ThreadChallengeSection
        thread={THREAD}
        sourceState={{
          status: 'missing',
          source: THREAD.sourceRef,
          detail: 'document_not_found',
        }}
        activeChallenge={null}
        schedule={null}
        onFlushDraftSave={async () => null}
        onRefreshBundle={async () => {}}
        snapshot={null}
        setSnapshot={() => {}}
        onOpenExplainer={() => {}}
        onBindMaterial={onBindMaterial}
      />,
    )

    expect(screen.queryByRole('button', { name: '用本单元标准题检验' })).not.toBeInTheDocument()
    expect(screen.getByTestId('challenge-standard-question-blocked')).toHaveTextContent(
      '当前绑定的资料已失效',
    )
    expect(screen.getByRole('button', { name: '手动出题继续' })).toBeEnabled()

    fireEvent.click(screen.getByRole('button', { name: '重新绑定资料' }))
    expect(onBindMaterial).toHaveBeenCalledOnce()
  })

  it('自由课题说明标准题需绑定资料但不阻塞手动与 AI 出题', () => {
    const onBindMaterial = vi.fn()
    render(
      <ThreadChallengeSection
        thread={{ ...THREAD, sourceRef: null }}
        sourceState={{ status: 'none', source: null, detail: null }}
        activeChallenge={null}
        schedule={null}
        onFlushDraftSave={async () => null}
        onRefreshBundle={async () => {}}
        snapshot={null}
        setSnapshot={() => {}}
        onOpenExplainer={() => {}}
        onBindMaterial={onBindMaterial}
      />,
    )

    expect(screen.queryByRole('button', { name: '用本单元标准题检验' })).not.toBeInTheDocument()
    expect(screen.getByTestId('challenge-standard-question-hint')).toHaveTextContent(
      '自由课题仍可直接手动出题或让 AI 出题',
    )
    expect(screen.getByRole('button', { name: 'AI 出题检验' })).toBeEnabled()
    expect(screen.getByRole('button', { name: '手动出题继续' })).toBeEnabled()

    fireEvent.click(screen.getByRole('button', { name: '去绑定资料' }))
    expect(onBindMaterial).toHaveBeenCalledOnce()
  })
})
