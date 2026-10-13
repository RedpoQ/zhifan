import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { saveCurrentDocumentId, saveCurrentLearningUnit } from '@/lib/document-session'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

function renderShell(path = '/') {
  return render(<MemoryRouter initialEntries={[path]}><Routes><Route element={<AppShell />}><Route path="*" element={<><h1>页面正文</h1><header>工作台自有标题</header><footer className="fixed">工作台自有操作</footer></>} /></Route></Routes></MemoryRouter>)
}

beforeEach(() => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value: function (this: HTMLDialogElement) {
    this.setAttribute('open', '')
    this.querySelector<HTMLButtonElement>('button')?.focus()
  } })
  Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true, value: function (this: HTMLDialogElement) { this.removeAttribute('open') } })
})

describe('AppShell accessible navigation', () => {
  it('collapses desktop navigation without losing labels or links', () => {
    saveCurrentDocumentId('stale-storage-doc')
    saveCurrentLearningUnit('doc-url', 'unit-1')
    const { container } = renderShell('/analysis/doc-url')
    const desktop = screen.getByRole('navigation', { name: '主导航' })
    expect(within(desktop).getByRole('link', { name: '学习地图' })).toHaveAttribute('href', '/analysis/doc-url')
    expect(within(desktop).getByRole('link', { name: '学习地图' })).toHaveAttribute('aria-current', 'page')
    expect(within(desktop).getByRole('link', { name: '本资料记录' })).toHaveAttribute('href', '/history/doc-url')
    expect(within(desktop).getByRole('link', { name: '兼容工作台' })).toHaveAttribute('href', '/study/doc-url')
    fireEvent.click(screen.getByRole('button', { name: '收起侧栏' }))
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'collapsed')
    expect(container.querySelector('.app-shell')).toHaveStyle('--shell-sidebar-width: 5rem')
    expect(within(desktop).getByRole('link', { name: '资料中心' })).toHaveAttribute('title', '资料中心')
    fireEvent.click(screen.getByRole('button', { name: '展开侧栏' }))
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'expanded')
  })

  it('opens native modal navigation, focuses close and closes on explicit action and route selection', () => {
    renderShell('/analysis/doc-url')
    const trigger = screen.getByRole('button', { name: '打开导航' })
    fireEvent.click(trigger)
    const dialog = screen.getByRole('dialog', { name: '导航' })
    expect(within(dialog).getByRole('button', { name: '关闭导航' })).toHaveFocus()
    expect(within(dialog).getByRole('link', { name: '本资料记录' })).toHaveAttribute('href', '/history/doc-url')
    const close = within(dialog).getByRole('button', { name: '关闭导航' })
    const last = within(dialog).getByRole('link', { name: '设置' })
    last.focus()
    fireEvent.keyDown(last, { key: 'Tab' })
    expect(close).toHaveFocus()
    fireEvent.keyDown(close, { key: 'Tab', shiftKey: true })
    expect(last).toHaveFocus()
    fireEvent.click(within(dialog).getByRole('button', { name: '关闭导航' }))
    expect(dialog).not.toHaveAttribute('open')
    expect(trigger).toHaveFocus()
    fireEvent.click(trigger)
    fireEvent.click(within(dialog).getByRole('link', { name: '设置' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('main')).toHaveTextContent('页面正文')
  })

  it('preserves workbench header/footer and exposes narrow navigation without a second desktop header', () => {
    const { container } = renderShell('/study/doc-url')
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-study', 'true')
    expect(screen.getByText('工作台自有标题')).toBeInTheDocument()
    expect(screen.getByText('工作台自有操作')).toBeInTheDocument()
    expect(container.querySelector('main')).not.toHaveClass('mt-16')
    expect(screen.getByRole('button', { name: '打开导航' })).toBeInTheDocument()
    expect(container.querySelectorAll('header')).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: '打开导航' }))
    expect(within(screen.getByRole('dialog')).getByRole('link', { name: '资料中心' })).toHaveAttribute('href', '/')
  })

  it.each([
    ['/read/doc-context/unit-1', '学习地图'],
    ['/recall/doc-context/unit-1', '学习地图'],
    ['/history/doc-context/attempt-1', '本资料记录'],
  ])('marks the contextual navigation active on %s', (path, label) => {
    // New-route URL priority is owned by PR57; supply matching persisted context here.
    saveCurrentDocumentId('doc-context')
    renderShell(path)
    expect(within(screen.getByRole('navigation', { name: '主导航' })).getByRole('link', { name: label })).toHaveAttribute('aria-current', 'page')
  })

  it('does not present legacy queue as a mastery or global review system', () => {
    renderShell('/weakness/document/doc-url')
    const nav = screen.getByRole('navigation', { name: '主导航' })
    expect(within(nav).getByRole('link', { name: '本资料旧复习' })).toHaveAttribute('href', '/weakness/document/doc-url')
    expect(within(nav.parentElement!).getByText('旧复习仅保留既有队列，不代表全局复习或掌握状态。')).toBeInTheDocument()
  })
})
