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

// 未配置模型：Agent 面板只显示空状态，不发 /api/agent/* 请求。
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

// 工厂会被提升到文件顶部，所以 mock 函数本身也要提升，不能在工厂里引用 NOTE。
const { getNoteMock } = vi.hoisted(() => ({ getNoteMock: vi.fn() }))

vi.mock('@/lib/clients/notes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/notes')>()
  return { ...actual, getNote: getNoteMock }
})

const NOTE_REF: ContentRef = { kind: 'note', id: 'note_1', revision: 2 }

/** 页面桩：暴露当前路径、一份页面内草稿，以及两个旧路由入口（资料/工作区）。 */
function PageStub() {
  const { pathname } = useLocation()
  const [draft, setDraft] = useState('')
  return (
    <>
      <p data-testid="path">{pathname}</p>
      <input aria-label="页面内草稿" value={draft} onChange={(event) => setDraft(event.target.value)} />
      <Link to="/weakness/document/doc-1">打开旧复习队列文档</Link>
      <Link to="/learning">回到工作区</Link>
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

function navLink(label: string) {
  return within(mainNav()).getByRole('link', { name: label })
}

function clickNav(label: string) {
  fireEvent.click(navLink(label))
}

function currentPath() {
  return screen.getByTestId('path').textContent
}

function activeNavLabel() {
  return mainNav().querySelector('a[aria-current="page"]')?.textContent ?? null
}

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  resetChromeLayout()
  // 记忆是模块级会话状态：不重置会让上一个用例“记住”的路径漏到下一个用例。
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

describe('点击当前已选中的一级导航 → 回到该模块首页/列表', () => {
  it.each([
    // 旧复习队列明确归属“复习”，点分区入口回列表。
    ['/weakness/document/doc-1', '复习', '/review'],
    // 中央工作区与资料中心不归属任何分区：冷启动高亮「概览」，点它回概览。
    ['/learning', '概览', '/'],
    ['/upload', '概览', '/'],
    ['/analysis/doc-1', '概览', '/'],
    // 已在模块首页：仍然停在首页。
    ['/notes', '笔记', '/notes'],
    ['/goals', '目标', '/goals'],
  ])('%s 上点击「%s」到达 %s', (initialPath, label, expected) => {
    renderShell(initialPath)
    expect(activeNavLabel()).toBe(label)

    clickNav(label)

    expect(currentPath()).toBe(expected)
    expect(activeNavLabel()).toBe(label)
  })

  it('does not add a history entry when the module home is already current', async () => {
    const router = createMemoryRouter(
      [
        {
          element: <AppShell />,
          children: [{ path: '*', element: <PageStub /> }],
        },
      ],
      { initialEntries: ['/goals', '/notes'], initialIndex: 1 },
    )
    render(<RouterProvider router={router} />)
    expect(currentPath()).toBe('/notes')

    clickNav('笔记')
    expect(currentPath()).toBe('/notes')

    // 若这次点击真的 push 了一条历史，回退一次只会在 /notes 原地打转。
    await act(async () => {
      await router.navigate(-1)
    })
    expect(currentPath()).toBe('/goals')
  })

  it('keeps page-local state when re-clicking the current entry on its own home', () => {
    renderShell('/notes')
    fireEvent.change(screen.getByLabelText('页面内草稿'), { target: { value: '页面内未提交输入' } })

    clickNav('笔记')

    expect(currentPath()).toBe('/notes')
    // 无害空操作：同一个路由元素没有重建，页面内草稿还在。
    expect(screen.getByLabelText('页面内草稿')).toHaveValue('页面内未提交输入')
  })
})

describe('从其他模块进入同一模块 → 恢复本会话最近路径', () => {
  it('restores the last path that module owned instead of its home', () => {
    renderShell('/review')
    expect(currentPath()).toBe('/review')

    // 在复习分区里深入一层（旧复习队列的文档页）。
    fireEvent.click(screen.getByRole('link', { name: '打开旧复习队列文档' }))
    expect(currentPath()).toBe('/weakness/document/doc-1')
    expect(getRememberedSectionPath('review')).toBe('/weakness/document/doc-1')

    // 先去别的模块……
    clickNav('笔记')
    expect(currentPath()).toBe('/notes')
    expect(activeNavLabel()).toBe('笔记')

    // ……再回到复习：恢复最近上下文，而不是复习列表。
    expect(navLink('复习')).toHaveAttribute('href', '/weakness/document/doc-1')
    clickNav('复习')
    expect(currentPath()).toBe('/weakness/document/doc-1')
    expect(activeNavLabel()).toBe('复习')
  })

  it('falls back to the module home when the session has no memory for it', () => {
    renderShell('/notes')
    expect(getRememberedSectionPath('review')).toBeNull()

    clickNav('复习')

    expect(currentPath()).toBe('/review')
  })

  it('keeps the memory in session memory only, never in web storage', () => {
    const first = renderShell('/review')
    fireEvent.click(screen.getByRole('link', { name: '打开旧复习队列文档' }))
    clickNav('笔记')
    expect(getRememberedSectionPath('review')).toBe('/weakness/document/doc-1')

    // 路径记忆不落到任何 Web Storage：它不是对象关系，也不是持久偏好。
    expect(Object.keys(localStorage).filter((key) => /nav|section|path|remember/i.test(key))).toEqual([])
    expect(sessionStorage.length).toBe(0)
    expect(Object.keys(localStorage).filter((key) => localStorage.getItem(key)?.includes('/weakness/document/doc-1'))).toEqual([])

    // 冷启动（刷新）后失忆：每个入口都回各自首页。
    first.unmount()
    resetRememberedSection()
    renderShell('/learning')
    expect(getRememberedSectionPath('review')).toBeNull()
    expect(screen.getAllByRole('link', { name: '概览' }).at(-1)).toHaveAttribute('href', '/')
    expect(screen.getAllByRole('link', { name: '复习' }).at(-1)).toHaveAttribute('href', '/review')
    expect(activeNavLabel()).toBe('概览')
  })
})

describe('sticky 高亮规则保持不变', () => {
  it('highlights the last visited section on paths without a section, and the target follows it home', () => {
    renderShell('/review')
    fireEvent.click(screen.getByRole('link', { name: '回到工作区' }))
    expect(currentPath()).toBe('/learning')
    // 中央工作区没有明确归属：沿用最后真实访问的「复习」。
    expect(activeNavLabel()).toBe('复习')
    expect(navLink('复习')).toHaveAttribute('href', '/review')

    clickNav('复习')
    expect(currentPath()).toBe('/review')
  })

  it('keeps the cold-start fallback on the overview and no primary highlight in settings', () => {
    renderShell('/upload')
    expect(activeNavLabel()).toBe('概览')

    fireEvent.click(within(mainNav().closest('aside') as HTMLElement).getByRole('link', { name: '设置' }))
    expect(currentPath()).toBe('/settings')
    expect(activeNavLabel()).toBeNull()
  })
})

describe('切换导航不丢未保存草稿、对象身份与编辑状态', () => {
  it('keeps the note draft and workspace tab identity across module switches', async () => {
    workspaceStore.openTab(NOTE_REF)
    const before = workspaceStore.getSnapshot()
    const tabId = before.layout.panes.pane_1!.tabs[0]!.tabId

    renderShell('/learning')
    const textarea = await screen.findByDisplayValue<HTMLTextAreaElement>('笔记正文')
    // 编辑器实例在 `ready` 后的 effect 里才挂上 input 监听。先冲掉挂起 effect，
    // 否则高负载下输入事件可能早于监听注册（丢失的是测试的按键，不是产品行为）。
    await act(async () => {})
    fireEvent.input(textarea, { target: { value: '未保存的草稿' } })
    await waitFor(() => expect(noteDraftStore.isDirty(NOTE_REF)).toBe(true))

    clickNav('笔记')
    expect(currentPath()).toBe('/notes')
    expect(screen.getByTestId('workspace-shell')).toHaveAttribute('hidden')
    // 工作区隐藏而不卸载：草稿与编辑内容还在同一个编辑器里。
    expect(screen.getByDisplayValue<HTMLTextAreaElement>('未保存的草稿')).toBe(textarea)
    expect(noteDraftStore.isDirty(NOTE_REF)).toBe(true)

    clickNav('概览')
    expect(currentPath()).toBe('/')
    expect(screen.getByDisplayValue<HTMLTextAreaElement>('未保存的草稿')).toBe(textarea)

    // 回到工作区：同一个标签、同一份布局、同一份草稿。
    fireEvent.click(screen.getByRole('link', { name: '回到工作区' }))
    expect(screen.getByTestId('workspace-shell')).not.toHaveAttribute('hidden')
    expect(screen.getByDisplayValue<HTMLTextAreaElement>('未保存的草稿')).toBe(textarea)

    const after = workspaceStore.getSnapshot()
    expect(after.revision).toBe(before.revision)
    expect(after.layout).toEqual(before.layout)
    expect(after.focusedPaneId).toBe(before.focusedPaneId)
    expect(after.layout.panes.pane_1!.tabs[0]!.tabId).toBe(tabId)
    expect(after.layout.panes.pane_1!.tabs[0]!.content).toEqual(NOTE_REF)
  })
})
