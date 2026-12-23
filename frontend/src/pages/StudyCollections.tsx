import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { ChevronRight, Search, Upload } from 'lucide-react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'

import { ImportOrCreateModal } from '@/components/layout/ImportOrCreateModal'
import { SidebarThreadsSection } from '@/components/layout/SidebarThreadsSection'
import { TimedSelfTestPanel } from '@/components/study/TimedSelfTestPanel'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { PageHeader } from '@/components/ui/page-header'
import { SURFACE_GROUP } from '@/components/ui/surface'
import { getDocuments, getLearningUnits } from '@/lib/api'
import { publishReviewCount } from '@/lib/chrome/palette-recent-cache'
import { listGoals } from '@/lib/clients/goals'
import { getTodayReviews, type TodayReviews } from '@/lib/clients/release'
import {
  listReviewSessions,
  listTodayChecks,
  type ReviewSession,
  type TodayCheckItem,
} from '@/lib/clients/review'
import {
  createSelfTest,
  newSelfTestIdempotencyKey,
  startSelfTest,
} from '@/lib/clients/self-tests'
import { listStudyThreads, type StudyThreadSummary } from '@/lib/clients/study-threads'
import { scopeLabel } from '@/lib/review/review-facts'
import { REVIEW_SESSION_STATE_LABELS } from '@/lib/review/review-labels'
import {
  TODAY_CHECK_FETCH_LIMIT,
  TODAY_REVIEW_PREVIEW_LIMIT,
  TODAY_REVIEW_STATES,
  TODAY_SESSION_FETCH_LIMIT,
  buildTodayReviewQueue,
  type TodayReviewQueue,
} from '@/lib/review/today-queue'
import {
  GOALS_PATH,
  UPLOAD_PATH,
  WORKSPACE_PATH,
  dueReviewPath,
  goalDetailPath,
  studyThreadPath,
  studyThreadPracticeItemPath,
  studyThreadPracticeSummaryPath,
  studyThreadQuizPath,
} from '@/lib/routes'
import {
  readPracticePackProgress,
  type PracticePackProgress,
} from '@/lib/study-thread/practice-pack-progress'
import { openContent } from '@/lib/workspace/open-content'
import { getFileTypeLabel } from '@/lib/utils'

const GROUP = `${SURFACE_GROUP} divide-y divide-[var(--border-soft)] overflow-hidden`
const MORE = 'inline-flex min-h-8 items-center gap-1 rounded-control px-2 text-xs font-medium text-[var(--secondary)] hover:bg-[var(--state-hover)]'

const ROW_CLASS =
  'flex min-h-12 w-full min-w-0 items-center gap-3 px-4 py-3 text-left text-sm hover:bg-[var(--state-hover)] focus-visible:outline-offset-[-2px]'

function CollectionRowContent({ title, detail, action, primary = false }: {
  title: string; detail?: string | null; action?: string; primary?: boolean
}) {
  return (
    <>
      <span className="min-w-0 flex-1 space-y-1">
        <span className="block truncate font-medium">{title}</span>
        {detail && <span className="block truncate text-detail text-[var(--muted)]">{detail}</span>}
      </span>
      {action ? <span className={primary
        ? 'shrink-0 whitespace-nowrap rounded-control bg-[var(--primary)] px-3 py-2 text-xs font-medium text-[var(--on-primary)]'
        : 'shrink-0 whitespace-nowrap rounded-control bg-[var(--surface-soft)] px-3 py-2 text-xs font-medium'}
      >{action}</span>
        : <Icon icon={ChevronRight} className="size-4 shrink-0 text-[var(--muted)]" iconClassName="size-3.5" />}
    </>
  )
}

function CollectionRow({ to, title, detail, action, state, primary = false }: {
  to: string; title: string; detail?: string | null; action?: string; state?: unknown; primary?: boolean
}) {
  return (
    <Link to={to} state={state} data-primary={primary ? 'true' : undefined} className={ROW_CLASS}>
      <CollectionRowContent title={title} detail={detail} action={action} primary={primary} />
    </Link>
  )
}

