/**
 * 作品笔记的轻量草稿求助与自述尝试（V4 A12）。
 *
 * 边界：
 * - 草稿正文仍归 `note_service`（append-only revision），本面板不存第二份正文；
 * - 局部求助只把用户选中的一步交给既有 Agent 会话（`agentSession.askDraftStep`），
 *   不带上整份草稿，也不在打开/保存笔记时自动调用模型；
 * - 独立尝试/看过提示后的尝试存入既有手动复习会话（`review_session_service`，
 *   scope 为 note）：`sourceType = user_report`，`hintUsed` 区分是否使用过提示；
 *   它不是 `answer_attempts`，不写正式 Evidence、不推进 FSRS 或排期；
 *   需要正式作答时仍走既有的作答所有者。
 */
import { useCallback, useEffect, useId, useRef, useState } from 'react'

import { agentSession } from '@/lib/agent/session-store'
import {
  activateReviewSession,
  createReviewSession,
  getReviewSession,
  listReviewSessions,
  recordReviewResponse,
  type ReviewSession,
} from '@/lib/clients/review'
import { draftStepSelectionError, type DraftStepSelectionOutcome } from '@/lib/notes/draft-step'
import { createOperationGate } from '@/lib/single-flight'

export const DRAFT_ATTEMPT_SESSION_TITLE = '草稿与作品尝试'

const DEFAULT_HINT_QUESTION =
  '只针对我选中的这一步，给我一个下一步思路提示，不要直接给出完整推导。'

type AttemptView = {
  id: string
  sessionId: string
  body: string
  sourceType: string
  hintUsed: boolean | null
  noteRevision: number | null
  occurredAt: string
}

type AttemptsLoad =
  | { status: 'loading' }
  | { status: 'ready'; items: AttemptView[] }
  | { status: 'error'; message: string }

type SaveState =
  | { status: 'idle' }
  | { status: 'saving' }
  | { status: 'saved'; hintUsed: boolean }
  | { status: 'error'; message: string }

type AttemptSource = 'independent' | 'after_hint'

type HintPreview = { quote: string; question: string }

function errorMessage(reason: unknown, fallback: string): string {
  return reason instanceof Error && reason.message ? reason.message : fallback
}

