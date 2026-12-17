import { Check, CheckCircle2, ShieldAlert, X } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import type { ToolActionFeedback } from '@/lib/agent/session-store'
import {
  describeActionState,
  describeTool,
  isLearnerVisibleToolAction,
  type ToolActionPreview,
  type ToolActionView,
} from '@/lib/agent/tool-actions'
import { TERMINAL_RUN_STATES, type RunState } from '@/lib/clients/agent'

/**
 * 确认前的变更预览：让用户**逐字**看到要写进去的内容。
 *
 * 为什么不是摘要：一次写入有副作用，而 160 字的单行 JSON 既看不到完整正文，
 * 也看不出到底改了哪几个字段。这里直接放服务端校验后的可见标题/正文（或具体 patch
 * 字段），长内容在固定高度里滚动，全文仍在 DOM 里可核对。
 *
 * 只展示内容，不做判定：不预选「接受」、不推断是否安全、不声称已保存。
 */
function ActionPreview({ preview }: { preview: ToolActionPreview }) {
  if (preview.kind === 'note-create') {
    return (
      <div
        data-testid="agent-action-preview"
        data-preview-kind="note-create"
        className="space-y-1 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] p-2"
      >
        <p className="text-[var(--secondary)]">会新建一篇笔记</p>
        <p
          data-testid="agent-action-preview-title"
          className="whitespace-pre-wrap break-words font-medium text-[var(--ink)]"
        >
          {preview.title || '（没有标题）'}
        </p>
        <p className="text-[var(--secondary)]">正文（{preview.body.length} 字）</p>
        <div
          data-testid="agent-action-preview-body"
          className="max-h-56 overflow-auto whitespace-pre-wrap break-words rounded-control bg-[var(--surface-soft)] px-2 py-1 leading-5 text-[var(--ink)]"
        >
          {preview.body || '（正文为空）'}
        </div>
      </div>
    )
  }

  return (
    <div
      data-testid="agent-action-preview"
      data-preview-kind="note-patch"
      className="space-y-1 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] p-2"
    >
      <p className="text-[var(--secondary)]">
        会改动这篇笔记：
        <span className="break-all text-[var(--ink)]">{preview.noteId ?? '（未给出标识）'}</span>
        {preview.expectedRevision !== null ? ` · 基于版本 ${preview.expectedRevision}` : ''}
      </p>
      {preview.fields.map((field) => (
        <div key={field.field} data-testid={`agent-action-preview-field-${field.field}`}>
          <p className="text-[var(--secondary)]">
            {field.field === 'title' ? '新的标题' : '新的正文'}
            {field.field === 'body' ? `（${field.value.length} 字）` : ''}
          </p>
          <div className="max-h-56 overflow-auto whitespace-pre-wrap break-words rounded-control bg-[var(--surface-soft)] px-2 py-1 leading-5 text-[var(--ink)]">
            {field.value || '（清空）'}
          </div>
        </div>
      ))}
    </div>
  )
}

/**
 * 动作面板：run 停下来等用户决定，或刚从服务端拿到这个动作的结果。
 *
 * 三类事实各自说话，不混在一起：
 * - **提议**（`tool_proposed`）：让人知道「要改什么」，只有带服务端 `actionId`
 *   的那一条才出现「接受/拒绝」；
 * - **这次决定**（confirm/reject 的 HTTP 响应）：只说「已确认，等结果」或「已拒绝」，
 *   绝不宣布「改好了」；
 * - **执行结果**（`tool_result` 的 applied / already_applied / failed）：这才是
 *   「改动完成/没有完成」的唯一来源。
 *
 * 关于 `callId`：它只用于关联遥测与展示（`data-call-id`），**不参与任何命令**。
 * 没有 `actionId` 的动作不会出现可点按钮。
 */
