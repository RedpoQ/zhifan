import * as React from 'react'
import { Check } from 'lucide-react'

import { Icon } from '@/components/ui/icon'
import { cn } from '@/lib/utils'

export type CheckboxProps = Omit<React.InputHTMLAttributes<HTMLInputElement>, 'type'>

/**
 * 统一 16px 复选框原语：清晰边框对比度与 `:focus-visible` 焦点环。
 */
export const Checkbox = React.forwardRef<HTMLInputElement, CheckboxProps>(
  ({ className, checked, ...props }, ref) => (
    <span className="relative inline-flex h-4 w-4 shrink-0 items-center justify-center">
      <input
        ref={ref}
        type="checkbox"
        checked={checked}
        className={cn(
          'peer h-4 w-4 cursor-pointer appearance-none rounded-[4px] border border-[var(--border-strong)] bg-[var(--panel-bg)] transition-[border-color,background-color] duration-[var(--duration-micro)] ease-[var(--ease-desktop)] checked:border-[var(--primary)] checked:bg-[var(--primary)] hover:border-[var(--primary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)] disabled:cursor-not-allowed disabled:opacity-50',
          className,
        )}
        {...props}
      />
      <Icon
        icon={Check}
        className="pointer-events-none absolute size-3 text-[var(--primary-foreground)] opacity-0 transition-opacity duration-[var(--duration-micro)] peer-checked:opacity-100"
        iconClassName="size-3"
      />
    </span>
  ),
)
Checkbox.displayName = 'Checkbox'
