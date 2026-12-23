import { beforeEach, describe, expect, it, vi } from 'vitest'

import { type Transport } from '@/lib/transport'

const sendMock = vi.fn<Transport['send']>()

vi.mock('@/lib/transport', () => ({
  getTransport: () => ({ send: sendMock }),
}))
import {
  appendThreadCheckpoint,
  correctKeysOf,
  returnThreadToMainline,
  resetStudyThreadBootstrapForTests,
  shelveThreadQuestion,
  wrapUpThread,
  createStudyThread,
  getStudyThreadBundle,
  getThreadChallengeSubmission,
  isStudyThreadCode,
  listStudyThreads,
  requestThreadChallengeFeedback,
  selectedKeysOf,
  startThreadChallenge,
  StudyThreadApiError,
  submitPracticePackItem,
  submitThreadChallenge,
  updateStudyThread,
  type StudyThreadBundle,
  type SubmitPracticePackItemResult,
} from './study-threads'

const BUNDLE_FIXTURE: StudyThreadBundle = {
  thread: {
    id: 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3',
    title: '周五实验报告汇报',
    problemStatement: '向同事说明图表结果及其证据边界',
    checkpointSummary: '已修正因果表述',
    nextAction: '换图 3 独立解释',
    revision: 3,
    sourceRef: null,
    noteId: 'note-5c19747c0201496082482b17937b806a',
    conversationId: 'conversation-9b445780b0374f639c082018923a681f',
    reviewSessionId: 'review-session-abaae2eca4d74097999db022804b8b9a',
    objectiveVersionId: null,
    createdAt: '2026-11-18T03:37:49+00:00',
    updatedAt: '2026-11-18T03:37:49+00:00',
  },
  artifactNoteState: {
    status: 'ready',
    note: {
      id: 'note-5c19747c0201496082482b17937b806a',
      title: '周五实验报告汇报',
      bodyMarkdown: '图 2 显示 A 与 B 相关。单凭此图无法得出因果结论。',
      revision: 2,
      createdAt: '2026-11-18T03:37:49+00:00',
      updatedAt: '2026-11-18T03:37:49+00:00',
      deletedAt: null,
      folderId: null,
    },
  },
  sourceState: {
    status: 'none',
    source: null,
    detail: null,
  },
  checkpoints: [
    {
      id: 'thread-checkpoint-0a3e35ce57d74e3ea3375d7454d350ca',
      threadId: 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3',
      sequence: 1,
      entryKind: 'correction',
      learnerQuote: 'A 导致 B。',
      source: null,
      evidenceQuote: '报告记录的是观察结果。',
      checkpointSummary: '已修正因果表述',
      nextAction: '换图 3 独立解释',
      noteId: 'note-5c19747c0201496082482b17937b806a',
      noteRevision: 2,
      reviewSessionId: null,
      promptId: null,
      responseId: null,
      createdAt: '2026-11-18T03:37:49+00:00',
    },
  ],
  latestSubmission: null,
  activeChallenge: {
    id: 'thread-challenge-edfe55957c9c4c1294859cad632a92ce',
    threadId: 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3',
    reviewSessionId: 'review-session-abaae2eca4d74097999db022804b8b9a',
    promptId: 'review-prompt-ce9f49db6c284ec1897d76b14310fe68',
    promptBody: '图 3 显示两个变量随时间同向变化。你会怎样向同事说明这张图的证据边界？',
    interaction: 'text',
    origin: 'user',
    mode: 'manual',
    state: 'active',
    targetSource: null,
    createdAt: '2026-11-18T03:37:49+00:00',
    updatedAt: '2026-11-18T03:37:49+00:00',
  },
  schedule: null,
}

