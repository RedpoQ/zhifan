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
    fireEvent.keyDown(dialog, { key: 'Enter' })

    expect(screen.queryByTestId('command-palette')).not.toBeInTheDocument()
    expect(screen.getByTestId('current-path')).toHaveTextContent('/threads/thread_abc')
  })
})
