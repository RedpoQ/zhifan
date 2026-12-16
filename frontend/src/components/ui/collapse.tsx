import { useId, useState, type ReactNode } from 'react'
import { ChevronRight } from 'lucide-react'

import { Icon } from '@/components/ui/icon'
import { cn } from '@/lib/utils'

export interface CollapseProps {
  open: boolean
  children: ReactNode
  className?: string
  id?: string
}

/**
 * 零重排折叠容器：使用 CSS `grid-template-rows: 0fr -> 1fr`，避免 `height: auto` 逐帧重排。
 */
export function Collapse({ open, children, className, id }: CollapseProps) {
  return (
    <div id={id} data-open={open ? 'true' : 'false'} className={cn('ui-collapse', className)}>
      <div className="ui-collapse-inner">{children}</div>
    </div>
  )
}

export interface DisclosureProps {
  title: ReactNode
  defaultOpen?: boolean
  children: ReactNode
  className?: string
  summaryClassName?: string
  contentClassName?: string
  'data-testid'?: string
}

/**
 * 统一可展开面板（替代浏览器原生粗黑三角 `▶` `<details>`）。
 */
export function Disclosure({
  title,
  defaultOpen = false,
  children,
  className,
  summaryClassName,
  contentClassName,
  'data-testid': testId,
}: DisclosureProps) {
  const [open, setOpen] = useState(defaultOpen)
  const panelId = useId()

  return (
    <div data-testid={testId} data-state={open ? 'open' : 'closed'} className={className}>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((prev) => !prev)}
        className={cn(
          'flex w-full items-center justify-between gap-2 text-left transition-colors duration-[var(--duration-micro)] ease-[var(--ease-desktop)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]',
          summaryClassName,
        )}
      >
        <span className="flex min-w-0 items-center gap-2">
          <Icon
            icon={ChevronRight}
            className={cn(
              'size-4 shrink-0 text-[var(--secondary)] transition-transform duration-[var(--duration-micro)] ease-[var(--ease-desktop)]',
              open && 'rotate-90 text-[var(--ink)]',
            )}
            iconClassName="size-4"
          />
          <span className="min-w-0 truncate">{title}</span>
        </span>
      </button>
      <Collapse id={panelId} open={open}>
        <div className={contentClassName}>{children}</div>
      </Collapse>
    </div>
  )
}
