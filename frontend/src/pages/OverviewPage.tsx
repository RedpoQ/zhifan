import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { Activity, BookOpen, Calendar, FolderUp, RotateCw, Target } from 'lucide-react'
import { Link } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { Skeleton } from '@/components/ui/skeleton'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
import { CARD_TITLE } from '@/components/ui/typography'
import { getDocuments } from '@/lib/api'
import type { DocumentListItem, DocumentListResponse } from '@/lib/api-types'
import {
  getGoal,
  listGoals,
  LIFECYCLE_LABELS,
  type GoalList,
  type GoalSummary,
} from '@/lib/clients/goals'
import {
  listReviewSchedules,
  listReviewSessions,
  type ReviewSchedule,
  type ReviewSession,
} from '@/lib/clients/review'
import { clearCurrentDocument } from '@/lib/document-session'
import { describeLocalDeadline, readClock } from '@/lib/local-date'
import {
  derivePrimaryAction,
  dueFacts,
  goalNextStep,
  pickPlanGoalId,
  PLAN_READ_PATH,
  scheduleWindowTruncated,
  sessionCounts,
  SCHEDULE_READ_LIMIT,
  SESSION_READ_LIMIT,
  sessionWindowTruncated,
  type DueRead,
  type PlanDetailState,
  type PrimaryAction,
  type ReadState,
} from '@/lib/overview/overview-facts'
import { REVIEW_SESSION_STATE_LABELS } from '@/lib/review/review-labels'
import { scopeLabel } from '@/lib/review/review-facts'
import { THREADS_PATH, UPLOAD_PATH, WORKSPACE_PATH } from '@/lib/routes'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'

/**
 * 概览（F0）= 首屏的**单主行动槽** + **三块事实** + 页脚的最近活动。
 *
 * 依据：`docs/ux/DECISION_UX_DIRECTION.md` §2/§4.4、`docs/ux/DESIGN_B_TASK_FIRST.md` §3。
 *
 * 结构约束（改这一页之前先读这三条）：
 *
 * 1. **一个主行动槽**：槽内容由真实数据决定，优先级在
 *    `lib/overview/overview-facts.ts#derivePrimaryAction` 里只有一份实现
 *    （有 prepared/active 复习或到期排期 → 去复习；否则指针有效 → 继续上次；
 *    否则 → 导入资料）。整页只有一个 `variant="primary"` 控件，其余动作都是
 *    secondary / ghost。
 * 2. **每块事实都带数据来源行**：界面上的每个数字都要能顺着来源行回查
 *    （哪个接口、哪次读取、读取上限多少）。跨来源合成（相加/相除/折算/预测）
 *    一个都不做：`completed ≠ mastery`，活动计数不是掌握程度。
 * 3. **读不到就写读不到**：每块独立加载、独立失败、独立重试；失败时显示
 *    「读取失败」而不是 0——0 是一个断言，读不到不是。
 * 4. **窗口不是全量**：会话读 10 条、排期读 50 条。条数达到上限时只能说「本次
 *    读到的 N 条里没有」，不能说「服务端没有」；依据句由
 *    `overview-facts.ts` 带回的窗口事实拼接，本页不自己再猜一遍。
 *
 * 卡片重量仍复用 `SURFACE_SECTION` / `SURFACE_BLOCK` 两级：只有真的有内容
 * （有待处理复习、有有效指针、有目标）时才用主层级；空态与冷启动一律次层级，
 * 否则「什么都没有」会被画成一块内容。
 *
 * 指针校验时机 = 拿到服务端资料列表的那一刻（不额外发请求、不轮询）：指针指向的
 * 资料已不在列表里就清掉，界面回到「没有上次资料」，不渲染裸 id。
 */

function describeError(reason: unknown): string {
  return reason instanceof Error && reason.message ? reason.message : '读取失败，请稍后重试'
}

function documentTitle(document: DocumentListItem): string {
  return document.title || document.fileName
}

/**
 * 一块事实。
 *
 * `tone` 只有两级（与 `components/ui/surface.ts` 的规则一致）；`source` 是这一块
 * 数字的数据来源，永远显示在块尾，失败时也不隐藏——读者要能判断这块是「0」还是
 * 「没读到」。
 */
