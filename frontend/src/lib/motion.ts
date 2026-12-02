import type { CSSProperties } from 'react'

/** 桌面高频微交互时长（与 tokens.css --duration-micro 对齐） */
export const MOTION_DURATION_MICRO = 140

/** 桌面弹窗/抽屉时长（与 tokens.css --duration-panel 对齐） */
export const MOTION_DURATION_PANEL = 180

/** 桌面克制 ease-out 曲线（无回弹/过冲，与 tokens.css --ease-desktop 对齐） */
export const MOTION_EASE_DESKTOP = 'cubic-bezier(0.22, 1, 0.36, 1)'

export interface RectBox {
  left: number
  top: number
  width: number
  height: number
}

export interface SelectionAnchorRect {
  top: number
  bottom: number
  left: number
  width: number
}

export interface ViewportSize {
  width: number
  height: number
}

export interface ToolbarSize {
  width: number
  height: number
}

export interface FloatingToolbarPosition {
  top: number
  left: number
  placement: 'top' | 'bottom'
}

export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false
  }
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

/**
 * 仅驱动 GPU 合成属性（transform/opacity）的 WAAPI 过渡，触发前主动 cancel 进行中的动画，
 * 保证快速连点或快捷键连按时从当前帧接管，不排队、不锁死输入。
 */
export function animateTransform(
  element: HTMLElement | null,
  keyframes: Keyframe[],
  options: KeyframeAnimationOptions = {},
): Animation | null {
  if (!element || prefersReducedMotion() || typeof element.animate !== 'function') {
    return null
  }
  if (typeof element.getAnimations === 'function') {
    for (const animation of element.getAnimations()) {
      animation.cancel()
    }
  }
  return element.animate(keyframes, {
    duration: MOTION_DURATION_MICRO,
    easing: MOTION_EASE_DESKTOP,
    fill: 'none',
    ...options,
  })
}

/**
 * 计算划词工具栏在视口内的安全落点：
 * - 优先贴在选区上方；上方空间不足且下方够放时自动翻转到选区下方；
 * - 左右水平夹取在视口安全边距内，避免 760px 半屏贴边溢出。
 */
export function computeFloatingToolbarPosition(
  rect: SelectionAnchorRect,
  viewport: ViewportSize,
  toolbarSize: ToolbarSize,
  margin = 8,
): FloatingToolbarPosition {
  const safeHeight = Math.max(0, toolbarSize.height)
  const safeWidth = Math.max(0, toolbarSize.width)

  const preferredTop = rect.top - safeHeight - margin
  const belowTop = rect.bottom + margin
  const maxTop = Math.max(margin, viewport.height - safeHeight - margin)

  const shouldFlipBelow =
    preferredTop < margin && belowTop + safeHeight <= viewport.height - margin
  const placement: 'top' | 'bottom' = shouldFlipBelow ? 'bottom' : 'top'
  const top = shouldFlipBelow
    ? belowTop
    : Math.min(Math.max(margin, preferredTop), maxTop)

  const rawLeft = rect.left + rect.width / 2 - safeWidth / 2
  const maxLeft = Math.max(margin, viewport.width - safeWidth - margin)
  const left = Math.min(Math.max(margin, rawLeft), maxLeft)

  return {
    top: Math.round(top),
    left: Math.round(left),
    placement,
  }
}

export function indicatorBoxStyle(rect: RectBox | null): CSSProperties | undefined {
  if (!rect) return undefined
  return {
    left: `${rect.left}px`,
    top: `${rect.top}px`,
    width: `${rect.width}px`,
    height: `${rect.height}px`,
    transformOrigin: '0 0',
  }
}
