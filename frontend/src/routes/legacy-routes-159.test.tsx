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
import { getWeaknessDetail } from '@/lib/api'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'
import { resetRememberedSection } from '@/lib/chrome/nav-selection'
import { PRIMARY_NAV, WORKSPACE_PATH, isNavItemActive, pageTitleForPath } from '@/lib/routes'
import { workspaceStore } from '@/lib/workspace/workspace-store'
import { DueReviewPage } from '@/pages/DueReviewPage'
import { ReadingMapAliasPage } from '@/pages/ReadingMapAliasPage'
import { ReadingPage } from '@/pages/ReadingPage'
import { SectionReadingPage } from '@/pages/SectionReadingPage'
import { createAppRoutes } from '@/routes/index'
import {
  AnalysisPage,
  LazyRoute,
  LearningHistoryPage,
  RecallPage,
  StudyWorkbenchPage,
  WeaknessDetailPage,
  WeaknessPage,
} from '@/routes/lazy-pages'

vi.mock('@/lib/version', () => ({
  APP_VERSION: 'v-test',
  APP_CHANNEL: 'alpha',
  APP_DISPLAY_VERSION: 'v-test',
}))
vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    uploadDocument: vi.fn(),
    getDocumentById: vi.fn(),
    generateLearningUnits: vi.fn(),
    // 弱点详情页在挂载时读这两条；处置表要求「真渲染」能落到它自己的页面上。
    getWeaknessDetail: vi.fn(),
    getReviewTasks: vi.fn().mockResolvedValue({ tasks: [] }),
  }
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

/**
 * 该路径实际挂载的页面组件。
 *
 * 懒加载路由的形状是 `<LazyRoute>{page}</LazyRoute>`，页面在 children 里；直接读
 * `element.type` 会让所有懒加载页都长得像 `LazyRoute`，所以这里拆一层。重定向路径
 * 返回 `Navigate`，只声明路径的 `/learning` 返回 `null`。
 */
