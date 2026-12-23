import { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ArrowDown, BookmarkPlus, Bot, Check, CheckCircle2, Copy, FilePlus2, HelpCircle, Send } from 'lucide-react'
import { useLocation, useMatch, useNavigate } from 'react-router-dom'

import { AgentConversationArtifacts } from '@/components/layout/AgentConversationArtifacts'
import { AgentThreadNotices } from '@/components/layout/AgentThreadNotices'
import { CoachRecommendations } from '@/components/layout/CoachRecommendations'
import { useAgentThreadScope } from '@/components/layout/use-agent-thread-scope'
import { useConversationArtifactRefs } from '@/components/layout/use-artifact-titles'
import { ToolActionPanel } from '@/components/layout/AgentToolActions'
import { Button } from '@/components/ui/button'
import { Dialog } from '@/components/ui/dialog'
import { Icon } from '@/components/ui/icon'
import { MarkdownText } from '@/components/ui/markdown-text'
import { Spinner } from '@/components/ui/spinner'
import {
  extractCoachFollowUpOptions,
  formatFollowUpReply,
  type CoachFollowUpOption,
} from '@/lib/agent/follow-up-options'
import {
  agentSession,
  isFinishedMessage,
  messageStateLabel,
  runEventText,
  type AgentMessage,
  type AgentNoteDraft,
} from '@/lib/agent/session-store'
import { collectAgentArtifacts } from '@/lib/agent/conversation-artifacts'
import { suggestedPrompts } from '@/lib/agent/suggested-prompts'
import { isLearnerVisibleToolAction } from '@/lib/agent/tool-actions'
import { coachThreadReady, useAgentSession } from '@/lib/agent/use-agent-session'
import { TERMINAL_RUN_STATES, type CoachReviewBasis, type RunState } from '@/lib/clients/agent'
import { runBlocksSending } from '@/lib/clients/agent-runs'
import { WORKSPACE_PATH } from '@/lib/routes'
import { displayUserAgentMessage } from '@/lib/study-thread/pitfall-notes'
import {
  threadWorkbenchBridge,
  useThreadWorkbenchBridge,
} from '@/lib/study-thread/thread-workbench-bridge'
import { useSmoothStreamText } from '@/lib/use-smooth-stream-text'
import { useStreamingAutoscroll } from '@/lib/use-streaming-autoscroll'
import { reportTabTitle } from '@/components/workspace-host/tab-titles'
import { artifactContentRef, openContent } from '@/lib/workspace/open-content'

