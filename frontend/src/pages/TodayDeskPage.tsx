import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowRight, ChevronRight, FileText, Loader2, Plus, RotateCw, Upload } from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { PageHeader } from '@/components/ui/page-header'
import { SURFACE_GROUP } from '@/components/ui/surface'
import { cn } from '@/lib/utils'
import {
  IMPORT_ACCEPT_ATTRIBUTE,
  importMaterialToWorkbench,
  type ImportPhase,
} from '@/components/workspace/import-material'
import { isCancellation } from '@/lib/cancellation'
import {
  getStudySelection,
  getTodayReviews,
  type StudySelection,
  type TodayReviews,
} from '@/lib/clients/release'
import {
  listReviewSessions,
  listTodayChecks,
  type ReviewSession,
  type TodayCheckItem,
} from '@/lib/clients/review'
import {
  compressStudyThreadTitle,
  createStudyThread,
  listStudyThreads,
  nextIdempotencyKey,
  notifyStudyThreadsChanged,
  subscribeStudyThreadsChanged,
  type StudyThreadSummary,
} from '@/lib/clients/study-threads'
import { publishRecentThreads, publishReviewCount } from '@/lib/chrome/palette-recent-cache'
import { buildNowPlan, type NowPlanSelection } from '@/lib/coach/now-plan'
import { scopeLabel } from '@/lib/review/review-facts'
import { REVIEW_SESSION_STATE_LABELS } from '@/lib/review/review-labels'
import {
  TODAY_CHECK_FETCH_LIMIT,
  TODAY_REVIEW_PREVIEW_LIMIT,
  TODAY_REVIEW_STATES,
  TODAY_SESSION_FETCH_LIMIT,
  buildTodayReviewQueue,
} from '@/lib/review/today-queue'
import {
  WORKSPACE_PATH,
  dueReviewPath,
  studyThreadPath,
  studyThreadPracticeItemPath,
  studyThreadPracticeSummaryPath,
} from '@/lib/routes'
import { formatCheckpointSummary } from '@/lib/study-thread/sidebar-workspace-summary'
import {
  readPracticePackProgress,
  type PracticePackProgress,
} from '@/lib/study-thread/practice-pack-progress'
import { openContent } from '@/lib/workspace/open-content'

const MAX_TODAY_REVIEW_ITEMS = TODAY_REVIEW_PREVIEW_LIMIT
const REVIEW_FETCH_LIMIT = TODAY_SESSION_FETCH_LIMIT
/** 手动排期投影的窗口；服务端先按 scheduled 筛再截断，不看已处理的行。 */
const TODAY_CHECK_LIMIT = TODAY_CHECK_FETCH_LIMIT
const THREAD_FETCH_LIMIT = 8

type AsyncListState<T> =
  | { status: 'loading' }
  | { status: 'ready'; items: T[] }
  | { status: 'error'; message: string }

type TodayReviewState =
  | { status: 'loading' }
  | { status: 'ready'; reviews: TodayReviews }
  | { status: 'error'; message: string }

/**
 * 只读学习选择的读取状态。它是与到期队列、排期、会话并列的**第四个来源**：
 * 读失败只把这一块标成失败，计划改用各来源自己的顺序，不冒充「今天没有事项」。
 */
type TodaySelectionState =
  | { status: 'loading' }
  | { status: 'ready'; selection: StudySelection }
  | { status: 'error'; message: string }

type RecommendationProgressState =
  | { threadId: string; status: 'loading' | 'fallback'; progress: null }
  | { threadId: string; status: 'ready'; progress: PracticePackProgress }

function describeError(reason: unknown, fallback: string): string {
  return reason instanceof Error && reason.message ? reason.message : fallback
}

/**
 * #286 的覆盖结论在队列里的中性文案。
 *
 * 三个标签都不说“通过”或“掌握”：`observed` 只表示该能力维度有一次有效观察，
 * `unknown` 表示当前没有结论（例如多来源资料的 revision 变了）。判定不在这里，
 * 前端只呈现后端给的 status。
 */
const COVERAGE_LABELS = {
  observed: '已有当前观察',
  unobserved: '尚无当前观察',
  unknown: '来源已变化',
} as const

function importPhaseLabel(phase: ImportPhase, fileName: string): string {
  if (phase === 'uploading') return `正在上传 ${fileName}…`
  if (phase === 'processing') return `正在解析 ${fileName}…`
  // 导入的产物是「可读资料」，不是「第 1 个学习单元」：按需组织时这里落到学习
  // 地图，不建单元也不建线程（DEF-07、#287）。所以进度句只说导入本身。
  return '正在完成导入并打开这份资料…'
}

