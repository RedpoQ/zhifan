import { useRef } from 'react'
import { Ellipsis, X } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { formatPlatformShortcut } from '@/lib/chrome/shell-layout'
import { agentSession } from '@/lib/agent/session-store'
import { useAgentSession } from '@/lib/agent/use-agent-session'
import { TERMINAL_RUN_STATES } from '@/lib/clients/agent'
import { setAgentOpen } from '@/lib/chrome/layout-preferences'

/**
 * 教练面板的标题行：线程摘要、当前错因，以及顶部菜单（清空本轮对话、长期追问偏好）。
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

export function CoachPanelHeader({ threadId }: { threadId?: string }) {
  // 同一个快照通道：用镜像 hook，不用 useSyncExternalStore（jsdom + act 会丢首帧）。
  const snapshot = useAgentSession()
  const { context, run, sending, restoring, conversationId, blockedRunId, note, preferCoachFollowUp } = snapshot
  const boundThreadId = context.selection.studyThreadId
  const currentContext = !threadId || threadId === boundThreadId
  const preview = currentContext ? context.preview : null
  const thread = preview?.thread
  const unit = preview?.material?.unitTitle
  const source = thread?.sourceState === 'ready'
    ? thread.source?.chunkId ? '已定位段落' : '已绑定资料'
    : !thread && preview?.material ? '原文节选' : '未定位原文'
  const weakness = latestWeakness(preview?.learningState)
  const menuRef = useRef<HTMLDetailsElement>(null)
  const menuButtonRef = useRef<HTMLElement>(null)
  const inThread = Boolean(threadId || boundThreadId)
  const clearDisabled = sending || Boolean(run && !TERMINAL_RUN_STATES.has(run.state)) || note?.saving || (
    inThread && (!currentContext || !conversationId || restoring || Boolean(blockedRunId))
  )

  function closeMenu() {
    if (menuRef.current) menuRef.current.open = false
    menuButtonRef.current?.focus()
  }

  return (
    <header data-testid="agent-panel-header" className="relative z-10 shrink-0 border-b border-[var(--border)] px-2 pb-2 md:px-3">
      <div className="flex h-9 items-center gap-1">
        <p className="min-w-0 flex-1 truncate text-sm font-semibold text-[var(--ink)]">教练</p>
        <details
          ref={menuRef}
          className="relative"
          onBlur={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false
          }}
          onKeyDown={(event) => {
            if (event.key !== 'Escape' || !event.currentTarget.open) return
            event.stopPropagation()
            closeMenu()
          }}
        >
          <summary
            ref={menuButtonRef}
            aria-label="教练菜单"
            className="flex h-8 w-8 cursor-pointer list-none items-center justify-center rounded-control text-[var(--secondary)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] [&::-webkit-details-marker]:hidden"
          >
            <Icon icon={Ellipsis} />
          </summary>
          <div className="absolute right-0 top-full w-56 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] p-1 shadow-panel">
            <Button
              type="button"
              variant="ghost"
              className="h-auto w-full flex-col items-start gap-1 whitespace-normal px-2 py-1.5 text-left text-xs"
              disabled={clearDisabled}
              onClick={() => {
                if (inThread) agentSession.clearThreadConversation()
                else agentSession.newConversation()
                closeMenu()
              }}
            >
              清空本轮对话
              {inThread ? <span className="text-[var(--secondary)]">仅清空面板显示，教练仍会参考线程历史</span> : null}
            </Button>
            <Button
              type="button"
              role="switch"
              aria-checked={preferCoachFollowUp}
              variant="ghost"
              className="w-full justify-between px-2 text-xs"
              onClick={() => agentSession.setPreferCoachFollowUp(!preferCoachFollowUp)}
            >
              长期追问偏好
              <span aria-hidden="true" className="text-[var(--secondary)]">{preferCoachFollowUp ? '开' : '关'}</span>
            </Button>
          </div>
        </details>
        <Button
          type="button"
          variant="ghost"
          aria-label="关闭教练"
          title={`关闭教练（${formatPlatformShortcut('\\')} / Esc）`}
          className="h-8 min-h-0 w-8 shrink-0 p-0"
          onClick={() => setAgentOpen(false)}
        >
          <Icon icon={X} />
        </Button>
      </div>
      <p data-testid="agent-context-badge" className="flex min-w-0 gap-1 whitespace-nowrap text-xs text-[var(--secondary)]">
        <span className="min-w-0 truncate" title={unit}>{unit ?? '未关联学习单元'}</span>
        <span aria-hidden="true">{' · '}</span>
        <span className="shrink-0">{source}</span>
        <span aria-hidden="true">{' · '}</span>
        <span className="min-w-0 truncate" title={weakness ?? undefined}>{weakness ? `最近错因 ${weakness}` : '暂无错因'}</span>
      </p>
    </header>
  )
}
