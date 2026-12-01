/**
 * R1-006: guard and idempotency regressions for the extracted study session.
 *
 * These pin the three request-generation guards (`submitRequestIdRef`,
 * `nextRequestIdRef`, `nextQuestionInFlightRef` + the practice-context
 * snapshot) and the review-validation idempotency key. They exist because the
 * extraction diff carried no test change: the 372 existing tests prove the
 * workbench still behaves, but nothing would fail if a guard or the key reuse
 * were quietly removed. Each test below fails if its guard is deleted.
 */
import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as api from '@/lib/api'
import { ContentRevisionSupersededError } from '@/lib/api-errors'
import type {
  AnswerSubmitResponse,
  LearningUnitResponse,
  NextPracticeQuestionResponse,
  QuestionResponse,
  ReviewTaskResponse,
  ReviewValidationQuestion,
  WeaknessItemResponse,
} from '@/lib/api-types'
import { useReviewValidationSession, useStudySession } from '@/lib/use-study-session'
import { resetUnitsPolicyCache } from '@/lib/units-policy'

vi.mock('@/lib/api', () => ({
  generateLearningUnits: vi.fn(),
  generateQuestions: vi.fn(),
  getLearningUnits: vi.fn(),
  getUnitsPolicy: vi.fn(async () => ({ onDemand: false })),
  getNextPracticeQuestion: vi.fn(),
  getQuestions: vi.fn(),
  getReviewTask: vi.fn(),
  getReviewValidationQuestion: vi.fn(),
  getWeaknessDetail: vi.fn(),
  submitAnswer: vi.fn(),
  submitReviewValidation: vi.fn(),
}))

/** A promise the test settles explicitly, so response order is under control. */
function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise
    reject = rejectPromise
  })
  return { promise, resolve, reject }
}

function unit(id: string, title: string): LearningUnitResponse {
  return {
    id,
    documentId: 'doc-1',
    title,
    summary: `${title}的摘要`,
    keyPoints: [`${title}要点`],
    difficulties: [],
    sourceRefs: [{ page: 1, excerpt: `${title}原文`, chunkId: `${id}-chunk` }],
    status: 'active',
  }
}

function question(id: string, learningUnitId: string, stem: string): QuestionResponse {
  return {
    id,
    learningUnitId,
    type: 'concept_recall',
    interactionMode: 'text',
    stem,
    options: [],
    difficulty: null,
  }
}

function nextPractice(
  learningUnitId: string,
  selected: QuestionResponse | null,
  answeredCount: number,
  total: number,
  selectionReason: NextPracticeQuestionResponse['selectionReason'] = 'unseen',
): NextPracticeQuestionResponse {
  return { learningUnitId, question: selected, selectionReason, answeredCount, total }
}

function answerResult(attemptId: string, weaknessItemId: string | null = null): AnswerSubmitResponse {
  return {
    attemptId,
    result: 'wrong',
    missingPoints: ['缺少定义'],
    errorReason: '没有说明定义。',
    weaknessItemId,
    evaluation: {},
    explanation: '',
    sourceRefs: [],
  }
}

const unitA = unit('unit-a', '甲单元')
const unitB = unit('unit-b', '乙单元')
const questionA1 = question('qa-1', 'unit-a', '甲单元第一题')
const questionA2 = question('qa-2', 'unit-a', '甲单元第二题')
const questionB1 = question('qb-1', 'unit-b', '乙单元第一题')
const questionB2 = question('qb-2', 'unit-b', '乙单元第二题')

function mountStudy() {
  return renderHook(() =>
    useStudySession({ documentId: 'doc-1', reviewTaskId: null, requestedUnitId: 'unit-a' }),
  )
}

