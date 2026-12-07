import { useEffect, useMemo, useRef, useState } from 'react'

import {
  generateLearningUnits,
  generateQuestions,
  getLearningUnits,
  getNextPracticeQuestion,
  getQuestions,
  getReviewTask,
  getReviewValidationQuestion,
  getWeaknessDetail,
  submitAnswer as submitAnswerRequest,
  submitReviewValidation,
} from '@/lib/api'
import { isContentRevisionSupersededError, isModelNotConfiguredError } from '@/lib/api-errors'
import type {
  AnswerPayload,
  AnswerSubmitResponse,
  LearningUnitResponse,
  NextPracticeQuestionResponse,
  QuestionResponse,
  ReviewTaskResponse,
  ReviewValidationQuestion,
  ReviewValidationResponse,
  WeaknessItemResponse,
} from '@/lib/api-types'
import { saveCurrentLearningUnit } from '@/lib/document-session'
import { readUnitsPolicy } from '@/lib/units-policy'

/**
 * The answering session of the study workbench.
 *
 * Everything that decides *which* unit and question is active, what the learner
 * has typed, and what may still be allowed to write a result lives here. The
 * page keeps layout, wording and button wiring.
 *
 * Two guards move with the state because they only make sense next to it:
 *
 * - request generations (`submitRequestIdRef`, `nextRequestIdRef`) plus the
 *   practice-context snapshot (`activePracticeContextRef`) decide whether an
 *   in-flight answer/next-question response may still write anything;
 * - `nextQuestionInFlightRef` serialises "next question" against submit/retry;
 * - `inFlightSubmitRef` names the submission that owns `submitLoading`, so a
 *   superseded submission never has to clear a state it no longer owns;
 * - `answerIdempotencyRef` binds one submission intent (question + action +
 *   body) to one idempotency key, so a retry replays the backend attempt
 *   instead of creating a second one. It is session-only, never persisted.
 */

export type SelectionReason = NextPracticeQuestionResponse['selectionReason']

/**
 * 一次作答提交的全部状态。
 *
 * 四个相位互斥，所以「正在提交」不可能同时带着结果或错误——这类组合在类型层
 * 就写不出来（#578 R-11）。{@link StudySession} 上的 `submitLoading` /
 * `submissionResult` / `submitError` 是它的**投影**，不是另外两份状态。
 */
export type AnswerSubmission =
  | { phase: 'idle' }
  | { phase: 'submitting' }
  | { phase: 'saved'; result: AnswerSubmitResponse }
  | { phase: 'failed'; error: string }

const IDLE_SUBMISSION: AnswerSubmission = { phase: 'idle' }

export function buildAnswerDisplay(answerDraft: string) {
  return answerDraft.trim()
}

export function buildAnswerPayload(answerDraft: string): AnswerPayload | undefined {
  const text = answerDraft.trim()
  return text ? { text } : undefined
}

/**
 * A fresh key for one answer-submission intent.
 *
 * Never persisted: the key lives in a ref for the mounted session only. A page
 * reload or a new session starts with new intents, and a resurrected key could
 * replay a response the learner never saw.
 */
function createAnswerIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `answer-${Date.now()}-${Math.random().toString(36).slice(2)}`
}

/**
 * Identity of one submission intent: the question, the action and the exact
 * body. Same fingerprint = the same retry and therefore the same key; editing
 * the answer makes a new intent with a new key.
 */
function answerSubmissionFingerprint(
  questionId: string,
  action: 'answer' | 'skip',
  answer: string,
  payload: AnswerPayload | undefined,
): string {
  return JSON.stringify({
    questionId,
    action,
    answer,
    answerPayload: payload ?? null,
  })
}

export type StudySessionOptions = {
  documentId: string
  /** Review mode suppresses the ordinary question load. */
  reviewTaskId: string | null
  /** Unit requested by the route state / session / review task. */
  requestedUnitId: string | null
}

