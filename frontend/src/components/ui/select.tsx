import * as React from 'react'
import { ChevronDown } from 'lucide-react'

import { Icon } from '@/components/ui/icon'
import { cn } from '@/lib/utils'

export type SelectProps = React.SelectHTMLAttributes<HTMLSelectElement>

/**
 * 统一单形态下拉框：与 `Input` 共用同一不透明浅凹槽外框与焦点环，隐藏原生箭头以统一桌面观感。
 */
export const Select = React.forwardRef<HTMLSelectElement, SelectProps>(
  ({ className, children, ...props }, ref) => (
    <span className="relative inline-flex w-full min-w-0 items-center">
      <select
        ref={ref}
        className={cn(
          'min-h-9 w-full appearance-none rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] py-1.5 pl-3 pr-8 text-sm text-[var(--ink)] transition-[border-color,background-color] duration-[var(--duration-micro)] ease-[var(--ease-desktop)] hover:border-[var(--border-strong)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)] disabled:cursor-not-allowed disabled:opacity-50',
          className,
        )}
        {...props}
      >
        {children}
      </select>
      <Icon
        icon={ChevronDown}
        className="pointer-events-none absolute right-2.5 size-4 text-[var(--secondary)]"
        iconClassName="size-4"
      />
    </span>
  ),
)
Select.displayName = 'Select'