function CollectionActionRow({ title, detail, action, onClick, primary = false }: {
  title: string; detail?: string | null; action?: string; onClick: () => void; primary?: boolean
}) {
  return (
    <button type="button" onClick={onClick} data-primary={primary ? 'true' : undefined} className={ROW_CLASS}>
      <CollectionRowContent title={title} detail={detail} action={action} primary={primary} />
    </button>
  )
}

type Load<T> = { status: 'pending' } | { status: 'failed' } | { status: 'ready'; data: T }

// 每个分组独立加载。部分资料不可读时仍可进入计划、学习记录或其他练习。
function Collection<T>({ title, load, actions, description, onLoaded, children }: {
  title: string; load: (signal?: AbortSignal) => Promise<T>; actions?: ReactNode; description?: ReactNode
  onLoaded?: (data: T) => void; children: (data: T) => ReactNode
}) {
  const [state, setState] = useState<Load<T>>({ status: 'pending' })
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    let current = true
    load(controller.signal).then((data) => {
      if (!current) return
      setState({ status: 'ready', data })
      onLoaded?.(data)
    }).catch(() => {
      if (current && !controller.signal.aborted) setState({ status: 'failed' })
    })
    return () => {
      current = false
      controller.abort()
    }
  }, [load, retry, onLoaded])
  return <section aria-label={title} className="space-y-2">
    <div className="flex min-h-6 flex-wrap items-center justify-between gap-1 pl-1">
      <h2 className="text-sm font-semibold text-[var(--secondary)]">{title}</h2>
      {actions}
    </div>
    {description && <div className="px-1 text-detail text-[var(--muted)]">{description}</div>}
    {state.status === 'pending' && <p role="status" className="text-detail text-[var(--muted)]">正在读取…</p>}
    {state.status === 'failed' && <div role="alert" className="text-detail">暂时无法读取{title}
      <Button variant="ghost" onClick={() => { setState({ status: 'pending' }); setRetry(retry + 1) }}>重试</Button>
    </div>}
    {state.status === 'ready' && children(state.data)}
  </section>
}

function CollectionSearch({ label, onSearch }: { label: string; onSearch: (query: string) => void }) {
  return <label className="flex min-h-12 items-center gap-2 rounded-control bg-[var(--surface-soft)] px-4 text-[var(--muted)] focus-within:ring-1 focus-within:ring-[var(--ring)]">
    <Icon icon={Search} className="size-4" iconClassName="size-4" />
    <input type="search" className="h-10 min-w-0 flex-1 bg-transparent text-sm text-[var(--ink)] focus-visible:outline-none" placeholder={label}
      aria-label={label} onChange={(event) => onSearch(event.target.value.trim().toLowerCase())} />
  </label>
}

function Empty({ query, children }: { query: string; children: ReactNode }) {
  return <p className="px-1 text-detail text-[var(--muted)]">{query ? '没有匹配的结果' : children}</p>
}

function loadTopics() { return listStudyThreads({ limit: 40 }) }
function loadGoalsList(signal?: AbortSignal) { return listGoals({ signal }) }

/** 练习页首屏只预览几条：完整队列仍在「今天」与到期复习页。 */
const PRACTICE_PREVIEW_LIMIT = TODAY_REVIEW_PREVIEW_LIMIT
const EMPTY_TODAY_REVIEWS: TodayReviews = {
  items: [],
  remainingToday: 0,
  deferredReason: null,
  recoverableItems: [], needsReviewItems: [],
}

type PracticeDueReviewsData = {
  queue: TodayReviewQueue
  dueCardsFailed: boolean
  otherReviewsFailed: boolean
}

