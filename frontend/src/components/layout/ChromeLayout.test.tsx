import { act, fireEvent, render, screen } from '@testing-library/react'
import { twMerge } from 'tailwind-merge'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import {
  AGENT_DEFAULT_WIDTH,
  CHROME_LAYOUT_STORAGE_KEY,
  DEFAULT_CHROME_LAYOUT,
  SIDEBAR_DEFAULT_WIDTH,
  getChromeLayout,
  resetChromeLayout,
  setAgentOpen,
  setAgentWidth,
} from '@/lib/chrome/layout-preferences'
import {
  SHELL_AGENT_RAIL_WIDTH,
  SHELL_COLLAPSE_THRESHOLDS,
  SHELL_DRAG_FLOORS,
  SHELL_MIN_WIDTHS,
  fitShellColumns,
  shellAgentLayerWidth,
  shellAgentRatioBounds,
  type ShellVisibility,
  type ShellWidths,
} from '@/lib/chrome/shell-layout'
import { HIT_TARGET_Z_INDEX, POINTER_TARGET_MIN } from '@/lib/chrome/hit-target'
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
  return {
    ...actual,
    // 能力端点是就绪判据的第二份事实：runtime 已装配才可能渲染输入框。
    getAgentCapability: vi.fn().mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: null,
    }),
    createRun: vi.fn(),
    getRun: vi.fn(),
    getRunEvents: vi.fn(),
    cancelRun: vi.fn(),
  }
})

// jsdom 没有 PointerEvent：用 MouseEvent 承载 clientX，并保留 pointerId。
class TestPointerEvent extends MouseEvent {
  pointerId: number
  constructor(type: string, init: PointerEventInit = {}) {
    super(type, init)
    this.pointerId = init.pointerId ?? 1
  }
}

/** 测试用的外壳宽度：与 `window.innerWidth` 一致。 */
const SHELL_WIDTH = 1440

const DEFAULT_WIDTHS: ShellWidths = {
  sidebar: SIDEBAR_DEFAULT_WIDTH,
  agent: AGENT_DEFAULT_WIDTH,
}
const EXPANDED: ShellVisibility = { sidebarCollapsed: false, agentOpen: false, sidebarResizable: false }

/** 当前窗口下这一帧的三栏宽度；拖动几何与断言都用它，不硬编码比例。 */
function fitFor(
  widths: ShellWidths = DEFAULT_WIDTHS,
  visibility: ShellVisibility = EXPANDED,
  shellWidth = SHELL_WIDTH,
) {
  return fitShellColumns(widths, shellWidth, { sidebarResizable: false, ...visibility })
}

function LocationProbe() {
  return <p data-testid="path">{useLocation().pathname}</p>
}

/** 折叠图标轨上影响命中区的尺寸类，经过 tailwind 冲突消解（`min-h-10`+`min-h-0` 取后者）。 */
function railBoxTokens(element: HTMLElement): string[] {
  return twMerge(element.className)
    .split(/\s+/)
    .filter((token) => /^-?(h|w|min-h|min-w|p|px|py|pt|pr|pb|pl|shrink|grow)-/.test(token))
    .sort()
}