const BOOTSTRAP_FIXTURE = {
  threadId: BUNDLE_FIXTURE.thread.id,
  threadRevision: BUNDLE_FIXTURE.thread.revision,
  projectionVersion: 'learning_workspace_projection_v1',
  workspaceRevision: BUNDLE_FIXTURE.thread.revision,
  workspaceStamp: 'sha256:fixture',
  bundle: BUNDLE_FIXTURE,
  workspaceProjection: {
    projectionVersion: 'learning_workspace_projection_v1',
    revision: BUNDLE_FIXTURE.thread.revision,
    stamp: 'sha256:fixture',
  },
  sourceRecovery: {
    threadId: BUNDLE_FIXTURE.thread.id,
    source: null,
    oldReference: {},
    currentVersion: null,
    candidates: [],
  },
  practicePack: {
    threadId: BUNDLE_FIXTURE.thread.id,
    unitId: null,
    objectiveVersionId: null,
    status: 'missing',
    pack: null,
    reason: 'thread_has_no_source_unit',
    submissions: {},
  },
  practiceQuestions: {
    threadId: BUNDLE_FIXTURE.thread.id,
    learningUnitId: null,
    sourceStatus: 'none',
    reason: 'thread_has_no_source_unit',
    questions: [],
  },
  explainer: { status: 'missing', modelAvailable: true },
  sourceReading: null,
  release: null,
  objective: null,
}

