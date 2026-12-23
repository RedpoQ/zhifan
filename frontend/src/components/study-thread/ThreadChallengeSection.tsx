import { useOperationGate } from '@/lib/single-flight'
import { useCallback, useEffect, useRef, useState, type Dispatch, type SetStateAction } from 'react'
import { Calendar, CheckCircle2, ChevronDown, HelpCircle, Lightbulb, RefreshCw } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { formatPlatformShortcut } from '@/lib/chrome/shell-layout'
import { ChallengeFactsView } from './ChallengeFactsView'
import { CARD_TITLE } from '@/components/ui/typography'
import {
  getReviewSession,
  recordReviewHint,
  scheduleReviewNextCheck,
  type ReviewHint,
  type ReviewSelfAssessment,
} from '@/lib/clients/review'
import {
  isStudyThreadCode,
  listThreadPracticeQuestions,
  requestThreadChallengeFeedback,
  startThreadChallenge,
  submitThreadChallenge,
  type SourceState,
  type StudyThread,
  type StudyThreadChallenge,
  type StudyThreadScheduleProjection,
  type ThreadPracticeQuestion,
} from '@/lib/clients/study-threads'
import { useStudyThreadEntryExtras } from '@/lib/study-thread/entry-extras-context'
import { captureChallengeSnapshot, isModelFeedback, matchesChallenge, visibleChallengeSnapshot, type ChallengeSnapshot } from '@/lib/study-thread/challenge-snapshot'
import type { ModelUnavailableReason } from '@/lib/model-guidance'
import { REVIEW_SELF_ASSESSMENT_TEXT } from '@/lib/review/review-labels'
import {
  THREAD_SOURCE_COPY,
  threadSourceBindingKey,
  threadSourceMode,
  type ThreadSourceMode,
} from '@/lib/study-thread/thread-source-state'
import type { CentralPracticeRequest } from '@/lib/study-thread/thread-workbench-bridge'

type ThreadChallengeSectionProps = {
  thread: StudyThread
  sourceState?: SourceState
  activeChallenge: StudyThreadChallenge | null
  schedule: StudyThreadScheduleProjection | null
  isPrimaryFocus?: boolean
  modelBlockedReason?: ModelUnavailableReason | null
  modelCapabilityLoading?: boolean
  onFlushDraftSave: () => Promise<number | null>
  onRefreshBundle: () => Promise<void>
  snapshot: ChallengeSnapshot | null
  setSnapshot: Dispatch<SetStateAction<ChallengeSnapshot | null>>
  onOpenExplainer: (responseId: string) => void
  onBindMaterial?: () => void
  externalTriggerError?: string | null
  practiceRequest?: CentralPracticeRequest | null
  onPracticeRequestHandled?: (requestId: number) => void
}

type ActionPhase = { status: 'idle' | 'pending' } | { status: 'error'; message: string }

function addDaysIso(days: number): string {
  const target = new Date(Date.now() + days * 24 * 60 * 60 * 1000)
  return target.toISOString()
}