beforeEach(() => {
  vi.mocked(api.generateLearningUnits).mockReset()
  vi.mocked(api.generateQuestions).mockReset()
  vi.mocked(api.getLearningUnits).mockReset()
  vi.mocked(api.getQuestions).mockReset()
  vi.mocked(api.getNextPracticeQuestion).mockReset()
  vi.mocked(api.getWeaknessDetail).mockReset()
  vi.mocked(api.submitAnswer).mockReset()
  vi.mocked(api.submitReviewValidation).mockReset()
  vi.mocked(api.getReviewTask).mockReset()
  vi.mocked(api.getReviewValidationQuestion).mockReset()
  vi.mocked(api.getUnitsPolicy).mockReset()
  vi.mocked(api.getUnitsPolicy).mockResolvedValue({ onDemand: false })
  resetUnitsPolicyCache()
  window.localStorage.clear()

  vi.mocked(api.getLearningUnits).mockResolvedValue({
    documentId: 'doc-1',
    units: [unitA, unitB],
    total: 2,
  })
  vi.mocked(api.getQuestions).mockImplementation(async (learningUnitId: string) =>
    learningUnitId === 'unit-b'
      ? { learningUnitId, questions: [questionB1, questionB2], total: 2 }
      : { learningUnitId, questions: [questionA1, questionA2], total: 2 },
  )
  vi.mocked(api.getNextPracticeQuestion).mockImplementation(async (learningUnitId: string) =>
    learningUnitId === 'unit-b'
      ? nextPractice(learningUnitId, questionB1, 1, 2)
      : nextPractice(learningUnitId, questionA1, 0, 2),
  )
})

describe('a submit that is still in flight when the unit changes', () => {
  it('never writes its result, error or progress into the new unit', async () => {
    const pendingSubmit = deferred<AnswerSubmitResponse>()
    vi.mocked(api.submitAnswer).mockReturnValueOnce(pendingSubmit.promise)
    vi.mocked(api.getWeaknessDetail).mockResolvedValue({ id: 'weakness-old' } as WeaknessItemResponse)

    const { result } = mountStudy()
    await waitFor(() => expect(result.current.currentQuestion?.id).toBe('qa-1'))

    act(() => result.current.setAnswerDraft('甲单元的答案'))
    await act(async () => { void result.current.submitAnswer() })
    expect(result.current.submitLoading).toBe(true)
    expect(api.submitAnswer).toHaveBeenCalledWith(
      'qa-1', '甲单元的答案', { text: '甲单元的答案' }, undefined, expect.any(String),
    )

    act(() => result.current.selectUnit('unit-b'))
    await waitFor(() => expect(result.current.currentQuestion?.id).toBe('qb-1'))
    expect(result.current.submitLoading).toBe(false)

    // the old answer arrives after the new unit is on screen
    await act(async () => { pendingSubmit.resolve(answerResult('attempt-from-a', 'weakness-old')) })

    expect(result.current.submissionResult).toBeNull()
    expect(result.current.submitError).toBeNull()
    expect(result.current.submittedAnswer).toBe('')
    expect(result.current.submittedWeakness).toBeNull()
    expect(api.getWeaknessDetail).not.toHaveBeenCalled()
    // unit B's own progress (answeredCount 1) is untouched by unit A's submit
    expect(result.current.completedQuestionCount).toBe(1)
    expect(result.current.currentQuestion?.id).toBe('qb-1')
  })
})

describe('a next-question that is still in flight when the unit changes', () => {
  it('never moves the new unit to the old question or progress', async () => {
    const pendingNext = deferred<NextPracticeQuestionResponse>()

    const { result } = mountStudy()
    await waitFor(() => expect(result.current.currentQuestion?.id).toBe('qa-1'))

    vi.mocked(api.getNextPracticeQuestion).mockReturnValueOnce(pendingNext.promise)
    await act(async () => { void result.current.nextQuestion() })
    expect(result.current.nextQuestionLoading).toBe(true)

    act(() => result.current.selectUnit('unit-b'))
    await waitFor(() => expect(result.current.currentQuestion?.id).toBe('qb-1'))
    expect(result.current.questionIndex).toBe(0)
    expect(result.current.completedQuestionCount).toBe(1)

    // the old request answers with a question that only exists in unit A
    await act(async () => { pendingNext.resolve(nextPractice('unit-a', questionA2, 2, 2)) })

    expect(result.current.currentQuestion?.id).toBe('qb-1')
    expect(result.current.questionIndex).toBe(0)
    expect(result.current.completedQuestionCount).toBe(1)
    expect(result.current.nextQuestionLoading).toBe(false)
  })
})

