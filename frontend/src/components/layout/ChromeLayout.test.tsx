import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import {
  AGENT_DEFAULT_WIDTH,
  AGENT_MAX_WIDTH,
  AGENT_MIN_WIDTH,
  CHROME_LAYOUT_STORAGE_KEY,
  RESIZE_STEP,
  SIDEBAR_DEFAULT_WIDTH,
  SIDEBAR_MAX_WIDTH,
  SIDEBAR_MIN_WIDTH,
  getChromeLayout,
  resetChromeLayout,
  setAgentOpen,
} from '@/lib/chrome/layout-preferences'
import { resetRememberedSection } from '@/lib/chrome/nav-selection'
import { workspaceStore } from '@/lib/workspace/workspace-store'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

// 已配置模型：让 Agent 面板渲染真实的输入框，用于验证草稿不丢。
vi.mock('@/lib/desktop-config-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/desktop-config-api')>()
  return {
    ...actual,
    getConfigStatus: vi.fn().mockResolvedValue({
      configured: true,
      provider: 'deepseek',
      has_api_key: true,
      base_url: 'https://api.deepseek.com',
      model: 'deepseek-chat',
      llm_enabled: true,
      state: 'configured',
      last_test_message: null,
    }),
  }
})

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return { ...actual, createRun: vi.fn(), getRun: vi.fn(), getRunEvents: vi.fn(), cancelRun: vi.fn() }
})

// jsdom 没有 PointerEvent：用 MouseEvent 承载 clientX，并保留 pointerId。
class TestPointerEvent extends MouseEvent {
  pointerId: number
  constructor(type: string, init: PointerEventInit = {}) {
    super(type, init)
    this.pointerId = init.pointerId ?? 1
  }
}

function LocationProbe() {
  return <p data-testid="path">{useLocation().pathname}</p>
}

