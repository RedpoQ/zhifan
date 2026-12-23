import { useEffect, useMemo, useRef, useSyncExternalStore } from 'react'
import { Send, Square } from 'lucide-react'
import { useMatch } from 'react-router-dom'

import { AgentTranscript } from '@/components/layout/AgentTranscript'
import { CoachFollowUpCard } from '@/components/layout/CoachFollowUpCard'
import { LearningContextSection } from '@/components/layout/AgentLearningContext'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { Kbd } from '@/components/ui/kbd'
import { Spinner } from '@/components/ui/spinner'
import { parseCoachFollowUp } from '@/lib/agent/follow-up-options'
import { agentSession, isFinishedMessage } from '@/lib/agent/session-store'
import { coachThreadReady, useAgentSession } from '@/lib/agent/use-agent-session'
import { formatPlatformShortcut } from '@/lib/chrome/shell-layout'
import { runBlocksSending, runHasNotFinished } from '@/lib/clients/agent-runs'
import { cn } from '@/lib/utils'

/**
 * 输入区：草稿、发送、停止。会话恢复由外层面板触发，不依赖输入区是否可用。
 * **不持任何生命周期**：状态全在 `lib/agent/session-store`，本组件只订阅并调用它。
 *
 * 建议问法（预设问题）不在这里：入口在标题行的「⋯」菜单（`CoachPanelHeader`），
 * 这里只负责把填进来的文本显示出来。
 */
