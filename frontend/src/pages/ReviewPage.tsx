import { useEffect, useMemo, useRef, useState } from 'react'
import {
  BookOpenCheck,
  Calendar,
  Clock,
  Layers,
  PlayCircle,
  SlidersHorizontal,
} from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'

import { ReviewWorkspace } from '@/components/review/ReviewWorkspace'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { Skeleton } from '@/components/ui/skeleton'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
import { CARD_TITLE } from '@/components/ui/typography'
import {
  activateReviewSession,
  closeReviewSession,
  getReviewSession,
  listReviewSchedules,
  listReviewSessions,
  REVIEW_COMPLETION_NOTICE,
  type ReviewSchedule,
  type ReviewSession,
} from '@/lib/clients/review'
import { getConfigStatus } from '@/lib/desktop-config-api'
import { readClock } from '@/lib/local-date'
import { dueFacts, dueScheduleRows, windowTruncated } from '@/lib/overview/overview-facts'
import {
  dueDateLabel,
  latestScheduleFor,
  reviewWriteFailure,
  scopeLabel,
} from '@/lib/review/review-facts'
import {
  reviewSelfAssessmentLabel,
  REVIEW_SESSION_STATE_LABELS,
} from '@/lib/review/review-labels'
import { useResolvedSchedules } from '@/lib/review/schedule-events'
import { WORKSPACE_PATH } from '@/lib/routes'
import { openContent } from '@/lib/workspace/open-content'

/**
 * 复习页 = A 的「可作答复习工作区」，数据全部来自新复习会话
 * （`/api/review-sessions`）与排期（`/api/review-schedules`）。
 *
 * 边界：
 * - **只用新会话形态**：不读写旧 `ReviewTask` 状态机；`/weakness` 只留一个入口链接。
 * - 状态以响应体为准：本页只调用 `activate` / `close`，不自己推断「算不算开始」。
 *   **只有 `active` 会话能作答**（后端 `record_response` 显式要求 `state == 'active'`）；
 *   `prepared` 会话先点「开始这回复习」，否则提交会被 409 拒绝。
 * - 没有待处理会话时是明确空态 + 真实去处，**不显示示例题目**：题目来自
 *   `review_prompts` 的真实记录，创建入口在学习单元的「为这个单元开始复习」上。
 * - 已结束的会话只在「已结束的复习」里只读回看（`getReviewSession` 返回 records），
 *   不会被画回待办，也不显示掌握结论。
 * - 读不到会话 / 排期 / 模型配置时各自显式报错，不把「没读到」画成「0 条」。
 * - **两个读取窗口都不是全量**（会话 20 条、排期 50 条）。排期按 `due_at` 升序返回，
 *   截断时留下的是**最早到期**的那些，没读到的是更晚 / 无日期的。所以空态的标题
 *   必须按真实状态分支（有到期 / 确实没到期且两窗未满 / 窗口满员 / 读取失败 /
 *   还在读），「没有」只能用在窗口未满且确实没到期这一种情况下。
 */

const READ_LIMIT = 20
const SCHEDULE_LIMIT = 50

type Loaded<T> =
  | { status: 'loading' }
  | { status: 'ready'; data: T }
  | { status: 'error'; message: string }

/**
 * 会话详情的读取结果。带上 `sessionId`：渲染时用「结果属于当前选中会话」判断，
 * 而不是在 effect 里同步把状态重置成 loading（那会触发级联渲染）。
 */
type DetailRecord =
  | { sessionId: string; status: 'ready'; data: ReviewSession }
  | { sessionId: string; status: 'error'; message: string }

type Readiness =
  | { status: 'loading' }
  | { status: 'configured' }
  | { status: 'unconfigured' }
  | { status: 'error'; message: string }

/** 开始 / 结束这次复习的写入状态：只呈现后端的结果，不在本地猜一个状态。 */
type TransitionState =
  | { status: 'idle' }
  | { status: 'saving' }
  | { status: 'error'; message: string }

function describeError(reason: unknown): string {
  return reason instanceof Error && reason.message ? reason.message : '读取失败，请稍后重试'
}

