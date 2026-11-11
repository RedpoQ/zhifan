import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
import { CARD_TITLE } from '@/components/ui/typography'
import { getDocuments } from '@/lib/api'
import type { DocumentListItem, DocumentListResponse } from '@/lib/api-types'
import { listGoals, LIFECYCLE_LABELS, type GoalList, type GoalSummary } from '@/lib/clients/goals'
import { listReviewSessions, type ReviewSession } from '@/lib/clients/review'
import { describeLocalDeadline, readClock } from '@/lib/local-date'
import { clearCurrentDocument } from '@/lib/document-session'
import { UPLOAD_PATH, WORKSPACE_PATH } from '@/lib/routes'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'

/**
 * 概览（F0）。
 *
 * 三件事实分开显示，不合并成“进度”：
 * - 目标（数量与名称来自 `listGoals`）；
 * - 在学资料（来自 `getDocuments`）；
 * - 最近活动（资料新增 + 复习会话，两类来源分别标注，不假装是完整活动流水）。
 *
 * 每张卡片独立加载与失败：任一接口失败就显示该卡片的错误态与重试，不用“空”掩盖错误。
 *
 * “当前资料”来自浏览器会话指针，服务端资料列表才是事实：指针在列表里找不到
 * 就清掉（`clearCurrentDocument`），界面回到“没有当前资料”，不渲染裸 id。
 * 一屏只有一个主按钮（`variant="primary"`），其余动作用 secondary / ghost。
 *
 * 卡片高度按内容收敛（网格 `items-start`）：网格默认把同一行拉成等高，而 1440×900
 * 下「在学资料」「最近活动」这类空状态卡只有一行字，会被撑出大片空白。修法是让
 * 卡片按自己的内容收高，不是给空状态卡塞占位内容或固定高。
 */

type Loaded<T> =
  | { status: 'loading' }
  | { status: 'ready'; data: T }
  | { status: 'error'; message: string }

function describeError(reason: unknown): string {
  return reason instanceof Error && reason.message ? reason.message : '读取失败，请稍后重试'
}

const SESSION_STATE_LABELS: Record<ReviewSession['state'], string> = {
  prepared: '已准备',
  active: '进行中',
  completed: '已结束',
  abandoned: '已放弃',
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
    title: document.title || document.fileName,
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
    detail: SESSION_STATE_LABELS[session.state],
    at: session.startedAt ?? session.createdAt,
    to: '/review',
  }
}

function byNewest(a: ActivityEntry, b: ActivityEntry): number {
  return b.at.localeCompare(a.at)
}

