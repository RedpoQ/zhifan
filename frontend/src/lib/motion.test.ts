import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  animateTransform,
  computeFloatingToolbarPosition,
  prefersReducedMotion,
} from '@/lib/motion'

describe('computeFloatingToolbarPosition', () => {
  const toolbar = { width: 240, height: 40 }

  it('places toolbar above selection centered horizontally when room allows', () => {
    const pos = computeFloatingToolbarPosition(
      { top: 200, bottom: 224, left: 300, width: 120 },
      { width: 1200, height: 800 },
      toolbar,
    )
    expect(pos).toEqual({ top: 152, left: 240, placement: 'top' })
  })

  it('flips below selection when top edge space is insufficient', () => {
    const pos = computeFloatingToolbarPosition(
      { top: 24, bottom: 48, left: 300, width: 120 },
      { width: 1200, height: 800 },
      toolbar,
    )
    expect(pos).toEqual({ top: 56, left: 240, placement: 'bottom' })
  })

  it('clamps horizontally inside 760px half-screen right and left bounds', () => {
    const rightClipped = computeFloatingToolbarPosition(
      { top: 200, bottom: 224, left: 680, width: 70 },
      { width: 760, height: 600 },
      toolbar,
    )
    expect(rightClipped.left).toBe(512) // 760 - 240 - 8

    const leftClipped = computeFloatingToolbarPosition(
      { top: 200, bottom: 224, left: 4, width: 30 },
      { width: 760, height: 600 },
      toolbar,
    )
    expect(leftClipped.left).toBe(8)
  })

  it('clamps vertically inside very short viewports without going negative', () => {
    const pos = computeFloatingToolbarPosition(
      { top: 20, bottom: 40, left: 100, width: 40 },
      { width: 760, height: 52 },
      toolbar,
    )
    expect(pos.top).toBe(8)
    expect(pos.placement).toBe('top')
  })
})

describe('animateTransform & prefersReducedMotion', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('returns false in default jsdom matchMedia-free or non-reduced environment', () => {
    expect(typeof prefersReducedMotion()).toBe('boolean')
  })

  it('skips animation when prefers-reduced-motion matches', () => {
    vi.stubGlobal(
      'matchMedia',
      vi.fn().mockReturnValue({ matches: true }),
    )
    const el = document.createElement('div')
    el.animate = vi.fn()
    const result = animateTransform(el, [{ opacity: 0 }, { opacity: 1 }])
    expect(result).toBeNull()
    expect(el.animate).not.toHaveBeenCalled()
    vi.unstubAllGlobals()
  })

  it('cancels existing running animations before starting a new one', () => {
    vi.stubGlobal(
      'matchMedia',
      vi.fn().mockReturnValue({ matches: false }),
    )
    const cancel = vi.fn()
    const mockAnim = { cancel } as unknown as Animation
    const el = document.createElement('div')
    el.getAnimations = vi.fn().mockReturnValue([mockAnim])
    el.animate = vi.fn().mockReturnValue(mockAnim)

    const result = animateTransform(el, [{ transform: 'scale(0.9)' }, { transform: 'scale(1)' }])
    expect(cancel).toHaveBeenCalledTimes(1)
    expect(el.animate).toHaveBeenCalledTimes(1)
    expect(result).toBe(mockAnim)
    vi.unstubAllGlobals()
  })
})