function renderShell(path = '/overview') {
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

/**
 * 只有 Agent 保留可拖动分隔线，左导航栏固定为两档切换。
 */
function agentSeparator(): HTMLElement {
  const handles = screen.getAllByRole('separator')
  if (handles.length === 0) throw new Error('agent separator not rendered')
  return handles[handles.length - 1]!
}

/** Agent 的恢复入口与关闭按钮：都由 `aria-controls` / 面板标题行定位。 */
function agentTrigger(): HTMLButtonElement {
  const button = document.querySelector<HTMLButtonElement>('button[aria-controls="agent-dock"]')
  if (!button) throw new Error('agent trigger not rendered')
  return button
}

function agentCloseButton(): HTMLElement {
  // 标题行还带菜单（里面有 button），所以按可访问名定位关闭键，不取“第一个 button”。
  const button = document.querySelector('[data-testid="agent-panel-header"] button[aria-label="关闭教练"]')
  if (!(button instanceof HTMLElement)) throw new Error('agent close button not rendered')
  return button
}

/** 测试自带的草稿内容（数据，不是界面文案）。 */
const DRAFT = '未发送的草稿'

function drag(handle: HTMLElement, fromX: number, toX: number, pointerId = 1) {
  fireEvent.pointerDown(handle, { clientX: fromX, button: 0, pointerId })
  fireEvent.pointerMove(handle, { clientX: toX, pointerId })
  fireEvent.pointerUp(handle, { clientX: toX, pointerId })
}

/** CSS 变量读的是元素上真实生效的 inline style，不读组件内部状态。 */
function cssVar(container: HTMLElement, name: string): string {
  return (container.querySelector('.app-shell') as HTMLElement).style.getPropertyValue(name)
}

beforeEach(() => {
  localStorage.clear()
  resetChromeLayout()
  resetRememberedSection()
  workspaceStore.reset()
  vi.stubGlobal('PointerEvent', TestPointerEvent)
  // jsdom 没有真实布局：`clientWidth` 是 0，外壳宽度回落到窗口宽度。
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: SHELL_WIDTH, writable: true })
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

describe('Sidebar two-state toggle: fixed expanded width vs 48px icon rail', () => {
  it('mounts desktop navigation only at desktop widths', async () => {
    window.innerWidth = 767
    renderShell('/overview')

    expect(document.getElementById('desktop-navigation')).toBeNull()
    expect(screen.getByRole('button', { name: '打开导航' })).toBeInTheDocument()

    window.innerWidth = 768
    fireEvent(window, new Event('resize'))
    expect(await screen.findByRole('navigation', { name: '主导航' })).toBeInTheDocument()
  })

  it('renders no resize separator on the left sidebar and toggles cleanly between 220px and 48px', () => {
    const { container } = renderShell('/overview')
    // Agent 关闭时整壳不再渲染任何拖动分隔线（左栏已收成固定两档）。
    expect(screen.queryAllByRole('separator')).toHaveLength(0)
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'expanded')
    expect(cssVar(container, '--shell-sidebar-width')).toBe(`${SIDEBAR_DEFAULT_WIDTH}px`)

    fireEvent.click(screen.getByRole('button', { name: '收起侧栏' }))
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'collapsed')
    expect(cssVar(container, '--shell-sidebar-width')).toBe(`${SHELL_MIN_WIDTHS.sidebar}px`)

    const nav = container.querySelector('aside.shell-sidebar nav') as HTMLElement
    expect(nav.querySelectorAll('a[data-nav-id]')).toHaveLength(2)
    expect(container.querySelector('aside.shell-sidebar a[href="/settings"]')).not.toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '展开侧栏' }))
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'expanded')
    expect(cssVar(container, '--shell-sidebar-width')).toBe(`${SIDEBAR_DEFAULT_WIDTH}px`)
  })

  it('gives every collapsed rail icon the same hit box (#169: 导入 / 新建 不再小一圈)', () => {
    const { container } = renderShell('/overview')
    fireEvent.click(screen.getByRole('button', { name: '收起侧栏' }))

    const rail = container.querySelector('aside.shell-sidebar') as HTMLElement
    const navEntry = rail.querySelector('a[data-nav-id="threads"]') as HTMLElement
    const importTrigger = rail.querySelector('[data-testid="sidebar-import-trigger"]') as HTMLElement
    const settingsEntry = rail.querySelector('a[href="/settings"]') as HTMLElement

    // 三个都是同一个图标轨按钮：冲突消解后的尺寸/内边距 token 必须完全相同。
    const navBox = railBoxTokens(navEntry)
    expect(navBox).toContain('h-9')
    expect(navBox).toContain('w-9')
    expect(railBoxTokens(importTrigger)).toEqual(navBox)
    expect(railBoxTokens(settingsEntry)).toEqual(navBox)
  })

  it('draws the hit layer above the neighbouring pane on the Agent separator', () => {
    renderShell('/overview')
    fireEvent.click(agentTrigger())

    const handle = agentSeparator()
    const hit = handle.querySelector('[data-testid="pane-resizer-hit"]') as HTMLElement
    expect(hit).not.toBeNull()
    expect(Number(hit.style.zIndex)).toBe(HIT_TARGET_Z_INDEX)
    expect(Number(hit.style.zIndex)).toBeGreaterThan(0)
    const declared = handle.getAttribute('aria-description') ?? ''
    expect(declared).toContain(`${POINTER_TARGET_MIN}px`)
  })

  it('isolates both side panels with layout containment without clipping (no paint containment)', () => {
    renderShell('/overview')
    fireEvent.click(agentTrigger())

    expect(document.querySelector('aside.shell-sidebar')).toHaveStyle('contain: layout style')
    expect(document.querySelector('[data-shell-leaf="agent"]')).toHaveStyle('contain: layout style')
  })
})

