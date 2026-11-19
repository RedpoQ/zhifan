import { cva } from 'class-variance-authority'

/**
 * 按钮的三个层级，样式只在这里定义：
 *
 * - `primary`：实心主按钮。**一屏只放一个**，代表这一屏最该做的那件事；
 * - `secondary`：次级动作，白底 + 边框；
 * - `ghost`：三级/行内动作，没有底色。
 *
 * 省略 `variant` 不再等于主按钮：`defaultVariants` 落到 `secondary`。之前的隐式
 * 规则（不写 variant = 实心 `--primary`）让概览一屏出现 4 个主按钮、两个还是
 * 同一个动作，而全仓没有任何调用点写出 `primary`。现在主按钮必须显式声明。
 *
 * `default` 是历史别名，与 `primary` 同一份样式，只为已经显式写
 * `variant="default"` 的按钮调用点保留（`components/layout/WorkspaceArea.tsx` 的
 * 「继续当前资料 / 导入资料」、`pages/NotesPage.tsx` 的两个列表页签）。新代码不要
 * 再写 `default`。
 *
 * 注意：`Alert`（`pages/AnalysisPage.tsx`、`pages/UploadPage.tsx`）与 `Badge` 也有
 * 一个叫 `default` 的 variant，那是它们自己的命名，与按钮层级无关；把它们的
 * `variant="default"` 改成 `primary` 只会让 `Alert` 找不到样式。
 */
const PRIMARY_VARIANT =
  'bg-[var(--primary)] px-4 py-2 text-[var(--primary-foreground)] hover:bg-[var(--primary-hover)] active:bg-[var(--on-primary-fixed-variant)]'

export const buttonVariants = cva(
  'inline-flex min-h-10 items-center justify-center gap-2 rounded-control text-sm font-semibold transition-[color,background-color,border-color,box-shadow,transform] duration-150 ease-[var(--ease-desktop)] active:scale-[0.985] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)] disabled:pointer-events-none disabled:opacity-50',
  {
    variants: {
      variant: {
        primary: PRIMARY_VARIANT,
        default: PRIMARY_VARIANT,
        secondary:
          'border border-[var(--border)] bg-[var(--panel-bg)] px-4 py-2 text-[var(--foreground)] hover:border-[var(--border-strong)] hover:bg-[var(--state-hover)] active:bg-[var(--state-pressed)]',
        ghost:
          'px-3 py-2 text-[var(--foreground)] hover:bg-[var(--state-hover)] active:bg-[var(--state-pressed)]',
      },
    },
    defaultVariants: {
      variant: 'secondary',
    },
  },
)
