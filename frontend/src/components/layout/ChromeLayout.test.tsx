import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import {
  AGENT_DEFAULT_RATIO,
  CHROME_LAYOUT_STORAGE_KEY,
  DEFAULT_CHROME_LAYOUT,
  RESIZE_STEP,
  SIDEBAR_DEFAULT_RATIO,
  getChromeLayout,
  resetChromeLayout,
  setAgentOpen,
} from '@/lib/chrome/layout-preferences'
import {
  mainRatioBounds,
  pxFromRatio,
  shellHandleGeometries,
  sidebarMaxRatio,
  sidebarMinRatio,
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

/** 测试用的外壳宽度：与 `window.innerWidth` 一致，比例↔像素的换算由它确定。 */
const SHELL_WIDTH = 1440

/**
 * 分隔线的拖动跨度（px）= 它那条比例覆盖的宽度，不是整壳宽度。
 * 左栏在 Agent 关闭时只与中央共享剩余空间，所以跨度是「整壳 - 1 条分隔线」。
 */
const SIDEBAR_EXTENT = shellHandleGeometries(
  SHELL_WIDTH,
  { sidebar: SIDEBAR_DEFAULT_RATIO, main: AGENT_DEFAULT_RATIO },
  { sidebarCollapsed: false, agentOpen: false },
).sidebar.extent

/** 指针移动 dx 像素 = 该栏宽度变化 dx 像素；这里把「想要的宽度」换算成指针位移。 */
function sidebarPointerFor(wantedWidth: number): number {
  const current = pxFromRatio(SIDEBAR_DEFAULT_RATIO, SIDEBAR_EXTENT)
  return wantedWidth - current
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

function separator(name: string) {
  return screen.getByRole('separator', { name })
}

function drag(handle: HTMLElement, fromX: number, toX: number, pointerId = 1) {
  fireEvent.pointerDown(handle, { clientX: fromX, button: 0, pointerId })
  fireEvent.pointerMove(handle, { clientX: toX, pointerId })
  fireEvent.pointerUp(handle, { clientX: toX, pointerId })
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

describe('Sidebar resize handle', () => {
  it('exposes separator semantics with the current ratio and its min/max bounds', () => {
    renderShell('/')
    const handle = separator('调整导航宽度')

    expect(handle).toHaveAttribute('aria-orientation', 'vertical')
    expect(handle).toHaveAttribute('aria-valuenow', String(Math.round(SIDEBAR_DEFAULT_RATIO * 100)))
    expect(handle).toHaveAttribute('aria-valuemin', String(Math.round(sidebarMinRatio(SHELL_WIDTH) * 100)))
    expect(handle).toHaveAttribute('aria-valuemax', String(Math.round(sidebarMaxRatio(SHELL_WIDTH, false) * 100)))
    expect(handle).toHaveAttribute('tabindex', '0')
  })

  it('focuses the separator on pointer down so End works right after a click', () => {
    // Windows 真机验收 §9 偏差 3：`preventDefault()` 挡住了文本选中，同时取消了
    // 浏览器「按下即聚焦」的默认行为，于是鼠标点完分隔线再按 End/方向键毫无反应
    // （键盘用户要 Tab 6 次才到得了它）。修法是保留 preventDefault、显式聚焦自己。
    const { container } = renderShell('/')
    const handle = separator('调整导航宽度')

    fireEvent.pointerDown(handle, { clientX: 0, button: 0, pointerId: 9 })
    expect(document.activeElement).toBe(handle)
    fireEvent.pointerUp(handle, { clientX: 0, pointerId: 9 })

    // 点一下就能直接折叠：与 Tab 到达后按 End 走同一条路径（不是绕开键盘语义）。
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'End' })
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'collapsed')
    expect(separator('调整导航宽度')).toHaveAttribute('aria-valuenow', '0')
  })

  it('changes the ratio while dragging by pointer delta / the span the ratio covers, keeps it after release and persists it', () => {
    const { container } = renderShell('/')
    const handle = separator('调整导航宽度')

    fireEvent.pointerDown(handle, { clientX: 0, button: 0, pointerId: 1 })
    fireEvent.pointerMove(handle, { clientX: 200, pointerId: 1 })
    // 拖动过程中就更新（不是释放后才更新）：比例 = 起点比例 + 位移 ÷ 该比例的跨度。
    expect(getChromeLayout().sidebarRatio).toBeCloseTo(SIDEBAR_DEFAULT_RATIO + 200 / SIDEBAR_EXTENT, 6)
    // 指针走 200px，侧栏实际宽度就跟着长 200px（分隔线不“漂”）。
    expect(pxFromRatio(getChromeLayout().sidebarRatio, SIDEBAR_EXTENT)).toBe(
      pxFromRatio(SIDEBAR_DEFAULT_RATIO, SIDEBAR_EXTENT) + 200,
    )
    expect(handle).toHaveAttribute(
      'aria-valuenow',
      String(Math.round((SIDEBAR_DEFAULT_RATIO + 200 / SIDEBAR_EXTENT) * 100)),
    )

    // 分隔线拖到多少比例，侧栏 leaf 的 flex-grow 就是多少（渲染层的接线还在）。
    expect(container.querySelector('[data-shell-leaf="sidebar"]')).toHaveStyle(
      `flex-grow: ${SIDEBAR_DEFAULT_RATIO + 200 / SIDEBAR_EXTENT}`,
    )

    fireEvent.pointerUp(handle, { clientX: 200, pointerId: 1 })
    const stored = getChromeLayout().sidebarRatio
    expect(stored).toBeCloseTo(SIDEBAR_DEFAULT_RATIO + 200 / SIDEBAR_EXTENT, 6)
    expect(storedLayout().sidebarRatio).toBeCloseTo(stored, 6)
  })

  it('has no 260px-style cap: dragging to 400px and to 45% of the shell both take effect', () => {
    renderShell('/')
    const handle = separator('调整导航宽度')

    // 起点比例 = 默认宽度；把它拖到 400px（旧实现在 260px 就停住了）。
    fireEvent.pointerDown(handle, { clientX: 0, button: 0, pointerId: 2 })
    fireEvent.pointerMove(handle, { clientX: sidebarPointerFor(400), pointerId: 2 })
    expect(pxFromRatio(getChromeLayout().sidebarRatio, SIDEBAR_EXTENT)).toBe(400)
    expect(pxFromRatio(getChromeLayout().sidebarRatio, SIDEBAR_EXTENT)).toBeGreaterThan(260)

    // 继续拖到屏宽 45% 仍然生效（480px 上限已经不存在）。
    fireEvent.pointerMove(handle, { clientX: sidebarPointerFor(Math.round(0.45 * SHELL_WIDTH)), pointerId: 2 })
    expect(pxFromRatio(getChromeLayout().sidebarRatio, SIDEBAR_EXTENT)).toBe(Math.round(0.45 * SHELL_WIDTH))
    expect(pxFromRatio(getChromeLayout().sidebarRatio, SIDEBAR_EXTENT)).toBeGreaterThan(480)

    // 上界来自「给中央留 360px」，不再是一个 px 常量；窗口足够宽时会超过 480。
    fireEvent.pointerMove(handle, { clientX: 5000, pointerId: 2 })
    expect(getChromeLayout().sidebarRatio).toBeCloseTo(sidebarMaxRatio(SHELL_WIDTH, false), 6)
    fireEvent.pointerUp(handle, { clientX: 5000, pointerId: 2 })
  })

  it('collapses to ratio 0 when dragged to the minimum and restores the previous ratio', () => {
    const { container } = renderShell('/')
    const handle = separator('调整导航宽度')

    fireEvent.pointerDown(handle, { clientX: 200, button: 0, pointerId: 4 })
    fireEvent.pointerMove(handle, { clientX: -5000, pointerId: 4 })
    // 拖动中停在最小可读宽度，松手时才折叠：分隔线不会在拖动中途被卸载。
    expect(getChromeLayout().sidebarRatio).toBeCloseTo(sidebarMinRatio(SHELL_WIDTH), 6)
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'expanded')

    fireEvent.pointerUp(handle, { clientX: -5000, pointerId: 4 })
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'collapsed')
    // 折叠 = 比例 0，但节点不销毁：分隔线仍然在，比例为 0。
    expect(separator('调整导航宽度')).toHaveAttribute('aria-valuenow', '0')
    // 用户上次的展开比例没有被折叠动作改写。
    expect(getChromeLayout().sidebarRatio).toBeCloseTo(SIDEBAR_DEFAULT_RATIO, 6)
    expect(storedLayout().sidebarRatio).toBeCloseTo(SIDEBAR_DEFAULT_RATIO, 6)

    // 折叠状态下拖回来：从图标栏宽度起算，立刻展开。
    const collapsedHandle = separator('调整导航宽度')
    const collapsedExtent = shellHandleGeometries(
      SHELL_WIDTH,
      { sidebar: SIDEBAR_DEFAULT_RATIO, main: AGENT_DEFAULT_RATIO },
      { sidebarCollapsed: true, agentOpen: false },
    ).sidebar.extent
    fireEvent.pointerDown(collapsedHandle, { clientX: 0, button: 0, pointerId: 5 })
    fireEvent.pointerMove(collapsedHandle, { clientX: 200, pointerId: 5 })
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'expanded')
    // 起点是渲染出来的图标栏宽度（48px），不是存下的展开比例。
    expect(getChromeLayout().sidebarRatio).toBeCloseTo((48 + 200) / collapsedExtent, 6)
    fireEvent.pointerUp(collapsedHandle, { clientX: 200, pointerId: 5 })
  })

  it('restores the default ratio on double click and on Home, and steps with arrow keys', () => {
    renderShell('/')
    const handle = separator('调整导航宽度')

    fireEvent.keyDown(handle, { key: 'ArrowRight' })
    expect(getChromeLayout().sidebarRatio).toBeCloseTo(SIDEBAR_DEFAULT_RATIO + RESIZE_STEP, 6)
    fireEvent.doubleClick(handle)
    expect(getChromeLayout().sidebarRatio).toBeCloseTo(SIDEBAR_DEFAULT_RATIO, 6)

    fireEvent.keyDown(handle, { key: 'ArrowLeft' })
    expect(getChromeLayout().sidebarRatio).toBeCloseTo(SIDEBAR_DEFAULT_RATIO - RESIZE_STEP, 6)
    fireEvent.keyDown(handle, { key: 'Home' })
    expect(getChromeLayout().sidebarRatio).toBeCloseTo(SIDEBAR_DEFAULT_RATIO, 6)
  })

  it('collapses and expands with End, the same entry point as dragging to the minimum', () => {
    const { container } = renderShell('/')
    // 先把侧栏拖宽，这样“折叠不改写用户比例”有可观察的值。
    drag(separator('调整导航宽度'), 0, 60)
    const widened = getChromeLayout().sidebarRatio
    expect(widened).toBeGreaterThan(SIDEBAR_DEFAULT_RATIO)

    fireEvent.keyDown(separator('调整导航宽度'), { key: 'End' })
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'collapsed')
    // 与「拖到最小松手」同一语义：折叠不改写用户比例，展开回到上次的值。
    expect(getChromeLayout().sidebarRatio).toBeCloseTo(widened, 6)

    fireEvent.keyDown(separator('调整导航宽度'), { key: 'End' })
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'expanded')
    expect(getChromeLayout().sidebarRatio).toBeCloseTo(widened, 6)
    // 展开/折叠的语义写进可访问描述，键盘用户不必猜 End 干什么。
    expect(separator('调整导航宽度').getAttribute('aria-description')).toMatch(/End/)
  })

  it('keeps the 7px hairline visual but widens the pointer target to at least 12px', () => {
    const { container } = renderShell('/')
    const handle = separator('调整导航宽度')
    expect(handle).toHaveClass('w-[7px]')

    const hit = handle.querySelector('[data-testid="pane-resizer-hit"]') as HTMLElement | null
    expect(hit).not.toBeNull()
    expect(Number.parseFloat(hit!.style.width)).toBeGreaterThanOrEqual(POINTER_TARGET_MIN)
    // 视觉宽度不改：命中区靠绝对定位的透明块外扩，不占布局。
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'expanded')
  })

  it('draws the hit layer above the neighbouring pane on both separators', () => {
    // 外壳右侧分隔线的命中块一定会压到 `AgentDock` 盒子里 2.5px，而面板是
    // `md:sticky`（定位元素）：同 `z-index: auto` 时按 DOM 顺序绘制，面板会把那
    // 2.5px 盖掉，声明 12px、实际只有 9.5px。所以两条分隔线的命中层都必须显式
    // 带一个正层级；这里断言它真的落到了元素上（jsdom 算不了层叠，只能断言声明）。
    renderShell('/')
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))

    for (const name of ['调整导航宽度', '调整 Agent 宽度']) {
      const handle = separator(name)
      const hit = handle.querySelector('[data-testid="pane-resizer-hit"]') as HTMLElement
      expect(hit, name).not.toBeNull()
      expect(Number(hit.style.zIndex), name).toBe(HIT_TARGET_Z_INDEX)
      expect(Number(hit.style.zIndex), name).toBeGreaterThan(0)
      // aria-description 声明的目标宽度就是实际渲染的宽度，且不小于下限。
      const declared = handle.getAttribute('aria-description') ?? ''
      expect(declared, name).toContain(`指针目标 ${POINTER_TARGET_MIN}px`)
      expect(Number.parseFloat(hit.style.width), name).toBe(POINTER_TARGET_MIN)
    }
  })
})