describe('Agent panel resize handle', () => {
  it('is only present while the panel is open and resizes the px width', () => {
    const { container } = renderShell('/overview')
    expect(screen.queryAllByRole('separator')).toHaveLength(0)

    fireEvent.click(agentTrigger())
    expect(screen.getAllByRole('separator')).toHaveLength(1)
    const fit = fitFor(DEFAULT_WIDTHS, { sidebarCollapsed: false, agentOpen: true })
    const handle = agentSeparator()
    const bounds = shellAgentRatioBounds(fit)
    expect(handle).toHaveAttribute(
      'aria-valuenow',
      String(Math.round((fit.widths.center / shellAgentLayerWidth(fit)) * 100)),
    )
    expect(handle).toHaveAttribute('aria-valuemin', String(Math.round(bounds.min * 100)))
    expect(handle).toHaveAttribute('aria-valuemax', String(Math.round(bounds.max * 100)))

    // 右侧面板：指针向左 = Agent 变宽。拖动中只改 CSS 变量，松手才提交 px。
    fireEvent.pointerDown(handle, { clientX: 800, button: 0, pointerId: 3 })
    fireEvent.pointerMove(handle, { clientX: 740, pointerId: 3 })
    expect(cssVar(container, '--shell-agent-width')).toBe(`${AGENT_DEFAULT_WIDTH + 60}px`)
    expect(getChromeLayout().agentWidth).toBe(AGENT_DEFAULT_WIDTH)
    fireEvent.pointerUp(handle, { clientX: 740, pointerId: 3 })
    expect(getChromeLayout().agentWidth).toBe(AGENT_DEFAULT_WIDTH + 60)
    expect(storedLayout().agentWidth).toBe(AGENT_DEFAULT_WIDTH + 60)

    // ArrowLeft 让 Agent 更宽；双击回到默认宽度。
    const fitAfter = fitFor(
      { sidebar: SIDEBAR_DEFAULT_WIDTH, agent: AGENT_DEFAULT_WIDTH + 60 },
      { sidebarCollapsed: false, agentOpen: true },
    )
    fireEvent.keyDown(agentSeparator(), { key: 'ArrowLeft' })
    expect(getChromeLayout().agentWidth).toBe(
      Math.round(AGENT_DEFAULT_WIDTH + 60 + 0.01 * shellAgentLayerWidth(fitAfter)),
    )
    fireEvent.doubleClick(agentSeparator())
    expect(getChromeLayout().agentWidth).toBe(AGENT_DEFAULT_WIDTH)
  })

  it('syncs the CSS var when an agent commit normalizes back to the stored 240px', () => {
    act(() => setAgentWidth(SHELL_MIN_WIDTHS.agent))
    const { container } = renderShell('/overview')
    fireEvent.click(agentTrigger())
    expect(cssVar(container, '--shell-agent-width')).toBe(`${SHELL_MIN_WIDTHS.agent}px`)

    fireEvent.pointerDown(agentSeparator(), { clientX: 0, button: 0, pointerId: 13 })
    fireEvent.pointerMove(agentSeparator(), { clientX: 35, pointerId: 13 })
    expect(cssVar(container, '--shell-agent-width')).toBe('205px')
    fireEvent.pointerUp(agentSeparator(), { clientX: 35, pointerId: 13 })

    expect(getChromeLayout().agentOpen).toBe(true)
    expect(getChromeLayout().agentWidth).toBe(SHELL_MIN_WIDTHS.agent)
    expect(cssVar(container, '--shell-agent-width')).toBe(`${SHELL_MIN_WIDTHS.agent}px`)
  })

  it('has no 480px cap: the panel can be widened to 45% of the shell', () => {
    const { container } = renderShell('/overview')
    fireEvent.click(agentTrigger())
    const fit = fitFor(DEFAULT_WIDTHS, { sidebarCollapsed: false, agentOpen: true })
    const handle = agentSeparator()
    const wantedAgent = Math.round(0.45 * SHELL_WIDTH)

    fireEvent.pointerDown(handle, { clientX: 800, button: 0, pointerId: 6 })
    fireEvent.pointerMove(handle, {
      clientX: 800 + (fit.widths.agent - wantedAgent),
      pointerId: 6,
    })
    expect(cssVar(container, '--shell-agent-width')).toBe(`${wantedAgent}px`)
    expect(getChromeLayout().agentWidth).toBe(AGENT_DEFAULT_WIDTH)
    fireEvent.pointerUp(handle, { clientX: 0, pointerId: 6 })
    expect(getChromeLayout().agentWidth).toBe(wantedAgent)
    expect(getChromeLayout().agentWidth).toBeGreaterThan(480)
  })

  it('closes the panel when the drag ends below 200px and reopens at the previous px', () => {
    const { container } = renderShell('/overview')
    fireEvent.click(agentTrigger())
    const fit = fitFor(DEFAULT_WIDTHS, { sidebarCollapsed: false, agentOpen: true })
    const handle = agentSeparator()

    fireEvent.pointerDown(handle, { clientX: 400, button: 0, pointerId: 7 })
    fireEvent.pointerMove(handle, {
      clientX: 400 + (fit.widths.agent - SHELL_DRAG_FLOORS.agent),
      pointerId: 7,
    })
    expect(cssVar(container, '--shell-agent-width')).toBe(`${SHELL_DRAG_FLOORS.agent}px`)
    expect(AGENT_DRAG_FLOOR_IS_BELOW_THRESHOLD()).toBe(true)

    fireEvent.pointerUp(handle, { clientX: 0, pointerId: 7 })
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-agent', 'closed')
    // 折叠回关闭后，Agent 分隔线随面板一起消失；恢复入口仍在。
    expect(screen.queryAllByRole('separator')).toHaveLength(0)
    expect(agentTrigger()).toBeInTheDocument()
    expect(getChromeLayout().agentWidth).toBe(AGENT_DEFAULT_WIDTH)

    fireEvent.click(agentTrigger())
    expect(cssVar(container, '--shell-agent-width')).toBe(`${AGENT_DEFAULT_WIDTH}px`)
  })

  /** 折叠阈值必须大于拖动下限，否则指针永远到不了阈值（P0 回归点）。 */
  function AGENT_DRAG_FLOOR_IS_BELOW_THRESHOLD() {
    return SHELL_DRAG_FLOORS.agent < SHELL_COLLAPSE_THRESHOLDS.agent
  }

  it('closes the panel with End and reopens at the previous px', () => {
    const { container } = renderShell('/overview')
    fireEvent.click(agentTrigger())
    const handle = agentSeparator()
    expect(handle.getAttribute('aria-description')).toMatch(/End/)

    drag(handle, 800, 740)
    const widened = getChromeLayout().agentWidth
    expect(widened).toBeGreaterThan(AGENT_DEFAULT_WIDTH)

    fireEvent.keyDown(agentSeparator(), { key: 'End' })
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-agent', 'closed')
    expect(getChromeLayout().agentWidth).toBe(widened)

    fireEvent.click(agentTrigger())
    expect(cssVar(container, '--shell-agent-width')).toBe(`${widened}px`)
  })
})