describe('retryAnswer while a submit is in flight', () => {
  it('invalidates the in-flight submit and keeps the retry state', async () => {
    const pendingSubmit = deferred<AnswerSubmitResponse>()
    vi.mocked(api.submitAnswer).mockReturnValueOnce(pendingSubmit.promise)

    const { result } = mountStudy()
    await waitFor(() => expect(result.current.currentQuestion?.id).toBe('qa-1'))

    act(() => result.current.setAnswerDraft('第一次答案'))
    await act(async () => { void result.current.submitAnswer() })
    expect(result.current.submitLoading).toBe(true)

    act(() => result.current.retryAnswer())
    expect(result.current.submitLoading).toBe(false)
    expect(result.current.answerDraft).toBe('')

    await act(async () => { pendingSubmit.resolve(answerResult('stale-attempt')) })

    expect(result.current.submissionResult).toBeNull()
    expect(result.current.submitError).toBeNull()
    expect(result.current.submittedAnswer).toBe('')
    expect(result.current.submitLoading).toBe(false)
    expect(result.current.completedQuestionCount).toBe(0)
  })
})

describe('the next-question guard survives a unit change', () => {
  it('clears the in-flight flag and allows a new request', async () => {
    const pendingNext = deferred<NextPracticeQuestionResponse>()

    const { result } = mountStudy()
    await waitFor(() => expect(result.current.currentQuestion?.id).toBe('qa-1'))

    vi.mocked(api.getNextPracticeQuestion).mockReturnValueOnce(pendingNext.promise)
    await act(async () => { void result.current.nextQuestion() })
    expect(result.current.isNextQuestionInFlight()).toBe(true)

    act(() => result.current.selectUnit('unit-b'))
    await waitFor(() => expect(result.current.currentQuestion?.id).toBe('qb-1'))

    // a leaked flag would keep blocking every later "next question"
    expect(result.current.isNextQuestionInFlight()).toBe(false)
    const callsBefore = vi.mocked(api.getNextPracticeQuestion).mock.calls.length
    await act(async () => { void result.current.nextQuestion() })
    expect(vi.mocked(api.getNextPracticeQuestion).mock.calls.length).toBe(callsBefore + 1)
  })
})

function reviewTask(): ReviewTaskResponse {
  return {
    id: 'review-1',
    weaknessItemId: 'weakness-1',
    documentId: 'doc-1',
    learningUnitId: 'unit-a',
    learningUnitTitle: unitA.title,
    questionId: 'qa-1',
    questionStem: questionA1.stem,
    sourceAttemptId: 'attempt-1',
    actionType: 'review_learning_unit',
    status: 'awaiting_validation',
    concept: '核心概念',
    missingPoint: '缺少核心定义',
    errorReason: '没有说明定义',
    sourceRefs: unitA.sourceRefs,
    createdAt: '2026-07-21T00:00:00Z',
    startedAt: '2026-07-21T00:01:00Z',
    actionCompletedAt: '2026-07-21T00:02:00Z',
    validationAttemptId: null,
    validationCount: 0,
    validationResult: null,
    validatedAt: null,
    validationFeedback: null,
  }
}

function validationQuestion(): ReviewValidationQuestion {
  return {
    reviewTaskId: 'review-1',
    questionId: 'qa-1',
    learningUnitId: 'unit-a',
    type: 'concept_recall',
    interactionMode: 'text',
    stem: questionA1.stem,
    options: [],
    difficulty: null,
  }
}