function formatDueDate(iso: string | null): string {
  if (!iso) return '未排期'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(
    date.getDate(),
  ).padStart(2, '0')}`
}

export function ThreadChallengeSection({
  thread,
  sourceState,
  activeChallenge,
  schedule,
  isPrimaryFocus = false,
  modelBlockedReason = null,
  modelCapabilityLoading = false,
  onFlushDraftSave,
  onRefreshBundle,
  snapshot,
  setSnapshot,
  onOpenExplainer,
  onBindMaterial,
  externalTriggerError = null,
  practiceRequest = null,
  onPracticeRequestHandled,
}: ThreadChallengeSectionProps) {
  const modelBlocked = modelBlockedReason !== null
  const modelPending = modelCapabilityLoading && !modelBlocked
  const effectiveSourceMode: ThreadSourceMode = sourceState
    ? threadSourceMode(sourceState)
    : thread.sourceRef?.documentId && thread.sourceRef?.learningUnitId
      ? 'ready'
      : 'none'
  const sourceReady = effectiveSourceMode === 'ready'
  const sourceKey = threadSourceBindingKey(
    thread.id,
    sourceState ?? {
      status: sourceReady ? 'ready' : 'none',
      source: thread.sourceRef,
      detail: null,
    },
  )
  const operations = useOperationGate()
  const { extras } = useStudyThreadEntryExtras()
  const seededQuestions =
    extras?.practiceQuestions?.threadId === thread.id
      ? extras.practiceQuestions
      : null
  const [start, setStart] = useState<ActionPhase>({ status: 'idle' })
  const starting = start.status === 'pending'
  const handledPracticeRequests = useRef(new Set<number>())
  const [manualModeOpen, setManualModeOpen] = useState(false)
  const [manualPrompt, setManualPrompt] = useState('')

  const [boundPickerState, setBoundPickerState] = useState({ key: '', open: false })
  const [practiceCandidatesState, setPracticeCandidatesState] = useState<{
    key: string
    items: ThreadPracticeQuestion[]
  } | null>(null)
  // 与上面四个请求一致：读取中不可能同时带着错误（#578 R-11）。
  const [practiceLoadState, setPracticeLoadState] = useState<{
    key: string
    phase: ActionPhase
  } | null>(null)
  const boundPickerOpen = boundPickerState.key === sourceKey && boundPickerState.open
  const practiceCandidates =
    practiceCandidatesState?.key === sourceKey ? practiceCandidatesState.items : null
  const practiceLoad: ActionPhase =
    practiceLoadState?.key === sourceKey ? practiceLoadState.phase : { status: 'idle' }
  const practiceLoading = practiceLoad.status === 'pending'
  const practiceError = practiceLoad.status === 'error' ? practiceLoad.message : null

  const [hintsState, setHintsState] = useState<{ promptId: string | null; items: ReviewHint[] }>({
    promptId: null,
    items: [],
  })
  const [hint, setHint] = useState<ActionPhase>({ status: 'idle' })
  const hintLoading = hint.status === 'pending'
  const hintError = hint.status === 'error' ? hint.message : null

  const [answerDraft, setAnswerDraft] = useState({ promptId: null as string | null, text: '' })
  const [assessmentDraft, setAssessmentDraft] = useState({
    promptId: null as string | null,
    value: '' as ReviewSelfAssessment | '',
  })
  const [selectedOptions, setSelectedOptions] = useState({
    promptId: null as string | null,
    keys: [] as string[],
  })
  const [submit, setSubmit] = useState<ActionPhase>({ status: 'idle' })
  const submitting = submit.status === 'pending'
  const submitError = submit.status === 'error' ? submit.message : null

  const visibleSnapshot = visibleChallengeSnapshot(snapshot, activeChallenge)
  const submission = visibleSnapshot?.submission
  const feedback = visibleSnapshot?.feedback
  const wrongJudged = submission?.formalJudgement.result === 'wrong' &&
    submission.formalJudgement.source === 'app_judged'
  const [feedbackRequest, setFeedbackRequest] = useState<ActionPhase>({ status: 'idle' })
  const feedbackLoading = feedbackRequest.status === 'pending'
  const feedbackError = feedbackRequest.status === 'error' ? feedbackRequest.message : null

  const [scheduleRequest, setScheduleRequest] = useState<ActionPhase>({ status: 'idle' })
  const scheduling = scheduleRequest.status === 'pending'
  const scheduleError = scheduleRequest.status === 'error' ? scheduleRequest.message : null

  const openChallenge = activeChallenge?.state === 'active' &&
    !(submission && matchesChallenge(submission, activeChallenge)) ? activeChallenge : null
  const activeReviewSessionId = openChallenge?.reviewSessionId ?? null
  const activePromptId = openChallenge?.promptId ?? null
  const answerText = answerDraft.promptId === activePromptId ? answerDraft.text : ''
  const selfAssessment =
    assessmentDraft.promptId === activePromptId ? assessmentDraft.value : ''
  const practiceChoice = openChallenge?.practiceChoice ?? null
  const selectedKeys =
    practiceChoice && selectedOptions.promptId === activePromptId ? selectedOptions.keys : []
  const requiresSelection = Boolean(practiceChoice)
  const canSubmitAnswer = requiresSelection
    ? selectedKeys.length > 0
    : Boolean(answerText.trim())
  const hints = activePromptId && hintsState.promptId === activePromptId ? hintsState.items : []
  const displayedStartError = start.status === 'error' ? start.message : externalTriggerError
  const showManualForm = manualModeOpen || Boolean(externalTriggerError)

  useEffect(() => {
    if (!activeReviewSessionId || !activePromptId) {
      return
    }
    let cancelled = false
    getReviewSession(activeReviewSessionId)
      .then((session) => {
        if (cancelled || !session.records) return
        const promptHints = session.records.hints.filter(
          (item) => item.promptId === activePromptId,
        )
        setHintsState({ promptId: activePromptId, items: promptHints })
      })
      .catch(() => {
        // Session read failure leaves hints empty; explicit hint click still writes.
      })
    return () => {
      cancelled = true
    }
  }, [activeReviewSessionId, activePromptId])

  async function handleStart(mode: 'model' | 'new_condition' | 'manual') {
    if (starting) return
    if (mode === 'manual' && !manualPrompt.trim()) {
      setManualModeOpen(true)
      return
    }
    const intent = JSON.stringify([thread.id, thread.revision, activePromptId, mode, mode === 'manual' ? manualPrompt.trim() : null])
    return operations.run('challenge', intent, async (idempotencyKey) => {
      setStart({ status: 'pending' })
      try {
        await onFlushDraftSave()
        await startThreadChallenge(thread.id, {
          idempotencyKey,
          expectedThreadRevision: thread.revision,
          mode,
          ...(mode === 'manual' ? { promptBody: manualPrompt.trim() } : {}),
        })
        setManualPrompt('')
        setManualModeOpen(false)
        setAnswerDraft({ promptId: null, text: '' })
        setAssessmentDraft({ promptId: null, value: '' })
        setSelectedOptions({ promptId: null, keys: [] })
        setSubmit({ status: 'idle' })
        setHint({ status: 'idle' })
        setFeedbackRequest({ status: 'idle' })
        setSnapshot(null)
        await onRefreshBundle()
      } catch (reason: unknown) {
        const msg = reason instanceof Error ? reason.message : '出题失败，可直接手动输入题目继续。'
        setStart({ status: 'error', message: msg })
        if (isStudyThreadCode(reason, 'MODEL_NOT_CONFIGURED') || isStudyThreadCode(reason, 'MODEL_GENERATION_FAILED')) {
          setManualModeOpen(true)
        }
      } finally {
        setStart((current) => current.status === 'pending' ? { status: 'idle' } : current)
      }
    })
  }

  async function handleToggleBoundPicker() {
    if (boundPickerOpen) {
      setBoundPickerState({ key: sourceKey, open: false })
      return
    }
    setBoundPickerState({ key: sourceKey, open: true })
    if (practiceCandidates !== null || practiceLoading) return
    const requestKey = sourceKey
    setPracticeLoadState({ key: requestKey, phase: { status: 'pending' } })
    try {
      const response = seededQuestions ?? (await listThreadPracticeQuestions(thread.id))
      setPracticeCandidatesState({ key: requestKey, items: response.questions })
      if (response.questions.length === 0) {
        setPracticeLoadState({
          key: requestKey,
          phase: {
            status: 'error',
            message:
              response.reason === 'thread_has_no_source_unit'
                ? THREAD_SOURCE_COPY.standardQuestionsBlocked('none')
                : modelBlocked
                  ? '本单元暂时没有可绑定的标准题，可继续手动出题。'
                  : '本单元暂时没有可绑定的标准题，可继续手动或让 AI 出题。',
          },
        })
        return
      }
      setPracticeLoadState({ key: requestKey, phase: { status: 'idle' } })
    } catch (reason: unknown) {
      setPracticeLoadState({
        key: requestKey,
        phase: {
          status: 'error',
          message: reason instanceof Error ? reason.message : '读取标准题失败，请重试',
        },
      })
    }
  }

  const handleStartBound = useCallback(async (requestedQuestionId: string | null) => {
    if (starting) return
    const intent = JSON.stringify([thread.id, thread.revision, requestedQuestionId])
    return operations.run('bound-challenge', intent, async (idempotencyKey) => {
      setStart({ status: 'pending' })
      try {
        let questionId = requestedQuestionId
        if (questionId === null) {
          const response = seededQuestions ?? (await listThreadPracticeQuestions(thread.id))
          const candidate = response.questions.find((question) => question.judgeable)
          if (!candidate) {
            throw new Error(
              response.reason === 'thread_has_no_source_unit'
                ? THREAD_SOURCE_COPY.standardQuestionsBlocked('none')
                : '本单元暂时没有可自动判定的正式题，可继续手动出题。',
            )
          }
          questionId = candidate.questionId
        }
        await onFlushDraftSave()
        // Only the question id travels. The server derives the frozen option set
        // and judges the keys; the client never sends a standard or a verdict.
        await startThreadChallenge(thread.id, {
          idempotencyKey,
          expectedThreadRevision: thread.revision,
          mode: 'manual',
          practiceQuestionId: questionId,
        })
        setBoundPickerState({ key: '', open: false })
        setPracticeCandidatesState(null)
        setAnswerDraft({ promptId: null, text: '' })
        setAssessmentDraft({ promptId: null, value: '' })
        setSelectedOptions({ promptId: null, keys: [] })
        setSubmit({ status: 'idle' })
        setHint({ status: 'idle' })
        setFeedbackRequest({ status: 'idle' })
        setSnapshot(null)
        await onRefreshBundle()
      } catch (reason: unknown) {
        setStart({ status: 'error', message: reason instanceof Error ? reason.message : '绑定标准题失败，请重试' })
      } finally {
        setStart((current) => current.status === 'pending' ? { status: 'idle' } : current)
      }
    })
  }, [onFlushDraftSave, onRefreshBundle, operations, seededQuestions, setFeedbackRequest, setSnapshot, starting, thread.id, thread.revision])

  useEffect(() => {
    if (!practiceRequest || handledPracticeRequests.current.has(practiceRequest.id)) return
    if (openChallenge) {
      handledPracticeRequests.current.add(practiceRequest.id)
      onPracticeRequestHandled?.(practiceRequest.id)
      return
    }
    if (starting) return
    handledPracticeRequests.current.add(practiceRequest.id)
    void Promise.resolve()
      .then(() => handleStartBound(practiceRequest.questionId))
      .finally(() => {
        onPracticeRequestHandled?.(practiceRequest.id)
      })
  }, [handleStartBound, onPracticeRequestHandled, openChallenge, practiceRequest, starting])

  function handleToggleOption(key: string) {
    if (!practiceChoice || !activePromptId) return
    setSelectedOptions((prev) => {
      const base = prev.promptId === activePromptId ? prev.keys : []
      if (practiceChoice.interactionMode !== 'multiple_choice') {
        return { promptId: activePromptId, keys: [key] }
      }
      return {
        promptId: activePromptId,
        keys: base.includes(key) ? base.filter((item) => item !== key) : [...base, key],
      }
    })
  }

  async function handleRevealHint() {
    if (!openChallenge || hintLoading || submitting) return
    const activeChallenge = openChallenge
    return operations.run('reveal-hint', JSON.stringify([activeChallenge.promptId, hints.length + 1]), async () => {
      setHint({ status: 'pending' })
      const hintBody = thread.checkpointSummary
        ? `回忆上一个检查点「${thread.checkpointSummary}」，再检验当前题干里的关键限制条件。`
        : '先写出“成立前提 + 反例边界”，不要只给结论。'
      try {
        const res = await recordReviewHint(activeChallenge.reviewSessionId, {
          promptId: activeChallenge.promptId,
          body: hintBody,
          level: hints.length + 1,
          dedupeKey: `thread-hint-${activeChallenge.promptId}-${hints.length + 1}`,
        })
        setHintsState((prev) => {
          const base = prev.promptId === activeChallenge.promptId ? prev.items : []
          const next = base.some((h) => h.id === res.hint.id) ? base : [...base, res.hint]
          return { promptId: activeChallenge.promptId, items: next }
        })
      } catch (reason: unknown) {
        setHint({ status: 'error', message: reason instanceof Error ? reason.message : '记录提示失败，请重试' })
      } finally {
        setHint((current) => current.status === 'pending' ? { status: 'idle' } : current)
      }
    })
  }

  async function handleSubmit() {
    if (!openChallenge || !canSubmitAnswer || submitting || hintLoading) return
    const { promptId } = openChallenge
    const answer = requiresSelection ? { selectedOptionKeys: [...selectedKeys].sort() } : { answerText: answerText.trim() }
    const intent = JSON.stringify([thread.id, promptId, answer, selfAssessment])
    return operations.run('submit-challenge-flow', intent, async () => {
      setSubmit({ status: 'pending' })
      try {
        const committedRevision = await onFlushDraftSave()
        const writeIntent = JSON.stringify([intent, committedRevision])
        const res = await operations.run('submit-challenge', writeIntent, (idempotencyKey) =>
          submitThreadChallenge(thread.id, promptId, {
            idempotencyKey,
            ...answer,
            ...(selfAssessment ? { selfAssessment } : {}),
            ...(committedRevision ? { noteRevision: committedRevision } : {}),
          }),
        )
        const saved = captureChallengeSnapshot(openChallenge, res.submission)
        if (!saved || saved.submission.threadId !== thread.id) {
          throw new Error('作答回执与本题不匹配，请重新读取后确认。')
        }
        setSelectedOptions({ promptId: null, keys: [] })
        setAssessmentDraft({ promptId: null, value: '' })
        setFeedbackRequest({ status: 'idle' })
        setSnapshot(saved)
        await onRefreshBundle()
      } catch (reason: unknown) {
        setSubmit({ status: 'error', message: reason instanceof Error ? reason.message : '提交作答失败，请重试' })
      } finally {
        setSubmit((current) => current.status === 'pending' ? { status: 'idle' } : current)
      }
    })
  }

  async function handleRequestFeedback() {
    if (!submission || feedbackLoading) return
    return operations.run('request-feedback', submission.response.id, async () => {
      setFeedbackRequest({ status: 'pending' })
      try {
        const res = await requestThreadChallengeFeedback(submission.threadId, submission.promptId)
        if (!isModelFeedback(submission, res.feedback)) {
          throw new Error('收到的模型点评与本次作答不匹配，可重试。')
        }
        setSnapshot((current) => current?.submission === submission
          ? { ...current, feedback: res.feedback }
          : current)
      } catch (reason: unknown) {
        setFeedbackRequest({
          status: 'error',
          message: reason instanceof Error ? reason.message : '模型点评失败，已保存的作答不受影响，可稍后重试。',
        })
      } finally {
        setFeedbackRequest((current) => current.status === 'pending' ? { status: 'idle' } : current)
      }
    })
  }

  async function handleSchedule(days: number) {
    const sessionId = submission?.reviewSessionId ?? activeChallenge?.reviewSessionId ?? thread.reviewSessionId
    if (!sessionId || scheduling) return
    return operations.run('schedule-challenge', JSON.stringify([sessionId, days, schedule?.dueAt]), async (dedupeKey) => {
      setScheduleRequest({ status: 'pending' })
      try {
        await scheduleReviewNextCheck(sessionId, {
          dueAt: addDaysIso(days),
          dedupeKey,
        })
        await onRefreshBundle()
      } catch (reason: unknown) {
        setScheduleRequest({ status: 'error', message: reason instanceof Error ? reason.message : '设置复查日期失败' })
      } finally {
        setScheduleRequest((current) => current.status === 'pending' ? { status: 'idle' } : current)
      }
    })
  }

  return (
    <section className="min-w-0 space-y-4 border-t border-[var(--border-soft)] pt-4" aria-label="独立检验与复查">
      {openChallenge && (
        <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <Icon icon={HelpCircle} className="h-5 w-5 shrink-0 text-[var(--primary)]" />
            <h2 className={CARD_TITLE}>换题 / 进阶检验</h2>
          </div>
          <div className="flex min-w-0 max-w-full flex-wrap items-center gap-1 text-xs tabular-nums text-[var(--secondary)]">
            <Icon icon={Calendar} className="size-4 shrink-0" iconClassName="size-4" />
            <span className="break-words">复查排期：{formatDueDate(schedule?.dueAt ?? null)}</span>
          </div>
        </div>
      )}

      {!openChallenge && (
        <details
          open={Boolean(displayedStartError || showManualForm || boundPickerOpen)}
          data-testid="challenge-advanced-disclosure"
          className="group min-w-0 rounded-control border border-[var(--border-soft)] bg-[var(--surface)]"
        >
          <summary className="flex min-w-0 cursor-pointer list-none flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs font-medium text-[var(--ink)] select-none hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] [&::-webkit-details-marker]:hidden">
            <span className="inline-flex min-w-0 items-center gap-2">
              <Icon icon={HelpCircle} className="size-4 shrink-0 text-[var(--secondary)]" iconClassName="size-4" />
              <span>换题 / 进阶检验</span>
            </span>
            <span className="inline-flex min-w-0 max-w-full flex-wrap items-center gap-2 text-xs font-normal tabular-nums text-[var(--secondary)]">
              <span className="inline-flex min-w-0 items-center gap-1">
                <Icon icon={Calendar} className="size-4 shrink-0" iconClassName="size-4" />
                <span className="break-words">复查排期：{formatDueDate(schedule?.dueAt ?? null)}</span>
              </span>
              <Icon
                icon={ChevronDown}
                className="size-4 shrink-0 text-[var(--secondary)] transition-transform duration-[var(--duration-micro)] group-open:rotate-180"
                iconClassName="size-4"
              />
            </span>
          </summary>

          <div className="space-y-3 border-t border-[var(--border-soft)] p-3">
            {displayedStartError && (
              <p role="alert" className="border-l-2 border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs text-[var(--error-text)]">
                {displayedStartError}
              </p>
            )}
            <div className="flex flex-wrap gap-2">
              {!modelBlocked && !modelPending && (
                <>
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={starting}
                    onClick={() => {
                      void handleStart('model')
                    }}
                  >
                    {starting ? '生成题面中…' : 'AI 出题检验'}
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={starting}
                    onClick={() => {
                      void handleStart('new_condition')
                    }}
                  >
                    换新情境出题
                  </Button>
                </>
              )}
              {modelPending && (
                <span
                  role="status"
                  data-testid="challenge-model-loading"
                  className="self-center text-xs text-[var(--secondary)]"
                >
                  正在读取模型状态…
                </span>
              )}
              <Button
                type="button"
                variant="secondary"
                disabled={starting}
                aria-expanded={showManualForm}
                onClick={() => setManualModeOpen((prev) => !prev)}
              >
                手动出题继续
              </Button>
              {sourceReady && (
                <Button
                  type="button"
                  variant="secondary"
                  disabled={starting || practiceLoading}
                  aria-expanded={boundPickerOpen}
                  onClick={() => {
                    void handleToggleBoundPicker()
                  }}
                >
                  {practiceLoading ? '读取标准题…' : '用本单元标准题检验'}
                </Button>
              )}
            </div>

            {!sourceReady && effectiveSourceMode === 'invalid' && (
              <div
                role="status"
                data-testid="challenge-standard-question-blocked"
                className="flex flex-wrap items-center justify-between gap-2 rounded-control border border-[var(--warning-border)] bg-[var(--warning-bg)] px-3 py-2 text-xs text-[var(--warning-text)]"
              >
                <p className="min-w-0 flex-1 leading-relaxed">
                  {THREAD_SOURCE_COPY.standardQuestionsBlocked('invalid')}
                </p>
                {onBindMaterial && (
                  <Button
                    type="button"
                    variant="secondary"
                    className="h-7 min-h-0 shrink-0 px-2 text-xs"
                    onClick={onBindMaterial}
                  >
                    {THREAD_SOURCE_COPY.rebindAction}
                  </Button>
                )}
              </div>
            )}

            {!sourceReady && effectiveSourceMode === 'none' && (
              <div
                data-testid="challenge-standard-question-hint"
                className="flex flex-wrap items-center justify-between gap-2 rounded-control bg-[var(--panel-bg)] px-3 py-2 text-xs text-[var(--secondary)]"
              >
                <p className="min-w-0 flex-1 leading-relaxed">
                  {modelBlocked
                    ? THREAD_SOURCE_COPY.freeTopicStandardQuestionModelBlocked
                    : THREAD_SOURCE_COPY.freeTopicStandardQuestionHint}
                </p>
                {onBindMaterial && (
                  <Button
                    type="button"
                    variant="ghost"
                    className="h-7 min-h-0 shrink-0 px-2 text-xs"
                    onClick={onBindMaterial}
                  >
                    {THREAD_SOURCE_COPY.bindAction}
                  </Button>
                )}
              </div>
            )}

            {boundPickerOpen && (
              <div className="space-y-2 rounded-card bg-[var(--paper)] p-3">
                <p className="text-xs text-[var(--secondary)]">
                  仅使用本单元已保存题目（由服务端判定）；模型出题不产生正式判定。
                </p>
                {practiceError && (
                  <p role="alert" className="text-xs text-[var(--error-text)]">
                    {practiceError}
                  </p>
                )}
                {practiceCandidates && practiceCandidates.length > 0 && (
                  <ul className="divide-y divide-[var(--border-soft)]">
                    {practiceCandidates.map((candidate) => (
                      <li
                        key={candidate.questionId}
                        className="flex flex-wrap items-start justify-between gap-2 py-2 first:pt-0 last:pb-0"
                      >
                        <div className="min-w-0 flex-1 space-y-1">
                          <p className="text-sm text-[var(--ink)]">{candidate.stem}</p>
                          <p className="text-xs text-[var(--muted)]">
                            {candidate.interactionMode === 'multiple_choice'
                              ? '多选'
                              : candidate.interactionMode === 'text'
                                ? '文本作答'
                                : '单选'}
                            {candidate.judgeable
                              ? ' · 有冻结标准'
                              : ' · 缺少可用标准（只会记录，不自动判定）'}
                          </p>
                        </div>
                        <Button
                          type="button"
                          variant="secondary"
                          disabled={starting}
                          onClick={() => {
                            void handleStartBound(candidate.questionId)
                          }}
                        >
                          用这道题
                        </Button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}

            {showManualForm && (
              <div className="space-y-2 rounded-card bg-[var(--paper)] p-3">
                <label htmlFor="manual-challenge-prompt" className="block text-xs font-medium text-[var(--secondary)]">
                  手动题面（无模型时同样可保存演练记录）
                </label>
                <textarea
                  id="manual-challenge-prompt"
                  rows={2}
                  value={manualPrompt}
                  onChange={(event) => setManualPrompt(event.target.value)}
                  placeholder="例如：只看这张图时，你能说的边界是什么？不能推出什么？"
                  className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] p-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                />
                <Button
                  type="button"
                  variant="secondary"
                  disabled={starting || !manualPrompt.trim()}
                  onClick={() => {
                    void handleStart('manual')
                  }}
                >
                  启动手动演练题
                </Button>
              </div>
            )}
          </div>
        </details>
      )}

      {openChallenge && displayedStartError && (
        <p role="alert" className="border-l-2 border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs text-[var(--error-text)]">
          {displayedStartError}
        </p>
      )}

      {openChallenge && (
        <div className="space-y-3 rounded-card bg-[var(--surface)] p-4">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--muted)]">
            <span>
              演练方式：
              {openChallenge.practiceQuestionId
                ? '本单元标准题'
                : openChallenge.mode === 'new_condition'
                  ? '迁移新情境'
                  : openChallenge.mode === 'model'
                    ? '模型出题'
                    : '手动题面'}
            </span>
            <div className="flex flex-wrap items-center gap-2">
              <span>{hints.length > 0 ? `已记录提示（${hints.length}）` : '尚未使用提示'}</span>
              {!modelBlocked && !modelPending && (
                <Button
                  type="button"
                  variant="ghost"
                  data-testid="challenge-reroll-button"
                  className="h-7 min-h-0 px-2 text-xs text-[var(--secondary)] hover:text-[var(--ink)]"
                  disabled={starting || submitting || hintLoading}
                  onClick={() => {
                    void handleStart(openChallenge.mode === 'new_condition' ? 'new_condition' : 'model')
                  }}
                >
                  <Icon icon={RefreshCw} className="size-3.5" iconClassName="size-3.5" />
                  {starting ? '换题中…' : '换一题'}
                </Button>
              )}
            </div>
          </div>

          <p className="text-sm font-medium leading-relaxed text-[var(--ink)]">
            {openChallenge.promptBody}
          </p>

          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                className="min-h-9 px-3 text-xs"
                disabled={hintLoading || submitting}
                onClick={() => {
                  void handleRevealHint()
                }}
              >
                <Icon icon={Lightbulb} className="size-4" iconClassName="size-4" />
                {hintLoading ? '记录提示…' : hints.length > 0 ? '再看一条提示' : '查看提示（会记入记录）'}
              </Button>
            </div>
            {hintError && (
              <p role="alert" className="text-xs text-[var(--error-text)]">
                {hintError}
              </p>
            )}
            {hints.length > 0 && (
              <ul className="space-y-1 border-l-2 border-[var(--warning-border)] bg-[var(--warning-bg)] p-3 text-xs text-[var(--warning-text)]">
                {hints.map((hint) => (
                  <li key={hint.id}>
                    提示 {hint.level ?? 1}：{hint.body}
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="space-y-2">
            {practiceChoice ? (
              <fieldset className="space-y-2">
                <legend className="block text-xs font-medium text-[var(--secondary)]">
                  选择你的答案
                  {practiceChoice.interactionMode === 'multiple_choice' ? '（可多选）' : '（单选）'}
                </legend>
                <div className="space-y-2" role="group" aria-label="冻结选项">
                  {practiceChoice.options.map((option) => {
                    const checked = selectedKeys.includes(option.key)
                    return (
                      <label
                        key={option.key}
                        className="flex cursor-pointer items-start gap-2 rounded-control border border-[var(--border)] bg-[var(--paper)] p-3 text-sm text-[var(--ink)]"
                      >
                        <input
                          type={practiceChoice.interactionMode === 'multiple_choice' ? 'checkbox' : 'radio'}
                          name={`challenge-option-${openChallenge.promptId}`}
                          checked={checked}
                          disabled={submitting || hintLoading}
                          onChange={() => handleToggleOption(option.key)}
                          className="mt-1 focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                        />
                        <span>
                          <span className="font-medium">{option.key}.</span> {option.text}
                        </span>
                      </label>
                    )
                  })}
                </div>
                <p className="text-xs text-[var(--muted)]">
                  选项与判定标准由服务端保存。
                </p>
              </fieldset>
            ) : (
              <>
                <label htmlFor="challenge-answer-input" className="block text-xs font-medium text-[var(--secondary)]">
                  独立作答
                </label>
                <textarea
                  id="challenge-answer-input"
                  rows={3}
                  value={answerText}
                  onKeyDown={(event) => {
                    if (
                      event.key === 'Enter' &&
                      (event.ctrlKey || event.metaKey) &&
                      !event.nativeEvent.isComposing &&
                      canSubmitAnswer &&
                      !submitting &&
                      !hintLoading
                    ) {
                      event.preventDefault()
                      void handleSubmit()
                    }
                  }}
                  onChange={(event) => setAnswerDraft({ promptId: activePromptId, text: event.target.value })}
                  placeholder="脱离刚才的讲解，用你自己的话作答…"
                  className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] p-3 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                />
              </>
            )}
            <fieldset className="space-y-2 text-xs" data-testid="challenge-self-assessment">
              <legend className="text-xs font-medium text-[var(--secondary)]">
                自评（可选，只记录你自己的判断）
              </legend>
              <p className="text-[var(--muted)]">
                自评与 AI 要点反馈分开保存；它不是正式判定，也不推进排期。
              </p>
              <div className="flex flex-wrap gap-2">
                {(Object.keys(REVIEW_SELF_ASSESSMENT_TEXT) as ReviewSelfAssessment[]).map((value) => {
                  const selected = selfAssessment === value
                  return (
                    <label
                      key={value}
                      className={`inline-flex min-h-9 cursor-pointer items-center gap-2 rounded-control border px-3 py-2 text-xs font-medium transition-colors ${
                        selected
                          ? 'border-[var(--primary)] bg-[var(--brand-blue-soft)] text-[var(--ink)]'
                          : 'border-[var(--border)] bg-[var(--paper)] text-[var(--secondary)] hover:bg-[var(--state-hover)]'
                      }`}
                    >
                      <input
                        type="radio"
                        name={`challenge-self-${openChallenge.promptId}`}
                        value={value}
                        checked={selected}
                        disabled={submitting || hintLoading}
                        onChange={() =>
                          setAssessmentDraft({ promptId: activePromptId, value })
                        }
                        className="focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                      />
                      {REVIEW_SELF_ASSESSMENT_TEXT[value]}
                    </label>
                  )
                })}
              </div>
            </fieldset>
            {submitError && (
              <p role="alert" className="text-xs text-[var(--error-text)]">
                {submitError}
              </p>
            )}
            <div className="flex flex-wrap items-center justify-end gap-3 pt-1">
              {!practiceChoice && (
                <kbd className="text-xs text-[var(--muted)]">{formatPlatformShortcut('Enter')}</kbd>
              )}
              <Button
                type="button"
                variant={isPrimaryFocus ? 'primary' : 'default'}
                className="min-h-9"
                disabled={submitting || hintLoading || !canSubmitAnswer}
                onClick={() => {
                  void handleSubmit()
                }}
              >
                {submitting ? '保存作答中…' : '保存本次作答'}
              </Button>
            </div>
          </div>
        </div>
      )}

      {visibleSnapshot && (
        <div className="space-y-3 rounded-card border border-[var(--border-soft)] bg-[var(--surface)] p-4 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 font-medium text-[var(--ink)]" role="status" aria-live="polite">
              <Icon icon={CheckCircle2} className="size-5 text-[var(--success-text)]" />
              <span>作答已保存</span>
            </div>
            <Button
              type="button"
              variant="secondary"
              className="min-h-8 px-3 text-xs"
              onClick={() => onOpenExplainer(visibleSnapshot.submission.response.id)}
            >
              查看解析图解
            </Button>
          </div>
          <ChallengeFactsView
            snapshot={visibleSnapshot}
            onStartTransfer={openChallenge ? undefined : (questionId) => {
              void handleStartBound(questionId)
            }}
            transferStarting={starting}
          />
          <div className="flex flex-wrap items-center gap-2 pt-1">
            {!feedback && !modelBlocked && !modelPending && (
              <Button
                type="button"
                variant="secondary"
                className="min-h-9"
                disabled={feedbackLoading}
                onClick={() => void handleRequestFeedback()}
              >
                <Icon icon={RefreshCw} className="size-4" iconClassName="size-4" />
                {feedbackLoading
                  ? '请求反馈中…'
                  : feedbackError
                    ? wrongJudged ? '重试错因与纠正' : '重试模型点评'
                    : wrongJudged ? '生成错因与纠正' : '生成 AI 点评'}
              </Button>
            )}
          </div>
          {feedbackError && (
            <p role="alert" className="text-xs text-[var(--error-text)]">{feedbackError}</p>
          )}
        </div>
      )}

      {(thread.reviewSessionId || submission || activeChallenge) && (
        <div className="flex flex-wrap items-center gap-2 border-t border-[var(--border-soft)] pt-3 text-xs text-[var(--secondary)]">
          <span className="inline-flex items-center gap-2 font-medium text-[var(--secondary)]">
            <Icon icon={Calendar} className="size-4" iconClassName="size-4" />
            复查排期：
          </span>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="secondary"
              className="min-h-8 px-3 text-xs"
              disabled={scheduling}
              onClick={() => {
                void handleSchedule(1)
              }}
            >
              明天复查
            </Button>
            <Button
              type="button"
              variant="secondary"
              className="min-h-8 px-3 text-xs"
              disabled={scheduling}
              onClick={() => {
                void handleSchedule(3)
              }}
            >
              3 天后复查
            </Button>
          </div>
          {scheduleError && (
            <p role="alert" className="w-full text-xs text-[var(--error-text)]">
              {scheduleError}
            </p>
          )}
        </div>
      )}
    </section>
  )
}