describe('Shell layout preferences persist separately from content state', () => {
  it('keeps collapsed and agent preferences across a remount (refresh) and module switch', () => {
    const first = renderShell('/notes')
    fireEvent.click(screen.getByRole('button', { name: '收起侧栏' }))
    fireEvent.click(agentTrigger())
    first.unmount()

    const second = renderShell('/goals')
    expect(second.container.querySelector('.app-shell')).toHaveAttribute('data-agent', 'open')
    expect(second.container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'collapsed')
    expect(cssVar(second.container, '--shell-sidebar-width')).toBe(`${SHELL_MIN_WIDTHS.sidebar}px`)
    expect(screen.getByRole('complementary', { name: 'Agent' })).toBeInTheDocument()
    expect(storedLayout()).toMatchObject({ agentOpen: true, sidebarCollapsed: true })
  })

  it('migrates a v1 ratio storage record into px and renders agent width on first mount', async () => {
    // v1 存档（这一段之前）是比例，不是 px：直接渲染比例会把 1440 宽下的 0.5 当成 50px。
    // 模块级偏好有缓存，所以这里重载模块来模拟「刷新后第一次读取 localStorage」。
    localStorage.setItem(
      CHROME_LAYOUT_STORAGE_KEY,
      JSON.stringify({ sidebarRatio: 0.2, agentRatio: 0.5, agentOpen: true, sidebarCollapsed: false }),
    )
    vi.resetModules()
    const [{ AppShell: FreshShell }, freshPrefs] = await Promise.all([
      import('@/components/layout/AppShell'),
      import('@/lib/chrome/layout-preferences'),
    ])

    const { container } = render(
      <MemoryRouter initialEntries={['/overview']}>
        <Routes>
          <Route element={<FreshShell />}>
            <Route path="*" element={<h1>页面正文</h1>} />
          </Route>
        </Routes>
      </MemoryRouter>,
    )

    const migrated = fitFor(
      { sidebar: SIDEBAR_DEFAULT_WIDTH, agent: 0.5 * (1440 - 14 - 0.2 * 1440) },
      { sidebarCollapsed: false, agentOpen: true },
    )
    expect(cssVar(container, '--shell-sidebar-width')).toBe(`${SIDEBAR_DEFAULT_WIDTH}px`)
    expect(cssVar(container, '--shell-agent-width')).toBe(`${migrated.widths.agent}px`)
    // 内存里的偏好已经是 px；首次挂载不写回存储（只有用户改动才落盘）。
    expect(freshPrefs.getChromeLayout().sidebarWidth).toBe(0.2 * 1440)
    expect(storedLayout().sidebarRatio).toBe(0.2)
    freshPrefs.resetChromeLayout()
  })

  it('does not touch workspace content state when the layout changes', () => {
    renderShell('/learning')
    workspaceStore.openTab({ kind: 'note', id: 'note_keep', revision: 1 })
    const before = workspaceStore.getSnapshot()

    fireEvent.click(screen.getByRole('button', { name: '收起侧栏' }))
    fireEvent.click(agentTrigger())

    const after = workspaceStore.getSnapshot()
    expect(after.revision).toBe(before.revision)
    expect(after.layout).toEqual(before.layout)
    expect(after.focusedPaneId).toBe(before.focusedPaneId)
  })

  it('resets every layout preference (including the storage namespace) without touching content', async () => {
    renderShell('/overview')
    fireEvent.click(agentTrigger())
    expect(localStorage.getItem(CHROME_LAYOUT_STORAGE_KEY)).not.toBeNull()

    await act(async () => { resetChromeLayout() })

    expect(localStorage.getItem(CHROME_LAYOUT_STORAGE_KEY)).toBeNull()
    expect(getChromeLayout()).toEqual({
      sidebarWidth: SIDEBAR_DEFAULT_WIDTH,
      sidebarCollapsed: false,
      agentWidth: AGENT_DEFAULT_WIDTH,
      agentOpen: false,
    })
    expect(agentTrigger()).toBeInTheDocument()
  })
})