describe('the review validation idempotency key', () => {
  async function mountValidation() {
    vi.mocked(api.getReviewValidationQuestion).mockResolvedValue(validationQuestion())
    // An uncertain first response: the key must survive so a retry cannot
    // create a second AnswerAttempt.
    vi.mocked(api.submitReviewValidation).mockRejectedValue(new Error('网络中断'))
    return renderHook(() => useReviewValidationSession(reviewTask()))
  }

  function submittedKeys() {
    return vi.mocked(api.submitReviewValidation).mock.calls.map((call) => call[3])
  }

  it('reuses the same key when the same answer is retried', async () => {
    const { result } = await mountValidation()
    await waitFor(() => expect(result.current.question).not.toBeNull())

    act(() => result.current.setAnswerDraft('同一个答案'))
    await act(async () => { await result.current.submit() })
    await act(async () => { await result.current.submit() })

    const keys = submittedKeys()
    expect(keys).toHaveLength(2)
    expect(keys[0]).toEqual(expect.any(String))
    expect(keys[0]).not.toBe('')
    expect(keys[1]).toBe(keys[0])
  })

  it('mints a different key once the answer changes', async () => {
    const { result } = await mountValidation()
    await waitFor(() => expect(result.current.question).not.toBeNull())

    act(() => result.current.setAnswerDraft('第一版答案'))
    await act(async () => { await result.current.submit() })

    act(() => result.current.setAnswerDraft('改过的答案'))
    await act(async () => { await result.current.submit() })

    const keys = submittedKeys()
    expect(keys).toHaveLength(2)
    expect(keys[1]).not.toBe(keys[0])
  })
})

/**
 * U2: a failed "next question" fetch must not advance the local question
 * index or wipe the submitted session. On the unfixed hook the catch called
 * applyNextQuestionState(null, null, null) and progress/selection were cleared
 * before the request was even awaited, so every assertion below is red.
 */
