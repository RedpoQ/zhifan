import type { Ref } from 'react'
import { Bot } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { setAgentOpen, useChromeLayout } from '@/lib/chrome/layout-preferences'
import { cn } from '@/lib/utils'

type AgentToggleProps = {
  buttonRef?: Ref<HTMLButtonElement>
  className?: string
}

/**
 * Agent 的**唯一**恢复入口。
 *
 * 面板关闭时它位于内容顶栏右上角（与顶栏同一行，不另占一行）；打开后关闭按钮
 * 改在面板标题右端，由 `AgentDock` 渲染，这里就不再出现。两种位置读同一份
 * 开合偏好（`lib/chrome/layout-preferences.ts`），所以不会出现第二份面板。
 */
export function AgentToggle({ buttonRef, className }: AgentToggleProps) {
  const { agentOpen } = useChromeLayout()

  return (
    <Button
      ref={buttonRef}
      variant="ghost"
      aria-label="打开 Agent"
      aria-expanded={agentOpen}
      aria-controls="agent-dock"
      title="打开 Agent"
      onClick={() => setAgentOpen(true)}
      className={cn('h-8 min-h-0 w-8 shrink-0 p-0', className)}
    >
      <Bot aria-hidden="true" className="h-4 w-4" />
    </Button>
  )
}
