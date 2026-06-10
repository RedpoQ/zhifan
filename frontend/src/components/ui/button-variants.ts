import { cva } from 'class-variance-authority'

export const buttonVariants = cva(
  'inline-flex items-center justify-center rounded-full text-sm font-medium transition-colors disabled:pointer-events-none disabled:opacity-50',
  {
    variants: {
      variant: {
        default: 'bg-[var(--primary)] px-4 py-2 text-white hover:bg-[var(--primary-dark)]',
        secondary:
          'border border-[var(--border)] bg-white px-4 py-2 text-[var(--secondary)] hover:bg-[var(--surface-soft)]',
      },
    },
    defaultVariants: {
      variant: 'default',
    },
  },
)
