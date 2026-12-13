import { act, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, MemoryRouter, redirect, RouterProvider } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { MobileNavigation } from '@/components/layout/MobileNavigation'
import * as api from '@/lib/api'
import * as studyThreads from '@/lib/clients/study-threads'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

let frames: FrameRequestCallback[]
let desktop: boolean
let resize: (() => void) | undefined
const originalShowModal = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'showModal')
const originalClose = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'close')

beforeEach(() => {
  frames = []
  desktop = false
  resize = undefined
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => frames.push(callback))
  vi.stubGlobal('matchMedia', () => ({
    get matches() { return desktop },
    addEventListener: (_: string, callback: () => void) => { resize = callback },
    removeEventListener: () => { resize = undefined },
  }))
  // jsdom lacks native modal behavior; browser acceptance covers the top layer.
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value: function (this: HTMLDialogElement) {
    this.setAttribute('open', '')
    this.querySelector<HTMLButtonElement>('button')?.focus()
  } })
  Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true, value: function (this: HTMLDialogElement) {
    this.removeAttribute('open')
  } })
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  for (const [key, descriptor] of [['showModal', originalShowModal], ['close', originalClose]] as const) {
    if (descriptor) Object.defineProperty(HTMLDialogElement.prototype, key, descriptor)
    else Reflect.deleteProperty(HTMLDialogElement.prototype, key)
  }
})

function renderShell(path: string, loader?: () => Promise<null | Response>) {
  const router = createMemoryRouter([{
    element: <AppShell />,
    children: [
      { path: '/study/:documentId', element: <h1>工作台</h1> },
      { path: '/', element: <h1>首页</h1>, loader },
      { path: '/learning', element: <h1>工作区</h1>, loader: path.startsWith('/learning') ? undefined : loader },
      { path: '/materials', element: <h1>资料库正文</h1>, loader },
      { path: '/notes', element: <h1>历史笔记正文</h1>, loader },
      { path: '/review', element: <h1>复习正文</h1>, loader },
      { path: '/analysis/:documentId', element: <h1>学习地图正文</h1>, loader },
      { path: '/history/:documentId', element: <h1>历史正文</h1>, loader },
    ],
  }], { initialEntries: [path] })
  render(<RouterProvider router={router} />)
  return router
}

/** 导航抽屉的触发器：按 `aria-controls` 定位，不靠它的无障碍名。 */
function navTrigger(): HTMLButtonElement {
  const button = document.querySelector<HTMLButtonElement>('button[aria-controls="navigation-dialog"]')
  if (!button) throw new Error('navigation trigger not rendered')
  return button
}

function openNavigation() {
  const trigger = navTrigger()
  fireEvent.click(trigger)
  const dialog = screen.getByRole('dialog')
  if (!(dialog instanceof HTMLDialogElement)) throw new Error('navigation did not open a native dialog')
  return { trigger, dialog }
}

function expectMobileDestinations(dialog: HTMLElement) {
  const navigation = within(dialog).getByRole('navigation', { name: '窄屏主导航' })
  const links = within(navigation)
  expect(links.getAllByRole('link')).toHaveLength(4)
  for (const [label, href] of [
    ['今天', '/'],
    ['资料', '/materials'],
    ['练习', '/practice'],
    ['笔记', '/notes'],
  ] as const) {
    expect(links.getByRole('link', { name: label })).toHaveAttribute('href', href)
  }
}

