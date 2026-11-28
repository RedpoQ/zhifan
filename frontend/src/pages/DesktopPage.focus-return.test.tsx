import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { DesktopPage } from './DesktopPage'

// The startup gate has its own suite; desktop routing/focus tests only need it to pass through.
vi.mock('@/components/desktop/AppStartupGate', () => ({
  AppStartupGate: ({ children }: { children: ReactNode }) => <>{children}</>,
}))
vi.mock('@/pages/StudyWorkbenchPage', () => ({ StudyWorkbenchPage: () => <h1>工作台</h1> }))
vi.mock('@/pages/TodayDeskPage', () => ({ TodayDeskPage: () => <h1>今日学习台</h1> }))
vi.mock('@/pages/StudyThreadsEntryPage', () => ({ StudyThreadsEntryPage: () => <h1>正在做的事 · 学习线程</h1> }))
vi.mock('@/pages/OverviewPage', () => ({ OverviewPage: () => <h1>概览页</h1> }))
vi.mock('@/pages/NotesPage', () => ({ NotesPage: () => <h1>笔记页</h1> }))
vi.mock('@/pages/ReviewPage', () => ({ ReviewPage: () => <h1>复习页</h1> }))
vi.mock('@/pages/GoalsPage', () => ({ GoalsPage: () => <h1>目标页</h1> }))
vi.mock('@/pages/AnalysisPage', () => ({ AnalysisPage: () => <h1>学习地图页</h1> }))
vi.mock('@/pages/SettingsPage', () => ({ SettingsPage: () => <h1>设置页</h1> }))
vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

const originalShowModal = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'showModal')
const originalClose = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'close')

beforeEach(() => {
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
  it('keeps the same AppShell for deep link /study/:id -> /', async () => {
    const { container } = renderDesktop('/study/doc-1')
    const shell = shellOf(container)!
    expect(shell).toBeTruthy()

    await navigateViaDrawer('开始新学习')

    expect(screen.getByTestId('path')).toHaveTextContent(/^\/$/)
    expect(shell.isConnected).toBe(true)
    expect(shellOf(container)).toBe(shell)
  })

  it('leaves focus on a connected, meaningful element after deep link /study/:id -> /', async () => {
    const { container } = renderDesktop('/study/doc-1')
    await navigateViaDrawer('开始新学习')
    await waitFor(() => expect(shellOf(container)).toBeTruthy())

    const active = document.activeElement as HTMLElement
    expect(active).not.toBe(document.body)
    expect(active.isConnected).toBe(true)
    expect(shellOf(container)!.contains(active)).toBe(true)
    // jsdom honours autoFocus inside a closed <dialog>; a real browser would not, leaving BODY.
    expect(active.closest('dialog:not([open])')).toBeNull()
  })

  it('keeps AppShell mounted for deep link /study/:id -> /settings (control)', async () => {
    const { container } = renderDesktop('/study/doc-1')
    const shell = shellOf(container)!
    // 抽屉导航后 AppShell 仍挂载；设置是学习布局之外的另一种壳内布局，
    // 中央列被换掉，外壳根节点始终是同一个，焦点交给设置的主内容。
    await navigateViaDrawer('设置')
    expect(screen.getByTestId('path')).toHaveTextContent('/settings')
    expect(shellOf(container)).toBe(shell)
    expect(screen.getByRole('main')).toHaveFocus()
  })

  it('keeps AppShell mounted for normal entry (workspace -> settings -> /)', async () => {
    const { container } = renderDesktop('/')
    await settle()
    const shell = shellOf(container)!
    fireEvent.click(desktopSettingsLink())
    await settle()
    expect(screen.getByTestId('path')).toHaveTextContent('/settings')
    // S1：设置页不挂学习侧栏，所以“回工作台”走设置导航里的那个入口
    // （目标是本会话最后停留的工作台路径 `/`），外壳根节点始终是同一个。
    await act(async () => {
      fireEvent.click(screen.getByTestId('settings-back-to-workspace'))
    })
    await settle()
    expect(screen.getByTestId('path')).toHaveTextContent(/^\/$/)
    expect(shellOf(container)).toBe(shell)
    expect(screen.queryByRole('button', { name: '返回启动器' })).not.toBeInTheDocument()
  })

  it('P2-03: Control-click on a drawer link leaves no pending focus for an unrelated navigation', async () => {
    // /analysis keeps one MobileNavigation mounted (leaving /study would mount a second, autoFocus'd one in jsdom).
    renderDesktop('/analysis/doc-1')
    fireEvent.click(screen.getByRole('button', { name: '打开导航' }))
    const dialog = screen.getByRole('dialog', { name: '导航' })
    const link = within(dialog).getByRole('link', { name: '开始新学习' })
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
    // S1：进入设置会换掉中央列（学习布局 -> 设置布局），旧 `main` 已经不是文档的一部分。
    // 不变量仍然是“没有给无关导航留下待恢复的焦点”：焦点既不回到抽屉触发器，
    // 也不挂在已脱离文档的旧节点上，而是交给设置布局的那个 `main`。
    expect(main.isConnected).toBe(false)
    expect(screen.getByRole('main')).toHaveFocus()
    // 设置页连应用导航抽屉都不渲染（它属于学习布局），所以不存在“焦点回到抽屉”这条路径。
    expect(screen.queryByRole('button', { name: '打开导航' })).toBeNull()
  })
})
