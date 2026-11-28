import type { LucideIcon } from 'lucide-react'

import { ICON_SPEC } from '@/components/ui/icon-spec'
import { cn } from '@/lib/utils'

export interface IconProps {
  /** 来自本地 `lucide-react` 的图标组件。 */
  icon: LucideIcon
  /** 无障碍名称；缺省时视为纯装饰性图标（`aria-hidden="true"`）。 */
  label?: string
  /** 作用在 `24px × 24px` 透明外框上的类名。 */
  className?: string
  /** 作用在内层 `18px` SVG 上的类名（例如 `animate-spin`）。 */
  iconClassName?: string
}

/**
 * 本地图标统一封装组件。
 *
 * 在全仓未完整迁移到其他图标包前，通过本组件强制执行
 * `18px 本体 / 1.5px 线宽 / 24×24px 透明外框` 规格，不依赖任何外链 CDN。
 */
export function Icon({
  icon: Glyph,
  label,
  className,
  iconClassName,
}: IconProps) {
  const decorative = !label
  return (
    <span
      role={decorative ? undefined : 'img'}
      aria-label={label}
      aria-hidden={decorative ? true : undefined}
      className={cn(
        'inline-flex h-6 w-6 shrink-0 items-center justify-center',
        className,
      )}
    >
      <Glyph
        aria-hidden="true"
        size={ICON_SPEC.glyphSize}
        strokeWidth={ICON_SPEC.strokeWidth}
        className={cn('shrink-0', iconClassName)}
      />
    </span>
  )
}
