import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import {
  LEGACY_REVIEW_SHAPE_LABELS,
  LEGACY_REVIEW_STATUS_LABELS,
  listLegacyReviewTasks,
  listReviewSessions,
  type LegacyReviewItem,
  type LegacyReviewList,
  type LegacyReviewStatus,
  type ReviewSession,
  type ReviewSessionState,
} from '@/lib/clients/review'
import { WORKSPACE_PATH } from '@/lib/routes'

/**
 * 复习导航页（只读）。
 *
 * 记录按**后端已有状态**分组，状态到分组的映射是直接的、单表的，不做推断：
 *
 * | 分组 | 复习会话 `review_sessions.state` | 旧队列 `review_tasks.status` |
 * | --- | --- | --- |
 * | 待处理 | `prepared`（已准备）、`active`（进行中） | `pending`（待开始）、`in_progress`（复习中） |
 * | 待验证 | —（会话没有“待验证”：`mastery`/`verification` 恒为 `null`） | `awaiting_validation`（等待再次验证） |
 * | 历史记录 | `completed`（已结束）、`abandoned`（已放弃） | `validated`（本轮验证通过） |
 * | 状态未知 | 其他/无法识别的值 | 其他/无法识别的值 |
 *
 * 两条来源（新的复习会话与旧 ReviewTask 队列）在每个分组里各占一个子块，不混成
 * 同一个列表：旧队列是只读兼容投影，状态仍由旧服务拥有。
 *
 * 页面不展示掌握率、记忆强度或完成百分比：会话结束只表示活动结束，`completed`
 * 不是「已掌握」，这里出现的数字都是记录条数这类可数的实事。
 */

type Loaded<T> =
  | { status: 'loading' }
  | { status: 'ready'; data: T }
  | { status: 'error'; message: string }

type ReviewGroupKey = 'pending' | 'awaiting_validation' | 'history' | 'unknown'

/** 读取上限：后端一次最多返回这么多条，超出时文案要说明只显示最近记录。 */
const READ_LIMIT = 20

const SESSION_STATE_LABELS: Record<ReviewSessionState, string> = {
  prepared: '已准备',
  active: '进行中',
  completed: '已结束',
  abandoned: '已放弃',
}

/** `review_sessions.state` → 分组。表里没有的值一律进「状态未知」，不猜成待处理。 */
const SESSION_GROUP: Record<ReviewSessionState, ReviewGroupKey> = {
  prepared: 'pending',
  active: 'pending',
  completed: 'history',
  abandoned: 'history',
}

/** 旧队列 `review_tasks.status`（client 投影为 `legacyStatus`）→ 分组。 */
const LEGACY_GROUP: Record<LegacyReviewStatus, ReviewGroupKey> = {
  pending: 'pending',
  in_progress: 'pending',
  awaiting_validation: 'awaiting_validation',
  validated: 'history',
}

const GROUP_ORDER: ReviewGroupKey[] = ['pending', 'awaiting_validation', 'history', 'unknown']

const GROUP_COPY: Record<ReviewGroupKey, { title: string; basis: string }> = {
  pending: {
    title: '待处理',
    basis: '会话状态 prepared（已准备）/ active（进行中）；旧任务状态 pending（待开始）/ in_progress（复习中）。',
  },
  awaiting_validation: {
    title: '待验证',
    basis:
      '只来自旧复习队列的 awaiting_validation（等待再次验证）。新的复习会话没有这个状态：会话不记录任何验证结论。',
  },
  history: {
    title: '历史记录',
    basis:
      '会话状态 completed（已结束）/ abandoned（已放弃）；旧任务状态 validated（本轮验证通过）。这些都只是活动记录，不代表已经掌握。',
  },
  unknown: {
    title: '状态未知',
    basis: '状态值无法映射到已知业务状态，因此不归入任何待办，按原值列出，不做猜测。',
  },
}

function describeError(reason: unknown): string {
  return reason instanceof Error && reason.message ? reason.message : '读取失败，请稍后重试'
}

function sessionGroup(state: string): ReviewGroupKey {
  return (SESSION_GROUP as Record<string, ReviewGroupKey | undefined>)[state] ?? 'unknown'
}

function legacyGroup(status: string | undefined): ReviewGroupKey {
  return (LEGACY_GROUP as Record<string, ReviewGroupKey | undefined>)[status ?? ''] ?? 'unknown'
}

function sessionStateLabel(state: string): string {
  return (SESSION_STATE_LABELS as Record<string, string | undefined>)[state] ?? state
}

function legacyStatusLabel(status: string | undefined): string {
  if (!status) return '状态缺失'
  return (LEGACY_REVIEW_STATUS_LABELS as Record<string, string | undefined>)[status] ?? status
}

