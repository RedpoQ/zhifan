import { useEffect, useRef, useState } from 'react'
import { Bot, Ellipsis, X } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { formatPlatformShortcut } from '@/lib/chrome/shell-layout'
import { agentSession } from '@/lib/agent/session-store'
import { suggestedPrompts } from '@/lib/agent/suggested-prompts'
import { coachThreadReady, useAgentSession } from '@/lib/agent/use-agent-session'
import { TERMINAL_RUN_STATES } from '@/lib/clients/agent'
import { setAgentOpen } from '@/lib/chrome/layout-preferences'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'

/**
 * 教练面板的标题行：线程摘要、当前错因，以及顶部「⋯」菜单。
 *
 * 菜单是面板里**唯一**的一组入口：
 * - 动作与偏好：清空本轮对话、长期追问偏好；
 * - 预设问题：点了只是把一句话填进输入框。它必须被读成「一句可以发出去的话」，
 *   而不是教法切换——教法由 harness 决定，不给用户当控件（#174 裁决、DEF-04）。
 *   区分靠组标题与说明文案，不靠颜色。
 *
 * 只读会话投影，不持状态：清空与否的**资格**由会话事实决定（是否在跑、是否有
 * 未保存的笔记草稿、线程是否与当前面板对齐），这里只把禁用状态呈现出来。
 */
function latestWeakness(learningState: Record<string, unknown> | null | undefined): string | null {
  const observed = learningState?.observed
  if (!observed || typeof observed !== 'object' || !('weaknesses' in observed)) return null
  const { weaknesses } = observed
  if (!weaknesses || typeof weaknesses !== 'object' || !('items' in weaknesses) || !Array.isArray(weaknesses.items)) return null
  const latest: unknown = weaknesses.items[0]
  return latest && typeof latest === 'object' && 'summary' in latest && typeof latest.summary === 'string'
    ? latest.summary.trim() || null
    : null
}