describe('U2: a failed next-question request preserves the submitted session', () => {
  const weakness: WeaknessItemResponse = {
    id: 'weakness-1',
    documentId: 'doc-1',
    learningUnitId: 'unit-a',
    questionId: 'qa-1',
    attemptId: 'attempt-1',
    concept: '核心概念',
    missingPoint: '缺少核心定义',
    errorReason: '没有说明定义',
    sourceRefs: [],
    reviewStatus: 'pending',
  }

  /** Mount, wait for the initial progress read, and submit one answer. */
  async function submittedSession() {
    vi.mocked(api.submitAnswer).mockResolvedValue(answerResult('attempt-1', 'weakness-1'))
    vi.mocked(api.getWeaknessDetail).mockResolvedValue(weakness)
    const { result } = mountStudy()
    await waitFor(() => expect(result.current.completedQuestionCount).toBe(0))
    act(() => result.current.setAnswerDraft('第一题答案'))
    await act(async () => { await result.current.submitAnswer() })
    expect(result.current.submissionResult?.attemptId).toBe('attempt-1')
    expect(result.current.completedQuestionCount).toBe(1)
    expect(result.current.submittedWeakness?.id).toBe('weakness-1')
    return result
  }

  it('R1 keeps question, index, progress, draft, feedback, hint and weakness intact during and after a failure', async () => {
    const result = await submittedSession()
    act(() => result.current.toggleHint())
    expect(result.current.showHint).toBe(true)

    const pendingNext = deferred<NextPracticeQuestionResponse>()
    vi.mocked(api.getNextPracticeQuestion).mockReturnValueOnce(pendingNext.promise)
    await act(async () => { void result.current.nextQuestion() })

    // While the request is in flight, nothing about the current question may change.
    expect(result.current.nextQuestionLoading).toBe(true)
    expect(result.current.currentQuestion?.id).toBe('qa-1')
    expect(result.current.questionIndex).toBe(0)
    expect(result.current.completedQuestionCount).toBe(1)
    expect(result.current.practiceSelectionReason).toBe('unseen')
    expect(result.current.answerDraft).toBe('第一题答案')
    expect(result.current.submittedAnswer).toBe('第一题答案')
    expect(result.current.submissionResult?.attemptId).toBe('attempt-1')
    expect(result.current.submittedWeakness?.id).toBe('weakness-1')
    expect(result.current.showHint).toBe(true)

    await act(async () => { pendingNext.reject(new Error('获取下一题失败：网络中断')) })

    // A failed fetch only ends this attempt and surfaces a visible, retryable error.
    expect(result.current.nextQuestionError).toBe('获取下一题失败：网络中断')
    expect(result.current.nextQuestionLoading).toBe(false)
    expect(result.current.isNextQuestionInFlight()).toBe(false)
    expect(result.current.currentQuestion?.id).toBe('qa-1')
    expect(result.current.questionIndex).toBe(0)
    expect(result.current.completedQuestionCount).toBe(1)
    expect(result.current.practiceSelectionReason).toBe('unseen')
    expect(result.current.answerDraft).toBe('第一题答案')
    expect(result.current.submittedAnswer).toBe('第一题答案')
    expect(result.current.submissionResult?.attemptId).toBe('attempt-1')
    expect(result.current.submittedWeakness?.id).toBe('weakness-1')
    expect(result.current.weaknessError).toBeNull()
    expect(result.current.showHint).toBe(true)
    expect(result.current.submitError).toBeNull()
    expect(vi.mocked(api.submitAnswer)).toHaveBeenCalledTimes(1)
  })

  it('R1 also keeps a weakness-detail error intact after a failure', async () => {
    vi.mocked(api.submitAnswer).mockResolvedValue(answerResult('attempt-1', 'weakness-1'))
    vi.mocked(api.getWeaknessDetail).mockRejectedValue(new Error('弱点详情读取失败'))
    const { result } = mountStudy()
    await waitFor(() => expect(result.current.completedQuestionCount).toBe(0))
    act(() => result.current.setAnswerDraft('第一题答案'))
    await act(async () => { await result.current.submitAnswer() })
    expect(result.current.weaknessError).toBe('弱点详情读取失败')
    expect(result.current.submittedWeakness).toBeNull()

    vi.mocked(api.getNextPracticeQuestion).mockRejectedValueOnce(new Error('获取下一题失败'))
    await act(async () => { await result.current.nextQuestion() })

    expect(result.current.nextQuestionError).toBe('获取下一题失败')
    expect(result.current.weaknessError).toBe('弱点详情读取失败')
    expect(result.current.submittedWeakness).toBeNull()
    expect(result.current.submissionResult?.attemptId).toBe('attempt-1')
    expect(result.current.currentQuestion?.id).toBe('qa-1')
    expect(result.current.questionIndex).toBe(0)
    expect(result.current.completedQuestionCount).toBe(1)
  })

  it('R2 retries only the next-question fetch and switches on the current success', async () => {
    const result = await submittedSession()
    const submitCalls = vi.mocked(api.submitAnswer).mock.calls.length
    const nextCalls = vi.mocked(api.getNextPracticeQuestion).mock.calls.length

    vi.mocked(api.getNextPracticeQuestion).mockRejectedValueOnce(new Error('获取下一题失败：网络中断'))
    await act(async () => { await result.current.nextQuestion() })
    expect(result.current.nextQuestionError).toBe('获取下一题失败：网络中断')
    expect(result.current.currentQuestion?.id).toBe('qa-1')

    vi.mocked(api.getNextPracticeQuestion).mockResolvedValueOnce(nextPractice('unit-a', questionA2, 2, 2))
    await act(async () => { await result.current.nextQuestion() })

    expect(result.current.nextQuestionError).toBeNull()
    expect(result.current.nextQuestionLoading).toBe(false)
    expect(result.current.isNextQuestionInFlight()).toBe(false)
    expect(result.current.currentQuestion?.id).toBe('qa-2')
    expect(result.current.questionIndex).toBe(1)
    expect(result.current.completedQuestionCount).toBe(2)
    expect(result.current.practiceSelectionReason).toBe('unseen')
    expect(result.current.submissionResult).toBeNull()
    expect(result.current.submittedWeakness).toBeNull()
    expect(result.current.answerDraft).toBe('')
    expect(result.current.submittedAnswer).toBe('')
    expect(result.current.showHint).toBe(false)
    // Retry only re-fetched the next question; the old answer was never submitted again.
    expect(vi.mocked(api.submitAnswer).mock.calls.length).toBe(submitCalls)
    expect(vi.mocked(api.getNextPracticeQuestion).mock.calls.length).toBe(nextCalls + 2)
  })

  it('R3 ignores a stale success response from the old unit after switching units', async () => {
    const pendingNext = deferred<NextPracticeQuestionResponse>()
    const { result } = mountStudy()
    await waitFor(() => expect(result.current.completedQuestionCount).toBe(0))
    vi.mocked(api.getNextPracticeQuestion).mockReturnValueOnce(pendingNext.promise)
    await act(async () => { void result.current.nextQuestion() })
    expect(result.current.nextQuestionLoading).toBe(true)

    act(() => result.current.selectUnit('unit-b'))
    await waitFor(() => expect(result.current.currentQuestion?.id).toBe('qb-1'))
    await act(async () => { pendingNext.resolve(nextPractice('unit-a', questionA2, 2, 2)) })

    expect(result.current.currentQuestion?.id).toBe('qb-1')
    expect(result.current.questionIndex).toBe(0)
    expect(result.current.completedQuestionCount).toBe(1)
    expect(result.current.nextQuestionError).toBeNull()
    expect(result.current.nextQuestionLoading).toBe(false)
    expect(result.current.isNextQuestionInFlight()).toBe(false)
  })

  it('R3 ignores a stale failure response from the old unit after switching units', async () => {
    const pendingNext = deferred<NextPracticeQuestionResponse>()
    const { result } = mountStudy()
    await waitFor(() => expect(result.current.completedQuestionCount).toBe(0))
    vi.mocked(api.getNextPracticeQuestion).mockReturnValueOnce(pendingNext.promise)
    await act(async () => { void result.current.nextQuestion() })

    act(() => result.current.selectUnit('unit-b'))
    await waitFor(() => expect(result.current.currentQuestion?.id).toBe('qb-1'))
    await act(async () => { pendingNext.reject(new Error('旧单元的网络失败')) })

    expect(result.current.nextQuestionError).toBeNull()
    expect(result.current.currentQuestion?.id).toBe('qb-1')
    expect(result.current.questionIndex).toBe(0)
    expect(result.current.completedQuestionCount).toBe(1)
    expect(result.current.nextQuestionLoading).toBe(false)
    expect(result.current.isNextQuestionInFlight()).toBe(false)
  })
})

