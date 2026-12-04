import { isValidElement, type ReactElement } from 'react'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import {
  createMemoryRouter,
  matchRoutes,
  MemoryRouter,
  Navigate,
  Route,
  RouterProvider,
  Routes,
  useLocation,
} from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'
import { resetRememberedSection } from '@/lib/chrome/nav-selection'
import { PRIMARY_NAV, WORKSPACE_PATH, isNavItemActive, pageTitleForPath } from '@/lib/routes'
import { workspaceStore } from '@/lib/workspace/workspace-store'
import { createAppRoutes } from '@/routes/index'

vi.mock('@/lib/version', () => ({
  APP_VERSION: 'v-test',
  APP_CHANNEL: 'alpha',
  APP_DISPLAY_VERSION: 'v-test',
}))
vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return { ...actual, uploadDocument: vi.fn(), getDocumentById: vi.fn(), generateLearningUnits: vi.fn() }
})
vi.mock('@/lib/clients/review', () => ({
  listReviewSessions: vi.fn().mockResolvedValue({ sessions: [], truncated: false }),
  // 首页也读手动排期投影（#119）：模块 mock 必须覆盖页面用到的出口。
  listTodayChecks: vi.fn().mockResolvedValue([]),
}))
vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return { ...actual, listStudyThreads: vi.fn().mockResolvedValue({ threads: [] }) }
})

beforeEach(() => {
  localStorage.clear()
  resetChromeLayout()
  resetRememberedSection()
  workspaceStore.reset()
})

/** 路由表里最终命中的那条记录（`*` 表示落到了兜底路由）。 */
function leafRoute(path: string) {
  const matches = matchRoutes(createAppRoutes(), path)
  expect(matches, `${path} 应当匹配到路由`).not.toBeNull()
  return matches!.at(-1)!.route
}

function elementOf(path: string) {
  const element = leafRoute(path).element
  return isValidElement(element) ? (element as ReactElement<{ to?: string; replace?: boolean }>) : null
}

describe('Issue #159 路由层重定向：/overview、/review → /', () => {
  it.each(['/overview', '/review', '/recall'])(
    '%s 用路由表里的 Navigate replace 实现，不靠组件内 useEffect',
    (path) => {
      const element = elementOf(path)
      expect(element?.type).toBe(Navigate)
      expect(element?.props.to).toBe('/')
      // 重定向必须是替换而不是新增历史：返回键不该回到旧路径。
      expect(element?.props.replace).toBe(true)
    },
  )

  it.each(['/overview', '/review'])('%s 真的落到首页并渲染今日学习台', async (path) => {
    const router = createMemoryRouter(createAppRoutes(), { initialEntries: [path] })
    render(<RouterProvider router={router} />)

    await waitFor(() => expect(router.state.location.pathname).toBe('/'))
    expect(router.state.historyAction).toBe('REPLACE')
    expect(await screen.findByRole('heading', { name: '今日学习台' })).toBeInTheDocument()
  })

  it('旧路径不再有自己的标题，避免继续显示旧导航口径的名字', () => {
    expect(pageTitleForPath('/overview')).toBe('知返')
    expect(pageTitleForPath('/review')).toBe('知返')
    // 保留的路径仍有正确标题。
    expect(pageTitleForPath('/analysis/doc-1')).toBe('学习地图')
    expect(pageTitleForPath('/goals/goal-1')).toBe('目标')
  })
})

describe('Issue #159 下线 /learning 的空壳页', () => {
  it('路由只声明工作区路径，不再渲染页面元素（工作区由应用壳常驻挂载）', () => {
    expect(WORKSPACE_PATH).toBe('/learning')
    const route = leafRoute('/learning')
    expect(route.path).toBe('learning')
    expect(route.element ?? null).toBeNull()
  })

  it('访问 /learning 仍显示中央工作区（它不属于被重定向的旧页面）', () => {
    const router = createMemoryRouter(createAppRoutes(), { initialEntries: ['/learning'] })
    render(<RouterProvider router={router} />)

    expect(router.state.location.pathname).toBe('/learning')
    expect(screen.getByTestId('workspace-shell')).not.toHaveAttribute('hidden')
  })
})

describe('Issue #159 保留：/analysis 与 /goals', () => {
  it('/analysis 仍是学习地图入口，不是重定向', () => {
    expect(leafRoute('/analysis').path).toBe('analysis')
    expect(leafRoute('/analysis/doc-1').path).toBe('analysis/:documentId')
    expect(elementOf('/analysis/doc-1')?.type).not.toBe(Navigate)
  })

  it('/goals 与 /goals/:goalId 仍是目标页，并在侧栏有入口', () => {
    expect(leafRoute('/goals').path).toBe('goals')
    expect(leafRoute('/goals/goal-1').path).toBe('goals/:goalId')

    const goalsNav = PRIMARY_NAV.find((item) => item.id === 'goals')
    expect(goalsNav).toMatchObject({ label: '目标', to: '/goals' })
    expect(isNavItemActive(goalsNav!, '/goals')).toBe(true)
    expect(isNavItemActive(goalsNav!, '/goals/goal-1')).toBe(true)
  })
})

function PathProbe() {
  return <p data-testid="current-path">{useLocation().pathname}</p>
}

function renderShell(initialPath = '/') {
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

function openPalette() {
  fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
  return screen.getByTestId('command-palette')
}

describe('Issue #159 ⌘K 全局检索与路由处置一致', () => {
  it('侧栏渲染目标入口，且不再有概览/复习入口', () => {
    renderShell('/')
    const nav = document.querySelector('aside.shell-sidebar nav') as HTMLElement
    expect(nav.querySelector('a[href="/goals"]')).not.toBeNull()
    expect(nav.querySelector('a[href="/overview"]')).toBeNull()
    expect(nav.querySelector('a[href="/review"]')).toBeNull()
  })

  it('可跳转结果里没有重定向过的旧路径', () => {
    renderShell('/')
    const dialog = openPalette()
    const titles = within(dialog)
      .getAllByRole('option')
      .map((option) => option.textContent ?? '')

    expect(titles.join(' | ')).not.toContain('旧版概览')
    expect(within(dialog).queryByRole('option', { name: /复习/ })).toBeNull()
  })

  it('保留的路径能从面板直接跳到目标页', () => {
    renderShell('/')
    let dialog = openPalette()
    fireEvent.click(within(dialog).getByRole('option', { name: /^目标/ }))
    expect(screen.getByTestId('current-path')).toHaveTextContent('/goals')

    dialog = openPalette()
    fireEvent.click(within(dialog).getByRole('option', { name: /^学习地图/ }))
    expect(screen.getByTestId('current-path')).toHaveTextContent('/analysis')

    dialog = openPalette()
    fireEvent.click(within(dialog).getByRole('option', { name: /^学习工作区/ }))
    expect(screen.getByTestId('current-path')).toHaveTextContent('/learning')
  })
})