describe('Agent panel resize handle', () => {
  it('is only present while the panel is open and resizes it with inverted arrow keys', () => {
    renderShell('/')
    expect(screen.queryByRole('separator', { name: '调整 Agent 宽度' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    const handle = separator('调整 Agent 宽度')
    const bounds = mainRatioBounds(SHELL_WIDTH, SIDEBAR_DEFAULT_RATIO, true)
    // 第二层的跨度：整壳减两条分隔线，再减掉侧栏。拿整壳宽度除会分隔线“漂”。
    const agentExtent = shellHandleGeometries(
      SHELL_WIDTH,
      { sidebar: SIDEBAR_DEFAULT_RATIO, main: AGENT_DEFAULT_RATIO },
      { sidebarCollapsed: false, agentOpen: true },
    ).agent.extent
    expect(handle).toHaveAttribute('aria-valuenow', String(Math.round(AGENT_DEFAULT_RATIO * 100)))
    expect(handle).toHaveAttribute('aria-valuemin', String(Math.round(bounds.min * 100)))
    expect(handle).toHaveAttribute('aria-valuemax', String(Math.round(bounds.max * 100)))

    // 右侧面板：指针向左 = Agent 变宽 = 中央比例变小（比例始终是左侧份额）。
    fireEvent.pointerDown(handle, { clientX: 800, button: 0, pointerId: 3 })
    fireEvent.pointerMove(handle, { clientX: 740, pointerId: 3 })
    expect(getChromeLayout().agentRatio).toBeCloseTo(AGENT_DEFAULT_RATIO - 60 / agentExtent, 6)
    // 中央 leaf 的 flex-grow 就是这条比例，Agent 拿到剩下的份额。
    expect(document.querySelector('[data-shell-leaf="agent"]')).toHaveStyle(
      `flex-grow: ${(1 - (AGENT_DEFAULT_RATIO - 60 / agentExtent)) * (1 - SIDEBAR_DEFAULT_RATIO)}`,
    )
    fireEvent.pointerUp(handle, { clientX: 740, pointerId: 3 })

    // 方向键方向翻过来：ArrowLeft 让 Agent 更宽。
    fireEvent.keyDown(separator('调整 Agent 宽度'), { key: 'ArrowLeft' })
    expect(getChromeLayout().agentRatio).toBeCloseTo(AGENT_DEFAULT_RATIO - 60 / agentExtent - RESIZE_STEP, 6)
    fireEvent.doubleClick(separator('调整 Agent 宽度'))
    expect(getChromeLayout().agentRatio).toBeCloseTo(AGENT_DEFAULT_RATIO, 6)
  })

  it('has no 480px cap: the panel can be widened to 45% of the shell', () => {
    renderShell('/')
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    const handle = separator('调整 Agent 宽度')
    const agentExtent = shellHandleGeometries(
      SHELL_WIDTH,
      { sidebar: SIDEBAR_DEFAULT_RATIO, main: AGENT_DEFAULT_RATIO },
      { sidebarCollapsed: false, agentOpen: true },
    ).agent.extent
    // 指针向左 = Agent 变宽：位移 = 当前 Agent 宽度 - 想要宽度。
    const currentAgent = pxFromRatio(1 - AGENT_DEFAULT_RATIO, agentExtent)
    const wantedAgent = Math.round(0.45 * SHELL_WIDTH)

    fireEvent.pointerDown(handle, { clientX: 800, button: 0, pointerId: 6 })
    fireEvent.pointerMove(handle, { clientX: 800 + (currentAgent - wantedAgent), pointerId: 6 })
    expect(pxFromRatio(1 - getChromeLayout().agentRatio, agentExtent)).toBe(wantedAgent)
    expect(pxFromRatio(1 - getChromeLayout().agentRatio, agentExtent)).toBeGreaterThan(480)
    fireEvent.pointerUp(handle, { clientX: 0, pointerId: 6 })
  })

  it('collapses the panel when dragged to the minimum agent width and reopens at the previous ratio', () => {
    const { container } = renderShell('/')
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    const bounds = mainRatioBounds(SHELL_WIDTH, SIDEBAR_DEFAULT_RATIO, true)

    const handle = separator('调整 Agent 宽度')
    fireEvent.pointerDown(handle, { clientX: 400, button: 0, pointerId: 7 })
    fireEvent.pointerMove(handle, { clientX: 5000, pointerId: 7 })
    expect(getChromeLayout().agentRatio).toBeCloseTo(bounds.max, 6)
    fireEvent.pointerUp(handle, { clientX: 5000, pointerId: 7 })

    expect(container.querySelector('.app-shell')).toHaveAttribute('data-agent', 'closed')
    expect(screen.queryByRole('separator', { name: '调整 Agent 宽度' })).not.toBeInTheDocument()
    // 折叠不改写用户比例：重开回到上次的比例。
    expect(getChromeLayout().agentRatio).toBeCloseTo(AGENT_DEFAULT_RATIO, 6)

    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    expect(separator('调整 Agent 宽度')).toHaveAttribute('aria-valuenow', String(Math.round(AGENT_DEFAULT_RATIO * 100)))
  })

  it('closes the panel with End and reopens at the previous ratio', () => {
    const { container } = renderShell('/')
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    const handle = separator('调整 Agent 宽度')
    expect(handle.getAttribute('aria-description')).toMatch(/End/)

    drag(handle, 800, 740)
    const widened = getChromeLayout().agentRatio
    expect(widened).toBeLessThan(AGENT_DEFAULT_RATIO)

    fireEvent.keyDown(separator('调整 Agent 宽度'), { key: 'End' })
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-agent', 'closed')
    expect(getChromeLayout().agentRatio).toBeCloseTo(widened, 6)

    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    expect(separator('调整 Agent 宽度')).toHaveAttribute('aria-valuenow', String(Math.round(widened * 100)))
  })
})

describe('Shell layout preferences persist separately from content state', () => {
  it('keeps ratio and open/collapsed preferences across a remount (refresh) and module switch', () => {
    const first = renderShell('/notes')
    drag(separator('调整导航宽度'), 0, 60)
    const expected = SIDEBAR_DEFAULT_RATIO + 60 / SIDEBAR_EXTENT
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    first.unmount()

    const second = renderShell('/goals')
    // 切模块/刷新后是同一个面板、同一份比例，而不是“目标里收起、笔记里又是一份”。
    expect(second.container.querySelector('.app-shell')).toHaveAttribute('data-agent', 'open')
    expect(second.container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'expanded')
    expect(separator('调整导航宽度')).toHaveAttribute('aria-valuenow', String(Math.round(expected * 100)))
    expect(screen.getByRole('complementary', { name: 'Agent' })).toBeInTheDocument()
    expect(storedLayout()).toMatchObject({ agentOpen: true })
    expect(storedLayout().sidebarRatio).toBeCloseTo(expected, 6)
  })

  it('does not touch workspace content state when the layout changes', () => {
    renderShell('/learning')
    workspaceStore.openTab({ kind: 'note', id: 'note_keep', revision: 1 })
    const before = workspaceStore.getSnapshot()

    drag(separator('调整导航宽度'), 0, 120)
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
      sidebarRatio: SIDEBAR_DEFAULT_RATIO,
      sidebarCollapsed: false,
      agentRatio: AGENT_DEFAULT_RATIO,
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

describe('window width changes re-clamp stored ratios', () => {
  it('writes back only when the narrower window would squeeze a column below its floor', () => {
    renderShell('/')
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    expect(getChromeLayout().agentRatio).toBeCloseTo(AGENT_DEFAULT_RATIO, 6)

    act(() => {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1024, writable: true })
      window.dispatchEvent(new Event('resize'))
    })

    // 默认 25% 的 Agent 在 1024 宽下只有约 222px（< 240）：夹到下限并写回。
    const bounds = mainRatioBounds(1024, SIDEBAR_DEFAULT_RATIO, true)
    expect(getChromeLayout().agentRatio).toBeCloseTo(bounds.max, 6)
    expect(storedLayout().agentRatio).toBeCloseTo(bounds.max, 6)
    // 侧栏在 1024 下仍然合法，不需要被改写。
    expect(getChromeLayout().sidebarRatio).toBeCloseTo(SIDEBAR_DEFAULT_RATIO, 6)
  })

  it('does not write to storage on a wide window where every ratio already fits', () => {
    renderShell('/')
    expect(storedLayout()).toBeNull()

    act(() => {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: 2000, writable: true })
      window.dispatchEvent(new Event('resize'))
    })

    // 没有越界就没有写回：不是「每次渲染都写 localStorage」。
    expect(storedLayout()).toBeNull()
    expect(getChromeLayout()).toEqual(DEFAULT_CHROME_LAYOUT)
  })
})