async function loadDueReviews(signal?: AbortSignal): Promise<PracticeDueReviewsData> {
  const [dueRes, checkRes, sessionRes] = await Promise.allSettled([
    getTodayReviews({ limit: PRACTICE_PREVIEW_LIMIT, signal }),
    listTodayChecks({ limit: TODAY_CHECK_FETCH_LIMIT, signal }),
    listReviewSessions({ states: TODAY_REVIEW_STATES, limit: TODAY_SESSION_FETCH_LIMIT, signal }),
  ])
  if (
    dueRes.status === 'rejected' &&
    checkRes.status === 'rejected' &&
    sessionRes.status === 'rejected'
  ) {
    publishReviewCount(null, null)
    throw dueRes.reason
  }
  const dueReviews = dueRes.status === 'fulfilled' ? dueRes.value : EMPTY_TODAY_REVIEWS
  const checks: TodayCheckItem[] = checkRes.status === 'fulfilled' ? checkRes.value : []
  const sessions: ReviewSession[] = sessionRes.status === 'fulfilled' ? sessionRes.value : []
  const queue = buildTodayReviewQueue({
    dueReviews,
    dueSource: { succeeded: dueRes.status === 'fulfilled', fetchLimit: PRACTICE_PREVIEW_LIMIT },
    checks,
    checkSource: { succeeded: checkRes.status === 'fulfilled', fetchLimit: TODAY_CHECK_FETCH_LIMIT },
    sessions,
    sessionSource: { succeeded: sessionRes.status === 'fulfilled', fetchLimit: TODAY_SESSION_FETCH_LIMIT },
    previewLimit: PRACTICE_PREVIEW_LIMIT,
  })
  if (queue.complete) {
    publishReviewCount(queue.dueCards.length, queue.otherCount)
  } else {
    publishReviewCount(null, null)
  }
  return {
    queue,
    dueCardsFailed: dueRes.status === 'rejected',
    otherReviewsFailed:
      checkRes.status === 'rejected' ||
      sessionRes.status === 'rejected' ||
      queue.checkSourceFailed ||
      queue.sessionSourceFailed,
  }
}
function loadQuizThreads() { return listStudyThreads({ limit: PRACTICE_PREVIEW_LIMIT }) }

type DuePresence = 'pending' | 'due' | 'failed' | 'none'

type ContinuationProgressState =
  | { threadId: string; status: 'loading' | 'fallback'; progress: null }
  | { threadId: string; status: 'ready'; progress: PracticePackProgress }

function practiceThreadTarget(
  thread: StudyThreadSummary,
  progress: PracticePackProgress | null,
): { to: string; action: string } {
  if (progress) {
    if (progress.completed) {
      return { to: studyThreadPracticeSummaryPath(thread.id), action: '查看小结' }
    }
    if (progress.nextUnansweredItemId && progress.nextUnansweredIndex !== null) {
      return {
        to: studyThreadPracticeItemPath(thread.id, progress.nextUnansweredItemId),
        action: `继续第 ${progress.nextUnansweredIndex + 1} 题`,
      }
    }
  }
  return { to: studyThreadQuizPath(thread.id), action: '做测验' }
}