/** 教练追问快捷作答条：识别 A/B/C/D 选项后支持点选、补充理由并一键发送或填入输入框。 */
function CoachFollowUpQuickReply({
  options,
  disabled,
  onSend,
  onFillDraft,
  onExpandReason,
}: {
  options: CoachFollowUpOption[]
  disabled: boolean
  onSend: (text: string) => void
  onFillDraft: (text: string) => void
  onExpandReason?: () => void
}) {
  const [selectedKey, setSelectedKey] = useState<string | null>(null)
  const [reason, setReason] = useState('')
  const reasonBarRef = useRef<HTMLDivElement | null>(null)
  const reasonInputRef = useRef<HTMLInputElement | null>(null)
  const onExpandReasonRef = useRef(onExpandReason)

  useEffect(() => {
    onExpandReasonRef.current = onExpandReason
  }, [onExpandReason])

  useEffect(() => {
    if (!selectedKey) return
    reasonInputRef.current?.focus({ preventScroll: true })
    if (typeof reasonBarRef.current?.scrollIntoView === 'function') {
      reasonBarRef.current.scrollIntoView({ block: 'nearest' })
    }
    onExpandReasonRef.current?.()
  }, [selectedKey])

  function handleConfirmSend() {
    if (!selectedKey || disabled) return
    const payload = formatFollowUpReply(selectedKey, reason)
    setSelectedKey(null)
    setReason('')
    onSend(payload)
  }

  function handleFillDraft() {
    if (!selectedKey) return
    const payload = formatFollowUpReply(selectedKey, reason)
    setSelectedKey(null)
    setReason('')
    onFillDraft(payload)
  }

  return (
    <div
      data-testid="coach-followup-options"
      className="space-y-2 rounded-card border border-[var(--border-soft)] bg-[var(--surface)] p-3"
    >
      <p className="text-xs font-medium text-[var(--secondary)]">快捷作答</p>
      <div className="flex flex-wrap items-center gap-2">
        {options.map((option) => {
          const active = selectedKey === option.key
          return (
            <button
              key={option.key}
              type="button"
              disabled={disabled}
              title={option.text}
              aria-pressed={active}
              data-testid={`coach-followup-option-${option.key}`}
              onClick={() => setSelectedKey(active ? null : option.key)}
              className={
                active
                  ? 'inline-flex max-w-full items-center gap-1 rounded-control border border-[var(--primary)] bg-[var(--brand-blue-soft)] px-2 py-1 text-left text-xs font-medium text-[var(--primary)] transition-colors duration-[var(--duration-micro)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] disabled:opacity-50'
                  : 'inline-flex max-w-full items-center gap-1 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-left text-xs font-medium text-[var(--ink)] transition-colors duration-[var(--duration-micro)] hover:border-[var(--border-strong)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] disabled:opacity-50'
              }
            >
              <span className="shrink-0 font-semibold">选 {option.key}</span>
              <span className="truncate font-normal text-[var(--secondary)]">{option.shortLabel}</span>
            </button>
          )
        })}
        <button
          type="button"
          disabled={disabled}
          data-testid="coach-followup-hint"
          onClick={() => onSend('我不确定，请给我一点提示，不要直接给答案。')}
          className="inline-flex items-center gap-1 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-xs font-normal text-[var(--secondary)] transition-colors duration-[var(--duration-micro)] hover:border-[var(--border-strong)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] disabled:opacity-50"
        >
          <Icon icon={HelpCircle} className="size-3.5" iconClassName="size-3.5" />
          不确定，给我提示
        </button>
      </div>
      {selectedKey ? (
        <div
          ref={reasonBarRef}
          data-testid="coach-followup-reason-bar"
          className="space-y-2 border-t border-[var(--border-soft)] pt-2"
        >
          <input
            ref={reasonInputRef}
            type="text"
            value={reason}
            disabled={disabled}
            aria-label={`补充选择 ${selectedKey} 的理由`}
            placeholder={`已选 ${selectedKey}，可补充理由（选填）…`}
            onChange={(event) => setReason(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
                event.preventDefault()
                handleConfirmSend()
              } else if (event.key === 'Escape') {
                event.stopPropagation()
                setSelectedKey(null)
              }
            }}
            className="w-full rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-xs text-[var(--ink)] placeholder:text-[var(--secondary)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
          />
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="primary"
              data-testid="coach-followup-submit"
              disabled={disabled}
              className="h-8 min-h-0 px-3 text-xs"
              onClick={handleConfirmSend}
            >
              <Icon icon={Send} className="size-3.5" iconClassName="size-3.5" />
              <span>{`发送「选 ${selectedKey.trim()}」`}</span>
            </Button>
            <Button
              type="button"
              variant="secondary"
              data-testid="coach-followup-fill"
              className="h-8 min-h-0 px-3 text-xs"
              onClick={handleFillDraft}
            >
              填入输入框
            </Button>
            <Button
              type="button"
              variant="ghost"
              className="h-8 min-h-0 px-2 text-xs"
              onClick={() => {
                setSelectedKey(null)
                setReason('')
              }}
            >
              取消
            </Button>
          </div>
        </div>
      ) : null}
    </div>
  )
}