describe('Agent entry, focus and draft', () => {
  it('keeps a single restore entry in the content top bar when closed, and moves close to the panel title', () => {
    renderShell('/notes')
    const banner = screen.getByRole('banner')
    const restore = agentTrigger()
    expect(banner).toContainElement(restore)
    expect(document.querySelector('[data-testid="agent-panel-header"] button')).not.toBeInTheDocument()

    fireEvent.click(restore)
    expect(screen.getByRole('complementary', { name: 'Agent' })).toBeInTheDocument()
    const header = screen.getByTestId('agent-panel-header')
    // 标题行是 header 的第一行；上下文微标在它下面单独一行，关闭键仍是标题行最右的控件。
    expect(header.firstElementChild?.lastElementChild).toBe(agentCloseButton())
    // 打开时不再在顶栏留第二个入口，避免两份开关。
    expect(document.querySelector('button[aria-controls="agent-dock"]')).not.toBeInTheDocument()

    fireEvent.click(agentCloseButton())
    expect(screen.getByRole('banner')).toContainElement(agentTrigger())
  })

  it('closes on Escape and returns focus to the restore entry', async () => {
    renderShell('/notes')
    fireEvent.click(agentTrigger())
    const input = await screen.findByRole('textbox')
    input.focus()

    fireEvent.keyDown(input, { key: 'Escape' })

    const restore = agentTrigger()
    expect(restore).toHaveFocus()
    expect(screen.getByRole('complementary', { name: 'Agent', hidden: true })).toHaveClass('hidden')
  })

  it('keeps the draft across close and across a module switch', async () => {
    renderShell('/notes')
    fireEvent.click(agentTrigger())
    const input = await screen.findByRole('textbox')
    fireEvent.change(input, { target: { value: DRAFT } })

    fireEvent.click(agentCloseButton())
    fireEvent.click(agentTrigger())
    expect(await screen.findByRole('textbox')).toHaveValue(DRAFT)
  })

  it('restores the same panel state after a refresh while the draft stays in memory only', () => {
    const first = renderShell('/notes')
    fireEvent.click(agentTrigger())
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

describe('/study agent rail is part of the fitted width', () => {
  it('subtracts the 44px rail from the columns and renders the fitted sidebar width', () => {
    const { container } = renderShell('/study')

    // rail 是 DOM 里真实占宽的一块（不是绝对定位/浮动）：宽度必须来自壳层常量。
    expect(screen.getByTestId('agent-rail')).toHaveStyle(`width: ${SHELL_AGENT_RAIL_WIDTH}px`)

    const withRail = fitFor(DEFAULT_WIDTHS, { sidebarCollapsed: false, agentOpen: false, agentRail: true })
    const withoutRail = fitFor(DEFAULT_WIDTHS, { sidebarCollapsed: false, agentOpen: false })

    expect(withRail.rail).toBe(SHELL_AGENT_RAIL_WIDTH)
    expect(withRail.usable).toBe(SHELL_WIDTH - SHELL_AGENT_RAIL_WIDTH)
    expect(
      withRail.widths.sidebar + withRail.widths.center + withRail.rail + withRail.resizers,
    ).toBeCloseTo(SHELL_WIDTH, 6)
    expect(withRail.widths.center).toBeLessThan(withoutRail.widths.center)
    expect(cssVar(container, '--shell-sidebar-width')).toBe(
      `${Math.round(withRail.widths.sidebar * 100) / 100}px`,
    )
  })

  it('lets the rail go away once the agent panel opens (panel and rail are one block)', () => {
    renderShell('/study')
    fireEvent.click(agentTrigger())

    expect(screen.queryByTestId('agent-rail')).toBeNull()
    const open = fitFor(DEFAULT_WIDTHS, { sidebarCollapsed: false, agentOpen: true, agentRail: true })
    expect(open.rail).toBe(0)
  })
})

describe('window width changes clamp the render, never the stored px preference', () => {
  it('clamps Agent in a narrow window and restores it when it widens again', () => {
    renderShell('/overview')
    fireEvent.click(agentTrigger())
    act(() => {
      setAgentWidth(700)
      setAgentOpen(true)
    })

    const prefs = getChromeLayout()
    expect(prefs.agentWidth).toBe(700)

    act(() => {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1024, writable: true })
      window.dispatchEvent(new Event('resize'))
    })

    const narrow = fitFor(
      { sidebar: SIDEBAR_DEFAULT_WIDTH, agent: getChromeLayout().agentWidth },
      { sidebarCollapsed: false, agentOpen: true },
      1024,
    )
    expect(narrow.clamped.agent).toBe(true)
    expect(narrow.widths.agent).toBeLessThan(700)
    expect(getChromeLayout().agentWidth).toBe(prefs.agentWidth)
    expect(storedLayout().agentWidth).toBe(prefs.agentWidth)

    act(() => {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1920, writable: true })
      window.dispatchEvent(new Event('resize'))
    })
    const wide = fitFor(
      { sidebar: SIDEBAR_DEFAULT_WIDTH, agent: getChromeLayout().agentWidth },
      { sidebarCollapsed: false, agentOpen: true },
      1920,
    )
    expect(wide.clamped.agent).toBe(false)
    expect(wide.widths.agent).toBe(700)
    expect(getChromeLayout().agentWidth).toBe(700)
  })

  it('does not write to storage on a wide window where every px already fits', () => {
    renderShell('/overview')
    expect(storedLayout()).toBeNull()

    act(() => {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: 2000, writable: true })
      window.dispatchEvent(new Event('resize'))
    })

    expect(storedLayout()).toBeNull()
    expect(getChromeLayout()).toEqual(DEFAULT_CHROME_LAYOUT)
  })
})
