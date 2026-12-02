import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useSlidingIndicator } from '@/lib/use-sliding-indicator'

function SlidingHarness({ activeKey, resetKey }: { activeKey: string; resetKey?: string }) {
  const { containerRef, indicatorRef, ready, indicatorStyle } = useSlidingIndicator({
    activeKey,
    resetKey,
  })

  return (
    <div
      ref={(node) => {
        containerRef.current = node
      }}
      data-testid="container"
      data-ready={ready ? 'true' : 'false'}
    >
      {ready ? (
        <span
          ref={indicatorRef}
          data-testid="indicator"
          style={indicatorStyle}
        />
      ) : null}
      {(['a', 'b', 'c'] as const).map((key) => (
        <button
          key={key}
          type="button"
          data-testid={`tab-${key}`}
          data-motion-active={activeKey === key ? 'true' : undefined}
        >
          {key}
        </button>
      ))}
    </div>
  )
}

function mockElementBox(el: HTMLElement, box: { left: number; top: number; width: number; height: number }) {
  Object.defineProperty(el, 'offsetLeft', { configurable: true, value: box.left })
  Object.defineProperty(el, 'offsetTop', { configurable: true, value: box.top })
  Object.defineProperty(el, 'offsetWidth', { configurable: true, value: box.width })
  Object.defineProperty(el, 'offsetHeight', { configurable: true, value: box.height })
}

describe('useSlidingIndicator', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('stays hidden (ready=false) when measured layout size is zero in jsdom', () => {
    render(<SlidingHarness activeKey="a" />)
    expect(screen.getByTestId('container')).toHaveAttribute('data-ready', 'false')
    expect(screen.queryByTestId('indicator')).not.toBeInTheDocument()
  })

  it('renders at active rect without FLIP on first paint, then FLIP-animates when activeKey switches', () => {
    vi.stubGlobal('matchMedia', vi.fn().mockReturnValue({ matches: false }))
    const origOffsetLeft = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetLeft')
    const origOffsetTop = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetTop')
    const origOffsetWidth = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetWidth')
    const origOffsetHeight = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetHeight')

    const { rerender } = render(<SlidingHarness activeKey="a" />)
    mockElementBox(screen.getByTestId('tab-a'), { left: 4, top: 4, width: 60, height: 32 })
    mockElementBox(screen.getByTestId('tab-b'), { left: 68, top: 4, width: 80, height: 32 })
    mockElementBox(screen.getByTestId('tab-c'), { left: 152, top: 4, width: 70, height: 32 })

    try {
      rerender(<SlidingHarness activeKey="b" />)
      const indicator = screen.getByTestId('indicator')
      const animateSpy = vi.fn().mockReturnValue({ cancel: vi.fn(), playState: 'running' })
      indicator.animate = animateSpy
      indicator.getAnimations = vi.fn().mockReturnValue([])

      expect(indicator.style.left).toBe('68px')
      expect(indicator.style.width).toBe('80px')
      expect(animateSpy).not.toHaveBeenCalled()

      // Switching b -> c triggers FLIP from (68, 4, 80, 32) to (152, 4, 70, 32)
      rerender(<SlidingHarness activeKey="c" />)
      expect(indicator.style.left).toBe('152px')
      expect(indicator.style.width).toBe('70px')
      expect(animateSpy).toHaveBeenCalledTimes(1)
      const [keyframes] = animateSpy.mock.calls[0]
      expect(keyframes[0].transform).toContain('translate3d(-84px, 0px, 0)')

      // Changing resetKey skips FLIP even if activeKey changes
      animateSpy.mockClear()
      rerender(<SlidingHarness activeKey="a" resetKey="search-term" />)
      expect(indicator.style.left).toBe('4px')
      expect(animateSpy).not.toHaveBeenCalled()
    } finally {
      if (origOffsetLeft) Object.defineProperty(HTMLElement.prototype, 'offsetLeft', origOffsetLeft)
      if (origOffsetTop) Object.defineProperty(HTMLElement.prototype, 'offsetTop', origOffsetTop)
      if (origOffsetWidth) Object.defineProperty(HTMLElement.prototype, 'offsetWidth', origOffsetWidth)
      if (origOffsetHeight) Object.defineProperty(HTMLElement.prototype, 'offsetHeight', origOffsetHeight)
    }
  })

  it('static exemption: ResizeObserver updates position synchronously without animation', () => {
    let resizeCb: ResizeObserverCallback | null = null
    class FakeResizeObserver {
      constructor(cb: ResizeObserverCallback) {
        resizeCb = cb
      }
      observe() {}
      disconnect() {}
      unobserve() {}
    }
    vi.stubGlobal('ResizeObserver', FakeResizeObserver)
    vi.stubGlobal('matchMedia', vi.fn().mockReturnValue({ matches: false }))

    const { rerender } = render(<SlidingHarness activeKey="a" />)
    mockElementBox(screen.getByTestId('tab-a'), { left: 4, top: 4, width: 60, height: 32 })
    rerender(<SlidingHarness activeKey="b" />)
    mockElementBox(screen.getByTestId('tab-b'), { left: 68, top: 4, width: 80, height: 32 })
    rerender(<SlidingHarness activeKey="a" />)
    mockElementBox(screen.getByTestId('tab-b'), { left: 100, top: 4, width: 120, height: 32 })
    rerender(<SlidingHarness activeKey="b" />)

    const indicator = screen.getByTestId('indicator')
    const animateSpy = vi.fn().mockReturnValue({ cancel: vi.fn() })
    indicator.animate = animateSpy
    indicator.getAnimations = vi.fn().mockReturnValue([])

    mockElementBox(screen.getByTestId('tab-b'), { left: 120, top: 4, width: 140, height: 32 })
    act(() => {
      resizeCb?.([], {} as ResizeObserver)
    })
    expect(indicator.style.left).toBe('120px')
    expect(indicator.style.width).toBe('140px')
    expect(animateSpy).not.toHaveBeenCalled()
    fireEvent.click(screen.getByTestId('tab-a'))
  })
})
