import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
import { getDocuments } from '@/lib/api'
import type { DocumentListItem, DocumentListResponse } from '@/lib/api-types'
import { listGoals, LIFECYCLE_LABELS, type GoalList, type GoalSummary } from '@/lib/clients/goals'
import { listReviewSessions, type ReviewSession } from '@/lib/clients/review'
import { describeLocalDeadline, readClock } from '@/lib/local-date'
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
        <h2 className="text-base font-semibold text-[var(--ink)]">{title}</h2>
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
  const currentDocument = currentDocumentId
    ? documents.status === 'ready'
      ? documents.data.documents.find((document) => document.id === currentDocumentId) ?? null
      : null
    : null

  return (
    <div className="space-y-5" data-testid="overview-page">
      <PageHeader
        title="今天从哪里继续"
        description="目标、资料与复习各自独立记录。这里的数字只说明当前有什么，不代表掌握程度或目标达成。"
      />

      <div className="grid gap-4 xl:grid-cols-2">
        <Card title="继续学习" action={<Link className="text-sm font-medium text-[var(--primary)]" to={WORKSPACE_PATH}>打开工作区</Link>}>
          {currentDocumentId ? (
            <div className="space-y-2">
              <p>
                当前资料：
                <span className="font-medium text-[var(--ink)]">
                  {currentDocument ? currentDocument.title || currentDocument.fileName : currentDocumentId}
                </span>
              </p>
              <div className="flex flex-wrap gap-2">
                <Button asChild><Link to={`/analysis/${encodeURIComponent(currentDocumentId)}`}>学习地图</Link></Button>
                <Button asChild variant="ghost"><Link to={`/study/${encodeURIComponent(currentDocumentId)}`}>学习工作台</Link></Button>
                <Button asChild variant="ghost"><Link to={`/weakness/document/${encodeURIComponent(currentDocumentId)}`}>本资料复习队列</Link></Button>
              </div>
            </div>
          ) : (
            <div className="space-y-2" data-testid="overview-no-current-document">
              <p>还没有当前资料。导入一份资料，或直接在笔记里开始。</p>
              <div className="flex flex-wrap gap-2">
                <Button asChild><Link to={UPLOAD_PATH}>导入资料</Link></Button>
                <Button asChild variant="ghost"><Link to="/notes">打开笔记</Link></Button>
                <Button asChild variant="ghost"><Link to={WORKSPACE_PATH}>打开工作区</Link></Button>
              </div>
            </div>
          )}
        </Card>

        <Card title="目标" action={<Link className="text-sm font-medium text-[var(--primary)]" to="/goals">目标页</Link>}>
          {goals.status === 'loading' ? <p role="status">正在读取目标…</p> : null}
          {goals.status === 'error' ? <LoadError message={goals.message} onRetry={retry} /> : null}
          {goals.status === 'ready' ? (
            goals.data.total === 0 ? (
              <div className="space-y-2" data-testid="overview-no-goals">
                <p>还没有目标。可以先用一句话写下一个学习目标。</p>
                <Button asChild><Link to="/goals">新建目标</Link></Button>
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
                <p>还没有导入的资料。</p>
                <div className="flex flex-wrap gap-2">
                  <Button asChild><Link to={UPLOAD_PATH}>导入资料</Link></Button>
                  <Button asChild variant="ghost"><Link to="/notes">打开笔记</Link></Button>
                </div>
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
                    <div className="flex flex-wrap gap-2">
                      <Button asChild><Link to={WORKSPACE_PATH}>去学习</Link></Button>
                      <Button asChild variant="ghost"><Link to={UPLOAD_PATH}>导入资料</Link></Button>
                    </div>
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
