import { useEffect, useRef, useSyncExternalStore } from 'react'
import { Send, Square } from 'lucide-react'
import { useLocation, useMatch } from 'react-router-dom'

import { AgentTranscript } from '@/components/layout/AgentTranscript'
import { LearningContextSection } from '@/components/layout/AgentLearningContext'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { agentSession, type AgentDetachReason } from '@/lib/agent/session-store'
import { coachThreadReady, useAgentSession } from '@/lib/agent/use-agent-session'
import { runBlocksSending, runHasNotFinished } from '@/lib/clients/agent-runs'
import { currentShellRouteFamily } from '@/lib/chrome/shell-route'
import { getChromeLayout } from '@/lib/chrome/layout-preferences'
import { cn } from '@/lib/utils'

/**
 * 输入区与发送生命周期：草稿、发送、停止，以及对话的恢复/挂卸载上报。
 * **不持任何生命周期**：状态全在 `lib/agent/session-store`，本组件只订阅并调用它。
 *
 * 建议问法（预设问题）不在这里：入口在标题行的「⋯」菜单（`CoachPanelHeader`），
 * 这里只负责把填进来的文本显示出来。
 *
 * 卸载不是“关闭面板”：外层换成设置布局时也会卸载，那时 run 必须继续被跟踪。
 * 所以卸载清理只上报“我因为什么不在了”，由 store 决定是否保留：
 * - 外壳已切到设置族 → `'navigation'`：保留草稿、继续轮询；
 * - 其它（用户点关闭 / Esc / 卸载整棵应用）→ `'panel-closed'`：既有契约 W-1，
 *   停止轮询、中止在途 `createRun` 并丢弃它的结果。
 */
export function AgentComposer({ focusToken = 0 }: { focusToken?: number }) {
  const location = useLocation()
  // 本组件只取一份快照；标题行、消息区与笔记区各自订阅同一条通道，不重复订阅。
  const { sending, run: snapshot, context } = useAgentSession()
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

  useEffect(() => {
    // 恢复上次对话一次（StrictMode 双执行由 store 的幂等保证）；线程页由
    // StudyThreadPage 的 bindStudyThread 决定恢复哪条对话。
    if (!location.pathname.startsWith('/threads/')) {
      void agentSession.recover()
    }
    return () => {
      const reason: AgentDetachReason =
        currentShellRouteFamily() === 'settings'
          ? 'navigation'
          : getChromeLayout().agentOpen
            ? 'crash'
            : 'panel-closed'
      agentSession.detach(reason)
    }
  }, [location.pathname])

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

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <LearningContextSection />
      <AgentTranscript focusToken={focusToken} />
      <form
        className="shrink-0 space-y-2 border-t border-[var(--border)] p-3"
        onSubmit={(event) => {
          event.preventDefault()
          void submit()
        }}
      >
        {context.selection.submissionRef && (
          <div className="flex flex-wrap items-start gap-2 rounded-lg border border-[var(--border)] p-2 text-xs">
            <details className="min-w-0 flex-1">
              <summary className="cursor-pointer">本条消息引用的作答</summary>
              <p className="mt-1 max-h-44 overflow-auto whitespace-pre-wrap break-words">
                {context.preview?.thread?.referencedSubmission?.text ??
                  (context.loading ? '正在读取原作答…' : '原作答暂不可用。')}
              </p>
            </details>
            <button type="button" disabled={sending} onClick={() => void agentSession.removeSubmissionRef()}>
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
          className="w-full resize-none rounded-card border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] placeholder:text-[var(--secondary)] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--ring)]"
        />
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="primary"
            type="submit"
            className="px-3"
            disabled={!canSend}
          >
            <Icon icon={Send} />{sending ? '发送中…' : '发送'}
          </Button>
          <Button
            type="button"
            variant="secondary"
            className={cn(
              'px-3',
              canStop && 'border-[var(--error-border)] text-[var(--error-text)] hover:bg-[var(--error-bg)]',
            )}
            onClick={() => void agentSession.stop()}
            disabled={!canStop}
          >
            <Icon icon={Square} iconClassName="fill-current" />停止
          </Button>
          {/* 与设计 A 的底栏一致：草稿只在本次工作台会话内保留，不落盘、不跨会话。 */}
          <span className="ml-auto text-xs text-[var(--secondary)]" data-testid="agent-session-note">仅本次工作台会话</span>
        </div>
        {runNotFinished ? (
          <p role="status" data-testid="agent-run-active-notice" className="text-xs leading-5 text-[var(--secondary)]">
            {stopRequested
              ? '已经请求停止这一条：现在可以继续输入，它的真实结果仍以服务端为准。'
              : snapshot?.state === 'awaiting_confirmation'
                ? '这条回复在等你确认内容改动：确认或拒绝后，才能发送下一条。'
                : '教练还在回复上一条：等它完成，或先点“停止”再发送。'}
          </p>
        ) : null}
        {context.stale ? (
          <p role="status" data-testid="agent-send-blocked" className="text-xs leading-5 text-[var(--secondary)]">
            学习上下文已更新：先在上方确认，再发送。
          </p>
        ) : null}
      </form>
    </div>
  )
}