/** 当前对话的一条消息；助手消息按 run 的真实终态标注，不冒充完成。 */
function MessageBubble({
  message,
  isFirst,
  isLatestAssistant,
  canQuickReply,
  routeThreadId,
  onSaveNote,
  onQuickSend,
  onFillDraft,
  onExpandQuickReply,
  onCaptureCheckpoint,
}: {
  message: AgentMessage
  isFirst: boolean
  isLatestAssistant: boolean
  canQuickReply: boolean
  routeThreadId: string | null
  onSaveNote: (message: AgentMessage) => void
  onQuickSend: (text: string) => void
  onFillDraft: (text: string) => void
  onExpandQuickReply?: () => void
  onCaptureCheckpoint?: ((quote: string) => void) | null
}) {
  const label = messageStateLabel(message)
  const isAssistant = message.role === 'assistant'
  const finished = isFinishedMessage(message)
  const [copied, setCopied] = useState(false)
  const followUpOptions = useMemo(
    () => (isAssistant && isLatestAssistant && finished ? extractCoachFollowUpOptions(message.content) : []),
    [finished, isAssistant, isLatestAssistant, message.content],
  )

  function handleCopy() {
    const text = message.content.trim()
    if (!text) return
    void navigator.clipboard?.writeText(text).then(() => {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1600)
    })
  }

  if (!isAssistant) {
    return (
      <li
        data-testid="agent-message-user"
        data-state="user"
        className={`chat-turn-enter flex justify-end ${isFirst ? '' : 'pt-4'}`}
      >
        <span className="sr-only">我</span>
        <div className="w-fit max-w-[82%] rounded-[20px] bg-[var(--surface-soft)] px-4 py-2 text-sm leading-6 text-[var(--ink)]">
          <p className="whitespace-pre-wrap break-words">{displayUserAgentMessage(message.content)}</p>
        </div>
      </li>
    )
  }

  return (
    <li
      data-testid="agent-message-assistant"
      data-state={label ?? 'completed'}
      className="chat-turn-enter group space-y-2"
    >
      <span className="sr-only">知返</span>
      <MarkdownText
        className="space-y-3 break-words text-sm leading-[1.75] text-[var(--ink)]"
        text={message.content}
      />
      {label ? (
        <p
          data-testid="agent-message-incomplete"
          className="text-detail text-[var(--secondary)]"
        >
          {label}：这条回复没有完整生成，内容仅供参考。
        </p>
      ) : null}
      {finished && message.recommendations?.length ? (
        <CoachRecommendations
          recommendations={message.recommendations}
          routeThreadId={routeThreadId}
        />
      ) : null}
      {followUpOptions.length > 0 ? (
        <CoachFollowUpQuickReply
          key={message.id}
          options={followUpOptions}
          disabled={!canQuickReply}
          onSend={onQuickSend}
          onFillDraft={onFillDraft}
          onExpandReason={onExpandQuickReply}
        />
      ) : null}
      {finished && message.content.trim() ? (
        <div
          data-testid="agent-message-actions"
          className={`flex flex-nowrap items-center gap-1 overflow-x-auto pt-1 transition-opacity duration-[var(--duration-micro)] group-hover:opacity-100 focus-within:opacity-100 ${
            isLatestAssistant ? 'opacity-100' : 'opacity-80'
          }`}
        >
          <Button
            type="button"
            variant="ghost"
            className="h-7 min-h-0 shrink-0 gap-1 whitespace-nowrap px-2 text-xs font-normal text-[var(--secondary)] hover:text-[var(--ink)]"
            onClick={handleCopy}
          >
            <Icon icon={copied ? Check : Copy} className="size-3.5" iconClassName="size-3.5" />
            {copied ? '已复制' : '复制'}
          </Button>
          <Button
            type="button"
            variant="ghost"
            aria-label="保存为笔记…"
            title="保存为笔记…"
            className="h-7 min-h-0 shrink-0 gap-1 whitespace-nowrap px-2 text-xs font-normal text-[var(--secondary)] hover:text-[var(--ink)]"
            onClick={() => onSaveNote(message)}
          >
            <Icon icon={BookmarkPlus} className="size-3.5" iconClassName="size-3.5" />
            存笔记
          </Button>
          {/* 线程里把教练原话一键追加到当前草稿，保留在既有草稿存储中。 */}
          {onCaptureCheckpoint ? (
            <Button
              type="button"
              variant="ghost"
              className="h-7 min-h-0 shrink-0 gap-1 whitespace-nowrap px-2 text-xs font-normal text-[var(--secondary)] hover:text-[var(--ink)]"
              data-testid="agent-append-to-draft"
              onClick={() => onCaptureCheckpoint(message.content.trim())}
            >
              <Icon icon={FilePlus2} className="size-3.5" iconClassName="size-3.5" />
              追加到草稿
            </Button>
          ) : null}
        </div>
      ) : null}
    </li>
  )
}

