import { useLayoutEffect, useRef, useState, type CSSProperties, type RefObject } from 'react'

import {
  MOTION_DURATION_MICRO,
  MOTION_EASE_DESKTOP,
  animateTransform,
  indicatorBoxStyle,
  type RectBox,
} from '@/lib/motion'

export interface UseSlidingIndicatorOptions<K extends string | number> {
  /** 当前激活项的稳定键；键变化时从上一落点执行 FLIP 位移 */
  activeKey: K
  /** 过渡时长（默认 140ms desktop micro） */
  duration?: number
  /** 重置键（如筛选词变化）：变化时直接重测落位，不跨不相关列表项飞跃 */
  resetKey?: string | number
}

export interface SlidingIndicatorResult {
  containerRef: RefObject<HTMLElement | null>
  indicatorRef: RefObject<HTMLSpanElement | null>
  ready: boolean
  indicatorStyle: CSSProperties | undefined
}

function measureActiveElement(container: HTMLElement | null): RectBox | null {
  if (!container) return null
  const activeEl = container.querySelector<HTMLElement>(
    '[data-motion-active="true"], [aria-selected="true"]',
  )
  if (!activeEl) return null
  const width = activeEl.offsetWidth
  const height = activeEl.offsetHeight
  if (width <= 0 || height <= 0) return null
  return {
    left: activeEl.offsetLeft,
    top: activeEl.offsetTop,
    width,
    height,
  }
}

function visualRectInContainer(
  container: HTMLElement,
  indicator: HTMLElement,
): RectBox | null {
  if (typeof indicator.getAnimations !== 'function') return null
  const running = indicator.getAnimations().some((anim) => anim.playState === 'running')
  if (!running) return null
  const cRect = container.getBoundingClientRect()
  const pRect = indicator.getBoundingClientRect()
  if (pRect.width <= 0 || pRect.height <= 0) return null
  return {
    left: pRect.left - cRect.left - container.clientLeft + container.scrollLeft,
    top: pRect.top - cRect.top - container.clientTop + container.scrollTop,
    width: pRect.width,
    height: pRect.height,
  }
}

function sameRect(a: RectBox | null, b: RectBox | null): boolean {
  if (a === b) return true
  if (!a || !b) return false
  return a.left === b.left && a.top === b.top && a.width === b.width && a.height === b.height
}

/**
 * 为桌面分段控件、标签栏与命令面板列表提供共享胶囊/高亮块（FLIP GPU transform）。
 *
 * 规则：
 * - 首次测量、ResizeObserver 缩放（静态豁免）、resetKey 变化或 jsdom 零尺寸时，不做位移动画；
 * - 仅在 activeKey 切换且存在有效起止矩形时执行 FLIP；
 * - 快速连点时从当前视觉帧接管，不排队、不阻塞输入。
 */
export function useSlidingIndicator<K extends string | number>({
  activeKey,
  duration = MOTION_DURATION_MICRO,
  resetKey,
}: UseSlidingIndicatorOptions<K>): SlidingIndicatorResult {
  const containerRef = useRef<HTMLElement | null>(null)
  const indicatorRef = useRef<HTMLSpanElement | null>(null)
  const [rect, setRect] = useState<RectBox | null>(null)

  const prevKeyRef = useRef<K | null>(null)
  const prevResetRef = useRef<string | number | undefined>(resetKey)
  const prevRectRef = useRef<RectBox | null>(null)
  const pendingFlipFromRef = useRef<RectBox | null>(null)

  useLayoutEffect(() => {
    const container = containerRef.current
    const nextRect = measureActiveElement(container)
    const prevRect = prevRectRef.current
    const prevKey = prevKeyRef.current
    const prevReset = prevResetRef.current

    if (!nextRect) {
      prevKeyRef.current = activeKey
      prevResetRef.current = resetKey
      prevRectRef.current = null
      pendingFlipFromRef.current = null
      setRect((current) => (current === null ? current : null))
      return
    }

    const shouldFlip =
      container !== null &&
      indicatorRef.current !== null &&
      prevRect !== null &&
      prevKey !== null &&
      prevKey !== activeKey &&
      prevReset === resetKey

    if (shouldFlip && container && indicatorRef.current) {
      pendingFlipFromRef.current =
        visualRectInContainer(container, indicatorRef.current) ?? prevRect
    } else {
      pendingFlipFromRef.current = null
    }

    prevKeyRef.current = activeKey
    prevResetRef.current = resetKey
    prevRectRef.current = nextRect

    setRect((current) => (sameRect(current, nextRect) ? current : nextRect))
  }, [activeKey, resetKey])

  useLayoutEffect(() => {
    const from = pendingFlipFromRef.current
    pendingFlipFromRef.current = null
    const indicator = indicatorRef.current
    if (!from || !rect || !indicator) return

    const dx = from.left - rect.left
    const dy = from.top - rect.top
    const sx = rect.width > 0 ? from.width / rect.width : 1
    const sy = rect.height > 0 ? from.height / rect.height : 1

    if (dx === 0 && dy === 0 && sx === 1 && sy === 1) return

    animateTransform(
      indicator,
      [
        { transform: `translate3d(${dx}px, ${dy}px, 0) scale(${sx}, ${sy})` },
        { transform: 'translate3d(0, 0, 0) scale(1, 1)' },
      ],
      { duration, easing: MOTION_EASE_DESKTOP },
    )
  }, [rect, duration])

  // 静态豁免：容器或窗口尺寸变化时只同步最终坐标，绝不播放位移动画。
  useLayoutEffect(() => {
    const container = containerRef.current
    if (!container || typeof ResizeObserver === 'undefined') return

    const observer = new ResizeObserver(() => {
      const nextRect = measureActiveElement(containerRef.current)
      pendingFlipFromRef.current = null
      if (indicatorRef.current && typeof indicatorRef.current.getAnimations === 'function') {
        for (const anim of indicatorRef.current.getAnimations()) {
          anim.cancel()
        }
      }
      prevRectRef.current = nextRect
      setRect((current) => (sameRect(current, nextRect) ? current : nextRect))
    })
    observer.observe(container)
    return () => observer.disconnect()
  }, [])

  return {
    containerRef,
    indicatorRef,
    ready: rect !== null,
    indicatorStyle: indicatorBoxStyle(rect),
  }
}