export function CoachPanelHeader({
  threadId,
  promptsAvailable = false,
}: {
  threadId?: string
  /** 输入区是否在（就绪时才在）：没有可写的地方就不摆「填一句话」的入口。 */
  promptsAvailable?: boolean
}) {
  // 同一个快照通道：用镜像 hook，不用 useSyncExternalStore（jsdom + act 会丢首帧）。
  const snapshot = useAgentSession()
  const { context, run, sending, restoring, conversationId, blockedRunId, note, preferCoachFollowUp, teachingMode } = snapshot
  const boundThreadId = context.selection.studyThreadId
  const currentContext = coachThreadReady(threadId, boundThreadId)
  const preview = currentContext ? context.preview : null
  const globalScope = currentContext && !boundThreadId && context.selection.scope === 'global'
  const thread = preview?.thread
  const unit = preview?.material?.unitTitle
  const source = thread?.sourceState === 'ready'
    ? thread.source?.chunkId ? '已定位段落' : '已绑定资料'
    : !thread && preview?.material ? '原文节选' : '未定位原文'
  const weakness = latestWeakness(preview?.learningState)
  const menuRef = useRef<HTMLDetailsElement>(null)
  const menuButtonRef = useRef<HTMLElement>(null)
  const inThread = Boolean(threadId || boundThreadId)
  const prompts = suggestedPrompts(teachingMode, inThread)
  // 只关心「输入框空不空」：草稿本身仍归 store + 输入框，这里不复制一份内容。
  const [draftEmpty, setDraftEmpty] = useState(() => !agentSession.getDraft().trim())
  useEffect(
    () => agentSession.subscribeDraft((text) => setDraftEmpty(!text.trim())),
    [],
  )
  const clearDisabled = sending || Boolean(run && !TERMINAL_RUN_STATES.has(run.state)) || note?.save.status === 'saving' || (
    inThread && (!currentContext || !conversationId || restoring || Boolean(blockedRunId))
  )

  function closeMenu() {
    if (menuRef.current) menuRef.current.open = false
    menuButtonRef.current?.focus()
  }

  return (
    <header data-testid="agent-panel-header" className="relative z-10 min-w-0 shrink-0">
      <div className="shell-titlebar shell-titlebar-inset flex h-11 items-center gap-2 border-b border-[var(--border)] bg-[var(--panel-bg)] pl-3">
        <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-control bg-[var(--surface-soft)] text-[var(--ink)]">
          <Icon icon={Bot} className="size-4" iconClassName="size-4" />
        </span>
        <p className="min-w-0 flex-1 truncate text-sm font-semibold text-[var(--ink)]">教练</p>
        {promptsAvailable && currentContext && boundThreadId && thread?.sourceState === 'ready' ? (
          <Button
            type="button"
            variant="secondary"
            className="h-8 min-h-0 shrink-0 px-3 text-xs"
            data-testid="coach-start-practice"
            title="用这条线程所属单元已存的标准题检验；由服务端判定。模型出题不产生正式判定。"
            disabled={sending || context.loading || context.stale || Boolean(context.error) || Boolean(run && !TERMINAL_RUN_STATES.has(run.state))}
            onClick={() => threadWorkbenchBridge.requestPractice(boundThreadId)}
          >
            用标准题考我
          </Button>
        ) : null}
        <details
          ref={menuRef}
          onBlur={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false
          }}
          onKeyDown={(event) => {
            const menu = event.currentTarget
            if (event.key === 'Escape') {
              if (!menu.open) return
              event.stopPropagation()
              closeMenu()
              return
            }
            // `<summary>` 的键盘激活在 jsdom 里没有实现，真实浏览器又各有浏览器
            // 菜单（Space 还会滚页）：Enter / Space 自己开合，行为可测且一致。
            if (
              event.target === menuButtonRef.current
              && (event.key === 'Enter' || event.key === ' ')
            ) {
              event.preventDefault()
              menu.open = !menu.open
            }
          }}
        >
          <summary
            ref={menuButtonRef}
            aria-label="教练菜单"
            className="flex h-8 w-8 cursor-pointer list-none items-center justify-center rounded-control bg-transparent text-[var(--secondary)] transition-colors duration-[var(--duration-micro)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] [&::-webkit-details-marker]:hidden"
          >
            <Icon icon={Ellipsis} />
          </summary>
          <div
            data-testid="agent-menu-popover"
            className="motion-popover-enter absolute right-3 top-11 z-[var(--z-popover)] mt-1 max-h-[70vh] w-[min(17rem,calc(100%-1.5rem))] max-w-[calc(100vw-2rem)] overflow-y-auto rounded-card border border-[var(--border)] bg-[var(--panel-bg)] p-2 shadow-panel"
          >
            <Button
              type="button"
              variant="ghost"
              className="h-auto min-h-8 w-full flex-col items-start gap-1 whitespace-normal px-3 py-2 text-left text-detail font-medium"
              disabled={clearDisabled}
              onClick={() => {
                if (inThread) agentSession.clearThreadConversation()
                else agentSession.newConversation()
                closeMenu()
              }}
            >
              清空本轮对话
              {inThread ? <span className="text-xs font-normal text-[var(--secondary)]">仅清空面板显示，教练仍会参考线程历史</span> : null}
            </Button>
            <Button
              type="button"
              role="switch"
              aria-label="长期追问偏好"
              aria-describedby="agent-followup-hint"
              aria-checked={preferCoachFollowUp}
              variant="ghost"
              className="h-auto min-h-8 w-full items-start justify-between gap-2 whitespace-normal px-3 py-2 text-left text-detail font-medium"
              onClick={() => agentSession.setPreferCoachFollowUp(!preferCoachFollowUp)}
            >
              <span className="flex flex-col gap-1">
                <span>长期追问偏好</span>
                <span id="agent-followup-hint" className="text-xs font-normal text-[var(--secondary)]">
                  开启后，教练会在回答后主动追问检验理解
                </span>
              </span>
              <span aria-hidden="true" className="shrink-0 rounded-full bg-[var(--surface-soft)] px-2 py-1 text-xs text-[var(--secondary)]">
                {preferCoachFollowUp ? '开' : '关'}
              </span>
            </Button>
            {promptsAvailable && currentContext ? (
              <div
                role="group"
                aria-label="预设问题"
                aria-describedby="agent-preset-hint"
                data-testid="agent-suggested-prompts"
                className="mt-2 space-y-1 border-t border-[var(--border-soft)] pt-2"
              >
                <p className="px-3 pt-1 text-detail font-semibold text-[var(--ink)]">预设问题</p>
                <p id="agent-preset-hint" className="px-3 pb-1 text-detail leading-snug text-[var(--secondary)]">
                  {draftEmpty
                    ? '点一句只会填进输入框，不会改变教练的讲法。'
                    : '输入框里已经有内容：先清空，才能套用预设问题。'}
                </p>
                {prompts.map((prompt) => (
                  <Button
                    key={prompt.label}
                    type="button"
                    variant="ghost"
                    disabled={!draftEmpty}
                    title={prompt.prompt}
                    className="h-auto min-h-0 w-full flex-col items-start gap-1 whitespace-normal px-3 py-2 text-left"
                    onClick={() => {
                      if (!coachThreadReady(threadId, agentSession.getSnapshot().context.selection.studyThreadId)
                        || agentSession.getDraft().trim()) return
                      agentSession.setDraft(prompt.prompt)
                      closeMenu()
                    }}
                  >
                    <span className="text-detail font-medium text-[var(--ink)]">{prompt.label}</span>
                    <span className="text-xs leading-snug font-normal text-[var(--secondary)]">{prompt.prompt}</span>
                  </Button>
                ))}
              </div>
            ) : null}
          </div>
        </details>
        <Button
          type="button"
          variant="ghost"
          aria-label="关闭教练"
          title={`关闭教练（${formatPlatformShortcut('\\')} / Esc）`}
          className="h-8 min-h-0 w-8 shrink-0 p-0 text-[var(--secondary)] hover:text-[var(--ink)]"
          onClick={() => setAgentOpen(false)}
        >
          <Icon icon={X} />
        </Button>
      </div>
      <div
        data-testid="agent-context-badge"
        className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 border-b border-[var(--border-soft)] bg-[var(--surface)] px-3 py-2 text-xs leading-5 text-[var(--secondary)]"
      >
        {globalScope ? (
          <>
            <span
              className="shrink-0 rounded-full border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-0.5 font-medium text-[var(--ink)]"
              data-testid="agent-global-scope"
            >
              全局学习导航
            </span>
            <span className="min-w-0 break-words">参考全部学习记录（不绑定当前线程）</span>
            {weakness ? (
              <>
                <span aria-hidden="true" className="shrink-0">{' · '}</span>
                <span className="min-w-0 break-words" title={weakness}>最近错因 {weakness}</span>
              </>
            ) : null}
          </>
        ) : inThread && !currentContext ? (
          <span className="min-w-0 break-words" data-testid="agent-context-switching">
            正在切换线程上下文…
          </span>
        ) : !inThread && !preview?.material ? (
          <span className="min-w-0 break-words">当前未关联学习内容</span>
        ) : !unit && !preview?.material ? (
          <>
            <span className="shrink-0 rounded-full border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-0.5 font-medium text-[var(--ink)]">
              自由学习
            </span>
            <span className="min-w-0 break-words" title={thread?.title ?? undefined}>
              {thread?.title || '当前线程'}
            </span>
            {weakness ? (
              <>
                <span aria-hidden="true" className="shrink-0">{' · '}</span>
                <span className="min-w-0 break-words" title={weakness}>最近错因 {weakness}</span>
              </>
            ) : null}
          </>
        ) : (
          <>
            <span className="min-w-0 break-words font-medium text-[var(--ink)]" title={unit}>{unit ?? '当前线程'}</span>
            <span aria-hidden="true" className="shrink-0">{' · '}</span>
            <span className="shrink-0">{source}</span>
            <span aria-hidden="true" className="shrink-0">{' · '}</span>
            <span className="min-w-0 break-words" title={weakness ?? undefined}>{weakness ? `最近错因 ${weakness}` : '暂无错因'}</span>
          </>
        )}
      </div>
    </header>
  )
}
