import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'
import { resetRememberedSection } from '@/lib/chrome/nav-selection'
import {
  resetPaletteRecentCache,
  setRecentThreadsForPalette,
} from '@/lib/chrome/palette-recent-cache'
import { reportTabTitle, resetTabTitles } from '@/components/workspace-host/tab-titles'
import { workspaceStore } from '@/lib/workspace/workspace-store'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

function PathProbe() {
  return <p data-testid="current-path">{useLocation().pathname}</p>
}

function renderApp(initialPath = '/') {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route element={<AppShell />}>
          <Route path="*" element={<PathProbe />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  localStorage.clear()
  resetChromeLayout()
  resetRememberedSection()
  resetPaletteRecentCache()
  resetTabTitles()
  workspaceStore.reset()
})

describe('CommandPalette', () => {
  it('opens on Ctrl+K, filters entries, navigates on Enter, and closes on Escape', () => {
    renderApp('/')

    expect(screen.queryByTestId('command-palette')).not.toBeInTheDocument()
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })

    const dialog = screen.getByTestId('command-palette')
    expect(dialog).toBeInTheDocument()

    const searchInput = within(dialog).getByLabelText('搜索命令或页面')
    fireEvent.change(searchInput, { target: { value: '笔记' } })
    expect(within(dialog).getByRole('option', { name: /查看、搜索或新建学习笔记/ })).toBeInTheDocument()

    fireEvent.keyDown(dialog, { key: 'Enter' })
    expect(screen.queryByTestId('command-palette')).not.toBeInTheDocument()
    expect(screen.getByTestId('current-path')).toHaveTextContent('/notes')

    fireEvent.click(screen.getByRole('button', { name: '快速跳转' }))
    expect(screen.getByTestId('command-palette')).toBeInTheDocument()
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.queryByTestId('command-palette')).not.toBeInTheDocument()
  })

  it('lists cached recent threads, filters them by query, and navigates on Enter without extra fetches', () => {
    setRecentThreadsForPalette([
      { id: 'thread_abc', title: '二分查找边界归纳', subtitle: '先确认闭区间不变量' },
    ])
    renderApp('/')

    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    const dialog = screen.getByTestId('command-palette')
    const searchInput = within(dialog).getByLabelText('搜索命令或页面')
    fireEvent.change(searchInput, { target: { value: '二分查找' } })

    expect(within(dialog).getByRole('option', { name: /二分查找边界归纳/ })).toBeInTheDocument()
    expect(within(dialog).getByRole('option', { name: /二分查找边界归纳/ })).toHaveTextContent('最近学习')
    expect(within(dialog).queryByText('最近线程')).toBeNull()
    fireEvent.keyDown(dialog, { key: 'Enter' })

    expect(screen.queryByTestId('command-palette')).not.toBeInTheDocument()
    expect(screen.getByTestId('current-path')).toHaveTextContent('/threads/thread_abc')
  })

  it('exposes the coach now entry and routes to /coach/now when activated', () => {
    renderApp('/')
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    const dialog = screen.getByTestId('command-palette')
    const searchInput = within(dialog).getByLabelText('搜索命令或页面')

    // '现在' 只属于这一个入口，过滤后应当只剩它自己的导航项。
    fireEvent.change(searchInput, { target: { value: '现在' } })
    const options = within(dialog).getAllByRole('option')
    expect(options).toHaveLength(1)

    const entry = options[0]
    expect(entry).toHaveTextContent('现在')
    expect(entry).toHaveTextContent('导航')
    expect(entry).toHaveTextContent('30 分钟计划')

    fireEvent.keyDown(dialog, { key: 'Enter' })

    expect(screen.queryByTestId('command-palette')).not.toBeInTheDocument()
    // 锚定整条路径：'/coach/now' 的任意前缀匹配或后缀都不算通过。
    expect(screen.getByTestId('current-path')).toHaveTextContent(/^\/coach\/now$/)
  })

  it('uses unified destination names from routes.ts without duplicate 资料库 or 学习线程 jargon', () => {
    renderApp('/')
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    const dialog = screen.getByTestId('command-palette')
    const options = within(dialog).getAllByRole('option')
    const optionsText = options.map((el) => el.textContent ?? '').join('\n')

    for (const expected of ['今天', '资料', '练习', '笔记', '目标', '学习地图', '工作区', '设置']) {
      expect(optionsText).toContain(expected)
    }
    expect(options.some((el) => el.textContent?.includes('资料库'))).toBe(false)
    expect(optionsText).not.toMatch(/学习线程|开始新学习 \/ 正在做的事|导入学习资料|设置与模型配置|学习工作区/)

    // 搜索「资料库」仍可定位到唯一的「资料」入口。
    fireEvent.change(within(dialog).getByLabelText('搜索命令或页面'), { target: { value: '资料库' } })
    const matched = within(dialog).getAllByRole('option')
    expect(matched).toHaveLength(1)
    expect(matched[0]).toHaveTextContent('资料')
  })

  it('shows real note titles for workspace tabs instead of internal note IDs (P1-7)', () => {
    const loadedRef = { kind: 'note' as const, id: 'note-121095b', revision: 1 }
    const pendingRef = { kind: 'note' as const, id: 'note-999999z', revision: 1 }
    workspaceStore.openTab(loadedRef)
    workspaceStore.openTab(pendingRef)
    reportTabTitle(loadedRef, '二分查找边界归纳')

    renderApp('/')
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    const dialog = screen.getByTestId('command-palette')
    const optionsText = within(dialog).getAllByRole('option').map((el) => el.textContent ?? '').join('\n')

    expect(optionsText).toContain('笔记 · 二分查找边界归纳')
    expect(optionsText).toContain('标题尚未加载的笔记')
    expect(optionsText).not.toContain('note-121095b')
    expect(optionsText).not.toContain('note-999999z')
  })

  it('ignores Ctrl/Cmd+K while a modal dialog is open and resumes after it closes', () => {
    renderApp('/')
    const host = document.createElement('dialog')
    host.setAttribute('open', '')
    document.body.appendChild(host)

    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    expect(screen.queryByTestId('command-palette')).not.toBeInTheDocument()
    fireEvent.keyDown(window, { key: 'k', metaKey: true })
    expect(screen.queryByTestId('command-palette')).not.toBeInTheDocument()

    host.remove()
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    expect(screen.getByTestId('command-palette')).toBeInTheDocument()
  })

  it('clips top focus ring cleanly to panel top corners', () => {
    renderApp('/')
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    const dialog = screen.getByTestId('command-palette')
    const searchBar = within(dialog).getByTestId('command-palette-search-bar')

    expect(dialog.className).toContain('overflow-hidden')
    expect(searchBar.className).toContain('rounded-t-[calc(var(--radius-panel)-1px)]')
  })
})