function Card({
  title,
  action,
  children,
  tone = 'primary',
}: {
  title: string
  action?: ReactNode
  children: ReactNode
  /** 主层级放当前要看的事；次层级放补充汇总，不跟主层级抢。 */
  tone?: 'primary' | 'supporting'
}) {
  return (
    <section className={`${tone === 'primary' ? SURFACE_SECTION : SURFACE_BLOCK} px-5 py-5`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className={CARD_TITLE}>{title}</h2>
        {action}
      </div>
      <div className="mt-3 space-y-3 text-sm text-[var(--secondary)]">{children}</div>
    </section>
  )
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

export function OverviewPage() {
  const currentDocumentId = useCurrentDocumentId()
  // 截止信息只经 `lib/local-date` 计算；一次渲染一个“今天”，不轮询时钟。
  const clock = useMemo(() => readClock(), [])
  const [reloadToken, setReloadToken] = useState(0)
  const [goals, setGoals] = useState<Loaded<GoalList>>({ status: 'loading' })
  const [documents, setDocuments] = useState<Loaded<DocumentListResponse>>({ status: 'loading' })
  const [sessions, setSessions] = useState<Loaded<ReviewSession[]>>({ status: 'loading' })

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

    listReviewSessions({ limit: 10 })
      .then((result) => {
        if (!cancelled) setSessions({ status: 'ready', data: result })
      })
      .catch((reason: unknown) => {
        if (!cancelled) setSessions({ status: 'error', message: describeError(reason) })
      })

    return () => {
      cancelled = true
    }
  }, [reloadToken])

  function retry() {
    setGoals({ status: 'loading' })
    setDocuments({ status: 'loading' })
    setSessions({ status: 'loading' })
    setReloadToken((token) => token + 1)
  }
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

  return (
    <div className="space-y-5" data-testid="overview-page">
      <PageHeader
        title="今天从哪里继续"
        description="目标、资料与复习各自独立记录。这里的数字只说明当前有什么，不代表掌握程度或目标达成。"
      />

      <div
        className="grid items-start gap-4 lg:grid-cols-2"
        data-testid="overview-card-grid"
      >
        {/* 空状态卡降到次层级（UX 审计 F13）：空数据库时四张卡都是“还没有……”，
            不能跟页面主区同重；一旦有内容就回到主层级。判定只看已有数据，不改数据逻辑。 */}
        <Card
          title="继续学习"
          tone={currentDocument || currentDocumentId ? 'primary' : 'supporting'}
          action={<Link className="text-sm font-medium text-[var(--primary)]" to={WORKSPACE_PATH}>打开工作区</Link>}
        >
          {currentDocument ? (
            <div className="space-y-2">
              <p>
                当前资料：
                <span className="font-medium text-[var(--ink)]">
                  {currentDocument.title || currentDocument.fileName}
                </span>
              </p>
              <div className="flex flex-wrap gap-2">
                <Button asChild variant="primary"><Link to={`/analysis/${encodeURIComponent(currentDocument.id)}`}>学习地图</Link></Button>
                <Button asChild variant="ghost"><Link to={`/study/${encodeURIComponent(currentDocument.id)}`}>学习工作台</Link></Button>
                <Button asChild variant="ghost"><Link to={`/weakness/document/${encodeURIComponent(currentDocument.id)}`}>本资料复习队列</Link></Button>
              </div>
            </div>
          ) : currentDocumentId ? (
            // 指针存在但资料列表还没回来 / 读取失败：既不猜它有，也不声称“没有当前资料”。
            <p role="status">
              {documents.status === 'loading'
                ? '正在核对上次学的资料…'
                : '资料列表读取失败，暂时无法确认上次学的资料。'}
            </p>
          ) : (
            <div className="space-y-2" data-testid="overview-no-current-document">
              <p>还没有当前资料。导入一份资料，或直接在笔记里开始。</p>
              <div className="flex flex-wrap gap-2">
                <Button asChild variant="primary"><Link to={UPLOAD_PATH}>导入资料</Link></Button>
                <Button asChild variant="ghost"><Link to="/notes">打开笔记</Link></Button>
              </div>
            </div>
          )}
        </Card>

        <Card
          title="目标"
          // 只有“确实没有目标”才是空状态；读取中/读取失败不是空，不能降级。
          tone={goals.status === 'ready' && goals.data.total === 0 ? 'supporting' : 'primary'}
          action={<Link className="text-sm font-medium text-[var(--primary)]" to="/goals">目标页</Link>}
        >
          {goals.status === 'loading' ? <p role="status">正在读取目标…</p> : null}
          {goals.status === 'error' ? <LoadError message={goals.message} onRetry={retry} /> : null}
          {goals.status === 'ready' ? (
            goals.data.total === 0 ? (
              <div className="space-y-2" data-testid="overview-no-goals">
                <p>还没有目标。可以先用一句话写下一个学习目标。</p>
                {/* 次级动作：这一屏的主按钮是「导入资料」，目标不跟它抢。 */}
                <Button asChild variant="secondary"><Link to="/goals">新建目标</Link></Button>
              </div>
            ) : (
              <div className="space-y-2">
                <p>共 {goals.data.total} 个目标。</p>
                <ul className="space-y-1">
                  {goals.data.goals.slice(0, 4).map((goal: GoalSummary) => {
                    const deadline = describeLocalDeadline(goal.deadline, clock.todayLocalDate)
                    return (
                      <li key={goal.id} className="flex flex-wrap items-center gap-2">
                        <span className="font-medium text-[var(--ink)]">{goal.shortName ?? goal.name ?? '未命名目标'}</span>
                        <span className="text-xs">
                          {goal.lifecycleStatus === 'unspecified' ? '状态未设置' : LIFECYCLE_LABELS[goal.lifecycleStatus]}
                        </span>
                        <span className="text-xs" data-deadline-status={deadline.status}>
                          {goal.deadline ? `截止 ${goal.deadline}（${deadline.label}）` : '截止 未设'}
                        </span>
                      </li>
                    )
                  })}
                </ul>
                <p className="text-xs">目标数量与状态来自目标服务；完成任务不等于达成目标。</p>
              </div>
            )
          ) : null}
        </Card>

        <Card title="在学资料" tone="supporting" action={<Link className="text-sm font-medium text-[var(--primary)]" to={UPLOAD_PATH}>资料中心</Link>}>
          {documents.status === 'loading' ? <p role="status">正在读取资料…</p> : null}
          {documents.status === 'error' ? <LoadError message={documents.message} onRetry={retry} /> : null}
          {documents.status === 'ready' ? (
            documents.data.total === 0 ? (
              <div className="space-y-2" data-testid="overview-no-documents">
                {/* 「导入资料」只在上面的「继续学习」出现一次；这里只说明事实。 */}
                <p>还没有导入的资料。</p>
              </div>
            ) : (
              <div className="space-y-2">
                <p>
                  共 {documents.data.total} 份资料，其中{' '}
                  {documents.data.documents.filter((document) => document.status === 'ready').length} 份已解析。
                </p>
                <ul className="space-y-1">
                  {documents.data.documents.slice(0, 4).map((document) => (
                    <li key={document.id}>
                      <Link className="font-medium text-[var(--primary)]" to={`/analysis/${encodeURIComponent(document.id)}`}>
                        {document.title || document.fileName}
                      </Link>
                      <span className="ml-2 text-xs">{document.status === 'ready' ? '已解析' : '解析中'}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )
          ) : null}
        </Card>

        <Card title="最近活动" tone="supporting">
          {sessions.status === 'loading' || documents.status === 'loading' ? <p role="status">正在读取最近记录…</p> : null}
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
        </Card>
      </div>
      <p className="text-xs text-[var(--secondary)]">
        概览只读展示现有服务；本地功能（资料、笔记、旧复习队列）不依赖模型配置。
      </p>
    </div>
  )
}
