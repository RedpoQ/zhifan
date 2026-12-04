import { useState } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { createMemoryRouter, Link, MemoryRouter, Route, RouterProvider, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'
import {
  getRememberedSectionPath,
  resetRememberedSection,
} from '@/lib/chrome/nav-selection'
import type { NoteRecord } from '@/lib/clients/notes'
import { noteDraftStore } from '@/lib/notes/editor-adapter'
import type { ContentRef } from '@/lib/workspace/content-ref'
import { workspaceStore } from '@/lib/workspace/workspace-store'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

vi.mock('@/lib/desktop-config-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/desktop-config-api')>()
  return {
    ...actual,
    getConfigStatus: vi.fn().mockResolvedValue({
      configured: false,
      provider: null,
      has_api_key: false,
      base_url: null,
      model: null,
      llm_enabled: false,
      state: 'unconfigured',
      last_test_message: null,
    }),
  }
})

const NOTE: NoteRecord = {
  id: 'note_1',
  title: '笔记标题',
  bodyMarkdown: '笔记正文',
  revision: 2,
  folderId: null,
  createdAt: '2026-11-05T10:00:00+00:00',
  updatedAt: '2026-11-05T10:00:00+00:00',
  deletedAt: null,
}

const { getNoteMock } = vi.hoisted(() => ({ getNoteMock: vi.fn() }))

vi.mock('@/lib/clients/notes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/notes')>()
  return { ...actual, getNote: getNoteMock }
})

const NOTE_REF: ContentRef = { kind: 'note', id: 'note_1', revision: 2 }

function PageStub() {
  const { pathname } = useLocation()
  const [draft, setDraft] = useState('')
  return (
    <>
      <p data-testid="path">{pathname}</p>
      <input aria-label="page-draft" value={draft} onChange={(event) => setDraft(event.target.value)} />
      <Link to="/threads/thread-1">open-thread</Link>
      <Link to="/learning">back-to-workspace</Link>
    </>
  )
}

function renderShell(initialPath = '/') {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route element={<AppShell />}>
          <Route path="*" element={<PageStub />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

function mainNav() {
  return screen.getByRole('navigation', { name: '主导航' })
}

function primaryThreadLink(): HTMLElement {
  const link = mainNav().querySelector('a[href="/"]')
  if (!(link instanceof HTMLElement)) throw new Error('primary nav entry not rendered')
  return link
}

function activeSidebarHref() {
  const sidebar = document.querySelector('aside.shell-sidebar')
  return sidebar?.querySelector('a[aria-current="page"]')?.getAttribute('href') ?? null
}

function activeNavHref() {
  return mainNav().querySelector('a[aria-current="page"]')?.getAttribute('href') ?? null
}

const PAGE_DRAFT = 'page-draft'
const PAGE_INPUT = 'page-local-input'
const UNSAVED_DRAFT = 'unsaved-draft'
const NOTE_BODY = NOTE.bodyMarkdown

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  resetChromeLayout()
  resetRememberedSection()
  workspaceStore.reset()
  getNoteMock.mockReset()
  getNoteMock.mockResolvedValue(NOTE)
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', {
    configurable: true,
    value: function (this: HTMLDialogElement) {
      this.setAttribute('open', '')
      this.querySelector<HTMLButtonElement>('button')?.focus()
    },
  })
  Object.defineProperty(HTMLDialogElement.prototype, 'close', {
    configurable: true,
    value: function (this: HTMLDialogElement) {
      this.removeAttribute('open')
    },
  })
})

afterEach(() => {
  noteDraftStore.clear(NOTE_REF)
  workspaceStore.reset()
})

