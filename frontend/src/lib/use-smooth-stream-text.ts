import { useEffect, useState } from 'react'

import { prefersReducedMotion } from '@/lib/motion'

function isTestDom(): boolean {
  return typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent)
}

/**
 * 客户端流式平滑显现缓冲：
 *
 * 桌面 IPC 通道每 500ms 轮询一批 `text_delta`，直接渲染会呈“半秒整段跳出”。
 * 本 hook 仅作用于展示层，通过 `requestAnimationFrame` 按队列积压自适应步进，
 * 在 ~180–260ms 内把每批新到达的字符平滑吐完；
 * 终态（`active === false`）、`prefers-reduced-motion: reduce` 或 jsdom 测试环境下
 * 零延迟直出，绝不吞字也不延迟停止态。
 */
export function useSmoothStreamText(target: string, active: boolean): string {
  const bypass = !active || prefersReducedMotion() || isTestDom()
  const [shownLength, setShownLength] = useState(() => (bypass ? target.length : 0))
  const goal = target.length

  useEffect(() => {
    if (bypass) return

    let frameId = 0
    const step = () => {
      let done = false
      setShownLength((current) => {
        if (goal <= current) {
          done = true
          return goal
        }
        const remaining = goal - current
        const chunk = Math.max(2, Math.ceil(remaining / 10))
        const next = Math.min(goal, current + chunk)
        if (next >= goal) done = true
        return next
      })
      if (!done) {
        frameId = window.requestAnimationFrame(step)
      }
    }

    frameId = window.requestAnimationFrame(step)
    return () => window.cancelAnimationFrame(frameId)
  }, [goal, bypass])

  return bypass ? target : target.slice(0, Math.min(shownLength, goal))
}