export function ReviewPage() {
  const navigate = useNavigate()
  const clock = useMemo(() => readClock(), [])
  const [sessions, setSessions] = useState<Loaded<ReviewSession[]>>({ status: 'loading' })
  const [schedules, setSchedules] = useState<Loaded<ReviewSchedule[]>>({ status: 'loading' })
  const [readiness, setReadiness] = useState<Readiness>({ status: 'loading' })
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detailRecord, setDetailRecord] = useState<DetailRecord | null>(null)
  const [reloadToken, setReloadToken] = useState(0)
  const [detailToken, setDetailToken] = useState(0)
  const [transition, setTransition] = useState<TransitionState>({ status: 'idle' })
  const [closeNotice, setCloseNotice] = useState<string | null>(null)
  const [historySelectedId, setHistorySelectedId] = useState<string | null>(null)
  const [historyRecord, setHistoryRecord] = useState<DetailRecord | null>(null)
  const [historyToken, setHistoryToken] = useState(0)
  // single-flight：连点「开始」时只靠 `disabled` 会漏第二下。
  const transitionInFlight = useRef(false)

  // 首屏状态就是 loading；重试由 {@link retry} 显式复位，effect 里只发请求。
  useEffect(() => {
    let cancelled = false

    listReviewSessions({ limit: READ_LIMIT })
      .then((data) => {
        if (!cancelled) setSessions({ status: 'ready', data })
      })
      .catch((reason: unknown) => {
        if (!cancelled) setSessions({ status: 'error', message: describeError(reason) })
      })

    listReviewSchedules({ limit: SCHEDULE_LIMIT })
      .then((data) => {
        if (!cancelled) setSchedules({ status: 'ready', data })
      })
      .catch((reason: unknown) => {
        if (!cancelled) setSchedules({ status: 'error', message: describeError(reason) })
      })

    getConfigStatus()
      .then((status) => {
        if (cancelled) return
        setReadiness({ status: status.configured ? 'configured' : 'unconfigured' })
      })
      .catch((reason: unknown) => {
        if (!cancelled) setReadiness({ status: 'error', message: describeError(reason) })
      })

    return () => {
      cancelled = true
    }
  }, [reloadToken])

  /**
   * 待处理工作集：`prepared`（等「开始这回复习」）与 `active`（可作答）。
   * 后端只有 `active` 接受作答，所以列表同时列出两种状态，由会话头部说明该做什么。
   */
  const editable = useMemo(
    () =>
      sessions.status === 'ready'
        ? sessions.data.filter(
            (session) => session.state === 'prepared' || session.state === 'active',
          )
        : [],
    [sessions],
  )

  /**
   * 选中的会话失效（被删/状态变化）时退回第一条待处理会话——在渲染期推导，
   * 不用 effect 再写一次 state。
   */
  const selectedSessionId =
    selectedId && editable.some((session) => session.id === selectedId)
      ? selectedId
      : (editable[0]?.id ?? null)

  useEffect(() => {
    if (!selectedSessionId) return
    let cancelled = false
    const id = selectedSessionId
    getReviewSession(id)
      .then((session) => {
        if (!cancelled) setDetailRecord({ sessionId: id, status: 'ready', data: session })
      })
      .catch((reason: unknown) => {
        if (!cancelled) {
          setDetailRecord({ sessionId: id, status: 'error', message: describeError(reason) })
        }
      })
    return () => {
      cancelled = true
    }
  }, [selectedSessionId, detailToken])

  // 历史回读：已结束的会话也要能读到 prompts / responses，所以单独按需读取。
  useEffect(() => {
    if (!historySelectedId) return
    let cancelled = false
    const id = historySelectedId
    getReviewSession(id)
      .then((session) => {
        if (!cancelled) setHistoryRecord({ sessionId: id, status: 'ready', data: session })
      })
      .catch((reason: unknown) => {
        if (!cancelled) {
          setHistoryRecord({ sessionId: id, status: 'error', message: describeError(reason) })
        }
      })
    return () => {
      cancelled = true
    }
  }, [historySelectedId, historyToken])

  const detail: Loaded<ReviewSession> =
    detailRecord && detailRecord.sessionId === selectedSessionId
      ? detailRecord.status === 'ready'
        ? { status: 'ready', data: detailRecord.data }
        : { status: 'error', message: detailRecord.message }
      : { status: 'loading' }

  function retry() {
    setSessions({ status: 'loading' })
    setSchedules({ status: 'loading' })
    setReadiness({ status: 'loading' })
    setReloadToken((token) => token + 1)
  }

  function retryDetail() {
    setDetailRecord(null)
    setDetailToken((token) => token + 1)
  }

  /** 会话写入成功后，列表与详情都用响应体覆盖，不从本地猜下一个状态。 */
  function applySession(next: ReviewSession) {
    setSessions((previous) =>
      previous.status === 'ready'
        ? {
            status: 'ready',
            data: previous.data.map((session) =>
              session.id === next.id ? { ...next, records: next.records ?? session.records } : session,
            ),
          }
        : previous,
    )
    setDetailRecord({ sessionId: next.id, status: 'ready', data: next })
  }

  async function startSession(session: ReviewSession) {
    if (transitionInFlight.current) return
    transitionInFlight.current = true
    setTransition({ status: 'saving' })
    setCloseNotice(null)
    try {
      const next = await activateReviewSession(session.id, session.revision)
      applySession(next)
      setTransition({ status: 'idle' })
    } catch (reason) {
      setTransition({ status: 'error', message: reviewWriteFailure(reason) })
    } finally {
      transitionInFlight.current = false
    }
  }

  async function finishSession(session: ReviewSession, state: 'completed' | 'abandoned') {
    if (transitionInFlight.current) return
    transitionInFlight.current = true
    setTransition({ status: 'saving' })
    try {
      const next = await closeReviewSession(session.id, session.revision, state)
      // 队列剩余在写入前用当前列表算：结束的这条还在里面，减掉它才是写入后的队列。
      const remaining =
        sessions.status === 'ready'
          ? sessions.data.filter(
              (item) =>
                item.id !== session.id &&
                (item.state === 'prepared' || item.state === 'active'),
            ).length
          : null
      applySession(next)
      setTransition({ status: 'idle' })
      const moved = '这次会话已移到下方「已结束的复习」。'
      const remainingText =
        remaining === null
          ? ''
          : remaining > 0
            ? `队列里还有 ${remaining} 个待处理。`
            : '队列里已经没有待处理的会话。'
      setCloseNotice(
        state === 'completed'
          ? `${REVIEW_COMPLETION_NOTICE}${moved}${remainingText}`
          : `这次复习已放弃；放弃只表示活动结束，不代表已经掌握。${moved}${remainingText}`,
      )
    } catch (reason) {
      setTransition({ status: 'error', message: reviewWriteFailure(reason) })
    } finally {
      transitionInFlight.current = false
    }
  }

  // 排期只有一个真相源：本次读取 + 工作区里已确认写入的事实（见 lib/review/schedule-events.ts）。
  // 队列行、Review Evidence、已记录的下次复习都从这里取，不各自留一份。
  const readSchedules = useMemo(
    () => (schedules.status === 'ready' ? schedules.data : []),
    [schedules],
  )
  const scheduleList = useResolvedSchedules(readSchedules)
  // 窗口满员 ⇒ 窗口里没读到的东西不能断言「没有」（会话截断留下更早的没读；
  // 排期截断留下更晚 / 无日期的没读，因为后端按 due_at 升序返回）。
  const sessionsTruncated = sessions.status === 'ready' && windowTruncated(sessions.data, READ_LIMIT)
  const schedulesTruncated =
    schedules.status === 'ready' && windowTruncated(readSchedules, SCHEDULE_LIMIT)
  const due = schedules.status === 'ready' ? dueFacts(scheduleList, clock.todayLocalDate) : null
  const dueRows = schedules.status === 'ready' ? dueScheduleRows(scheduleList, clock.todayLocalDate) : []
  const sessionById = useMemo(() => {
    const map = new Map<string, ReviewSession>()
    if (sessions.status === 'ready') {
      for (const session of sessions.data) map.set(session.id, session)
    }
    return map
  }, [sessions])

  function scheduleFor(sessionId: string): ReviewSchedule | null {
    // 同一会话可能有多行排期（后端 append-only，每次写入插一行）：选哪一条由
    // `latestScheduleFor` 一份规则决定（未过期的最近一条；都过期则最近到期那条）。
    return latestScheduleFor(scheduleList, sessionId, clock.todayLocalDate)
  }

  function scheduleLabel(schedule: ReviewSchedule): string {
    const due = dueDateLabel(schedule.dueAt, clock.todayLocalDate)
    return due ? `${due.date}（${due.relative}）` : '后端没有给出具体日期'
  }

  const nothingEditable = sessions.status === 'ready' && editable.length === 0
  /**
   * 空态的真实状态（标题只能由它决定，不许一个标题盖所有情况）：
   * - `schedules-loading`：排期还没读到，不知道有没有到期；
   * - `schedules-error`：排期读取失败，不得写「没有」；
   * - `due`：有到期排期，不得写「今天没有到期复习」；
   * - `window`：读到了且没到期，但会话或排期窗口满员——只能说窗口口径；
   * - `clear`：两个窗口都没满且没到期，这时「今天没有到期复习」才是真话。
   */
  const emptyState: 'schedules-loading' | 'schedules-error' | 'due' | 'window' | 'clear' =
    schedules.status === 'loading'
      ? 'schedules-loading'
      : schedules.status === 'error'
        ? 'schedules-error'
        : (due?.due ?? 0) > 0
          ? 'due'
          : sessionsTruncated || schedulesTruncated
            ? 'window'
            : 'clear'
  const emptyTitle =
    emptyState === 'schedules-loading'
      ? '正在核对是否有到期复习'
      : emptyState === 'schedules-error'
        ? '到期排期读取失败'
        : emptyState === 'due'
          ? `有 ${due?.due ?? 0} 条排期已到复习日期`
          : emptyState === 'window'
            ? '本次读取的窗口里没有到期复习'
            : '今天没有到期复习'
  const finishedSessions =
    sessions.status === 'ready'
      ? sessions.data.filter(
          (session) => session.state === 'completed' || session.state === 'abandoned',
        )
      : []
  const historyDetail =
    historyRecord && historyRecord.sessionId === historySelectedId ? historyRecord : null

  const activeCount = editable.filter((session) => session.state === 'active').length
  const preparedCount = editable.filter((session) => session.state === 'prepared').length
  const finishedCount = finishedSessions.length

  return (
    <div className="space-y-6" data-testid="review-page">
      <PageHeader
        title="复习"
        description="查看待复习会话与手动安排的到期日期；记录每次真实作答与提示情况。"
        actions={
          <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-1 text-xs font-medium tabular-nums text-[var(--secondary)]">
            <Calendar aria-hidden="true" className="h-3.5 w-3.5 text-[var(--primary)]" />
            <span>{clock.todayLocalDate}</span>
          </span>
        }
      />

      <section aria-label="复习队列统计" data-testid="review-summary">
        {sessions.status === 'loading' ? (
          <p className="text-xs text-[var(--secondary)]">正在读取复习会话…</p>
        ) : sessions.status === 'error' ? (
          <p className="text-xs font-medium text-[var(--error-text)]">复习会话读取失败，会话数量未知。</p>
        ) : (
          <div className="grid gap-3 sm:grid-cols-3">
            <div className={`${SURFACE_BLOCK} flex items-center justify-between px-4 py-3.5`}>
              <div className="space-y-0.5">
                <p className="text-xs font-medium text-[var(--secondary)]">进行中</p>
                <p className="text-xl font-semibold tabular-nums text-[var(--ink)]">{`进行中 ${activeCount} 个`}</p>
              </div>
              <span className="flex h-9 w-9 items-center justify-center rounded-control border border-[var(--brand-border)] bg-[var(--accent)] text-[var(--primary)]">
                <PlayCircle aria-hidden="true" className="h-4 w-4" />
              </span>
            </div>
            <div className={`${SURFACE_BLOCK} flex items-center justify-between px-4 py-3.5`}>
              <div className="space-y-0.5">
                <p className="text-xs font-medium text-[var(--secondary)]">待开始</p>
                <p className="text-xl font-semibold tabular-nums text-[var(--ink)]">{`待开始 ${preparedCount} 个`}</p>
              </div>
              <span className="flex h-9 w-9 items-center justify-center rounded-control border border-[var(--border)] bg-[var(--panel-bg)] text-[var(--secondary)]">
                <Clock aria-hidden="true" className="h-4 w-4" />
              </span>
            </div>
            <div className={`${SURFACE_BLOCK} flex items-center justify-between px-4 py-3.5`}>
              <div className="space-y-0.5">
                <p className="text-xs font-medium text-[var(--secondary)]">{`已结束 · 本次读取上限 ${READ_LIMIT} 条`}</p>
                <p className="text-xl font-semibold tabular-nums text-[var(--ink)]">{`已结束 ${finishedCount} 个`}</p>
              </div>
              <span className="flex h-9 w-9 items-center justify-center rounded-control border border-[var(--border)] bg-[var(--panel-bg)] text-[var(--outline)]">
                <BookOpenCheck aria-hidden="true" className="h-4 w-4" />
              </span>
            </div>
          </div>
        )}
      </section>

      {readiness.status === 'unconfigured' ? (
        <section
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-[var(--warning-border)] bg-[var(--warning-bg)]/45 px-4 py-3 text-sm"
          data-testid="review-unconfigured"
        >
          <div className="flex min-w-0 flex-1 items-start gap-3">
            <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-control border border-[var(--warning-border)] bg-[var(--panel-bg)] text-[var(--warning-text)]">
              <SlidersHorizontal aria-hidden="true" className="h-4 w-4" />
            </span>
            <div className="min-w-0 space-y-0.5">
              <p className="font-semibold text-[var(--ink)]">尚未配置模型：模型相关动作已禁用</p>
              <p className="text-xs leading-relaxed text-[var(--secondary)]">
                「换一种考法」与模型判定需要模型生成内容，本页没有可用接口，因此保持禁用。作答、分级提示与记录都是本地事实，不依赖模型，可以照常使用。
              </p>
            </div>
          </div>
          <Button asChild variant="secondary" className="shrink-0">
            <Link to="/settings">去设置配置模型</Link>
          </Button>
        </section>
      ) : null}

      {readiness.status === 'error' ? (
        <p
          role="alert"
          className="text-sm font-medium text-[var(--error-text)]"
          data-testid="review-config-error"
        >
          无法读取模型配置：{readiness.message}
          {' '}本地作答与提示仍可使用，但无法判断模型动作是否可用。
        </p>
      ) : null}

      {sessions.status === 'error' ? (
        <section
          role="alert"
          className={`${SURFACE_BLOCK} space-y-2 px-5 py-5 text-sm text-[var(--secondary)]`}
          data-testid="review-sessions-error"
        >
          <p className="font-medium text-[var(--error-text)]">读取复习会话失败：{sessions.message}</p>
          <p>这不代表没有复习记录；先重试，失败时不要把它当成空队列。</p>
          <Button variant="secondary" onClick={retry}>重试</Button>
        </section>
      ) : null}

      {schedules.status === 'error' ? (
        <section
          role="alert"
          className={`${SURFACE_BLOCK} space-y-2 px-5 py-5 text-sm text-[var(--secondary)]`}
          data-testid="review-schedules-error"
        >
          <p className="font-medium text-[var(--error-text)]">读取复习排期失败：{schedules.message}</p>
          <p>作答与提示不受影响；这里不会显示任何「下次复习日期」。</p>
          <Button variant="secondary" onClick={retry}>重试</Button>
        </section>
      ) : null}

      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1.55fr)_320px]">
        <div className="min-w-0 space-y-5">
      {nothingEditable ? (
        <section
          className={`${SURFACE_SECTION} space-y-5 px-7 py-7 text-sm text-[var(--secondary)]`}
          data-testid="review-empty"
          data-empty-state={emptyState}
        >
          <div className="flex items-start gap-4">
            <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-panel border border-[var(--brand-border)] bg-[var(--accent)] text-[var(--primary)]">
              <BookOpenCheck aria-hidden="true" className="h-6 w-6" />
            </span>
            <div className="min-w-0 space-y-1.5">
              {/* 标题按真实状态分支：读不到 / 只读到一窗 / 有到期 都不写成「没有」。 */}
              <h2 className="text-lg font-semibold tracking-tight text-[var(--ink)]" data-testid="review-empty-title">
                {emptyTitle}
              </h2>
              <p className="max-w-2xl leading-relaxed">
                {sessionsTruncated
                  ? `本次读到的最近 ${READ_LIMIT} 个复习会话里没有待处理的会话；更早的会话未读取。`
                  : '当前没有待处理的复习会话。'}
                一次复习在学习单元的页面创建：打开资料的学习单元，点「为这个单元开始复习」，就会建立会话并写入第一道回忆题。
                本页不会显示示例题，也不会替你把已结束的会话重新打开。
              </p>
            </div>
          </div>

          {emptyState === 'schedules-error' ? (
            <p className="rounded-card border border-[var(--error-border)] bg-[var(--error-bg)]/45 px-4 py-3 font-medium text-[var(--error-text)]" data-testid="review-empty-unreadable">
              读取失败：{schedules.status === 'error' ? schedules.message : '未知原因'}
              {' '}读不到排期就不能判断今天有没有到期复习，这里不写「没有」。
            </p>
          ) : null}

          {emptyState === 'schedules-loading' ? (
            <div role="status" className="space-y-2">
              <span className="sr-only">正在读取复习排期，还不知道今天有没有到期复习。</span>
              <Skeleton className="h-4 w-56 max-w-full" />
              <Skeleton className="h-3.5 w-40" />
            </div>
          ) : null}

          {emptyState === 'due' ? (
            <div className="space-y-3 rounded-card border border-[var(--border)] bg-[var(--surface)] p-4" data-testid="review-empty-due">
              <p className="font-medium text-[var(--ink)]">
                {`本次读到的 ${due?.scheduled ?? 0} 条 scheduled 排期里有 ${due?.due ?? 0} 条日期已到（≤ ${clock.todayLocalDate}）${
                  schedulesTruncated
                    ? `；本次只读到最早到期的 ${SCHEDULE_LIMIT} 条，更晚的排期未读取，到期条数是下界`
                    : ''
                }。`}
              </p>
              <ul className="space-y-2 text-xs">
                {dueRows.slice(0, 5).map((schedule) => {
                  const sessionId = schedule.sessionId
                  const related = sessionId ? sessionById.get(sessionId) : undefined
                  const title = related
                    ? scopeLabel(related)
                    : sessionId
                      ? `会话 ${sessionId}`
                      : '（不属于任何会话）'
                  return (
                    <li key={schedule.id} className="flex flex-wrap items-center justify-between gap-2 rounded-control border border-[var(--border-soft)] bg-[var(--panel-bg)] px-3 py-2">
                      <span className="min-w-0 truncate font-medium text-[var(--ink)]">{title}</span>
                      <span className="flex items-center gap-2 tabular-nums">
                        {scheduleLabel(schedule)}
                        {sessionId ? (
                          <button
                            type="button"
                            title="在中央工作区打开这条排期所属的复习会话（已结束的会话只读回看）"
                            onClick={() => {
                              openContent({ kind: 'review', id: sessionId })
                              navigate(WORKSPACE_PATH)
                            }}
                            className="rounded-control border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-xs text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)] hover:text-[var(--ink)]"
                          >
                            在工作区打开这次复习
                          </button>
                        ) : null}
                      </span>
                    </li>
                  )
                })}
              </ul>
              {dueRows.length > 5 ? (
                <p className="text-xs">这里只列出前 5 条，已到期共 {dueRows.length} 条。</p>
              ) : null}
              <p className="text-xs leading-relaxed">
                到期只说明你自己安排的日期到了：本次读到的会话里没有可作答的（待开始 / 进行中）会话
                {sessionsTruncated ? '，而且会话窗口已满，更早的会话未读取' : ''}；
                排期不会因为没有作答而自动消失。
              </p>
            </div>
          ) : null}

          {emptyState === 'window' ? (
            <p className="rounded-card border border-[var(--border-soft)] bg-[var(--surface)] px-3.5 py-2.5 text-xs" data-testid="review-empty-window">
              {`会话窗口：最近 ${READ_LIMIT} 个${sessionsTruncated ? '（已满，更早的未读取）' : '（未满，就是全部）'}；`}
              {`排期窗口：${SCHEDULE_LIMIT} 条${schedulesTruncated ? '（已满，后端按到期日升序返回，本次读到的是最早到期的那些，更晚 / 无日期的未读取）' : '（未满，就是全部）'}。`}
            </p>
          ) : null}

          {/* 有到期排期时，上面那块已经逐条列出了到期项，这里不再重复一遍。 */}
          {emptyState !== 'due' && schedules.status === 'ready' && scheduleList.length > 0 ? (
            <div className="space-y-2 rounded-card border border-[var(--border-soft)] bg-[var(--surface)] p-4" data-testid="review-upcoming">
              <p className="text-xs font-semibold text-[var(--ink)]">已记录的下次复习排期</p>
              <ul className="space-y-1.5 text-xs">
                {scheduleList.slice(0, 5).map((schedule) => {
                  const related = schedule.sessionId
                    ? sessionById.get(schedule.sessionId)
                    : undefined
                  const title = related
                    ? scopeLabel(related)
                    : schedule.sessionId
                      ? `会话 ${schedule.sessionId}`
                      : '（不属于任何会话）'
                  return (
                    <li key={schedule.id} className="flex flex-wrap justify-between gap-2 rounded-control border border-[var(--border-soft)] bg-[var(--panel-bg)] px-3 py-1.5">
                      <span className="min-w-0 truncate font-medium text-[var(--ink)]">{title}</span>
                      <span className="tabular-nums">{scheduleLabel(schedule)}</span>
                    </li>
                  )
                })}
              </ul>
            </div>
          ) : null}

          <div className="flex flex-wrap items-center gap-2.5 border-t border-[var(--border-soft)] pt-4">
            <Button variant="primary" asChild><Link to={WORKSPACE_PATH}>去学习单元创建复习</Link></Button>
            <Button asChild variant="secondary"><Link to="/notes">打开笔记</Link></Button>
            <Button asChild variant="ghost"><Link to="/weakness">查看弱点</Link></Button>
          </div>
        </section>
      ) : null}

      {editable.length > 0 ? (
        <section
          className={`${SURFACE_SECTION} space-y-2 px-5 py-4`}
          aria-label="待处理的复习会话"
          aria-describedby="review-queue-guidance"
        >
          <h2 className={CARD_TITLE}>复习会话（{editable.length}）</h2>
          {/* 队列与操作入口分开两处：这条指引说明「选中之后去哪儿按」，不复制操作本身。 */}
          <p
            id="review-queue-guidance"
            data-testid="review-queue-guidance"
            className="text-xs text-[var(--secondary)]"
          >
            待处理队列只含未开始（待开始）与进行中的会话。选中一次会话后，在下方
            「当前会话操作」里开始或结束它；作答区在同一屏更下方。这里只显示真实会话，
            没有示例题，也没有成绩。
          </p>
          <ul className="flex flex-wrap gap-2" data-testid="review-session-list">
            {editable.map((session) => {
              const schedule = scheduleFor(session.id)
              return (
                <li key={session.id} className="flex flex-wrap items-start gap-2">
                  <button
                    type="button"
                    aria-pressed={session.id === selectedSessionId}
                    onClick={() => setSelectedId(session.id)}
                    className={`rounded-control border px-3 py-2 text-left text-xs transition-colors ${
                      session.id === selectedSessionId
                        ? 'border-[var(--primary)] bg-[var(--state-hover)] text-[var(--ink)]'
                        : 'border-[var(--border)] text-[var(--secondary)] hover:bg-[var(--state-hover)]'
                    }`}
                  >
                    <span className="block font-medium text-[var(--ink)]">{scopeLabel(session)}</span>
                    <span className="mt-0.5 block">
                      {REVIEW_SESSION_STATE_LABELS[session.state]}
                      {schedule
                        ? ` · 下次 ${scheduleLabel(schedule)}`
                        : schedulesTruncated
                          ? ` · 本次读到的 ${SCHEDULE_LIMIT} 条排期里没有它（窗口满员，更晚的排期未读取）`
                          : ' · 尚未安排下次复习'}
                    </span>
                  </button>
                  {/* 接线：会话 ID 就在这条已加载的记录里，直接开成 `review` 标签。 */}
                  <button
                    type="button"
                    title="在中央工作区只读预览这次复习（作答请在复习页进行）"
                    onClick={() => {
                      openContent({ kind: 'review', id: session.id })
                      navigate(WORKSPACE_PATH)
                    }}
                    className="rounded-control border border-[var(--border)] px-2 py-1 text-xs text-[var(--secondary)] hover:bg-[var(--state-hover)]"
                  >
                    在工作区打开
                  </button>
                </li>
              )
            })}
          </ul>
        </section>
      ) : null}

      {closeNotice ? (
        <p
          role="status"
          data-testid="review-close-notice"
          className="rounded-card border border-[var(--border)] bg-[var(--panel-bg)] px-4 py-3 text-sm text-[var(--ink)]"
        >
          {closeNotice}
        </p>
      ) : null}

      {detail.status === 'ready' ? (
        <section
          className={`${SURFACE_SECTION} flex flex-wrap items-start justify-between gap-3 px-5 py-4`}
          data-testid="review-session-controls"
          aria-labelledby="review-session-controls-heading"
        >
          <div className="min-w-0 space-y-1">
            <h2 id="review-session-controls-heading" className={CARD_TITLE}>
              当前会话操作
            </h2>
            <p className="text-sm font-semibold text-[var(--ink)]">
              {scopeLabel(detail.data)} · {REVIEW_SESSION_STATE_LABELS[detail.data.state]}
            </p>
            <p className="text-xs text-[var(--secondary)]" data-testid="review-session-state">
              {detail.data.state === 'prepared'
                ? '这次复习还没开始：先点「开始这回复习」，之后才能作答。'
                : detail.data.state === 'active'
                  ? '进行中：作答只在活动进行时接受；结束只表示活动结束，不代表已经掌握。'
                  : `会话已${detail.data.state === 'completed' ? '完成' : '放弃'}：只能在「已结束的复习」里只读回看。`}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {detail.data.state === 'prepared' ? (
              <Button
                variant="primary"
                onClick={() => void startSession(detail.data)}
                disabled={transition.status === 'saving'}
              >
                {transition.status === 'saving' ? '开始中…' : '开始这回复习'}
              </Button>
            ) : null}
            {detail.data.state === 'active' ? (
              <>
                <Button
                  variant="primary"
                  onClick={() => void finishSession(detail.data, 'completed')}
                  disabled={transition.status === 'saving'}
                >
                  {transition.status === 'saving' ? '结束中…' : '结束这次复习'}
                </Button>
                <Button
                  variant="ghost"
                  onClick={() => void finishSession(detail.data, 'abandoned')}
                  disabled={transition.status === 'saving'}
                >
                  放弃这次复习
                </Button>
              </>
            ) : null}
          </div>
          {transition.status === 'error' ? (
            <p
              role="alert"
              data-testid="review-transition-error"
              className="w-full text-sm font-medium text-[var(--error-text)]"
            >
              {transition.message}
            </p>
          ) : null}
        </section>
      ) : null}

      {selectedSessionId === null ? null : detail.status === 'loading' ? (
        <p role="status" className="text-sm text-[var(--secondary)]" data-testid="review-detail-loading">
          正在读取所选会话的题目与记录…
        </p>
      ) : detail.status === 'error' ? (
        <section
          role="alert"
          className={`${SURFACE_BLOCK} space-y-2 px-5 py-5 text-sm text-[var(--secondary)]`}
          data-testid="review-detail-error"
        >
          <p className="font-medium text-[var(--error-text)]">读取所选会话失败：{detail.message}</p>
          <p>没有读到题目时不会显示任何题目，也不会把失败画成空会话。</p>
          <Button variant="secondary" onClick={retryDetail}>重试</Button>
        </section>
      ) : (
        <ReviewWorkspace
          key={detail.data.id}
          session={detail.data}
          schedules={scheduleList}
        />
      )}

      {finishedSessions.length > 0 ? (
        <section
          className={`${SURFACE_BLOCK} space-y-3 px-5 py-4 text-sm text-[var(--secondary)]`}
          data-testid="review-history"
        >
          <h2 className={CARD_TITLE}>
            已结束的复习（{finishedSessions.length}）
          </h2>
          <p>
            已结束的会话按当时的记录只读回看：题目、作答与自评原样展示，不重新打开，
            也不构成掌握结论。
          </p>
          <ul className="flex flex-wrap gap-2">
            {finishedSessions.map((session) => (
              <li key={session.id}>
                <button
                  type="button"
                  aria-pressed={session.id === historySelectedId}
                  onClick={() => setHistorySelectedId(session.id)}
                  className={`rounded-control border px-3 py-2 text-left text-xs transition-colors ${
                    session.id === historySelectedId
                      ? 'border-[var(--primary)] bg-[var(--state-hover)] text-[var(--ink)]'
                      : 'border-[var(--border)] text-[var(--secondary)] hover:bg-[var(--state-hover)]'
                  }`}
                >
                  <span className="block font-medium text-[var(--ink)]">{scopeLabel(session)}</span>
                  <span className="mt-0.5 block">
                    {REVIEW_SESSION_STATE_LABELS[session.state]}
                    {session.startedAt ? ` · 开始 ${session.startedAt}` : ' · 未开始'}
                    {session.endedAt ? ` · 结束 ${session.endedAt}` : ''}
                  </span>
                </button>
              </li>
            ))}
          </ul>

          {historySelectedId === null ? null : historyDetail === null ? (
            <p role="status" className="text-xs">正在读取这次复习的记录…</p>
          ) : historyDetail.status === 'error' ? (
            <div role="alert" data-testid="review-history-error" className="space-y-2">
              <p className="font-medium text-[var(--error-text)]">
                读取已结束会话失败：{historyDetail.message}
              </p>
              <Button
                variant="secondary"
                onClick={() => {
                  setHistoryRecord(null)
                  setHistoryToken((token) => token + 1)
                }}
              >
                重试
              </Button>
            </div>
          ) : (
            <div
              className="space-y-3 border-t border-[var(--border)] pt-3"
              data-testid="review-history-detail"
            >
              <p className="text-xs">
                题目 {(historyDetail.data.records?.prompts ?? []).length} 道 · 作答{' '}
                {(historyDetail.data.records?.responses ?? []).length} 条 · 提示{' '}
                {(historyDetail.data.records?.hints ?? []).length} 次
              </p>
              <ol className="space-y-3">
                {(historyDetail.data.records?.prompts ?? []).map((prompt) => {
                  const answers = (historyDetail.data.records?.responses ?? []).filter(
                    (response) => response.promptId === prompt.id,
                  )
                  return (
                    <li key={prompt.id} className="space-y-1">
                      <p className="font-medium text-[var(--ink)]">
                        第 {prompt.sequence} 题（{prompt.interaction}）
                      </p>
                      <p className="whitespace-pre-wrap text-[var(--ink)]">{prompt.body}</p>
                      {answers.length === 0 ? (
                        <p className="text-xs">这道题没有作答记录。</p>
                      ) : (
                        answers.map((answer) => (
                          <p key={answer.id} className="text-[var(--ink)]">
                            作答：{answer.body}
                            {answer.selfAssessment
                              ? `（${reviewSelfAssessmentLabel(
                                  answer.selfAssessment,
                                  answer.selfAssessmentSource ?? answer.sourceType,
                                )}）`
                              : ''}
                          </p>
                        ))
                      )}
                    </li>
                  )
                })}
              </ol>
              {(historyDetail.data.records?.prompts ?? []).length === 0 ? (
                <p>这次会话没有题目记录。</p>
              ) : null}
            </div>
          )}
        </section>
      ) : null}

        </div>
        <aside className="space-y-4">
          <section className={`${SURFACE_BLOCK} space-y-3.5 p-5 text-sm text-[var(--secondary)]`}>
            <h2 className={CARD_TITLE}>如何开始一次复习</h2>
            <ol className="space-y-3 text-xs leading-relaxed">
              <li className="flex items-start gap-2.5">
                <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-[var(--brand-border)] bg-[var(--accent)] font-semibold tabular-nums text-[var(--primary)]">
                  1
                </span>
                <span>进入资料或学习工作台，打开任意需要巩固的学习单元。</span>
              </li>
              <li className="flex items-start gap-2.5">
                <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-[var(--brand-border)] bg-[var(--accent)] font-semibold tabular-nums text-[var(--primary)]">
                  2
                </span>
                <span>点击「为这个单元开始复习」，系统会建立会话并生成第一道回忆题。</span>
              </li>
              <li className="flex items-start gap-2.5">
                <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-[var(--brand-border)] bg-[var(--accent)] font-semibold tabular-nums text-[var(--primary)]">
                  3
                </span>
                <span>独立作答并记录提示等级，完成后手动选定下次复习日期。</span>
              </li>
            </ol>
          </section>

          <section className={`${SURFACE_BLOCK} space-y-2.5 p-5 text-sm text-[var(--secondary)]`}>
            <div className="flex items-center gap-2">
              <Layers aria-hidden="true" className="h-4 w-4 text-[var(--outline)]" />
              <h2 className={CARD_TITLE}>弱点（历史兼容）</h2>
            </div>
            <p className="text-xs leading-relaxed">
              旧复习队列已停用：弱点页只列出未掌握点并打开对应学习单元，不再生成或推进复习任务。这里仍然保留入口，历史任务可在弱点详情里只读回看。
            </p>
            <div>
              <Button asChild variant="secondary"><Link to="/weakness">查看弱点</Link></Button>
            </div>
          </section>
        </aside>
      </div>
    </div>
  )
}
