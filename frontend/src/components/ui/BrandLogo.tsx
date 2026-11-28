import { cn } from '@/lib/utils'

export type BrandLogoSize = 'sm' | 'md' | 'lg'

export interface BrandLogoProps {
  /** 尺寸档位（严格 4px 栅格：`sm`=24px / `md`=40px / `lg`=48px）。 */
  size?: BrandLogoSize
  /** 无障碍名称；缺省时视为纯装饰性图标（`aria-hidden="true"`）。 */
  label?: string
  className?: string
}

const SIZE_CLASSES: Record<BrandLogoSize, string> = {
  sm: 'h-6 w-6',
  md: 'h-10 w-10',
  lg: 'h-12 w-12',
}

/**
 * 知返正式矢量品牌徽标（纯本地 SVG，零外部资源与字体依赖）。
 */
export function BrandLogo({ size = 'md', label, className }: BrandLogoProps) {
  const decorative = !label

  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 48 48"
      fill="none"
      data-testid="brand-logo"
      role={decorative ? undefined : 'img'}
      aria-label={label}
      aria-hidden={decorative ? true : undefined}
      className={cn('shrink-0 select-none', SIZE_CLASSES[size], className)}
    >
      <rect x="2" y="2" width="44" height="44" rx="12" fill="var(--primary)" />
      <circle
        cx="24"
        cy="24"
        r="14"
        fill="var(--on-primary)"
        fillOpacity="0.14"
      />
      {/* 几何化「知」与返回回路意象：左侧锐角矢与右侧方框构成简洁识别符号 */}
      <path
        d="M19.5 14.5L15.5 21.5M16.5 20H23M15 26H23.5M19.5 20V27.5C19.5 30.2 17.8 32.4 15.2 33.5M19.8 27.2L23.5 31.8"
        stroke="var(--on-primary)"
        strokeWidth="2.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <rect
        x="26.5"
        y="17.5"
        width="7.5"
        height="13.5"
        rx="2"
        stroke="var(--on-primary)"
        strokeWidth="2.4"
      />
    </svg>
  )
}