describe('study-threads client', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    resetStudyThreadBootstrapForTests()
  })

  it('decodes the IPC StudyThreadBundle fixture shape verbatim', async () => {
    sendMock.mockResolvedValue({
      status: 200,
      contentType: 'application/json',
      text: JSON.stringify(BOOTSTRAP_FIXTURE),
    })

    const bundle = await getStudyThreadBundle(BUNDLE_FIXTURE.thread.id, { checkpointLimit: 20 })

    expect(sendMock).toHaveBeenCalledWith(
      expect.objectContaining({
        method: 'GET',
        path: `/api/study-threads/${BUNDLE_FIXTURE.thread.id}/bootstrap`,
        query: { checkpoint_limit: '20', thread_limit: '20' },
      }),
    )
    expect(bundle.thread.conversationId).toBe(BUNDLE_FIXTURE.thread.conversationId)
    expect(bundle.artifactNoteState.status).toBe('ready')
    expect(bundle.activeChallenge?.promptId).toBe(BUNDLE_FIXTURE.activeChallenge?.promptId)
  })

  it('reads one saved answer back by prompt id (same snapshot the bundle carries)', async () => {
    const challenge = BUNDLE_FIXTURE.activeChallenge!
    const saved = {
      threadId: BUNDLE_FIXTURE.thread.id,
      challengeId: challenge.id,
      reviewSessionId: challenge.reviewSessionId,
      promptId: challenge.promptId,
      promptBody: challenge.promptBody,
      interaction: 'text',
      challengeState: 'submitted',
      submittedAt: '2026-11-18T05:00:00+00:00',
      response: {
        id: 'response-1',
        sessionId: challenge.reviewSessionId,
        promptId: challenge.promptId,
        body: '观察相关不等于因果。',
        selfAssessment: null,
        selfAssessmentSource: null,
        sourceType: 'user_report' as const,
        hintUsed: false,
        occurredAt: '2026-11-18T05:00:00+00:00',
        observationId: null,
        createdAt: '2026-11-18T05:00:00+00:00',
        feedbacks: [],
        verification: null,
        capabilityConclusion: null,
      },
      answerText: '观察相关不等于因果。',
      responseId: 'response-1',
      hintUsed: false,
      hints: [],
      formalJudgement: {
        result: 'unknown',
        source: 'not_judged',
        reason: 'no_frozen_rubric',
        capabilityStatus: 'unverified',
      },
      feedbacks: [],
    }
    sendMock.mockResolvedValue({
      status: 200,
      contentType: 'application/json',
      text: JSON.stringify(saved),
    })

    const submission = await getThreadChallengeSubmission(
      BUNDLE_FIXTURE.thread.id,
      BUNDLE_FIXTURE.activeChallenge!.promptId,
    )

    expect(sendMock).toHaveBeenCalledWith(
      expect.objectContaining({
        method: 'GET',
        path: `/api/study-threads/${BUNDLE_FIXTURE.thread.id}/challenges/${BUNDLE_FIXTURE.activeChallenge!.promptId}`,
      }),
    )
    expect(submission.answerText).toBe(saved.answerText)
    expect(submission.formalJudgement.source).toBe(saved.formalJudgement.source)
  })

  it('calls list, create, update, checkpoints, challenges, submit, and feedback with exact routes', async () => {
    sendMock.mockResolvedValue({
      status: 200,
      contentType: 'application/json',
      text: JSON.stringify({ threads: [], nextCursor: null }),
    })
    await listStudyThreads({ limit: 10, cursor: 'abc' })
    expect(sendMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        method: 'GET',
        path: '/api/study-threads',
        query: { limit: '10', cursor: 'abc' },
      }),
    )

    sendMock.mockResolvedValue({
      status: 201,
      contentType: 'application/json',
      text: JSON.stringify({ status: 'applied', bundle: BUNDLE_FIXTURE }),
    })
    await createStudyThread({
      idempotencyKey: 'k1',
      problemStatement: '向同事说明图表结果及其证据边界',
    })
    expect(sendMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        method: 'POST',
        path: '/api/study-threads',
      }),
    )

    await updateStudyThread('t1', {
      idempotencyKey: 'k2',
      expectedThreadRevision: 1,
      nextAction: '下一步',
    })
    expect(sendMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        method: 'PATCH',
        path: '/api/study-threads/t1',
      }),
    )

    await appendThreadCheckpoint('t1', {
      idempotencyKey: 'k3',
      expectedThreadRevision: 2,
      entryKind: 'correction',
      learnerQuote: '原文表述',
      note: { confirmed: true, expectedRevision: 1, appendMarkdown: '修正笔记' },
    })
    expect(sendMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        method: 'POST',
        path: '/api/study-threads/t1/checkpoints',
      }),
    )

    await shelveThreadQuestion('t1', {
      idempotencyKey: 'k-question',
      expectedThreadRevision: 3,
      question: '岔开的疑问',
    })
    expect(sendMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        method: 'POST',
        path: '/api/study-threads/t1/questions',
        json: {
          idempotencyKey: 'k-question',
          expectedThreadRevision: 3,
          question: '岔开的疑问',
        },
      }),
    )

    await returnThreadToMainline('t1', {
      idempotencyKey: 'k-return',
      expectedThreadRevision: 4,
      nextAction: '回主线下一步',
    })
    expect(sendMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        method: 'POST',
        path: '/api/study-threads/t1/return',
        json: {
          idempotencyKey: 'k-return',
          expectedThreadRevision: 4,
          nextAction: '回主线下一步',
        },
      }),
    )

    await wrapUpThread('t1', {
      idempotencyKey: 'k-wrap',
      expectedThreadRevision: 5,
      nextAction: '收尾下一步',
    })
    expect(sendMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        method: 'POST',
        path: '/api/study-threads/t1/wrap-up',
        json: {
          idempotencyKey: 'k-wrap',
          expectedThreadRevision: 5,
          nextAction: '收尾下一步',
        },
      }),
    )

    await startThreadChallenge('t1', {
      idempotencyKey: 'k4',
      expectedThreadRevision: 3,
      mode: 'new_condition',
    })
    expect(sendMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        method: 'POST',
        path: '/api/study-threads/t1/challenges',
      }),
    )

    await submitThreadChallenge('t1', 'p1', {
      idempotencyKey: 'k5',
      answerText: '观察相关不等于因果',
      noteRevision: 2,
    })
    expect(sendMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        method: 'POST',
        path: '/api/study-threads/t1/challenges/p1/submit',
      }),
    )

    await requestThreadChallengeFeedback('t1', 'p1')
    expect(sendMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        method: 'POST',
        path: '/api/study-threads/t1/challenges/p1/feedback',
      }),
    )
  })

  it('maps StudyThreadApiError codes and details from 409/503 responses', async () => {
    sendMock.mockResolvedValue({
      status: 409,
      contentType: 'application/json',
      text: JSON.stringify({
        detail: {
          code: 'REVISION_CONFLICT',
          message: '学习线程已在别处更新，请重新读取后再试。',
          details: { currentRevision: 5 },
        },
      }),
    })

    let caught: unknown
    try {
      await updateStudyThread('t1', {
        idempotencyKey: 'k-conflict',
        expectedThreadRevision: 3,
        title: 'old',
      })
    } catch (error) {
      caught = error
    }

    expect(caught).toBeInstanceOf(StudyThreadApiError)
    expect(isStudyThreadCode(caught, 'REVISION_CONFLICT')).toBe(true)
    expect((caught as StudyThreadApiError).details?.currentRevision).toBe(5)
  })
})