describe('U2: existing behaviour that must not regress', () => {
  it('R4 keeps an unreadable initial progress unknown, not zero', async () => {
    vi.mocked(api.getNextPracticeQuestion).mockRejectedValueOnce(new Error('进度读取失败'))
    const { result } = mountStudy()
    await waitFor(() => expect(api.getNextPracticeQuestion).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(result.current.questionLoading).toBe(false))
    expect(result.current.currentQuestion?.id).toBe('qa-1')
    expect(result.current.questionIndex).toBe(0)
    expect(result.current.completedQuestionCount).toBeNull()
    expect(result.current.questionError).toBeNull()
  })

  it('R4 still routes a revision conflict on the next-question request to revisionError', async () => {
    const { result } = mountStudy()
    await waitFor(() => expect(result.current.completedQuestionCount).toBe(0))
    vi.mocked(api.getNextPracticeQuestion)
      .mockRejectedValueOnce(new ContentRevisionSupersededError('资料已更新'))
    await act(async () => { await result.current.nextQuestion() })

    expect(result.current.revisionError).toBe('资料已更新')
    expect(result.current.nextQuestionError).toBeNull()
    expect(result.current.currentQuestion?.id).toBe('qa-1')
    expect(result.current.questionIndex).toBe(0)
    expect(result.current.completedQuestionCount).toBe(0)
    expect(result.current.nextQuestionLoading).toBe(false)
  })

  it('R4 keeps the success-path question:null (no next question) transition', async () => {
    vi.mocked(api.submitAnswer).mockResolvedValue(answerResult('attempt-1'))
    const { result } = mountStudy()
    await waitFor(() => expect(result.current.completedQuestionCount).toBe(0))
    act(() => result.current.setAnswerDraft('第一题答案'))
    await act(async () => { await result.current.submitAnswer() })
    expect(result.current.submissionResult?.attemptId).toBe('attempt-1')

    // The policy can answer with question: null (reason "empty"). Only a
    // current, successful response may leave this question and clear its state.
    vi.mocked(api.getNextPracticeQuestion)
      .mockResolvedValueOnce(nextPractice('unit-a', null, 2, 2, 'empty'))
    await act(async () => { await result.current.nextQuestion() })

    expect(result.current.questionIndex).toBe(1)
    expect(result.current.currentQuestion?.id).toBe('qa-2')
    expect(result.current.completedQuestionCount).toBe(2)
    expect(result.current.practiceSelectionReason).toBe('empty')
    expect(result.current.submissionResult).toBeNull()
    expect(result.current.nextQuestionError).toBeNull()
  })
})

