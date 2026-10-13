import { cva } from 'class-variance-authority'

export const buttonVariants = cva(
  'inline-flex min-h-10 items-center justify-center gap-2 rounded-xl text-sm font-semibold transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)] disabled:pointer-events-none disabled:opacity-50',
  {
    variants: {
      variant: {
        default:
          'bg-[var(--primary)] px-4 py-2 text-[var(--primary-foreground)] hover:bg-[var(--primary-hover)] active:bg-[var(--on-primary-fixed-variant)] shadow-sm',
        secondary:
          'border border-[var(--border)] bg-[var(--panel-bg)] px-4 py-2 text-[var(--foreground)] hover:bg-[var(--state-hover)] active:bg-[var(--state-pressed)]',
        ghost:
          'px-3 py-2 text-[var(--foreground)] hover:bg-[var(--state-hover)] active:bg-[var(--state-pressed)]',
      },
    },
    defaultVariants: {
      variant: 'default',
    },
  },
)
