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
import {
  generateLearningUnits,
  generateQuestions,
  getDocumentById,
  getLearningUnits,
  getQuestions,
  getWeaknessDetail,
  submitAnswer,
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
  AnswerSubmitResponse,
  DocumentDetailResponse,
  LearningUnitResponse,
  QuestionResponse,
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

function buildFeedbackNotes(result: AnswerSubmitResponse, question: QuestionResponse | null): string[] {
  const notes = [FEEDBACK_TONE[result.result].summary]
  const explanation = question?.explanation?.trim()
  const errorReason = result.errorReason.trim()

  if (explanation) {
    notes.push(explanation)
  }

  if (errorReason) {
    notes.push(errorReason)
  }

  return Array.from(new Set(notes.filter(Boolean)))
}

function readUnitIdFromState(state: unknown): string | null {
  if (!state || typeof state !== 'object') return null

  const maybeUnitId = (state as { unitId?: unknown }).unitId
  return typeof maybeUnitId === 'string' && maybeUnitId ? maybeUnitId : null
}

export function StudyWorkbenchPage() {
  const params = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const fallbackDocumentId = useCurrentDocumentId()
  const documentId = params.documentId ?? fallbackDocumentId ?? ''
  // /study 直开时只会从三个来源恢复：
  // 1. URL /study/:documentId
  // 2. react-router state 里的 unitId
  // 3. localStorage 中的 zhifan.current-document / zhifan.current-learning-unit
  const requestedUnitId = readUnitIdFromState(location.state) ?? getCurrentLearningUnit(documentId)
  const sourceEvidenceRef = useRef<HTMLDivElement | null>(null)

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
  const [questionLoading, setQuestionLoading] = useState(false)
  const [questionError, setQuestionError] = useState<string | null>(null)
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
  const [wasSkipped, setWasSkipped] = useState(false)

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
          saveCurrentDocument({
            id: doc.id,
            title: doc.title,
            fileName: doc.fileName,
            totalPages: doc.pageCount,
            parsedPages: doc.pageCount,
            chunkCount: doc.chunkCount,
            status: doc.status === 'ready' ? 'ready' : 'processing',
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
          setUnits(data.units)
          setActiveUnitId(
            requestedUnitId && data.units.some((unit) => unit.id === requestedUnitId)
              ? requestedUnitId
              : '',
          )
        }
      } catch (error) {
        if (!cancelled) {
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
    saveCurrentLearningUnit(documentId, unitId)
    setActiveUnitId(unitId)
  }

  useEffect(() => {
    if (!resolvedActiveUnitId) return

    let cancelled = false

    async function loadQuestions() {
      setQuestionLoading(true)
      setQuestionError(null)
      setQuestions([])
      setQuestionIndex(0)
      setAnswerDraft('')
      setSubmittedAnswer('')
      setSubmissionResult(null)
      setSubmittedWeakness(null)
      setWeaknessError(null)
      setSubmitError(null)
      setShowHint(false)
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
        }
      } catch (error) {
        if (!cancelled) {
          setQuestionError(error instanceof Error ? error.message : '加载检查题失败')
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
  }, [questionRetryCount, resolvedActiveUnitId])

  useEffect(() => {
    if (!hasCompletedRound || !documentId) return
    navigate(`/analysis/${documentId}`)
  }, [documentId, hasCompletedRound, navigate])

  const currentQuestion = questions[questionIndex] ?? null
  const unitIndex = activeUnit ? currentUnits.findIndex((unit) => unit.id === activeUnit.id) : -1
  const questionTotal = questions.length
  const currentQuestionNumber = questionTotal === 0 ? 0 : questionIndex + 1
  const isFinalQuestion = questionTotal > 0 && questionIndex === questionTotal - 1
  const questionProgressPercent =
    questionTotal > 0 ? Math.max(0, Math.min(100, Math.round((currentQuestionNumber / questionTotal) * 100))) : 0
  const sourceRefs = submittedWeakness?.sourceRefs.length
    ? submittedWeakness.sourceRefs
    : currentQuestion?.sourceRefs ?? []
  const hintText = currentQuestion?.explanation?.trim() ?? ''

  const workbenchState: WorkbenchViewState = useMemo(() => {
    if (docLoading || unitsLoading || hasCompletedRound) return hasCompletedRound ? 'completed' : 'loading'
    if (docError || unitsError) return 'error'
    if (submissionResult) return isFinalQuestion ? 'submitted_final' : 'submitted_not_final'
    return 'answering'
  }, [docError, docLoading, hasCompletedRound, isFinalQuestion, submissionResult, unitsError, unitsLoading])

  async function handleSubmitAnswer(answerOverride?: string) {
    if (!currentQuestion || submitLoading) return

    const normalizedAnswer = (answerOverride ?? answerDraft).trim()
    if (!normalizedAnswer) return

    setSubmitLoading(true)
    setSubmitError(null)
    setWeaknessError(null)
    setWasSkipped(normalizedAnswer === '我不会')

    try {
      const result = await submitAnswer(currentQuestion.id, normalizedAnswer)
      setSubmittedAnswer(normalizedAnswer)
      setSubmissionResult(result)
      setShowHint(false)

      if (result.weaknessItemId) {
        try {
          const weakness = await getWeaknessDetail(result.weaknessItemId)
          setSubmittedWeakness(weakness)
        } catch (error) {
          setSubmittedWeakness(null)
          setWeaknessError(error instanceof Error ? error.message : '加载未掌握点详情失败')
        }
      } else {
        setSubmittedWeakness(null)
      }
    } catch (error) {
      setSubmitError(error instanceof Error ? error.message : '提交答案失败')
    } finally {
      setSubmitLoading(false)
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
    setWasSkipped(false)
  }

  function handleNextQuestion() {
    if (isFinalQuestion || questionTotal === 0) return
    resetSubmissionState()
    setQuestionIndex((index) => index + 1)
  }

  function handleRetryAnswer() {
    resetSubmissionState(submittedAnswer)
  }

  function handleFinishRound() {
    setHasCompletedRound(true)
  }

  function scrollToEvidence() {
    sourceEvidenceRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  const feedbackNotes = buildFeedbackNotes(
    submissionResult ?? {
      attemptId: '',
      result: 'unknown',
      missingPoints: [],
      errorReason: '',
      weaknessItemId: null,
    },
    currentQuestion,
  )

  if (docLoading || (documentId && document !== null && document.id !== documentId)) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-[var(--secondary)]">正在加载文档信息...</span>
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
    return (
      <div className="rounded-[28px] border border-[var(--border)] bg-white p-8 text-center">
        <p className="text-base font-semibold text-[var(--ink)]">尚未选择学习单元</p>
        <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
          请先从学习地图选择一个学习单元。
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

  return (
    <div className="-mx-4 -my-4 min-h-screen bg-[#f7f9fc] pb-24 sm:-mx-5 sm:-my-5 lg:-mx-6 lg:-my-6 xl:-mx-8 xl:-my-8">
      <header className="sticky top-0 z-20 border-b border-[var(--border-strong)] bg-[#faf8ff] px-7 py-4 backdrop-blur">
        <div className="flex flex-wrap items-center justify-between gap-6">
          <div className="flex min-w-0 items-center gap-3">
            <FileText className="h-6 w-6 shrink-0 text-[#747686]" />
            <h1 className="truncate text-[22px] font-bold leading-[30px] text-[#1a1b23]">
              {currentDocument.title}
            </h1>
            {getFileTypeLabel(currentDocument.fileName) ? (
              <span className="rounded border border-[#f2b8a6] bg-[#fff3ed] px-2 py-0.5 text-[10px] font-bold text-[#b91c1c]">
                {getFileTypeLabel(currentDocument.fileName)}
              </span>
            ) : null}
          </div>

          <div className="flex flex-wrap items-center gap-6 text-sm">
            <div className="flex items-center gap-4">
              <span className="text-[12px] font-semibold text-[#434655]">学习进度</span>
              <div className="h-1.5 w-32 overflow-hidden rounded-full bg-[#e2e1ed]">
                <div
                  className="h-full rounded-full bg-[#0037b0]"
                  style={{ width: `${questionProgressPercent}%` }}
                />
              </div>
              <span className="text-[12px] font-semibold text-[#1a1b23]">{questionProgressPercent}%</span>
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
        <div className="flex items-center gap-2 py-1 text-[12px] font-semibold">
          <span className="text-[#434655]">当前阶段：</span>
          <span className="font-bold text-[#0037b0]">
            {workbenchState === 'answering' ? '主动回忆' : '查看反馈'}
          </span>

          <div className="relative ml-4">
            <button
              type="button"
              className="flex items-center gap-1 text-[#434655] transition-colors hover:text-[#0037b0]"
              onClick={() => setShowUnitList((open) => !open)}
            >
              <span>
                当前单元 {unitIndex + 1} / {currentUnits.length} · 查看全部单元
              </span>
              <ChevronDown className="h-4 w-4" />
            </button>

            {showUnitList ? (
              <div className="absolute left-0 top-full z-30 mt-2 w-72 rounded-xl border border-[var(--border-strong)] bg-[#faf8ff] p-4 shadow-lg">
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
                        <div className="flex items-center gap-2">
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
                        <span className={active ? 'text-[10px] text-[#0037b0]' : 'text-[10px] text-[#9ca3af]'}>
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
                        提示：{hintText || '从当前学习单元的核心概念出发思考'}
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
                          onChange={(event) => setAnswerDraft(event.target.value)}
                          placeholder="写下你的理解，不用担心写得好坏……"
                        />
                      </div>

                      {showHint && hintText ? (
                        <div className="mb-6 rounded-lg border border-[var(--border-strong)] bg-[#f3f2fe] p-4">
                          <p className="text-[12px] font-semibold text-[#1a1b23]">提示</p>
                          <p className="mt-2 text-[13px] leading-[22px] text-[#434655]">{hintText}</p>
                        </div>
                      ) : null}

                      {submitError ? (
                        <p className="mb-4 text-sm text-[var(--error-text)]">{submitError}</p>
                      ) : null}

                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex flex-wrap gap-3">
                          {hintText ? (
                            <Button
                              type="button"
                              variant="secondary"
                              className="rounded-lg border-[#d4ddeb] px-4 py-2 text-[#434655] hover:bg-[#ededf9]"
                              onClick={() => setShowHint((open) => !open)}
                            >
                              <Lightbulb className="mr-2 h-4 w-4" />
                              {showHint ? '收起提示' : '查看提示'}
                            </Button>
                          ) : null}

                          <Button
                            type="button"
                            variant="secondary"
                            className="rounded-lg border-[#d4ddeb] px-4 py-2 text-[#434655] hover:bg-[#ededf9]"
                            disabled={submitLoading}
                            onClick={() => void handleSubmitAnswer('我不会')}
                          >
                            <SkipForward className="mr-2 h-4 w-4" />
                            我不会，跳过本题
                          </Button>
                        </div>

                        <Button
                          type="button"
                          className="rounded-lg bg-[#0037b0] px-8 py-3 text-[12px] font-semibold text-white hover:bg-[#1d4ed8]"
                          disabled={!answerDraft.trim() || submitLoading}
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
                    <p className="text-[12px] font-bold">{wasSkipped ? '已标记为未掌握' : FEEDBACK_TONE[submissionResult.result].label}</p>
                    <div className="mt-1 space-y-2 text-[10px] leading-[18px] opacity-90">
                      {wasSkipped ? (
                        <>
                          <p>系统已将该知识点加入复习队列。</p>
                          <p>你选择了"我不会"，建议稍后根据原文重新学习。</p>
                        </>
                      ) : (
                        feedbackNotes.map((note) => (
                          <p key={note}>{note}</p>
                        ))
                      )}
                    </div>
                  </div>
                </div>

                <div className="mb-6">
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
                </div>

                <div ref={sourceEvidenceRef} className="mb-6 border-t border-[var(--border-strong)] pt-4">
                  <h4 className="mb-3 text-[12px] font-bold text-[#1a1b23]">本题依据</h4>
                  {sourceRefs.length > 0 ? (
                    <div className="space-y-3">
                      {sourceRefs.map((source, index) => (
                        <div key={`${source.chunkId ?? 'chunk'}-${index}`} className="rounded-lg bg-[#f3f2fe] p-3">
                          <div className="flex justify-between gap-3 text-[10px] font-bold text-[#0037b0]">
                            <span>{formatSourceRef(source)}</span>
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
                          ? `来源：${formatSourceRef(submittedWeakness.sourceRefs[0])}`
                          : '来源待补充'}
                      </div>
                      <Button
                        asChild
                        className="w-full rounded-lg bg-[#dce1ff] py-2 text-[#001551] hover:bg-[#c9d3ff]"
                      >
                        <Link to={`/weakness/detail/${submittedWeakness.id}`}>加入复习队列</Link>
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

      <footer className="fixed bottom-0 left-0 right-0 z-20 border-t border-[var(--border-strong)] bg-[#faf8ff] px-7 py-3 lg:left-64">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <Button
            variant="secondary"
            disabled
            className="rounded-lg border-[#d4ddeb] px-4 py-2 text-[#1a1b23] hover:bg-[#e8e7f3]"
          >
            <ArrowLeft className="mr-2 h-4 w-4" />
            上一题
          </Button>

          <div className="flex items-center gap-4">
            <span className="text-[12px] font-semibold text-[#434655]">
              本轮 {currentQuestionNumber} / {Math.max(questionTotal, 0)}
            </span>
            <div className="flex items-center gap-1">
              {Array.from({ length: Math.max(questionTotal, 1) }).map((_, index) => (
                <div
                  key={`progress-${index}`}
                  className={[
                    'h-1.5 w-8 rounded-full',
                    index < currentQuestionNumber
                      ? 'bg-[#0037b0]'
                      : workbenchState === 'submitted_final'
                        ? 'bg-[#0037b0]'
                        : index === currentQuestionNumber
                          ? 'bg-[#c4c7ca]'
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
              onClick={handleNextQuestion}
            >
              下一题
              <ArrowRight className="ml-2 h-4 w-4" />
            </Button>
          ) : null}

          {workbenchState === 'submitted_final' ? (
            <div className="flex items-center gap-4">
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
