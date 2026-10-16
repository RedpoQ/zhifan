import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'

let DesktopPage: typeof import('./DesktopPage').DesktopPage

// Stage A experiment (F-01): the launcher mock mimics LauncherPanel.tryAutoOpen, which calls
// onOpenApp() asynchronously once when autoOpen is true and the backend is healthy.
const launcher = { mounts: 0, autoOpenProps: [] as boolean[] }

vi.mock('@/components/desktop/LauncherPanel', async () => {
  const { useEffect } = await import('react')
  return {
    LauncherPanel: ({ onOpenApp, autoOpen }: { onOpenApp: () => void; autoOpen: boolean }) => {
      useEffect(() => {
        launcher.mounts += 1
        launcher.autoOpenProps.push(autoOpen)
        if (!autoOpen) return
        let live = true
        void Promise.resolve().then(() => { if (live) onOpenApp() })
        return () => { live = false }
      }, [autoOpen, onOpenApp])
      return <div data-testid="launcher">launcher</div>
    },
  }
})
vi.mock('@/components/settings/DesktopSettingsCard', () => ({ DesktopSettingsCard: () => <div /> }))
vi.mock('@/pages/StudyWorkbenchPage', () => ({ StudyWorkbenchPage: () => <h1>工作台</h1> }))
vi.mock('@/pages/UploadPage', () => ({ UploadPage: () => <h1>资料中心页</h1> }))
vi.mock('@/pages/AnalysisPage', () => ({ AnalysisPage: () => <h1>学习地图页</h1> }))
vi.mock('@/pages/SettingsPage', () => ({ SettingsPage: () => <h1>设置页</h1> }))
vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

const originalShowModal = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'showModal')
const originalClose = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'close')

beforeAll(async () => {
  Object.assign(globalThis, { __ZHIFAN_VERSION__: 'test', __ZHIFAN_CHANNEL__: 'test', __ZHIFAN_DISPLAY_VERSION__: 'test' })
  ;({ DesktopPage } = await import('./DesktopPage'))
})

beforeEach(() => {
  launcher.mounts = 0
  launcher.autoOpenProps = []
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }))
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value: function (this: HTMLDialogElement) {
    this.setAttribute('open', '')
    this.querySelector<HTMLButtonElement>('button')?.focus()
  } })
  Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true, value: function (this: HTMLDialogElement) {
    this.removeAttribute('open')
  } })
})

afterEach(() => {
  vi.unstubAllGlobals()
  for (const [key, descriptor] of [['showModal', originalShowModal], ['close', originalClose]] as const) {
    if (descriptor) Object.defineProperty(HTMLDialogElement.prototype, key, descriptor)
    else Reflect.deleteProperty(HTMLDialogElement.prototype, key)
  }
})

function Path() {
  return <output data-testid="path">{useLocation().pathname}</output>
}

function renderDesktop(path: string) {
  const view = render(<MemoryRouter initialEntries={[path]}><DesktopPage /><Path /></MemoryRouter>)
  return view
}

const desktopSettingsLink = () => screen.getAllByRole('link', { name: '设置' }).find((link) => !link.closest('dialog'))!
const shellOf = (container: HTMLElement) => container.querySelector<HTMLElement>('.app-shell')

async function settle() {
  await act(async () => { await Promise.resolve(); await Promise.resolve() })
}

async function navigateViaDrawer(label: string) {
  fireEvent.click(screen.getByRole('button', { name: '打开导航' }))
  const dialog = screen.getByRole('dialog', { name: '导航' })
  await act(async () => { fireEvent.click(within(dialog).getByRole('link', { name: label })) })
  await settle()
}

describe('DesktopPage deep-link app mode and focus return (F-01)', () => {
  it('keeps the same AppShell and never shows the launcher for deep link /study/:id -> /', async () => {
    const { container } = renderDesktop('/study/doc-1')
    const shell = shellOf(container)!
    expect(shell).toBeTruthy()

    await navigateViaDrawer('资料中心')

    expect(screen.getByTestId('path')).toHaveTextContent(/^\/$/)
    expect(launcher.mounts).toBe(0)
    expect(shell.isConnected).toBe(true)
    expect(shellOf(container)).toBe(shell)
  })

  it('leaves focus on a connected, meaningful element after deep link /study/:id -> /', async () => {
    const { container } = renderDesktop('/study/doc-1')
    await navigateViaDrawer('资料中心')
    await waitFor(() => expect(shellOf(container)).toBeTruthy())

    const active = document.activeElement as HTMLElement
    expect(active).not.toBe(document.body)
    expect(active.isConnected).toBe(true)
    expect(shellOf(container)!.contains(active)).toBe(true)
    // jsdom honours autoFocus inside a closed <dialog>; a real browser would not, leaving BODY.
    expect(active.closest('dialog:not([open])')).toBeNull()
  })

  it('keeps AppShell mounted for deep link /study/:id -> /analysis/:id (control)', async () => {
    const { container } = renderDesktop('/study/doc-1')
    const shell = shellOf(container)!
    await navigateViaDrawer('学习地图')
    expect(screen.getByTestId('path')).toHaveTextContent('/analysis/doc-1')
    expect(launcher.mounts).toBe(0)
    expect(shellOf(container)).toBe(shell)
    expect(document.activeElement).toBe(screen.getByRole('button', { name: '打开导航' }))
  })

  it('keeps AppShell mounted for normal entry (launcher -> app -> study -> /) (control)', async () => {
    const { container } = renderDesktop('/')
    await settle()
    expect(shellOf(container)).toBeTruthy()
    // Normal entry: navigate to the workbench, then back to the library.
    act(() => { window.history.pushState({}, '', '/') })
    const shell = shellOf(container)!
    fireEvent.click(desktopSettingsLink())
    await settle()
    expect(screen.getByTestId('path')).toHaveTextContent('/settings')
    fireEvent.click(within(screen.getByRole('navigation', { name: '主导航' })).getByRole('link', { name: '资料中心' }))
    await settle()
    expect(screen.getByTestId('path')).toHaveTextContent(/^\/$/)
    expect(launcher.mounts).toBe(1) // only the initial first-launch launcher
    expect(shellOf(container)).toBe(shell)
  })

  it('manual 返回启动器 after a deep link shows the launcher without auto re-entering', async () => {
    const { container } = renderDesktop('/study/doc-1')
    fireEvent.click(screen.getByRole('button', { name: '返回启动器' }))
    await settle()
    await settle()
    expect(screen.getByTestId('launcher')).toBeInTheDocument()
    expect(launcher.autoOpenProps).toEqual([false])
    expect(shellOf(container)).toBeNull()
  })

  it('P2-03: Control-click on a drawer link leaves no pending focus for an unrelated navigation', async () => {
    // /analysis keeps one MobileNavigation mounted (leaving /study would mount a second, autoFocus'd one in jsdom).
    renderDesktop('/analysis/doc-1')
    fireEvent.click(screen.getByRole('button', { name: '打开导航' }))
    const dialog = screen.getByRole('dialog', { name: '导航' })
    const link = within(dialog).getByRole('link', { name: '本资料学习历史' })
    document.addEventListener('click', (event) => event.preventDefault(), { once: true })
    fireEvent.click(link, { ctrlKey: true })
    expect(dialog).toHaveAttribute('open')
    fireEvent.click(within(dialog).getByRole('button', { name: '关闭导航' }))

    const main = screen.getByRole('main')
    main.focus()
    await act(async () => {
      fireEvent.click(desktopSettingsLink())
    })
    expect(screen.getByTestId('path')).toHaveTextContent('/settings')
    expect(main).toHaveFocus()
  })
})
