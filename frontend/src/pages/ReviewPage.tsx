import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { listLegacyReviewTasks, listReviewSessions, type LegacyReviewList, type ReviewSession } from '@/lib/clients/review'
import { WORKSPACE_PATH } from '@/lib/routes'

/**
 * 复习导航页。
 *
 * 两层事实分开，不叠加成“掌握度”：
 * - 新的复习会话（`/api/review-sessions`）只记录活动、提示与回答；
 * - 旧的 ReviewTask 队列（`/weakness*`）保持只读兼容入口。
 *
 * 会话内的提示、回答与结束动作归 W6 的复习视图；这里不复制那套交互，也不
 * 把“会话已结束”写成“已掌握”。
 */

type Loaded<T> =
  | { status: 'loading' }
  | { status: 'ready'; data: T }
  | { status: 'error'; message: string }

const SESSION_STATE_LABELS: Record<ReviewSession['state'], string> = {
  prepared: '已准备',
  active: '进行中',
  completed: '已结束',
  abandoned: '已放弃',
}

function describeError(reason: unknown): string {
  return reason instanceof Error && reason.message ? reason.message : '读取失败，请稍后重试'
}

export function ReviewPage() {
  const [sessions, setSessions] = useState<Loaded<ReviewSession[]>>({ status: 'loading' })
  const [legacy, setLegacy] = useState<Loaded<LegacyReviewList>>({ status: 'loading' })
  const [reloadToken, setReloadToken] = useState(0)

  // 首屏状态就是 loading；重试时由 {@link retry} 显式复位，effect 里只发请求。
  useEffect(() => {
    let cancelled = false

    listReviewSessions({ limit: 20 })
      .then((data) => {
        if (!cancelled) setSessions({ status: 'ready', data })
      })
      .catch((reason: unknown) => {
        if (!cancelled) setSessions({ status: 'error', message: describeError(reason) })
      })

    listLegacyReviewTasks({ limit: 20 })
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
  const legacyTotal = legacy.status === 'ready' ? legacy.data.items.length : 0
  const noSessions = sessions.status === 'ready' && sessions.data.length === 0
  const nothingAtAll = noSessions && legacy.status === 'ready' && legacyTotal === 0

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

      <section className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]">
        <h2 className="text-base font-semibold text-[var(--ink)]">复习会话</h2>
        <div className="mt-3 space-y-3 text-sm text-[var(--secondary)]">
          {sessions.status === 'loading' ? <p role="status">正在读取复习会话…</p> : null}
          {sessions.status === 'error' ? (
            <div role="alert" className="space-y-2">
              <p className="font-medium text-[var(--error-text)]">读取复习会话失败：{sessions.message}</p>
              <p>这不代表没有复习记录。</p>
              <Button variant="secondary" onClick={retry}>重试</Button>
            </div>
          ) : null}
          {noSessions ? <p>还没有新的复习会话。旧的未掌握点仍在旧复习队列里。</p> : null}
          {sessions.status === 'ready' && sessions.data.length > 0 ? (
            <ul className="divide-y divide-[var(--border)]" data-testid="review-sessions">
              {sessions.data.map((session) => (
                <li key={session.id} className="flex flex-wrap items-baseline justify-between gap-2 py-2">
                  <span className="font-medium text-[var(--ink)]">{session.title ?? session.scopeKind}</span>
                  <span className="text-xs">
                    {SESSION_STATE_LABELS[session.state]} · 修订 {session.revision}
                  </span>
                </li>
              ))}
            </ul>
          ) : null}
          <p className="text-xs">在复习视图里记录提示与回答；本页只读取已有会话。</p>
        </div>
      </section>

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
            legacyTotal === 0 ? (
              <p>旧复习队列目前为空。完成学习工作台练习后，未掌握点会出现在这里。</p>
            ) : (
              <div className="space-y-2">
                <p>旧队列中有 {legacyTotal} 条待处理记录（只读投影，状态由旧服务拥有）。</p>
                <Button asChild variant="secondary"><Link to="/weakness">打开旧复习队列</Link></Button>
              </div>
            )
          ) : null}
        </div>
      </section>
    </div>
  )
}
