import { useId } from "react";

export function BrandMark({ className = "w-7 h-7" }: { className?: string }) {
  const uid = useId();
  return (
    <svg className={className} viewBox="0 0 48 48" fill="none" aria-hidden="true">
      <defs>
        <linearGradient id={`${uid}-glaze`} x1="12" y1="4" x2="39" y2="37" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#FFFFFF" />
          <stop offset="55%" stopColor="#F8FAFC" />
          <stop offset="100%" stopColor="#F2F6FA" />
        </linearGradient>
        <linearGradient id={`${uid}-spine`} x1="9" y1="7" x2="36" y2="40" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#E5ECF4" />
          <stop offset="100%" stopColor="#D5DFE9" />
        </linearGradient>
        <linearGradient id={`${uid}-fold`} x1="30" y1="4" x2="38.5" y2="12.5" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#345C99" />
          <stop offset="100%" stopColor="#223E6B" />
        </linearGradient>
        <linearGradient id={`${uid}-ribbon`} x1="16" y1="37" x2="21.4" y2="44.5" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#CE533B" />
          <stop offset="100%" stopColor="#AE3A24" />
        </linearGradient>
      </defs>
      <path
        d="M13.2 4.9L10.1 7.9C9.72 8.28 9.5 8.8 9.5 9.35V36.8C9.5 38.46 10.84 39.8 12.5 39.8H35.2C35.75 39.8 36.28 39.58 36.66 39.2L38.1 37.75V35.2H12.5V6.6L13.2 4.9Z"
        fill={`url(#${uid}-spine)`}
        stroke="var(--ink-secondary)"
        strokeWidth="1.35"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M16 36.8V44.15C16 44.52 16.41 44.73 16.71 44.51L18.7 43.05L20.69 44.51C20.99 44.73 21.4 44.52 21.4 44.15V36.8H16Z"
        fill={`url(#${uid}-ribbon)`}
      />
      <path
        d="M12.5 6.8C12.5 5.25 13.75 4 15.3 4H29.8L38.5 12.7V34C38.5 35.55 37.25 36.8 35.7 36.8H15.3C13.75 36.8 12.5 35.55 12.5 34V6.8Z"
        fill={`url(#${uid}-glaze)`}
        stroke="var(--ink-secondary)"
        strokeWidth="1.35"
        strokeLinejoin="round"
      />
      <path
        d="M29.8 4V10.8C29.8 11.85 30.65 12.7 31.7 12.7H38.5L29.8 4Z"
        fill={`url(#${uid}-fold)`}
        stroke="var(--ink-secondary)"
        strokeWidth="1.35"
        strokeLinejoin="round"
      />
      <circle cx="17.8" cy="20.6" r="1.25" fill="#345C99" />
      <path d="M21.8 20.6H33.3" stroke="#334155" strokeWidth="1.2" strokeLinecap="round" />
      <path d="M21.8 25.6H30.1" stroke="#64748B" strokeWidth="1.12" strokeLinecap="round" />
    </svg>
  );
}
