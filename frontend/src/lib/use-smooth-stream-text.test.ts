import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useSmoothStreamText } from './use-smooth-stream-text'

describe('useSmoothStreamText', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('returns full text immediately when inactive (terminal/stopped)', () => {
    const { result } = renderHook(({ text, active }) => useSmoothStreamText(text, active), {
      initialProps: { text: '完整回复内容', active: false },
    })
    expect(result.current).toBe('完整回复内容')
  })

  it('paces streaming text via requestAnimationFrame in non-jsdom browsers and flushes on stop', () => {
    vi.spyOn(window.navigator, 'userAgent', 'get').mockReturnValue('Mozilla/5.0 Chrome/130.0')
    const frames: FrameRequestCallback[] = []
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
      frames.push(cb)
      return frames.length
    })
    vi.spyOn(window, 'cancelAnimationFrame').mockImplementation(() => {})

    const sample = '数据库事务的原子性意味着一组操作要么全部成功，要么全部回滚。'
    const { result, rerender } = renderHook(
      ({ text, active }) => useSmoothStreamText(text, active),
      { initialProps: { text: sample, active: true } },
    )

    // First mount while streaming starts at 0 so the first chunk glides in smoothly
    expect(result.current).toBe('')
    expect(frames.length).toBeGreaterThan(0)

    act(() => {
      frames.shift()?.(16)
    })
    expect(result.current.length).toBeGreaterThan(0)
    expect(result.current.length).toBeLessThan(sample.length)

    // Stopping/finishing flushes all remaining characters immediately
    rerender({ text: sample, active: false })
    expect(result.current).toBe(sample)
  })
})
