import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { saveCurrentDocumentId, saveCurrentLearningUnit } from '@/lib/document-session'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

function renderShell(path = '/') {
  return render(<MemoryRouter initialEntries={[path]}><Routes><Route element={<AppShell />}><Route path="*" element={<><h1>页面正文</h1><header>工作台自有标题</header><footer className="fixed">工作台自有操作</footer></>} /></Route></Routes></MemoryRouter>)
}

function expectContextLinks(nav: HTMLElement, documentId?: string) {
  const links = within(nav)
  expect(links.queryByRole('link', { name: '兼容工作台' })).not.toBeInTheDocument()
  expect(nav.querySelector('a[href^="/study"]')).toBeNull()
  expect(links.getAllByRole('link')).toHaveLength(documentId ? 3 : 2)
  expect(links.getByRole('link', { name: '资料中心' })).toHaveAttribute('href', '/')
  expect(links.getByRole('link', { name: '学习地图' })).toHaveAttribute('href', documentId ? `/analysis/${documentId}` : '/analysis')
  if (documentId) {
    expect(links.getByRole('link', { name: '本资料学习历史' })).toHaveAttribute('href', `/history/${documentId}`)
  } else {
    expect(links.queryByRole('link', { name: '本资料学习历史' })).not.toBeInTheDocument()
  }
  expect(nav.querySelector('a[href^="/weakness"]')).toBeNull()
  expect(links.queryByRole('link', { name: '设置' })).not.toBeInTheDocument()
  const footer = nav.parentElement!.querySelector('footer')!
  expect(within(footer).getByRole('link', { name: '设置' })).toHaveAttribute('href', '/settings')
  expect(footer).toHaveTextContent('v-test')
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
    expect(within(desktop).getByRole('link', { name: '本资料学习历史' })).toHaveAttribute('href', '/history/doc-url')
    expectContextLinks(desktop, 'doc-url')
    fireEvent.click(screen.getByRole('button', { name: '收起侧栏' }))
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'collapsed')
    expectContextLinks(desktop, 'doc-url')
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
    expectContextLinks(within(dialog).getByRole('navigation', { name: '窄屏主导航' }), 'doc-url')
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
    expect(trigger).toHaveFocus()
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
    expect(screen.queryByRole('button', { name: '返回启动器' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '打开导航' }))
    expectContextLinks(within(screen.getByRole('dialog')).getByRole('navigation', { name: '窄屏主导航' }), 'doc-url')
  })

  it('keeps context-free destinations without a global workbench entry', () => {
    localStorage.clear()
    renderShell('/')
    const desktop = screen.getByRole('navigation', { name: '主导航' })
    expectContextLinks(desktop)
    fireEvent.click(screen.getByRole('button', { name: '收起侧栏' }))
    expectContextLinks(desktop)
    fireEvent.click(screen.getByRole('button', { name: '打开导航' }))
    expectContextLinks(within(screen.getByRole('dialog')).getByRole('navigation', { name: '窄屏主导航' }))
  })

  it.each([
    ['/read/doc-context/unit-1', '学习地图'],
    ['/recall/doc-context/unit-1', '学习地图'],
    ['/history/doc-context/attempt-1', '本资料学习历史'],
  ])('marks the contextual navigation active on %s', (path, label) => {
    // New-route URL priority is owned by PR57; supply matching persisted context here.
    saveCurrentDocumentId('doc-context')
    renderShell(path)
    expect(within(screen.getByRole('navigation', { name: '主导航' })).getByRole('link', { name: label })).toHaveAttribute('aria-current', 'page')
  })

  it('keeps legacy route identity without advertising a first-level review system', () => {
    renderShell('/weakness/document/doc-url')
    const nav = screen.getByRole('navigation', { name: '主导航' })
    expectContextLinks(nav, 'doc-url')
    expect(nav.querySelector('a[href^="/weakness"]')).toBeNull()
    expect(screen.getByText('旧复习队列')).toBeInTheDocument()
  })
})