/** 保存笔记：宽弹窗预览 → 编辑 → 确认。写入走既有笔记 owner（幂等 noteId）。 */
function NoteDraftEditor({ note }: { note: AgentNoteDraft }) {
  const navigate = useNavigate()
  const [title, setTitle] = useState(note.title)
  const [body, setBody] = useState(note.body)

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
    agentSession.closeNoteDraft()
    navigate(WORKSPACE_PATH)
  }

  function handleOpenChange(open: boolean) {
    if (!open && save.status !== 'saving') {
      agentSession.closeNoteDraft()
    }
  }

  return createPortal(
    <Dialog
      open
      onOpenChange={handleOpenChange}
      title="保存为笔记"
      description="确认或微调标题与正文后保存，保存后可直接打开继续编辑。"
      className="max-w-xl"
      data-testid="agent-note-draft"
      footer={
        <>
          <span data-testid="agent-note-state" className="mr-auto text-xs text-[var(--secondary)]">
            {stateLabel}
          </span>
          <Button
            type="button"
            variant="ghost"
            onClick={() => agentSession.closeNoteDraft()}
            disabled={save.status === 'saving'}
          >
            {save.status === 'saved' ? '关闭' : '取消'}
          </Button>
          {storedNote ? (
            <Button type="button" variant="secondary" onClick={openSavedNote} data-testid="agent-note-open">
              打开笔记
            </Button>
          ) : null}
          <Button
            type="button"
            variant="primary"
            onClick={() => void agentSession.saveNote()}
            // 只有「保存中」与「全部完成」不可点；关联待重试、内容冲突、失败都可以再点一次。
            disabled={save.status === 'saving' || save.status === 'saved'}
          >
            {buttonLabel}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="space-y-2">
          <label className="block text-detail font-medium text-[var(--ink)]" htmlFor="agent-note-title">
            标题
          </label>
          <input
            id="agent-note-title"
            value={title}
            onChange={(event) => {
              setTitle(event.target.value)
              agentSession.updateNoteDraft({ title: event.target.value })
            }}
            className="w-full rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
          />
        </div>
        <div className="space-y-2">
          <label className="block text-detail font-medium text-[var(--ink)]" htmlFor="agent-note-body">
            正文
          </label>
          <textarea
            id="agent-note-body"
            value={body}
            rows={10}
            onChange={(event) => {
              setBody(event.target.value)
              agentSession.updateNoteDraft({ body: event.target.value })
            }}
            className="w-full resize-y rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-sm leading-6 text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
          />
        </div>
        {save.status === 'saved' ? (
          <div
            role="status"
            data-testid="agent-note-saved-toast"
            className="flex items-center gap-2 rounded-control border border-[var(--brand-border)] bg-[var(--brand-blue-soft)] px-3 py-2 text-detail text-[var(--ink)]"
          >
            <Icon icon={CheckCircle2} className="size-4 shrink-0 text-[var(--primary)]" iconClassName="size-4" />
            <span>已保存到笔记，点击下方「打开笔记」即可直接前往编辑。</span>
          </div>
        ) : null}
        {message ? (
          <p role="alert" data-testid="agent-note-error" className="text-detail text-[var(--error-text)]">
            {message}
          </p>
        ) : null}
      </div>
    </Dialog>,
    document.body,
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

function RunElapsedSuffix({ active }: { active: boolean }) {
  const [elapsedSeconds, setElapsedSeconds] = useState(0)

  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => {
      setElapsedSeconds((current) => current + 1)
    }, 1000)
    return () => window.clearInterval(timer)
  }, [active])

  if (!active || elapsedSeconds <= 0) return null

  return (
    <span
      data-testid="agent-run-elapsed"
      className="tabular-nums text-[var(--secondary)]"
    >
      {' · '}已用 {elapsedSeconds}s
      {elapsedSeconds >= 10 ? ' · 模型思考中，可随时停止' : ''}
    </span>
  )
}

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

