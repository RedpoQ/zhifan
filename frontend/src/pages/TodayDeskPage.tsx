import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowRight, Clock, FileUp, Loader2, Play, RotateCw } from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { PageHeader } from '@/components/ui/page-header'
import { SURFACE_SECTION } from '@/components/ui/surface'
import { CARD_TITLE } from '@/components/ui/typography'
import {
  IMPORT_ACCEPT_ATTRIBUTE,
  importMaterialToWorkbench,
  type ImportPhase,
} from '@/components/workspace/import-material'
import { getTodayReviews, type TodayReviews } from '@/lib/clients/release'
import {
  listReviewSessions,
  listTodayChecks,
  type ReviewSession,
  type TodayCheckItem,
} from '@/lib/clients/review'
import {
  createStudyThread,
  listStudyThreads,
  nextIdempotencyKey,
  notifyStudyThreadsChanged,
  subscribeStudyThreadsChanged,
  type StudyThreadSummary,
} from '@/lib/clients/study-threads'
import { scopeLabel } from '@/lib/review/review-facts'
import { REVIEW_SESSION_STATE_LABELS } from '@/lib/review/review-labels'
import { WORKSPACE_PATH, dueReviewPath, studyThreadPath } from '@/lib/routes'
import { openContent } from '@/lib/workspace/open-content'

const MAX_TODAY_REVIEW_ITEMS = 5
const REVIEW_FETCH_LIMIT = 20
/** 手动排期投影的窗口；服务端先按 scheduled 筛再截断，不看已处理的行。 */
const TODAY_CHECK_LIMIT = 10
/**
 * 首页只要「还没结束」的会话。这个选择必须交给服务端：`limit` 是窗口，
 * 在客户端筛「prepared/active」会让更旧的待办被更新的已结束会话挤出窗口。
 */
const TODAY_REVIEW_STATES = ['prepared', 'active'] as const
const THREAD_FETCH_LIMIT = 8

type AsyncListState<T> =
  | { status: 'loading' }
  | { status: 'ready'; items: T[] }
  | { status: 'error'; message: string }

type TodayReviewState =
  | { status: 'loading' }
  | { status: 'ready'; reviews: TodayReviews }
  | { status: 'error'; message: string }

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
  return `${localDateLabel(item.dueAt)} 复查`
}

function threadCheckpointLine(thread: StudyThreadSummary): string {
  const parts: string[] = []
  if (thread.checkpointSummary) {
    parts.push(`上次断点：${thread.checkpointSummary}`)
  }
  if (thread.nextAction) {
    parts.push(`下一步：${thread.nextAction}`)
  }
  if (parts.length > 0) return parts.join(' · ')
  if (thread.title && thread.problemStatement && thread.title !== thread.problemStatement) {
    return thread.problemStatement
  }
  return '继续上次学习'
}

