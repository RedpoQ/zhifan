import type { Ref } from 'react'
import { Bot } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { setAgentOpen, useChromeLayout } from '@/lib/chrome/layout-preferences'
import { formatPlatformShortcut } from '@/lib/chrome/shell-layout'
import { cn } from '@/lib/utils'

type AgentToggleProps = {
  buttonRef?: Ref<HTMLButtonElement>
  className?: string
  /** 仅用于 `/study` 44px 窄栏的图标模式；默认在顶栏展示文字标签「教练」。 */
  compact?: boolean
}

/**
 * 教练（`AgentDock`）的唯一恢复入口。
 */
export function AgentToggle({ buttonRef, className, compact = false }: AgentToggleProps) {
  const { agentOpen } = useChromeLayout()
  const shortcut = formatPlatformShortcut('\\')

  return (
    <Button
      ref={buttonRef}
      variant={compact ? 'ghost' : 'secondary'}
      aria-label="打开教练"
      aria-expanded={agentOpen}
      aria-controls="agent-dock"
      title={`打开教练（${shortcut}）`}
      onClick={() => setAgentOpen(true)}
      className={cn(
        compact
          ? 'h-8 min-h-0 w-8 shrink-0 p-0'
          : 'h-9 min-h-9 shrink-0 gap-1 whitespace-nowrap border-[var(--brand-border)] bg-[var(--brand-blue-soft)] px-3 py-0 text-xs font-medium text-[var(--primary)] hover:border-[var(--primary)] hover:bg-[var(--primary-fixed)] hover:text-[var(--on-primary-fixed)] md:h-8 md:min-h-8',
        className,
      )}
    >
      <Icon icon={Bot} />
      {compact ? null : <span>教练</span>}
    </Button>
  )
}