/** A committed pack receipt; overrides are what each read path has to survive. */
function receipt(
  overrides: Partial<SubmitPracticePackItemResult> = {},
): SubmitPracticePackItemResult {
  return {
    status: 'applied',
    itemId: 'item-1',
    questionId: 'question-1',
    unitId: 'unit-1',
    cardId: 'release:unit-1',
    result: 'correct',
    selectedKey: 'A',
    selectedLabel: '甲',
    correctKey: 'A',
    correctLabel: '甲',
    correctExplanation: '箭头从甲指向乙。',
    hintUsed: false,
    wrongOrHint: false,
    ...overrides,
  }
}

describe('practice-pack receipt keys after W4', () => {
  it('reads the full arrays when the receipt carries them (multiple choice)', () => {
    const saved = receipt({ selectedKeys: ['C', 'A'], correctKeys: ['A', 'C'] })

    expect(selectedKeysOf(saved)).toEqual(['C', 'A'])
    expect(correctKeysOf(saved)).toEqual(['A', 'C'])
  })

  it('falls back to the legacy scalar for receipts written before the arrays', () => {
    // Old receipts on disk have no selectedKeys/correctKeys at all: the single key
    // is still the submitted fact, so it must render as a one-key selection.
    const legacy = receipt({ selectedKey: 'false', correctKey: 'false' })
    expect('selectedKeys' in legacy).toBe(false)
    expect(selectedKeysOf(legacy)).toEqual(['false'])
    expect(correctKeysOf(legacy)).toEqual(['false'])
    expect(legacy.judged).toBeUndefined()
  })

  it('prefers an empty array over a stale scalar on a short-answer receipt', () => {
    const short = receipt({
      result: 'unknown',
      selectedKey: '',
      correctKey: '',
      selectedKeys: [],
      correctKeys: [],
      answerText: '因为甲先发生，乙是结果。',
      expectedAnswer: '甲先发生。',
      judged: false,
    })

    expect(selectedKeysOf(short)).toEqual([])
    expect(correctKeysOf(short)).toEqual([])
  })

  it('reads a legacy short-answer receipt with no keys as no selection', () => {
    const legacyShort = receipt({ selectedKey: '', correctKey: '' })

    expect(selectedKeysOf(legacyShort)).toEqual([])
    expect(correctKeysOf(legacyShort)).toEqual([])
  })
})

describe('practice pack submit payload', () => {
  it('sends explicit hintUsed false when not provided and true when shown', async () => {
    sendMock.mockResolvedValue({
      status: 200,
      contentType: 'application/json',
      text: JSON.stringify({ status: 'applied', itemId: 'item-1', hintUsed: false }),
    })
    await submitPracticePackItem('t1', 'item-1', {
      idempotencyKey: 'k-1',
      selectedKey: 'A',
    })
    expect(sendMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        json: { idempotencyKey: 'k-1', selectedKey: 'A', hintUsed: false },
      }),
    )
    await submitPracticePackItem('t1', 'item-1', {
      idempotencyKey: 'k-2',
      selectedKey: 'A',
      hintUsed: true,
    })
    expect(sendMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        json: { idempotencyKey: 'k-2', selectedKey: 'A', hintUsed: true },
      }),
    )
  })
})
