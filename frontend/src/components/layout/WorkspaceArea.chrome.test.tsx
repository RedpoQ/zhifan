/**
 * 工作区横条精简（方案 A）：页面级大标题与说明行不再**画**出来。
 *
 * 与 `WorkspaceArea.test.tsx` 的关系：那份测试锁的是无障碍事实（`/learning` 有一个
 * 页面级 `h1`，名字来自 `lib/routes`，且在空状态卡之前）。V4 之后顶栏不再写页面名，
 * 这个 `h1` 是唯一的页面名所有者，删掉它屏幕阅读器就没有标题可跳——所以本轮的处置是
 * **视觉删除、语义保留**：`h1` 改成 `sr-only`，不占高度，也不再带 30px 的标题样式；
 * 说明行整句删除（它本来就是装饰）。
 *
 * 这样既满足「工作区里没有大标题那一层」，又不改既有断言。
 */

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it } from 'vitest'

import { WorkspaceArea } from './WorkspaceArea'
import { workspaceStore } from '@/lib/workspace/workspace-store'

/** 工作区空态的 region 名字（无障碍名，唯一所有者是 `WorkspaceArea`）。 */
const WORKSPACE_ENTRY = '学习入口'


const DESCRIPTION = '资料、笔记与复习内容都在这里以标签打开，可以左右分屏。'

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

describe('工作区页面级横条', () => {
  it('不再画页面大标题：h1 只留在无障碍树里，不占高度', () => {
    const { container } = renderArea('/learning')

    const heading = screen.getByRole('heading', { level: 1, name: '工作区' })
    expect(heading).toHaveClass('sr-only')
    // 30px 的可见页面标题样式不再出现在工作区。
    expect(heading.className).not.toMatch(/text-3xl/)
    // 页面标题区（`PageHeader`）整个不再渲染成一层横条。
    expect(container.querySelectorAll('header')).toHaveLength(0)
  })

  it('说明行整句删除', () => {
    renderArea('/learning')
    expect(screen.queryByText(DESCRIPTION)).toBeNull()
  })

  it('空状态与工作区宿主仍在（删的只是标题层）', () => {
    renderArea('/learning')
    expect(screen.getByRole('region', { name: WORKSPACE_ENTRY })).toBeInTheDocument()
    expect(screen.getByTestId('workspace-host')).toBeInTheDocument()
  })
})