export function TodayDeskPage() {
  const navigate = useNavigate()
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const mountedRef = useRef(true)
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

  const [threadState, setThreadState] = useState<AsyncListState<StudyThreadSummary>>({ status: 'loading' })
  const [threadReloadNonce, setThreadReloadNonce] = useState(0)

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
        // 状态选择已在服务端完成；这里再筛一次只是不把混合状态的窗口渲染成待办，
        // 不承担分页或「哪些算待办」的职责。
        const pending = sessions
          .filter((session) => session.state === 'prepared' || session.state === 'active')
          .slice(0, MAX_TODAY_REVIEW_ITEMS)
        setReviewState({ status: 'ready', items: pending })
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setReviewState({
          status: 'error',
          message: describeError(reason, '读取复查安排失败'),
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
          message: describeError(reason, '读取今日复查失败'),
        })
      })
    return () => controller.abort()
  }, [dueReloadNonce])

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
          message: describeError(reason, '读取手动排期失败'),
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
        setThreadState({ status: 'ready', items: res.threads })
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setThreadState({
          status: 'error',
          message: describeError(reason, '读取学习线程失败'),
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

  const retryChecks = useCallback(() => {
    setCheckState({ status: 'loading' })
    setCheckReloadNonce((n) => n + 1)
  }, [])

  const retryThreads = useCallback(() => {
    setThreadState({ status: 'loading' })
    setThreadReloadNonce((n) => n + 1)
  }, [])

  const isBusy = creatingThread || importState !== null

  // 只数后端判为 due 的行。未知日期的排期不算到期的 0，也不因此进这个数。
  const dueCheckCount =
    checkState.status === 'ready'
      ? checkState.items.filter((item) => item.dueStatus === 'due').length
      : 0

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
      if (reason instanceof DOMException && reason.name === 'AbortError') return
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
      const derivedTitle = trimmed.split('\n')[0].slice(0, 32)
      const created = await createStudyThread({
        idempotencyKey: nextIdempotencyKey('today-quick-start'),
        title: derivedTitle,
        problemStatement: trimmed,
      })
      notifyStudyThreadsChanged()
      if (!mountedRef.current) return
      navigate(studyThreadPath(created.bundle.thread.id))
    } catch (reason: unknown) {
      if (!mountedRef.current) return
      setQuickStartError(describeError(reason, '创建学习线程失败，请重试'))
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

  return (
    <div className="mx-auto w-full max-w-5xl space-y-6">
      <PageHeader title="今日学习台" />

      <section
        aria-label="快速投入学习"
        data-testid="today-quick-start"
        data-drag-active={isDragActive ? 'true' : 'false'}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
        className={`${SURFACE_SECTION} p-4 transition-colors sm:p-5 ${
          isDragActive ? 'border-[var(--primary)] bg-[var(--surface-container-low)]' : ''
        }`}
      >
        <input
          ref={fileInputRef}
          type="file"
          aria-label="拖入或选择资料文件"
          accept={IMPORT_ACCEPT_ATTRIBUTE}
          disabled={isBusy}
          className="sr-only"
          onChange={(event) => {
            void handleFileImport(event.target.files?.[0] ?? null)
          }}
        />

        {/*
          #155 的收敛方案 (b)：「主题」与「文件」是两条不同产物的入口，
          并排放在一起就必须一句话说清各自产出什么。
        */}
        <p data-testid="today-quick-start-difference" className="mb-3 text-xs leading-5 text-[var(--secondary)]">
          输入主题只新建一条学习线程；拖入或选择文件只把资料读进来，之后到「资料库」找它。
        </p>

        <form onSubmit={handleTopicSubmit} className="flex flex-col gap-3 sm:flex-row sm:items-center">
          <div className="min-w-0 flex-1">
            <label htmlFor="today-topic-input" className="sr-only">
              想学的主题或问题
            </label>
            <input
              id="today-topic-input"
              type="text"
              value={topicInput}
              disabled={isBusy}
              onChange={(event) => {
                setTopicInput(event.target.value)
                if (quickStartError) setQuickStartError(null)
              }}
              placeholder="输入想学的主题或问题，或拖入 PDF / Markdown / PPTX / DOCX…"
              className="h-10 w-full min-w-0 rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-3 text-sm text-[var(--ink)] placeholder:text-[var(--muted)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
            />
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="secondary"
              disabled={isBusy}
              className="h-10 min-h-10 whitespace-nowrap"
              onClick={() => fileInputRef.current?.click()}
            >
              <Icon
                icon={importState ? Loader2 : FileUp}
                className="h-5 w-5"
                iconClassName={importState ? 'motion-safe:animate-spin' : undefined}
              />
              <span>{importState ? '导入中…' : '导入资料'}</span>
            </Button>
            <Button
              type="submit"
              variant="primary"
              disabled={isBusy || !topicInput.trim()}
              className="h-10 min-h-10 whitespace-nowrap"
            >
              <Icon
                icon={creatingThread ? Loader2 : Play}
                className="h-5 w-5"
                iconClassName={creatingThread ? 'motion-safe:animate-spin' : undefined}
              />
              <span>{creatingThread ? '创建中…' : '开始学习'}</span>
            </Button>
          </div>
        </form>

        {importState && (
          <p role="status" className="mt-3 text-xs text-[var(--secondary)]">
            {importPhaseLabel(importState.phase, importState.fileName)}
          </p>
        )}

        {quickStartError && (
          <p role="alert" className="mt-3 text-xs text-[var(--error-text)]">
            {quickStartError}
          </p>
        )}
      </section>

      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        <section
          aria-labelledby="today-review-heading"
          data-testid="today-review-card"
          className={`${SURFACE_SECTION} flex min-w-0 flex-col space-y-4 p-5 sm:p-6`}
        >
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Icon icon={Clock} className="h-5 w-5 text-[var(--primary)]" />
              <h2 id="today-review-heading" className={CARD_TITLE}>
                今日 3 分钟复查
              </h2>
            </div>
          </div>

          {reviewState.status === 'ready' && reviewState.items.length > 0 && (
            <h3 className="text-xs font-medium text-[var(--secondary)]">复习会话</h3>
          )}
          {reviewState.status === 'loading' ? (
            <p className="text-sm text-[var(--muted)]" data-testid="today-review-loading">正在读取复查安排…</p>
          ) : reviewState.status === 'error' ? (
            <div role="alert" data-testid="today-review-error" className="space-y-3 text-sm">
              <p className="text-[var(--error-text)]">{reviewState.message}</p>
              <Button type="button" variant="secondary" onClick={retryReviews}>
                <Icon icon={RotateCw} className="h-5 w-5" />
                <span>重试</span>
              </Button>
            </div>
          ) : reviewState.items.length === 0 ? (
            <p className="text-sm text-[var(--secondary)]" data-testid="today-review-empty">今天暂时没有待复查项目。</p>
          ) : (
            <ul data-testid="today-review-list" className="divide-y divide-[var(--border-soft)]">
              {reviewState.items.map((session) => (
                <li key={session.id} className="py-1 first:pt-0 last:pb-0">
                  <button
                    type="button"
                    onClick={() => openReviewSession(session.id)}
                    title="在中央工作区打开这次复查"
                    className="flex w-full items-center justify-between gap-3 rounded-control px-3 py-3 text-left transition-colors hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                  >
                    <span className="min-w-0 flex-1 truncate text-sm font-medium text-[var(--ink)]">
                      {scopeLabel(session)}
                    </span>
                    <span className="shrink-0 rounded-full bg-[var(--surface-soft)] px-3 py-1 text-xs text-[var(--secondary)]">
                      {REVIEW_SESSION_STATE_LABELS[session.state]}
                    </span>
                    <Icon icon={ArrowRight} className="shrink-0 text-[var(--secondary)]" />
                  </button>
                </li>
              ))}
            </ul>
          )}

          <div className="space-y-3 border-t border-[var(--border-soft)] pt-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-xs font-medium text-[var(--secondary)]">手动排期的检查</h3>
              {dueCheckCount > 0 && (
                <span className="text-xs tabular-nums text-[var(--secondary)]">
                  {dueCheckCount} 项已到期
                </span>
              )}
            </div>
            {checkState.status === 'loading' ? (
              <p role="status" className="text-sm text-[var(--muted)]" data-testid="today-check-loading">
                正在读取手动排期…
              </p>
            ) : checkState.status === 'error' ? (
              <div role="alert" data-testid="today-check-error" className="space-y-3 text-sm">
                <p className="text-[var(--error-text)]">{checkState.message}</p>
                <Button type="button" variant="secondary" onClick={retryChecks}>
                  <Icon icon={RotateCw} className="h-5 w-5" />
                  <span>重试</span>
                </Button>
              </div>
            ) : checkState.items.length === 0 ? (
              <p className="text-sm text-[var(--secondary)]" data-testid="today-check-empty">
                没有手动排期的检查。
              </p>
            ) : (
              <ul data-testid="today-check-list" className="divide-y divide-[var(--border-soft)]">
                {checkState.items.map((item) => (
                  <li key={item.scheduleId} className="py-1 first:pt-0 last:pb-0">
                    {item.sourceStatus === 'ready' ? (
                      <button
                        type="button"
                        onClick={() => openTodayCheck(item)}
                        title={item.threadId ? '回到来源学习线程' : '在中央工作区打开这次复查'}
                        className="flex w-full items-center justify-between gap-3 rounded-control px-3 py-3 text-left transition-colors hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                      >
                        <span className="min-w-0 flex-1 truncate text-sm font-medium text-[var(--ink)]">
                          {scopeLabel(item)}
                        </span>
                        <span
                          data-testid="today-check-status"
                          data-due-status={item.dueStatus}
                          className="shrink-0 text-xs tabular-nums text-[var(--secondary)]"
                        >
                          {checkDueLabel(item)}
                        </span>
                        <Icon icon={ArrowRight} className="shrink-0 text-[var(--secondary)]" />
                      </button>
                    ) : (
                      <div
                        data-testid="today-check-unavailable"
                        data-due-status={item.dueStatus}
                        className="flex w-full items-center justify-between gap-3 px-3 py-3 text-sm"
                      >
                        <span className="min-w-0 flex-1 truncate text-[var(--secondary)]">
                          {scopeLabel(item)}
                        </span>
                        <span className="shrink-0 text-xs text-[var(--secondary)]">
                          来源已不可用
                        </span>
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>

          {(dueState.status !== 'ready' ||
            dueState.reviews.items.length > 0 ||
            dueState.reviews.deferredReason === 'daily_limit' ||
            (reviewState.status === 'ready' && reviewState.items.length > 0)) && (
            <div className="space-y-3 border-t border-[var(--border-soft)] pt-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-xs font-medium text-[var(--secondary)]">今日到期卡</h3>
                {dueState.status === 'ready' && (
                  <span className="text-xs tabular-nums text-[var(--secondary)]">
                    今日待复查 {dueState.reviews.remainingToday} 项
                  </span>
                )}
              </div>
              {dueState.status === 'loading' ? (
                <p role="status" className="text-sm text-[var(--muted)]" data-testid="today-due-loading">正在读取今日队列…</p>
              ) : dueState.status === 'error' ? (
                <div role="alert" data-testid="today-due-error" className="space-y-3 text-sm">
                  <p className="text-[var(--error-text)]">{dueState.message}</p>
                  <Button type="button" variant="secondary" onClick={retryDue}>
                    <Icon icon={RotateCw} className="h-5 w-5" />
                    重试
                  </Button>
                </div>
              ) : dueState.reviews.items.length === 0 ? (
                <p className="text-sm text-[var(--secondary)]" data-testid="today-due-empty">今天暂时没有到期卡。</p>
              ) : (
                <ul data-testid="today-due-list" className="divide-y divide-[var(--border-soft)]">
                  {dueState.reviews.items.map((item) => (
                    <li key={item.cardId} className="py-1 first:pt-0 last:pb-0">
                      <Link
                        to={dueReviewPath(item.cardId)}
                        className="flex w-full items-center justify-between gap-3 rounded-control px-3 py-3 text-left transition-colors hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                      >
                        <span className="min-w-0 flex-1 truncate text-sm font-medium text-[var(--ink)]">
                          {item.unitTitle}
                        </span>
                        {item.coverage !== null && (
                          <span
                            data-testid="today-due-coverage"
                            data-coverage={item.coverage.status}
                            className="shrink-0 text-xs text-[var(--secondary)]"
                          >
                            {COVERAGE_LABELS[item.coverage.status]}
                          </span>
                        )}
                        <Icon icon={ArrowRight} className="shrink-0 text-[var(--primary)]" />
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
              {dueState.status === 'ready' && dueState.reviews.deferredReason === 'daily_limit' && (
                <p className="text-sm text-[var(--secondary)]">受每日复查上限限制，部分项目已延后。</p>
              )}
            </div>
          )}
        </section>

        <section
          aria-labelledby="today-continue-heading"
          data-testid="today-continue-card"
          className={`${SURFACE_SECTION} flex min-w-0 flex-col space-y-4 p-5 sm:p-6`}
        >
          <div className="flex items-center justify-between gap-2">
            <h2 id="today-continue-heading" className={CARD_TITLE}>
              接着上次继续
            </h2>
            <Link
              to="/threads"
              className="shrink-0 text-xs font-medium text-[var(--secondary)] transition-colors hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
            >
              全部记录
            </Link>
          </div>

          {threadState.status === 'loading' ? (
            <p className="text-sm text-[var(--muted)]">正在读取最近学习…</p>
          ) : threadState.status === 'error' ? (
            <div role="alert" className="space-y-3 text-sm">
              <p className="text-[var(--error-text)]">{threadState.message}</p>
              <Button type="button" variant="secondary" onClick={retryThreads}>
                <Icon icon={RotateCw} className="h-5 w-5" />
                <span>重试</span>
              </Button>
            </div>
          ) : threadState.items.length === 0 ? (
            <p className="text-sm text-[var(--secondary)]">
              还没有进行中的学习记录，在上方输入主题或拖入资料即可开始。
            </p>
          ) : (
            <ul data-testid="today-continue-list" className="divide-y divide-[var(--border-soft)]">
              {threadState.items.map((thread) => (
                <li key={thread.id} className="py-1 first:pt-0 last:pb-0">
                  <Link
                    to={studyThreadPath(thread.id)}
                    className="flex items-center justify-between gap-3 rounded-control px-3 py-3 transition-colors hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <p className="truncate text-sm font-medium text-[var(--ink)]">
                        {thread.title || thread.problemStatement}
                      </p>
                      <p className="line-clamp-1 text-xs text-[var(--secondary)]">
                        {threadCheckpointLine(thread)}
                      </p>
                    </div>
                    <Icon icon={ArrowRight} className="shrink-0 text-[var(--primary)]" />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  )
}