export type StudySession = {
  // Learning units
  unitsLoading: boolean
  unitsError: string | null
  currentUnits: LearningUnitResponse[]
  activeUnit: LearningUnitResponse | null
  resolvedActiveUnitId: string
  showUnitList: boolean
  toggleUnitList: () => void
  closeUnitList: () => void
  selectUnit: (unitId: string) => void
  retryUnits: () => void
  // Questions
  questionLoading: boolean
  nextQuestionLoading: boolean
  questionError: string | null
  /** 「没有可用模型」的 reason（其余失败为 null）：页面据此显示同一份引导。 */
  questionModelReason: string | null
  nextQuestionError: string | null
  revisionError: string | null
  setRevisionError: (message: string) => void
  questions: QuestionResponse[]
  questionIndex: number
  questionTotal: number
  currentQuestion: QuestionResponse | null
  isFinalQuestion: boolean
  completedQuestionCount: number | null
  practiceSelectionReason: SelectionReason | null
  retryQuestions: () => void
  nextQuestion: () => Promise<void>
  isNextQuestionInFlight: () => boolean
  // Answer draft and submission
  answerDraft: string
  setAnswerDraft: (value: string) => void
  canSubmitAnswer: boolean
  submittedAnswer: string
  submitLoading: boolean
  submitError: string | null
  submissionResult: AnswerSubmitResponse | null
  submittedWeakness: WeaknessItemResponse | null
  weaknessError: string | null
  showHint: boolean
  toggleHint: () => void
  submitAnswer: (action?: 'skip') => Promise<void>
  retryAnswer: () => void
}

