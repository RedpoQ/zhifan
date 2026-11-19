import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it } from 'vitest'

import { WorkspaceArea } from './WorkspaceArea'
import { workspaceStore } from '@/lib/workspace/workspace-store'

/** 工作区空态的 region 名字（无障碍名，唯一所有者是 `WorkspaceArea`）。 */
/** `pageTitleForPath('/learning')` 的标题（IA 文案，唯一来源在 lib/routes）。 */
const WORKSPACE_TITLE = '工作区'
const WORKSPACE_ENTRY = '学习入口'

/**
 * `/learning` 的页面级标题（审查第 2 轮 I2）。
 *
 * V4 之后顶栏不再渲染页面名，而工作区从来没有自己的 `h1`：这个路由既没有顶栏
 * 页面名、也没有页面标题，屏幕阅读器的标题跳转在这里直接落到空。标题现在归
 * `WorkspaceArea`（工作区的页面级挂载点），并且：
 * - 只有一个 `h1`，名字来自 `lib/routes` 的 `ROUTE_TITLES`；
 * - 位置在**空状态卡之前**（先说是哪一页，再给入口）；
 * - 只在 `/learning` 渲染，其他路径的隐藏工作区里不会多出第二个 `h1`。
 */
function renderArea(path = '/learning') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <WorkspaceArea />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  window.localStorage.clear()
  workspaceStore.reset()
})

describe('WorkspaceArea page title', () => {
  it('gives /learning exactly one page-level h1, before the empty state', () => {
    renderArea('/learning')

    const headings = screen.getAllByRole('heading', { level: 1 })
    expect(headings).toHaveLength(1)
    expect(headings[0]).toHaveTextContent(WORKSPACE_TITLE)

    // 先标题、后空状态卡：标题在空状态卡的文档顺序之前。
    const empty = screen.getByRole('region', { name: WORKSPACE_ENTRY })
    expect(
      headings[0]!.compareDocumentPosition(empty) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
  })

  it('keeps the page title inside the workspace only, not on other routes', () => {
    renderArea('/notes')
    expect(screen.queryByRole('heading', { level: 1 })).not.toBeInTheDocument()
    // 空状态与工作区宿主仍然在（隐藏而非卸载），只是没有第二个 h1。
    expect(screen.getByRole('region', { name: WORKSPACE_ENTRY })).toBeInTheDocument()
    expect(screen.getByTestId('workspace-host')).toBeInTheDocument()
  })
})