function renderShell(path = '/') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route element={<AppShell />}>
          <Route path="*" element={<><h1>页面正文</h1><LocationProbe /></>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

function storedLayout() {
  const raw = localStorage.getItem(CHROME_LAYOUT_STORAGE_KEY)
  return raw === null ? null : JSON.parse(raw)
}

beforeEach(() => {
  localStorage.clear()
  resetChromeLayout()
  resetRememberedSection()
  workspaceStore.reset()
  vi.stubGlobal('PointerEvent', TestPointerEvent)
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

describe('Sidebar resize handle', () => {
  it('exposes separator semantics with the current width and bounds', () => {
    renderShell('/')
    const handle = screen.getByRole('separator', { name: '调整侧栏宽度' })

    expect(handle).toHaveAttribute('aria-orientation', 'vertical')
    expect(handle).toHaveAttribute('aria-valuenow', String(SIDEBAR_DEFAULT_WIDTH))
    expect(handle).toHaveAttribute('aria-valuemin', String(SIDEBAR_MIN_WIDTH))
    expect(handle).toHaveAttribute('aria-valuemax', String(SIDEBAR_MAX_WIDTH))
    expect(handle).toHaveAttribute('tabindex', '0')
  })

  it('changes the real width while dragging, keeps it after release and persists it', () => {
    const { container } = renderShell('/')
    const handle = screen.getByRole('separator', { name: '调整侧栏宽度' })

    fireEvent.pointerDown(handle, { clientX: SIDEBAR_DEFAULT_WIDTH, button: 0, pointerId: 1 })
    fireEvent.pointerMove(handle, { clientX: SIDEBAR_DEFAULT_WIDTH + 80, pointerId: 1 })
    // 拖动过程中就更新（不是释放后才更新）。
    expect(handle).toHaveAttribute('aria-valuenow', String(SIDEBAR_DEFAULT_WIDTH + 80))
    expect(container.querySelector('.app-shell')).toHaveStyle(`--shell-sidebar-width: ${SIDEBAR_DEFAULT_WIDTH + 80}px`)

    fireEvent.pointerUp(handle, { pointerId: 1 })
    expect(getChromeLayout().sidebarWidth).toBe(SIDEBAR_DEFAULT_WIDTH + 80)
    expect(storedLayout().sidebarWidth).toBe(SIDEBAR_DEFAULT_WIDTH + 80)
  })

  it('clamps to the min/max range instead of running past it', () => {
    renderShell('/')
    const handle = screen.getByRole('separator', { name: '调整侧栏宽度' })

    fireEvent.pointerDown(handle, { clientX: 200, button: 0, pointerId: 1 })
    fireEvent.pointerMove(handle, { clientX: -5000, pointerId: 1 })
    expect(handle).toHaveAttribute('aria-valuenow', String(SIDEBAR_MIN_WIDTH))

    fireEvent.pointerMove(handle, { clientX: 5000, pointerId: 1 })
    expect(handle).toHaveAttribute('aria-valuenow', String(SIDEBAR_MAX_WIDTH))
    fireEvent.pointerUp(handle, { pointerId: 1 })
  })

  it('restores the default width on double click and on Home', () => {
    renderShell('/')
    const handle = screen.getByRole('separator', { name: '调整侧栏宽度' })

    fireEvent.keyDown(handle, { key: 'ArrowRight' })
    expect(handle).toHaveAttribute('aria-valuenow', String(SIDEBAR_DEFAULT_WIDTH + RESIZE_STEP))
    fireEvent.doubleClick(handle)
    expect(handle).toHaveAttribute('aria-valuenow', String(SIDEBAR_DEFAULT_WIDTH))

    fireEvent.keyDown(handle, { key: 'ArrowLeft' })
    expect(handle).toHaveAttribute('aria-valuenow', String(SIDEBAR_DEFAULT_WIDTH - RESIZE_STEP))
    fireEvent.keyDown(handle, { key: 'Home' })
    expect(handle).toHaveAttribute('aria-valuenow', String(SIDEBAR_DEFAULT_WIDTH))
  })
})

describe('Agent panel resize handle', () => {
  it('is only present while the panel is open and resizes it with inverted direction', () => {
    const { container } = renderShell('/')
    expect(screen.queryByRole('separator', { name: '调整 Agent 面板宽度' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    const handle = screen.getByRole('separator', { name: '调整 Agent 面板宽度' })
    expect(handle).toHaveAttribute('aria-valuenow', String(AGENT_DEFAULT_WIDTH))
    expect(handle).toHaveAttribute('aria-valuemin', String(AGENT_MIN_WIDTH))
    expect(handle).toHaveAttribute('aria-valuemax', String(AGENT_MAX_WIDTH))

    // 右侧面板：指针向左 = 变宽。
    fireEvent.pointerDown(handle, { clientX: 800, button: 0, pointerId: 3 })
    fireEvent.pointerMove(handle, { clientX: 740, pointerId: 3 })
    expect(handle).toHaveAttribute('aria-valuenow', String(AGENT_DEFAULT_WIDTH + 60))
    expect(container.querySelector('.app-shell')).toHaveStyle(`--shell-agent-width: ${AGENT_DEFAULT_WIDTH + 60}px`)
    fireEvent.pointerUp(handle, { pointerId: 3 })

    fireEvent.keyDown(handle, { key: 'ArrowRight' })
    expect(handle).toHaveAttribute('aria-valuenow', String(AGENT_DEFAULT_WIDTH + 60 - RESIZE_STEP))
    fireEvent.doubleClick(handle)
    expect(handle).toHaveAttribute('aria-valuenow', String(AGENT_DEFAULT_WIDTH))
  })
})

describe('Shell layout preferences persist separately from content state', () => {
  it('keeps width and open/collapsed preferences across a remount (refresh) and module switch', () => {
    const first = renderShell('/notes')
    fireEvent.pointerDown(screen.getByRole('separator', { name: '调整侧栏宽度' }), { clientX: SIDEBAR_DEFAULT_WIDTH, button: 0, pointerId: 1 })
    fireEvent.pointerMove(screen.getByRole('separator', { name: '调整侧栏宽度' }), { clientX: SIDEBAR_DEFAULT_WIDTH + 60, pointerId: 1 })
    fireEvent.pointerUp(screen.getByRole('separator', { name: '调整侧栏宽度' }), { pointerId: 1 })
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    first.unmount()

    const second = renderShell('/goals')
    // 切模块/刷新后是同一个面板、同一份宽度，而不是“目标里收起、笔记里又是一份”。
    expect(second.container.querySelector('.app-shell')).toHaveAttribute('data-agent', 'open')
    expect(second.container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'expanded')
    expect(screen.getByRole('separator', { name: '调整侧栏宽度' })).toHaveAttribute('aria-valuenow', String(SIDEBAR_DEFAULT_WIDTH + 60))
    expect(screen.getByRole('complementary', { name: 'Agent' })).toBeInTheDocument()
    expect(storedLayout()).toMatchObject({ sidebarWidth: SIDEBAR_DEFAULT_WIDTH + 60, agentOpen: true })
  })

  it('does not touch workspace content state when the layout changes', () => {
    renderShell('/learning')
    workspaceStore.openTab({ kind: 'note', id: 'note_keep', revision: 1 })
    const before = workspaceStore.getSnapshot()

    fireEvent.pointerDown(screen.getByRole('separator', { name: '调整侧栏宽度' }), { clientX: SIDEBAR_DEFAULT_WIDTH, button: 0, pointerId: 1 })
    fireEvent.pointerMove(screen.getByRole('separator', { name: '调整侧栏宽度' }), { clientX: 280, pointerId: 1 })
    fireEvent.pointerUp(screen.getByRole('separator', { name: '调整侧栏宽度' }), { pointerId: 1 })
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))

    const after = workspaceStore.getSnapshot()
    expect(after.revision).toBe(before.revision)
    expect(after.layout).toEqual(before.layout)
    expect(after.focusedPaneId).toBe(before.focusedPaneId)
  })

  it('resets every layout preference (including the storage namespace) without touching content', async () => {
    renderShell('/')
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    expect(localStorage.getItem(CHROME_LAYOUT_STORAGE_KEY)).not.toBeNull()

    await act(async () => { resetChromeLayout() })

    expect(localStorage.getItem(CHROME_LAYOUT_STORAGE_KEY)).toBeNull()
    expect(getChromeLayout()).toEqual({
      sidebarWidth: SIDEBAR_DEFAULT_WIDTH,
      sidebarCollapsed: false,
      agentWidth: AGENT_DEFAULT_WIDTH,
      agentOpen: false,
    })
    expect(screen.getByRole('button', { name: '打开 Agent' })).toBeInTheDocument()
  })
})

describe('Agent entry, focus and draft', () => {
  it('keeps a single restore entry in the content top bar when closed, and moves close to the panel title', () => {
    renderShell('/notes')
    const banner = screen.getByRole('banner')
    const restore = screen.getByRole('button', { name: '打开 Agent' })
    expect(banner).toContainElement(restore)
    expect(screen.queryByRole('button', { name: '关闭 Agent' })).not.toBeInTheDocument()

    fireEvent.click(restore)
    expect(screen.getByRole('complementary', { name: 'Agent' })).toBeInTheDocument()
    const header = screen.getByTestId('agent-panel-header')
    expect(header.lastElementChild).toBe(screen.getByRole('button', { name: '关闭 Agent' }))
    // 打开时不再在顶栏留第二个入口，避免两份开关。
    expect(screen.queryByRole('button', { name: '打开 Agent' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '关闭 Agent' }))
    expect(screen.getByRole('banner')).toContainElement(screen.getByRole('button', { name: '打开 Agent' }))
  })

  it('closes on Escape and returns focus to the restore entry', async () => {
    renderShell('/notes')
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    const input = await screen.findByLabelText('给 Agent 的消息')
    input.focus()

    fireEvent.keyDown(input, { key: 'Escape' })

    const restore = screen.getByRole('button', { name: '打开 Agent' })
    expect(restore).toHaveFocus()
    expect(screen.getByRole('complementary', { name: 'Agent', hidden: true })).toHaveClass('hidden')
  })

  it('keeps the draft across close and across a module switch', async () => {
    renderShell('/notes')
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    const input = await screen.findByLabelText('给 Agent 的消息')
    fireEvent.change(input, { target: { value: '未发送的草稿' } })

    fireEvent.click(screen.getByRole('button', { name: '关闭 Agent' }))
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    expect(await screen.findByLabelText('给 Agent 的消息')).toHaveValue('未发送的草稿')

    // 切换一级分区不重建面板，也不丢草稿。
    fireEvent.click(screen.getByRole('link', { name: '笔记' }))
    expect(screen.getByLabelText('给 Agent 的消息')).toHaveValue('未发送的草稿')
  })

  it('restores the same panel state after a refresh while the draft stays in memory only', () => {
    const first = renderShell('/notes')
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    first.unmount()

    renderShell('/review')
    expect(screen.getByRole('complementary', { name: 'Agent' })).toBeInTheDocument()
    // 草稿没有写进布局偏好命名空间：它是会话状态，不是布局偏好。
    expect(storedLayout()).not.toHaveProperty('draft')
  })

  it('opens the panel from the shell store without a second owner', async () => {
    renderShell('/notes')
    await act(async () => { setAgentOpen(true) })
    expect(screen.getByRole('complementary', { name: 'Agent' })).not.toHaveClass('hidden')
  })
})
