import { cva } from 'class-variance-authority'

export const buttonVariants = cva(
  'inline-flex items-center justify-center rounded-xl text-sm font-semibold transition-colors disabled:pointer-events-none disabled:opacity-50',
  {
    variants: {
      variant: {
        default:
          'bg-[var(--primary)] px-4 py-2 text-white hover:bg-[var(--on-primary-fixed-variant)] shadow-sm',
        secondary:
          'border border-[var(--border-default)] bg-white px-4 py-2 text-[var(--on-surface)] hover:bg-[var(--surface-container)]',
      },
    },
    defaultVariants: {
      variant: 'default',
    },
  },
)