function Block({
  title,
  icon,
  testId,
  factKey,
  tone = 'supporting',
  action,
  source,
  children,
}: {
  title: string
  icon?: ReactNode
  testId: string
  /** 三块事实才有：用于「这一屏只有三块事实」这类结构断言。 */
  factKey?: string
  tone?: 'primary' | 'supporting'
  action?: ReactNode
  source: ReactNode
  children: ReactNode
}) {
  return (
    <section
      className={`${tone === 'primary' ? SURFACE_SECTION : SURFACE_BLOCK} px-5 py-5 transition-colors`}
      data-testid={testId}
      data-fact-block={factKey}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          {icon ? (
            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-control border border-[var(--border)] bg-[var(--surface)] text-[var(--primary)]">
              {icon}
            </span>
          ) : null}
          <h2 className={CARD_TITLE}>{title}</h2>
        </div>
        {action}
      </div>
      <div className="mt-3 space-y-3 text-sm tabular-nums text-[var(--secondary)]">{children}</div>
      <details className="mt-4 border-t border-[var(--border-soft)] pt-2.5 text-xs text-[var(--secondary)]">
        <summary className="cursor-pointer select-none text-[var(--outline)] transition-colors hover:text-[var(--ink)]">
          数据来源与读取口径
        </summary>
        <p
          className="mt-1.5 leading-5"
          data-testid={`${testId}-source`}
          data-fact-source
        >
          数据来源：{source}
        </p>
      </details>
    </section>
  )
}

/**
 * 计划项状态与「本次读哪个目标」对齐：读回来的不是当前目标，就等于还没读到。
 * 这样 effect 里只发请求、不先写一个 `loading`（避免同步 setState 造成的级联渲染）。
 */
function planStateFor(goalId: string | null, detail: PlanDetailState): PlanDetailState {
  if (!goalId) return { status: 'none' }
  if (detail.status !== 'none' && detail.goalId === goalId) return detail
  return { status: 'loading', goalId }
}

function LoadError({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div role="alert" className="space-y-2">
      <p className="font-medium text-[var(--error-text)]">读取失败：{message}</p>
      <p>这不代表没有数据；接口恢复后重试即可。</p>
      <Button variant="secondary" onClick={onRetry}>重试</Button>
    </div>
  )
}

/** 会话窗口的措辞：满员时只能说「本次读到的 N 条」，不满员才是服务端全量。 */
function sessionsWindowPrefix(truncated: boolean): string {
  return truncated
    ? `本次读到的最近 ${SESSION_READ_LIMIT} 条复习会话里，`
    : 'GET /api/review-sessions 里，'
}

/**
 * 「去复习」的依据句。
 *
 * 两句各自陈述自己覆盖的窗口：会话计数要标明是否只看了一窗，到期读数要标明读不
 * 读得到、是否满员。没有哪个分支能说「没有」，只能说「没读到」。
 */
function reviewBasis(
  action: Extract<PrimaryAction, { kind: 'review' }>,
  todayLocalDate: string,
): string {
  const parts: string[] = []
  if (action.session) {
    const counts = action.counts
    parts.push(
      counts
        ? `${sessionsWindowPrefix(action.sessionsTruncated)}prepared / active 共 ${
            counts.active + counts.prepared
          } 个（进行中 ${counts.active} 个、待开始 ${counts.prepared} 个）。`
        : 'GET /api/review-sessions 里有 prepared / active 会话。',
    )
  }
  const due = action.due
  parts.push(
    due
      ? `到期 ${due.due} 条（本次读到 ${due.scheduled} 条 scheduled 排期里有 ${due.due} 条日期 ≤ ${todayLocalDate}${
          due.truncated
            ? `；本次只读到最早到期的 ${SCHEDULE_READ_LIMIT} 条，更晚的排期未读取`
            : ''
        }）。`
      : '排期还没读到或读取失败，无法判断是否有到期排期。',
  )
  return `依据：${parts.join('')}`
}

/** 排期一侧的「没有」必须带窗口：读不到 / 读不全都不能说成没有。 */
function importDueBasis(due: DueRead): string {
  if (due.status === 'error') return '排期读取失败，无法判断是否有到期排期'
  if (due.status === 'loading') return '排期还没读到，无法判断是否有到期排期'
  const { facts } = due
  return facts.truncated
    ? `本次读到的 ${facts.scheduled} 条 scheduled 排期里没有到期项（本次只读到最早到期的 ${SCHEDULE_READ_LIMIT} 条，更晚的排期未读取）`
    : `本次读到的 ${facts.scheduled} 条 scheduled 排期里没有到期项`
}

/**
 * 「导入资料」的依据句（S4）：指针为什么没构成「继续上次」有三种真实原因，
 * 加上会话窗口与排期窗口，各说各自的实际情况。
 */
