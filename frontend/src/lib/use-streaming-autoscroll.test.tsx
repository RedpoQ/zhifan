import { useRef } from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { useStreamingAutoscroll } from './use-streaming-autoscroll'

function ScrollHarness({ contentKey }: { contentKey: string }) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const endRef = useRef<HTMLDivElement | null>(null)
  const { autoScrollPaused, handleScroll, scrollToBottom } = useStreamingAutoscroll({
    containerRef,
    endRef,
    contentKey,
    thresholdPx: 32,
  })

  return (
    <div>
      <div ref={containerRef} data-testid="scroll-container" onScroll={handleScroll}>
        <div style={{ height: 600 }}>content: {contentKey}</div>
        <div ref={endRef} data-testid="scroll-end" />
      </div>
      <span data-testid="paused-state">{String(autoScrollPaused)}</span>
      <button type="button" onClick={scrollToBottom}>
        回到底部
      </button>
    </div>
  )
}

function setScrollGeometry(
  el: HTMLElement,
  geometry: { scrollHeight: number; clientHeight: number; scrollTop: number },
) {
  Object.defineProperty(el, 'scrollHeight', { configurable: true, value: geometry.scrollHeight })
  Object.defineProperty(el, 'clientHeight', { configurable: true, value: geometry.clientHeight })
  let scrollTopValue = geometry.scrollTop
  Object.defineProperty(el, 'scrollTop', {
    configurable: true,
    get: () => scrollTopValue,
    set: (next: number) => {
      scrollTopValue = next
    },
  })
}

describe('useStreamingAutoscroll', () => {
  it('pauses auto-scroll when scrolled up and resumes on scrollToBottom', () => {
    const scrollIntoViewMock = vi.fn()
    Element.prototype.scrollIntoView = scrollIntoViewMock

    const { rerender } = render(<ScrollHarness contentKey="1" />)
    const container = screen.getByTestId('scroll-container')
    setScrollGeometry(container, { scrollHeight: 800, clientHeight: 200, scrollTop: 600 })

    rerender(<ScrollHarness contentKey="2" />)
    expect(screen.getByTestId('paused-state')).toHaveTextContent('false')
    expect(scrollIntoViewMock).toHaveBeenCalled()

    // User scrolls up (distanceFromBottom = 800 - 100 - 200 = 500 > 32)
    scrollIntoViewMock.mockClear()
    setScrollGeometry(container, { scrollHeight: 800, clientHeight: 200, scrollTop: 100 })
    fireEvent.scroll(container)
    expect(screen.getByTestId('paused-state')).toHaveTextContent('true')

    // New streaming content arrives -> must NOT force scroll while paused
    rerender(<ScrollHarness contentKey="3" />)
    expect(scrollIntoViewMock).not.toHaveBeenCalled()
    expect(container.scrollTop).toBe(100)

    // User clicks 回到底部 -> resumes auto-scroll and jumps to bottom
    fireEvent.click(screen.getByRole('button', { name: '回到底部' }))
    expect(screen.getByTestId('paused-state')).toHaveTextContent('false')
    expect(container.scrollTop).toBe(800)
    expect(scrollIntoViewMock).toHaveBeenCalled()
  })
})
