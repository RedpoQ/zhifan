import { useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  CircleAlert,
  FileQuestion,
  FileText,
  Info,
  Lightbulb,
  Loader2,
  RefreshCcw,
  RotateCcw,
  SkipForward,
  Sparkles,
} from 'lucide-react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { isContentRevisionSupersededError } from '@/lib/api-errors'
import {
  generateLearningUnits,
  generateQuestions,
  completeReviewTask,
  getDocumentById,
  getLearningUnits,
  getNextPracticeQuestion,
  getQuestions,
  getReviewTask,
  getReviewValidationQuestion,
  getWeaknessDetail,
  submitAnswer,
  submitReviewValidation,
} from '@/lib/api'
import {
  getCurrentLearningUnit,
  saveCurrentDocument,
  saveCurrentLearningUnit,
} from '@/lib/document-session'
import { getQuestionTypeLabel } from '@/lib/questionTypes'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'
import { formatSourceRef, isTextCorrupted, getCorruptedTextMessage, formatLearningUnitTitle, formatLearningUnitSubtitle, getFileTypeLabel } from '@/lib/utils'
import type {
  AnswerPayload,
  AnswerSubmitResponse,
  DocumentDetailResponse,
  LearningUnitResponse,
  NextPracticeQuestionResponse,
  QuestionResponse,
  ReviewTaskResponse,
  ReviewValidationQuestion,
  ReviewValidationResponse,
  WeaknessItemResponse,
} from '@/lib/api-types'

type WorkbenchViewState =
  | 'loading'
  | 'error'
  | 'answering'
  | 'submitted_not_final'
  | 'submitted_final'
  | 'completed'

type FeedbackTone = {
  label: string
  summary: string
  bannerClassName: string
  iconClassName: string
}

const FEEDBACK_TONE: Record<AnswerSubmitResponse['result'], FeedbackTone> = {
  correct: {
    label: '结果：回答正确',
    summary: '你已经覆盖了当前题目的关键点，可以直接进入下一题。',
    bannerClassName: 'border-[#a7f3d0] bg-[#ecfdf5] text-[#0f766e]',
    iconClassName: 'text-[#0f766e]',
  },
  partial: {
    label: '结果：部分正确',
    summary: '你已经答出了一部分关键内容，但还有遗漏，建议先看反馈再继续。',
    bannerClassName: 'border-[#f3c5aa] bg-[#fff3ed] text-[#b45309]',
    iconClassName: 'text-[#b45309]',
  },
  wrong: {
    label: '结果：回答有误',
    summary: '当前答案与题目关键点偏差较大，建议回看依据后再继续。',
    bannerClassName: 'border-[#f2b8a6] bg-[#ffede9] text-[#93000a]',
    iconClassName: 'text-[#93000a]',
  },
  unknown: {
    label: '结果：暂未明确判定',
    summary: '系统未能稳定判定结果，请结合原文依据和反馈自行复核。',
    bannerClassName: 'border-[var(--border)] bg-white text-[var(--secondary)]',
    iconClassName: 'text-[var(--secondary)]',
  },
}

function buildFeedbackNotes(result: AnswerSubmitResponse): string[] {
  const notes = [FEEDBACK_TONE[result.result].summary]
  const explanation = result.explanation.trim()
  const errorReason = result.errorReason.trim()

  if (explanation) {
    notes.push(explanation)
  }

  if (errorReason) {
    notes.push(errorReason)
  }

  return Array.from(new Set(notes.filter(Boolean)))
}

function buildAnswerDisplay(answerDraft: string) {
  return answerDraft.trim()
}

function buildAnswerPayload(answerDraft: string): AnswerPayload | undefined {
  const text = answerDraft.trim()
  return text ? { text } : undefined
}

function readUnitIdFromState(state: unknown): string | null {
  if (!state || typeof state !== 'object') return null

  const maybeUnitId = (state as { unitId?: unknown }).unitId
  return typeof maybeUnitId === 'string' && maybeUnitId ? maybeUnitId : null
}

export function StudyWorkbenchPage() {
  // Keep all workbench states (including early loading/error/review returns) readable.
  return <div className="min-w-0 w-full [overflow-wrap:anywhere]"><StudyWorkbenchContent /></div>
}

