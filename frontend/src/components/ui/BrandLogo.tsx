import { useId } from 'react'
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
 * 知返正式矢量品牌徽标「青花瓷书」（纯本地 SVG，零外部资源与字体依赖）。
 * - `sm`（24px）采用小尺寸光学伴生版，保证低分屏与侧栏锐利可读；
 * - `md` / `lg`（40px / 48px）采用完整瓷白釉面精修母版。
 */
export function BrandLogo({ size = 'md', label, className }: BrandLogoProps) {
  const uid = useId()
  const decorative = !label
  const isSmall = size === 'sm'

  const glazeId = `${uid}-glaze`
  const spineId = `${uid}-spine`
  const foldId = `${uid}-fold`
  const ribbonId = `${uid}-ribbon`
  const ribbonShadowId = `${uid}-ribsh`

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
      {isSmall ? (
        <>
          <path
            d="M12.8 5L10 7.8C9.68 8.12 9.5 8.55 9.5 9V36.8C9.5 38.46 10.84 39.8 12.5 39.8H35.3C35.75 39.8 36.18 39.62 36.5 39.3L38.1 37.7"
            fill="#DCE4EE"
            stroke="#17202A"
            strokeWidth="1.8"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <path
            d="M15.8 36.8V44.5L18.7 42.5L21.6 44.5V36.8H15.8Z"
            fill="#C24A34"
          />
          <path
            d="M12.5 6.8C12.5 5.25 13.75 4 15.3 4H29.4L38.5 13.1V34C38.5 35.55 37.25 36.8 35.7 36.8H15.3C13.75 36.8 12.5 35.55 12.5 34V6.8Z"
            fill="#F8FAFC"
            stroke="#17202A"
            strokeWidth="1.8"
            strokeLinejoin="round"
          />
          <path
            d="M29.4 4V11.2C29.4 12.25 30.25 13.1 31.3 13.1H38.5L29.4 4Z"
            fill="#2B4C7E"
            stroke="#17202A"
            strokeWidth="1.8"
            strokeLinejoin="round"
          />
          <circle cx="17.8" cy="20.8" r="1.5" fill="#2B4C7E" />
          <path
            d="M22 20.8H33.2M22 26.2H30"
            stroke="#334155"
            strokeWidth="1.65"
            strokeLinecap="round"
          />
        </>
      ) : (
        <>
          <defs>
            <linearGradient
              id={glazeId}
              x1="12"
              y1="4"
              x2="39"
              y2="37"
              gradientUnits="userSpaceOnUse"
            >
              <stop offset="0%" stopColor="#FFFFFF" />
              <stop offset="55%" stopColor="#F8FAFC" />
              <stop offset="100%" stopColor="#F2F6FA" />
            </linearGradient>
            <linearGradient
              id={spineId}
              x1="9"
              y1="7"
              x2="36"
              y2="40"
              gradientUnits="userSpaceOnUse"
            >
              <stop offset="0%" stopColor="#E5ECF4" />
              <stop offset="100%" stopColor="#D5DFE9" />
            </linearGradient>
            <linearGradient
              id={foldId}
              x1="30"
              y1="4"
              x2="38.5"
              y2="12.5"
              gradientUnits="userSpaceOnUse"
            >
              <stop offset="0%" stopColor="#345C99" />
              <stop offset="100%" stopColor="#223E6B" />
            </linearGradient>
            <linearGradient
              id={ribbonId}
              x1="16"
              y1="37"
              x2="21.4"
              y2="44.5"
              gradientUnits="userSpaceOnUse"
            >
              <stop offset="0%" stopColor="#CE533B" />
              <stop offset="100%" stopColor="#AE3A24" />
            </linearGradient>
            <linearGradient
              id={ribbonShadowId}
              x1="18.7"
              y1="36.8"
              x2="18.7"
              y2="40.6"
              gradientUnits="userSpaceOnUse"
            >
              <stop offset="0%" stopColor="#5E170B" stopOpacity="0.34" />
              <stop offset="100%" stopColor="#5E170B" stopOpacity="0" />
            </linearGradient>
          </defs>
          <path
            d="M13.2 4.9L10.1 7.9C9.72 8.28 9.5 8.8 9.5 9.35V36.8C9.5 38.46 10.84 39.8 12.5 39.8H35.2C35.75 39.8 36.28 39.58 36.66 39.2L38.1 37.75V35.2H12.5V6.6L13.2 4.9Z"
            fill={`url(#${spineId})`}
            stroke="#17202A"
            strokeWidth="1.3"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <path
            d="M12.2 38.25H35.4M10.95 9.2V36.2"
            stroke="#B7C5D6"
            strokeWidth="0.55"
            strokeLinecap="round"
          />
          <path
            d="M13.1 36.2L10.35 38.95"
            stroke="#17202A"
            strokeWidth="1.15"
            strokeLinecap="round"
          />
          <path
            d="M16 36.8V44.15C16 44.52 16.41 44.73 16.71 44.51L18.7 43.05L20.69 44.51C20.99 44.73 21.4 44.52 21.4 44.15V36.8H16Z"
            fill={`url(#${ribbonId})`}
          />
          <path
            d="M16 36.8H21.4V40.6H16V36.8Z"
            fill={`url(#${ribbonShadowId})`}
          />
          <path
            d="M12.5 6.8C12.5 5.25 13.75 4 15.3 4H29.8L38.5 12.7V34C38.5 35.55 37.25 36.8 35.7 36.8H15.3C13.75 36.8 12.5 35.55 12.5 34V6.8Z"
            fill={`url(#${glazeId})`}
            stroke="#17202A"
            strokeWidth="1.3"
            strokeLinejoin="round"
          />
          <path
            d="M13.5 33.6V7C13.5 5.9 14.4 5 15.5 5H29.2"
            stroke="#FFFFFF"
            strokeOpacity="0.92"
            strokeWidth="0.85"
            strokeLinecap="round"
          />
          <path
            d="M29.8 12.7H38.5V15C34.8 14.45 31.4 14.3 29.8 12.7Z"
            fill="#1B2A44"
            fillOpacity="0.14"
          />
          <path
            d="M29.8 4V10.8C29.8 11.85 30.65 12.7 31.7 12.7H38.5L29.8 4Z"
            fill={`url(#${foldId})`}
            stroke="#17202A"
            strokeWidth="1.3"
            strokeLinejoin="round"
          />
          <path
            d="M30.8 5.4L37.1 11.7"
            stroke="#FFFFFF"
            strokeOpacity="0.22"
            strokeWidth="0.65"
            strokeLinecap="round"
          />
          <circle cx="17.8" cy="20.6" r="1.22" fill="#345C99" />
          <path
            d="M21.8 20.6H33.3"
            stroke="#334155"
            strokeWidth="1.2"
            strokeLinecap="round"
          />
          <path
            d="M21.8 25.6H30.1"
            stroke="#64748B"
            strokeWidth="1.12"
            strokeLinecap="round"
          />
        </>
      )}
    </svg>
  )
}
