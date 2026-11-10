import type { ReactNode } from 'react'

import { cn } from '@/lib/utils'

type PageHeaderProps = {
  /** 分区名（与左侧导航一致）。只在页面需要时提供。 */
  section?: string
  title: string
  description?: ReactNode
  /** 右侧操作区（与标题同一行，窄屏换行）。 */
  actions?: ReactNode
  /** 标题区之后的补充行，例如复习计数、分区锚点。 */
  children?: ReactNode
  className?: string
}

/**
 * 页面标题区（单一所有者）。
 *
 * 之前 h1 有两套规格并存（`text-[1.8rem]` 28.8/600 与 `text-2xl font-bold` 24/700），
 * 说明行高跨页 20/24/28px 三种。这里统一成一套标度：
 * - 标题 `text-3xl`（30px / 600 / 42px），与 `tokens.css` 的 `--text-3xl` 对齐；
 * - 说明 `text-sm`（14 / 20px）且行宽上限 3xl 容器，避免长到 80 字符以上。
 *
 * 只负责标题层级与间距，不接管页面内容；分区锚点、计数等放进 `children`。
 */
export function PageHeader({ section, title, description, actions, children, className }: PageHeaderProps) {
  return (
    <header className={cn('space-y-2', className)}>
      {section ? <p className="text-xs font-medium text-[var(--secondary)]">{section}</p> : null}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h1 className="text-3xl font-semibold text-[var(--ink)]">{title}</h1>
        {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
      {description ? <p className="max-w-3xl text-sm text-[var(--secondary)]">{description}</p> : null}
      {children}
    </header>
  )
}