function legacyShapeLabel(shape: string | undefined): string | null {
  if (!shape) return null
  return (LEGACY_REVIEW_SHAPE_LABELS as Record<string, string | undefined>)[shape] ?? shape
}
/** 旧队列一条记录的显示标题：都取自已返回字段，没有就退回记录 id。 */
function legacyTitle(item: LegacyReviewItem): string {
  return item.documentTitle ?? item.questionStem ?? item.learningUnitTitle ?? item.reviewTaskId
}

type Bucket = { sessions: ReviewSession[]; legacy: LegacyReviewItem[] }

function emptyBuckets(): Record<ReviewGroupKey, Bucket> {
  return {
    pending: { sessions: [], legacy: [] },
    awaiting_validation: { sessions: [], legacy: [] },
    history: { sessions: [], legacy: [] },
    unknown: { sessions: [], legacy: [] },
  }
}

export function ReviewPage() {
  const [sessions, setSessions] = useState<Loaded<ReviewSession[]>>({ status: 'loading' })
  const [legacy, setLegacy] = useState<Loaded<LegacyReviewList>>({ status: 'loading' })
  const [reloadToken, setReloadToken] = useState(0)

  // 首屏状态就是 loading；重试时由 {@link retry} 显式复位，effect 里只发请求。
  useEffect(() => {
    let cancelled = false

    listReviewSessions({ limit: READ_LIMIT })
      .then((data) => {
        if (!cancelled) setSessions({ status: 'ready', data })
      })
      .catch((reason: unknown) => {
        if (!cancelled) setSessions({ status: 'error', message: describeError(reason) })
      })

    listLegacyReviewTasks({ limit: READ_LIMIT })
      .then((data) => {
        if (!cancelled) setLegacy({ status: 'ready', data })
      })
      .catch((reason: unknown) => {
        if (!cancelled) setLegacy({ status: 'error', message: describeError(reason) })
      })

    return () => {
      cancelled = true
    }
  }, [reloadToken])

  function retry() {
    setSessions({ status: 'loading' })
    setLegacy({ status: 'loading' })
    setReloadToken((token) => token + 1)
  }

  const sessionItems = sessions.status === 'ready' ? sessions.data : []
  const legacyItems = legacy.status === 'ready' ? legacy.data.items : []

  const buckets = emptyBuckets()
  for (const session of sessionItems) buckets[sessionGroup(session.state)].sessions.push(session)
  for (const item of legacyItems) buckets[legacyGroup(item.legacyStatus)].legacy.push(item)

  /** 两侧都读完才分组：一边还在读时给出的分组计数会被当成最终事实。 */
  const settled = sessions.status !== 'loading' && legacy.status !== 'loading'
  const nothingAtAll =
    sessions.status === 'ready' &&
    sessionItems.length === 0 &&
    legacy.status === 'ready' &&
    legacyItems.length === 0

  /** 空分组只在本轮真的读到了数据时才画（否则会把“没读到”画成 0）。 */
  const visibleGroups = settled
    ? GROUP_ORDER.filter((key) => {
        const bucket = buckets[key]
        const hasAny = bucket.sessions.length + bucket.legacy.length > 0
        if (hasAny) return true
        if (key === 'unknown') return false
        return !nothingAtAll
      })
    : []

  const legacyCounts: Record<ReviewGroupKey, number> = {
    pending: 0,
    awaiting_validation: 0,
    history: 0,
    unknown: 0,
  }
  for (const key of GROUP_ORDER) legacyCounts[key] = buckets[key].legacy.length
  const legacySummary = GROUP_ORDER.filter((key) => legacyCounts[key] > 0)
    .map((key) => `${GROUP_COPY[key].title} ${legacyCounts[key]} 条`)
    .join(' · ')

  return (
    <div className="space-y-5" data-testid="review-page">
      <section>
        <p className="text-sm font-medium text-[var(--primary-dark)]">复习</p>
        <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">复习</h1>
        <p className="mt-2 max-w-3xl text-sm leading-7 text-[var(--secondary)]">
          复习会话记录的是这次活动里问过什么、提示用了几次、你怎么回答。结束一次复习只表示活动结束，不代表已经掌握。
        </p>
      </section>

      {nothingAtAll ? (
        <section className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 text-sm text-[var(--secondary)] shadow-[0_14px_32px_rgba(17,24,39,0.04)]" data-testid="review-empty">
          <p className="font-semibold text-[var(--ink)]">还没有复习记录</p>
          <p className="mt-2">完成一次学习或作答后，相关复习会话与旧复习队列会出现在这里。</p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button asChild><Link to={WORKSPACE_PATH}>去学习</Link></Button>
            <Button asChild variant="ghost"><Link to="/weakness">打开旧复习队列</Link></Button>
            <Button asChild variant="ghost"><Link to="/notes">打开笔记</Link></Button>
          </div>
        </section>
      ) : null}

      {sessions.status === 'error' ? (
        <section
          role="alert"
          className="space-y-2 rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 text-sm text-[var(--secondary)] shadow-[0_14px_32px_rgba(17,24,39,0.04)]"
          data-testid="review-sessions-error"
        >
          <p className="font-medium text-[var(--error-text)]">读取复习会话失败：{sessions.message}</p>
          <p>这不代表没有复习记录；下面的分组只包含读取成功的旧复习队列记录。</p>
          <Button variant="secondary" onClick={retry}>重试</Button>
        </section>
      ) : null}

      {sessions.status === 'ready' && legacy.status === 'ready' && !nothingAtAll ? (
        <p className="text-xs text-[var(--secondary)]" data-testid="review-read-scope">
          本次读取最近 {sessionItems.length} 条复习会话与 {legacyItems.length} 条旧复习队列记录（各自上限 {READ_LIMIT} 条；超过上限时只显示最近的记录）。
        </p>
      ) : null}

      {visibleGroups.map((key) => {
        const bucket = buckets[key]
        const copy = GROUP_COPY[key]
        const total = bucket.sessions.length + bucket.legacy.length
        return (
          <section
            key={key}
            data-testid={`review-group-${key}`}
            className="space-y-3 rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]"
          >
            <div>
              <h2 className="text-base font-semibold text-[var(--ink)]">
                {copy.title}
                <span className="ml-2 text-sm font-normal text-[var(--secondary)]" data-testid={`review-group-${key}-count`}>
                  {total} 条
                </span>
              </h2>
              <p className="mt-1 text-xs leading-6 text-[var(--secondary)]">{copy.basis}</p>
            </div>

            {sessions.status === 'ready' ? (
              <div className="space-y-2 text-sm text-[var(--secondary)]">
                <h3 className="text-xs font-semibold text-[var(--ink)]">
                  复习会话 · {bucket.sessions.length} 条
                </h3>
                {bucket.sessions.length === 0 ? (
                  <p className="text-xs">没有处于该状态的复习会话。</p>
                ) : (
                  <ul className="divide-y divide-[var(--border)]" data-testid={`review-sessions-${key}`}>
                    {bucket.sessions.map((session) => (
                      <li key={session.id} className="flex flex-wrap items-baseline justify-between gap-2 py-2">
                        <span className="font-medium text-[var(--ink)]">{session.title ?? session.scopeKind}</span>
                        <span className="text-xs">
                          {sessionStateLabel(session.state)} · 修订 {session.revision}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ) : null}

            {legacy.status === 'ready' ? (
              <div className="space-y-2 text-sm text-[var(--secondary)]">
                <h3 className="text-xs font-semibold text-[var(--ink)]">
                  旧复习队列（兼容）· {bucket.legacy.length} 条
                </h3>
                {bucket.legacy.length === 0 ? (
                  <p className="text-xs">没有处于该状态的旧队列记录。</p>
                ) : (
                  <ul className="divide-y divide-[var(--border)]" data-testid={`review-legacy-${key}`}>
                    {bucket.legacy.map((item) => {
                      const shape = legacyShapeLabel(item.source)
                      return (
                        <li key={item.reviewTaskId} className="flex flex-wrap items-baseline justify-between gap-2 py-2">
                          <span className="min-w-0 truncate font-medium text-[var(--ink)]">{legacyTitle(item)}</span>
                          <span className="text-xs">
                            {legacyStatusLabel(item.legacyStatus)}
                            {shape ? ` · ${shape}` : ''}
                          </span>
                        </li>
                      )
                    })}
                  </ul>
                )}
              </div>
            ) : null}
          </section>
        )
      })}

      <section className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]">
        <h2 className="text-base font-semibold text-[var(--ink)]">旧复习队列（兼容）</h2>
        <div className="mt-3 space-y-3 text-sm text-[var(--secondary)]">
          {legacy.status === 'loading' ? <p role="status">正在读取旧复习队列…</p> : null}
          {legacy.status === 'error' ? (
            <div role="alert" className="space-y-2">
              <p className="font-medium text-[var(--error-text)]">读取旧复习队列失败：{legacy.message}</p>
              <p>旧复习队列使用独立接口，失败不影响上面的复习会话。</p>
              <Button variant="secondary" onClick={retry}>重试</Button>
            </div>
          ) : null}
          {legacy.status === 'ready' ? (
            legacyItems.length === 0 ? (
              <p>旧复习队列目前为空。完成学习工作台练习后，未掌握点会出现在这里。</p>
            ) : (
              <div className="space-y-2">
                <p data-testid="review-legacy-summary">
                  旧队列按状态计数（本次读取 {legacyItems.length} 条，上限 {READ_LIMIT} 条）：{legacySummary}。
                </p>
                <p className="text-xs">旧队列是只读投影，状态仍由旧服务拥有，本页不会改动任何复习状态。</p>
                <Button asChild variant="secondary"><Link to="/weakness">打开旧复习队列</Link></Button>
              </div>
            )
          ) : null}
        </div>
      </section>
    </div>
  )
}