export function MaterialsPage() {
  const [query, setQuery] = useState('')
  const [importOpen, setImportOpen] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const [treeOpen, setTreeOpen] = useState(false)
  return <div className="space-y-6">
    <PageHeader title="资料" actions={
      <Button variant="primary" className="h-8 min-h-8 px-3 text-xs font-medium" onClick={() => setImportOpen(true)}>
        <Icon icon={Upload} className="size-4" iconClassName="size-4" />导入资料
      </Button>
    } />
    <CollectionSearch label="搜索资料、近期自由课题或学习计划" onSearch={setQuery} />
    <Collection title="文章与教材" load={getDocuments} key={refresh} actions={<div className="flex gap-1">
      <button type="button" aria-expanded={treeOpen} className={MORE} onClick={() => setTreeOpen(!treeOpen)}>章节树</button>
      <Link to={UPLOAD_PATH} className={MORE}>管理资料</Link>
    </div>}>
      {({ documents }) => {
        const rows = documents.filter((d) => ((d.title ?? '') + ' ' + d.fileName).toLowerCase().includes(query))
        return rows.length ? <div className={GROUP}>
          {rows.map((doc) => <CollectionRow key={doc.id} title={doc.title || doc.fileName}
            detail={getFileTypeLabel(doc.fileName)} to={doc.status === 'ready' ? '/analysis/' + encodeURIComponent(doc.id) : UPLOAD_PATH} />)}
        </div> : <Empty query={query}>还没有资料，可以从文件开始。</Empty>
      }}
    </Collection>
    {treeOpen && <div className={`${SURFACE_GROUP} px-4 pb-4`}>
      <SidebarThreadsSection collapsed={false} refreshNonce={refresh} showStandalone={false} />
    </div>}
    <Collection title="自由课题" load={loadTopics} actions={<Link to="/threads" className={MORE}>全部记录</Link>}>
      {({ threads }) => {
        const rows = threads.filter((t) => !t.sourceRef && ((t.title ?? '') + ' ' + t.problemStatement).toLowerCase().includes(query))
        return rows.length ? <div className={GROUP}>
          {rows.map((t) => <CollectionRow key={t.id} title={t.title || t.problemStatement}
            detail={t.nextAction || t.checkpointSummary} to={studyThreadPath(t.id)} />)}
        </div> : <Empty query={query}>在「今天」输入问题，就能开始一个自由课题。</Empty>
      }}
    </Collection>
    <Collection title="学习计划" load={loadGoalsList} actions={<Link className={MORE} to={GOALS_PATH}>目标与计划</Link>}>
      {({ goals }) => {
        const rows = goals.filter((g) => [g.shortName, g.name].join(' ').toLowerCase().includes(query))
        return rows.length ? <div className={GROUP}>
          {rows.map((g) => <CollectionRow key={g.id} to={goalDetailPath(g.id)} title={g.shortName || g.name || '未命名目标'} />)}
        </div> : <Empty query={query}>还没有学习计划。</Empty>
      }}
    </Collection>
    <ImportOrCreateModal open={importOpen} onClose={() => setImportOpen(false)} onImported={() => setRefresh(refresh + 1)} />
  </div>
}

function RecallUnits({ documentId }: { documentId: string }) {
  const load = useCallback(() => getLearningUnits(documentId), [documentId])
  return <Collection load={load} title="选择回忆章节">{({ units }) => {
    const available = units.filter((unit) => unit.status !== 'hidden' && unit.status !== 'merged')
    const id = encodeURIComponent(documentId)
    return <div className={GROUP}>{available.length
      ? available.map((unit) => <CollectionRow key={unit.id} title={unit.title} to={`/recall/${id}/${encodeURIComponent(unit.id)}`} />)
      : <CollectionRow title="前往学习地图组织教学" to={`/analysis/${id}`} />}</div>
  }}</Collection>
}