/** 单独按 runId 挂载的流式正文：每轮新对话从 0 字顺滑显现，不受上一轮长度残留影响。 */
function StreamingReply({ text, active }: { text: string; active: boolean }) {
  const displayed = useSmoothStreamText(text, active)
  if (!displayed) return null
  return (
    <div className="chat-turn-enter min-w-0 text-[var(--ink)]" data-testid="agent-reply">
      <MarkdownText
        className="space-y-3 break-words text-sm leading-[1.75] text-[var(--ink)]"
        text={displayed}
      />
    </div>
  )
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
    sending,
    context,
    activeReviewBasis,
    toolActions,
    actionFeedback,
    note,
    error,
    blockedRunId,
    teachingMode,
    artifactIds,
  } = useAgentSession()
  const routeThreadId = useMatch('/threads/:threadId')?.params.threadId ?? null
  const location = useLocation()
  const navigate = useNavigate()
  // 与线程提醒共用同一条「选中的线程 / 中央所在线程」对齐规则。
  const { inThread, activeThreadMatches, threadId } = useAgentThreadScope()
  const bridge = useThreadWorkbenchBridge()
  const scrollContainerRef = useRef<HTMLDivElement | null>(null)
  const replyEndRef = useRef<HTMLDivElement | null>(null)
  const lastScrolledTokenRef = useRef(0)
  // 「待判断」与「本来就不判定」是两件事，提示文案在 `reviewBasisNotice` 一处决定。
  const basisNotice = reviewBasisNotice(activeReviewBasis)

  const switchingThread = Boolean(
    routeThreadId && !coachThreadReady(routeThreadId, context.selection.studyThreadId),
  )
  const visibleMessages = switchingThread ? [] : messages
  const visibleConversationId = switchingThread ? null : conversationId
  const visibleSnapshot = switchingThread ? null : snapshot
  const events = visibleSnapshot?.events ?? []
  const reply = runEventText(events)
  const threadScoped = inThread && activeThreadMatches
  const serverArtifactRefs = useConversationArtifactRefs(
    !switchingThread && !threadScoped && artifactIds.length > 0 && visibleConversationId?.trim()
      ? visibleConversationId
      : null,
  )
  const conversationArtifacts = switchingThread || threadScoped
    ? []
    : collectAgentArtifacts(artifactIds, messages, events, serverArtifactRefs)
  const isGlobalScope = !inThread && context.selection.scope === 'global'

  function openArtifactCard(artifactId: string) {
    if (threadScoped && threadId) {
      agentSession.markArtifactsViewed()
      threadWorkbenchBridge.openArtifact(threadId, artifactId)
      return
    }
    const found = conversationArtifacts.find((item) => item.artifactId === artifactId)
    const ref = found ? artifactContentRef(found) : { kind: 'openui' as const, id: artifactId }
    if (found?.title) reportTabTitle(ref, found.title)
    openContent(ref)
    if (location.pathname !== WORKSPACE_PATH) void navigate(WORKSPACE_PATH)
  }

  // 终态判据与服务端常量同源（`TERMINAL_RUN_STATES`），不再另写一份枚举。
  const canStop = Boolean(visibleSnapshot && !TERMINAL_RUN_STATES.has(visibleSnapshot.state))
  const canQuickReply = !(
    sending ||
    runBlocksSending(visibleSnapshot) ||
    context.loading ||
    context.stale ||
    Boolean(context.error)
  )
  const visibleToolActions = toolActions.filter(isLearnerVisibleToolAction)

  const { autoScrollPaused, handleScroll, scrollToBottom } = useStreamingAutoscroll({
    containerRef: scrollContainerRef,
    endRef: replyEndRef,
    contentKey: `${visibleMessages.length}:${visibleSnapshot?.runId ?? ''}:${reply.length}`,
  })

  useEffect(() => {
    // 面板被重新打开/请求聚焦时先落到底部：用户要看的正是最新那条。
    if (focusToken === 0 || focusToken === lastScrolledTokenRef.current) return
    lastScrolledTokenRef.current = focusToken
    if (typeof replyEndRef.current?.scrollIntoView === 'function') {
      replyEndRef.current.scrollIntoView({ block: 'nearest' })
    }
  }, [focusToken])

  // Once the durable transcript contains this run's reply, the streamed copy is a
  // duplicate: the stored message is the fact.
  const runId = visibleSnapshot?.runId
  const transcriptHasRun = Boolean(
    runId &&
      visibleMessages.some(
        (message) =>
          message.role === 'assistant' &&
          message.refs.some(
            (ref) => ref.kind === 'agent_run' && ref.runId === runId,
          ),
      ),
  )

  const quickPrompts = suggestedPrompts(teachingMode, inThread).slice(0, 3)
  let latestAssistantId: string | null = null
  for (let i = visibleMessages.length - 1; i >= 0; i -= 1) {
    if (visibleMessages[i].role === 'assistant') {
      latestAssistantId = visibleMessages[i].id
      break
    }
  }

  return (
    <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
    <div
      ref={scrollContainerRef}
      onScroll={handleScroll}
      data-testid="agent-messages"
      className="min-h-0 min-w-0 flex-1 space-y-3 overflow-y-auto overflow-x-hidden overscroll-contain px-4 pt-4 pb-6 text-sm"
    >
      <p
        className={visibleMessages.length > 0 || switchingThread ? 'sr-only' : 'text-xs text-[var(--secondary)]'}
        data-testid="agent-conversation-state"
      >
        {visibleConversationId && (!inThread || visibleMessages.length)
          ? '已恢复这次对话，可以接着问。'
          : '还没有对话，发送后开始。'}
      </p>
      {isGlobalScope && visibleMessages.length > 0 ? (
        <p
          data-testid="agent-global-history-note"
          className="rounded-control border border-[var(--border-soft)] bg-[var(--surface-soft)] px-3 py-2 text-xs text-[var(--secondary)]"
        >
          全局历史对话 · 不绑定当前线程
        </p>
      ) : null}
      <AgentThreadNotices />
      {switchingThread ? (
        <p
          data-testid="agent-thread-switching"
          className="rounded-control border border-[var(--border-soft)] bg-[var(--surface-soft)] px-3 py-2 text-detail text-[var(--secondary)]"
        >
          正在切换线程上下文…
        </p>
      ) : null}
      {!switchingThread && restoring ? (
        <div className="flex items-center gap-2 text-detail text-[var(--secondary)]">
          <Spinner size="sm" />
          <span>正在读取之前的对话…</span>
        </div>
      ) : null}
      {!switchingThread && transcriptError ? (
        <p role="status" className="rounded-control border border-[var(--border)] bg-[var(--surface-soft)] px-3 py-2 text-detail text-[var(--secondary)]">
          {transcriptError}
        </p>
      ) : null}
      {visibleMessages.length ? (
        <ol className="space-y-3" data-testid="agent-transcript">
          {visibleMessages.map((message, index) => (
            <MessageBubble
              key={message.id}
              message={message}
              isFirst={index === 0}
              isLatestAssistant={message.id === latestAssistantId}
              canQuickReply={canQuickReply}
              routeThreadId={routeThreadId}
              onSaveNote={(item) => agentSession.openNoteDraft(item)}
              onQuickSend={(text) => {
                void agentSession.send(text)
              }}
              onFillDraft={(text) => {
                agentSession.setDraft(text)
                document.getElementById('agent-input')?.focus()
              }}
              onExpandQuickReply={scrollToBottom}
              onCaptureCheckpoint={
                inThread && activeThreadMatches ? bridge.onCaptureCheckpoint : null
              }
            />
          ))}
        </ol>
      ) : null}
      {visibleSnapshot ? (
        <div className="space-y-3 pt-1">
          {!transcriptHasRun && reply ? (
            <StreamingReply key={visibleSnapshot.runId} text={reply} active={canStop} />
          ) : null}
          <div
            className={
              visibleSnapshot.state === 'completed' && transcriptHasRun && !visibleSnapshot.error
                ? 'sr-only'
                : 'flex flex-wrap items-center justify-between gap-2 py-1'
            }
          >
            <p className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-detail text-[var(--secondary)]" data-testid="agent-run-state" data-state={visibleSnapshot.state}>
              {canStop ? <span className="chat-thinking-dot shrink-0" aria-hidden="true" /> : null}
              <span className={canStop ? 'chat-shimmer-text min-w-0' : 'min-w-0 truncate'}>
                {canStop &&
                (visibleSnapshot.state === 'queued' || visibleSnapshot.state === 'running') &&
                !transcriptHasRun &&
                !reply.trim() &&
                visibleToolActions.length > 0
                  ? '正在结合当前内容准备回复…'
                  : (RUN_STATE_LABELS[visibleSnapshot.state] ?? '处理中…')}
                {visibleSnapshot.error ? ` · ${visibleSnapshot.error}` : ''}
              </span>
              {canStop &&
              (visibleSnapshot.state === 'queued' || visibleSnapshot.state === 'running') &&
              !transcriptHasRun &&
              !reply.trim() ? (
                <RunElapsedSuffix key={visibleSnapshot.runId} active />
              ) : null}
            </p>
          </div>
          {basisNotice ? (
            <p
              data-testid={basisNotice.testId}
              className="text-detail text-[var(--secondary)]"
            >
              {basisNotice.text}
            </p>
          ) : null}
          {visibleSnapshot.state === 'awaiting_confirmation' || visibleToolActions.length > 0 ? (
            <ToolActionPanel
              toolActions={visibleToolActions}
              feedback={actionFeedback}
              awaitingConfirmation={visibleSnapshot.state === 'awaiting_confirmation'}
              runState={visibleSnapshot.state}
              eventsComplete={visibleSnapshot.eventsComplete}
              onConfirm={(actionId) => void agentSession.confirmToolAction(actionId)}
              onReject={(actionId) => void agentSession.rejectToolAction(actionId)}
            />
          ) : null}
          {visibleSnapshot.run?.errorMessage ? (
            <p data-testid="agent-run-error" className="rounded-control border border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-detail text-[var(--error-text)]">
              {visibleSnapshot.run.errorMessage}
            </p>
          ) : null}
          {visibleSnapshot.run?.historyOmitted || visibleSnapshot.run?.historyHasOlder ? (
            <p data-testid="agent-history-budget" className="text-detail text-[var(--secondary)]">
              这次只发送了最近 {visibleSnapshot.run?.historyMessages ?? 0} 条消息；
              更早的 {visibleSnapshot.run?.historyOmitted ?? 0} 条以上没有发送。
            </p>
          ) : null}
        </div>
      ) : !switchingThread && visibleMessages.length === 0 ? (
        <div className="space-y-3 rounded-panel border border-[var(--border-soft)] bg-[var(--surface)] p-4">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-control border border-[var(--border)] bg-[var(--panel-bg)] text-[var(--secondary)]">
              <Icon icon={Bot} className="size-4" iconClassName="size-4" />
            </span>
            <span className="text-sm font-semibold text-[var(--ink)]">开始和教练对话</span>
          </div>
          <p data-testid="agent-empty-guidance" className="break-words text-detail leading-relaxed text-[var(--secondary)]">
            在这里向教练提问、检查草稿或请求出题。简短回复会直接显示在这里，长图解与笔记会在中央工作区打开。
          </p>
          {quickPrompts.length > 0 ? (
            <div className="space-y-2 pt-1">
              <p className="text-xs text-[var(--secondary)]">点一项填入输入框，可修改后再发：</p>
              <div className="flex flex-wrap gap-2">
                {quickPrompts.map((item) => (
                  <button
                    key={item.label}
                    type="button"
                    title={item.prompt}
                    onClick={() => agentSession.setDraft(item.prompt)}
                    className="rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 text-left text-xs font-medium text-[var(--ink)] transition-colors duration-[var(--duration-micro)] hover:border-[var(--border-strong)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}
      <AgentConversationArtifacts
        artifacts={conversationArtifacts}
        threadId={threadScoped ? threadId : null}
        threadRevision={threadScoped ? bridge.threadRevision : null}
        onRefreshThread={threadScoped ? bridge.onRefreshBundle : null}
        onOpenArtifact={openArtifactCard}
      />
      {note ? <NoteDraftEditor key={note.runId} note={note} /> : null}
      {error ? (
        <div role="alert" className="space-y-2 rounded-card border border-[var(--error-border)] bg-[var(--error-bg)] p-3 text-detail text-[var(--error-text)]">
          <p>{error}</p>
          {blockedRunId ? (
            <Button
              variant="secondary"
              className="h-8 min-h-0 px-3 text-xs"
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
        className="absolute right-4 bottom-3 h-8 min-h-0 rounded-full px-3 text-xs shadow-panel"
      >
        <Icon icon={ArrowDown} className="size-3.5" iconClassName="size-3.5" />
        回到底部
      </Button>
    ) : null}
    </div>
  )
}