/**
 * C: answer-submission idempotency (backend side table, migration 0014).
 *
 * The key is bound to one submission intent: question + action + exact body.
 * Retrying that intent reuses the key (the backend replays the recorded
 * attempt); editing the answer, moving to another question/unit, or answering
 * again after a success starts a new intent with a new key. Deliberately a new
 * key rather than a reused one: reusing it would surface
 * `IDEMPOTENCY_CONFLICT` to the learner for a change they just made on purpose.
 */
describe('C: answer submission sends one idempotency key per intent', () => {
  function submissionKeys() {
    return vi.mocked(api.submitAnswer).mock.calls.map((call) => call[4])
  }

  function storedLocalValues() {
    const values: string[] = []
    for (let index = 0; index < window.localStorage.length; index += 1) {
      const key = window.localStorage.key(index)
      values.push(key === null ? '' : window.localStorage.getItem(key) ?? '')
    }
    return values
  }

  async function mountedOnQuestionA1() {
    const rendered = mountStudy()
    await waitFor(() => expect(rendered.result.current.currentQuestion?.id).toBe('qa-1'))
    return rendered.result
  }

  it('C1 reuses the key when the same submission is retried after a failure', async () => {
    vi.mocked(api.submitAnswer)
      .mockRejectedValueOnce(new Error('提交答案失败：网络中断'))
      .mockResolvedValueOnce(answerResult('attempt-1'))
    const result = await mountedOnQuestionA1()

    act(() => result.current.setAnswerDraft('第一题答案'))
    await act(async () => { await result.current.submitAnswer() })
    expect(result.current.submitError).toBe('提交答案失败：网络中断')
    expect(result.current.submissionResult).toBeNull()

    await act(async () => { await result.current.submitAnswer() })
    const keys = submissionKeys()
    expect(keys).toHaveLength(2)
    expect(typeof keys[0]).toBe('string')
    expect(keys[0]).not.toBe('')
    // Same intent, so both the key and the body are identical: the backend
    // replays the first attempt instead of recording a second one.
    expect(keys[1]).toBe(keys[0])
    expect(vi.mocked(api.submitAnswer).mock.calls[1].slice(0, 4))
      .toEqual(vi.mocked(api.submitAnswer).mock.calls[0].slice(0, 4))
    expect(result.current.submissionResult?.attemptId).toBe('attempt-1')
    // C4: the key is session-only, never persisted.
    expect(storedLocalValues().some((value) => value.includes(String(keys[0])))).toBe(false)
  })

  it('C2 sends a new key after the answer is edited', async () => {
    vi.mocked(api.submitAnswer)
      .mockRejectedValueOnce(new Error('提交答案失败：网络中断'))
      .mockResolvedValueOnce(answerResult('attempt-1'))
    const result = await mountedOnQuestionA1()

    act(() => result.current.setAnswerDraft('第一题答案'))
    await act(async () => { await result.current.submitAnswer() })
    expect(result.current.submitError).toBe('提交答案失败：网络中断')

    act(() => result.current.setAnswerDraft('第一题答案（补充说明）'))
    await act(async () => { await result.current.submitAnswer() })

    const keys = submissionKeys()
    expect(keys).toHaveLength(2)
    expect(keys[1]).not.toBe(keys[0])
    expect(vi.mocked(api.submitAnswer).mock.calls[1][1]).toBe('第一题答案（补充说明）')
    expect(result.current.submitError).toBeNull()
  })

  it('C3 sends a new key after changing the question or the unit', async () => {
    // Every submit fails, so the key of each intent stays retryable: only the
    // question/unit change may make the next submission use a different key.
    vi.mocked(api.submitAnswer).mockRejectedValue(new Error('提交答案失败：网络中断'))
    const result = await mountedOnQuestionA1()

    act(() => result.current.setAnswerDraft('同一个答案'))
    await act(async () => { await result.current.submitAnswer() })
    expect(result.current.submitError).toBe('提交答案失败：网络中断')

    // Same text, different question: the intent is a different one.
    vi.mocked(api.getNextPracticeQuestion)
      .mockResolvedValueOnce(nextPractice('unit-a', questionA2, 1, 2))
    await act(async () => { await result.current.nextQuestion() })
    expect(result.current.currentQuestion?.id).toBe('qa-2')
    act(() => result.current.setAnswerDraft('同一个答案'))
    await act(async () => { await result.current.submitAnswer() })

    // Same text, different unit.
    vi.mocked(api.getNextPracticeQuestion)
      .mockResolvedValueOnce(nextPractice('unit-b', questionB1, 1, 2))
    act(() => result.current.selectUnit('unit-b'))
    await waitFor(() => expect(result.current.currentQuestion?.id).toBe('qb-1'))
    act(() => result.current.setAnswerDraft('同一个答案'))
    await act(async () => { await result.current.submitAnswer() })

    const keys = submissionKeys()
    expect(keys).toHaveLength(3)
    expect(new Set(keys).size).toBe(3)
    expect(keys.every((key) => typeof key === 'string' && key !== '')).toBe(true)
  })

  it('C4 sends a new key when the same question is answered again after a success', async () => {
    vi.mocked(api.submitAnswer)
      .mockResolvedValueOnce(answerResult('attempt-1'))
      .mockResolvedValueOnce(answerResult('attempt-2'))
    const result = await mountedOnQuestionA1()

    act(() => result.current.setAnswerDraft('第一题答案'))
    await act(async () => { await result.current.submitAnswer() })
    expect(result.current.submissionResult?.attemptId).toBe('attempt-1')

    // A committed submission ends the intent; submitting again is a new one.
    await act(async () => { await result.current.submitAnswer() })
    const keys = submissionKeys()
    expect(keys).toHaveLength(2)
    expect(keys[1]).not.toBe(keys[0])
    expect(result.current.submissionResult?.attemptId).toBe('attempt-2')
  })
})