export function PracticePage() {
  const navigate = useNavigate()
  const [query, setQuery] = useState('')
  const [recall, setRecall] = useState('')
  const [searchParams, setSearchParams] = useSearchParams()
  const [creatingId, setCreatingId] = useState<string | null>(null)
  const [createError, setCreateError] = useState<string | null>(null)
  const [duePresence, setDuePresence] = useState<DuePresence>('pending')
  const [dueMatchKeys, setDueMatchKeys] = useState<{ threadIds: Set<string>; titles: Set<string> }>({
    threadIds: new Set(),
    titles: new Set(),
  })
  const [quizThreads, setQuizThreads] = useState<StudyThreadSummary[]>([])
  const [continuationProgress, setContinuationProgress] =
    useState<ContinuationProgressState | null>(null)
  const progressSeqRef = useRef(0)
  const selfTestId = searchParams.get('selfTest')

  const handleDueLoaded = useCallback((data: PracticeDueReviewsData) => {
    if (data.queue.previewCount > 0) setDuePresence('due')
    else if (data.dueCardsFailed || data.otherReviewsFailed) setDuePresence('failed')
    else setDuePresence('none')
    const threadIds = new Set<string>()
    const titles = new Set<string>()
    for (const check of data.queue.dueChecks) {
      if (check.threadId) threadIds.add(check.threadId)
      titles.add(scopeLabel(check))
    }
    for (const session of data.queue.unscheduledSessions) {
      titles.add(scopeLabel(session))
    }
    setDueMatchKeys({ threadIds, titles })
  }, [])
  const handleQuizThreadsLoaded = useCallback(
    (data: Awaited<ReturnType<typeof loadQuizThreads>>) => setQuizThreads(data.threads),
    [],
  )
  const continuationThread =
    duePresence !== 'pending' && duePresence !== 'due' ? quizThreads[0] ?? null : null

  // 最多只为主推荐线程按需只读一次已有题包；到期事项优先时不读取，不批量请求。
  useEffect(() => {
    if (!continuationThread) {
      const seq = ++progressSeqRef.current
      void Promise.resolve().then(() => {
        if (seq !== progressSeqRef.current) return
        setContinuationProgress(null)
      })
      return
    }
    const controller = new AbortController()
    const seq = ++progressSeqRef.current
    const thread = continuationThread
    void Promise.resolve().then(() => {
      if (controller.signal.aborted || seq !== progressSeqRef.current) return
      setContinuationProgress({ threadId: thread.id, status: 'loading', progress: null })
    })
    readPracticePackProgress(thread, controller.signal)
      .then((progress) => {
        if (controller.signal.aborted || seq !== progressSeqRef.current) return
        setContinuationProgress(
          progress
            ? { threadId: thread.id, status: 'ready', progress }
            : { threadId: thread.id, status: 'fallback', progress: null },
        )
      })
      .catch(() => {
        if (controller.signal.aborted || seq !== progressSeqRef.current) return
        setContinuationProgress({ threadId: thread.id, status: 'fallback', progress: null })
      })
    return () => {
      controller.abort()
    }
  }, [continuationThread])

  function openReviewSession(sessionId: string) {
    openContent({ kind: 'review', id: sessionId })
    void navigate(WORKSPACE_PATH)
  }

  async function openSelfTest(documentId: string) {
    if (creatingId) return
    setCreatingId(documentId)
    setCreateError(null)
    try {
      const created = await createSelfTest({
        scopeKind: 'document',
        scopeId: documentId,
        durationSeconds: 300,
        idempotencyKey: newSelfTestIdempotencyKey('self-test-create'),
      })
      if (created.status === 'prepared') await startSelfTest(created.id)
      setSearchParams((current) => {
        const next = new URLSearchParams(current)
        next.set('selfTest', created.id)
        return next
      })
    } catch (error) {
      setCreateError(error instanceof Error && error.message ? error.message : '无法创建定时自测。')
    } finally {
      setCreatingId(null)
    }
  }

  function closeSelfTest() {
    setSearchParams((current) => {
      const next = new URLSearchParams(current)
      next.delete('selfTest')
      return next
    })
  }

  return <div className="space-y-6">
    <PageHeader title="练习" />
    {createError && <p role="alert" className="text-sm text-[var(--error-text)]">{createError}</p>}
    {selfTestId && <TimedSelfTestPanel key={selfTestId} selfTestId={selfTestId} onClose={closeSelfTest} />}
    <Collection title="今日到期复习" load={loadDueReviews} onLoaded={handleDueLoaded}>
      {({ queue, dueCardsFailed, otherReviewsFailed }) => {
        const { dueCards, dueChecks, unscheduledSessions, deferredReason } = queue
        const reviewStart = { reviewProgress: { current: 1, total: dueCards.length } }
        return <div className="space-y-2" data-testid="practice-due-reviews">
          {queue.previewCount > 0 ? <>
            <p data-testid="practice-due-priority-note" className="px-1 text-detail text-[var(--secondary)]">
              先完成到期复习，再看下面的巩固测验与其他练习方式。
            </p>
            <div className={GROUP}>
              {dueCards.map((item, index) => <CollectionRow key={item.cardId} to={dueReviewPath(item.cardId)} state={reviewStart}
                title={item.unitTitle} detail="到期复查：先凭记忆回答，再核对要点" primary={index === 0}
                action={index === 0 ? (queue.cardRoundCount !== null && queue.cardRoundCount > 1 ? `连续复习 ${queue.cardRoundCount} 张` : '开始复习') : undefined} />)}
              {dueChecks.map((item, index) => item.threadId ? (
                <CollectionRow
                  key={`check-${item.scheduleId}`}
                  to={studyThreadPath(item.threadId)}
                  title={scopeLabel(item)}
                  detail="你安排的复习已到期"
                  action="开始复习"
                  primary={dueCards.length === 0 && index === 0}
                />
              ) : item.sessionId ? (
                <CollectionActionRow
                  key={`check-${item.scheduleId}`}
                  title={scopeLabel(item)}
                  detail="你安排的复习已到期"
                  action="开始复习"
                  primary={dueCards.length === 0 && index === 0}
                  onClick={() => openReviewSession(item.sessionId!)}
                />
              ) : null)}
              {unscheduledSessions.map((session, index) => (
                <CollectionActionRow
                  key={`session-${session.id}`}
                  title={scopeLabel(session)}
                  detail={REVIEW_SESSION_STATE_LABELS[session.state]}
                  action="继续复习"
                  primary={dueCards.length === 0 && dueChecks.length === 0 && index === 0}
                  onClick={() => openReviewSession(session.id)}
                />
              ))}
            </div>
          </> : !dueCardsFailed && !otherReviewsFailed ? (
            <Empty query="">今天没有到期复习，可以做一次巩固测验或按资料练习。</Empty>
          ) : (
            <p role="alert" className="px-1 text-detail text-[var(--muted)]">部分到期复习安排暂时无法读取。</p>
          )}
          {(dueCardsFailed || otherReviewsFailed) && queue.previewCount > 0 && (
            <p role="status" className="px-1 text-detail text-[var(--muted)]">部分复习安排暂时无法读取，仅显示已加载项目。</p>
          )}
          {queue.previewTruncated && queue.totalCount !== null && (
            <p data-testid="practice-preview-note" className="px-1 text-detail text-[var(--muted)]">
              当前预览 {queue.previewCount} 项，共 {queue.totalCount} 项待办。
            </p>
          )}
          {!queue.complete && !dueCardsFailed && !otherReviewsFailed && (
            <p data-testid="practice-window-note" className="px-1 text-detail text-[var(--muted)]">
              部分待办可能超出当前读取窗口，总数未知。
            </p>
          )}
          {deferredReason === 'daily_limit' && <p className="px-1 text-detail text-[var(--muted)]">受每日复习上限限制，部分项目已延后。</p>}
          {deferredReason === 'daily_limit' && (
            <p data-testid="practice-due-preview-note" className="px-1 text-detail text-[var(--muted)]">
              本轮仅显示 {dueCards.length} 张到期卡，其余延后到之后的复习安排。
            </p>
          )}
        </div>
      }}
    </Collection>
    <Collection
      title="巩固测验"
      load={loadQuizThreads}
      onLoaded={handleQuizThreadsLoaded}
      description={<span data-testid="practice-continuation-note">接着练：针对学习线程做题巩固（独立于上方到期复习）。</span>}
      actions={<Link to="/threads" className={MORE}>全部记录</Link>}
    >
      {({ threads }) => threads.length ? <div className={GROUP} data-testid="practice-quiz-threads">
        {threads.map((t, index) => {
          const progress = index === 0 && continuationProgress?.threadId === t.id &&
            continuationProgress.status === 'ready' ? continuationProgress.progress : null
          const target = practiceThreadTarget(t, progress)
          const title = t.title || t.problemStatement
          const parts: string[] = []
          if (dueMatchKeys.threadIds.has(t.id) || dueMatchKeys.titles.has(title)) {
            parts.push('与上方到期复习独立计次')
          }
          if (progress) parts.push(`已作答 ${progress.answeredCount} / ${progress.totalItems} 题`)
          const baseDetail = t.nextAction || t.checkpointSummary
          if (baseDetail) parts.push(baseDetail)
          return <CollectionRow key={t.id} to={target.to} title={title}
            detail={parts.join(' · ') || null} action={target.action} primary={(duePresence === 'none' || duePresence === 'failed') && index === 0} />
        })}
      </div> : <Empty query="">在「今天」输入问题开始学习后，这里会出现对应的巩固测验。</Empty>}
    </Collection>
    <Collection
      title="按资料练习"
      load={getDocuments}
      description={
        <div data-testid="practice-methods-guide" className="space-y-1">
          <p className="font-medium text-[var(--secondary)]">其他练习方式</p>
          <p>按资料练习：按章节作答已存题目，边练边对照资料。</p>
          <p>闭卷回忆：合上资料先写出答案，再对照原文要点。</p>
          <p>定时自测：限时完成一组题目，检查此刻独立答出的情况。</p>
          <p>薄弱点：集中查看错题与薄弱点，补上还不稳的地方。</p>
        </div>
      }
      actions={
        <Link
          className="inline-flex min-h-8 items-center gap-1 rounded-control border border-[var(--border-soft)] bg-[var(--panel-bg)] px-3 text-xs font-medium text-[var(--ink)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
          to="/weakness"
        >
          薄弱点
        </Link>
      }
    >
      {({ documents }) => {
        const ready = documents.filter((doc) => doc.status === 'ready')
        const history = documents.filter((doc) => (doc.title || doc.fileName).toLowerCase().includes(query))
        return <div className="space-y-6">
          {ready.length ? <div className={GROUP}>{ready.map((doc, index) => {
            const primaryDoc = index === 0 && duePresence !== 'due' && (duePresence === 'none' || duePresence === 'failed') && quizThreads.length === 0
            return <div key={doc.id} className="flex min-h-14 min-w-0 flex-wrap items-center gap-2 px-4 py-3">
              <Link to={'/study/' + encodeURIComponent(doc.id)} className="min-w-0 flex-1 truncate text-sm font-medium hover:underline">{doc.title || doc.fileName}</Link>
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <button
                  type="button"
                  className={`${MORE} border border-[var(--border-soft)]`}
                  aria-expanded={recall === doc.id}
                  onClick={() => setRecall(recall === doc.id ? '' : doc.id)}
                >
                  闭卷回忆
                </button>
                <button
                  className={`${MORE} border border-[var(--border-soft)]`}
                  type="button"
                  disabled={creatingId === doc.id}
                  aria-label={`为 ${doc.title || doc.fileName} 开始定时自测`}
                  onClick={() => void openSelfTest(doc.id)}
                >
                  {creatingId === doc.id ? '正在创建…' : '定时自测'}
                </button>
                <Link
                  data-primary={primaryDoc ? 'true' : undefined}
                  className={primaryDoc
                    ? 'inline-flex min-h-8 shrink-0 items-center whitespace-nowrap rounded-control bg-[var(--primary)] px-3 text-xs font-medium text-[var(--on-primary)] hover:opacity-90 focus-visible:outline-2 focus-visible:outline-[var(--ring)]'
                    : 'inline-flex min-h-8 shrink-0 items-center whitespace-nowrap rounded-control border border-[var(--border-soft)] bg-[var(--panel-bg)] px-3 text-xs font-medium text-[var(--ink)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]'}
                  to={'/study/' + encodeURIComponent(doc.id)}
                >
                  开始练习
                </Link>
              </div>
            </div>
          })}</div> : (
            <div className={GROUP} data-testid="practice-empty-guide">
              <CollectionRow
                to="/materials"
                title="从学习资料开始练习"
                detail="导入 PDF、Markdown 或文档后，可进行章节练习、闭卷回忆和定时自测"
              />
            </div>
          )}
          {recall && <RecallUnits key={recall} documentId={recall} />}
          {documents.length > 0 && (
            <>
              <CollectionSearch label="按资料搜索作答记录" onSearch={setQuery} />
              <section className="space-y-2">
                <h2 className="px-1 text-sm font-semibold text-[var(--secondary)]">作答记录</h2>
                {history.length ? <div className={GROUP}>
                  {history.map((doc) => <CollectionRow key={doc.id} title={doc.title || doc.fileName}
                    to={'/history/' + encodeURIComponent(doc.id)} />)}
                </div> : <Empty query={query}>还没有作答记录。</Empty>}
              </section>
            </>
          )}
        </div>
      }}
    </Collection>
  </div>
}
