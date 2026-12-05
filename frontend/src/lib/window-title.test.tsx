import { renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { applyWindowTitle, useWindowTitle, windowTitleForPath } from './window-title'

describe('window title formatting', () => {
  it('uses the existing route title table and the app-name suffix', () => {
    expect(windowTitleForPath('/')).toBe('今日学习台 · 知返')
    expect(windowTitleForPath('/goals')).toBe('目标 · 知返')
    expect(windowTitleForPath('/goals/goal-1')).toBe('目标 · 知返')
    expect(windowTitleForPath('/learning')).toBe('工作区 · 知返')
    expect(windowTitleForPath('/notes')).toBe('笔记 · 知返')
    expect(windowTitleForPath('/settings')).toBe('设置 · 知返')
  })

  it('does not repeat the app name for paths without a specific page', () => {
    expect(windowTitleForPath('/study/doc-1')).toBe('知返')
  })

  it('keeps retired route names out of the title for paths that redirect home (issue #159)', () => {
    // `/overview` 与 `/review` 在路由层就回首页，不再有自己的页面，也就不该再报旧名字。
    expect(windowTitleForPath('/overview')).toBe('知返')
    expect(windowTitleForPath('/review')).toBe('知返')
  })
})

describe('window title application', () => {
  it('is a silent no-op in a browser/jsdom build', async () => {
    const setTitle = vi.fn()

    await expect(applyWindowTitle('/goals')).resolves.toBeUndefined()
    await expect(applyWindowTitle('/goals', { isDesktop: false, setTitle })).resolves.toBeUndefined()
    expect(setTitle).not.toHaveBeenCalled()
  })

  it('sets the expected title in the desktop shell', async () => {
    const setTitle = vi.fn().mockResolvedValue(undefined)

    await applyWindowTitle('/goals', { isDesktop: true, setTitle })

    expect(setTitle).toHaveBeenCalledTimes(1)
    expect(setTitle).toHaveBeenCalledWith('目标 · 知返')
  })

  it('swallows a desktop title error instead of breaking the page', async () => {
    const setTitle = vi.fn().mockRejectedValue(new Error('window permission denied'))

    await expect(applyWindowTitle('/notes', { isDesktop: true, setTitle })).resolves.toBeUndefined()
  })

  it('updates the title when the route changes', async () => {
    const setTitle = vi.fn().mockResolvedValue(undefined)

    const { rerender } = renderHook(
      ({ pathname }) => useWindowTitle(pathname, { isDesktop: true, setTitle }),
      { initialProps: { pathname: '/goals' } },
    )

    await waitFor(() => expect(setTitle).toHaveBeenLastCalledWith('目标 · 知返'))

    rerender({ pathname: '/notes' })

    await waitFor(() => expect(setTitle).toHaveBeenLastCalledWith('笔记 · 知返'))
  })
})
