import { useCallback, useEffect, useState, type RefObject } from 'react'

export interface UseStreamingAutoscrollOptions {
  containerRef: RefObject<HTMLElement | null>
  endRef: RefObject<HTMLElement | null>
  contentKey: string | number
  thresholdPx?: number
}

export interface UseStreamingAutoscrollResult {
  autoScrollPaused: boolean
  handleScroll: () => void
  scrollToBottom: () => void
}

/**
 * Tracks whether a streaming output container should stick to the bottom.
 * Scrolling up past `thresholdPx` pauses auto-scroll so reading history is not interrupted;
 * scrolling back near the bottom or invoking `scrollToBottom` resumes auto-stick.
 */
export function useStreamingAutoscroll({
  containerRef,
  endRef,
  contentKey,
  thresholdPx = 32,
}: UseStreamingAutoscrollOptions): UseStreamingAutoscrollResult {
  const [autoScrollPaused, setAutoScrollPaused] = useState(false)

  const handleScroll = useCallback(() => {
    const el = containerRef.current
    if (!el) return
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight
    setAutoScrollPaused(distanceFromBottom > thresholdPx)
  }, [containerRef, thresholdPx])

  const scrollToBottom = useCallback(() => {
    setAutoScrollPaused(false)
    const el = containerRef.current
    if (el && el.scrollHeight > el.clientHeight) {
      el.scrollTop = el.scrollHeight
    }
    if (typeof endRef.current?.scrollIntoView === 'function') {
      endRef.current.scrollIntoView({ block: 'nearest' })
    }
  }, [containerRef, endRef])

  useEffect(() => {
    if (autoScrollPaused) return
    const el = containerRef.current
    if (el && el.scrollHeight > el.clientHeight) {
      el.scrollTop = el.scrollHeight
    }
    if (typeof endRef.current?.scrollIntoView === 'function') {
      endRef.current.scrollIntoView({ block: 'nearest' })
    }
  }, [contentKey, autoScrollPaused, containerRef, endRef])

  return {
    autoScrollPaused,
    handleScroll,
    scrollToBottom,
  }
}