export function useStudySession({
  documentId,
  reviewTaskId,
  requestedUnitId,
}: StudySessionOptions): StudySession {
  const submitRequestIdRef = useRef(0)
  const nextRequestIdRef = useRef(0)
  const nextQuestionInFlightRef = useRef(false)
  /**
   * The idempotency key of the submission intent currently retryable. Kept on
   * failure so a retry replays instead of duplicating the attempt. Retired only
   * by a success the learner actually saw, and by a new question or unit.
   */
  const answerIdempotencyRef = useRef<{ fingerprint: string; key: string } | null>(null)

  const [units, setUnits] = useState<LearningUnitResponse[]>([])
  const [unitsLoading, setUnitsLoading] = useState(true)
  const [unitsError, setUnitsError] = useState<string | null>(null)
  const [activeUnitId, setActiveUnitId] = useState('')
  const [unitsRetryCount, setUnitsRetryCount] = useState(0)
  const [showUnitList, setShowUnitList] = useState(false)

  const [questions, setQuestions] = useState<QuestionResponse[]>([])
  const [questionIndex, setQuestionIndex] = useState(0)
  const [completedQuestionCount, setCompletedQuestionCount] = useState<number | null>(null)
  const [practiceSelectionReason, setPracticeSelectionReason] =
    useState<SelectionReason | null>(null)
  const [currentQuestionProgressCounted, setCurrentQuestionProgressCounted] = useState(false)
  const [questionLoading, setQuestionLoading] = useState(false)
  const [nextQuestionLoading, setNextQuestionLoading] = useState(false)
  const [questionError, setQuestionError] = useState<string | null>(null)
  const [questionModelReason, setQuestionModelReason] = useState<string | null>(null)
  const [nextQuestionError, setNextQuestionError] = useState<string | null>(null)
  const [revisionError, setRevisionError] = useState<string | null>(null)
  const [questionRetryCount, setQuestionRetryCount] = useState(0)

  const [answerDraft, setAnswerDraftState] = useState('')
  const [submittedAnswer, setSubmittedAnswer] = useState('')
  const [submission, setSubmission] = useState<AnswerSubmission>(IDLE_SUBMISSION)
  const [submittedWeakness, setSubmittedWeakness] = useState<WeaknessItemResponse | null>(null)
  const [weaknessError, setWeaknessError] = useState<string | null>(null)
  const [showHint, setShowHint] = useState(false)

  /**
   * The one submission call in flight, with the request generation that owns it.
   *
   * `submission` is state, so two calls in the same tick both read the previous
   * phase and both issue a write (D-31: a double click recorded two attempts).
   * The generation check keeps the supersede semantics intact: once
   * {@link abandonSubmit} bumps the generation, this entry no longer matches and
   * the next submit is allowed through instead of joining an abandoned request.
   */
  const submitInFlightRef = useRef<{ requestId: number; promise: Promise<void> } | null>(null)

  /**
   * The submission that owns `submitLoading`; `null` when none is running.
   *
   * Loading belongs to the request that turned it on: that request ends it only
   * while it still owns it. Whoever supersedes a submission (a new question, a
   * unit switch, a retry, a reload) settles the loading state itself, because
   * the superseded request is no longer allowed to write anything at all.
   */
  const inFlightSubmitRef = useRef<number | null>(null)

  /** End the loading state owned by the current submission, if any. */
  function settleSubmit() {
    inFlightSubmitRef.current = null
    // 只收掉「正在提交」：已经落到结果/错误上的相位是学习事实，不能被收尾抹掉。
    setSubmission((current) => (current.phase === 'submitting' ? IDLE_SUBMISSION : current))
  }

  /**
   * Supersede the in-flight submission: it may no longer write its result, and
   * the loading state it owned ends now rather than in a `finally` that is no
   * longer the owner (D-07: starting a "next question" used to bump the request
   * generation, so the superseded submit's `finally` skipped
   * `setSubmission(IDLE_SUBMISSION)` and one failed next-question fetch sealed the
   * submit entry point for the rest of the session).
   */
  function abandonSubmit() {
    submitRequestIdRef.current += 1
    settleSubmit()
  }

  useEffect(() => {
    if (!documentId) return

    let cancelled = false

    async function loadUnits() {
      setUnitsLoading(true)
      setUnitsError(null)
      try {
        let data = await getLearningUnits(documentId)
        if (cancelled) return

        if (data.units.length === 0) {
          // 打开练习页不是教学组织动作：开关打开时不隐式生成单元（Issue #287 P1）。
          const policy = await readUnitsPolicy()
          if (cancelled) return
          if (!policy.onDemand) {
            const generated = await generateLearningUnits(documentId)
            if (cancelled) return
            data = { ...data, units: generated.units }
          }
        }

        if (!cancelled) {
          submitRequestIdRef.current += 1
          inFlightSubmitRef.current = null
          nextRequestIdRef.current += 1
          nextQuestionInFlightRef.current = false
          setNextQuestionLoading(false)
          setUnits(data.units)
          setActiveUnitId(
            requestedUnitId && data.units.some((unit) => unit.id === requestedUnitId)
              ? requestedUnitId
              : '',
          )
        }
      } catch (error) {
        if (!cancelled) {
          submitRequestIdRef.current += 1
          inFlightSubmitRef.current = null
          nextRequestIdRef.current += 1
          nextQuestionInFlightRef.current = false
          setNextQuestionLoading(false)
          setUnitsError(error instanceof Error ? error.message : '加载学习单元失败')
          setUnits([])
          setActiveUnitId('')
        }
      } finally {
        if (!cancelled) {
          setUnitsLoading(false)
        }
      }
    }

    void loadUnits()

    return () => {
      cancelled = true
    }
  }, [documentId, requestedUnitId, unitsRetryCount])

  const currentUnits = useMemo(
    () => units.filter((unit) => unit.documentId === documentId),
    [documentId, units],
  )
  const resolvedActiveUnitId =
    currentUnits.some((unit) => unit.id === activeUnitId) ? activeUnitId : ''

  const activeUnit = useMemo(
    () => currentUnits.find((unit) => unit.id === resolvedActiveUnitId) ?? null,
    [currentUnits, resolvedActiveUnitId],
  )

  function selectUnit(unitId: string) {
    if (unitId !== resolvedActiveUnitId) {
      abandonSubmit()
      nextRequestIdRef.current += 1
      nextQuestionInFlightRef.current = false
      answerIdempotencyRef.current = null
      setNextQuestionLoading(false)
    }
    saveCurrentLearningUnit(documentId, unitId)
    setActiveUnitId(unitId)
  }

  useEffect(() => {
    // Ref-only invalidation: the reload below resets every flag itself, and a
    // synchronous setState in an effect body only adds a cascading render.
    submitRequestIdRef.current += 1
    inFlightSubmitRef.current = null
    nextRequestIdRef.current += 1
    nextQuestionInFlightRef.current = false
    answerIdempotencyRef.current = null

    let cancelled = false

    async function loadQuestions() {
      setNextQuestionLoading(false)
      setQuestionLoading(false)
      setQuestionError(null)
      setNextQuestionError(null)
      setRevisionError(null)
      setQuestionModelReason(null)
      setQuestions([])
      setQuestionIndex(0)
      setCompletedQuestionCount(null)
      setPracticeSelectionReason(null)
      setCurrentQuestionProgressCounted(false)
      setAnswerDraftState('')
      setSubmittedAnswer('')
      setSubmission(IDLE_SUBMISSION)
      setSubmittedWeakness(null)
      setWeaknessError(null)
      setShowHint(false)
      if (!resolvedActiveUnitId || reviewTaskId) return

      setQuestionLoading(true)
      try {
        let data = await getQuestions(resolvedActiveUnitId)
        if (cancelled) return

        if (data.questions.length === 0) {
          const generated = await generateQuestions(resolvedActiveUnitId)
          if (cancelled) return
          data = { ...data, questions: generated.questions }
        }

        if (!cancelled) {
          setQuestions(data.questions)
          try {
            const nextPractice = await getNextPracticeQuestion(resolvedActiveUnitId)
            if (cancelled) return
            const nextIndex = data.questions.findIndex((question) => question.id === nextPractice.question?.id)
            setCompletedQuestionCount(nextPractice.answeredCount)
            setPracticeSelectionReason(nextPractice.selectionReason)
            setCurrentQuestionProgressCounted(false)
            setQuestionIndex(nextIndex >= 0 ? nextIndex : 0)
          } catch (error) {
            if (cancelled) return
            if (isContentRevisionSupersededError(error)) throw error
            setCompletedQuestionCount(null)
            setPracticeSelectionReason(null)
            setCurrentQuestionProgressCounted(false)
            setQuestionIndex(0)
          }
        }
      } catch (error) {
        if (!cancelled) {
          if (isContentRevisionSupersededError(error)) {
            setRevisionError(error.message)
            setQuestionError(null)
            setQuestionModelReason(null)
          } else {
            setQuestionError(error instanceof Error ? error.message : '加载检查题失败')
            // 没有模型不是「加载失败」：页面显示配置引导，而不是错误警报。
            setQuestionModelReason(isModelNotConfiguredError(error) ? error.reason : null)
          }
          setQuestions([])
        }
      } finally {
        if (!cancelled) {
          setQuestionLoading(false)
        }
      }
    }

    void loadQuestions()

    return () => {
      cancelled = true
    }
  }, [questionRetryCount, resolvedActiveUnitId, reviewTaskId])

  const currentQuestion = questions[questionIndex] ?? null
  const questionTotal = questions.length
  const isFinalQuestion = questionTotal > 0 && questionIndex === questionTotal - 1

  const activePracticeContextRef = useRef({
    unitId: resolvedActiveUnitId,
    questionId: currentQuestion?.id ?? null,
  })
  useEffect(() => {
    activePracticeContextRef.current = {
      unitId: resolvedActiveUnitId,
      questionId: currentQuestion?.id ?? null,
    }
  }, [currentQuestion?.id, resolvedActiveUnitId])

  const answerPayload = currentQuestion ? buildAnswerPayload(answerDraft) : undefined
  const answerDisplay = currentQuestion ? buildAnswerDisplay(answerDraft) : ''
  const canSubmitAnswer = Boolean(answerDisplay.trim() || answerPayload)

  function setAnswerDraft(value: string) {
    setAnswerDraftState(value)
  }

  /**
   * Submit the current draft (or an explicit skip).
   *
   * Returns the promise of this intent: a second call in the same tick joins the
   * one already in flight instead of issuing a second write (D-31). A request
   * that was superseded no longer matches the generation, so the learner can
   * still submit again after it (D-07).
   */
  function submitAnswer(action?: 'skip'): Promise<void> {
    const running = submitInFlightRef.current
    if (running && running.requestId === submitRequestIdRef.current) return running.promise
    if (
      !currentQuestion
      || submission.phase === 'submitting'
      || nextQuestionInFlightRef.current
      || nextQuestionLoading
    ) {
      return Promise.resolve()
    }

    const submitRequestId = submitRequestIdRef.current + 1
    submitRequestIdRef.current = submitRequestId
    // One intent = one key. The same question, action and body keep the key of
    // the previous attempt (a retry replays); anything else gets a new one.
    const promise = runSubmit(submitRequestId, action).finally(() => {
      if (submitInFlightRef.current?.requestId === submitRequestId) {
        submitInFlightRef.current = null
      }
    })
    submitInFlightRef.current = { requestId: submitRequestId, promise }
    return promise
  }

  async function runSubmit(submitRequestId: number, action?: 'skip'): Promise<void> {
    if (!currentQuestion) return
    const submittedUnitId = resolvedActiveUnitId
    const submittedQuestionId = currentQuestion.id
    const isCurrentSubmitRequest = () => (
      submitRequestIdRef.current === submitRequestId
      && activePracticeContextRef.current.unitId === submittedUnitId
      && activePracticeContextRef.current.questionId === submittedQuestionId
    )
    const payload = action === 'skip' ? undefined : answerPayload
    const normalizedAnswer = action === 'skip' ? '' : answerDisplay.trim()
    if (action !== 'skip' && !normalizedAnswer && !payload) return

    const submissionFingerprint = answerSubmissionFingerprint(
      submittedQuestionId,
      action === 'skip' ? 'skip' : 'answer',
      normalizedAnswer,
      payload,
    )
    const idempotencyKey =
      answerIdempotencyRef.current?.fingerprint === submissionFingerprint
        ? answerIdempotencyRef.current.key
        : createAnswerIdempotencyKey()
    answerIdempotencyRef.current = { fingerprint: submissionFingerprint, key: idempotencyKey }

    // 一个相位写一次：正在提交时不可能同时还带着结果或错误。
    setSubmission({ phase: 'submitting' })
    // This request now owns the loading state until it ends or is superseded.
    inFlightSubmitRef.current = submitRequestId
    setWeaknessError(null)

    try {
      const result = action === 'skip'
        ? await submitAnswerRequest(currentQuestion.id, '', undefined, 'skip', idempotencyKey)
        : await submitAnswerRequest(currentQuestion.id, normalizedAnswer, payload, undefined, idempotencyKey)
      if (!isCurrentSubmitRequest()) return
      // The intent ends when its result reaches the learner, not when the
      // response arrives. A superseded submission returns above: it never
      // showed a result, so the learner's answer is still the same intent and
      // its retry must replay the key it was recorded under. Retiring the key
      // here instead handed that retry a fresh key and the backend recorded a
      // second Attempt for one answer (D-07b). Only drop our own key: after a
      // unit/question switch a newer submission may already own the slot.
      if (answerIdempotencyRef.current?.key === idempotencyKey) {
        answerIdempotencyRef.current = null
      }
      setSubmittedAnswer(normalizedAnswer)
      setSubmission({ phase: 'saved', result })
      setShowHint(false)
      if (practiceSelectionReason === 'unseen' && !currentQuestionProgressCounted) {
        setCompletedQuestionCount((count) => count === null ? null : count + 1)
        setCurrentQuestionProgressCounted(true)
      } else if (practiceSelectionReason === null) {
        setCompletedQuestionCount(null)
      }

      if (result.weaknessItemId) {
        try {
          const weakness = await getWeaknessDetail(result.weaknessItemId)
          if (!isCurrentSubmitRequest()) return
          setSubmittedWeakness(weakness)
        } catch (error) {
          if (!isCurrentSubmitRequest()) return
          setSubmittedWeakness(null)
          setWeaknessError(error instanceof Error ? error.message : '加载未掌握点详情失败')
        }
      } else {
        setSubmittedWeakness(null)
      }
    } catch (error) {
      if (!isCurrentSubmitRequest()) return
      if (isContentRevisionSupersededError(error)) {
        setRevisionError(error.message)
        return
      }
      setSubmission({
        phase: 'failed',
        error: error instanceof Error ? error.message : '提交答案失败',
      })
    } finally {
      // The request that still owns the loading state ends it. A superseded
      // request was already settled by whoever superseded it, and a newer
      // submission may own the slot by now.
      if (inFlightSubmitRef.current === submitRequestId) {
        settleSubmit()
      }
    }
  }

  function resetSubmissionState(nextDraft = '') {
    setAnswerDraftState(nextDraft)
    setSubmittedAnswer('')
    setSubmission(IDLE_SUBMISSION)
    setSubmittedWeakness(null)
    setWeaknessError(null)
    setShowHint(false)
  }

  function applyNextQuestionState(
    nextIndex: number | null,
    nextAnsweredCount: number | null,
    nextSelectionReason: SelectionReason | null,
  ) {
    if (nextIndex === null) {
      setQuestionIndex((index) => index + 1)
    } else {
      setQuestionIndex(nextIndex)
    }
    setCompletedQuestionCount(nextAnsweredCount)
    setPracticeSelectionReason(nextSelectionReason)
    setCurrentQuestionProgressCounted(false)
    resetSubmissionState()
    answerIdempotencyRef.current = null
    settleSubmit()
    nextQuestionInFlightRef.current = false
    setNextQuestionLoading(false)
    setNextQuestionError(null)
  }

  async function nextQuestion() {
    if (isFinalQuestion || questionTotal === 0 || !activeUnit || nextQuestionInFlightRef.current) return
    nextQuestionInFlightRef.current = true
    const requestedNextUnitId = activeUnit.id
    const nextRequestId = nextRequestIdRef.current + 1
    nextRequestIdRef.current = nextRequestId
    // A new question supersedes any submission still in flight: it may no longer
    // write, and its loading state ends here instead of waiting for a `finally`
    // that is no longer the owner (D-07).
    abandonSubmit()
    setNextQuestionLoading(true)
    setNextQuestionError(null)
    try {
      const nextPractice = await getNextPracticeQuestion(requestedNextUnitId)
      if (
        nextRequestIdRef.current !== nextRequestId
        || activePracticeContextRef.current.unitId !== requestedNextUnitId
      ) return
      const nextIndex = questions.findIndex((question) => question.id === nextPractice.question?.id)
      applyNextQuestionState(
        nextIndex >= 0 ? nextIndex : null,
        nextPractice.answeredCount,
        nextPractice.selectionReason,
      )
    } catch (error) {
      if (
        nextRequestIdRef.current !== nextRequestId
        || activePracticeContextRef.current.unitId !== requestedNextUnitId
      ) return
      if (isContentRevisionSupersededError(error)) {
        setRevisionError(error.message)
        return
      }
      // A failed fetch must not touch the active question, its index, the last
      // valid progress or any submitted state. Only this attempt ends (finally
      // clears the loading/in-flight flags); the error is surfaced so the
      // learner can retry just the next-question request. The superseded submit
      // was settled by `abandonSubmit` above, so the submit entry stays usable.
      setNextQuestionError(error instanceof Error ? error.message : '获取下一题失败')
    } finally {
      if (nextRequestIdRef.current === nextRequestId && nextQuestionInFlightRef.current) {
        nextQuestionInFlightRef.current = false
        setNextQuestionLoading(false)
      }
    }
  }

  function retryAnswer() {
    if (nextQuestionInFlightRef.current || nextQuestionLoading) return
    abandonSubmit()
    setNextQuestionError(null)
    resetSubmissionState(submittedAnswer)
  }

  function toggleHint() {
    if (nextQuestionInFlightRef.current) return
    setShowHint((open) => !open)
  }

  // 公开的三个字段是 `submission` 的投影（单一真的状态在上面，不另存一份）。
  const submitLoading = submission.phase === 'submitting'
  const submitError = submission.phase === 'failed' ? submission.error : null
  const submissionResult = submission.phase === 'saved' ? submission.result : null

  return {
    unitsLoading,
    unitsError,
    currentUnits,
    activeUnit,
    resolvedActiveUnitId,
    showUnitList,
    toggleUnitList: () => setShowUnitList((open) => !open),
    closeUnitList: () => setShowUnitList(false),
    selectUnit,
    retryUnits: () => setUnitsRetryCount((count) => count + 1),
    questionLoading,
    nextQuestionLoading,
    questionError,
    questionModelReason,
    nextQuestionError,
    revisionError,
    setRevisionError,
    questions,
    questionIndex,
    questionTotal,
    currentQuestion,
    isFinalQuestion,
    completedQuestionCount,
    practiceSelectionReason,
    retryQuestions: () => setQuestionRetryCount((count) => count + 1),
    nextQuestion,
    isNextQuestionInFlight: () => nextQuestionInFlightRef.current,
    answerDraft,
    setAnswerDraft,
    canSubmitAnswer,
    submittedAnswer,
    submitLoading,
    submitError,
    submissionResult,
    submittedWeakness,
    weaknessError,
    showHint,
    toggleHint,
    submitAnswer,
    retryAnswer,
  }
}

