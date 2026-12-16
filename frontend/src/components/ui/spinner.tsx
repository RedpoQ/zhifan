import { cn } from '@/lib/utils'

export interface SpinnerProps {
  size?: 'sm' | 'md'
  className?: string
  label?: string
}

/**
 * 统一加载指示器（1.5px 光学线宽，遵守 `prefers-reduced-motion: reduce`）。
 */
export function Spinner({ size = 'md', className, label }: SpinnerProps) {
  const dim = size === 'sm' ? 'h-3.5 w-3.5' : 'h-4 w-4'
  return (
    <span
      role={label ? 'status' : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      className={cn('inline-flex shrink-0 items-center justify-center', className)}
    >
      <svg
        viewBox="0 0 24 24"
        fill="none"
        className={cn(dim, 'animate-spin motion-reduce:animate-none')}
        aria-hidden="true"
      >
        <circle
          cx="12"
          cy="12"
          r="9"
          stroke="currentColor"
          strokeWidth="1.75"
          className="opacity-20"
        />
        <path
          d="M21 12a9 9 0 0 0-9-9"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
        />
      </svg>
    </span>
  )
}