it('mounts the four destinations without reloading home data on every open', () => {
  const documents = vi.spyOn(api, 'getDocuments').mockResolvedValue({ documents: [], total: 0 })
  const threads = vi.spyOn(studyThreads, 'listStudyThreads').mockResolvedValue({ threads: [], nextCursor: null })
  render(<MemoryRouter><MobileNavigation /></MemoryRouter>)
  const drawer = document.getElementById('navigation-dialog')
  expect(drawer).toBeInTheDocument()
  expect(drawer?.querySelector('[data-shell-leaf="sidebar"]')).toBeNull()
  expect(documents).not.toHaveBeenCalled()
  expect(threads).not.toHaveBeenCalled()

  const { trigger, dialog } = openNavigation()
  expect(within(dialog).getByRole('button', { name: '关闭导航' })).toHaveFocus()
  expectMobileDestinations(dialog)
  expect(documents).not.toHaveBeenCalled()
  expect(threads).not.toHaveBeenCalled()
  fireEvent.click(within(dialog).getByRole('button', { name: '关闭导航' }))
  expect(dialog.querySelector('[data-shell-leaf="sidebar"]')).toBeNull()
  expect(trigger).toHaveFocus()

  openNavigation()
  fireEvent(dialog, new Event('close')) // A close event queued by the earlier dismissal.
  expect(within(dialog).getByRole('button', { name: '关闭导航' })).toHaveFocus()
  expectMobileDestinations(dialog)
  expect(documents).not.toHaveBeenCalled()
  expect(threads).not.toHaveBeenCalled()

  dialog.close()
  fireEvent(dialog, new Event('close'))
  expect(dialog.querySelector('[data-shell-leaf="sidebar"]')).toBeNull()
})

