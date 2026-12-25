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

const INPUT_CLASS =
  'block w-full rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-[var(--ink)]'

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

function revealPreviewActions(element: HTMLDivElement | null) {
  element?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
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
  focusEditor: () => void
  readSelectedStep: () => DraftStepSelectionOutcome
}

export function NoteDraftWorkPanel({
  noteId,
  noteRevision,
  focusEditor,
  readSelectedStep,
}: NoteDraftWorkPanelProps) {
  const radioName = useId()
  const [collapsed, setCollapsed] = useState(false)
  const [lastRequest, setLastRequest] = useState<HintPreview | null>(null)
  const startButton = useRef<HTMLButtonElement>(null)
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
    setCollapsed(false)
    const outcome = readSelectedStep()
    const error = draftStepSelectionError(outcome)
    if (error || outcome.status !== 'selected') {
      setPreview(null)
      setHintError(error ?? '先在草稿正文里选中推导的一步（同一段内）。')
      return
    }
    const quote = outcome.selection.quote
    if (hintPreview?.quote === quote) return
    const previous = lastRequest?.noteRevision === noteRevision && lastRequest.quote === quote
      ? lastRequest
      : null
    setPreview({
      quote,
      question: previous?.question ?? DEFAULT_HINT_QUESTION,
      noteRevision,
      expectedResult: previous?.expectedResult ?? attemptExpected.trim(),
      actualResult: previous?.actualResult ?? attemptActual.trim(),
    })
  }, [attemptActual, attemptExpected, noteRevision, hintPreview, lastRequest, readSelectedStep])

  const sendHint = useCallback(async () => {
    if (!hintPreview || hintSending || hintBusy) return
    const quote = hintPreview.quote.trim()
    const question = hintPreview.question.trim()
    if (!quote || !question) {
      setHintError('请填写要问教练的话，并保留选中的一步。')
      return
    }
    const expectedResult = hintPreview.expectedResult.trim()
    const actualResult = hintPreview.actualResult.trim()
    setLastRequest(hintPreview)
    focusEditor()
    setHintSending(true)
    setHintError(null)
    try {
      const result = await agentSession.askDraftStep({
        noteId,
        noteRevision: hintPreview.noteRevision,
        stepText: quote,
        question,
        ...(expectedResult ? { expectedResult } : {}),
        ...(actualResult ? { actualResult } : {}),
      })
      if (!result.ok) {
        const current = agentSession.getDraftHint()
        const reportedOnHint =
          (current.status === 'stopped' || current.status === 'failed') &&
          current.noteId === noteId
        if (reportedOnHint && current.status === 'stopped') setPreview(null)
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
  }, [hintPreview, hintSending, hintBusy, noteId, focusEditor])

  const stopHint = useCallback(async () => {
    if (hintStopping) return
    focusEditor()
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
  }, [hintStopping, focusEditor])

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
      setLastRequest(null)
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

  const outdated = ownHint?.noteRevision !== undefined && ownHint.noteRevision !== noteRevision
  const retry = lastRequest?.noteRevision === noteRevision &&
    (ownHint?.status === 'failed' || ownHint?.status === 'stopped') ? lastRequest : null
  const editingPreview = hintPreview && !hintSending
  const sent = ownHint?.status === 'running' || ownHint?.status === 'reading' || ownHint?.status === 'reply'

  function cancelPreview() {
    if (!hintPreview || hintSending) return
    setLastRequest(hintPreview)
    setPreview(null)
    setHintError(null)
    focusEditor()
  }

  return (
    <section
      data-testid="draft-work-panel"
      className="flex max-h-[46vh] min-w-0 shrink-0 flex-col border-t border-[var(--border)] bg-[var(--surface-soft)] text-sm leading-5 text-[var(--secondary)] [overflow-wrap:anywhere]"
    >
      <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2">
        <button
          ref={startButton}
          type="button"
          data-testid="draft-hint-start"
          title="对选中的一步求提示"
          onClick={startHint}
          disabled={hintSending}
          className="rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 font-medium text-[var(--ink)] hover:bg-[var(--state-hover)]"
        >
          选区求助
        </button>
        <span role="status" className="mr-auto">
          {editingPreview ? '发送预览' : ownHint?.status === 'reply'
            ? outdated ? '旧版提示' : '提示已到'
            : ownHint && hintBusy ? '正在求助…' : null}
        </span>
        {(ownHint || hintPreview || hintError) && !collapsed && (
          <button type="button" onClick={focusEditor} className="py-1 text-[var(--primary)]">
            继续编辑
          </button>
        )}
        <button
          type="button"
          aria-expanded={!collapsed}
          onClick={() => setCollapsed(!collapsed)}
          className="py-1 text-[var(--ink)]"
        >
          {collapsed ? '展开' : '收起'}
        </button>
      </div>
      {!collapsed && (
        <>
          <div className="min-h-0 space-y-2 overflow-y-auto px-4 pb-2">
            {hintError && (
              <p role="alert" data-testid="draft-hint-error" className="text-[var(--error-text)]">
                {hintError}
              </p>
            )}
            {ownHint && hintBusy && (
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p role="status" data-testid={`draft-hint-${ownHint.status}`}>
                  {ownHint.status === 'sending' ? '正在发送…'
                    : ownHint.status === 'reading' ? '正在取回提示…' : '教练正在生成提示…'}
                </p>
                <button
                  type="button"
                  data-testid="draft-hint-stop"
                  onClick={() => void stopHint()}
                  disabled={hintStopping}
                  className="rounded-control border border-[var(--border)] px-3 py-2 font-semibold"
                >
                  {hintStopping ? '正在停止…' : '停止'}
                </button>
              </div>
            )}
            {sent && <p className="sr-only" data-testid="draft-hint-sent">已发送预览中确认的内容。</p>}
            {ownHint?.status === 'running' && ownHint.text && (
              <p data-testid="draft-hint-text" className="whitespace-pre-wrap">{ownHint.text}</p>
            )}
            {ownHint?.status === 'running' && ownHint.pollError && (
              <p role="status" data-testid="draft-hint-poll-error">
                暂时读不到提示运行状态：{ownHint.pollError}（仍在重试）
              </p>
            )}
            {ownHint?.status === 'failed' && (
              <p role="alert" data-testid="draft-hint-run-error" className="text-[var(--error-text)]">
                {ownHint.message}
              </p>
            )}
            {!editingPreview && ownHint?.status === 'stopped' && (
              <p role="status" data-testid="draft-hint-stopped">这次求助已停止，没有取回提示。</p>
            )}
            {!hintPreview && retry && (
              <button
                type="button"
                onClick={() => {
                  setPreview(retry)
                  startButton.current?.focus()
                }}
                className="rounded-control border border-[var(--border)] px-3 py-2 font-medium text-[var(--ink)]"
              >
                重新预览并重试
              </button>
            )}
            {!hintPreview && ownHint?.status === 'reply' && (
              <div
                data-testid="draft-hint-reply"
                data-note-revision={ownHint.noteRevision}
                className="space-y-2 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] p-3"
              >
                <p className="font-semibold text-[var(--ink)]">
                  教练的提示{ownHint.noteRevision !== undefined && ` · 对应草稿修订 ${ownHint.noteRevision}`}
                </p>
                {outdated && (
                  <p role="status" data-testid="draft-hint-version-mismatch">
                    这是旧版反馈，不是当前修订 {noteRevision}。
                  </p>
                )}
                <p className="whitespace-pre-wrap leading-6 text-[var(--ink)]">{ownHint.text}</p>
              </div>
            )}
            {hintPreview && (
              <fieldset
                data-testid="draft-hint-preview"
                disabled={hintSending}
                onKeyDown={(event) => {
                  if (event.key === 'Escape' && !event.nativeEvent.isComposing) {
                    event.stopPropagation()
                    cancelPreview()
                  }
                }}
                className="min-w-0 space-y-2"
              >
                <p data-testid="draft-hint-version">
                  草稿修订 {hintPreview.noteRevision} · 仅发送下方内容和修订号
                </p>
                <pre
                  data-testid="draft-hint-quote"
                  className="max-h-24 overflow-auto whitespace-pre-wrap rounded-control border-l-2 border-[var(--primary)] bg-[var(--panel-bg)] px-3 py-2 font-mono text-[var(--ink)]"
                >
                  {hintPreview.quote}
                </pre>
                <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,9rem),1fr))] gap-2">
                  {(['expectedResult', 'actualResult'] as const).map((field) => (
                    <label key={field} className="block min-w-0 space-y-1">
                      <span>{field === 'expectedResult' ? '预期结果' : '实际结果'}（可选）</span>
                      <textarea
                        data-testid={field === 'expectedResult' ? 'draft-hint-preview-expected' : 'draft-hint-preview-actual'}
                        rows={1}
                        value={hintPreview[field]}
                        onChange={(event) => setPreview({ ...hintPreview, [field]: event.target.value })}
                        className={INPUT_CLASS}
                      />
                    </label>
                  ))}
                </div>
                <label className="block space-y-1">
                  <span>要问教练的话</span>
                  <textarea
                    data-testid="draft-hint-question"
                    aria-label="要求提示的问题"
                    value={hintPreview.question}
                    onChange={(event) => setPreview({ ...hintPreview, question: event.target.value })}
                    rows={2}
                    className={INPUT_CLASS}
                  />
                </label>
              </fieldset>
            )}
            <details hidden={Boolean(hintPreview)} data-testid="draft-attempt-details">
              <summary className="cursor-pointer py-1 font-medium text-[var(--ink)]">
                我的尝试（学习者自述）{attempts.length > 0 && ` · ${attempts.length} 条`}
              </summary>
              <div className="space-y-2 border-t border-[var(--border-soft)] pt-2">
                <label className="block space-y-1">
                  <span>写下你的尝试（仅作自述保存）</span>
                  <textarea
                    data-testid="draft-attempt-body"
                    aria-label="我的尝试（自述）"
                    value={attemptBody}
                    onChange={(event) => setAttemptBody(event.target.value)}
                    rows={3}
                    className={INPUT_CLASS}
                  />
                </label>
                <label className="block space-y-1">
                  <span>预期结果（可选）</span>
                  <textarea
                    data-testid="draft-attempt-expected"
                    aria-label="预期结果"
                    value={attemptExpected}
                    onChange={(event) => {
                      setLastRequest(null)
                      setAttemptExpected(event.target.value)
                    }}
                    rows={2}
                    className={INPUT_CLASS}
                  />
                </label>
                <label className="block space-y-1">
                  <span>实际结果（可选）</span>
                  <textarea
                    data-testid="draft-attempt-actual"
                    aria-label="实际结果"
                    value={attemptActual}
                    onChange={(event) => {
                      setLastRequest(null)
                      setAttemptActual(event.target.value)
                    }}
                    rows={2}
                    className={INPUT_CLASS}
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
                    className="rounded-xl bg-[var(--primary)] px-3 py-2 font-semibold text-[var(--on-primary)] disabled:opacity-40"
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
              <div className="space-y-1 border-t border-[var(--border-soft)] pt-2">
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

            </details>
          </div>
          {hintPreview && (
            <div
              ref={revealPreviewActions}
              className="flex shrink-0 items-center gap-3 border-t border-[var(--border)] px-4 py-2"
            >
              <button
                type="button"
                data-testid="draft-hint-send"
                onClick={() => void sendHint()}
                disabled={hintSending || hintBusy || !hintPreview.question.trim()}
                className="rounded-control bg-[var(--primary)] px-4 py-2 font-semibold text-[var(--on-primary)] disabled:opacity-40"
              >
                {hintSending ? '发送中…' : '发送给教练'}
              </button>
              <button type="button" data-testid="draft-hint-cancel" onClick={cancelPreview} disabled={hintSending}>
                取消
              </button>
            </div>
          )}
        </>
      )}
    </section>
  )
}
