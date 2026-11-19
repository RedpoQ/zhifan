import type { ReactNode } from 'react'

import { SURFACE_SECTION } from '@/components/ui/surface'
import { cn } from '@/lib/utils'

type EmptyStateProps = {
  title: string
  /** 说明“空”是什么意思、下一步可以做什么；不要只写“暂无数据”。 */
  description?: ReactNode
  /** 可执行入口（通常是按钮或链接）。 */
  actions?: ReactNode
  /** 这一块空态在页面上的名字（渲染成 `aria-label`，让它成为可定位的 region）。 */
  label?: string
  className?: string
  'data-testid'?: string
  'data-page-status'?: string
}

/**
 * 空状态（单一所有者）。
 *
 * 空态是邀请行动的地方，不是装饰：标题说清当前状态，说明给一条可执行路径，
 * 操作区只放真正可用的入口。空态常常就是工作区里唯一的内容，所以用主层级的
 * 面（见 `surface.ts`）：12px 工具条那样的轻面在页面底色上会看不出来。
 */
export function EmptyState({
  title,
  description,
  actions,
  label,
  className,
  'data-testid': testId,
  'data-page-status': pageStatus,
}: EmptyStateProps) {
  return (
    <section
      aria-label={label}
      className={cn(
        SURFACE_SECTION,
        'px-5 py-4',
        className,
      )}
      data-testid={testId}
      data-page-status={pageStatus}
    >
      <p className="text-base font-semibold text-[var(--ink)]">{title}</p>
      {description ? <p className="mt-1 text-sm text-[var(--secondary)]">{description}</p> : null}
      {actions ? <div className="mt-4 flex flex-wrap gap-2">{actions}</div> : null}
    </section>
  )
}
