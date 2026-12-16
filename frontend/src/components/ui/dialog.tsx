import { useEffect, useRef, type ReactNode } from 'react'
import { X } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { cn } from '@/lib/utils'

export interface DialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: ReactNode
  description?: ReactNode
  children: ReactNode
  footer?: ReactNode
  className?: string
  'data-testid'?: string
}

/**
 * 统一模态弹窗原语：包含 `aria-modal`、`Escape` 单层关闭、打开焦点落入与关闭焦点归还。
 */
export function Dialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  className,
  'data-testid': testId,
}: DialogProps) {
  const panelRef = useRef<HTMLDivElement | null>(null)
  const triggerRef = useRef<HTMLElement | null>(null)

  useEffect(() => {
    if (!open) return
    triggerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null

    const prevOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'

    const focusTarget =
      panelRef.current?.querySelector<HTMLElement>(
        'input:not([disabled]), textarea:not([disabled]), select:not([disabled])',
      ) ??
      panelRef.current?.querySelector<HTMLElement>(
        'button:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ) ??
      panelRef.current
    focusTarget?.focus()

    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== 'Escape') return
      event.stopPropagation()
      onOpenChange(false)
    }
    window.addEventListener('keydown', onKeyDown)

    return () => {
      window.removeEventListener('keydown', onKeyDown)
      document.body.style.overflow = prevOverflow
      if (triggerRef.current && document.contains(triggerRef.current)) {
        triggerRef.current.focus()
      }
    }
  }, [open, onOpenChange])

  if (!open) return null

  return (
    <div
      className="motion-backdrop-enter fixed inset-0 z-[var(--z-modal)] flex items-center justify-center bg-[var(--on-surface)]/30 p-4"
      onClick={(event) => {
        if (event.target === event.currentTarget) onOpenChange(false)
      }}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        tabIndex={-1}
        data-testid={testId}
        className={cn(
          'motion-dialog-enter flex max-h-[85vh] w-full max-w-lg flex-col overflow-hidden rounded-panel border border-[var(--border)] bg-[var(--panel-bg)] shadow-panel focus-visible:outline-2 focus-visible:outline-[var(--ring)]',
          className,
        )}
      >
        <div className="flex items-start justify-between gap-3 border-b border-[var(--border-soft)] px-5 py-4">
          <div className="min-w-0 space-y-1">
            <h2 className="text-base font-semibold text-[var(--ink)]">{title}</h2>
            {description ? (
              <p className="text-detail text-[var(--secondary)]">{description}</p>
            ) : null}
          </div>
          <Button
            type="button"
            variant="ghost"
            aria-label="关闭弹窗"
            className="h-8 min-h-0 w-8 shrink-0 p-0"
            onClick={() => onOpenChange(false)}
          >
            <Icon icon={X} />
          </Button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">{children}</div>
        {footer ? (
          <div className="flex flex-wrap items-center justify-end gap-2 border-t border-[var(--border-soft)] px-5 py-3">
            {footer}
          </div>
        ) : null}
      </div>
    </div>
  )
}
