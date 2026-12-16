import type { HTMLAttributes } from 'react'

import { cn } from '@/lib/utils'

/**
 * 桌面端键帽原语：12px 等宽字体，用于快捷键提示与命令面板。
 */
export function Kbd({ className, ...props }: HTMLAttributes<HTMLElement>) {
  return (
    <kbd
      className={cn(
        'inline-flex items-center justify-center rounded-[6px] border border-[var(--border)] bg-[var(--surface-soft)] px-1.5 py-0.5 font-mono text-xs font-medium leading-4 text-[var(--secondary)] shadow-[0_1px_0_var(--border)]',
        className,
      )}
      {...props}
    />
  )
}