describe('mobile navigation focus across route commits', () => {
  it.each([
    ['/study/legacy-doc', '今天', '/', false, false],
    ['/learning', '今天', '/study/legacy-doc', true, false],
    ['/study/legacy-doc', '今天', '/', false, true],
  ] as const)('restores focus after deferred navigation from %s via %s', async (from, label, to, redirects, desktopAtCommit) => {
    let complete!: () => void
    const pending = new Promise<void>((resolve) => { complete = resolve })
    // The reverse direction covers an async redirect into the compatibility route.
    const router = renderShell(from, async () => {
      await pending
      return redirects ? redirect(to) : null
    })
    const { trigger, dialog } = openNavigation()
    fireEvent.click(within(dialog).getByRole('link', { name: label }))
    expect(dialog).not.toHaveAttribute('open')
    expect(router.state.location.pathname).toBe(from)
    // Let every scheduled frame run while Router is still waiting for its loader.
    act(() => { frames.splice(0).forEach((callback) => callback(0)) })
    desktop = desktopAtCommit
    await act(async () => { complete() })
    expect(router.state.location.pathname).toBe(to)
    // TopNav now stays mounted across /study, /learning, and /, so the trigger remains connected.
    expect(trigger.isConnected).toBe(true)
    expect(desktopAtCommit ? screen.getByRole('main') : navTrigger()).toHaveFocus()
  })

  it('consumes same-destination navigation without stealing later programmatic route focus', async () => {
    const router = renderShell('/analysis/legacy-doc')
    const originalKey = router.state.location.key
    const { dialog } = openNavigation()
    await act(async () => { fireEvent.click(dialog.querySelector('a[href="/"]') as HTMLElement) })
    expect(router.state.location.key).not.toBe(originalKey)
    expect(navTrigger()).toHaveFocus()
    const main = screen.getByRole('main')
    main.focus()
    await act(async () => { await router.navigate('/history/legacy-doc') })
    expect(main).toHaveFocus()
  })

  it('restores focus after an immediate transition out of the workbench', async () => {
    const router = renderShell('/study/legacy-doc')
    const { dialog } = openNavigation()
    await act(async () => { fireEvent.click(dialog.querySelector('a[href="/"]') as HTMLElement) })
    expect(router.state.location.pathname).toBe('/')
    expect(navTrigger()).toHaveFocus()
  })

  it.each(['button', 'cancel', 'backdrop'])('restores the existing trigger on %s dismissal', (method) => {
    renderShell('/study/legacy-doc')
    const { trigger, dialog } = openNavigation()
    if (method === 'button') fireEvent.click(within(dialog).getByRole('button', { name: '关闭导航' }))
    if (method === 'cancel') fireEvent(dialog, new Event('cancel', { cancelable: true }))
    if (method === 'backdrop') fireEvent.click(dialog)
    expect(dialog).not.toHaveAttribute('open')
    expect(trigger).toHaveFocus()
  })

  it('retains the Tab boundary and moves focus to main when resized to desktop', () => {
    renderShell('/study/legacy-doc')
    const { dialog } = openNavigation()
    const close = within(dialog).getByRole('button', { name: '关闭导航' })
    const settings = within(dialog).getByRole('link', { name: '设置' })
    fireEvent.keyDown(close, { key: 'Tab', shiftKey: true })
    expect(settings).toHaveFocus()
    fireEvent.keyDown(settings, { key: 'Tab' })
    expect(close).toHaveFocus()
    desktop = true
    act(() => resize?.())
    expect(dialog).not.toHaveAttribute('open')
    expect(dialog.querySelector('[data-shell-leaf="sidebar"]')).toBeNull()
    expect(screen.getByRole('main')).toHaveFocus()

    desktop = false
    act(() => resize?.())
    openNavigation()
    expect(within(dialog).getByRole('button', { name: '关闭导航' })).toHaveFocus()
    expect(within(dialog).getByRole('navigation', { name: '窄屏主导航' })).toBeInTheDocument()
  })

  describe.each(['今天', '资料', '练习', '笔记', '设置'])('%s native link behavior', (label) => {
    it.each([
      ['Control-click', { ctrlKey: true }, false],
      ['Meta-click', { metaKey: true }, false],
      ['Shift-click', { shiftKey: true }, false],
      ['Alt-click', { altKey: true }, false],
      ['middle-click', { button: 1 }, false],
      ['secondary-click', { button: 2 }, false],
      ['already prevented click', {}, true],
    ] as const)('keeps the drawer open and leaves later route focus alone after %s', async (_, init, alreadyPrevented) => {
      const router = renderShell('/analysis/legacy-doc')
      const originalKey = router.state.location.key
      const { dialog } = openNavigation()
      const link = within(dialog).getByRole('link', { name: label })
      if (alreadyPrevented) link.addEventListener('click', (event) => event.preventDefault(), { once: true })
      link.focus()
      let nativeDefaultPrevented: boolean | undefined
      // Observe after React's root handler, then suppress jsdom's unsupported native navigation.
      document.addEventListener('click', (event) => {
        nativeDefaultPrevented = event.defaultPrevented
        event.preventDefault()
      }, { once: true })
      fireEvent.click(link, init)
      expect(nativeDefaultPrevented).toBe(alreadyPrevented)
      expect(router.state.location.key).toBe(originalKey)
      const drawerStillOpen = dialog.hasAttribute('open')
      const focusAfterClick = document.activeElement

      // Explicit dismissal must not leave an unrelated route commit owing drawer focus.
      if (drawerStillOpen) fireEvent.click(within(dialog).getByRole('button', { name: '关闭导航' }))
      const main = screen.getByRole('main')
      main.focus()
      await act(async () => { await router.navigate('/history/legacy-doc') })
      expect(router.state.location.pathname).toBe('/history/legacy-doc')
      expect(main).toHaveFocus()
      expect(drawerStillOpen).toBe(true)
      expect(focusAfterClick).toBe(link)
    })
  })

  it('closes and restores focus after Enter activates a drawer link', async () => {
    const user = userEvent.setup()
    const router = renderShell('/study/legacy-doc')
    const { dialog } = openNavigation()
    ;(dialog.querySelector('a[href="/"]') as HTMLElement).focus()
    await user.keyboard('{Enter}')
    expect(router.state.location.pathname).toBe('/')
    expect(dialog).not.toHaveAttribute('open')
    expect(navTrigger()).toHaveFocus()
  })

  it('renders utility links in the mobile drawer, highlights active utility route, and closes on click', async () => {
    const router = renderShell('/notes')
    const { dialog } = openNavigation()
    const notesLink = within(dialog).getByRole('link', { name: '笔记' })
    const uploadLink = within(dialog).getByRole('link', { name: '资料' })
    expect(notesLink).toHaveAttribute('aria-current', 'page')
    expect(uploadLink).toHaveAttribute('aria-current', 'false')

    await act(async () => {
      fireEvent.click(uploadLink)
    })
    expect(router.state.location.pathname).toBe('/materials')
    expect(dialog).not.toHaveAttribute('open')
    expect(navTrigger()).toHaveFocus()
  })
})