function StudyWorkbenchContent() {
  const params = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const fallbackDocumentId = useCurrentDocumentId()
  const documentId = params.documentId ?? fallbackDocumentId ?? ''
  const reviewTaskId = new URLSearchParams(location.search).get('reviewTaskId')
  // /study 直开时只会从三个来源恢复：
  // 1. URL /study/:documentId
  // 2. react-router state 里的 unitId
  // 3. localStorage 中的 zhifan.current-document / zhifan.current-learning-unit
  const fallbackRequestedUnitId = readUnitIdFromState(location.state) ?? getCurrentLearningUnit(documentId)
  const sourceEvidenceRef = useRef<HTMLDivElement | null>(null)
  const submitRequestIdRef = useRef(0)
  const nextRequestIdRef = useRef(0)
  const nextQuestionInFlightRef = useRef(false)

  const [reviewTask, setReviewTask] = useState<ReviewTaskResponse | null>(null)
  const [reviewTaskLoading, setReviewTaskLoading] = useState(Boolean(reviewTaskId))
  const [reviewTaskError, setReviewTaskError] = useState<string | null>(null)
  const [reviewCompleteLoading, setReviewCompleteLoading] = useState(false)
  const [reviewCompleteError, setReviewCompleteError] = useState<string | null>(null)
  const activeReviewTask = reviewTaskId ? reviewTask : null
  const requestedUnitId = activeReviewTask?.learningUnitId ?? fallbackRequestedUnitId

  const [document, setDocument] = useState<DocumentDetailResponse | null>(null)
  const [docLoading, setDocLoading] = useState(!!documentId)
  const [docError, setDocError] = useState<string | null>(null)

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
    useState<NextPracticeQuestionResponse['selectionReason'] | null>(null)
  const [currentQuestionProgressCounted, setCurrentQuestionProgressCounted] = useState(false)
  const [questionLoading, setQuestionLoading] = useState(false)
  const [nextQuestionLoading, setNextQuestionLoading] = useState(false)
  const [questionError, setQuestionError] = useState<string | null>(null)
  const [revisionError, setRevisionError] = useState<string | null>(null)
  const [questionRetryCount, setQuestionRetryCount] = useState(0)

  const [answerDraft, setAnswerDraft] = useState('')
  const [submittedAnswer, setSubmittedAnswer] = useState('')
  const [submitLoading, setSubmitLoading] = useState(false)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [submissionResult, setSubmissionResult] = useState<AnswerSubmitResponse | null>(null)
  const [submittedWeakness, setSubmittedWeakness] = useState<WeaknessItemResponse | null>(null)
  const [weaknessError, setWeaknessError] = useState<string | null>(null)
  const [hasCompletedRound, setHasCompletedRound] = useState(false)
  const [showHint, setShowHint] = useState(false)

  useEffect(() => {
    if (!reviewTaskId) return

    let cancelled = false
    const taskId = reviewTaskId
    async function loadReviewTask() {
      setReviewTaskLoading(true)
      setReviewTaskError(null)
      try {
        const task = await getReviewTask(taskId)
        if (cancelled) return
        if (task.documentId !== documentId) {
          throw new Error('复习任务与当前资料不匹配，请返回复习队列重新进入')
        }
        setReviewTask(task)
        saveCurrentLearningUnit(task.documentId, task.learningUnitId)
      } catch (error) {
        if (!cancelled) {
          setReviewTask(null)
          setReviewTaskError(error instanceof Error ? error.message : '加载复习任务失败')
        }
      } finally {
        if (!cancelled) setReviewTaskLoading(false)
      }
    }

    void loadReviewTask()
    return () => {
      cancelled = true
    }
  }, [documentId, reviewTaskId])

  useEffect(() => {
    if (!documentId) return

    let cancelled = false

    async function loadDocument() {
      setDocLoading(true)
      setDocError(null)
      try {
        const doc = await getDocumentById(documentId)
        if (!cancelled) {
          setDocument(doc)
          if (doc.status === 'ready' || doc.status === 'processing') saveCurrentDocument({
            id: doc.id,
            title: doc.title,
            fileName: doc.fileName,
            totalPages: doc.pageCount,
            parsedPages: doc.status === 'ready' ? doc.pageCount : 0,
            chunkCount: doc.chunkCount,
            status: doc.status,
          })
        }
      } catch (error) {
        if (!cancelled) {
          setDocError(error instanceof Error ? error.message : '加载文档信息失败')
        }
      } finally {
        if (!cancelled) {
          setDocLoading(false)
        }
      }
    }

    void loadDocument()

    return () => {
      cancelled = true
    }
  }, [documentId])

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
          const generated = await generateLearningUnits(documentId)
          if (cancelled) return
          data = { ...data, units: generated.units }
        }

        if (!cancelled) {
          submitRequestIdRef.current += 1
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

  const currentDocument = document?.id === documentId ? document : null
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

  function handleSelectUnit(unitId: string) {
    if (unitId !== resolvedActiveUnitId) {
      submitRequestIdRef.current += 1
      nextRequestIdRef.current += 1
      nextQuestionInFlightRef.current = false
      setNextQuestionLoading(false)
    }
    saveCurrentLearningUnit(documentId, unitId)
    setActiveUnitId(unitId)
  }

  useEffect(() => {
    submitRequestIdRef.current += 1
    nextRequestIdRef.current += 1
    nextQuestionInFlightRef.current = false

    let cancelled = false

    async function loadQuestions() {
      setNextQuestionLoading(false)
      setSubmitLoading(false)
      setQuestionLoading(false)
      setQuestionError(null)
      setRevisionError(null)
      setQuestions([])
      setQuestionIndex(0)
      setCompletedQuestionCount(null)
      setPracticeSelectionReason(null)
      setCurrentQuestionProgressCounted(false)
      setAnswerDraft('')
      setSubmittedAnswer('')
      setSubmissionResult(null)
      setSubmittedWeakness(null)
      setWeaknessError(null)
      setSubmitError(null)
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
          } else {
            setQuestionError(error instanceof Error ? error.message : '加载检查题失败')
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

  useEffect(() => {
    if (!hasCompletedRound || !documentId) return
    navigate(`/analysis/${documentId}`)
  }, [documentId, hasCompletedRound, navigate])

  const currentQuestion = questions[questionIndex] ?? null
  const unitIndex = activeUnit ? currentUnits.findIndex((unit) => unit.id === activeUnit.id) : -1
  const questionTotal = questions.length
  const currentQuestionNumber = questionTotal === 0 ? 0 : questionIndex + 1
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
  const normalizedCompletedQuestionCount = completedQuestionCount === null
    ? null
    : Math.max(0, Math.min(questionTotal, completedQuestionCount))
  const questionProgressPercent = normalizedCompletedQuestionCount === null
    ? null
    : questionTotal > 0
      ? Math.round((normalizedCompletedQuestionCount / questionTotal) * 100)
      : 0
  const sourceRefs = submittedWeakness?.sourceRefs.length
    ? submittedWeakness.sourceRefs
    : submissionResult?.sourceRefs ?? []
  const hintText = submissionResult?.explanation.trim() ?? ''

  const workbenchState: WorkbenchViewState = useMemo(() => {
    if (docLoading || unitsLoading || hasCompletedRound) return hasCompletedRound ? 'completed' : 'loading'
    if (docError || unitsError) return 'error'
    if (submissionResult) return isFinalQuestion ? 'submitted_final' : 'submitted_not_final'
    return 'answering'
  }, [docError, docLoading, hasCompletedRound, isFinalQuestion, submissionResult, unitsError, unitsLoading])

  async function handleSubmitAnswer(action?: 'skip') {
    if (!currentQuestion || submitLoading || nextQuestionInFlightRef.current || nextQuestionLoading) return

    const submitRequestId = submitRequestIdRef.current + 1
    submitRequestIdRef.current = submitRequestId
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

    setSubmitLoading(true)
    setSubmitError(null)
    setWeaknessError(null)

    try {
      const result = action === 'skip'
        ? await submitAnswer(currentQuestion.id, '', undefined, 'skip')
        : await submitAnswer(currentQuestion.id, normalizedAnswer, payload)
      if (!isCurrentSubmitRequest()) return
      setSubmittedAnswer(normalizedAnswer)
      setSubmissionResult(result)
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
      setSubmitError(error instanceof Error ? error.message : '提交答案失败')
    } finally {
      if (submitRequestIdRef.current === submitRequestId) {
        setSubmitLoading(false)
      }
    }
  }

  function resetSubmissionState(nextDraft = '') {
    setAnswerDraft(nextDraft)
    setSubmittedAnswer('')
    setSubmissionResult(null)
    setSubmittedWeakness(null)
    setWeaknessError(null)
    setSubmitError(null)
    setShowHint(false)
  }

  function applyNextQuestionState(
    nextIndex: number | null,
    nextAnsweredCount: number | null,
    nextSelectionReason: NextPracticeQuestionResponse['selectionReason'] | null,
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
    setSubmitLoading(false)
    nextQuestionInFlightRef.current = false
    setNextQuestionLoading(false)
  }

  async function handleNextQuestion() {
    if (isFinalQuestion || questionTotal === 0 || !activeUnit || nextQuestionInFlightRef.current) return
    nextQuestionInFlightRef.current = true
    const requestedUnitId = activeUnit.id
    const nextRequestId = nextRequestIdRef.current + 1
    nextRequestIdRef.current = nextRequestId
    submitRequestIdRef.current += 1
    setNextQuestionLoading(true)
    setCompletedQuestionCount(null)
    setPracticeSelectionReason(null)
    setCurrentQuestionProgressCounted(false)
    try {
      const nextPractice = await getNextPracticeQuestion(requestedUnitId)
      if (
        nextRequestIdRef.current !== nextRequestId
        || activePracticeContextRef.current.unitId !== requestedUnitId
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
        || activePracticeContextRef.current.unitId !== requestedUnitId
      ) return
      if (isContentRevisionSupersededError(error)) {
        setRevisionError(error.message)
        return
      }
      applyNextQuestionState(null, null, null)
    } finally {
      if (nextRequestIdRef.current === nextRequestId && nextQuestionInFlightRef.current) {
        nextQuestionInFlightRef.current = false
        setNextQuestionLoading(false)
      }
    }
  }

  function handleRetryAnswer() {
    if (nextQuestionInFlightRef.current || nextQuestionLoading) return
    submitRequestIdRef.current += 1
    setSubmitLoading(false)
    resetSubmissionState(submittedAnswer)
  }

  function handleToggleHint() {
    if (nextQuestionInFlightRef.current) return
    setShowHint((open) => !open)
  }

  function handleQueueWeakness() {
    if (nextQuestionInFlightRef.current) return
    navigate(`/weakness/document/${documentId}`)
  }

  function handleFinishRound() {
    setHasCompletedRound(true)
  }

  async function handleCompleteReviewAction() {
    if (!activeReviewTask || activeReviewTask.status !== 'in_progress' || reviewCompleteLoading) return
    setReviewCompleteLoading(true)
    setReviewCompleteError(null)
    try {
      const updated = await completeReviewTask(activeReviewTask.id)
      setReviewTask(updated)
      navigate(`/weakness/document/${updated.documentId}`)
    } catch (error) {
      if (isContentRevisionSupersededError(error)) {
        setRevisionError(error.message)
        return
      }
      setReviewCompleteError(error instanceof Error ? error.message : '完成回看失败')
    } finally {
      setReviewCompleteLoading(false)
    }
  }

  function scrollToEvidence() {
    const sourceUnitId = currentQuestion?.learningUnitId ?? resolvedActiveUnitId
    if (documentId && sourceUnitId) {
      const chunk = sourceRefs[0]?.chunkId
      navigate(`/read/${documentId}/${sourceUnitId}${chunk ? `?chunkId=${encodeURIComponent(chunk)}` : ''}`)
    }
  }

  const answerPayload = currentQuestion ? buildAnswerPayload(answerDraft) : undefined
  const answerDisplay = currentQuestion ? buildAnswerDisplay(answerDraft) : ''
  const canSubmitAnswer = Boolean(answerDisplay.trim() || answerPayload)
  const wasSkipped = submissionResult?.observation?.observationKind === 'skip'

  const feedbackNotes = buildFeedbackNotes(
    submissionResult ?? {
      attemptId: '',
      result: 'unknown',
      missingPoints: [],
      errorReason: '',
      weaknessItemId: null,
      evaluation: {},
      explanation: '',
      sourceRefs: [],
    },
  )

  if (docLoading || (documentId && document !== null && document.id !== documentId)) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-[var(--secondary)]">正在加载文档信息...</span>
      </div>
    )
  }

  if (reviewTaskLoading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-[var(--secondary)]">正在恢复复习任务...</span>
      </div>
    )
  }

  if (reviewTaskId && (reviewTaskError || !reviewTask)) {
    return (
      <div className="rounded-[28px] border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center">
        <p className="text-sm text-[var(--error-text)]">{reviewTaskError ?? '复习任务不存在'}</p>
        <Button asChild variant="secondary" className="mt-4 rounded-lg">
          <Link to={documentId ? `/weakness/document/${documentId}` : '/weakness'}>返回复习队列</Link>
        </Button>
      </div>
    )
  }

  if (revisionError) {
    return (
      <div className="rounded-[28px] border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center">
        {submissionResult ? (
          <>
            <p className="text-base font-semibold text-[var(--ink)]">本次作答已保存</p>
            <p role="status" className="mt-2 text-sm text-[var(--error-text)]">
              {FEEDBACK_TONE[submissionResult.result].label}。资料随后重新解析，旧学习内容不能继续执行。
            </p>
          </>
        ) : (
          <p role="alert" className="text-sm text-[var(--error-text)]">{revisionError}</p>
        )}
        <Button asChild variant="secondary" className="mt-4 rounded-lg">
          <Link to={`/analysis/${documentId}`}>返回当前学习地图</Link>
        </Button>
      </div>
    )
  }

  if (!documentId) {
    return (
      <div className="rounded-[28px] border border-[var(--border)] bg-white p-8 text-center">
        <p className="text-base font-semibold text-[var(--ink)]">缺少资料上下文</p>
        <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
          请先从资料中心上传资料，或从学习地图选择资料后再进入学习工作台。
        </p>
        <Button asChild className="mt-5 rounded-lg bg-[#0037b0] hover:bg-[#1d4ed8]">
          <Link to="/">返回资料中心</Link>
        </Button>
      </div>
    )
  }

  if (docError || !currentDocument) {
    return (
      <div className="rounded-[28px] border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center">
        <p className="text-sm text-[var(--error-text)]">{docError ?? '文档不存在'}</p>
        <Button asChild variant="secondary" className="mt-4 rounded-lg">
          <Link to="/">返回资料中心</Link>
        </Button>
      </div>
    )
  }

  if (unitsLoading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-[var(--secondary)]">正在加载学习单元...</span>
      </div>
    )
  }

  if (unitsError) {
    return (
      <div className="rounded-[28px] border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center">
        <p className="text-sm text-[var(--error-text)]">{unitsError}</p>
        <Button
          variant="secondary"
          className="mt-4 rounded-lg"
          onClick={() => setUnitsRetryCount((count) => count + 1)}
        >
          重试
        </Button>
      </div>
    )
  }

  if (currentUnits.length === 0) {
    return (
      <div className="rounded-[28px] border border-[var(--border)] bg-white p-8 text-center">
        <FileQuestion className="mx-auto h-10 w-10 text-[var(--secondary)]" />
        <p className="mt-4 text-base font-semibold text-[var(--ink)]">暂无学习单元</p>
        <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
          当前资料还没有可训练的学习单元，请先返回学习地图确认分析结果。
        </p>
        <Button asChild className="mt-5 rounded-lg bg-[#0037b0] hover:bg-[#1d4ed8]">
          <Link to={`/analysis/${documentId}`}>返回学习地图</Link>
        </Button>
      </div>
    )
  }

  if (!activeUnit) {
    const requestedUnitIsHistorical = Boolean(
      fallbackRequestedUnitId
      && !unitsLoading
      && !unitsError
      && currentUnits.length > 0
      && !currentUnits.some((unit) => unit.id === fallbackRequestedUnitId),
    )
    return (
      <div className="rounded-[28px] border border-[var(--border)] bg-white p-8 text-center">
        <p className="text-base font-semibold text-[var(--ink)]">
          {requestedUnitIsHistorical ? '之前选择的学习单元已失效' : '尚未选择学习单元'}
        </p>
        <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
          {requestedUnitIsHistorical
            ? '资料已重新解析，旧学习单元不能继续执行。请从当前学习地图选择一个学习单元。'
            : '请先从学习地图选择一个学习单元。'}
        </p>
        <Button asChild className="mt-5 rounded-lg bg-[#0037b0] hover:bg-[#1d4ed8]">
          <Link to={`/analysis/${documentId}`}>返回学习地图</Link>
        </Button>
      </div>
    )
  }

  if (workbenchState === 'completed') {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-[var(--secondary)]">正在返回学习地图...</span>
      </div>
    )
  }

  if (activeReviewTask) {
    if (activeReviewTask.status === 'awaiting_validation') {
      return <ReviewValidationView task={activeReviewTask} />
    }
    const hasPersistedValidationResult =
      (activeReviewTask.status === 'validated' &&
        activeReviewTask.validationResult === 'correct') ||
      (activeReviewTask.status === 'pending' &&
        activeReviewTask.validationResult !== null &&
        activeReviewTask.validationResult !== 'correct')
    if (hasPersistedValidationResult && activeReviewTask.validationFeedback) {
      return <PersistedValidationResult task={activeReviewTask} />
    }
    return (
      <ReviewLearningUnitView
        task={activeReviewTask}
        unit={activeUnit}
        completing={reviewCompleteLoading}
        error={reviewCompleteError}
        onComplete={() => void handleCompleteReviewAction()}
      />
    )
  }

  return (
    <div className="min-h-0 min-w-0 w-full bg-[#f7f9fc] pb-24">
      <header className="sticky top-0 z-20 border-b border-[var(--border-strong)] bg-[#faf8ff] px-7 py-4 backdrop-blur">
        <div className="flex flex-wrap items-center justify-between gap-6">
          <div className="flex min-w-0 items-center gap-3">
            <FileText className="h-6 w-6 shrink-0 text-[#747686]" />
            <h1 className="truncate text-[22px] font-bold leading-[30px] text-[#1a1b23]">
              {currentDocument.title}
            </h1>
            {getFileTypeLabel(currentDocument.fileName) ? (
              <span className="shrink-0 whitespace-nowrap rounded border border-[#f2b8a6] bg-[#fff3ed] px-2 py-0.5 text-[10px] font-bold text-[#b91c1c]">
                {getFileTypeLabel(currentDocument.fileName)}
              </span>
            ) : null}
          </div>

          <div className="flex flex-wrap items-center gap-6 text-sm">
            <div className="flex items-center gap-4">
              <span className="text-[12px] font-semibold text-[#434655]">学习进度</span>
              <div className="h-1.5 w-32 overflow-hidden rounded-full bg-[#e2e1ed]">
                {questionProgressPercent === null ? null : (
                  <div
                    className="h-full rounded-full bg-[#0037b0]"
                    style={{ width: `${questionProgressPercent}%` }}
                  />
                )}
              </div>
              <span className="text-[12px] font-semibold text-[#1a1b23]">
                {questionProgressPercent === null ? '—' : `${questionProgressPercent}%`}
              </span>
            </div>

            <span className="text-[12px] font-semibold text-[#1a1b23]">
              本轮 {currentQuestionNumber} / {Math.max(questionTotal, 0)}
            </span>

            <Button
              asChild
              variant="secondary"
              className="rounded-lg border-[#d4ddeb] px-4 py-2 text-[#1a1b23] hover:bg-[#e8e7f3]"
            >
              <Link to={`/analysis/${documentId}`}>
                <ArrowLeft className="mr-2 h-4 w-4" />
                返回学习地图
              </Link>
            </Button>
          </div>
        </div>
      </header>

      <main className="px-7 pb-24 pt-6">
        <nav className="mb-4 flex flex-wrap gap-4 text-sm text-[#0037b0]">
          {resolvedActiveUnitId && <><Link to={`/read/${documentId}/${resolvedActiveUnitId}`}>阅读完整正文</Link>
            <Link to={`/recall/${documentId}/${resolvedActiveUnitId}`}>无 Key 主动回忆与自主核对</Link><Link to={`/recall/${documentId}/${resolvedActiveUnitId}?mode=ai`}>AI 学习任务</Link></>}
          <Link to={`/history/${documentId}`}>资料学习历史</Link>
        </nav>
        <div className="relative flex flex-wrap items-center gap-2 py-1 text-[12px] font-semibold">
          <span className="text-[#434655]">当前阶段：</span>
          <span className="font-bold text-[#0037b0]">
            {workbenchState === 'answering' ? '主动回忆' : '查看反馈'}
          </span>

          <div className="ml-4">
            <button
              type="button"
              className="flex items-center gap-1 text-[#434655] transition-colors hover:text-[#0037b0]"
              aria-expanded={showUnitList}
              aria-controls="study-unit-list"
              onClick={() => setShowUnitList((open) => !open)}
            >
              <span>
                当前单元 {unitIndex + 1} / {currentUnits.length} · 查看全部单元
              </span>
              <ChevronDown className="h-4 w-4" />
            </button>

            {showUnitList ? (
              <div id="study-unit-list" className="absolute left-0 top-full z-30 mt-2 max-h-[min(24rem,50dvh)] w-[min(18rem,calc(100vw-3.5rem))] overflow-y-auto rounded-xl border border-[var(--border-strong)] bg-[#faf8ff] p-4 shadow-lg sm:left-36">
                <h5 className="mb-3 text-[12px] font-semibold text-[#1a1b23]">
                  学习地图（{currentUnits.length} 个单元）
                </h5>
                <div className="flex flex-col gap-2">
                          {currentUnits.map((unit, index) => {
                            const active = unit.id === activeUnit.id
                            return (
                              <button
                                key={unit.id}
                                type="button"
                                onClick={() => {
                                  handleSelectUnit(unit.id)
                                  setShowUnitList(false)
                                }}
                        className={[
                          'flex items-center justify-between rounded-lg p-2 text-left transition-colors',
                          active ? 'bg-[#dce1ff]/40' : 'hover:bg-[#ededf9]',
                        ].join(' ')}
                      >
                        <div className="flex min-w-0 flex-1 items-center gap-2">
                          <span className={active ? 'text-[12px]' : 'text-[12px] text-[#9ca3af]'}>
                            {index + 1}.
                          </span>
                          <div className="min-w-0">
                            <span className={active ? 'text-[13px] font-bold text-[#1a1b23]' : 'text-[13px] text-[#1a1b23]'}>
                              {formatLearningUnitTitle(unit.title, index)}
                            </span>
                            {formatLearningUnitSubtitle(unit.title, currentDocument?.title) && (
                              <p className="text-[10px] text-[#9ca3af] truncate">
                                {formatLearningUnitSubtitle(unit.title, currentDocument?.title)}
                              </p>
                            )}
                          </div>
                        </div>
                        <span className={active ? 'shrink-0 text-[10px] text-[#0037b0]' : 'shrink-0 text-[10px] text-[#9ca3af]'}>
                          {active ? '训练中' : '未开始'}
                        </span>
                      </button>
                    )
                  })}
                </div>
              </div>
            ) : null}
          </div>
        </div>

        <div className="mt-8 grid grid-cols-1 items-start gap-8 lg:grid-cols-3">
          <div className="flex flex-col gap-6 lg:col-span-2">
            <div className="rounded-xl border border-[var(--border-strong)] bg-[#faf8ff] p-10">
              <div className="mb-4">
                <span className="text-[12px] font-semibold text-[#6b7280]">当前学习单元：{formatLearningUnitTitle(activeUnit.title)}</span>
                {formatLearningUnitSubtitle(activeUnit.title, currentDocument?.title) && (
                  <p className="mt-0.5 text-[11px] text-[#9ca3af]">
                    {formatLearningUnitSubtitle(activeUnit.title, currentDocument?.title)}
                  </p>
                )}
              </div>

              <div className="mb-8 flex items-center gap-3">
                <span className="rounded-md bg-[#dce1ff] px-3 py-1 text-[12px] font-semibold text-[#0037b0]">
                  题型：{getQuestionTypeLabel(currentQuestion?.type)}
                </span>
                <span className="text-[12px] font-semibold text-[#434655]">
                  第 {currentQuestionNumber} / {Math.max(questionTotal, 0)} 题
                </span>
              </div>

              {questionLoading ? (
                <div className="flex min-h-[320px] items-center justify-center">
                  <Loader2 className="h-5 w-5 animate-spin text-[#0037b0]" />
                  <span className="ml-2 text-sm text-[#434655]">正在加载检查题...</span>
                </div>
              ) : null}

              {questionError && !questionLoading ? (
                <div className="rounded-lg border border-[var(--error-border)] bg-[var(--error-bg)] px-5 py-5">
                  <p className="text-sm text-[var(--error-text)]">{questionError}</p>
                  <Button
                    variant="secondary"
                    className="mt-4 rounded-lg border-[#d4ddeb] hover:bg-[#e8e7f3]"
                    onClick={() => setQuestionRetryCount((count) => count + 1)}
                  >
                    <RefreshCcw className="mr-2 h-4 w-4" />
                    重新加载题目
                  </Button>
                </div>
              ) : null}

              {!questionLoading && !questionError && !currentQuestion ? (
                <div className="rounded-lg border border-[var(--border-strong)] bg-[#f3f2fe] px-5 py-6 text-center text-sm text-[#434655]">
                  当前学习单元没有可用题目。
                </div>
              ) : null}

              {currentQuestion && !questionLoading && !questionError ? (
                <>
                  {submissionResult ? (
                    <>
                      <h2 className="mb-3 text-[28px] font-bold leading-[36px] text-[#1a1b23]">你的回答</h2>
                      <p className="mb-8 text-[14px] leading-[22px] text-[#434655]">
                        提示：{hintText || '本题未提供额外提示'}
                      </p>
                      <div className="mb-8 rounded-lg border border-[var(--border-strong)] bg-[#f3f6fb] p-5 text-[14px] leading-[28px] text-[#1a1b23]">
                        {submittedAnswer}
                      </div>
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex flex-wrap gap-3">
                          <Button
                            type="button"
                            variant="secondary"
                            className="rounded-lg border-[#d4ddeb] px-4 py-2 text-[#434655] hover:bg-[#ededf9]"
                            disabled={nextQuestionLoading}
                            onClick={handleRetryAnswer}
                          >
                            <RotateCcw className="mr-2 h-4 w-4" />
                            重新作答
                          </Button>
                          <Button
                            type="button"
                            variant="secondary"
                            className="rounded-lg border-[#d4ddeb] px-4 py-2 text-[#434655] hover:bg-[#ededf9]"
                            onClick={scrollToEvidence}
                          >
                            <BookOpen className="mr-2 h-4 w-4" />
                            查看原文依据
                          </Button>
                        </div>
                      </div>
                    </>
                  ) : (
                    <>
                      <h2 className="mb-6 text-[28px] font-bold leading-[36px] text-[#1a1b23]">
                        {currentQuestion.stem}
                      </h2>
                      <p className="mb-8 text-[14px] leading-[22px] text-[#434655]">
                        提示：先用自己的话回答，提交后再查看解析。
                      </p>

                      <div className="relative mb-8">
                        <div className="mb-3 flex items-center justify-between gap-3">
                          <h3 className="text-[18px] font-[650] leading-[26px] text-[#1a1b23]">你的回答</h3>
                          <span className="text-[13px] text-[#6b7280]">支持 Markdown 格式</span>
                        </div>

                        <textarea
                          id="study-answer"
                          className="min-h-[200px] w-full rounded-lg border border-[var(--border-strong)] bg-white p-5 text-[14px] leading-[28px] text-[#1a1b23] outline-none transition-all focus:border-[#0037b0] focus:ring-2 focus:ring-[#0037b0]/20"
                          value={answerDraft}
                          disabled={nextQuestionLoading}
                          onChange={(event) => {
                            if (!nextQuestionInFlightRef.current) setAnswerDraft(event.target.value)
                          }}
                          placeholder="写下你的理解，不用担心写得好坏……"
                        />
                      </div>

                      {showHint ? (
                        <div className="mb-6 rounded-lg border border-[var(--border-strong)] bg-[#f3f2fe] p-4">
                          <p className="text-[12px] font-semibold text-[#1a1b23]">提示</p>
                          <p className="mt-2 text-[13px] leading-[22px] text-[#434655]">
                            请先尝试独立回忆本题关键点，提交后再查看完整解析。
                          </p>
                        </div>
                      ) : null}

                      {submitError ? (
                        <p className="mb-4 text-sm text-[var(--error-text)]">{submitError}</p>
                      ) : null}

                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex flex-wrap gap-3">
                          <Button
                            type="button"
                            variant="secondary"
                            className="rounded-lg border-[#d4ddeb] px-4 py-2 text-[#434655] hover:bg-[#ededf9]"
                            disabled={nextQuestionLoading}
                            onClick={handleToggleHint}
                          >
                            <Lightbulb className="mr-2 h-4 w-4" />
                            {showHint ? '收起提示' : '查看提示'}
                          </Button>

                          <Button
                            type="button"
                            variant="secondary"
                            className="rounded-lg border-[#d4ddeb] px-4 py-2 text-[#434655] hover:bg-[#ededf9]"
                            disabled={submitLoading || nextQuestionLoading}
                            onClick={() => void handleSubmitAnswer('skip')}
                          >
                            <SkipForward className="mr-2 h-4 w-4" />
                            跳过本题
                          </Button>
                        </div>

                        <Button
                          type="button"
                          className="rounded-lg bg-[#0037b0] px-8 py-3 text-[12px] font-semibold text-white hover:bg-[#1d4ed8]"
                          disabled={!canSubmitAnswer || submitLoading || nextQuestionLoading}
                          onClick={() => void handleSubmitAnswer()}
                        >
                          {submitLoading ? '提交中...' : '提交答案'}
                          <CheckCircle2 className="ml-2 h-4 w-4" />
                        </Button>
                      </div>
                    </>
                  )}
                </>
              ) : null}
            </div>
          </div>

          <div className="flex flex-col gap-6 lg:col-span-1">
            {submissionResult ? (
              <div className="rounded-xl border border-[var(--border-strong)] bg-[#faf8ff] p-6">
                <div
                  className={[
                    'mb-6 flex items-start gap-3 rounded-lg border p-4',
                    wasSkipped
                      ? 'border-[#f3c5aa] bg-[#fff3ed] text-[#b45309]'
                      : FEEDBACK_TONE[submissionResult.result].bannerClassName,
                  ].join(' ')}
                >
                  <CircleAlert className={['mt-0.5 h-6 w-6 shrink-0', wasSkipped ? 'text-[#b45309]' : FEEDBACK_TONE[submissionResult.result].iconClassName].join(' ')} />
                  <div>
                    <p className="text-[12px] font-bold">{wasSkipped ? '已记录跳过本题' : FEEDBACK_TONE[submissionResult.result].label}</p>
                    <div className="mt-1 space-y-2 text-[10px] leading-[18px] opacity-90">
                      {wasSkipped ? (
                        <>
                          <p>本次未作答，没有产生可判定的表现结果。</p>
                        </>
                      ) : (
                        feedbackNotes.map((note) => (
                          <p key={note}>{note}</p>
                        ))
                      )}
                    </div>
                  </div>
                </div>

                {!wasSkipped && submissionResult.result !== 'unknown' && <div className="mb-6">
                  <h4 className="mb-3 text-[12px] font-bold text-[#1a1b23]">你遗漏了</h4>
                  {submissionResult.missingPoints.length > 0 ? (
                    <ul className="flex flex-col gap-2">
                      {submissionResult.missingPoints.map((point) => (
                        <li key={point} className="flex items-start gap-2 text-[13px] text-[#434655]">
                          <span className="mt-0.5 text-[#ba1a1a]">×</span>
                          <span>{point}</span>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-[13px] text-[#434655]">当前回答没有新增遗漏点。</p>
                  )}
                </div>}

                <div ref={sourceEvidenceRef} className="mb-6 border-t border-[var(--border-strong)] pt-4">
                  <h4 className="mb-3 text-[12px] font-bold text-[#1a1b23]">本题依据</h4>
                  {sourceRefs.length > 0 ? (
                    <div className="space-y-3">
                      {sourceRefs.map((source, index) => (
                        <div key={`${source.chunkId ?? 'chunk'}-${index}`} className="rounded-lg bg-[#f3f2fe] p-3">
                          <div className="flex justify-between gap-3 text-[10px] font-bold text-[#0037b0]">
                            <Link to={`/read/${documentId}/${currentQuestion?.learningUnitId ?? resolvedActiveUnitId}?chunkId=${encodeURIComponent(source.chunkId)}`}>{formatSourceRef(source, currentDocument?.fileName)} · 打开原文</Link>
                          </div>
                          <p className="mt-2 text-[13px] italic leading-[28px] text-[#434655]">
                            {isTextCorrupted(source.excerpt)
                              ? getCorruptedTextMessage()
                              : `"${source.excerpt?.trim()}"`}
                          </p>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="rounded-lg border border-dashed border-[var(--border)] px-4 py-4 text-[13px] text-[#434655]">
                      本题暂无原文依据。
                    </div>
                  )}
                </div>

                <div className="border-t border-[var(--border-strong)] pt-4">
                  <h4 className="mb-3 text-[12px] font-bold text-[#1a1b23]">新增未掌握点</h4>
                  {submittedWeakness ? (
                    <div className="rounded-lg border border-[#f2b8a6] bg-[#fff3ed] p-3">
                      <div className="mb-2 flex items-center gap-2 text-[#ba1a1a]">
                        <Sparkles className="h-4 w-4" />
                        <span className="text-[12px] font-bold">
                          {submittedWeakness.concept || '未掌握内容'}
                        </span>
                      </div>
                      <p className="mb-2 text-[11px] leading-[20px] text-[#434655]">
                        {submittedWeakness.missingPoint || '暂无缺失描述'}
                      </p>
                      <div className="mb-3 text-[10px] text-[#6b7280]">
                        {submittedWeakness.sourceRefs[0]
                          ? `来源：${formatSourceRef(submittedWeakness.sourceRefs[0], currentDocument?.fileName)}`
                          : '来源待补充'}
                      </div>
                      <Button
                        type="button"
                        className="w-full rounded-lg bg-[#dce1ff] py-2 text-[#001551] hover:bg-[#c9d3ff]"
                        disabled={nextQuestionLoading}
                        onClick={handleQueueWeakness}
                      >
                        查看已有复习队列
                      </Button>
                    </div>
                  ) : submissionResult.weaknessItemId ? (
                    <div className="rounded-lg border border-[var(--error-border)] bg-[var(--error-bg)] px-4 py-4 text-[13px] text-[var(--error-text)]">
                      {weaknessError ?? '未掌握点已生成，但详情暂时加载失败。'}
                    </div>
                  ) : (
                    <div className="rounded-lg border border-dashed border-[var(--border)] px-4 py-4 text-[13px] text-[#434655]">
                      本题未新增未掌握点。
                    </div>
                  )}
                </div>
              </div>
            ) : (
              <div className="rounded-xl border border-[var(--border-strong)] bg-[#f3f2fe] p-6">
                <div className="mb-4 flex items-center gap-2 text-[#0037b0]">
                  <Info className="h-5 w-5" />
                  <h4 className="text-[12px] font-bold">学习指南</h4>
                </div>
                <p className="text-[13px] leading-[20px] text-[#434655]">
                  提交后查看系统反馈、原文依据、新增未掌握点
                </p>
              </div>
            )}
          </div>
        </div>
      </main>

      <footer className="fixed bottom-0 left-0 right-0 z-20 border-t border-[var(--border-strong)] bg-[#faf8ff] px-7 py-3 md:left-60">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <Button
            variant="secondary"
            disabled
            className="rounded-lg border-[#d4ddeb] px-4 py-2 text-[#1a1b23] hover:bg-[#e8e7f3]"
          >
            <ArrowLeft className="mr-2 h-4 w-4" />
            上一题
          </Button>

          <div className="flex min-w-0 max-w-sm flex-1 basis-48 items-center gap-4">
            <span className="shrink-0 whitespace-nowrap text-[12px] font-semibold text-[#434655]">
              本轮 {currentQuestionNumber} / {Math.max(questionTotal, 0)}
            </span>
            <div
              className="flex min-w-0 flex-1 items-center"
              role="progressbar"
              aria-label="本轮完成进度"
              aria-valuemin={0}
              aria-valuemax={Math.max(questionTotal, 0)}
              aria-valuenow={normalizedCompletedQuestionCount ?? undefined}
              aria-valuetext={normalizedCompletedQuestionCount === null
                ? '完成进度不可用'
                : `已完成 ${normalizedCompletedQuestionCount} / ${Math.max(questionTotal, 0)} 题`}
            >
              {Array.from({ length: Math.max(questionTotal, 1) }).map((_, index) => (
                <div
                  key={`progress-${index}`}
                  className={[
                    'h-1.5 min-w-0 max-w-8 flex-1 rounded-full shadow-[inset_0_0_0_1px_#faf8ff]',
                    normalizedCompletedQuestionCount !== null && index < normalizedCompletedQuestionCount
                      ? 'bg-[#0037b0]'
                      : 'bg-[#e2e1ed]',
                  ].join(' ')}
                />
              ))}
            </div>
          </div>

          {workbenchState === 'answering' ? (
            <button
              type="button"
              disabled
              className="cursor-not-allowed rounded-lg bg-[#e2e1ed] px-4 py-2 text-[12px] font-semibold text-[#747686]"
            >
              下一题
              <ArrowRight className="ml-2 inline h-4 w-4" />
            </button>
          ) : null}

          {workbenchState === 'submitted_not_final' ? (
            <Button
              type="button"
              className="rounded-lg bg-[#0037b0] px-4 py-2 text-[12px] font-semibold text-white hover:bg-[#1d4ed8]"
              disabled={nextQuestionLoading}
              onClick={() => void handleNextQuestion()}
            >
              下一题
              <ArrowRight className="ml-2 h-4 w-4" />
            </Button>
          ) : null}

          {workbenchState === 'submitted_final' ? (
            <div className="flex flex-wrap items-center gap-4">
              <Link className="text-[12px] text-[#434655] transition-colors hover:text-[#0037b0]" to={`/weakness/document/${documentId}`}>
                查看复习队列
              </Link>
              <Link className="text-[12px] text-[#434655] transition-colors hover:text-[#0037b0]" to={`/analysis/${documentId}`}>
                返回学习地图
              </Link>
              <Button
                type="button"
                className="rounded-lg bg-[#0037b0] px-4 py-2 text-[12px] font-semibold text-white hover:bg-[#1d4ed8]"
                onClick={handleFinishRound}
              >
                完成本轮
                <CheckCircle2 className="ml-2 h-4 w-4" />
              </Button>
            </div>
          ) : null}
        </div>
      </footer>
    </div>
  )
}

function ReviewLearningUnitView({
  task,
  unit,
  completing,
  error,
  onComplete,
}: {
  task: ReviewTaskResponse
  unit: LearningUnitResponse
  completing: boolean
  error: string | null
  onComplete: () => void
}) {
  const queuePath = `/weakness/document/${task.documentId}`

  return (
    <div className="space-y-6 pb-10">
      <header className="rounded-2xl border border-blue-200 bg-blue-50 p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="text-sm font-semibold text-blue-700">复习任务 · 回看学习单元</p>
            <h1 className="mt-2 text-2xl font-semibold text-gray-900">
              {formatLearningUnitTitle(unit.title)}
            </h1>
            <p className="mt-3 text-sm leading-7 text-gray-600">
              复习原因：{task.missingPoint || task.errorReason || task.concept}
            </p>
          </div>
          <Button asChild variant="secondary">
            <Link to={queuePath}>
              <ArrowLeft className="mr-2 h-4 w-4" />
              返回复习队列
            </Link>
          </Button>
        </div>
      </header>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
        <main className="space-y-6">
          <section className="rounded-2xl border border-gray-200 bg-white p-6">
            <h2 className="text-lg font-semibold text-gray-900">单元摘要</h2>
            <p className="mt-3 text-sm leading-7 text-gray-600">{unit.summary || '当前单元暂无摘要。'}</p>
          </section>

          <section className="rounded-2xl border border-gray-200 bg-white p-6">
            <h2 className="text-lg font-semibold text-gray-900">本次需要回看的关键点</h2>
            {unit.keyPoints.length > 0 ? (
              <ul className="mt-4 space-y-3 text-sm leading-7 text-gray-600">
                {unit.keyPoints.map((point) => <li key={point}>· {point}</li>)}
              </ul>
            ) : (
              <p className="mt-3 text-sm text-gray-500">暂无结构化关键点，请结合原文依据回看。</p>
            )}
          </section>

          {unit.difficulties.length > 0 ? (
            <section className="rounded-2xl border border-amber-200 bg-amber-50 p-6">
              <h2 className="text-lg font-semibold text-gray-900">注意这些易错或困难内容</h2>
              <ul className="mt-4 space-y-3 text-sm leading-7 text-gray-700">
                {unit.difficulties.map((item) => <li key={item}>· {item}</li>)}
              </ul>
            </section>
          ) : null}
        </main>

        <aside className="space-y-6">
          <section className="rounded-2xl border border-gray-200 bg-white p-5">
            <h2 className="font-semibold text-gray-900">原文依据</h2>
            <div className="mt-4 space-y-4">
              {unit.sourceRefs.map((source) => (
                <div key={source.chunkId} className="rounded-xl bg-gray-50 p-4">
                  <Link className="text-xs font-semibold text-blue-700" to={`/read/${unit.documentId}/${unit.id}?chunkId=${encodeURIComponent(source.chunkId)}`}>查看原文依据（来源位置以阅读器为准）</Link>
                  <p className="mt-2 text-sm leading-6 text-gray-600">{source.excerpt}</p>
                </div>
              ))}
              {unit.sourceRefs.length === 0 ? <p className="text-sm text-gray-500">暂无原文依据。</p> : null}
            </div>
          </section>

          <section className="rounded-2xl border border-gray-200 bg-white p-5">
            <h2 className="font-semibold text-gray-900">任务状态</h2>
            {task.status === 'awaiting_validation' ? (
              <div className="mt-4 rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-sm leading-6 text-emerald-700">
                <p>复习动作已完成</p>
                <p>等待再次验证</p>
              </div>
            ) : task.status === 'in_progress' ? (
              <p className="mt-3 text-sm leading-6 text-gray-600">
                回看完成后点击下方按钮。系统只记录回看动作，不会直接标记掌握。
              </p>
            ) : (
              <p className="mt-3 text-sm leading-6 text-amber-700">
                任务尚未开始，请返回复习队列点击“开始复习”。
              </p>
            )}

            {error ? <p role="alert" className="mt-4 text-sm text-red-700">{error}</p> : null}

            {task.status === 'in_progress' ? (
              <Button type="button" className="mt-5 w-full" disabled={completing} onClick={onComplete}>
                <CheckCircle2 className="mr-2 h-4 w-4" />
                {completing ? '正在保存...' : '完成本次回看'}
              </Button>
            ) : (
              <Button asChild variant="secondary" className="mt-5 w-full">
                <Link to={queuePath}>返回复习队列</Link>
              </Button>
            )}
          </section>
        </aside>
      </div>
    </div>
  )
}

function ReviewValidationView({ task }: { task: ReviewTaskResponse }) {
  const [question, setQuestion] = useState<ReviewValidationQuestion | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [answerDraft, setAnswerDraft] = useState('')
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

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center text-sm text-gray-500">
        <Loader2 className="mr-3 h-5 w-5 animate-spin" />
        正在恢复复习验证题...
      </div>
    )
  }

  if (loadError || !question) {
    return (
      <section className="rounded-2xl border border-red-200 bg-red-50 p-6 text-center">
        <p role="alert" className="text-sm text-red-700">{loadError ?? '验证题不存在'}</p>
        <Button asChild variant="secondary" className="mt-4">
          <Link to={`/weakness/document/${task.documentId}`}>返回复习队列</Link>
        </Button>
      </section>
    )
  }

  if (superseded) {
    return (
      <section className="rounded-2xl border border-red-200 bg-red-50 p-6 text-center">
        <p role="alert" className="text-sm text-red-700">资料已重新解析，旧学习内容不能继续执行，请返回当前资料。</p>
        <Button asChild variant="secondary" className="mt-4">
          <Link to={`/weakness/document/${task.documentId}`}>返回复习队列</Link>
        </Button>
      </section>
    )
  }

  if (result) {
    return <ValidationResultCard task={task} result={result} />
  }

  if (staleReplayTask) {
    return <StaleValidationReplay task={staleReplayTask} />
  }

  const payload = buildAnswerPayload(answerDraft)
  const display = buildAnswerDisplay(answerDraft)
  const canSubmit = Boolean(display.trim() || payload)

  async function handleSubmit() {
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

  return (
    <div className="space-y-6 pb-10">
      <header className="rounded-2xl border border-indigo-200 bg-indigo-50 p-6">
        <p className="text-sm font-semibold text-indigo-700">复习验证模式</p>
        <h1 className="mt-2 text-2xl font-semibold text-gray-900">重新回答关联问题</h1>
        <p className="mt-3 text-sm leading-7 text-gray-600">
          本题精确关联当前复习任务。提交前不会展示答案、解释或原文依据。
        </p>
      </header>

      <section className="rounded-2xl border border-gray-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <span className="text-xs font-semibold text-indigo-700">{getQuestionTypeLabel(question.type)}</span>
          <Button asChild variant="secondary">
            <Link to={`/weakness/document/${task.documentId}`}>返回复习队列</Link>
          </Button>
        </div>
        <h2 className="mt-5 text-xl font-semibold leading-8 text-gray-900">{question.stem}</h2>

        <textarea
          aria-label="验证答案"
          className="mt-6 min-h-36 w-full rounded-xl border border-gray-300 p-4 text-sm outline-none focus:border-indigo-500"
          value={answerDraft}
          onChange={(event) => setAnswerDraft(event.target.value)}
          placeholder="请独立写下你的答案"
        />

        {submitError ? <p role="alert" className="mt-4 text-sm text-red-700">{submitError}</p> : null}
        <Button type="button" className="mt-6 w-full" disabled={!canSubmit || submitting} onClick={() => void handleSubmit()}>
          {submitting ? '正在保存验证...' : '提交本轮验证'}
        </Button>
      </section>
    </div>
  )
}

function StaleValidationReplay({ task }: { task: ReviewTaskResponse }) {
  const currentState = task.status === 'validated'
    ? '当前任务仍记录为本轮验证通过。'
    : task.status === 'awaiting_validation'
      ? '当前任务正在等待本轮验证。'
      : task.status === 'in_progress'
        ? '当前任务正在复习中。'
        : '当前任务仍需复习。'
  return (
    <section className="rounded-2xl border border-amber-200 bg-amber-50 p-7">
      <p className="text-sm font-semibold text-amber-800">历史提交已处理</p>
      <h1 className="mt-2 text-2xl font-semibold text-gray-900">任务状态已进入其他轮次</h1>
      <p className="mt-3 text-sm leading-7 text-gray-700">
        此幂等键属于较早的验证提交，历史结果不会覆盖当前任务。{currentState}
      </p>
      <Button asChild className="mt-6">
        <Link to={`/weakness/document/${task.documentId}`}>返回复习队列</Link>
      </Button>
    </section>
  )
}

function ValidationResultCard({
  task,
  result,
}: {
  task: ReviewTaskResponse
  result: ReviewValidationResponse
}) {
  const passed = result.result === 'correct' && result.taskStatus === 'validated'
  const unobserved = result.result === 'unknown'
  return (
    <section className={`rounded-2xl border p-7 ${passed ? 'border-emerald-200 bg-emerald-50' : 'border-amber-200 bg-amber-50'}`}>
      <p className="text-sm font-semibold">复习验证结果</p>
      <h1 className="mt-2 text-2xl font-semibold text-gray-900">
        {unobserved ? '本次未产生可判定结果' : passed ? '本轮验证通过' : '仍需复习'}
      </h1>
      <p className="mt-3 text-sm leading-7 text-gray-700">
        {unobserved
          ? '本次没有可判定的表现结果，不能据此判断回答错误。'
          : passed
          ? result.historical
            ? '该结果来自资料重新解析前已提交的验证；旧任务不会恢复为当前任务。'
            : result.replayed
              ? '这是先前已保存的本轮验证结果；这不等于永久掌握。'
              : '本次新作答判定正确；这只代表本轮验证通过，不等于永久掌握。'
          : result.errorReason || (
            result.historical || result.replayed
              ? '这是先前已保存的验证结果；任务仍需复习。'
              : '本次新作答未通过验证，任务已回到待复习。'
          )}
      </p>
      <ValidationFeedbackDetails
        task={task}
        explanation={result.explanation ?? ''}
        missingPoints={result.missingPoints}
        sourceRefs={result.sourceRefs ?? []}
      />
      <Button asChild className="mt-6">
        <Link to={`/weakness/document/${task.documentId}`}>返回复习队列</Link>
      </Button>
    </section>
  )
}

function PersistedValidationResult({ task }: { task: ReviewTaskResponse }) {
  const passed = task.status === 'validated' && task.validationResult === 'correct'
  const feedback = task.validationFeedback
  return (
    <section className={`rounded-2xl border p-7 ${passed ? 'border-emerald-200 bg-emerald-50' : 'border-amber-200 bg-amber-50'}`}>
      <p className="text-sm font-semibold">已从本地数据库恢复验证结果</p>
      <h1 className="mt-2 text-2xl font-semibold text-gray-900">
        {passed ? '本轮验证通过' : '仍需复习'}
      </h1>
      <p className="mt-3 text-sm leading-7 text-gray-700">
        {passed
          ? '本轮验证来自已保存的新作答，不等于永久掌握。'
          : '上轮验证未通过，任务已回到待开始；请返回队列重新开始下一轮复习。'}
      </p>
      {feedback ? (
        <ValidationFeedbackDetails
          task={task}
          explanation={feedback.explanation}
          missingPoints={feedback.missingPoints}
          sourceRefs={feedback.sourceRefs}
        />
      ) : null}
      {task.validatedAt ? (
        <p className="mt-2 text-xs text-gray-500">验证时间：{new Date(task.validatedAt).toLocaleString('zh-CN')}</p>
      ) : null}
      <Button asChild className="mt-6">
        <Link to={`/weakness/document/${task.documentId}`}>返回复习队列</Link>
      </Button>
    </section>
  )
}

function ValidationFeedbackDetails({
  task,
  explanation,
  missingPoints,
  sourceRefs,
}: {
  task: ReviewTaskResponse
  explanation: string
  missingPoints: string[]
  sourceRefs: { page: number; excerpt: string; chunkId: string }[]
}) {
  return (
    <div className="mt-4 space-y-3 text-sm text-gray-700">
      {explanation.trim() ? <p>{explanation}</p> : null}
      {missingPoints.length > 0 ? (
        <ul className="space-y-1">
          {missingPoints.map((point) => <li key={point}>· {point}</li>)}
        </ul>
      ) : null}
      {sourceRefs.length > 0 ? (
        <div>
          <p className="font-medium text-gray-800">原文出处</p>
          <ul className="mt-1 space-y-1">
            {sourceRefs.map((source, index) => (
              <li key={`${source.chunkId}-${index}`}>
                <Link className="text-blue-700" to={`/read/${task.documentId}/${task.learningUnitId}?chunkId=${encodeURIComponent(source.chunkId)}`}>查看原文依据（精确位置见阅读器）</Link>：{source.excerpt}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  )
}
