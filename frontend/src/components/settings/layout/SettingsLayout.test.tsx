import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { agentSession } from '@/lib/agent/session-store'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'
import { resetShellRouteFamily } from '@/lib/chrome/shell-route'
import { resetRememberedSection } from '@/lib/chrome/nav-selection'
import { SETTINGS_SECTIONS } from '@/lib/routes'
import { workspaceStore } from '@/lib/workspace/workspace-store'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

/**
 * S1 R1 / R4 / R5：设置页是**同一个外壳里的独立布局**。
 *
 * 这里用真实 `AppShell` + 真实路由，断言四件在代码里看不见、但用户能感知的事：
 * 1. 学习侧栏与 Agent 面板**不在 DOM**（不是 CSS 隐藏）；
 * 2. 中央列仍是那一个 `main#main-content`，顶部跳过链接指向它；
 * 3. 分类导航的 5 个入口、深链兜底（`?tab=` 与 `#hash`）与「返回工作台」；
 * 4. 冷启动直达、前进/后退往返都不需要额外状态。
 */

function Path() {
  return <output data-testid="path">{useLocation().pathname + useLocation().search}</output>
}

/** 只给用例用的两个"工作台"页面：一个是普通页，一个是中央工作区。 */
function WorkspaceProbe() {
  const navigate = useNavigate()
  return (
    <div>
      <h1 data-testid="workspace-page">概览</h1>
      <button type="button" onClick={() => navigate('/settings')}>
        去设置
      </button>
    </div>
  )
}

function renderShell(entry: string) {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route element={<AppShell />}>
          <Route index element={<WorkspaceProbe />} />
          <Route path="/learning" element={<h1 data-testid="workspace-page">工作区</h1>} />
          <Route path="/settings" element={<h1 data-testid="settings-page">设置内容</h1>} />
        </Route>
      </Routes>
      <Path />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  localStorage.clear()
  workspaceStore.reset()
  resetChromeLayout()
  resetRememberedSection()
  resetShellRouteFamily()
  agentSession.reset()
})

describe('设置页的独立布局（R1）', () => {
  it('直接访问 /settings 时不渲染学习侧栏、Agent 面板与工作区', () => {
    const { container } = renderShell('/settings')

    // 结构性证明：三个工作台专属节点都不在文档里。
    expect(container.querySelector('aside.shell-sidebar')).toBeNull()
    expect(container.querySelector('#agent-dock')).toBeNull()
    expect(container.querySelector('[data-testid="workspace-shell"]')).toBeNull()
    // 顶栏标签条与 Agent 恢复入口也不在（它们属于工作台头）。
    expect(screen.queryByTestId('shell-topbar')).toBeNull()
    expect(document.querySelector('button[aria-controls="agent-dock"]')).toBeNull()

    // 设置自己的骨架：分类导航 + 内容。
    expect(screen.getByTestId('settings-nav')).toBeInTheDocument()
    expect(screen.getByRole('navigation', { name: '设置分类' })).toBeInTheDocument()
    expect(screen.getByTestId('settings-page')).toBeInTheDocument()

    // 设置页没有 TopNav，但隐藏系统标题栏后仍要有一块拖拽带，并且它的高度
    // 让出窗口控制按钮的位置（浏览器里变量缺省为 0，不占高度）。
    const titlebar = screen.getByTestId('settings-titlebar')
    expect(titlebar.className).toContain('shell-drag')
    expect(titlebar.style.height).toBe('var(--mygo-titlebar-height, 0px)')
  })

  it('保留唯一的 main#main-content：跳过链接的落点与滚动所有者都不变', () => {
    const { container } = renderShell('/settings')

    const mains = container.querySelectorAll('main')
    expect(mains).toHaveLength(1)
    expect(mains[0]).toHaveAttribute('id', 'main-content')
    // 跳过链接仍指向它（无障碍入口没有因为换布局而丢）。
    expect(container.querySelector('a.shell-skip-link')).toHaveAttribute('href', '#main-content')
    // 内容被包在唯一滚动容器里：main 自身 `overflow-y-auto`，正文不再自己开滚动。
    expect(mains[0]!.className).toContain('overflow-y-auto')
  })

  it('五个设置分类统一居中 820px 容器，切换 Tab 不左右跳动', () => {
    renderShell('/settings')
    const main = screen.getByRole('main')
    const column = main.firstElementChild as HTMLElement
    for (const label of ['通用', 'AI 与模型', '数据与备份', '运行与诊断', '关于']) {
      fireEvent.click(screen.getByRole('link', { name: label }))
      expect(column.className).toContain('max-w-[820px]')
      expect(column.className).toContain('mx-auto')
    }
    // 窄屏只剩左右 16px 内边距：不靠固定宽度撑出横向滚动。
    expect(column.className).toContain('px-4')
  })

  it('提供「返回工作台」，目标是本会话最后停留的工作台路径', async () => {
    renderShell('/learning')
    await act(async () => {
      fireEvent.click(document.querySelector('aside.shell-sidebar footer a[href="/settings"]') as HTMLElement)
    })
    expect(screen.getByTestId('path')).toHaveTextContent('/settings')

    const back = screen.getByTestId('settings-back-to-workspace')
    expect(back).toHaveTextContent('返回工作台')
    await act(async () => {
      fireEvent.click(back)
    })
    // 回到用户离开的位置（`/learning`），不是硬编码首页。
    expect(screen.getByTestId('path')).toHaveTextContent('/learning')
    expect(screen.getByTestId('workspace-page')).toHaveTextContent('工作区')
  })
})