/** 本地日历日，不是把 ISO 串截前 10 位（时区会错开一天）。 */
function localDateLabel(iso: string | null): string {
  if (!iso) return '之后'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return '之后'
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${date.getFullYear()}-${month}-${day}`
}

/**
 * 手动排期行的文案。`dueStatus` 是后端算好的，前端只负责选词：没有日期的
 * 排期显示为「日期未知」，不会被说成今天到期，也不会被算成 0 条。
 */
function checkDueLabel(item: TodayCheckItem): string {
  if (item.dueStatus === 'due') return '已到期'
  if (item.dueStatus === 'unknown') return '日期未知'
  return `${localDateLabel(item.dueAt)} 复习`
}

function formatRelativeTime(iso: string | undefined): string {
  if (!iso) return ''
  const ts = Date.parse(iso)
  if (!Number.isFinite(ts)) return ''
  const diffMin = Math.max(0, Math.floor((Date.now() - ts) / 60000))
  if (diffMin < 1) return '刚刚'
  if (diffMin < 60) return `${diffMin} 分钟前`
  const diffHour = Math.floor(diffMin / 60)
  if (diffHour < 24) return `${diffHour} 小时前`
  const diffDay = Math.floor(diffHour / 24)
  if (diffDay === 1) return '昨天'
  if (diffDay < 7) return `${diffDay} 天前`
  const d = new Date(ts)
  return `${d.getMonth() + 1}月${d.getDate()}日`
}

function threadCheckpointLine(thread: StudyThreadSummary): string {
  const parts: string[] = []
  if (thread.checkpointSummary) {
    parts.push(formatCheckpointSummary(thread.checkpointSummary))
  }
  if (thread.nextAction) {
    parts.push(`下一步：${thread.nextAction}`)
  }
  if (parts.length > 0) return parts.join(' · ')
  if (thread.title && thread.problemStatement && thread.title !== thread.problemStatement) {
    return thread.problemStatement
  }
  return '还没有记录断点或下一步'
}

function threadActionBasis(thread: StudyThreadSummary | undefined): string {
  const checkpoint = thread?.checkpointSummary?.trim()
  if (checkpoint) return formatCheckpointSummary(checkpoint)
  const next = thread?.nextAction?.trim()
  if (next) return `已记下的下一步：${next}`
  return '还没有记录断点，进入后可继续阅读或记下问题。'
}

function threadActionCompletion(thread: StudyThreadSummary | undefined): string {
  const next = thread?.nextAction?.trim()
  if (next) return `完成这一步：${next}`
  return '写下新的进展或下一步。'
}

function practiceActionCompletion(
  progress: PracticePackProgress | null,
  fallback: string,
): string {
  if (!progress) return fallback
  if (progress.completed) {
    return `本组 ${progress.totalItems} 题都已提交作答；可查看小结。`
  }
  const remaining = progress.totalItems - progress.answeredCount
  return `提交剩余 ${remaining} 题；已提交 ${progress.answeredCount} / ${progress.totalItems}，草稿、跳过或延后不计为已作答。`
}

function dueReviewActionBasis(item: TodayReviews['items'][number] | undefined): string {
  if (!item) return '今日复习队列里有到期卡。'
  return `今日复习队列里的到期卡（${localDateLabel(item.dueAt)} 到期）。`
}

const FIRST_USE_SUGGESTIONS = ['沉没成本为什么不算成本', '机会成本和沉没成本的区别', '为什么电影难看还不走']

const GROUP_TITLE = 'pl-1 text-sm font-semibold text-[var(--secondary)]'
const DOT = 'mx-1 size-1.5 shrink-0 rounded-full bg-[var(--review-dot,var(--warning-text))]'
const ROW = 'flex min-h-14 w-full min-w-0 items-center gap-3 rounded-control px-2 py-3 text-left text-sm text-[var(--ink)] transition-colors hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]'
const LIST = 'divide-y divide-[var(--border-soft)] border-t border-[var(--border-soft)]'
const META = 'text-detail text-[var(--muted)]'

function ReadError({ message, retry, testId }: { message: string; retry: () => void; testId?: string }) {
  return (
    <div role="alert" data-testid={testId} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
      <p className="text-[var(--error-text)]">{message}</p>
      <Button variant="ghost" onClick={retry}><Icon icon={RotateCw} />重试</Button>
    </div>
  )
}

function CheckList({ items, onOpen, testId }: {
  items: TodayCheckItem[]
  onOpen: (item: TodayCheckItem) => void
  testId: string
}) {
  if (!items.length) return null
  return (
    <ul data-testid={testId} className={LIST}>
      {items.map((item) => (
        <li key={item.scheduleId}>
          {item.sourceStatus === 'ready' ? (
            <button
              type="button"
              onClick={() => onOpen(item)}
              title={item.threadId ? '回到来源学习记录' : '在中央工作区打开这次复习'}
              className={ROW}
            >
              {item.dueStatus === 'due' && <span aria-hidden className={DOT} />}
              <span className="min-w-0 flex-1 font-medium">{scopeLabel(item)}</span>
              <span data-testid="today-check-status" data-due-status={item.dueStatus} className={META}>
                {checkDueLabel(item)}
              </span>
              <Icon icon={ChevronRight} className="size-4 text-[var(--muted)]" iconClassName="size-3" />
            </button>
          ) : (
            <div data-testid="today-check-unavailable" data-due-status={item.dueStatus}
              className="flex items-center justify-between gap-3 px-2 py-3 text-sm text-[var(--secondary)]">
              <span>{scopeLabel(item)}</span>
              <span className={META}>{checkDueLabel(item)} · 来源已不可用</span>
            </div>
          )}
        </li>
      ))}
    </ul>
  )
}

export function TodayDeskPage() {
  const [choice, setChoice] = useState(0)
  const navigate = useNavigate()
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const mountedRef = useRef(true)
  const topicInputRef = useRef<HTMLInputElement | null>(null)
  const importAbortRef = useRef<AbortController | null>(null)

  const [topicInput, setTopicInput] = useState('')
  const [isDragActive, setIsDragActive] = useState(false)
  const [creatingThread, setCreatingThread] = useState(false)
  const [importState, setImportState] = useState<{ phase: ImportPhase; fileName: string } | null>(null)
  const [quickStartError, setQuickStartError] = useState<string | null>(null)

  const [reviewState, setReviewState] = useState<AsyncListState<ReviewSession>>({ status: 'loading' })
  const [reviewReloadNonce, setReviewReloadNonce] = useState(0)
  const [checkState, setCheckState] = useState<AsyncListState<TodayCheckItem>>({ status: 'loading' })
  const [checkReloadNonce, setCheckReloadNonce] = useState(0)
  const [dueState, setDueState] = useState<TodayReviewState>({ status: 'loading' })
  const [dueReloadNonce, setDueReloadNonce] = useState(0)
  const [selectionState, setSelectionState] = useState<TodaySelectionState>({ status: 'loading' })
  const [selectionReloadNonce, setSelectionReloadNonce] = useState(0)

  const [threadState, setThreadState] = useState<AsyncListState<StudyThreadSummary>>({ status: 'loading' })
  const [threadReloadNonce, setThreadReloadNonce] = useState(0)
  const [recommendationProgress, setRecommendationProgress] =
    useState<RecommendationProgressState | null>(null)
  const progressSeqRef = useRef(0)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      importAbortRef.current?.abort()
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    listReviewSessions({ states: TODAY_REVIEW_STATES, limit: REVIEW_FETCH_LIMIT })
      .then((sessions) => {
        if (cancelled) return
        // 窗口原始长度与非数组判定统一交给统一队列契约处理。
        setReviewState({ status: 'ready', items: sessions })
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setReviewState({
          status: 'error',
          message: describeError(reason, '读取复习安排失败'),
        })
      })
    return () => {
      cancelled = true
    }
  }, [reviewReloadNonce])

  useEffect(() => {
    const controller = new AbortController()
    getTodayReviews({ limit: MAX_TODAY_REVIEW_ITEMS, signal: controller.signal })
      .then((reviews) => {
        if (controller.signal.aborted) return
        setDueState({ status: 'ready', reviews })
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return
        setDueState({
          status: 'error',
          message: describeError(reason, '读取今日复习失败'),
        })
      })
    return () => controller.abort()
  }, [dueReloadNonce])

  useEffect(() => {
    const controller = new AbortController()
    getStudySelection(controller.signal)
      .then((selection) => {
        if (controller.signal.aborted) return
        setSelectionState({ status: 'ready', selection })
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return
        // 读不到就说出来：隐掉这一行，用户会把「没读到」看成「没有依据」。
        setSelectionState({
          status: 'error',
          message: describeError(reason, '读取学习选择失败'),
        })
      })
    return () => controller.abort()
  }, [selectionReloadNonce])

  useEffect(() => {
    let cancelled = false
    listTodayChecks({ limit: TODAY_CHECK_LIMIT })
      .then((items) => {
        if (cancelled) return
        setCheckState({ status: 'ready', items })
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        // A failed read is an error, not "nothing is scheduled".
        setCheckState({
          status: 'error',
          message: describeError(reason, '读取排期复习失败'),
        })
      })
    return () => {
      cancelled = true
    }
  }, [checkReloadNonce])

  useEffect(() => {
    return subscribeStudyThreadsChanged(() => {
      setThreadReloadNonce((n) => n + 1)
    })
  }, [])

  useEffect(() => {
    let cancelled = false
    listStudyThreads({ limit: THREAD_FETCH_LIMIT })
      .then((res) => {
        if (cancelled) return
        publishRecentThreads(res.threads)
        setThreadState({ status: 'ready', items: res.threads })
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setThreadState({
          status: 'error',
          message: describeError(reason, '读取学习记录失败'),
        })
      })
    return () => {
      cancelled = true
    }
  }, [threadReloadNonce])

  const retryReviews = useCallback(() => {
    setReviewState({ status: 'loading' })
    setReviewReloadNonce((n) => n + 1)
  }, [])

  const retryDue = useCallback(() => {
    setDueState({ status: 'loading' })
    setDueReloadNonce((n) => n + 1)
  }, [])

  const retrySelection = useCallback(() => {
    setSelectionState({ status: 'loading' })
    setSelectionReloadNonce((n) => n + 1)
  }, [])

  const retryChecks = useCallback(() => {
    setCheckState({ status: 'loading' })
    setCheckReloadNonce((n) => n + 1)
  }, [])

  const retryThreads = useCallback(() => {
    setThreadState({ status: 'loading' })
    setThreadReloadNonce((n) => n + 1)
  }, [])

  const isBusy = creatingThread || importState !== null

  /**
   * 首页是复查的唯一入口（Issue #159：`/review` 已下线）：点一条复查就把这次会话
   * 开进中央工作区的标签里，与旧复习页的「在工作区打开这次复习」走同一条
   * `openContent` 路径，不再另开一套页面。
   */
  function openReviewSession(sessionId: string) {
    openContent({ kind: 'review', id: sessionId })
    navigate(WORKSPACE_PATH)
  }

  /**
   * 手动排期的续接目的地由后端投影给出（#119）：线程上的排期回线程页继续下一次
   * 作答，独立会话的排期把那次会话开进工作区。前端不猜目的地，也不自行改写排期
   * 状态；没有可用来源的行不会被渲染成可点的入口。
   */
  function openTodayCheck(item: TodayCheckItem) {
    if (item.threadId) {
      navigate(studyThreadPath(item.threadId))
      return
    }
    if (item.sessionId) openReviewSession(item.sessionId)
  }

  async function handleFileImport(file: File | null) {
    if (!file || isBusy) return
    setQuickStartError(null)
    const controller = new AbortController()
    importAbortRef.current = controller
    try {
      const target = await importMaterialToWorkbench(file, {
        signal: controller.signal,
        onPhase: (phase) => {
          if (mountedRef.current) {
            setImportState({ phase, fileName: file.name })
          }
        },
      })
      if (!mountedRef.current) return
      navigate(target.path)
    } catch (reason: unknown) {
      if (isCancellation(reason)) return
      if (!mountedRef.current) return
      setQuickStartError(describeError(reason, '导入资料失败，请检查文件格式后重试'))
    } finally {
      if (importAbortRef.current === controller) {
        importAbortRef.current = null
      }
      if (mountedRef.current) {
        setImportState(null)
        if (fileInputRef.current) fileInputRef.current.value = ''
      }
    }
  }

  async function handleTopicSubmit(event: React.FormEvent) {
    event.preventDefault()
    const trimmed = topicInput.trim()
    if (!trimmed || isBusy) return
    setCreatingThread(true)
    setQuickStartError(null)
    try {
      const titleResult = await compressStudyThreadTitle(trimmed)
      const created = await createStudyThread({
        idempotencyKey: nextIdempotencyKey('today-quick-start'),
        title: titleResult.title,
        problemStatement: trimmed,
      })
      notifyStudyThreadsChanged()
      if (!mountedRef.current) return
      navigate(studyThreadPath(created.bundle.thread.id))
    } catch (reason: unknown) {
      if (!mountedRef.current) return
      setQuickStartError(describeError(reason, '创建学习失败，请重试'))
    } finally {
      if (mountedRef.current) {
        setCreatingThread(false)
      }
    }
  }

  function handleDragOver(event: React.DragEvent<HTMLElement>) {
    event.preventDefault()
    if (isBusy) return
    setIsDragActive(true)
  }

  function handleDragLeave(event: React.DragEvent<HTMLElement>) {
    event.preventDefault()
    setIsDragActive(false)
  }

  function handleDrop(event: React.DragEvent<HTMLElement>) {
    event.preventDefault()
    setIsDragActive(false)
    if (isBusy) return
    const files = event.dataTransfer.files
    if (files.length > 1) {
      setQuickStartError('每次仅支持导入一个文件，请逐份拖入。')
      return
    }
    void handleFileImport(files[0] ?? null)
  }

  const queue = buildTodayReviewQueue({
    dueReviews:
      dueState.status === 'ready'
        ? dueState.reviews
        : { items: [], remainingToday: 0, deferredReason: null, recoverableItems: [], needsReviewItems: [] },
    dueSource: { succeeded: dueState.status === 'ready', fetchLimit: MAX_TODAY_REVIEW_ITEMS },
    checks: checkState.status === 'ready' ? checkState.items : [],
    checkSource: { succeeded: checkState.status === 'ready', fetchLimit: TODAY_CHECK_LIMIT },
    sessions: reviewState.status === 'ready' ? reviewState.items : [],
    sessionSource: { succeeded: reviewState.status === 'ready', fetchLimit: REVIEW_FETCH_LIMIT },
    previewLimit: MAX_TODAY_REVIEW_ITEMS,
  })
  const due = queue.dueCards
  const recoverable = queue.recoverableCards
  const needsReview = queue.needsReviewItems
  const dueChecks = queue.dueChecks
  const sessions = queue.unscheduledSessions
  const otherChecks = queue.otherChecks
  const recentThreads = threadState.status === 'ready' ? threadState.items : []
  const threads: StudyThreadSummary[] = []
  const withdrawnSessions = new Set<string>()
  for (const thread of recentThreads) {
    if (thread.recordSummary?.state === 'withdrawn') {
      if (thread.reviewSessionId) withdrawnSessions.add(thread.reviewSessionId)
    } else if (
      thread.recordSummary?.state !== 'no_records' ||
      thread.checkpointSummary?.trim() || thread.nextAction?.trim() || thread.schedule
    ) {
      threads.push(thread)
    }
  }
  const resumableSessions = sessions.filter((session) => !withdrawnSessions.has(session.id))
  const reviewCount = queue.totalCount
  const checkFailed = checkState.status === 'error' || (checkState.status === 'ready' && queue.checkSourceFailed)
  const reviewFailed = reviewState.status === 'error' || (reviewState.status === 'ready' && queue.sessionSourceFailed)
  const reviewsReady = dueState.status === 'ready' && !checkFailed && !reviewFailed
  useEffect(() => {
    if (queue.complete) {
      publishReviewCount(queue.dueCards.length, queue.otherCount)
    } else {
      publishReviewCount(null, null)
    }
  }, [queue.complete, queue.dueCards.length, queue.otherCount])

  const loading = [dueState, reviewState, checkState, threadState].some((state) => state.status === 'loading')
  const deferred = dueState.status === 'ready' && dueState.reviews.deferredReason === 'daily_limit'
  const firstUse = reviewsReady && threadState.status === 'ready' && !threads.length &&
    reviewCount === 0 && !recoverable.length && !needsReview.length && !otherChecks.length && !deferred

  // 与「现在」共用优先级。工作区会话必须经 openContent 打开。
  // 到期卡之间的先后由后端选择投影给出（`cardIds` 是它按 `choice` 排好的顺序）；
  // 这一块读失败时索性不传，计划就用各路来源自己的顺序，不编一个优先级。
  const selectionFacts: NowPlanSelection | undefined =
    selectionState.status === 'ready'
      ? {
          status: selectionState.selection.status,
          mode: selectionState.selection.mode,
          choice: selectionState.selection.choice,
          reasonCodes: selectionState.selection.reasonCodes,
          cardIds: selectionState.selection.items.map((item) => item.cardId),
        }
      : undefined
  const plan = buildNowPlan({
    dueReviews: due,
    todayChecks: dueChecks.filter((item) => item.threadId),
    threads,
    ...(selectionFacts ? { selection: selectionFacts } : {}),
  })
  const reviewStart = { reviewProgress: { current: 1, total: due.length } }
  const suggestedActions = plan.actions
    .filter((action) => action.kind !== 'wrap-up' && action.kind !== 'onboarding')
  const threadIdByPath = new Map(threads.map((thread) => [studyThreadPath(thread.id), thread.id]))
  const choices: {
    title: string
    detail: string
    basis: string
    completion: string
    label: string
    threadId?: string
    /** 后端选择投影的解释，只挂在它真正解释的那一个动作上。 */
    selectionBasis?: string
    start: () => void
  }[] = suggestedActions.map((action) => {
    const threadId = threadIdByPath.get(action.to)
    const thread = threadId ? threads.find((item) => item.id === threadId) : undefined
    const dueCard = due.find((item) => dueReviewPath(item.cardId) === action.to)
    const check = dueChecks.find((item) => `check:${item.scheduleId}` === action.id)
    const basis = action.kind === 'due-review'
      ? dueReviewActionBasis(dueCard)
      : action.kind === 'continue-thread'
        ? threadActionBasis(thread)
        : check
          ? `你安排的手动复查已到期（${localDateLabel(check.dueAt)}）。`
          : '今天的学习安排。'
    const completion = action.kind === 'due-review'
      ? '提交这张卡的作答；跳过或延后不会记为已作答。'
      : action.kind === 'continue-thread'
        ? threadActionCompletion(thread)
        : check
          ? '完成这次手动复查并保存回答；跳过或延后不会记为已作答。'
          : '完成这项学习安排。'
    const selectionBasis =
      plan.selectionBasis && plan.actions[0]?.id === action.id ? plan.selectionBasis : null
    return {
      title: action.title,
      detail: action.detail,
      basis,
      completion,
      label: action.kind === 'continue-thread' ? '继续学习' : '开始复习',
      threadId,
      ...(selectionBasis ? { selectionBasis } : {}),
      start: () => { void navigate(action.to, action.kind === 'due-review' ? { state: reviewStart } : {}) },
    }
  })
  const sessionCheck = dueChecks.find((item) => !item.threadId)
  if (sessionCheck) {
    choices.push({
      title: scopeLabel(sessionCheck), detail: '你安排的复习已到期。',
      basis: `你安排的手动复查已到期（${localDateLabel(sessionCheck.dueAt)}）。`,
      completion: '完成这次复习并保存回答；跳过或延后不会记为已作答。',
      label: '开始复习', start: () => openTodayCheck(sessionCheck),
    })
  }
  if (resumableSessions.length) {
    const session = resumableSessions.find((item) => item.state === 'active') ?? resumableSessions[0]
    choices.push({
      title: scopeLabel(session), detail: REVIEW_SESSION_STATE_LABELS[session.state],
      basis: `你有一个「${REVIEW_SESSION_STATE_LABELS[session.state]}」的复习会话。`,
      completion: '完成这一轮复习并结束会话；跳过不会记为已作答。',
      label: '继续复习', start: () => openReviewSession(session.id),
    })
  }
  if (threads.length && !plan.actions.some((action) => action.kind === 'continue-thread')) {
    const thread = threads[0]
    choices.push({
      title: thread.title || thread.problemStatement, detail: threadCheckpointLine(thread),
      basis: threadActionBasis(thread), completion: threadActionCompletion(thread),
      label: '继续学习', threadId: thread.id, start: () => { void navigate(studyThreadPath(thread.id)) },
    })
  }
  const suggestion = loading ? undefined : choices[choice] ?? choices[0]
  // 只为主推荐线程按需只读一次已有题包；不逐条加载、不触发生成。
  const recommendationThreadId = suggestion?.threadId ?? null
  const recommendationThread = recommendationThreadId
    ? threads.find((thread) => thread.id === recommendationThreadId)
    : undefined
  useEffect(() => {
    if (!recommendationThread) {
      const seq = ++progressSeqRef.current
      void Promise.resolve().then(() => {
        if (seq !== progressSeqRef.current) return
        setRecommendationProgress(null)
      })
      return
    }
    const controller = new AbortController()
    const seq = ++progressSeqRef.current
    const thread = recommendationThread
    void Promise.resolve().then(() => {
      if (controller.signal.aborted || seq !== progressSeqRef.current) return
      setRecommendationProgress({ threadId: thread.id, status: 'loading', progress: null })
    })
    readPracticePackProgress(thread, controller.signal)
      .then((progress) => {
        if (controller.signal.aborted || seq !== progressSeqRef.current) return
        setRecommendationProgress(
          progress
            ? { threadId: thread.id, status: 'ready', progress }
            : { threadId: thread.id, status: 'fallback', progress: null },
        )
      })
      .catch(() => {
        if (controller.signal.aborted || seq !== progressSeqRef.current) return
        setRecommendationProgress({ threadId: thread.id, status: 'fallback', progress: null })
      })
    return () => {
      controller.abort()
    }
  }, [recommendationThread])
  const resumeProgress =
    recommendationThread &&
    recommendationProgress?.threadId === recommendationThread.id &&
    recommendationProgress.status === 'ready'
      ? recommendationProgress.progress
      : null
  const progressLine = resumeProgress && recommendationThread
    ? resumeProgress.completed
      ? `已作答 ${resumeProgress.answeredCount} / ${resumeProgress.totalItems} 题 · 全部作答，可查看小结`
      : `已作答 ${resumeProgress.answeredCount} / ${resumeProgress.totalItems} 题`
    : null
  const resumeTarget =
    resumeProgress && recommendationThread
      ? resumeProgress.completed
        ? studyThreadPracticeSummaryPath(recommendationThread.id)
        : resumeProgress.nextUnansweredItemId
          ? studyThreadPracticeItemPath(
              recommendationThread.id,
              resumeProgress.nextUnansweredItemId,
            )
          : null
      : null
  // 「现在先做」已经指向的线程不在「接着上次」里再列一遍。
  const continueThreads = threads.filter((thread) => thread.id !== suggestion?.threadId).slice(0, 3)
  const suggestedCard = due.find((item) => dueReviewPath(item.cardId) === suggestedActions[choice]?.to)
  const sourceThread = suggestedCard?.learningUnitId
    ? threads.find((thread) => thread.sourceRef?.learningUnitId === suggestedCard.learningUnitId)
    : undefined
  const today = new Date()
  const date = `${today.getMonth() + 1} 月 ${today.getDate()} 日 · 周${'日一二三四五六'[today.getDay()]}`

  return (
    <div className="@container mx-auto w-full max-w-3xl space-y-5 [overflow-wrap:anywhere]">
      <PageHeader title="今天" actions={<span className={META}>{date}</span>} />
      {selectionState.status === 'error' && (
        <ReadError
          testId="today-selection-error"
          message={selectionState.message}
          retry={retrySelection}
        />
      )}
      {suggestion && (
        <section aria-label="现在先做" className={`${SURFACE_GROUP} mb-4! space-y-4 p-5 @[560px]:p-6`}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm font-medium text-[var(--primary)]">现在先做</p>
            {progressLine && (
              <p data-testid="today-suggestion-progress" className="rounded-control bg-[var(--surface-soft)] px-3 py-1 text-sm font-medium tabular-nums text-[var(--ink)]">
                {progressLine}
              </p>
            )}
          </div>
          <div className="space-y-1">
            <h2 className="text-xl font-semibold leading-7 text-[var(--ink)]" aria-live="polite">{suggestion.title}</h2>
            {suggestion.detail && !suggestion.detail.includes(suggestion.title) ? (
              <p className="whitespace-pre-wrap text-base leading-6 text-[var(--ink)]">{suggestion.detail}</p>
            ) : null}
          </div>
          <dl className="space-y-2 border-t border-[var(--border-soft)] pt-4 text-sm leading-6">
            {suggestion.selectionBasis && (
              <div className="grid gap-x-4 @[420px]:grid-cols-[5rem_1fr]" data-testid="today-suggestion-selection-basis">
                <dt className="font-medium text-[var(--secondary)]">优先依据</dt>
                <dd className="min-w-0 text-[var(--secondary)]">{suggestion.selectionBasis}</dd>
              </div>
            )}
            <div className="grid gap-x-4 @[420px]:grid-cols-[5rem_1fr]" data-testid="today-suggestion-basis">
              <dt className="font-medium text-[var(--secondary)]">依据</dt>
              <dd className="min-w-0 text-[var(--secondary)]">{suggestion.basis}</dd>
            </div>
            <div className="grid gap-x-4 @[420px]:grid-cols-[5rem_1fr]" data-testid="today-suggestion-completion">
              <dt className="font-medium text-[var(--ink)]">完成标准</dt>
              <dd className="min-w-0 text-[var(--ink)]">
                {practiceActionCompletion(suggestion.threadId ? resumeProgress : null, suggestion.completion)}
              </dd>
            </div>
          </dl>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="primary"
              className="min-h-9 text-[length:var(--text-detail)] font-medium"
              disabled={isBusy}
              onClick={() => {
                if (resumeTarget) {
                  void navigate(resumeTarget)
                  return
                }
                suggestion.start()
              }}
            >
              {suggestion.label}<Icon icon={ArrowRight} className="size-4" iconClassName="size-3.5" />
            </Button>
            {choices.length > 1 && (
              <Button variant="ghost" className="min-h-9 text-[length:var(--text-detail)] font-medium" onClick={() => setChoice((choice + 1) % choices.length)}>换个安排</Button>
            )}
            {sourceThread && (
              <Link to={studyThreadPath(sourceThread.id)} className="ml-auto rounded-control px-3 py-2 text-detail font-medium text-[var(--secondary)] hover:bg-[var(--state-hover)]">回看学习记录</Link>
            )}
          </div>
        </section>
      )}
      {firstUse && <h2 className="pt-6 text-xl font-semibold">想先弄懂什么？</h2>}
      <section
        aria-label="快速投入学习"
        data-testid="today-quick-start"
        data-drag-active={isDragActive ? 'true' : 'false'}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
        className="space-y-2"
      >
        <input
          ref={fileInputRef}
          type="file"
          aria-label="拖入或选择资料文件"
          accept={IMPORT_ACCEPT_ATTRIBUTE}
          disabled={isBusy}
          hidden
          onChange={(event) => void handleFileImport(event.target.files?.[0] ?? null)}
        />
        <form
          onSubmit={handleTopicSubmit}
          className={`flex flex-wrap items-center gap-1 rounded-panel border py-1.5 pr-2 pl-4 shadow-[0_1px_2px_rgba(20,24,31,0.03)] focus-within:border-[var(--ring)] ${
            isDragActive ? 'border-dashed border-[var(--primary)] bg-[var(--primary-fixed)]'
              : 'border-[var(--border)] bg-[var(--panel-bg)]'
          }`}
        >
          <Icon icon={Plus} className="size-4 text-[var(--muted)]" iconClassName="size-4" />
          <input
            ref={topicInputRef}
            aria-label="想学的主题或问题"
            aria-describedby="quick-start-help"
            type="text"
            value={topicInput}
            disabled={isBusy}
            onChange={(event) => {
              setTopicInput(event.target.value)
              if (quickStartError) setQuickStartError(null)
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && event.nativeEvent.isComposing) event.preventDefault()
            }}
            placeholder="输入问题、课文主题，或拖入一份资料"
            className="h-11 min-w-0 flex-[1_1_12rem] rounded-control bg-transparent px-2 text-[15px] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
          />
          {topicInput.trim() && (
            <Button type="submit" variant="primary" disabled={isBusy} className="min-h-9 px-4 text-[length:var(--text-detail)] font-semibold">
              {creatingThread ? '创建中…' : '开始学习'}
            </Button>
          )}
          <Button type="button" variant="ghost" disabled={isBusy} className="min-h-9 gap-2 px-3 text-[length:var(--text-detail)] font-medium text-[var(--secondary)]"
            onClick={() => fileInputRef.current?.click()}>
            <Icon icon={importState ? Loader2 : Upload} className="size-4" iconClassName={cn('size-3.5', importState && 'motion-safe:animate-spin')} />
            {importState ? '导入中…' : '导入资料'}
          </Button>
        </form>
        <p id="quick-start-help" data-testid="today-quick-start-difference" className={firstUse ? META : 'sr-only'}>
          输入主题直接开始学习，拖入或选择文件会存入「资料库」。
        </p>
        {firstUse && !topicInput && (
          <div className="flex flex-wrap items-center gap-2">
            {FIRST_USE_SUGGESTIONS.map((sample, index) => (
              <Button
                key={sample}
                variant="ghost"
                className="min-h-8 rounded-full border border-transparent bg-[var(--surface-container-low)] px-3 text-[length:var(--text-detail)] font-normal text-[var(--secondary)] hover:bg-[var(--surface-container)]"
                disabled={isBusy}
                onClick={() => {
                  setTopicInput(sample)
                  topicInputRef.current?.focus()
                }}
              >
                {index === 0 ? `试试「${sample}」` : sample}
              </Button>
            ))}
          </div>
        )}
        {importState && <p role="status" className={META}>{importPhaseLabel(importState.phase, importState.fileName)}</p>}
        {quickStartError && <p role="alert" className="text-sm text-[var(--error-text)]">{quickStartError}</p>}
      </section>

      {(firstUse || threadState.status !== 'ready' || continueThreads.length > 0 || recentThreads.length > threads.length) && (
        <section aria-labelledby="today-continue-heading" data-testid="today-continue-card">
          <div className="mb-1 flex min-h-10 items-center justify-between gap-3">
            <h2 id="today-continue-heading" className={firstUse || !continueThreads.length ? 'sr-only' : GROUP_TITLE}>
              {firstUse || !continueThreads.length ? '学习记录' : '接着上次'}
            </h2>
            <Button asChild variant="ghost" className="min-h-8 gap-2 px-3 text-xs font-medium text-[var(--secondary)]">
              <Link to="/threads">全部记录<Icon icon={ArrowRight} className="size-4" iconClassName="size-3.5" /></Link>
            </Button>
          </div>
          {threadState.status === 'loading' && <p role="status" className={META}>正在读取最近学习…</p>}
          {threadState.status === 'error' && <ReadError message={threadState.message} retry={retryThreads} />}
          {continueThreads.length > 0 && (
            <ul data-testid="today-continue-list" className={LIST}>
              {continueThreads.map((thread) => (
                <li key={thread.id}>
                  <Link to={studyThreadPath(thread.id)} className={`${ROW} items-center gap-3`}>
                    <span aria-hidden className="flex size-10 shrink-0 items-center justify-center rounded-[8px] bg-[var(--primary-fixed)] text-[var(--on-primary-fixed-variant)]">
                      <Icon icon={FileText} className="size-4" iconClassName="size-4" />
                    </span>
                    <span className="min-w-0 flex-1 space-y-1">
                      <span className="block text-[15px] font-semibold leading-6">{thread.title || thread.problemStatement}</span>
                      <span className={`block ${META}`}>{threadCheckpointLine(thread)}</span>
                    </span>
                    <span className="shrink-0 text-xs text-[var(--muted)]">{formatRelativeTime(thread.updatedAt || thread.createdAt)}</span>
                    <Icon icon={ChevronRight} className="size-4 text-[var(--muted)]" iconClassName="size-3" />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
      {!firstUse && (
        <section aria-labelledby="today-review-heading" data-testid="today-review-card">
          <div className="mb-1 flex min-h-10 flex-wrap items-center justify-between gap-2">
            <h2 id="today-review-heading" className={GROUP_TITLE}>
              今日复习{reviewsReady && reviewCount !== null && reviewCount > 0 ? ` · ${reviewCount} 项` : ''}
            </h2>
            {queue.cardRoundCount !== null && queue.cardRoundCount > 1 && (
              <Button asChild variant="ghost" className="min-h-8 gap-2 px-3 text-xs font-medium text-[var(--secondary)]">
                <Link to={dueReviewPath(due[0].cardId)} state={reviewStart} data-testid="today-card-round">连续复习 {queue.cardRoundCount} 张卡<Icon icon={ArrowRight} className="size-4" iconClassName="size-3.5" /></Link>
              </Button>
            )}
          </div>
          {queue.previewTruncated && queue.totalCount !== null && (
            <p data-testid="today-preview-note" className={META}>
              当前预览 {queue.previewCount} 项，共 {queue.totalCount} 项待办。
            </p>
          )}
          {reviewsReady && !queue.complete && (
            <p data-testid="today-window-note" className={META}>
              部分待办可能超出当前读取窗口，总数未知。
            </p>
          )}
          {[dueState, checkState, reviewState].some((state) => state.status === 'loading') &&
            <p role="status" className={META}>正在读取复习安排…</p>}
          {dueState.status === 'error' && <ReadError testId="today-due-error" message={dueState.message} retry={retryDue} />}
          {checkState.status === 'error' && <ReadError testId="today-check-error" message={checkState.message} retry={retryChecks} />}
          {checkState.status === 'ready' && queue.checkSourceFailed && <ReadError testId="today-check-error" message="读取排期复习失败" retry={retryChecks} />}
          {reviewState.status === 'error' && <ReadError testId="today-review-error" message={reviewState.message} retry={retryReviews} />}
          {reviewState.status === 'ready' && queue.sessionSourceFailed && <ReadError testId="today-review-error" message="读取复习安排失败" retry={retryReviews} />}
          {due.length > 0 && (
            <ul data-testid="today-due-list" className={LIST}>
              {due.map((item) => (
                <li key={item.cardId}>
                  <Link to={dueReviewPath(item.cardId)} state={reviewStart} className={ROW}
                    data-material-state={item.materialState}>
                    <span aria-hidden className={DOT} />
                    <span className="min-w-0 flex-1 space-y-1">
                      <span className="block font-medium">{item.unitTitle}</span>
                      {item.coverage ? (
                        <span data-testid="today-due-coverage" data-coverage={item.coverage.status} className={`block ${META}`}>
                          {COVERAGE_LABELS[item.coverage.status]}
                        </span>
                      ) : (
                        <span className={`block ${META}`}>
                          {localDateLabel(item.dueAt)} 到期
                          {item.materialState === 'retained_same_content' && ' · 资料已重新解析（内容一致），仍可作答'}
                        </span>
                      )}
                    </span>
                    <span className={META}>到期复查</span>
                    <Icon icon={ChevronRight} className="size-4 text-[var(--muted)]" iconClassName="size-3" />
                  </Link>
                </li>
              ))}
            </ul>
          )}
          <CheckList items={dueChecks} onOpen={openTodayCheck} testId="today-check-list" />
          {recoverable.length > 0 && (
            <div className="space-y-1 pt-2">
              <h3 className={META}>资料重新解析后仅可回看</h3>
              <ul data-testid="today-recoverable-list" className={LIST}>
                {recoverable.map((item) => {
                  const readingPath = item.canRead && item.documentId && item.learningUnitId
                    ? `/read/${encodeURIComponent(item.documentId)}/${encodeURIComponent(item.learningUnitId)}`
                    : null
                  const statusLabel = item.canRead ? '仅可回看' : '不可回看'
                  const body = (
                    <>
                      <span className="min-w-0 flex-1 space-y-1">
                        <span className="block font-medium">{item.unitTitle}</span>
                        <span className={`block ${META}`}>{item.message}</span>
                      </span>
                      <span data-testid="today-recoverable-status" data-reason={item.reason} className={META}>
                        {statusLabel}
                      </span>
                      {readingPath && (
                        <Icon icon={ChevronRight} className="size-4 text-[var(--muted)]" iconClassName="size-3" />
                      )}
                    </>
                  )
                  return (
                    <li key={item.cardId} data-testid="today-recoverable-item" data-card-id={item.cardId}>
                      {readingPath ? (
                        <Link to={readingPath} className={ROW} title="回看旧版章节">{body}</Link>
                      ) : (
                        <div className={`${ROW} hover:bg-transparent`}>{body}</div>
                      )}
                    </li>
                  )
                })}
              </ul>
            </div>
          )}
          {needsReview.length > 0 && (
            <div className="space-y-1 pt-2">
              <h3 className={META}>需回看</h3>
              <ul data-testid="today-needs-review-list" className={LIST}>
                {needsReview.map((item) => (
                  <li key={`${item.threadId}:${item.itemId}`} data-testid="today-needs-review-item">
                    <Link to={studyThreadPracticeItemPath(item.threadId, item.itemId)} className={ROW}
                      title="回到原线程巩固这道题">
                      <span className="min-w-0 flex-1 space-y-1">
                        <span className="block font-medium">{item.threadTitle}</span>
                        <span className={`block ${META}`}>{item.promptSummary}</span>
                      </span>
                      <span data-testid="today-needs-review-badge" className={META}>需回看</span>
                      <Icon icon={ChevronRight} className="size-4 text-[var(--muted)]" iconClassName="size-3" />
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {sessions.length > 0 && (
            <ul data-testid="today-review-list" className={LIST}>
              {sessions.map((session) => (
                <li key={session.id}>
                  <button type="button" className={ROW} onClick={() => openReviewSession(session.id)}
                    title="在中央工作区打开这次复习">
                    <span aria-hidden className={DOT} />
                    <span className="min-w-0 flex-1 font-medium">
                      {withdrawnSessions.has(session.id) ? '复习会话（关联线程已撤回）' : scopeLabel(session)}
                    </span>
                    <span className={META}>{REVIEW_SESSION_STATE_LABELS[session.state]}</span>
                    <Icon icon={ChevronRight} className="size-4 text-[var(--muted)]" iconClassName="size-3" />
                  </button>
                </li>
              ))}
            </ul>
          )}
          {deferred && <p className={META}>受每日复习上限限制，部分项目已延后。</p>}
          {deferred && (
            <p data-testid="today-due-preview-note" className={META}>
              本轮仅显示 {due.length} 张到期卡，其余延后到之后的复习安排。
            </p>
          )}
          {reviewsReady && reviewCount === 0 && !recoverable.length && !needsReview.length && !deferred && (
            <p data-testid="today-review-empty" className={META}>今天暂时没有待复习项目。</p>
          )}
        </section>
      )}
      {otherChecks.length > 0 && (
        <section aria-label="其他排期">
          <h2 className={`${GROUP_TITLE} mb-2`}>其他排期</h2>
          <CheckList items={otherChecks} onOpen={openTodayCheck} testId="today-other-checks" />
        </section>
      )}
    </div>
  )
}
