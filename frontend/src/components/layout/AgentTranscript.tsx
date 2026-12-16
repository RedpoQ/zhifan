import { useEffect, useRef, useState } from 'react'
import { ArrowDown, Square } from 'lucide-react'
import { useMatch, useNavigate } from 'react-router-dom'

import { AgentThreadNotices } from '@/components/layout/AgentThreadNotices'
import { CoachRecommendations } from '@/components/layout/CoachRecommendations'
import { useAgentThreadScope } from '@/components/layout/use-agent-thread-scope'
import { ToolActionPanel } from '@/components/layout/AgentToolActions'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { MarkdownText } from '@/components/ui/markdown-text'
import {
  agentSession,
  isFinishedMessage,
  messageStateLabel,
  type AgentMessage,
  type AgentNoteDraft,
} from '@/lib/agent/session-store'
import { useAgentSession } from '@/lib/agent/use-agent-session'
import { TERMINAL_RUN_STATES, type CoachReviewBasis, type RunState } from '@/lib/clients/agent'
import { WORKSPACE_PATH } from '@/lib/routes'
import { useThreadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'
import { useStreamingAutoscroll } from '@/lib/use-streaming-autoscroll'
import { openContent } from '@/lib/workspace/open-content'

/** 当前对话的一条消息；助手消息按 run 的真实终态标注，不冒充完成。 */
function MessageBubble({
  message,
  routeThreadId,
  onSaveNote,
  onCaptureCheckpoint,
}: {
  message: AgentMessage
  routeThreadId: string | null
  onSaveNote: (message: AgentMessage) => void
  onCaptureCheckpoint?: ((quote: string) => void) | null
}) {
  const label = messageStateLabel(message)
  const isAssistant = message.role === 'assistant'
  const finished = isFinishedMessage(message)
  return (
    <li
      data-testid={`agent-message-${message.role}`}
      data-state={isAssistant ? label ?? 'completed' : 'user'}
      className="space-y-1"
    >
      <p className="text-xs text-[var(--secondary)]">{isAssistant ? '知返' : '我'}</p>
      {isAssistant ? (
        <MarkdownText
          className="space-y-2 break-words text-sm leading-6 text-[var(--ink)]"
          text={message.content}
        />
      ) : (
        <p className="whitespace-pre-wrap leading-6 text-[var(--ink)]">{message.content}</p>
      )}
      {label ? (
        <p data-testid="agent-message-incomplete" className="text-xs text-[var(--secondary)]">
          {label}：这条回复没有完整生成，内容仅供参考。
        </p>
      ) : null}
      {isAssistant && finished && message.recommendations?.length ? (
        <CoachRecommendations
          recommendations={message.recommendations}
          routeThreadId={routeThreadId}
        />
      ) : null}
      {isAssistant && finished && message.content.trim() ? (
        <div className="flex flex-wrap gap-1">
          <Button variant="ghost" className="h-8 min-h-0 px-2 text-xs" onClick={() => onSaveNote(message)}>
            保存为笔记…
          </Button>
          {/* 线程里把教练原话一键追加到当前草稿，保留在既有草稿存储中。 */}
          {onCaptureCheckpoint ? (
            <Button
              variant="ghost"
              className="h-8 min-h-0 px-2 text-xs"
              data-testid="agent-append-to-draft"
              onClick={() => onCaptureCheckpoint(message.content.trim())}
            >
              追加到草稿
            </Button>
          ) : null}
        </div>
      ) : null}
    </li>
  )
}

/** 保存笔记：预览 → 编辑 → 确认。写入走既有笔记 owner（幂等 noteId）。 */
function NoteDraftEditor({ note }: { note: AgentNoteDraft }) {
  const navigate = useNavigate()
  // Initialised from the draft; the parent keys this component by run id, so a
  // different reply gets a fresh editor without an effect resetting state.
  const [title, setTitle] = useState(note.title)
  const [body, setBody] = useState(note.body)
  const titleRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    // The draft opens at the bottom of a scrollable panel; without this the user
    // (and any script) sees the editor cut off below the fold. Scroll it into the
    // visible area and put the cursor where editing starts.
    // `scrollIntoView` is not implemented by every DOM host (jsdom in tests);
    // the focus call is the part that must not be skipped.
    if (typeof titleRef.current?.scrollIntoView === 'function') {
      titleRef.current.scrollIntoView({ block: 'nearest' })
    }
    titleRef.current?.focus()
  }, [])

  // 保存态是唯一事实（`AgentNoteSaveState`）：文案与可点性都从它派生，
  // 不再用「有没有笔记 id」兼任「已保存」与「待重试」两件事（D-04）。
  const save = note.save
  /** 服务端上确实存在的那篇笔记：已保存、只差关联、或内容已存在且不同。 */
  const storedNote =
    save.status === 'saved' || save.status === 'link_pending' || save.status === 'conflict'
      ? { id: save.noteId, revision: save.revision }
      : null
  const message = 'message' in save ? save.message : null
  const buttonLabel =
    save.status === 'saving' ? '保存中…' : save.status === 'link_pending' ? '重试关联目标' : '确认保存'
  const stateLabel =
    save.status === 'saved'
      ? '已保存到笔记'
      : save.status === 'link_pending'
        ? '已保存；关联目标待重试'
        : save.status === 'saving'
          ? '保存中…'
          : save.status === 'conflict'
            ? '这次修改没有保存'
            : '尚未保存'

  function openSavedNote() {
    if (!storedNote || storedNote.revision === null) return
    openContent({ kind: 'note', id: storedNote.id, revision: storedNote.revision })
    navigate(WORKSPACE_PATH)
  }

  return (
    <section
      data-testid="agent-note-draft"
      className="mt-2 space-y-2 rounded-card border border-[var(--border)] bg-[var(--surface-soft)] p-3"
    >
      <p className="text-xs font-semibold text-[var(--ink)]">保存为笔记（先确认内容）</p>
      <label className="block text-xs text-[var(--secondary)]" htmlFor="agent-note-title">标题</label>
      <input
        id="agent-note-title"
        ref={titleRef}
        value={title}
        onChange={(event) => {
          setTitle(event.target.value)
          agentSession.updateNoteDraft({ title: event.target.value })
        }}
        className="w-full rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
      />
      <label className="block text-xs text-[var(--secondary)]" htmlFor="agent-note-body">正文</label>
      <textarea
        id="agent-note-body"
        value={body}
        rows={8}
        onChange={(event) => {
          setBody(event.target.value)
          agentSession.updateNoteDraft({ body: event.target.value })
        }}
        className="w-full resize-y rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
      />
      {message ? (
        <p role="alert" data-testid="agent-note-error" className="text-xs text-[var(--secondary)]">{message}</p>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant="primary"
          onClick={() => void agentSession.saveNote()}
          // 只有「保存中」与「全部完成」不可点；关联待重试、内容冲突、失败都可以再点一次。
          disabled={save.status === 'saving' || save.status === 'saved'}
        >
          {buttonLabel}
        </Button>
        {storedNote ? (
          <Button variant="secondary" onClick={openSavedNote} data-testid="agent-note-open">
            在中央工作区打开
          </Button>
        ) : null}
        <Button variant="ghost" onClick={() => agentSession.closeNoteDraft()} disabled={save.status === 'saving'}>
          取消
        </Button>
        <span data-testid="agent-note-state" className="ml-auto text-xs text-[var(--secondary)]">
          {stateLabel}
        </span>
      </div>
    </section>
  )
}

const RUN_STATE_LABELS: Record<RunState, string> = {
  queued: '正在准备回复…',
  running: '教练正在思考并回复…',
  awaiting_confirmation: '等待你确认内容改动',
  completed: '本轮回复已完成',
  failed: '本轮回复未能完成',
  cancelled: '已停止本轮回复',
  interrupted: '本轮回复已中断',
}

/**
 * 还能再出现正文的两态。其余状态已经结束（或改由确认面板接手），再说「正在等待」
 * 就和上面那行状态自相矛盾（#174）。
 */
const REPLY_PENDING_STATES: ReadonlySet<RunState> = new Set<RunState>(['queued', 'running'])

/**
 * 点评基准的短提示。
 *
 * `pending_judgement` 是「本该判定但还没拿到」，所以可以提醒还在等；
 * `not_judged_by_design` 是「题目类型本来就不判定」，不能让学习者等一个不会来的判定。
 * `switch` + `never` 守门，后端再加基准时这里编译失败。
 */
function reviewBasisNotice(
  basis: CoachReviewBasis | null,
): { testId: string; text: string } | null {
  switch (basis) {
    case 'pending_judgement':
      return { testId: 'agent-review-pending-basis', text: '基于已保存作答记录分析（待判断）' }
    case 'not_judged_by_design':
      return {
        testId: 'agent-review-not-judged-basis',
        text: '基于已保存作答讨论（开放讨论题，不计入复习）',
      }
    case 'judged':
    case null:
      return null
    default: {
      const exhaustive: never = basis
      return exhaustive
    }
  }
}

/**
 * 消息、实时回复与笔记区。
 *
 * 只呈现：消息列表、当前 run 的状态行与动作面板、实时/持久回复的切换、笔记草稿，
 * 以及滚动（自动跟随 + 回到底部）。发送与停止的**命令**都直接走会话所有者
 * （`agentSession`），这里不持任何生命周期。
 *
 * 实时回复与持久消息的切换判据：服务端转录里已经包含这条 run 的回复时，
 * 流式那一份就是重复的——以存储的事实为准，只显示一次。
 */
export function AgentTranscript({ focusToken }: { focusToken: number }) {
  const {
    messages,
    transcriptError,
    restoring,
    conversationId,
    run: snapshot,
    activeReviewBasis,
    toolActions,
    actionFeedback,
    note,
    error,
    blockedRunId,
  } = useAgentSession()
  const routeThreadId = useMatch('/threads/:threadId')?.params.threadId ?? null
  // 与线程提醒共用同一条「选中的线程 / 中央所在线程」对齐规则。
  const { inThread, activeThreadMatches } = useAgentThreadScope()
  const bridge = useThreadWorkbenchBridge()
  const scrollContainerRef = useRef<HTMLDivElement | null>(null)
  const replyEndRef = useRef<HTMLDivElement | null>(null)
  const lastScrolledTokenRef = useRef(0)
  // 「待判断」与「本来就不判定」是两件事，提示文案在 `reviewBasisNotice` 一处决定。
  const basisNotice = reviewBasisNotice(activeReviewBasis)

  const events = snapshot?.events ?? []
  const reply = events
    .filter((event) => event.type === 'text_delta')
    .map((event) => {
      const text = event.payload.text
      return typeof text === 'string' ? text : ''
    })
    .join('')

  const { autoScrollPaused, handleScroll, scrollToBottom } = useStreamingAutoscroll({
    containerRef: scrollContainerRef,
    endRef: replyEndRef,
    contentKey: `${messages.length}:${snapshot?.runId ?? ''}:${reply.length}`,
  })

  useEffect(() => {
    // 面板被重新打开/请求聚焦时先落到底部：用户要看的正是最新那条。
    if (focusToken === 0 || focusToken === lastScrolledTokenRef.current) return
    lastScrolledTokenRef.current = focusToken
    if (typeof replyEndRef.current?.scrollIntoView === 'function') {
      replyEndRef.current.scrollIntoView({ block: 'nearest' })
    }
  }, [focusToken])

  // 终态判据与服务端常量同源（`TERMINAL_RUN_STATES`），不再另写一份枚举。
  const canStop = Boolean(snapshot && !TERMINAL_RUN_STATES.has(snapshot.state))

  // Once the durable transcript contains this run's reply, the streamed copy is a
  // duplicate: the stored message is the fact.
  const runId = snapshot?.runId
  const transcriptHasRun = Boolean(
    runId &&
      messages.some(
        (message) =>
          message.role === 'assistant' &&
          message.refs.some(
            (ref) => ref.kind === 'agent_run' && ref.runId === runId,
          ),
      ),
  )

  return (
    <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
    <div
      ref={scrollContainerRef}
      onScroll={handleScroll}
      data-testid="agent-messages"
      className="min-h-0 min-w-0 flex-1 space-y-3 overflow-y-auto overflow-x-hidden px-3 py-3 text-sm"
    >
      <p className="text-xs text-[var(--secondary)]" data-testid="agent-conversation-state">
        {conversationId && (!inThread || messages.length)
          ? '已恢复这次对话，可以接着问。'
          : '还没有对话，发送后开始。'}
      </p>
      <AgentThreadNotices />
      {restoring ? (
        <p className="text-xs text-[var(--secondary)]">正在读取之前的对话…</p>
      ) : null}
      {transcriptError ? (
        <p role="status" className="text-xs leading-5 text-[var(--secondary)]">{transcriptError}</p>
      ) : null}
      {messages.length ? (
        <ol className="space-y-3" data-testid="agent-transcript">
          {messages.map((message) => (
            <MessageBubble
              key={message.id}
              message={message}
              routeThreadId={routeThreadId}
              onSaveNote={(item) => agentSession.openNoteDraft(item)}
              onCaptureCheckpoint={
                inThread && activeThreadMatches ? bridge.onCaptureCheckpoint : null
              }
            />
          ))}
        </ol>
      ) : null}
      {snapshot ? (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs text-[var(--secondary)]" data-testid="agent-run-state" data-state={snapshot.state}>
              {RUN_STATE_LABELS[snapshot.state] ?? '处理中…'}
              {snapshot.error ? ` · ${snapshot.error}` : ''}
            </p>
            {canStop ? (
              <Button
                type="button"
                variant="ghost"
                data-testid="agent-stop-streaming"
                onClick={() => void agentSession.stop()}
                className="h-8 min-h-0 px-2 text-xs text-[var(--error-text)] hover:bg-[var(--error-bg)]"
              >
                <Icon icon={Square} className="h-5 w-5" iconClassName="fill-current" />
                停止生成
              </Button>
            ) : null}
          </div>
          {basisNotice ? (
            <p
              data-testid={basisNotice.testId}
              className="text-xs text-[var(--secondary)]"
            >
              {basisNotice.text}
            </p>
          ) : null}
          {snapshot.state === 'awaiting_confirmation' || toolActions.length > 0 ? (
            <ToolActionPanel
              toolActions={toolActions}
              feedback={actionFeedback}
              awaitingConfirmation={snapshot.state === 'awaiting_confirmation'}
              runState={snapshot.state}
              eventsComplete={snapshot.eventsComplete}
              onConfirm={(actionId) => void agentSession.confirmToolAction(actionId)}
              onReject={(actionId) => void agentSession.rejectToolAction(actionId)}
            />
          ) : null}
          {!transcriptHasRun && (reply || REPLY_PENDING_STATES.has(snapshot.state)) ? (
            <div className="min-w-0 text-[var(--ink)]" data-testid="agent-reply">
              {reply ? (
                <MarkdownText
                  className="space-y-2 break-words text-sm leading-6 text-[var(--ink)]"
                  text={reply}
                />
              ) : (
                <p className="leading-6">正在等待教练回复…</p>
              )}
            </div>
          ) : null}
          {snapshot.run?.errorMessage ? (
            <p data-testid="agent-run-error" className="text-xs leading-5 text-[var(--secondary)]">
              {snapshot.run.errorMessage}
            </p>
          ) : null}
          {snapshot.run?.historyOmitted || snapshot.run?.historyHasOlder ? (
            <p data-testid="agent-history-budget" className="text-xs leading-5 text-[var(--secondary)]">
              这次只发送了最近 {snapshot.run?.historyMessages ?? 0} 条消息；
              更早的 {snapshot.run?.historyOmitted ?? 0} 条以上没有发送。
            </p>
          ) : null}
        </>
      ) : messages.length === 0 ? (
        <p data-testid="agent-empty-guidance" className="break-words text-xs leading-relaxed text-[var(--secondary)]">
          在这里向教练提问、检查草稿或请求出题。简短回复会直接显示在这里，长图解与笔记会在中央工作区打开。
        </p>
      ) : null}
      {note ? <NoteDraftEditor key={note.runId} note={note} /> : null}
      {error ? (
        <div role="alert" className="space-y-2 rounded-card border border-[var(--border)] bg-[var(--surface-soft)] p-2 text-[var(--secondary)]">
          <p>{error}</p>
          {blockedRunId ? (
            <Button
              variant="secondary"
              className="h-8 min-h-0 px-2 text-xs"
              data-testid="agent-stop-blocked"
              onClick={() => void agentSession.stopBlockedRun()}
            >
              停止之前的回复
            </Button>
          ) : null}
        </div>
      ) : null}
      <div ref={replyEndRef} />

    </div>
    {autoScrollPaused ? (
      <Button
        type="button"
        variant="secondary"
        data-testid="agent-scroll-to-bottom"
        onClick={scrollToBottom}
        className="absolute right-3 bottom-3 h-8 min-h-0 px-3 text-xs shadow-card"
      >
        <Icon icon={ArrowDown} className="h-5 w-5" />
        回到底部
      </Button>
    ) : null}
    </div>
  )
}
