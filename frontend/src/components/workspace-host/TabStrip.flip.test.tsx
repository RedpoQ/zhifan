import { act, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { TabStrip } from '@/components/workspace-host/TabStrip'
import { createWorkspaceStore } from '@/lib/workspace/workspace-store'

function setupStoreWithTwoTabs() {
  const store = createWorkspaceStore()
  const paneId = store.getSnapshot().focusedPaneId
  store.openTab({ kind: 'note', id: 'note-1' }, { paneId })
  store.openTab({ kind: 'note', id: 'note-2' }, { paneId })
  return { store, paneId }
}

function setOffsetLeft(el: HTMLElement, value: number) {
  Object.defineProperty(el, 'offsetLeft', { configurable: true, value })
}

describe('TabStrip horizontal FLIP reflow', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('animates surviving tabs with translateX FLIP when a preceding tab closes', () => {
    vi.stubGlobal('matchMedia', vi.fn().mockReturnValue({ matches: false }))
    const { store, paneId } = setupStoreWithTwoTabs()
    const initialPane = store.getSnapshot().layout.panes[paneId]
    const [tab1, tab2] = initialPane.tabs

    const { rerender } = render(
      <TabStrip paneId={paneId} pane={initialPane} store={store} focused />,
    )

    const strip = screen.getByTestId(`workspace-tabstrip-${paneId}`)
    const item1 = strip.querySelector<HTMLElement>(`[data-tab-item="${tab1.tabId}"]`)!
    const item2 = strip.querySelector<HTMLElement>(`[data-tab-item="${tab2.tabId}"]`)!

    setOffsetLeft(item1, 0)
    setOffsetLeft(item2, 140)

    // Re-render with a 3rd tab so prevTabLeftRef captures item2's offsetLeft (140).
    act(() => {
      store.openTab({ kind: 'note', id: 'note-3' }, { paneId })
    })
    rerender(
      <TabStrip paneId={paneId} pane={store.getSnapshot().layout.panes[paneId]} store={store} focused />,
    )

    const animateSpy = vi.fn().mockReturnValue({ cancel: vi.fn(), playState: 'running' })
    item2.animate = animateSpy
    item2.getAnimations = vi.fn().mockReturnValue([])

    // Close the preceding tab1 and move item2 left into its slot (140 -> 0).
    act(() => {
      store.closeTab(tab1.tabId)
    })
    setOffsetLeft(item2, 0)
    rerender(
      <TabStrip paneId={paneId} pane={store.getSnapshot().layout.panes[paneId]} store={store} focused />,
    )

    expect(animateSpy).toHaveBeenCalledTimes(1)
    const [keyframes] = animateSpy.mock.calls[0]
    expect(keyframes).toEqual([
      { transform: 'translateX(140px)' },
      { transform: 'translateX(0)' },
    ])
  })

  it('skips FLIP animation when prefers-reduced-motion is enabled', () => {
    vi.stubGlobal('matchMedia', vi.fn().mockReturnValue({ matches: true }))
    const { store, paneId } = setupStoreWithTwoTabs()
    const initialPane = store.getSnapshot().layout.panes[paneId]
    const [tab1, tab2] = initialPane.tabs

    const { rerender } = render(
      <TabStrip paneId={paneId} pane={initialPane} store={store} focused />,
    )
    const strip = screen.getByTestId(`workspace-tabstrip-${paneId}`)
    const item2 = strip.querySelector<HTMLElement>(`[data-tab-item="${tab2.tabId}"]`)!
    const animateSpy = vi.fn()
    item2.animate = animateSpy

    // Seed with 3 tabs so offsetLeft changes meaningfully on close.
    act(() => {
      store.openTab({ kind: 'note', id: 'note-3' }, { paneId })
    })
    const pane3 = store.getSnapshot().layout.panes[paneId]
    const tab3 = pane3.tabs[2]
    rerender(<TabStrip paneId={paneId} pane={pane3} store={store} focused />)
    const item3 = strip.querySelector<HTMLElement>(`[data-tab-item="${tab3.tabId}"]`)!
    item3.animate = animateSpy
    setOffsetLeft(item2, 120)
    setOffsetLeft(item3, 240)

    act(() => {
      store.closeTab(tab1.tabId)
    })
    setOffsetLeft(item2, 0)
    setOffsetLeft(item3, 120)
    rerender(
      <TabStrip paneId={paneId} pane={store.getSnapshot().layout.panes[paneId]} store={store} focused />,
    )

    expect(animateSpy).not.toHaveBeenCalled()
  })
})