describe('学习线程极简导航与会话记忆', () => {
  it.each([
    ['/learning', '/', '/'],
    ['/upload', '/upload', '/'],
    ['/notes', '/notes', '/'],
    ['/analysis/doc-1', '/', '/'],
    ['/threads/thread-1', '/', '/'],
  ] as const)('在 %s 点击主入口回到 %s', (initialPath, initialActiveHref, expected) => {
    renderShell(initialPath)
    expect(activeSidebarHref()).toBe(initialActiveHref)
    if (initialActiveHref !== '/') {
      expect(activeNavHref()).toBeNull()
    }

    fireEvent.click(primaryThreadLink())

    expect(screen.getByTestId('path').textContent).toBe(expected)
    expect(activeNavHref()).toBe('/')
  })

  it('does not add a history entry when the primary home is already current', async () => {
    const router = createMemoryRouter(
      [
        {
          element: <AppShell />,
          children: [{ path: '*', element: <PageStub /> }],
        },
      ],
      { initialEntries: ['/notes', '/'], initialIndex: 1 },
    )
    render(<RouterProvider router={router} />)
    expect(screen.getByTestId('path').textContent).toBe('/')

    fireEvent.click(primaryThreadLink())
    expect(screen.getByTestId('path').textContent).toBe('/')

    await act(async () => {
      await router.navigate(-1)
    })
    expect(screen.getByTestId('path').textContent).toBe('/notes')
  })

  it('keeps page-local state when re-clicking the current entry on /', () => {
    renderShell('/')
    fireEvent.change(screen.getByLabelText(PAGE_DRAFT), { target: { value: PAGE_INPUT } })

    fireEvent.click(primaryThreadLink())

    expect(screen.getByTestId('path').textContent).toBe('/')
    expect(screen.getByLabelText(PAGE_DRAFT)).toHaveValue(PAGE_INPUT)
  })

  it('remembers /threads/:threadId context inside session memory without touching web storage', () => {
    renderShell('/')
    fireEvent.click(screen.getByRole('link', { name: 'open-thread' }))
    expect(screen.getByTestId('path').textContent).toBe('/threads/thread-1')
    expect(getRememberedSectionPath('threads')).toBe('/threads/thread-1')
    expect(sessionStorage.length).toBe(0)
  })

  it('says which entry produces what: a thread from a question, only material from a file (#155)', () => {
    renderShell('/')
    const sidebar = document.querySelector('aside.shell-sidebar') as HTMLElement

    // 入口不合并（收敛方案 b）：差异写在一句可见的话里，说清各自产出什么。
    const difference = within(sidebar).getByTestId('sidebar-entry-difference')
    expect(difference).toBeVisible()
    expect(difference).toHaveTextContent(/学习线程/)
    expect(difference).toHaveTextContent(/资料/)

    // 折叠轨靠 title 当工具提示：它仍是控件名，不拿长句顶替（导航契约）。
    expect(within(sidebar).getByRole('link', { name: '开始新学习' })).toHaveAttribute(
      'title',
      '开始新学习',
    )
    expect(within(sidebar).getByRole('link', { name: '资料库' })).toHaveAttribute(
      'title',
      '资料库',
    )
  })

  it('hides learning sidebar in settings while preserving settings navigation', () => {
    renderShell('/upload')
    expect(activeSidebarHref()).toBe('/upload')
    expect(activeNavHref()).toBeNull()

    fireEvent.click(document.querySelector('aside.shell-sidebar footer a[href="/settings"]') as HTMLElement)
    expect(screen.getByTestId('path').textContent).toBe('/settings')
    expect(document.querySelector('aside.shell-sidebar')).toBeNull()
    const settingsNav = screen.getByRole('navigation', { name: '设置分类' })
    expect(settingsNav.querySelectorAll('a[aria-current="page"]')).toHaveLength(1)
  })
})

describe('切换导航不丢未保存草稿、对象身份与编辑状态', () => {
  it('keeps the note draft and workspace tab identity across primary entry switches', async () => {
    workspaceStore.openTab(NOTE_REF)
    const before = workspaceStore.getSnapshot()
    const tabId = before.layout.panes.pane_1!.tabs[0]!.tabId

    renderShell('/learning')
    const textarea = await screen.findByDisplayValue<HTMLTextAreaElement>(NOTE_BODY)
    await act(async () => {})
    fireEvent.input(textarea, { target: { value: UNSAVED_DRAFT } })
    await waitFor(() => expect(noteDraftStore.isDirty(NOTE_REF)).toBe(true))

    // b0cfd3e7 后侧栏底部低频区只剩「设置」（切过去会换掉整个学习布局），所以
    // 这里用一级入口切走再回来：工作区在 /learning 之外只是隐藏、不卸载。
    fireEvent.click(primaryThreadLink())
    expect(screen.getByTestId('path').textContent).toBe('/')
    expect(screen.getByTestId('workspace-shell')).toHaveAttribute('hidden')
    expect(screen.getByDisplayValue<HTMLTextAreaElement>(UNSAVED_DRAFT)).toBe(textarea)
    expect(noteDraftStore.isDirty(NOTE_REF)).toBe(true)

    fireEvent.click(screen.getByRole('link', { name: 'back-to-workspace' }))
    expect(screen.getByTestId('path').textContent).toBe('/learning')
    expect(screen.getByTestId('workspace-shell')).not.toHaveAttribute('hidden')
    expect(screen.getByDisplayValue<HTMLTextAreaElement>(UNSAVED_DRAFT)).toBe(textarea)

    // 再切出去一次：往返后标签对象仍是同一个（没有因为切导航被重建）。
    fireEvent.click(primaryThreadLink())
    expect(screen.getByTestId('path').textContent).toBe('/')
    expect(screen.getByTestId('workspace-shell')).toHaveAttribute('hidden')
    expect(noteDraftStore.isDirty(NOTE_REF)).toBe(true)

    const after = workspaceStore.getSnapshot()
    expect(after.revision).toBe(before.revision)
    expect(after.layout).toEqual(before.layout)
    expect(after.focusedPaneId).toBe(before.focusedPaneId)
    expect(after.layout.panes.pane_1!.tabs[0]!.tabId).toBe(tabId)
    expect(after.layout.panes.pane_1!.tabs[0]!.content).toEqual(NOTE_REF)
  })
})