function mintDraftAttemptKey(): string {
  const cryptoApi = globalThis.crypto
  if (cryptoApi && typeof cryptoApi.randomUUID === 'function') {
    return `draft-attempt-${cryptoApi.randomUUID()}`
  }
  return `draft-attempt-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

function isDraftAttemptSession(session: ReviewSession, noteId: string): boolean {
  if (session.scopeKind !== 'note' || session.title !== DRAFT_ATTEMPT_SESSION_TITLE) return false
  const scope = session.scope as Record<string, unknown> | null
  return Boolean(scope && typeof scope === 'object' && scope.noteId === noteId)
}

function sessionNoteRevision(session: ReviewSession): number | null {
  const scope = session.scope as Record<string, unknown> | null
  return scope && typeof scope.noteRevision === 'number' ? scope.noteRevision : null
}

function attemptViews(session: ReviewSession, noteRevision: number | null): AttemptView[] {
  const responses = session.records?.responses ?? []
  return responses.map((response) => ({
    id: response.id,
    sessionId: session.id,
    body: response.body,
    sourceType: response.sourceType,
    hintUsed: response.hintUsed,
    noteRevision,
    occurredAt: response.occurredAt,
  }))
}

function attemptLabel(attempt: AttemptView): string {
  if (attempt.sourceType !== 'user_report') {
    return '尝试记录（非学习者自述）'
  }
  return attempt.hintUsed
    ? '自述尝试 · 看过提示后完成'
    : '自述尝试 · 未看提示独立完成'
}

type NoteDraftWorkPanelProps = {
  noteId: string
  noteRevision: number
  readSelectedStep: () => DraftStepSelectionOutcome
}

export function NoteDraftWorkPanel({
  noteId,
  noteRevision,
  readSelectedStep,
}: NoteDraftWorkPanelProps) {
  const radioName = useId()
  const [hintPreview, setHintPreview] = useState<HintPreview | null>(null)
  const [hintError, setHintError] = useState<string | null>(null)
  const [hintSending, setHintSending] = useState(false)
  const [hintSent, setHintSent] = useState(false)
  const [attemptBody, setAttemptBody] = useState('')
  const [attemptSource, setAttemptSource] = useState<AttemptSource>('independent')
  const [attemptsLoad, setAttemptsLoad] = useState<AttemptsLoad>({ status: 'loading' })
  const [reloadToken, setReloadToken] = useState(0)
  const [save, setSave] = useState<SaveState>({ status: 'idle' })
  const gateRef = useRef<ReturnType<typeof createOperationGate> | null>(null)
  if (gateRef.current === null) gateRef.current = createOperationGate(mintDraftAttemptKey)

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const listed = await listReviewSessions({ scopeKind: 'note', limit: 200 })
        const sessions = Array.isArray(listed) ? listed : []
        const matching = sessions
          .filter((session) => isDraftAttemptSession(session, noteId))
          .slice(0, 10)
        const detailed = await Promise.all(
          matching.map(async (session) => {
            const detail = await getReviewSession(session.id)
            return attemptViews(detail, sessionNoteRevision(detail))
          }),
        )
        if (cancelled) return
        const items = detailed.flat().sort((left, right) => {
          const delta = Date.parse(right.occurredAt) - Date.parse(left.occurredAt)
          if (Number.isFinite(delta) && delta !== 0) return delta
          return right.id.localeCompare(left.id)
        })
        setAttemptsLoad({ status: 'ready', items })
      } catch (reason) {
        if (!cancelled) {
          setAttemptsLoad({
            status: 'error',
            message: errorMessage(reason, '读取尝试记录失败'),
          })
        }
      }
    })()
    return () => {
      cancelled = true
    }
  }, [noteId, noteRevision, reloadToken])

  const startHint = useCallback(() => {
    setHintError(null)
    const outcome = readSelectedStep()
    const error = draftStepSelectionError(outcome)
    if (error || outcome.status !== 'selected') {
      setHintPreview(null)
      setHintError(error ?? '先在草稿正文里选中推导的一步（同一段内）。')
      return
    }
    setHintPreview({ quote: outcome.selection.quote, question: DEFAULT_HINT_QUESTION })
  }, [readSelectedStep])

  const sendHint = useCallback(async () => {
    if (!hintPreview || hintSending) return
    const quote = hintPreview.quote.trim()
    const question = hintPreview.question.trim()
    if (!quote || !question) {
      setHintError('请填写要问教练的话，并保留选中的一步。')
      return
    }
    setHintSending(true)
    setHintError(null)
    try {
      const result = await agentSession.askDraftStep(quote, question)
      if (!result.ok) {
        setHintError(result.message)
        return
      }
      setHintPreview(null)
      setHintSent(true)
      setAttemptSource('after_hint')
    } catch (reason) {
      setHintError(errorMessage(reason, '这次求助没有发送，请稍后再试。'))
    } finally {
      setHintSending(false)
    }
  }, [hintPreview, hintSending])

  const saveAttempt = useCallback(async () => {
    const body = attemptBody.trim()
    if (!body) {
      setSave({ status: 'error', message: '先写下这次尝试的内容。' })
      return
    }
    const hintUsed = attemptSource === 'after_hint'
    const intent = JSON.stringify([noteId, noteRevision, body, hintUsed])
    const gate = gateRef.current
    if (!gate || save.status === 'saving') return
    setSave({ status: 'saving' })
    try {
      await gate.run('draft-attempt-save', intent, async (attemptKey) => {
        const created = await createReviewSession({
          scopeKind: 'note',
          scope: { noteId, noteRevision },
          title: DRAFT_ATTEMPT_SESSION_TITLE,
          idempotencyKey: `${attemptKey}:session`,
        })
        let session = created.session
        if (session.state === 'prepared') {
          session = await activateReviewSession(session.id, session.revision)
        }
        if (session.state !== 'active') {
          throw new Error('这次尝试所属的会话已结束，请重新保存为新的尝试。')
        }
        await recordReviewResponse(session.id, {
          body,
          sourceType: 'user_report',
          hintUsed,
          dedupeKey: `${attemptKey}:response`,
        })
      })
      gate.retire('draft-attempt-save', intent)
      setSave({ status: 'saved', hintUsed })
      setAttemptBody('')
      setReloadToken((token) => token + 1)
    } catch (reason) {
      setSave({ status: 'error', message: errorMessage(reason, '保存尝试失败，请重试。') })
    }
  }, [attemptBody, attemptSource, noteId, noteRevision, save.status])

  const attempts = attemptsLoad.status === 'ready' ? attemptsLoad.items : []

  return (
    <section
      data-testid="draft-work-panel"
      className="max-h-72 shrink-0 space-y-2 overflow-y-auto border-t border-[var(--border)] bg-[var(--surface-soft)] px-4 py-3 text-xs text-[var(--secondary)]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="font-semibold text-[var(--ink)]">草稿求助与尝试</p>
          <p>草稿保存在本机；只有你确认选中的一步会发给教练。</p>
        </div>
        <button
          type="button"
          data-testid="draft-hint-start"
          onClick={startHint}
          className="rounded-xl border border-[var(--border)] px-3 py-1.5 font-semibold text-[var(--ink)]"
        >
          对选中的一步求提示
        </button>
      </div>

      {hintError ? (
        <p role="alert" data-testid="draft-hint-error" className="text-[var(--error-text)]">
          {hintError}
        </p>
      ) : null}

      {hintSent && !hintPreview ? (
        <p role="status" data-testid="draft-hint-sent">
          求助已发送给教练；这里只发送了选中的一步。之后可以记录自己的尝试（自述）。
        </p>
      ) : null}

      {hintPreview ? (
        <div
          data-testid="draft-hint-preview"
          className="space-y-2 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] p-3"
        >
          <p>将只把下面这段发送给教练（不发送整份草稿）：</p>
          <pre
            data-testid="draft-hint-quote"
            className="max-h-24 overflow-auto whitespace-pre-wrap rounded bg-[var(--surface-soft)] p-2 font-mono text-[var(--ink)]"
          >
            {hintPreview.quote}
          </pre>
          <label className="block space-y-1">
            <span>要问教练的话</span>
            <textarea
              data-testid="draft-hint-question"
              aria-label="要求提示的问题"
              value={hintPreview.question}
              onChange={(event) =>
                setHintPreview((current) =>
                  current ? { ...current, question: event.target.value } : current,
                )
              }
              rows={2}
              className="w-full rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-[var(--ink)]"
            />
          </label>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              data-testid="draft-hint-send"
              onClick={() => void sendHint()}
              disabled={hintSending || !hintPreview.question.trim()}
              className="rounded-xl bg-[var(--primary)] px-3 py-1.5 font-semibold text-[var(--on-primary)] disabled:opacity-40"
            >
              {hintSending ? '发送中…' : '发送给教练'}
            </button>
            <button
              type="button"
              data-testid="draft-hint-cancel"
              onClick={() => {
                setHintPreview(null)
                setHintError(null)
              }}
              disabled={hintSending}
              className="rounded-xl border border-[var(--border)] px-3 py-1.5 font-semibold"
            >
              取消
            </button>
          </div>
        </div>
      ) : null}

      <div className="space-y-1 border-t border-[var(--border-soft)] pt-2">
        <p className="font-semibold text-[var(--ink)]">我的尝试（学习者自述）</p>
        {attemptsLoad.status === 'loading' ? <p role="status">正在读取尝试记录…</p> : null}
        {attemptsLoad.status === 'error' ? (
          <p role="alert" data-testid="draft-attempt-load-error">
            读取尝试记录失败：{attemptsLoad.message}
          </p>
        ) : null}
        {attemptsLoad.status === 'ready' && attempts.length === 0 ? (
          <p data-testid="draft-attempt-empty">还没有保存的尝试。</p>
        ) : null}
        {attempts.length > 0 ? (
          <ul data-testid="draft-attempt-list" className="space-y-2">
            {attempts.map((attempt) => (
              <li
                key={attempt.id}
                data-testid="draft-attempt-item"
                data-source-type={attempt.sourceType}
                data-hint-used={String(attempt.hintUsed === true)}
              >
                <p className="font-medium text-[var(--ink)]">{attemptLabel(attempt)}</p>
                <p className="whitespace-pre-wrap">{attempt.body}</p>
                <p>
                  来源：学习者自述，不是系统判定；不写正式证据、不推进排期
                  {attempt.noteRevision !== null ? ` · 草稿修订 ${attempt.noteRevision}` : ''}。
                </p>
              </li>
            ))}
          </ul>
        ) : null}
      </div>

      <div className="space-y-2 border-t border-[var(--border-soft)] pt-2">
        <label className="block space-y-1">
          <span>写下这次尝试（只作为自述保存，不冒充系统判定）</span>
          <textarea
            data-testid="draft-attempt-body"
            aria-label="我的尝试（自述）"
            value={attemptBody}
            onChange={(event) => setAttemptBody(event.target.value)}
            rows={3}
            className="w-full rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-[var(--ink)]"
          />
        </label>
        <fieldset className="flex flex-wrap items-center gap-3">
          <legend className="sr-only">这次尝试的来源（自述）</legend>
          <label className="flex items-center gap-1">
            <input
              type="radio"
              name={radioName}
              data-testid="draft-attempt-source-independent"
              checked={attemptSource === 'independent'}
              onChange={() => setAttemptSource('independent')}
            />
            未看提示，独立完成
          </label>
          <label className="flex items-center gap-1">
            <input
              type="radio"
              name={radioName}
              data-testid="draft-attempt-source-after-hint"
              checked={attemptSource === 'after_hint'}
              onChange={() => setAttemptSource('after_hint')}
            />
            看过提示后完成
          </label>
        </fieldset>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-testid="draft-attempt-save"
            onClick={() => void saveAttempt()}
            disabled={save.status === 'saving' || !attemptBody.trim()}
            className="rounded-xl bg-[var(--primary)] px-3 py-1.5 font-semibold text-[var(--on-primary)] disabled:opacity-40"
          >
            {save.status === 'saving' ? '保存中…' : '保存尝试（自述）'}
          </button>
          {save.status === 'saved' ? (
            <p role="status" data-testid="draft-attempt-saved">
              已保存为自述尝试：{save.hintUsed ? '看过提示后完成' : '未看提示独立完成'}；
              不是系统判定，不写正式证据、不推进排期。
            </p>
          ) : null}
          {save.status === 'error' ? (
            <p role="alert" data-testid="draft-attempt-error" className="text-[var(--error-text)]">
              保存失败：{save.message}
            </p>
          ) : null}
        </div>
      </div>
    </section>
  )
}