export function ToolActionPanel({
  toolActions,
  feedback,
  awaitingConfirmation,
  runState,
  eventsComplete,
  onConfirm,
  onReject,
}: {
  toolActions: ToolActionView[]
  feedback: ToolActionFeedback | null
  awaitingConfirmation: boolean
  runState: RunState | null
  /**
   * 终态 run 的事件流是否已经读全（来自 run tracker）。
   *
   * 没读全时不把「事件里没有 applied」说成「确认没有带来执行结果」：那是否定事实，
   * 而缺的恰好可能是终态前落地的 applied 回执（PR #860 W2）。
   */
  eventsComplete: boolean
  onConfirm: (actionId: string) => void
  onReject: (actionId: string) => void
}) {
  const visibleActions = toolActions.filter(isLearnerVisibleToolAction)
  if (!awaitingConfirmation && visibleActions.length === 0) return null
  const working = feedback?.status === 'working' ? feedback.actionId : null
  const nothingToShow = visibleActions.length === 0
  const runTerminal = runState !== null && TERMINAL_RUN_STATES.has(runState)
  const runIncomplete = runTerminal && !eventsComplete
  return (
    <section
      data-testid="agent-tool-actions"
      data-state={awaitingConfirmation ? 'awaiting_confirmation' : 'settled'}
      aria-label={awaitingConfirmation ? '等待确认的改动' : '这次对话里的内容改动'}
      className={
        awaitingConfirmation
          ? 'space-y-3 rounded-card border border-[var(--warning-border)] bg-[var(--warning-bg)] p-3 text-xs'
          : 'space-y-3 rounded-card border border-[var(--brand-border)] bg-[var(--brand-blue-soft)] p-3 text-xs'
      }
    >
      <p className="flex items-center gap-2 font-semibold text-[var(--ink)]">
        <Icon
          icon={awaitingConfirmation ? ShieldAlert : CheckCircle2}
          className={
            awaitingConfirmation
              ? 'size-4 shrink-0 text-[var(--warning-text)]'
              : 'size-4 shrink-0 text-[var(--primary)]'
          }
          iconClassName="size-4"
        />
        <span>{awaitingConfirmation ? '教练想改动你的学习内容，需要你确认' : '这次对话里的内容改动'}</span>
      </p>
      {nothingToShow ? (
        <p className="leading-5 text-[var(--secondary)]">
          这次对话停在等待确认，但还没有读到要改动什么；如果一直停在这里，可以点「停止」。
        </p>
      ) : (
        <ul className="space-y-3">
          {visibleActions.map((action) => {
            const state = describeActionState(action, { runTerminal, eventsComplete })
            const busy = working === action.actionId
            // 只有「这次对话仍在等确认」才给按钮：运行已经往下走了，再点也只是
            // 让服务端拒一次（RUN_CANCELLED / 已处理），那不是用户需要的动作。
            const canDecide =
              awaitingConfirmation && action.status === 'proposed' && Boolean(action.actionId)
            return (
              <li
                key={action.key}
                data-testid="agent-tool-action"
                data-status={action.status}
                data-action-id={action.actionId || undefined}
                data-fact-source={action.factSource}
                data-linked-by={action.linkedBy ?? undefined}
                data-call-id={action.callId ?? undefined}
                className="space-y-1 border-t border-[var(--border-soft)] pt-2 first:border-t-0 first:pt-0"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="font-medium text-[var(--ink)]" title={action.tool ?? undefined}>
                    {describeTool(action.tool)}
                  </p>
                  <span
                    data-testid="agent-action-state"
                    data-tone={state.tone}
                    className={
                      state.tone === 'failed'
                        ? 'rounded-control border border-[var(--error-border)] bg-[var(--error-bg)] px-2 py-1 font-medium text-[var(--error-text)]'
                        : 'rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 font-medium text-[var(--secondary)]'
                    }
                  >
                    {state.label}
                  </span>
                </div>
                {/* 有预览时「对象 + 版本」已经在预览里；不重复两遍同一事实。 */}
                {action.target && !action.preview ? (
                  <p
                    data-testid="agent-action-target"
                    className="break-all leading-5 text-[var(--secondary)]"
                  >
                    要改的内容：{action.target.resourceId}
                    {action.target.expectedRevision !== null
                      ? ` · 基于版本 ${action.target.expectedRevision}`
                      : ''}
                  </p>
                ) : null}
                {action.preview ? (
                  <ActionPreview preview={action.preview} />
                ) : action.summary ? (
                  <p className="break-all leading-5 text-[var(--secondary)]">{action.summary}</p>
                ) : null}
                {action.detail ? (
                  <p
                    data-testid="agent-action-detail"
                    className="leading-5 text-[var(--error-text)]"
                  >
                    {action.detail}
                  </p>
                ) : null}
                {action.resultNote ? (
                  <p data-testid="agent-action-result" className="leading-5 text-[var(--secondary)]">
                    结果：{action.resultNote}
                  </p>
                ) : null}
                {canDecide ? (
                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    <Button
                      type="button"
                      variant="primary"
                      className="h-8 min-h-0 px-3 text-xs"
                      data-testid="agent-action-confirm"
                      disabled={busy}
                      onClick={() => onConfirm(action.actionId)}
                    >
                      <Icon icon={Check} className="size-3.5" iconClassName="size-3.5" />
                      {busy ? '处理中…' : '接受'}
                    </Button>
                    <Button
                      type="button"
                      variant="secondary"
                      className="h-8 min-h-0 px-3 text-xs"
                      data-testid="agent-action-reject"
                      disabled={busy}
                      onClick={() => onReject(action.actionId)}
                    >
                      <Icon icon={X} className="size-3.5" iconClassName="size-3.5" />
                      拒绝
                    </Button>
                  </div>
                ) : action.status === 'proposed' && action.actionId && runIncomplete ? (
                  <p
                    data-testid="agent-action-incomplete"
                    className="leading-5 text-[var(--secondary)]"
                  >
                    这次运行已经结束，但事件记录还没读全：暂时不能判断这条提议有没有执行。
                  </p>
                ) : action.status === 'proposed' && action.actionId ? (
                  <p
                    data-testid="agent-action-orphan"
                    className="leading-5 text-[var(--secondary)]"
                  >
                    这次对话已经不在等待确认：这条提议只是未执行的草稿，不会再执行，也没有写入任何内容；
                    需要的话请重新提出要求。
                  </p>
                ) : action.status === 'proposed' ? (
                  <p
                    data-testid="agent-action-missing-id"
                    className="leading-5 text-[var(--secondary)]"
                  >
                    这是模型的工具调用记录（没有确认凭据），不在这里处理；需要你确认的改动会单独出现。
                  </p>
                ) : null}
                {action.status === 'confirmed' && runTerminal && runIncomplete ? (
                  <p
                    data-testid="agent-action-incomplete"
                    className="leading-5 text-[var(--secondary)]"
                  >
                    这次运行已经结束，但事件记录还没读全：暂时不能判断这次确认有没有写入任何内容；
                    它不会自动重试或重复写入。
                  </p>
                ) : null}
                {action.status === 'confirmed' && runTerminal && !runIncomplete ? (
                  <p
                    data-testid="agent-action-interrupted"
                    className="leading-5 text-[var(--secondary)]"
                  >
                    这次运行已经结束：确认没有带来执行结果，也不会自动重试或重复写入；
                    需要的话请重新提出这条改动。
                  </p>
                ) : null}
                {action.requestUncertain ? (
                  <p
                    data-testid="agent-action-uncertain"
                    className="leading-5 text-[var(--secondary)]"
                  >
                    这次决定是否已经送达还不确定，不会自动重发；请看下面的状态说明。
                  </p>
                ) : null}
              </li>
            )
          })}
        </ul>
      )}
      {feedback ? (
        <p
          role={feedback.status === 'failed' ? 'alert' : 'status'}
          data-testid="agent-action-feedback"
          data-status={feedback.status}
          className="leading-5 text-[var(--secondary)]"
        >
          {feedback.status === 'working' ? '正在把你的决定告诉本地服务…' : feedback.message}
        </p>
      ) : null}
    </section>
  )
}