function importBasis(action: Extract<PrimaryAction, { kind: 'import' }>): string {
  const pointer =
    action.pointer === 'not-ready'
      ? '本机记录的当前资料还在解析中（资料列表里 status 不是 ready），不能继续上次'
      : action.pointer === 'missing'
        ? '本机记录的当前资料已不在资料列表里'
        : '本机没有记录当前资料'
  const sessions = action.sessionsTruncated
    ? `复习会话只读到最近 ${
        SESSION_READ_LIMIT
      } 条（本次读到的里面没有 prepared / active），更早的记录未读取`
    : `本次读到的 ${action.sessionsRead} 条复习会话里没有 prepared / active 会话`
  const documents = action.documentsKnownEmpty ? 'GET /api/documents 返回 0 份资料' : null
  return `依据：${[pointer, sessions, documents, importDueBasis(action.due)]
    .filter((part): part is string => Boolean(part))
    .join('；')}。`
}

/** 单主行动槽。整页唯一的 primary 控件就在这里。 */
function ActionSlot({
  action,
  onRetry,
  todayLocalDate,
}: {
  action: PrimaryAction
  onRetry: () => void
  todayLocalDate: string
}) {
  // 冷启动与「读不到」不用主层级：这时屏幕上一个数据都没有，重卡片只是装饰，
  // 唯一性靠按钮层级表达就够了。
  const dataBacked = action.kind === 'review' || action.kind === 'resume'

  const SlotIcon =
    action.kind === 'review' ? RotateCw : action.kind === 'resume' ? BookOpen : FolderUp

  return (
    <section
      className={`${dataBacked ? `${SURFACE_SECTION} border-l-4 border-l-[var(--primary)]` : SURFACE_BLOCK} px-6 py-6`}
      data-testid="overview-primary-action"
      data-slot-kind={action.kind}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-3">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-control border border-[var(--brand-border)] bg-[var(--accent)] text-[var(--primary)]">
            <SlotIcon aria-hidden="true" className="h-4 w-4" />
          </span>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className={CARD_TITLE}>现在做这一件</h2>
            {dataBacked ? (
              <span className="rounded-full border border-[var(--brand-border)] bg-[var(--accent)] px-2 py-0.5 text-xs font-medium text-[var(--primary)]">
                今日聚焦
              </span>
            ) : null}
          </div>
        </div>
        <p className="text-xs text-[var(--secondary)]">这一屏只有这一个主按钮</p>
      </div>
      <div className="mt-3.5 space-y-3 text-sm tabular-nums text-[var(--secondary)]">
        {action.kind === 'loading' ? (
          <div role="status" className="space-y-2.5">
            <span className="sr-only">正在核对复习会话与上次资料…</span>
            <Skeleton className="h-5 w-48" />
            <Skeleton className="h-4 w-72 max-w-full" />
            <div className="flex gap-2 pt-1">
              <Skeleton className="h-10 w-24 rounded-control" />
              <Skeleton className="h-10 w-24 rounded-control" />
            </div>
          </div>
        ) : null}

        {action.kind === 'unreadable' ? (
          <div role="alert" className="space-y-2" data-testid="overview-slot-unreadable">
            <p className="font-medium text-[var(--error-text)]">
              读取失败：不给出建议，避免指错下一步。
            </p>
            <p>这不代表没有数据。接口恢复后再决定这一屏该做什么。</p>
            <Button variant="secondary" onClick={onRetry}>重试</Button>
          </div>
        ) : null}

        {action.kind === 'review' ? (
          <>
            {action.session ? (
              <p>
                复习：<span className="font-semibold text-[var(--ink)]">「{scopeLabel(action.session)}」</span>
                {action.session.state === 'active' ? '正在进行' : '已准备，尚未开始'}
              </p>
            ) : (
              <p>
                复习：<span className="font-semibold text-[var(--ink)]">
                  {action.due
                    ? `有 ${action.due.due} 条排期已到复习日期`
                    : '有排期到了复习日期'}
                </span>
                （到期日来自你自己安排的日期，不是算法推荐的）
              </p>
            )}
            <p className="text-xs">{reviewBasis(action, todayLocalDate)}</p>
            <div className="flex flex-wrap gap-2">
              <Button asChild variant="primary"><Link to="/review">去复习</Link></Button>
              <Button asChild variant="ghost"><Link to={UPLOAD_PATH}>打开资料中心</Link></Button>
              <Button asChild variant="ghost"><Link to="/notes">打开笔记</Link></Button>
            </div>
          </>
        ) : null}

        {action.kind === 'resume' ? (
          <>
            <p>
              继续上次：<span className="font-semibold text-[var(--ink)]">{documentTitle(action.document)}</span>
            </p>
            <p className="text-xs">
              依据：本机记录的当前资料仍在服务端资料列表里（GET /api/documents），状态 ready。
            </p>
            {/* 会话窗口满员时把「可能还有更早的待处理会话」说清楚；复习页同样是有限窗口，不承诺「全部」。 */}
            {action.sessionsTruncated ? (
              <p className="text-xs" data-testid="overview-slot-window-note">
                {`复习会话只读到最近 ${SESSION_READ_LIMIT} 条，更早的会话未读取；`}
                <Link className="text-[var(--primary)] underline" to="/review">去复习页</Link>
                （复习页同样按读取上限只显示最近一窗，不是全部）
              </p>
            ) : null}
            <div className="flex flex-wrap gap-2">
              <Button asChild variant="primary">
                <Link to={`/analysis/${encodeURIComponent(action.document.id)}`}>继续上次</Link>
              </Button>
              <Button asChild variant="ghost"><Link to={UPLOAD_PATH}>打开资料中心</Link></Button>
              <Button asChild variant="ghost"><Link to="/notes">打开笔记</Link></Button>
            </div>
          </>
        ) : null}

        {action.kind === 'import' ? (
          <>
            <p className="font-medium text-[var(--ink)]">导入资料</p>
            <p className="text-xs">{importBasis(action)}</p>
            <div className="flex flex-wrap gap-2">
              <Button asChild variant="primary"><Link to={UPLOAD_PATH}>导入资料</Link></Button>
            </div>
          </>
        ) : null}
      </div>
    </section>
  )
}

