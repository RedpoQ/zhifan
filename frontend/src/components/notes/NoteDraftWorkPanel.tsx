/**
 * 作品笔记的轻量草稿求助与自述尝试（V4 A12）。
 *
 * 边界：
 * - 草稿正文仍归 `note_service`（append-only revision），本面板不存第二份正文；
 * - 局部求助只把用户选中的一步交给既有 Agent 会话（`agentSession.askDraftStep`），
 *   不带上整份草稿，也不在打开/保存笔记时自动调用模型；请求走一个隔离的干净对话，
 *   不接管面板当前对话/线程，回复/错误/停止入口经 `agentSession` 的独立提示通道回到本面板；
 * - 独立尝试/看过提示后的尝试存入既有手动复习会话（`review_session_service`，
 *   scope 为 note）：`sourceType = user_report`，`hintUsed` 区分是否使用过提示；
 *   它不是 `answer_attempts`，不写正式 Evidence、不推进 FSRS 或排期，并立即用既有的
 *   `completed` 关闭语义收尾，不留在「进行中的复习」投影或今日复习窗口里；
 *   需要正式作答时仍走既有的作答所有者。
 */
import { useCallback, useEffect, useId, useRef, useState, useSyncExternalStore } from 'react'

import { agentSession } from '@/lib/agent/session-store'
import {
  activateReviewSession,
  closeReviewSession,
  createReviewSession,
  getReviewSession,
  listReviewSessions,
  recordReviewResponse,
  type ReviewSession,
} from '@/lib/clients/review'
import { draftStepSelectionError, type DraftStepSelectionOutcome } from '@/lib/notes/draft-step'
import { createOperationGate } from '@/lib/single-flight'

export const DRAFT_ATTEMPT_SESSION_TITLE = '草稿与作品尝试'

/** 复习会话列表的接口上限（`limit` 最大 200）：达到它就说明窗口可能被截断。 */
const REVIEW_LIST_LIMIT = 200
/** 同一篇笔记最多展开的尝试会话数；超过时只列最近这些，并说明可能还有更早的。 */
const MAX_ATTEMPT_SESSIONS = 10
/** 「这篇笔记本轮/此前求过提示」的本地事实：重挂载后不能把看过提示的尝试默认成独立完成。 */
const HINT_REQUESTED_STORAGE_PREFIX = 'zhifan.draft-hint-requested:v1:'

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
  | {
      status: 'ready'
      items: AttemptView[]
      /** 窗口满员（响应条数达到 `limit`）：不能断言「没有更早的尝试」。 */
      windowTruncated: boolean
      /** 本笔记匹配的会话超过展开上限：列表只含最近这些。 */
      truncated: boolean
    }
  | { status: 'error'; message: string }

type SaveState =
  | { status: 'idle' }
  | { status: 'saving' }
  | { status: 'saved'; hintUsed: boolean }
  | { status: 'close_pending'; hintUsed: boolean; message: string }
  | { status: 'error'; message: string }

type AttemptSaveOutcome =
  | { kind: 'saved' }
  | { kind: 'close_pending'; message: string }

type AttemptSource = 'independent' | 'after_hint'

type HintPreview = {
  quote: string
  question: string
  noteRevision: number
  expectedResult: string
  actualResult: string
}

function formatAttemptBody(
  attempt: string,
  expectedResult: string,
  actualResult: string,
): string {
  const lines = [`尝试：${attempt}`]
  if (expectedResult) lines.push(`预期结果：${expectedResult}`)
  if (actualResult) lines.push(`实际结果：${actualResult}`)
  return lines.join('\n')
}

function errorMessage(reason: unknown, fallback: string): string {
  return reason instanceof Error && reason.message ? reason.message : fallback
}

/**
 * 放弃一条本次刚建出、还没记录回答的尝试会话。
 *
 * close 的响应可能丢失或 revision 已变化：读会话事实后再按实际 revision 收尾，
 * 不让 prepared/active 的草稿尝试会话留在「进行中的复习」里。
 */
async function abandonAttemptSession(session: ReviewSession): Promise<boolean> {
  try {
    await closeReviewSession(session.id, session.revision, 'abandoned')
    return true
  } catch {
    try {
      const fresh = await getReviewSession(session.id)
      if (fresh.state === 'abandoned' || fresh.state === 'completed') return true
      if (fresh.state !== 'prepared' && fresh.state !== 'active') return true
      await closeReviewSession(fresh.id, fresh.revision, 'abandoned')
      return true
    } catch {
      return false
    }
  }
}