/**
 * The E2 review-validation submission, including its content-bound idempotency
 * key. The key is intentionally kept for the exact same request so an uncertain
 * first response cannot create a second AnswerAttempt; editing the answer
 * creates a new key.
 */
export type ReviewValidationSession = {
  question: ReviewValidationQuestion | null
  loading: boolean
  loadError: string | null
  answerDraft: string
  setAnswerDraft: (value: string) => void
  submitting: boolean
  submitError: string | null
  result: ReviewValidationResponse | null
  staleReplayTask: ReviewTaskResponse | null
  superseded: boolean
  canSubmit: boolean
  submit: () => Promise<void>
}

export function useReviewValidationSession(task: ReviewTaskResponse): ReviewValidationSession {
  const [question, setQuestion] = useState<ReviewValidationQuestion | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [answerDraft, setAnswerDraftState] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [result, setResult] = useState<ReviewValidationResponse | null>(null)
  const [staleReplayTask, setStaleReplayTask] = useState<ReviewTaskResponse | null>(null)
  const [superseded, setSuperseded] = useState(false)
  const idempotencyRequest = useRef<{ fingerprint: string; key: string } | null>(null)

  useEffect(() => {
    let cancelled = false
    getReviewValidationQuestion(task.id)
      .then((loaded) => {
        if (!cancelled) setQuestion(loaded)
      })
      .catch((error) => {
        if (!cancelled) {
          setLoadError(error instanceof Error ? error.message : '获取验证题失败')
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [task.id])

  const payload = buildAnswerPayload(answerDraft)
  const display = buildAnswerDisplay(answerDraft)
  const canSubmit = Boolean(display.trim() || payload)

  async function submit() {
    if (!canSubmit || submitting) return
    const requestFingerprint = JSON.stringify({ answer: display, answerPayload: payload })
    const requestKey = idempotencyRequest.current?.fingerprint === requestFingerprint
      ? idempotencyRequest.current.key
      : typeof crypto.randomUUID === 'function'
        ? crypto.randomUUID()
        : `validation-${Date.now()}-${Math.random().toString(36).slice(2)}`
    if (idempotencyRequest.current?.fingerprint !== requestFingerprint) {
      idempotencyRequest.current = { fingerprint: requestFingerprint, key: requestKey }
    }
    setSubmitting(true)
    setSubmitError(null)
    try {
      const response = await submitReviewValidation(
        task.id,
        display,
        payload,
        requestKey,
      )
      if (response.replayed) {
        if (response.historical) {
          setResult(response)
          return
        }
        try {
          const currentTask = await getReviewTask(task.id)
          const isCurrentAttempt =
            currentTask.status === response.taskStatus &&
            currentTask.validationAttemptId === response.attemptId &&
            currentTask.validationResult === response.result &&
            (response.result === 'correct' || response.result === 'unknown' || currentTask.sourceAttemptId === response.attemptId)
          if (!isCurrentAttempt) {
            setStaleReplayTask(currentTask)
            return
          }
        } catch (error) {
          if (isContentRevisionSupersededError(error)) {
            setResult(response)
            return
          }
          throw error
        }
      }
      setResult(response)
    } catch (error) {
      // Keep every input state and the content-bound key so a retry of this
      // exact request cannot create a second AnswerAttempt after an uncertain
      // first response. Editing the answer deliberately creates a new key.
      if (isContentRevisionSupersededError(error)) {
        setSuperseded(true)
      } else {
        setSubmitError(error instanceof Error ? error.message : '提交复习验证失败')
      }
    } finally {
      setSubmitting(false)
    }
  }

  return {
    question,
    loading,
    loadError,
    answerDraft,
    setAnswerDraft: setAnswerDraftState,
    submitting,
    submitError,
    result,
    staleReplayTask,
    superseded,
    canSubmit,
    submit,
  }
}