/**
 * Issue #287 P1: opening the practice page is not a teaching-organization action.
 * With the switch on demand, a document with no chapter stays chapterless until the
 * learner asks for organization; the rollback path keeps the old auto-generation.
 */
describe('opening the practice page never organizes teaching on demand', () => {
  it('does not generate units when the switch is on demand', async () => {
    vi.mocked(api.getUnitsPolicy).mockResolvedValue({ onDemand: true })
    resetUnitsPolicyCache()
    vi.mocked(api.getLearningUnits).mockResolvedValue({
      documentId: 'doc-1',
      units: [],
      total: 0,
    })

    const { result } = mountStudy()

    await waitFor(() => expect(result.current.unitsLoading).toBe(false))
    expect(api.generateLearningUnits).not.toHaveBeenCalled()
    expect(result.current.currentUnits).toEqual([])
  })

  it('keeps generating units on the rollback path', async () => {
    vi.mocked(api.getLearningUnits).mockResolvedValue({
      documentId: 'doc-1',
      units: [],
      total: 0,
    })
    vi.mocked(api.generateLearningUnits).mockResolvedValue({
      documentId: 'doc-1',
      generated: 1,
      units: [unitA],
    })

    const { result } = mountStudy()

    await waitFor(() => expect(api.generateLearningUnits).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(result.current.currentUnits).toEqual([unitA]))
  })
})