/**
 * 用既有完成语义收尾一条已记录回答的自述尝试会话。
 *
 * 关闭响应丢失时先读回会话事实（可能其实已 completed）；若还是 active/prepared，
 * 重试 completed，仍失败则退到 abandoned 收尾，避免已保存的尝试留在进行中复习。
 */
async function closeAttemptSession(session: ReviewSession): Promise<boolean> {
  try {
    await closeReviewSession(session.id, session.revision, 'completed')
    return true
  } catch {
    try {
      const fresh = await getReviewSession(session.id)
      if (fresh.state === 'completed' || fresh.state === 'abandoned') return true
      if (fresh.state !== 'prepared' && fresh.state !== 'active') return true
      try {
        await closeReviewSession(fresh.id, fresh.revision, 'completed')
        return true
      } catch {
        try {
          await closeReviewSession(fresh.id, fresh.revision, 'abandoned')
          return true
        } catch {
          return false
        }
      }
    } catch {
      return false
    }
  }
}

function mintDraftAttemptKey(): string {
  const cryptoApi = globalThis.crypto
  if (cryptoApi && typeof cryptoApi.randomUUID === 'function') {
    return `draft-attempt-${cryptoApi.randomUUID()}`
  }
  return `draft-attempt-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

function readHintRequested(noteId: string): boolean {
  try {
    return (
      globalThis.localStorage?.getItem(`${HINT_REQUESTED_STORAGE_PREFIX}${noteId}`) === 'true'
    )
  } catch {
    return false
  }
}

function markHintRequested(noteId: string): void {
  try {
    globalThis.localStorage?.setItem(`${HINT_REQUESTED_STORAGE_PREFIX}${noteId}`, 'true')
  } catch {
    // 存储不可用时，这次挂载仍保持 after_hint 默认；不假装已经持久化。
  }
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
  const [preview, setPreview] = useState<HintPreview | null>(null)
  const hintPreview = preview?.noteRevision === noteRevision ? preview : null
  const [hintError, setHintError] = useState<string | null>(null)
  const [hintSending, setHintSending] = useState(false)
  const [hintStopping, setHintStopping] = useState(false)
  const hint = useSyncExternalStore(
    agentSession.subscribeDraftHint,
    agentSession.getDraftHint,
  )
  // 只展示属于这篇笔记的提示状态：别条笔记发起的隔离运行不在本面板冒充自己的结果。
  const ownHint = hint.status !== 'idle' && hint.noteId === noteId ? hint : null
  const hintBusy =
    hint.status === 'sending' || hint.status === 'running' || hint.status === 'reading'
  const [attemptBody, setAttemptBody] = useState('')
  const [attemptExpected, setAttemptExpected] = useState('')
  const [attemptActual, setAttemptActual] = useState('')
  const [attemptSource, setAttemptSource] = useState<AttemptSource>(() =>
    readHintRequested(noteId) ? 'after_hint' : 'independent',
  )
  // 用户显式改过来源后，异步读回的历史尝试不得再把默认值覆盖回去。
  const sourceChosenRef = useRef(false)
  const [attemptsLoad, setAttemptsLoad] = useState<AttemptsLoad>({ status: 'loading' })
  const [reloadToken, setReloadToken] = useState(0)
  const [save, setSave] = useState<SaveState>({ status: 'idle' })
  const gateRef = useRef<ReturnType<typeof createOperationGate> | null>(null)
  if (gateRef.current === null) gateRef.current = createOperationGate(mintDraftAttemptKey)

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const listed = await listReviewSessions({ scopeKind: 'note', limit: REVIEW_LIST_LIMIT })
        const sessions = Array.isArray(listed) ? listed : []
        const windowTruncated = sessions.length >= REVIEW_LIST_LIMIT
        const forNote = sessions.filter((session) => isDraftAttemptSession(session, noteId))
        const matching = forNote.slice(0, MAX_ATTEMPT_SESSIONS)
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
        setAttemptsLoad({
          status: 'ready',
          items,
          windowTruncated,
          truncated: forNote.length > MAX_ATTEMPT_SESSIONS,
        })
        // 已保存的尝试里有看过提示的记录：默认来源不能再说成「独立完成」。
        if (!sourceChosenRef.current && items.some((item) => item.hintUsed === true)) {
          markHintRequested(noteId)
          setAttemptSource('after_hint')
        }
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
      setPreview(null)
      setHintError(error ?? '先在草稿正文里选中推导的一步（同一段内）。')
      return
    }
    setPreview({
      quote: outcome.selection.quote,
      question: preview?.quote === outcome.selection.quote ? preview.question : DEFAULT_HINT_QUESTION,
      noteRevision,
      expectedResult: attemptExpected.trim(),
      actualResult: attemptActual.trim(),
    })
  }, [attemptActual, attemptExpected, noteRevision, preview, readSelectedStep])

  const sendHint = useCallback(async () => {
    if (!hintPreview || hintSending || hintBusy) return
    const quote = hintPreview.quote.trim()
    const question = hintPreview.question.trim()
    if (!quote || !question) {
      setHintError('请填写要问教练的话，并保留选中的一步。')
      return
    }
    setHintSending(true)
    setHintError(null)
    try {
      const result = await agentSession.askDraftStep({
        noteId,
        noteRevision: hintPreview.noteRevision,
        stepText: quote,
        question,
        ...(hintPreview.expectedResult ? { expectedResult: hintPreview.expectedResult } : {}),
        ...(hintPreview.actualResult ? { actualResult: hintPreview.actualResult } : {}),
      })
      if (!result.ok) {
        const current = agentSession.getDraftHint()
        const reportedOnHint =
          (current.status === 'stopped' || current.status === 'failed') &&
          current.noteId === noteId
        if (!reportedOnHint) setHintError(result.message)
        return
      }
      setPreview((current) => current === hintPreview ? null : current)
      // 求过提示是已发生的事实：重开笔记后默认仍是「看过提示后完成」，
      // 想记成独立完成需要用户显式改选。
      markHintRequested(noteId)
      sourceChosenRef.current = false
      setAttemptSource('after_hint')
    } catch (reason) {
      setHintError(errorMessage(reason, '这次求助没有发送，请稍后再试。'))
    } finally {
      setHintSending(false)
    }
  }, [hintPreview, hintSending, hintBusy, noteId])

  const stopHint = useCallback(async () => {
    if (hintStopping) return
    setHintStopping(true)
    setHintError(null)
    try {
      const result = await agentSession.stopDraftHint()
      if (!result.ok) setHintError(result.message)
    } catch (reason) {
      setHintError(errorMessage(reason, '停止请求没有完成，请再试一次。'))
    } finally {
      setHintStopping(false)
    }
  }, [hintStopping])

  const saveAttempt = useCallback(async () => {
    const body = attemptBody.trim()
    if (!body) {
      setSave({ status: 'error', message: '先写下这次尝试的内容。' })
      return
    }
    const expected = attemptExpected.trim()
    const actual = attemptActual.trim()
    const savedBody = formatAttemptBody(body, expected, actual)
    const hintUsed = attemptSource === 'after_hint'
    const intent = JSON.stringify([
      noteId,
      noteRevision,
      body,
      expected,
      actual,
      hintUsed,
    ])
    const gate = gateRef.current
    if (!gate || save.status === 'saving') return
    setSave({ status: 'saving' })
    let abandoned = false
    try {
      const outcome = await gate.run(
        'draft-attempt-save',
        intent,
        async (attemptKey): Promise<AttemptSaveOutcome> => {
          let createdSession: ReviewSession | null = null
          let responseRecorded = false
          try {
            const created = await createReviewSession({
              scopeKind: 'note',
              scope: { noteId, noteRevision },
              title: DRAFT_ATTEMPT_SESSION_TITLE,
              idempotencyKey: `${attemptKey}:session`,
            })
            let session = created.session
            createdSession = session
            if (session.state === 'prepared') {
              session = await activateReviewSession(session.id, session.revision)
              createdSession = session
            }
            // 已完成（上次记录并收尾成功，只是响应没回到本端）：幂等重放直接成功，
            // 不再写第二条回答，也不再发第二次 close。
            if (session.state === 'completed') return { kind: 'saved' }
            if (session.state !== 'active') {
              throw new Error('这次尝试所属的会话已结束，请重新保存为新的尝试。')
            }
            try {
              await recordReviewResponse(session.id, {
                body: savedBody,
                sourceType: 'user_report',
                hintUsed,
                dedupeKey: `${attemptKey}:response`,
              })
              responseRecorded = true
            } catch (reason) {
              // 回答可能已经落盘但回执丢失：先读会话事实，不把已保存回答当失败，
              // 也不把 active 会话丢下不管。
              const fresh = await getReviewSession(session.id).catch(() => null)
              if (fresh && (fresh.records?.responses.length ?? 0) > 0) {
                responseRecorded = true
                session = fresh
              } else {
                throw reason
              }
            }
            // 用既有「完成」语义收尾：自述尝试不是待复习任务，不能留在 active 状态
            // 进入今日复习/笔记投影，也不能挤占真实待复习会话的窗口。
            const closed = await closeAttemptSession(session)
            if (!closed) {
              return { kind: 'close_pending', message: '会话收尾请求没有送达' }
            }
            return { kind: 'saved' }
          } catch (reason) {
            if (!responseRecorded && createdSession) {
              abandoned = await abandonAttemptSession(createdSession)
            }
            throw reason
          }
        },
      )
      if (outcome.kind === 'close_pending') {
        // 保留同一幂等键：再点保存只重放同一会话并补收尾，不重复记录回答。
        setSave({ status: 'close_pending', hintUsed, message: outcome.message })
        return
      }
      gate.retire('draft-attempt-save', intent)
      setSave({ status: 'saved', hintUsed })
      setAttemptBody('')
      setAttemptExpected('')
      setAttemptActual('')
      setReloadToken((token) => token + 1)
    } catch (reason) {
      // 已把废弃会话收尾时，下一次重试需要新键重新建一条可保存的会话；
      // 清理本身没送达时保留原键，让幂等重放先接管同一条会话。
      if (abandoned) gate.retire('draft-attempt-save', intent)
      setSave({ status: 'error', message: errorMessage(reason, '保存尝试失败，请重试。') })
    }
  }, [attemptActual, attemptBody, attemptExpected, attemptSource, noteId, noteRevision, save.status])

  const attempts = attemptsLoad.status === 'ready' ? attemptsLoad.items : []
  const attemptsMayHaveOlder =
    attemptsLoad.status === 'ready' && (attemptsLoad.windowTruncated || attemptsLoad.truncated)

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

      {ownHint?.status === 'sending' || ownHint?.status === 'reading' ? (
        <div className="flex flex-wrap items-center justify-between gap-2">
          {ownHint.status === 'reading' ? (
            <p role="status" data-testid="draft-hint-reading">教练已完成，正在取回提示…</p>
          ) : (
            <p role="status" data-testid="draft-hint-sending">正在把选中的一步发送给教练…</p>
          )}
          <button
            type="button"
            data-testid="draft-hint-stop"
            onClick={() => void stopHint()}
            disabled={hintStopping}
            className="rounded-xl border border-[var(--border)] px-3 py-1.5 font-semibold"
          >
            {hintStopping ? '正在停止…' : '停止'}
          </button>
        </div>
      ) : null}

      {ownHint &&
      (ownHint.status === 'running' ||
        ownHint.status === 'reading' ||
        ownHint.status === 'reply') ? (
        <p role="status" data-testid="draft-hint-sent">
          求助已发送给教练；这里只发送了选中的一步。之后可以记录自己的尝试（自述）。
        </p>
      ) : null}

      {ownHint?.status === 'running' ? (
        <div
          data-testid="draft-hint-running"
          className="space-y-1 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] p-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p role="status">教练正在生成提示…</p>
            <button
              type="button"
              data-testid="draft-hint-stop"
              onClick={() => void stopHint()}
              disabled={hintStopping}
              className="rounded-xl border border-[var(--border)] px-3 py-1.5 font-semibold"
            >
              {hintStopping ? '正在停止…' : '停止'}
            </button>
          </div>
          {ownHint.text ? (
            <p data-testid="draft-hint-text" className="whitespace-pre-wrap">
              {ownHint.text}
            </p>
          ) : null}
          {ownHint.pollError ? (
            <p role="status" data-testid="draft-hint-poll-error">
              暂时读不到提示运行状态：{ownHint.pollError}（仍在重试）
            </p>
          ) : null}
        </div>
      ) : null}

      {ownHint?.status === 'reply' ? (
        <div
          data-testid="draft-hint-reply"
          data-note-revision={ownHint.noteRevision ?? ''}
          className="space-y-1 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] p-3"
        >
          <p className="font-semibold text-[var(--ink)]">
            教练的提示（只针对你选中的这一步
            {ownHint.noteRevision !== undefined
              ? ` · 对应草稿修订 ${ownHint.noteRevision}`
              : ''}
            ）
          </p>
          {ownHint.noteRevision !== undefined && ownHint.noteRevision !== noteRevision ? (
            <p role="status" data-testid="draft-hint-version-mismatch">
              这条反馈对应草稿修订 {ownHint.noteRevision}，不是当前修订 {noteRevision}。
            </p>
          ) : null}
          <p className="whitespace-pre-wrap text-[var(--ink)]">{ownHint.text}</p>
        </div>
      ) : null}

      {ownHint?.status === 'stopped' ? (
        <p role="status" data-testid="draft-hint-stopped">
          这次求助已停止，没有取回提示。
        </p>
      ) : null}

      {ownHint?.status === 'failed' ? (
        <p role="alert" data-testid="draft-hint-run-error" className="text-[var(--error-text)]">
          {ownHint.message}
        </p>
      ) : null}

      {hintPreview ? (
        <div
          data-testid="draft-hint-preview"
          className="space-y-2 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] p-3"
        >
          <p data-testid="draft-hint-version">
            将只把下面这些发送给教练（对应草稿修订 {hintPreview.noteRevision}，不发送整份草稿）：
          </p>
          <pre
            data-testid="draft-hint-quote"
            className="max-h-24 overflow-auto whitespace-pre-wrap rounded bg-[var(--surface-soft)] p-2 font-mono text-[var(--ink)]"
          >
            {hintPreview.quote}
          </pre>
          {hintPreview.expectedResult ? (
            <p data-testid="draft-hint-preview-expected" className="whitespace-pre-wrap">
              预期结果：{hintPreview.expectedResult}
            </p>
          ) : null}
          {hintPreview.actualResult ? (
            <p data-testid="draft-hint-preview-actual" className="whitespace-pre-wrap">
              实际结果：{hintPreview.actualResult}
            </p>
          ) : null}
          <label className="block space-y-1">
            <span>要问教练的话</span>
            <textarea
              data-testid="draft-hint-question"
              aria-label="要求提示的问题"
              value={hintPreview.question}
              onChange={(event) =>
                setPreview((current) =>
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
              disabled={hintSending || hintBusy || !hintPreview.question.trim()}
              className="rounded-xl bg-[var(--primary)] px-3 py-1.5 font-semibold text-[var(--on-primary)] disabled:opacity-40"
            >
              {hintSending ? '发送中…' : '发送给教练'}
            </button>
            <button
              type="button"
              data-testid="draft-hint-cancel"
              onClick={() => {
                setPreview(null)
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
          attemptsLoad.windowTruncated ? (
            <p data-testid="draft-attempt-unknown">
              复习记录较多，无法确认这篇笔记是否已有更早的尝试；不把窗口里没有当成没有保存过。
            </p>
          ) : (
            <p data-testid="draft-attempt-empty">还没有保存的尝试。</p>
          )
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
        {attempts.length > 0 && attemptsMayHaveOlder ? (
          <p data-testid="draft-attempt-more">
            {attemptsLoad.status === 'ready' && attemptsLoad.truncated
              ? `只列出最近 ${MAX_ATTEMPT_SESSIONS} 条尝试，可能还有更早的记录。`
              : '只列出本次读取到的尝试，可能还有更早的记录。'}
          </p>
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
        <label className="block space-y-1">
          <span>预期结果（可选；求提示时随选中的一步一起发送，并在发送前确认）</span>
          <textarea
            data-testid="draft-attempt-expected"
            aria-label="预期结果"
            value={attemptExpected}
            onChange={(event) => setAttemptExpected(event.target.value)}
            rows={2}
            className="w-full rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-[var(--ink)]"
          />
        </label>
        <label className="block space-y-1">
          <span>实际结果（可选；求提示时随选中的一步一起发送，并在发送前确认）</span>
          <textarea
            data-testid="draft-attempt-actual"
            aria-label="实际结果"
            value={attemptActual}
            onChange={(event) => setAttemptActual(event.target.value)}
            rows={2}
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
              onChange={() => {
                sourceChosenRef.current = true
                setAttemptSource('independent')
              }}
            />
            未看提示，独立完成
          </label>
          <label className="flex items-center gap-1">
            <input
              type="radio"
              name={radioName}
              data-testid="draft-attempt-source-after-hint"
              checked={attemptSource === 'after_hint'}
              onChange={() => {
                sourceChosenRef.current = true
                setAttemptSource('after_hint')
              }}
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
          {save.status === 'close_pending' ? (
            <p
              role="alert"
              data-testid="draft-attempt-close-pending"
              className="text-[var(--error-text)]"
            >
              尝试已记录，但会话收尾没有完成：{save.message}。再点一次保存只补收尾，不会重复记录。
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
