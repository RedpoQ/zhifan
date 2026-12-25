import { cva } from 'class-variance-authority'

/**
 * 按钮的层级体系（主要 / 次要 / 危险 / 文字链接 + 行内 ghost），样式只在这里定义：
 *
 * - `primary`：实心主按钮。**一屏只放一个**，代表这一屏最该做的那件事；
 * - `secondary`：次级动作，白底 + 边框（省略 `variant` 时的默认值）；
 * - `destructive`：危险/破坏性确认动作，使用 `--error-bg` / `--error-border` / `--error-text`；
 * - `ghost`：轻量行内动作，没有底色；
 * - `link`：文字链接动作，保留最小命中区与下划线交互。
 *
 * 省略 `variant` 不再等于主按钮：`defaultVariants` 落到 `secondary`。之前的隐式
 * 规则（不写 variant = 实心 `--primary`）让概览一屏出现 4 个主按钮、两个还是
 * 同一个动作，而全仓没有任何调用点写出 `primary`。现在主按钮必须显式声明。
 *
 * `default` 是历史别名，与 `primary` 同一份样式，只为已经显式写
 * `variant="default"` 的既有调用点保留（`components/layout/WorkspaceArea.tsx` 的
 * 「继续当前资料 / 导入资料」等）。新代码不要再写 `default`。
 *
 * 注意：`Alert`（`pages/AnalysisPage.tsx`、`pages/UploadPage.tsx`）与 `Badge` 也有
 * 一个叫 `default` 的 variant，那是它们自己的命名，与按钮层级无关；把它们的
 * `variant="default"` 改成 `primary` 只会让 `Alert` 找不到样式。
 */
const PRIMARY_VARIANT =
  'bg-[var(--primary)] px-4 py-2 text-[var(--primary-foreground)] hover:bg-[var(--primary-hover)] active:bg-[var(--on-primary-fixed-variant)]'

export const buttonVariants = cva(
  'inline-flex min-h-10 items-center justify-center gap-2 rounded-control text-sm font-semibold transition-[color,background-color,border-color,box-shadow,transform] duration-[var(--duration-micro)] ease-[var(--ease-desktop)] active:scale-[0.985] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)] disabled:pointer-events-none disabled:opacity-50',
  {
    variants: {
      variant: {
        primary: PRIMARY_VARIANT,
        default: PRIMARY_VARIANT,
        secondary:
          'border border-[var(--border)] bg-[var(--panel-bg)] px-4 py-2 text-[var(--foreground)] hover:border-[var(--border-strong)] hover:bg-[var(--state-hover)] active:bg-[var(--state-pressed)]',
        destructive:
          'border border-[var(--error-border)] bg-[var(--error-bg)] px-4 py-2 text-[var(--error-text)] hover:border-[var(--error-text)] hover:bg-[var(--error-bg)]/85 active:bg-[var(--error-bg)]',
        ghost:
          'px-3 py-2 text-[var(--foreground)] hover:bg-[var(--state-hover)] active:bg-[var(--state-pressed)]',
        link:
          'px-2 py-2 font-medium text-[var(--primary)] underline-offset-4 hover:underline active:opacity-80',
      },
    },
    defaultVariants: {
      variant: 'secondary',
    },
  },
)
