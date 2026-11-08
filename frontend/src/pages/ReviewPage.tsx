import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

import { ReviewWorkspace } from '@/components/review/ReviewWorkspace'
import { Button } from '@/components/ui/button'
import {
  getReviewSession,
  listReviewSchedules,
  listReviewSessions,
  type ReviewSchedule,
  type ReviewSession,
} from '@/lib/clients/review'
import { getConfigStatus } from '@/lib/desktop-config-api'
import { readClock } from '@/lib/local-date'
import { dueDateLabel, scopeLabel } from '@/lib/review/review-facts'
import { REVIEW_SESSION_STATE_LABELS } from '@/lib/review/review-labels'
import { WORKSPACE_PATH } from '@/lib/routes'

/**
 * 复习页 = A 的「可作答复习工作区」，数据全部来自新复习会话
 * （`/api/review-sessions`）与排期（`/api/review-schedules`）。
 *
 * 边界：
 * - **只用新会话形态**：不读写旧 `ReviewTask` 状态机；`/weakness` 只留一个入口链接。
 * - 会话只有 `prepared` / `active` 才接受提示与作答（后端 `_require_editable`），
 *   所以「可作答工作集」就是这两个状态；`completed` / `abandoned` 不会被画成待办。
 * - 没有可作答会话时是明确空态 + 真实入口，**不显示示例题目**：题目来自
 *   `review_prompts` 的真实记录，本页不自己造题。
 * - 读不到会话 / 排期 / 模型配置时各自显式报错，不把「没读到」画成「0 条」。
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

function describeError(reason: unknown): string {
  return reason instanceof Error && reason.message ? reason.message : '读取失败，请稍后重试'
}

export function ReviewPage() {
  const clock = useMemo(() => readClock(), [])
  const [sessions, setSessions] = useState<Loaded<ReviewSession[]>>({ status: 'loading' })
  const [schedules, setSchedules] = useState<Loaded<ReviewSchedule[]>>({ status: 'loading' })
  const [readiness, setReadiness] = useState<Readiness>({ status: 'loading' })
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detailRecord, setDetailRecord] = useState<DetailRecord | null>(null)
  const [reloadToken, setReloadToken] = useState(0)
  const [detailToken, setDetailToken] = useState(0)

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

  /** 可作答工作集：只有 prepared / active 接受写入，其它状态不是待办。 */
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
   * 选中的会话失效（被删/状态变化）时退回第一条可作答会话——在渲染期推导，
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

  const scheduleList = schedules.status === 'ready' ? schedules.data : []
  const sessionById = useMemo(() => {
    const map = new Map<string, ReviewSession>()
    if (sessions.status === 'ready') {
      for (const session of sessions.data) map.set(session.id, session)
    }
    return map
  }, [sessions])

  function scheduleFor(sessionId: string): ReviewSchedule | null {
    return scheduleList.find((schedule) => schedule.sessionId === sessionId) ?? null
  }

  function scheduleLabel(schedule: ReviewSchedule): string {
    const due = dueDateLabel(schedule.dueAt, clock.todayLocalDate)
    return due ? `${due.date}（${due.relative}）` : '后端没有给出具体日期'
  }

  const nothingEditable = sessions.status === 'ready' && editable.length === 0

  return (
    <div className="space-y-5" data-testid="review-page">
      <section>
        <p className="text-sm font-medium text-[var(--primary-dark)]">复习</p>
        <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">复习</h1>
        <p className="mt-2 max-w-3xl text-sm leading-7 text-[var(--secondary)]">
          复习会话记录的是这次活动里问过什么、提示用了几次、你怎么回答。作答、提示、反馈都会写入后端；
          结束一次复习只表示活动结束，不代表已经掌握。
        </p>
        <p className="mt-2 text-xs text-[var(--secondary)]" data-testid="review-summary">
          {sessions.status === 'loading'
            ? '正在读取复习会话…'
            : sessions.status === 'error'
              ? '复习会话读取失败，可作答会话数量未知。'
              : `可作答会话 ${editable.length} 个（状态为已准备 / 进行中；本次读取上限 ${READ_LIMIT} 条）。`}
        </p>
      </section>

      {readiness.status === 'unconfigured' ? (
        <section
          role="alert"
          className="space-y-2 rounded-[28px] border border-[var(--border)] bg-white px-5 py-4 text-sm text-[var(--secondary)] shadow-[0_14px_32px_rgba(17,24,39,0.04)]"
          data-testid="review-unconfigured"
        >
          <p className="font-semibold text-[var(--ink)]">尚未配置模型：模型相关动作已禁用</p>
          <p>
            「换一种考法」与模型判定需要模型生成内容，本页没有可用接口，因此保持禁用。
            作答、分级提示与记录都是本地事实，不依赖模型，可以照常使用。
          </p>
          <Button asChild variant="secondary"><Link to="/settings">去设置配置模型</Link></Button>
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
          className="space-y-2 rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 text-sm text-[var(--secondary)] shadow-[0_14px_32px_rgba(17,24,39,0.04)]"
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
          className="space-y-2 rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 text-sm text-[var(--secondary)] shadow-[0_14px_32px_rgba(17,24,39,0.04)]"
          data-testid="review-schedules-error"
        >
          <p className="font-medium text-[var(--error-text)]">读取复习排期失败：{schedules.message}</p>
          <p>作答与提示不受影响；这里不会显示任何「下次复习日期」。</p>
          <Button variant="secondary" onClick={retry}>重试</Button>
        </section>
      ) : null}

      {nothingEditable ? (
        <section
          className="space-y-3 rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 text-sm text-[var(--secondary)] shadow-[0_14px_32px_rgba(17,24,39,0.04)]"
          data-testid="review-empty"
        >
          <h2 className="text-base font-semibold text-[var(--ink)]">今天没有到期复习</h2>
          <p>
            没有处于「已准备 / 进行中」的复习会话。题目只来自后端已记录的会话，
            本页不会显示示例题，也不会替你把已结束的会话重新打开。
          </p>

          {schedules.status === 'ready' && scheduleList.length > 0 ? (
            <div className="space-y-1" data-testid="review-upcoming">
              <p className="text-xs font-semibold text-[var(--ink)]">已记录的下次复习排期</p>
              <ul className="space-y-1 text-xs">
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
                    <li key={schedule.id} className="flex flex-wrap justify-between gap-2">
                      <span className="min-w-0 truncate text-[var(--ink)]">{title}</span>
                      <span>{scheduleLabel(schedule)}</span>
                    </li>
                  )
                })}
              </ul>
            </div>
          ) : null}

          <div className="flex flex-wrap gap-2 pt-1">
            <Button asChild><Link to="/upload">去资料页创建复习</Link></Button>
            <Button asChild variant="ghost"><Link to={WORKSPACE_PATH}>去学习</Link></Button>
            <Button asChild variant="ghost"><Link to="/weakness">打开旧复习队列</Link></Button>
            <Button asChild variant="ghost"><Link to="/notes">打开笔记</Link></Button>
          </div>
        </section>
      ) : null}

      {editable.length > 0 ? (
        <section
          className="space-y-2 rounded-[28px] border border-[var(--border)] bg-white px-5 py-4 shadow-[0_14px_32px_rgba(17,24,39,0.04)]"
          aria-label="可作答的复习会话"
        >
          <h2 className="text-sm font-semibold text-[var(--ink)]">
            可作答会话（{editable.length}）
          </h2>
          <ul className="flex flex-wrap gap-2" data-testid="review-session-list">
            {editable.map((session) => {
              const schedule = scheduleFor(session.id)
              return (
                <li key={session.id}>
                  <button
                    type="button"
                    aria-pressed={session.id === selectedSessionId}
                    onClick={() => setSelectedId(session.id)}
                    className={`rounded-xl border px-3 py-2 text-left text-xs transition-colors ${
                      session.id === selectedSessionId
                        ? 'border-[var(--primary)] bg-[var(--state-hover)] text-[var(--ink)]'
                        : 'border-[var(--border)] text-[var(--secondary)] hover:bg-[var(--state-hover)]'
                    }`}
                  >
                    <span className="block font-medium text-[var(--ink)]">{scopeLabel(session)}</span>
                    <span className="mt-0.5 block">
                      {REVIEW_SESSION_STATE_LABELS[session.state]}
                      {schedule ? ` · 下次 ${scheduleLabel(schedule)}` : ' · 尚未安排下次复习'}
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        </section>
      ) : null}

      {selectedSessionId === null ? null : detail.status === 'loading' ? (
        <p role="status" className="text-sm text-[var(--secondary)]" data-testid="review-detail-loading">
          正在读取所选会话的题目与记录…
        </p>
      ) : detail.status === 'error' ? (
        <section
          role="alert"
          className="space-y-2 rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 text-sm text-[var(--secondary)] shadow-[0_14px_32px_rgba(17,24,39,0.04)]"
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

      <section className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-4 text-sm text-[var(--secondary)] shadow-[0_14px_32px_rgba(17,24,39,0.04)]">
        <h2 className="text-base font-semibold text-[var(--ink)]">旧复习队列（兼容）</h2>
        <p className="mt-2">
          旧队列仍由既有服务拥有状态（ReviewTask / Recall），本页不读取也不修改它，只保留入口。
        </p>
        <div className="mt-3">
          <Button asChild variant="secondary"><Link to="/weakness">打开旧复习队列</Link></Button>
        </div>
      </section>
    </div>
  )
}