function pageOf(path: string) {
  const element = leafRoute(path).element
  if (!isValidElement(element)) return null
  const route = element as ReactElement<{ children?: unknown }>
  if (route.type === LazyRoute && isValidElement(route.props.children)) {
    return (route.props.children as ReactElement).type
  }
  return route.type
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

describe('Issue #159 处置表：重定向路径的真正的目标', () => {
  it.each([
    ['/read', '/analysis'],
    ['/reading', '/analysis'],
    ['/history', '/upload'],
  ])('%s → %s：Navigate replace 指向目标页', (path, target) => {
    // 只断言「不落兜底」不够：把这两行改回渲染页面也会全绿。
    expect(leafRoute(path).path).not.toBe('*')
    const element = elementOf(path)
    expect(element?.type, `${path} 应当在路由层重定向`).toBe(Navigate)
    expect(element?.props.to).toBe(target)
    expect(element?.props.replace, '重定向必须是替换，返回键不该回到旧路径').toBe(true)
  })
})

describe('Issue #159 处置表：保留的旧路径挂在自己的页面上', () => {
  // 行序与 `docs/DECISIONS.md` 2026-12-04 旧路由处置表一致；用 `%s`（不是 `$var`）
  // 是为了让用例名与表里的「覆盖测试」逐字一致：`$var` 会给字符串加引号。
  it.each([
    ['/review/due/card-1', '到期复习页', DueReviewPage],
    ['/analysis', '学习地图', AnalysisPage],
    ['/analysis/doc-1', '学习地图', AnalysisPage],
    ['/read/doc-1', '资料正文阅读页', SectionReadingPage],
    ['/read/doc-1/unit-1', '学习单元阅读页', ReadingPage],
    ['/reading/doc-1', '学习地图别名页', ReadingMapAliasPage],
    ['/reading/doc-1/unit-1', '学习单元阅读页', ReadingPage],
    ['/recall/doc-1/unit-1', '主动回忆页', RecallPage],
    ['/history/doc-1', '资料学习历史页', LearningHistoryPage],
    ['/history/doc-1/attempt-1', '资料学习历史页', LearningHistoryPage],
    ['/study', '学习工作台', StudyWorkbenchPage],
    ['/study/doc-1', '学习工作台', StudyWorkbenchPage],
    ['/weakness', '弱点页', WeaknessPage],
    ['/weakness/document/doc-1', '弱点页', WeaknessPage],
    ['/weakness/detail/weakness-1', '弱点详情页', WeaknessDetailPage],
  ])('%s 保留并渲染%s，不是重定向也不是兜底', (path, name, page) => {
    expect(leafRoute(path).path).not.toBe('*')
    expect(pageOf(path), `${path} 应当渲染${name}`).toBe(page)
  })

  it('未知路径 * → /：兜底仍重定向到今日学习台', () => {
    expect(leafRoute('/no-such-page').path).toBe('*')
    const element = elementOf('/no-such-page')
    expect(element?.type).toBe(Navigate)
    expect(element?.props.to).toBe('/')
    expect(element?.props.replace).toBe(true)
  })
})

describe('Issue #159 处置表：真渲染后的落点', () => {
  function renderAt(path: string) {
    const router = createMemoryRouter(createAppRoutes(), { initialEntries: [path] })
    render(<RouterProvider router={router} />)
    return router
  }

  it('/read 真渲染落到学习地图 /analysis，并显示它的空态', async () => {
    // 这一条单独不具区分力：`SectionReadingPage` 自己在缺 documentId 时也渲染
    // `<Navigate to='/analysis'>`。区分「路由层重定向」与「页面自己回跳」的是
    // 上面的路由表断言（把这一行改成渲染页面时它变红），这里只锁住用户看到的结果。
    const router = renderAt('/read')

    await waitFor(() => expect(router.state.location.pathname).toBe('/analysis'))
    expect(router.state.historyAction).toBe('REPLACE')
    expect(await screen.findByText('尚未选择学习资料')).toBeInTheDocument()
  })

  it('/history 真渲染落到资料库 /upload，并显示「资料库」标题', async () => {
    const router = renderAt('/history')

    await waitFor(() => expect(router.state.location.pathname).toBe('/upload'))
    expect(router.state.historyAction).toBe('REPLACE')
    expect(await screen.findByRole('heading', { name: '资料库' })).toBeInTheDocument()
  })

  it('/study 真渲染停在原路径，显示学习工作台的「缺少资料上下文」', async () => {
    const router = renderAt('/study')

    expect(router.state.location.pathname).toBe('/study')
    expect(await screen.findByText('缺少资料上下文')).toBeInTheDocument()
  })

  it('/weakness 真渲染停在原路径，显示弱点页的「尚未选择学习资料」', async () => {
    const router = renderAt('/weakness')

    expect(router.state.location.pathname).toBe('/weakness')
    expect(await screen.findByRole('heading', { name: '尚未选择学习资料' })).toBeInTheDocument()
  })

  it('/weakness/detail/:id 真渲染停在原路径，渲染弱点详情页', async () => {
    vi.mocked(getWeaknessDetail).mockResolvedValue({
      id: 'weakness-1',
      documentId: 'doc-1',
      learningUnitId: 'unit-1',
      questionId: 'question-1',
      attemptId: 'attempt-1',
      concept: '未掌握概念',
      missingPoint: '遗漏点',
      errorReason: '错误原因',
      sourceRefs: [],
      reviewStatus: 'pending',
    })
    const router = renderAt('/weakness/detail/weakness-1')

    expect(await screen.findByRole('heading', { name: '未掌握概念' })).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/weakness/detail/weakness-1')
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
    fireEvent.click(within(dialog).getByRole('option', { name: /^工作区/ }))
    expect(screen.getByTestId('current-path')).toHaveTextContent('/learning')
  })
})