describe('分类导航与深链（R4）', () => {
  it('五个分类按 manifest 渲染，内部 id 与 ?tab= 都不变', () => {
    renderShell('/settings')
    const nav = screen.getByRole('navigation', { name: '设置分类' })
    const links = within(nav).getAllByRole('link')

    expect(links.map((link) => link.textContent)).toEqual(
      SETTINGS_SECTIONS.map((section) => section.label),
    )
    expect(links.map((link) => link.getAttribute('href'))).toEqual(
      SETTINGS_SECTIONS.map((section) => `/settings?tab=${section.id}`),
    )
    // 内部 id 是深链契约：五个字符串一个都不能变。
    expect(SETTINGS_SECTIONS.map((section) => section.id)).toEqual([
      'settings-appearance',
      'settings-learning',
      'settings-data',
      'settings-service',
      'settings-about',
    ])
    // 显示名按 D3 改名（只改显示名）。
    expect(SETTINGS_SECTIONS.map((section) => section.label)).toEqual([
      '通用',
      'AI 与模型',
      '数据与备份',
      '运行与诊断',
      '关于',
    ])
  })

  it('?tab= 深链落到对应分类并高亮它', () => {
    renderShell('/settings?tab=settings-learning')
    const nav = screen.getByRole('navigation', { name: '设置分类' })
    const current = nav.querySelectorAll('a[aria-current="page"]')
    expect(current).toHaveLength(1)
    expect(current[0]).toHaveTextContent('AI 与模型')
  })

  it('#hash 旧深链同样落到对应分类（Agent 面板的「去设置」仍可用）', () => {
    window.history.replaceState(null, '', '/settings#settings-learning')
    try {
      renderShell('/settings')
      const nav = screen.getByRole('navigation', { name: '设置分类' })
      const current = nav.querySelectorAll('a[aria-current="page"]')
      expect(current).toHaveLength(1)
      expect(current[0]).toHaveTextContent('AI 与模型')
    } finally {
      window.history.replaceState(null, '', '/settings')
    }
  })

  it('未知 ?tab= 回到「通用」，不猜', () => {
    renderShell('/settings?tab=nope')
    const nav = screen.getByRole('navigation', { name: '设置分类' })
    expect(nav.querySelector('a[aria-current="page"]')).toHaveTextContent('通用')
  })

  it('工作台 ↔ 设置的前进/后退往返不丢外壳状态', async () => {
    const { container } = renderShell('/')
    const shell = container.querySelector('.app-shell')
    expect(screen.getByTestId('workspace-page')).toHaveTextContent('概览')

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '去设置' }))
    })
    expect(screen.getByTestId('path')).toHaveTextContent('/settings')
    // 外壳根节点是同一个：换的是布局，不是页面外壳。
    expect(container.querySelector('.app-shell')).toBe(shell)

    await act(async () => {
      fireEvent.click(screen.getByTestId('settings-back-to-workspace'))
    })
    expect(screen.getByTestId('path')).toHaveTextContent(/^\/$/)
    expect(container.querySelector('.app-shell')).toBe(shell)
    expect(screen.getByTestId('workspace-page')).toHaveTextContent('概览')
  })
})

describe('分类导航的可访问性', () => {
  it('窄屏退化为一条可横滚的分类带（不折行、不截断）', () => {
    renderShell('/settings')
    const nav = screen.getByRole('navigation', { name: '设置分类' })
    // 与顶栏标签条同一机制：容器可横滚、不换行，每项自身不收缩不折行。
    expect(nav.className).toContain('overflow-x-auto')
    expect(nav.className).not.toContain('flex-wrap')
    for (const link of within(nav).getAllByRole('link')) {
      expect(link.className).toContain('shrink-0')
      expect(link.className).toContain('whitespace-nowrap')
      // 键盘焦点可见：不是只靠颜色区分当前项。
      expect(link.className).toContain('focus-visible:outline-2')
    }
  })

  it('分类导航不重复渲染（DOM 里只有一份链接）', () => {
    renderShell('/settings')
    const links = document.querySelectorAll('a[data-settings-section]')
    expect(links).toHaveLength(SETTINGS_SECTIONS.length)
  })

  it('进入设置时把焦点交给主内容，而不是留在已被卸载的控件上', async () => {
    renderShell('/')
    const trigger = screen.getByRole('button', { name: '去设置' })
    trigger.focus()
    await act(async () => {
      fireEvent.click(trigger)
    })
    // 触发按钮已不在文档里；焦点落到新的 main（不是 body，也不是残留节点）。
    expect(screen.getByTestId('path')).toHaveTextContent('/settings')
    expect(screen.getByRole('main')).toHaveFocus()
  })
})
