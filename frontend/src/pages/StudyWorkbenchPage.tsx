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

import { ModelGuidance } from '@/components/model/ModelGuidance'
import { Button } from '@/components/ui/button'
import { SURFACE_SECTION } from '@/components/ui/surface'
import { getReviewTask } from '@/lib/api'
import {
  getCurrentLearningUnit,
  saveCurrentLearningUnit,
} from '@/lib/document-session'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'
import { useDocument } from '@/lib/use-document'
import { useStudySession } from '@/lib/use-study-session'
import { formatSourceRef, isTextCorrupted, getCorruptedTextMessage, formatLearningUnitTitle, formatLearningUnitSubtitle, getFileTypeLabel } from '@/lib/utils'
import type {
  AnswerSubmitResponse,
  LearningUnitResponse,
  ReviewTaskResponse,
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
    bannerClassName: 'border-[var(--success-border)] bg-[var(--success-bg)] text-[var(--success-text)]',
    iconClassName: 'text-[var(--success-text)]',
  },
  partial: {
    label: '结果：部分正确',
    summary: '你已经答出了一部分关键内容，但还有遗漏，建议先看反馈再继续。',
    bannerClassName: 'border-[var(--error-border)] bg-[var(--review-bg)] text-[var(--warning-text)]',
    iconClassName: 'text-[var(--warning-text)]',
  },
  wrong: {
    label: '结果：回答有误',
    summary: '当前答案与题目关键点偏差较大，建议回看依据后再继续。',
    bannerClassName: 'border-[var(--error-border)] bg-[var(--error-chip-bg)] text-[var(--error-text)]',
    iconClassName: 'text-[var(--error-text)]',
  },
  unknown: {
    label: '结果：暂未明确判定',
    summary: '系统未能稳定判定结果，请结合原文依据和反馈自行复核。',
    bannerClassName: 'border-[var(--border)] bg-[var(--panel-bg)] text-[var(--secondary)]',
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

  const [reviewTask, setReviewTask] = useState<ReviewTaskResponse | null>(null)
  const [reviewTaskLoading, setReviewTaskLoading] = useState(Boolean(reviewTaskId))
  const [reviewTaskError, setReviewTaskError] = useState<string | null>(null)
  const activeReviewTask = reviewTaskId ? reviewTask : null
  const requestedUnitId = activeReviewTask?.learningUnitId ?? fallbackRequestedUnitId

  const documentRead = useDocument(documentId || null)
  const document = documentRead.document
  const docLoading = documentRead.loading
  const docError = documentRead.error

  const {
    unitsLoading, unitsError, currentUnits, activeUnit, resolvedActiveUnitId,
    showUnitList, toggleUnitList, closeUnitList, selectUnit: handleSelectUnit,
    retryUnits, questionLoading, nextQuestionLoading, questionError, questionModelReason, nextQuestionError, revisionError,
    questionIndex, questionTotal, currentQuestion, isFinalQuestion,
    completedQuestionCount, retryQuestions, nextQuestion: handleNextQuestion,
    isNextQuestionInFlight, answerDraft, setAnswerDraft, canSubmitAnswer,
    submittedAnswer, submitLoading, submitError, submissionResult, submittedWeakness,
    weaknessError, showHint, toggleHint: handleToggleHint,
    submitAnswer: handleSubmitAnswer, retryAnswer: handleRetryAnswer,
  } = useStudySession({ documentId, reviewTaskId, requestedUnitId })

  const [hasCompletedRound, setHasCompletedRound] = useState(false)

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
          throw new Error('复习任务与当前资料不匹配，请返回弱点重新进入')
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

  const currentDocument = document?.id === documentId ? document : null

  useEffect(() => {
    if (!hasCompletedRound || !documentId) return
    navigate(`/analysis/${documentId}`)
  }, [documentId, hasCompletedRound, navigate])

  const unitIndex = activeUnit ? currentUnits.findIndex((unit) => unit.id === activeUnit.id) : -1
  const currentQuestionNumber = questionTotal === 0 ? 0 : questionIndex + 1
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
  const explanationText = submissionResult?.explanation.trim() ?? ''

  const workbenchState: WorkbenchViewState = useMemo(() => {
    if (docLoading || unitsLoading || hasCompletedRound) return hasCompletedRound ? 'completed' : 'loading'
    if (docError || unitsError) return 'error'
    if (submissionResult) return isFinalQuestion ? 'submitted_final' : 'submitted_not_final'
    return 'answering'
  }, [docError, docLoading, hasCompletedRound, isFinalQuestion, submissionResult, unitsError, unitsLoading])

  function handleQueueWeakness() {
    if (isNextQuestionInFlight()) return
    navigate(`/weakness/document/${documentId}`)
  }

  function handleFinishRound() {
    setHasCompletedRound(true)
  }

  function scrollToEvidence() {
    const sourceUnitId = currentQuestion?.learningUnitId ?? resolvedActiveUnitId
    if (documentId && sourceUnitId) {
      const chunk = sourceRefs[0]?.chunkId
      navigate(`/read/${documentId}/${sourceUnitId}${chunk ? `?chunkId=${encodeURIComponent(chunk)}` : ''}`)
    }
  }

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
      <div className="flex h-64 items-center justify-center" data-review-task-status="loading_document">
        <Loader2 className="h-6 w-6 motion-safe:animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-[var(--secondary)]">正在加载文档信息...</span>
      </div>
    )
  }

  if (reviewTaskLoading) {
    return (
      <div className="flex h-64 items-center justify-center" data-review-task-status="loading">
        <Loader2 className="h-6 w-6 motion-safe:animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-[var(--secondary)]">正在恢复复习任务...</span>
      </div>
    )
  }

  if (reviewTaskId && (reviewTaskError || !reviewTask)) {
    return (
      <div
        className="rounded-panel border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center"
        data-review-task-status="error"
        data-validation-status="load_error"
      >
        <p role="alert" className="text-sm text-[var(--error-text)]">{reviewTaskError ?? '复习任务不存在'}</p>
        <Button asChild variant="secondary" className="mt-4 rounded-lg">
          <Link to={documentId ? `/weakness/document/${documentId}` : '/weakness'}>返回弱点</Link>
        </Button>
      </div>
    )
  }

  if (revisionError) {
    return (
      <div
        className="rounded-panel border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center"
        data-page-status={submissionResult ? 'saved_before_reparse' : 'revision_error'}
      >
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
      <div className={`${SURFACE_SECTION} p-6 text-center`}>
        <p className="text-base font-semibold text-[var(--ink)]">缺少资料上下文</p>
        <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
          请先从资料中心上传资料，或从学习地图选择资料后再进入学习工作台。
        </p>
        <Button variant="primary" asChild className="mt-5 rounded-lg bg-[var(--primary)] hover:bg-[var(--primary-hover)]">
          <Link to="/upload">返回资料中心</Link>
        </Button>
      </div>
    )
  }

  if (docError || !currentDocument) {
    return (
      <div className="rounded-panel border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center">
        <p className="text-sm text-[var(--error-text)]">{docError ?? '文档不存在'}</p>
        <Button asChild variant="secondary" className="mt-4 rounded-lg">
          <Link to="/upload">返回资料中心</Link>
        </Button>
      </div>
    )
  }

  if (unitsLoading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-6 w-6 motion-safe:animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-[var(--secondary)]">正在加载学习单元...</span>
      </div>
    )
  }

  if (unitsError) {
    return (
      <div className="rounded-panel border border-[var(--error-border)] bg-[var(--error-bg)] p-6 text-center">
        <p className="text-sm text-[var(--error-text)]">{unitsError}</p>
        <Button
          variant="secondary"
          className="mt-4 rounded-lg"
          onClick={retryUnits}
        >
          重试
        </Button>
      </div>
    )
  }

  if (currentUnits.length === 0) {
    return (
      <div className={`${SURFACE_SECTION} p-6 text-center`}>
        <FileQuestion className="mx-auto h-10 w-10 text-[var(--secondary)]" />
        <p className="mt-4 text-base font-semibold text-[var(--ink)]">暂无学习单元</p>
        <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
          当前资料还没有可训练的学习单元，请先返回学习地图确认分析结果。
        </p>
        <Button variant="primary" asChild className="mt-5 rounded-lg bg-[var(--primary)] hover:bg-[var(--primary-hover)]">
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
      <div
        className={`${SURFACE_SECTION} p-6 text-center`}
        data-unit-selection-status={requestedUnitIsHistorical ? 'stale_selection' : 'not_selected'}
      >
        <p className="text-base font-semibold text-[var(--ink)]">
          {requestedUnitIsHistorical ? '之前选择的学习单元已失效' : '尚未选择学习单元'}
        </p>
        <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
          {requestedUnitIsHistorical
            ? '资料已重新解析，旧学习单元不能继续执行。请从当前学习地图选择一个学习单元。'
            : '请先从学习地图选择一个学习单元。'}
        </p>
        <Button variant="primary" asChild className="mt-5 rounded-lg bg-[var(--primary)] hover:bg-[var(--primary-hover)]">
          <Link to={`/analysis/${documentId}`}>返回学习地图</Link>
        </Button>
      </div>
    )
  }

  if (workbenchState === 'completed') {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-6 w-6 motion-safe:animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-[var(--secondary)]">正在返回学习地图...</span>
      </div>
    )
  }

  if (activeReviewTask) {
    // R1-005 phase 1: a `reviewTaskId` deep link points at a historical task.
    // The retired workflow (start / complete / validate) is not offered here and
    // nothing is written on render or on click: the learner can read the unit,
    // open its source, or go back to the weakness list.
    return <ReviewLearningUnitView task={activeReviewTask} unit={activeUnit} />
  }

  return (
    <div className="min-h-0 min-w-0 w-full bg-[var(--app-bg)] pb-24">
      <header
        className="sticky top-0 z-20 border-b border-[var(--border-strong)] bg-[var(--paper)] px-7 py-4 backdrop-blur"
        data-workbench-stage={workbenchState}
      >
        <div className="flex flex-wrap items-center justify-between gap-6">
          <div className="flex min-w-0 items-center gap-3">
            <FileText className="h-6 w-6 shrink-0 text-[var(--outline)]" />
            <h1 className="truncate text-xl font-semibold text-[var(--ink)]">
              {currentDocument.title}
            </h1>
            {getFileTypeLabel(currentDocument.fileName) ? (
              <span className="shrink-0 whitespace-nowrap rounded border border-[var(--error-border)] bg-[var(--review-bg)] px-2 py-0.5 text-xs font-bold text-[var(--error-text)]">
                {getFileTypeLabel(currentDocument.fileName)}
              </span>
            ) : null}
          </div>

          <div
            className="flex flex-wrap items-center gap-6 text-sm"
            data-question-progress={questionProgressPercent === null ? 'unknown' : String(questionProgressPercent)}
            data-question-position={`${currentQuestionNumber}/${Math.max(questionTotal, 0)}`}
          >
            <div className="flex items-center gap-4">
              <span className="text-xs font-semibold text-[var(--on-surface-variant)]">本轮题目进度</span>
              <div className="h-1.5 w-32 overflow-hidden rounded-full bg-[var(--track)]">
                {questionProgressPercent === null ? null : (
                  <div
                    className="h-full rounded-full bg-[var(--primary)]"
                    style={{ width: `${questionProgressPercent}%` }}
                  />
                )}
              </div>
              <span className="text-xs font-semibold text-[var(--ink)]">
                {questionProgressPercent === null ? '—' : `${questionProgressPercent}%`}
              </span>
            </div>

            <span className="text-xs font-semibold text-[var(--ink)]">
              本轮 {currentQuestionNumber} / {Math.max(questionTotal, 0)}
            </span>

            <Button
              asChild
              variant="secondary"
              className="rounded-lg border-[var(--border)] px-4 py-2 text-[var(--ink)] hover:bg-[var(--state-hover)]"
            >
              <Link to={`/analysis/${documentId}`}>
                <ArrowLeft className="mr-2 h-4 w-4" />
                返回学习地图
              </Link>
            </Button>
          </div>
        </div>
      </header>

      {/* 外壳的 `main#main-content` 是唯一的 main landmark（UX 审计 F6）：
          页面自己只能给 `section`，否则屏幕阅读器会看到两个“主内容”。 */}
      <section className="px-7 pb-24 pt-6">
        <nav className="mb-4 flex flex-wrap gap-4 text-sm text-[var(--primary)]">
          {resolvedActiveUnitId && <><Link to={`/read/${documentId}/${resolvedActiveUnitId}`}>阅读完整正文</Link>
            <Link to={`/recall/${documentId}/${resolvedActiveUnitId}?mode=ai`}>AI 学习任务</Link><Link to={`/recall/${documentId}/${resolvedActiveUnitId}`}>先自己复述一遍</Link></>}
          <Link to={`/history/${documentId}`}>资料学习历史</Link>
        </nav>
        <div className="relative flex flex-wrap items-center gap-2 py-1 text-xs font-semibold">
          <span className="text-[var(--on-surface-variant)]">当前阶段：</span>
          <span className="font-bold text-[var(--primary)]">
            {workbenchState === 'answering' ? '主动回忆' : '查看反馈'}
          </span>

          <div className="ml-4">
            <button
              type="button"
              className="flex items-center gap-1 text-[var(--on-surface-variant)] transition-colors hover:text-[var(--primary)]"
              aria-expanded={showUnitList}
              aria-controls="study-unit-list"
              onClick={toggleUnitList}
            >
              <span>
                当前单元 {unitIndex + 1} / {currentUnits.length} · 查看全部单元
              </span>
              <ChevronDown className="h-4 w-4" />
            </button>

            {showUnitList ? (
              <div id="study-unit-list" className="absolute left-0 top-full z-30 mt-2 max-h-[min(24rem,50dvh)] w-[min(18rem,calc(100vw-3.5rem))] overflow-y-auto rounded-xl border border-[var(--border-strong)] bg-[var(--paper)] p-4 shadow-lg sm:left-36">
                <h5 className="mb-3 text-xs font-semibold text-[var(--ink)]">
                  学习地图（{currentUnits.length} 个单元）
                </h5>
                <div className="flex flex-col gap-2">
                          {currentUnits.map((unit, index) => {
                            const active = unit.id === activeUnit.id
                            return (
                              <button
                                key={unit.id}
                                type="button"
                                data-unit-status={active ? 'current' : 'other'}
                                onClick={() => {
                                  handleSelectUnit(unit.id)
                                  closeUnitList()
                                }}
                        className={[
                          'flex items-center justify-between rounded-lg p-2 text-left transition-colors',
                          active ? 'bg-[var(--primary-fixed)]/40' : 'hover:bg-[var(--state-hover)]',
                        ].join(' ')}
                      >
                        <div className="flex min-w-0 flex-1 items-center gap-2">
                          <span className={active ? 'text-xs' : 'text-xs text-[var(--muted)]'}>
                            {index + 1}.
                          </span>
                          <div className="min-w-0">
                            <span className={active ? 'text-sm font-bold text-[var(--ink)]' : 'text-sm text-[var(--ink)]'}>
                              {formatLearningUnitTitle(unit.title, index)}
                            </span>
                            {formatLearningUnitSubtitle(unit.title, currentDocument?.title) && (
                              <p className="text-xs text-[var(--muted)] truncate">
                                {formatLearningUnitSubtitle(unit.title, currentDocument?.title)}
                              </p>
                            )}
                          </div>
                        </div>
                        {active ? (
                          <span className="shrink-0 text-xs text-[var(--primary)]">当前</span>
                        ) : null}
                      </button>
                    )
                  })}
                </div>
              </div>
            ) : null}
          </div>
        </div>

        {nextQuestionError ? (
          <div
            role="alert"
            data-next-question-status="error"
            className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--error-border)] bg-[var(--error-bg)] px-5 py-4"
          >
            <p className="text-sm text-[var(--error-text)]">
              获取下一题失败，请重试：{nextQuestionError}
            </p>
            <Button
              type="button"
              variant="secondary"
              className="rounded-lg border-[var(--border)] hover:bg-[var(--state-hover)]"
              data-next-action-status={nextQuestionLoading ? 'loading' : 'retry'}
              disabled={nextQuestionLoading}
              onClick={() => void handleNextQuestion()}
            >
              <RefreshCcw className="mr-2 h-4 w-4" />
              重试获取下一题
            </Button>
          </div>
        ) : null}

        <div className="mt-8 grid grid-cols-1 items-start gap-8 lg:grid-cols-3">
          <div className="flex flex-col gap-6 lg:col-span-2">
            <div
              className="rounded-xl border border-[var(--border-strong)] bg-[var(--paper)] p-10"
              data-question-status={
                questionLoading ? 'loading' : questionError ? 'error' : currentQuestion ? 'ready' : 'empty'
              }
              data-answer-status={
                submissionResult
                  ? wasSkipped
                    ? 'skipped'
                    : 'submitted'
                  : submitLoading
                    ? 'submitting'
                    : 'answering'
              }
              data-hint-status={showHint ? 'shown' : 'hidden'}
              data-explanation-status={
                submissionResult ? (explanationText ? 'present' : 'empty') : 'not_submitted'
              }
            >
              <div className="mb-4">
                <span className="text-xs font-semibold text-[var(--muted)]">当前学习单元：{formatLearningUnitTitle(activeUnit.title)}</span>
                {formatLearningUnitSubtitle(activeUnit.title, currentDocument?.title) && (
                  <p className="mt-0.5 text-xs text-[var(--muted)]">
                    {formatLearningUnitSubtitle(activeUnit.title, currentDocument?.title)}
                  </p>
                )}
              </div>

              <div className="mb-8 flex items-center gap-3">
                <span
                  className="rounded-md bg-[var(--primary-fixed)] px-3 py-1 text-xs font-semibold text-[var(--primary)]"
                  data-answer-mode="text"
                >
                  作答方式：文本输入
                </span>
                <span className="text-xs font-semibold text-[var(--on-surface-variant)]">
                  第 {currentQuestionNumber} / {Math.max(questionTotal, 0)} 题
                </span>
              </div>

              {questionLoading ? (
                <div className="flex min-h-[320px] items-center justify-center">
                  <Loader2 className="h-5 w-5 motion-safe:animate-spin text-[var(--primary)]" />
                  <span className="ml-2 text-sm text-[var(--on-surface-variant)]">正在加载检查题...</span>
                </div>
              ) : null}

              {questionError && questionModelReason && !questionLoading ? (
                // 没有模型不是加载失败：中性面板 + 配置入口，不用错误配色。
                <div className="rounded-lg border border-[var(--border-strong)] bg-[var(--question-bg)] px-5 py-5">
                  <ModelGuidance reason={questionModelReason} />
                  <p className="mt-3 text-sm text-[var(--on-surface-variant)]">
                    这一单元还没有题目；配置模型后重新加载即可生成。
                  </p>
                  <Button
                    variant="secondary"
                    className="mt-4 rounded-lg border-[var(--border)] hover:bg-[var(--state-hover)]"
                    onClick={retryQuestions}
                  >
                    <RefreshCcw className="mr-2 h-4 w-4" />
                    重新加载题目
                  </Button>
                </div>
              ) : null}

              {questionError && !questionModelReason && !questionLoading ? (
                <div className="rounded-lg border border-[var(--error-border)] bg-[var(--error-bg)] px-5 py-5">
                  <p className="text-sm text-[var(--error-text)]">{questionError}</p>
                  <Button
                    variant="secondary"
                    className="mt-4 rounded-lg border-[var(--border)] hover:bg-[var(--state-hover)]"
                    onClick={retryQuestions}
                  >
                    <RefreshCcw className="mr-2 h-4 w-4" />
                    重新加载题目
                  </Button>
                </div>
              ) : null}

              {!questionLoading && !questionError && !currentQuestion ? (
                <div className="rounded-lg border border-[var(--border-strong)] bg-[var(--question-bg)] px-5 py-6 text-center text-sm text-[var(--on-surface-variant)]">
                  当前学习单元没有可用题目。
                </div>
              ) : null}

              {currentQuestion && !questionLoading && !questionError ? (
                <>
                  {submissionResult ? (
                    <>
                      <h2 className="mb-3 text-2xl font-semibold text-[var(--ink)]">你的回答</h2>
                      <p className="mb-8 text-sm text-[var(--on-surface-variant)]">
                        解析：{explanationText || '本题未提供额外解析'}
                      </p>
                      <div className="mb-8 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-soft)] p-5 text-sm text-[var(--ink)]">
                        {submittedAnswer}
                      </div>
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex flex-wrap gap-3">
                          <Button
                            type="button"
                            variant="secondary"
                            className="rounded-lg border-[var(--border)] px-4 py-2 text-[var(--on-surface-variant)] hover:bg-[var(--state-hover)]"
                            data-retry-answer-status={nextQuestionLoading ? 'loading' : 'idle'}
                            disabled={nextQuestionLoading}
                            onClick={handleRetryAnswer}
                          >
                            <RotateCcw className="mr-2 h-4 w-4" />
                            重新作答
                          </Button>
                          <Button
                            type="button"
                            variant="secondary"
                            className="rounded-lg border-[var(--border)] px-4 py-2 text-[var(--on-surface-variant)] hover:bg-[var(--state-hover)]"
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
                      <h2 className="mb-6 text-2xl font-semibold text-[var(--ink)]">
                        {currentQuestion.stem}
                      </h2>
                      <p className="mb-8 text-sm text-[var(--on-surface-variant)]">
                        作答建议：先用自己的话回答，提交后再查看解析。
                      </p>

                      <div className="relative mb-8">
                        <div className="mb-3 flex items-center justify-between gap-3">
                          <h3 className="text-lg font-semibold text-[var(--ink)]">你的回答</h3>
                          <span className="text-sm text-[var(--muted)]">支持 Markdown 格式</span>
                        </div>

                        <textarea
                          id="study-answer"
                          className="min-h-[200px] w-full rounded-lg border border-[var(--border-strong)] bg-[var(--panel-bg)] p-5 text-sm text-[var(--ink)] outline-none transition-[border-color,box-shadow] duration-[var(--duration-micro)] focus:border-[var(--primary)] focus:ring-2 focus:ring-[var(--primary)]/20"
                          value={answerDraft}
                          disabled={nextQuestionLoading}
                          onChange={(event) => {
                            if (!isNextQuestionInFlight()) setAnswerDraft(event.target.value)
                          }}
                          placeholder="写下你的理解，不用担心写得好坏……"
                        />
                      </div>

                      {showHint ? (
                        <div
                          className="mb-6 rounded-lg border border-[var(--border-strong)] bg-[var(--question-bg)] p-4"
                          data-hint-panel-status="shown"
                        >
                          <p className="text-xs font-semibold text-[var(--ink)]">作答建议</p>
                          <p className="mt-2 text-sm text-[var(--on-surface-variant)]">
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
                            className="rounded-lg border-[var(--border)] px-4 py-2 text-[var(--on-surface-variant)] hover:bg-[var(--state-hover)]"
                            data-hint-toggle-status={showHint ? 'shown' : 'hidden'}
                            disabled={nextQuestionLoading}
                            onClick={handleToggleHint}
                          >
                            <Lightbulb className="mr-2 h-4 w-4" />
                            {showHint ? '收起作答建议' : '查看作答建议'}
                          </Button>

                          <Button
                            type="button"
                            variant="secondary"
                            className="rounded-lg border-[var(--border)] px-4 py-2 text-[var(--on-surface-variant)] hover:bg-[var(--state-hover)]"
                            disabled={submitLoading || nextQuestionLoading}
                            onClick={() => void handleSubmitAnswer('skip')}
                          >
                            <SkipForward className="mr-2 h-4 w-4" />
                            跳过本题
                          </Button>
                        </div>

                        <Button
                          variant="primary"
                          type="button"
                          className="rounded-lg bg-[var(--primary)] px-8 py-3 text-xs font-semibold text-[var(--on-primary)] hover:bg-[var(--primary-hover)]"
                          data-submit-status={submitLoading ? 'submitting' : 'idle'}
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
              <div className="rounded-xl border border-[var(--border-strong)] bg-[var(--paper)] p-6">
                <div
                  data-result-status={wasSkipped ? 'skipped' : submissionResult.result}
                  className={[
                    'mb-6 flex items-start gap-3 rounded-lg border p-4',
                    wasSkipped
                      ? 'border-[var(--error-border)] bg-[var(--review-bg)] text-[var(--warning-text)]'
                      : FEEDBACK_TONE[submissionResult.result].bannerClassName,
                  ].join(' ')}
                >
                  <CircleAlert className={['mt-0.5 h-6 w-6 shrink-0', wasSkipped ? 'text-[var(--warning-text)]' : FEEDBACK_TONE[submissionResult.result].iconClassName].join(' ')} />
                  <div>
                    <p className="text-xs font-bold">{wasSkipped ? '已记录跳过本题' : FEEDBACK_TONE[submissionResult.result].label}</p>
                    <div className="mt-1 space-y-2 text-xs opacity-90">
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

                {!wasSkipped && submissionResult.result !== 'unknown' && (
                  <div
                    className="mb-6"
                    data-missing-points-status={submissionResult.missingPoints.length > 0 ? 'present' : 'empty'}
                  >
                    <h4
                      className="mb-3 text-xs font-bold text-[var(--ink)]"
                      title="判分器把本题参考答案的要点逐条与你的作答比对，这里只列出没有匹配到的要点；它不代表错误步骤，也不代表你没有掌握相关概念。"
                    >
                      判分器未匹配到的参考要点
                    </h4>
                    {submissionResult.missingPoints.length > 0 ? (
                      <ul className="flex flex-col gap-2">
                        {submissionResult.missingPoints.map((point) => (
                          <li key={point} className="flex items-start gap-2 text-sm text-[var(--on-surface-variant)]">
                            <span className="mt-0.5 text-[var(--error-text)]">×</span>
                            <span>{point}</span>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="text-sm text-[var(--on-surface-variant)]">判分器在本题参考答案里没有发现未匹配的要点。</p>
                    )}
                  </div>
                )}

                <div ref={sourceEvidenceRef} className="mb-6 border-t border-[var(--border-strong)] pt-4">
                  <h4 className="mb-3 text-xs font-bold text-[var(--ink)]">本题依据</h4>
                  {sourceRefs.length > 0 ? (
                    <div className="space-y-3">
                      {sourceRefs.map((source, index) => (
                        <div key={`${source.chunkId ?? 'chunk'}-${index}`} className="rounded-lg bg-[var(--question-bg)] p-3">
                          <div className="flex justify-between gap-3 text-xs font-bold text-[var(--primary)]">
                            <Link to={`/read/${documentId}/${currentQuestion?.learningUnitId ?? resolvedActiveUnitId}?chunkId=${encodeURIComponent(source.chunkId)}`}>{formatSourceRef(source, currentDocument?.fileName)} · 打开原文</Link>
                          </div>
                          <p className="mt-2 text-sm italic text-[var(--on-surface-variant)]">
                            {isTextCorrupted(source.excerpt)
                              ? getCorruptedTextMessage()
                              : `"${source.excerpt?.trim()}"`}
                          </p>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="rounded-lg border border-dashed border-[var(--border)] px-4 py-4 text-sm text-[var(--on-surface-variant)]">
                      本题暂无原文依据。
                    </div>
                  )}
                </div>

                <div className="border-t border-[var(--border-strong)] pt-4">
                  <h4 className="mb-3 text-xs font-bold text-[var(--ink)]">新增未掌握点</h4>
                  {submittedWeakness ? (
                    <div className="rounded-lg border border-[var(--error-border)] bg-[var(--review-bg)] p-3">
                      <div className="mb-2 flex items-center gap-2 text-[var(--error-text)]">
                        <Sparkles className="h-4 w-4" />
                        <span className="text-xs font-bold">
                          {submittedWeakness.concept || '未掌握内容'}
                        </span>
                      </div>
                      <p className="mb-2 text-xs text-[var(--on-surface-variant)]">
                        {submittedWeakness.missingPoint || '暂无缺失描述'}
                      </p>
                      <div className="mb-3 text-xs text-[var(--muted)]">
                        {submittedWeakness.sourceRefs[0]
                          ? `来源：${formatSourceRef(submittedWeakness.sourceRefs[0], currentDocument?.fileName)}`
                          : '来源待补充'}
                      </div>
                      <Button
                        variant="primary"
                        type="button"
                        className="w-full rounded-lg bg-[var(--primary-fixed)] py-2 text-[var(--on-primary-fixed)] hover:bg-[var(--brand-border)]"
                        data-queue-weakness-status={nextQuestionLoading ? 'loading' : 'idle'}
                        disabled={nextQuestionLoading}
                        onClick={handleQueueWeakness}
                      >
                        查看已有弱点
                      </Button>
                    </div>
                  ) : submissionResult.weaknessItemId ? (
                    <div className="rounded-lg border border-[var(--error-border)] bg-[var(--error-bg)] px-4 py-4 text-sm text-[var(--error-text)]">
                      {weaknessError ?? '未掌握点已生成，但详情暂时加载失败。'}
                    </div>
                  ) : (
                    <div className="rounded-lg border border-dashed border-[var(--border)] px-4 py-4 text-sm text-[var(--on-surface-variant)]">
                      本题未新增未掌握点。
                    </div>
                  )}
                </div>
              </div>
            ) : (
              <div className="rounded-xl border border-[var(--border-strong)] bg-[var(--question-bg)] p-6">
                <div className="mb-4 flex items-center gap-2 text-[var(--primary)]">
                  <Info className="h-5 w-5" />
                  <h4 className="text-xs font-bold">学习指南</h4>
                </div>
                <p className="text-sm text-[var(--on-surface-variant)]">
                  提交后查看系统反馈、原文依据、新增未掌握点
                </p>
              </div>
            )}
          </div>
        </div>
      </section>

      <footer className="fixed bottom-0 left-0 right-0 z-20 border-t border-[var(--border-strong)] bg-[var(--paper)] px-7 py-3 md:left-60">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <Button
            variant="secondary"
            disabled
            className="rounded-lg border-[var(--border)] px-4 py-2 text-[var(--ink)] hover:bg-[var(--state-hover)]"
          >
            <ArrowLeft className="mr-2 h-4 w-4" />
            上一题
          </Button>

          <div className="flex min-w-0 max-w-sm flex-1 basis-48 items-center gap-4">
            <span className="shrink-0 whitespace-nowrap text-xs font-semibold text-[var(--on-surface-variant)]">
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
                    'h-1.5 min-w-0 max-w-8 flex-1 rounded-full',
                    normalizedCompletedQuestionCount !== null && index < normalizedCompletedQuestionCount
                      ? 'bg-[var(--primary)]'
                      : 'bg-[var(--track)]',
                  ].join(' ')}
                />
              ))}
            </div>
          </div>

          {workbenchState === 'answering' ? (
            <button
              type="button"
              disabled
              data-next-action-status="disabled"
              className="cursor-not-allowed rounded-lg bg-[var(--track)] px-4 py-2 text-xs font-semibold text-[var(--outline)]"
            >
              下一题
              <ArrowRight className="ml-2 inline h-4 w-4" />
            </button>
          ) : null}

          {workbenchState === 'submitted_not_final' ? (
            <Button
              variant="primary"
              type="button"
              className="rounded-lg bg-[var(--primary)] px-4 py-2 text-xs font-semibold text-[var(--on-primary)] hover:bg-[var(--primary-hover)]"
              data-next-action-status={nextQuestionLoading ? 'loading' : 'idle'}
              disabled={nextQuestionLoading}
              onClick={() => void handleNextQuestion()}
            >
              下一题
              <ArrowRight className="ml-2 h-4 w-4" />
            </Button>
          ) : null}

          {workbenchState === 'submitted_final' ? (
            <div className="flex flex-wrap items-center gap-4">
              <Link className="text-xs text-[var(--on-surface-variant)] transition-colors hover:text-[var(--primary)]" to={`/weakness/document/${documentId}`}>
                查看弱点
              </Link>
              <Link className="text-xs text-[var(--on-surface-variant)] transition-colors hover:text-[var(--primary)]" to={`/analysis/${documentId}`}>
                返回学习地图
              </Link>
              <Button
                variant="primary"
                type="button"
                className="rounded-lg bg-[var(--primary)] px-4 py-2 text-xs font-semibold text-[var(--on-primary)] hover:bg-[var(--primary-hover)]"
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
}: {
  task: ReviewTaskResponse
  unit: LearningUnitResponse
}) {
  const weaknessesPath = `/weakness/document/${task.documentId}`

  return (
    <div
      className="space-y-6 pb-10"
      data-validation-status="relearning"
      data-task-status={task.status}
      data-review-view-status="historical"
    >
      <header className="rounded-2xl border border-[var(--info-border)] bg-[var(--info-bg)] p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="text-sm font-semibold text-[var(--info-text)]">历史复习任务 · 回看学习单元</p>
            <h1 className="mt-2 text-2xl font-semibold text-[var(--ink)]">
              {formatLearningUnitTitle(unit.title)}
            </h1>
            <p className="mt-3 text-sm leading-7 text-[var(--on-surface-variant)]">
              当时记录的原因：{task.missingPoint || task.errorReason || task.concept}
            </p>
            <p className="mt-2 text-sm leading-6 text-[var(--secondary)]">
              这条任务已停止推进，不会再要求你提交回看或验证；阅读不会写入任何状态。
            </p>
          </div>
          <Button asChild variant="secondary">
            <Link to={weaknessesPath}>
              <ArrowLeft className="mr-2 h-4 w-4" />
              返回弱点
            </Link>
          </Button>
        </div>
      </header>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
        <section className="space-y-6">
          <section className="rounded-2xl border border-[var(--border-soft)] bg-[var(--panel-bg)] p-6">
            <h2 className="text-lg font-semibold text-[var(--ink)]">单元摘要</h2>
            <p className="mt-3 text-sm leading-7 text-[var(--on-surface-variant)]">{unit.summary || '当前单元暂无摘要。'}</p>
          </section>

          <section className="rounded-2xl border border-[var(--border-soft)] bg-[var(--panel-bg)] p-6">
            <h2 className="text-lg font-semibold text-[var(--ink)]">本次需要回看的关键点</h2>
            {unit.keyPoints.length > 0 ? (
              <ul className="mt-4 space-y-3 text-sm leading-7 text-[var(--on-surface-variant)]">
                {unit.keyPoints.map((point) => <li key={point}>· {point}</li>)}
              </ul>
            ) : (
              <p className="mt-3 text-sm text-[var(--muted)]">暂无结构化关键点，请结合原文依据回看。</p>
            )}
          </section>

          {unit.difficulties.length > 0 ? (
            <section className="rounded-2xl border border-[var(--warning-border)] bg-[var(--warning-bg)] p-6">
              <h2 className="text-lg font-semibold text-[var(--ink)]">注意这些易错或困难内容</h2>
              <ul className="mt-4 space-y-3 text-sm leading-7 text-[var(--on-surface-variant)]">
                {unit.difficulties.map((item) => <li key={item}>· {item}</li>)}
              </ul>
            </section>
          ) : null}
        </section>

        <aside className="space-y-6">
          <section className="rounded-2xl border border-[var(--border-soft)] bg-[var(--panel-bg)] p-5">
            <h2 className="font-semibold text-[var(--ink)]">原文依据</h2>
            <div className="mt-4 space-y-4">
              {unit.sourceRefs.map((source) => (
                <div key={source.chunkId} className="rounded-xl bg-[var(--surface)] p-4">
                  <Link className="text-xs font-semibold text-[var(--primary)]" to={`/read/${unit.documentId}/${unit.id}?chunkId=${encodeURIComponent(source.chunkId)}`}>查看原文依据（来源位置以阅读器为准）</Link>
                  <p className="mt-2 text-sm leading-6 text-[var(--on-surface-variant)]">{source.excerpt}</p>
                </div>
              ))}
              {unit.sourceRefs.length === 0 ? <p className="text-sm text-[var(--muted)]">暂无原文依据。</p> : null}
            </div>
          </section>

          <section className="rounded-2xl border border-[var(--border-soft)] bg-[var(--panel-bg)] p-5">
            <h2 className="font-semibold text-[var(--ink)]">历史任务状态</h2>
            <p className="mt-3 text-sm leading-6 text-[var(--on-surface-variant)]">
              保存时的状态为“{task.status}”。该状态已冻结，不再推进，也不代表掌握。
            </p>
            <Button asChild variant="secondary" className="mt-5 w-full">
              <Link to={weaknessesPath}>返回弱点</Link>
            </Button>
          </section>
        </aside>
      </div>
    </div>
  )
}