export function AgentComposer({ focusToken = 0 }: { focusToken?: number }) {
  // 本组件只取一份快照；标题行、消息区与笔记区各自订阅同一条通道，不重复订阅。
  const { sending, run: snapshot, context, messages } = useAgentSession()
  const draft = useSyncExternalStore(agentSession.subscribeDraft, agentSession.getDraft)
  const thread = context.selection.studyThreadId ?? null
  const routeThread = useMatch('/threads/:threadId')?.params.threadId
  const awaitingThread = !coachThreadReady(routeThread, thread)
  const inputRef = useRef<HTMLTextAreaElement | null>(null)
  const lastFocusedTokenRef = useRef(0)

  useEffect(() => {
    // 打开面板/请求聚焦时把焦点交给输入框；滚动落底由消息区自己负责。
    if (focusToken === 0 || focusToken === lastFocusedTokenRef.current) return
    lastFocusedTokenRef.current = focusToken
    inputRef.current?.focus()
  }, [focusToken])

  async function submit() {
    const isCurrent = () => (agentSession.getSnapshot().context.selection.studyThreadId ?? null) === thread
      && agentSession.getDraft() === draft
    if (awaitingThread || !isCurrent()) return
    const accepted = await agentSession.send(draft)
    // 等待回复时可能已切换线程，或正在写下一句；只清空刚刚提交的原草稿。
    if (accepted && isCurrent()) agentSession.setDraft('')
  }

  // 轮询只在当前 run 未到终态时进行；一条 run 结束前不允许再发一条，
  // 否则前一条就再也看不见、也无法从 UI 取消。
  // 用户点过“停止”就不再拦发送：输入不等取消请求的网络往返（D-05）。
  // 「能不能发」与「run 是否真的结束」是两件事，判据在 `agent-runs`。
  const runNotFinished = runHasNotFinished(snapshot)
  const runBlocking = runBlocksSending(snapshot)
  const stopRequested = runNotFinished && (snapshot?.cancelRequested ?? false)

  const canSend = !(
    awaitingThread ||
    sending ||
    runBlocking ||
    !draft.trim() ||
    context.loading ||
    context.stale ||
    Boolean(context.error)
  )
  const canStop = runNotFinished && !stopRequested
  const canQuickReply = !(
    awaitingThread ||
    sending ||
    runBlocking ||
    context.loading ||
    context.stale ||
    Boolean(context.error)
  )
  const latestFollowUp = useMemo(() => {
    if (awaitingThread) return null
    const lastAssistant = [...messages].reverse().find((item) => item.role === 'assistant')
    if (!lastAssistant || !isFinishedMessage(lastAssistant)) return null
    const parsed = parseCoachFollowUp(lastAssistant.content)
    if (parsed.questions.length === 0) return null
    return { messageId: lastAssistant.id, questions: parsed.questions }
  }, [awaitingThread, messages])

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <LearningContextSection />
      <AgentTranscript focusToken={focusToken} />
      {latestFollowUp && !runNotFinished ? (
        <CoachFollowUpCard
          key={latestFollowUp.messageId}
          questions={latestFollowUp.questions}
          disabled={!canQuickReply}
          onSend={(text) => {
            void agentSession.send(text)
          }}
          onFillDraft={(text) => {
            agentSession.setDraft(text)
            inputRef.current?.focus()
          }}
        />
      ) : null}
      <form
        className="shrink-0 space-y-2 border-t border-[var(--border-soft)] bg-[var(--panel-bg)] p-3"
        onSubmit={(event) => {
          event.preventDefault()
          void submit()
        }}
      >
        <div className="overflow-hidden rounded-panel border border-[var(--field-border)] bg-[var(--panel-bg)] shadow-card transition-[border-color,box-shadow] duration-[var(--duration-micro)] ease-[var(--ease-desktop)] focus-within:border-[var(--primary)] focus-within:ring-2 focus-within:ring-[var(--ring)]/20">
          {context.selection.submissionRef && (
            <div className="flex flex-wrap items-start gap-2 border-b border-[var(--border-soft)] bg-[var(--surface)] px-3 py-2 text-xs">
              <details className="min-w-0 flex-1">
                <summary className="cursor-pointer font-medium text-[var(--ink)]">本条消息引用的作答</summary>
                <p className="mt-1 max-h-44 overflow-auto whitespace-pre-wrap break-words text-[var(--secondary)]">
                  {context.preview?.thread?.referencedSubmission?.text ??
                    (context.loading ? '正在读取原作答…' : '原作答暂不可用。')}
                </p>
              </details>
              <button
                type="button"
                disabled={sending}
                onClick={() => void agentSession.removeSubmissionRef()}
                className="rounded-control px-2 py-1 text-xs text-[var(--secondary)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
              >
                移除作答引用
              </button>
            </div>
          )}
          <label className="sr-only" htmlFor="agent-input">给教练的消息</label>
          <textarea
            id="agent-input"
            ref={inputRef}
            value={awaitingThread ? '' : draft}
            disabled={awaitingThread}
            aria-keyshortcuts="Control+Enter Meta+Enter"
            onChange={(event) => {
              agentSession.setDraft(event.target.value)
            }}
            onKeyDown={(event) => {
              if (
                event.key === 'Enter' &&
                (event.ctrlKey || event.metaKey) &&
                !event.nativeEvent.isComposing &&
                event.nativeEvent.keyCode !== 229
              ) {
                event.preventDefault()
                if (canSend) {
                  void submit()
                }
              }
            }}
            rows={3}
            placeholder="向教练提问…"
            className="block w-full resize-none border-0 bg-transparent px-4 pt-3 pb-2 text-sm leading-6 text-[var(--ink)] placeholder:text-[var(--secondary)] focus-visible:outline-none"
          />
          <div className="flex flex-nowrap items-center justify-between gap-2 px-3 pb-2 pt-1">
            <div className="flex min-w-0 flex-1 items-center gap-2 overflow-hidden">
              <Kbd className="hidden shrink-0 sm:inline-flex">{formatPlatformShortcut('Enter')}</Kbd>
              {/* 与设计 A 的底栏一致：草稿只在本次工作台会话内保留，不落盘、不跨会话。 */}
              <span className="truncate text-xs text-[var(--secondary)]" data-testid="agent-session-note">
                仅本次工作台会话
              </span>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              {canStop ? (
                <Button
                  type="button"
                  variant="secondary"
                  data-testid="agent-stop-button"
                  className={cn(
                    'h-8 min-h-0 px-3 text-xs',
                    'border-[var(--error-border)] text-[var(--error-text)] hover:bg-[var(--error-bg)]',
                  )}
                  onClick={() => void agentSession.stop()}
                >
                  <Icon icon={Square} className="size-3.5" iconClassName="size-3.5 fill-current" />
                  停止
                </Button>
              ) : (
                <Button
                  variant="primary"
                  type="submit"
                  className="h-8 min-h-0 px-3 text-xs"
                  disabled={!canSend}
                >
                  {sending ? <Spinner size="sm" /> : <Icon icon={Send} className="size-3.5" iconClassName="size-3.5" />}
                  {sending ? '发送中…' : '发送'}
                </Button>
              )}
            </div>
          </div>
        </div>
        {runNotFinished ? (
          <p role="status" data-testid="agent-run-active-notice" className="text-detail leading-5 text-[var(--secondary)]">
            {stopRequested
              ? '已经请求停止这一条：现在可以继续输入，它的真实结果仍以服务端为准。'
              : snapshot?.state === 'awaiting_confirmation'
                ? '这条回复在等你确认内容改动：确认或拒绝后，才能发送下一条。'
                : '教练还在回复上一条：等它完成，或先点“停止”再发送。'}
          </p>
        ) : null}
        {context.stale ? (
          <p role="status" data-testid="agent-send-blocked" className="text-detail leading-5 text-[var(--secondary)]">
            学习上下文已更新：先在上方确认，再发送。
          </p>
        ) : null}
      </form>
    </div>
  )
}