export function OverviewPage() {
  const currentDocumentId = useCurrentDocumentId()
  // 截止信息只经 `lib/local-date` 计算；一次渲染一个“今天”，不轮询时钟。
  const clock = useMemo(() => readClock(), [])
  const [reloadToken, setReloadToken] = useState(0)
  const [goals, setGoals] = useState<ReadState<GoalList>>({ status: 'loading' })
  const [documents, setDocuments] = useState<ReadState<DocumentListResponse>>({ status: 'loading' })
  const [sessions, setSessions] = useState<ReadState<ReviewSession[]>>({ status: 'loading' })
  const [schedules, setSchedules] = useState<ReadState<ReviewSchedule[]>>({ status: 'loading' })
  const [planDetail, setPlanDetail] = useState<PlanDetailState>({ status: 'none' })

  // 首屏状态就是 loading；重试时由 {@link retry} 显式复位，effect 里只发请求。
  useEffect(() => {
    let cancelled = false

    listGoals()
      .then((result) => {
        if (!cancelled) setGoals({ status: 'ready', data: result })
      })
      .catch((reason: unknown) => {
        if (!cancelled) setGoals({ status: 'error', message: describeError(reason) })
      })

    getDocuments()
      .then((result) => {
        if (!cancelled) setDocuments({ status: 'ready', data: result })
      })
      .catch((reason: unknown) => {
        if (!cancelled) setDocuments({ status: 'error', message: describeError(reason) })
      })

    listReviewSessions({ limit: SESSION_READ_LIMIT })
      .then((result) => {
        if (!cancelled) setSessions({ status: 'ready', data: result })
      })
      .catch((reason: unknown) => {
        if (!cancelled) setSessions({ status: 'error', message: describeError(reason) })
      })

    listReviewSchedules({ limit: SCHEDULE_READ_LIMIT })
      .then((result) => {
        if (!cancelled) setSchedules({ status: 'ready', data: result })
      })
      .catch((reason: unknown) => {
        if (!cancelled) setSchedules({ status: 'error', message: describeError(reason) })
      })

    return () => {
      cancelled = true
    }
  }, [reloadToken])

  // 计划项只为一个目标读（`pickPlanGoalId`）：这一步是「目标下一步」能不能给出
  // 任务级依据的条件，也是这一屏唯一的第二次读取。
  const planGoalId = goals.status === 'ready' ? pickPlanGoalId(goals.data.goals) : null
  useEffect(() => {
    if (!planGoalId) return
    let cancelled = false
    getGoal(planGoalId)
      .then((detail) => {
        if (!cancelled) setPlanDetail({ status: 'ready', goalId: planGoalId, data: detail })
      })
      .catch((reason: unknown) => {
        if (!cancelled) {
          setPlanDetail({ status: 'error', goalId: planGoalId, message: describeError(reason) })
        }
      })
    return () => {
      cancelled = true
    }
  }, [planGoalId, reloadToken])

  const currentDocument =
    currentDocumentId && documents.status === 'ready'
      ? documents.data.documents.find((document) => document.id === currentDocumentId) ?? null
      : null

  // 校验时机 = 拿到服务端资料列表的那一刻（不额外发请求、不轮询）：
  // 指针指向的资料已不在列表里，就清掉指针，界面回到无当前资料的空状态。
  useEffect(() => {
    if (!currentDocumentId || documents.status !== 'ready') return
    if (documents.data.documents.some((document) => document.id === currentDocumentId)) return
    clearCurrentDocument(currentDocumentId)
  }, [currentDocumentId, documents])

  /**
   * 计划项的当前状态由「本次要读哪个目标」与「已读回来的是谁」共同决定，
   * 不在 effect 里写 `loading`（那会多一次级联渲染）：读回来的不是当前目标，
   * 就是还没读到。
   */
  const planState = planStateFor(planGoalId, planDetail)

  function retry() {
    setGoals({ status: 'loading' })
    setDocuments({ status: 'loading' })
    setSessions({ status: 'loading' })
    setSchedules({ status: 'loading' })
    setPlanDetail({ status: 'none' })
    setReloadToken((token) => token + 1)
  }

  const action = derivePrimaryAction({
    sessions,
    schedules,
    todayLocalDate: clock.todayLocalDate,
    documents,
    currentDocumentId,
  })
  const counts = sessions.status === 'ready' ? sessionCounts(sessions.data) : null
  // 会话窗口满员 ⇒ 更早的记录没读到：块 ① 与槽位都只能说「本次读到的 N 条」。
  const sessionsTruncated = sessions.status === 'ready' && sessionWindowTruncated(sessions.data)
  const pendingSessions =
    sessions.status === 'ready'
      ? sessions.data.filter((session) => session.state === 'active' || session.state === 'prepared')
      : []
  const due = schedules.status === 'ready' ? dueFacts(schedules.data, clock.todayLocalDate) : null
  const schedulesTruncated =
    schedules.status === 'ready' && scheduleWindowTruncated(schedules.data)
  const activeGoals =
    goals.status === 'ready' ? goals.data.goals.filter((goal) => goal.lifecycleStatus === 'active') : []
  const readyDocuments =
    documents.status === 'ready'
      ? documents.data.documents.filter((document) => document.status === 'ready').length
      : 0

  return (
    <div className="space-y-6" data-testid="overview-page">
      <PageHeader
        title="今天从哪里继续"
        description="基于本机真实资料、目标与复习记录，给出今天最适合先做的一步。"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button asChild variant="secondary" className="min-h-8 px-3 text-xs">
              <Link to={THREADS_PATH}>正在做的事</Link>
            </Button>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-1 text-xs font-medium tabular-nums text-[var(--secondary)]">
              <Calendar aria-hidden="true" className="h-3.5 w-3.5 text-[var(--primary)]" />
              <span>{clock.todayLocalDate}</span>
            </span>
          </div>
        }
      />

      <ActionSlot action={action} onRetry={retry} todayLocalDate={clock.todayLocalDate} />

      <div className="grid items-start gap-5 lg:grid-cols-2" data-testid="overview-card-grid">
        {/* 块 ①：今天的复习事实。计数、到期与读取上限放在一起，读者能自己判断这组数字覆盖了多少。 */}
        <Block
          title="今天的复习事实"
          icon={<RotateCw aria-hidden="true" className="h-3.5 w-3.5" />}
          testId="overview-fact-review"
          factKey="review"
          tone={counts && (counts.total > 0 || (due?.due ?? 0) > 0) ? 'primary' : 'supporting'}
          source={`GET /api/review-sessions（本次读取上限 ${SESSION_READ_LIMIT} 条）· GET /api/review-schedules（本次读取上限 ${SCHEDULE_READ_LIMIT} 条）`}
        >
          {sessions.status === 'loading' ? (
            <div role="status" className="space-y-2">
              <span className="sr-only">正在读取复习会话…</span>
              <Skeleton className="h-4 w-52" />
              <Skeleton className="h-3.5 w-36" />
            </div>
          ) : null}
          {sessions.status === 'error' ? (
            <p className="font-medium text-[var(--error-text)]">
              复习会话读取失败：这里不显示任何计数（不填 0）。
            </p>
          ) : null}
          {counts ? (
            <>
              <p data-testid="overview-review-counts">
                {`进行中 ${counts.active} 个 · 待开始 ${counts.prepared} 个 · 已结束 ${counts.finished} 个（本次读取上限 ${SESSION_READ_LIMIT} 条，已读 ${counts.total} 条）`}
              </p>
              <p className="text-xs">已结束只表示活动结束（completed / abandoned），不表示掌握程度。</p>
            </>
          ) : null}

          {schedules.status === 'loading' ? (
            <div role="status" className="space-y-2">
              <span className="sr-only">正在读取复习排期…</span>
              <Skeleton className="h-4 w-44" />
            </div>
          ) : null}
          {schedules.status === 'error' ? (
            <p className="font-medium text-[var(--error-text)]">
              排期读取失败：这里不显示到期条数（不填 0）。
            </p>
          ) : null}
          {due ? (
            <>
              <p data-testid="overview-review-due">
                {`到期 ${due.due} 条（本次读到 ${due.scheduled} 条 scheduled 排期 / 上限 ${SCHEDULE_READ_LIMIT} 条）`}
              </p>
              {due.undated > 0 ? (
                <p className="text-xs" data-testid="overview-review-due-undated">
                  {`其中 ${due.undated} 条没有可用日期：不推测它们该复习了。`}
                </p>
              ) : null}
              {schedulesTruncated ? (
                <p className="text-xs" data-testid="overview-review-due-truncated">
                  {`本次读到的排期已达读取上限 ${SCHEDULE_READ_LIMIT} 条：后端按到期日升序返回，读到的是最早到期的那些，更晚的排期未读取；到期条数是下界，不是全量。`}
                </p>
              ) : null}
              <p className="text-xs">
                排期日期只来自你自己选的「明天 / 3 天后 / 7 天后」；后端没有自适应调度算法。
              </p>
            </>
          ) : null}

          {pendingSessions.length > 0 ? (
            <ul className="space-y-1">
              {pendingSessions.slice(0, 3).map((session) => (
                <li key={session.id} className="flex flex-wrap items-baseline gap-2">
                  <span className="font-medium text-[var(--ink)]">{scopeLabel(session)}</span>
                  <span className="text-xs">{REVIEW_SESSION_STATE_LABELS[session.state]}</span>
                </li>
              ))}
            </ul>
          ) : null}
          {sessions.status === 'ready' && pendingSessions.length === 0 ? (
            <p data-testid="overview-no-pending-sessions">
              {sessionsTruncated
                ? `本次读到的最近 ${SESSION_READ_LIMIT} 条里没有待处理的复习会话；更早的记录未读取。复习页同样按读取上限只显示最近一窗，不是全部。这不等于「今天没有到期复习」，也不代表已经掌握。`
                : '没有待处理的复习会话（服务端没有 prepared / active 的回合）。这不等于「今天没有到期复习」，也不代表已经掌握。'}
            </p>
          ) : null}
          <div className="flex flex-wrap gap-2">
            <Button asChild variant="ghost"><Link to="/review">打开复习页</Link></Button>
          </div>
        </Block>

        {/* 块 ②：目标下一步。这一块不画完成度百分比：目标完成条件没有条件级证据。 */}
        <Block
          title="目标下一步"
          icon={<Target aria-hidden="true" className="h-3.5 w-3.5" />}
          testId="overview-fact-goals"
          factKey="goals"
          // 只有“确实没有目标”才是空状态；读取中/读取失败不是空，不能降级。
          tone={goals.status === 'ready' && goals.data.total === 0 ? 'supporting' : 'primary'}
          action={<Link className="text-sm font-medium text-[var(--primary)]" to="/goals">目标页</Link>}
          source={`GET /api/goals（目标列表）· ${PLAN_READ_PATH}（最多 1 个目标的计划项）`}
        >
          {goals.status === 'loading' ? (
            <div role="status" className="space-y-2">
              <span className="sr-only">正在读取目标…</span>
              <Skeleton className="h-4 w-40" />
              <Skeleton className="h-3.5 w-56 max-w-full" />
            </div>
          ) : null}
          {goals.status === 'error' ? <LoadError message={goals.message} onRetry={retry} /> : null}
          {goals.status === 'ready' ? (
            goals.data.total === 0 ? (
              <div className="space-y-2" data-testid="overview-no-goals">
                <p>还没有目标。可以先用一句话写下一个学习目标。</p>
                {/* 次级动作：这一屏的主按钮是主行动槽里的那一个，目标不跟它抢。 */}
                <Button asChild variant="secondary"><Link to="/goals">新建目标</Link></Button>
              </div>
            ) : (
              <div className="space-y-2">
                <p>{`共 ${goals.data.total} 个目标。`}</p>
                <p className="text-xs">
                  {`进行中 ${activeGoals.length} 个（lifecycleStatus = active）。`}
                </p>
                <ul className="space-y-3">
                  {goals.data.goals.slice(0, 4).map((goal: GoalSummary) => {
                    const step = goalNextStep(goal, planState)
                    const deadline = describeLocalDeadline(goal.deadline, clock.todayLocalDate)
                    return (
                      <li key={goal.id} className="space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium text-[var(--ink)]">
                            {goal.shortName ?? goal.name ?? '未命名目标'}
                          </span>
                          <span className="text-xs">
                            {goal.lifecycleStatus === 'unspecified'
                              ? '状态未设置'
                              : LIFECYCLE_LABELS[goal.lifecycleStatus]}
                          </span>
                          <span className="text-xs" data-deadline-status={deadline.status}>
                            {goal.deadline ? `截止 ${goal.deadline}（${deadline.label}）` : '截止 未设'}
                          </span>
                        </div>
                        <p className="text-xs">下一步：{step.action}</p>
                        <p className="text-xs">{step.basis}</p>
                      </li>
                    )
                  })}
                </ul>
                <p className="text-xs">
                  支撑证据：尚未建立（不等于没有学习）。计划项状态不是对完成条件的验证，这里也不显示完成度百分比。
                </p>
              </div>
            )
          ) : null}
        </Block>

        {/* 块 ③：上次停在这里 = 现场恢复。指针 + 资料列表校验，两个来源各自标注。 */}
        <Block
          title="上次停在这里"
          icon={<BookOpen aria-hidden="true" className="h-3.5 w-3.5" />}
          testId="overview-fact-scene"
          factKey="scene"
          tone={currentDocument || (documents.status === 'ready' && documents.data.total > 0) ? 'primary' : 'supporting'}
          action={<Link className="text-sm font-medium text-[var(--primary)]" to={UPLOAD_PATH}>资料中心</Link>}
          source="本机会话指针 zhifan.current-document（localStorage）· GET /api/documents（校验该资料仍在列表里）"
        >
          <p className="text-xs" data-testid="overview-scene-not-task">
            现场恢复，不是任务：这里的内容不计入复习待办、目标下一步或任何完成数。
          </p>

          {currentDocument ? (
            <div className="space-y-2">
              <p>
                上次停在：<span className="font-medium text-[var(--ink)]">{documentTitle(currentDocument)}</span>
                （{currentDocument.status === 'ready' ? '已解析' : '解析中'}）
              </p>
              <div className="flex flex-wrap gap-2">
                <Button asChild variant="secondary">
                  <Link to={`/analysis/${encodeURIComponent(currentDocument.id)}`}>学习地图</Link>
                </Button>
                <Button asChild variant="ghost">
                  <Link to={`/study/${encodeURIComponent(currentDocument.id)}`}>学习工作台</Link>
                </Button>
                <Button asChild variant="ghost">
                  <Link to={`/weakness/document/${encodeURIComponent(currentDocument.id)}`}>本资料弱点</Link>
                </Button>
              </div>
            </div>
          ) : null}

          {/* 指针存在但列表还没回来 / 读取失败：既不猜它有，也不声称“没有上次资料”。 */}
          {currentDocumentId && documents.status === 'loading' ? (
            <p role="status">正在核对上次学的资料…</p>
          ) : null}
          {documents.status === 'error' ? (
            <div className="space-y-2">
              <LoadError message={documents.message} onRetry={retry} />
              {currentDocumentId ? (
                // 指针还在，但列表读不到：既不说「有」，也不说「没有」。
                <p className="text-xs">资料列表读取失败，暂时无法确认上次学的资料。</p>
              ) : null}
            </div>
          ) : null}
          {!currentDocumentId && documents.status === 'ready' ? (
            <div className="space-y-2" data-testid="overview-no-current-document">
              <p>还没有上次停在这里的资料。导入一份资料，或直接在笔记里打开。</p>
              {/* 「导入资料」只在主行动槽出现一次；这里给另一条真实入口。 */}
              <div className="flex flex-wrap gap-2">
                <Button asChild variant="ghost"><Link to="/notes">打开笔记</Link></Button>
              </div>
            </div>
          ) : null}

          {documents.status === 'loading' ? (
            <div role="status" className="space-y-2">
              <span className="sr-only">正在读取资料…</span>
              <Skeleton className="h-4 w-44" />
              <Skeleton className="h-3.5 w-60 max-w-full" />
            </div>
          ) : null}
          {documents.status === 'ready' ? (
            documents.data.total === 0 ? (
              <div className="space-y-2" data-testid="overview-no-documents">
                <p>还没有导入的资料。</p>
              </div>
            ) : (
              <div className="space-y-1">
                <p>
                  {`共 ${documents.data.total} 份资料，其中 ${readyDocuments} 份已解析。`}
                </p>
                <ul className="space-y-1">
                  {documents.data.documents.slice(0, 4).map((document) => (
                    <li key={document.id}>
                      <Link
                        className="font-medium text-[var(--primary)]"
                        to={`/analysis/${encodeURIComponent(document.id)}`}
                      >
                        {documentTitle(document)}
                      </Link>
                      <span className="ml-2 text-xs">{document.status === 'ready' ? '已解析' : '解析中'}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )
          ) : null}
        </Block>

        {/* 页脚块：最近活动。只作补充现场，永远是次层级；两类来源分别标注。 */}
        <Block
          title="最近活动"
          icon={<Activity aria-hidden="true" className="h-3.5 w-3.5" />}
          testId="overview-fact-activity"
          source={`GET /api/documents（最近 5 份）· GET /api/review-sessions（最近 5 个，本次读取上限 ${SESSION_READ_LIMIT} 条）`}
        >
          {sessions.status === 'loading' || documents.status === 'loading' ? (
            <div role="status" className="space-y-2">
              <span className="sr-only">正在读取最近记录…</span>
              <Skeleton className="h-4 w-64 max-w-full" />
              <Skeleton className="h-4 w-52 max-w-full" />
            </div>
          ) : null}
          {(sessions.status === 'error' || documents.status === 'error') && (
            <div role="alert" className="space-y-2">
              {documents.status === 'error' ? <p>资料读取失败：{documents.message}</p> : null}
              {sessions.status === 'error' ? <p>复习会话读取失败：{sessions.message}</p> : null}
              <p>最近活动不完整，这里不把它当作“没有活动”。</p>
              <Button variant="secondary" onClick={retry}>重试</Button>
            </div>
          )}
          {sessions.status === 'ready' && documents.status === 'ready' ? (
            (() => {
              const entries = [
                ...documents.data.documents.slice(0, 5).map(documentActivity),
                ...sessions.data.slice(0, 5).map(sessionActivity),
              ]
                .sort(byNewest)
                .slice(0, 6)
              if (entries.length === 0) {
                return (
                  <div className="space-y-2" data-testid="overview-no-activity">
                    <p>还没有资料或复习会话记录。开始一次学习后会出现在这里。</p>
                    <Button asChild variant="ghost"><Link to={WORKSPACE_PATH}>去学习</Link></Button>
                  </div>
                )
              }
              return (
                <ul className="space-y-2" data-testid="overview-activity">
                  {entries.map((entry) => (
                    <li key={entry.key} className="flex flex-wrap items-baseline gap-2">
                      <span className="rounded-full bg-[var(--surface-soft)] px-2 py-0.5 text-xs">{entry.source}</span>
                      <Link className="font-medium text-[var(--primary)]" to={entry.to}>{entry.title}</Link>
                      <span className="text-xs">{entry.detail}</span>
                    </li>
                  ))}
                </ul>
              )
            })()
          ) : null}
        </Block>
      </div>
      <p className="text-xs text-[var(--outline)]">
        本地资料、笔记与复习记录均离线可用；AI 模型仅在需要辅助出题或对话时启用。
      </p>
    </div>
  )
}

type ActivityEntry = {
  key: string
  source: '资料' | '复习会话'
  title: string
  detail: string
  at: string
  to: string
}

function documentActivity(document: DocumentListItem): ActivityEntry {
  return {
    key: `document:${document.id}`,
    source: '资料',
    title: documentTitle(document),
    detail: document.status === 'ready' ? '已解析' : '解析中',
    at: document.createdAt,
    to: `/analysis/${encodeURIComponent(document.id)}`,
  }
}

function sessionActivity(session: ReviewSession): ActivityEntry {
  return {
    key: `review:${session.id}`,
    source: '复习会话',
    title: session.title ?? session.scopeKind,
    detail: REVIEW_SESSION_STATE_LABELS[session.state],
    at: session.startedAt ?? session.createdAt,
    to: '/review',
  }
}

function byNewest(a: ActivityEntry, b: ActivityEntry): number {
  return b.at.localeCompare(a.at)
}
