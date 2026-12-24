import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { DesktopWorkspaceFrame } from './DesktopWorkspaceFrame'

// 版本号在测试环境里没有 Vite `define` 注入，按仓库既有做法固定住。
vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

/**
 * 就绪前的工作区框架：窗口打开后用户看到的是**已经打开的外壳**，不是整屏启动画布。
 *
 * 三条不能松的边界：
 * 1. 框架本身不含任何依赖后端的数据区块（学习列表、导入弹窗）；
 * 2. 依赖后端的写入口在这里是**不可用**的，并且有可见原因，不是点了没反应；
 * 3. 数据区是加载态，任何「还没有…」空态文案都不能出现——未读取不等于空。
 */

function renderFrame() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <DesktopWorkspaceFrame>
        <div data-testid="frame-content">正在准备本地学习空间…</div>
      </DesktopWorkspaceFrame>
    </MemoryRouter>,
  )
}

afterEach(() => {
  document.body.innerHTML = ''
})

describe('DesktopWorkspaceFrame', () => {
  it('renders the persist navigation, the top bar and the content frame', () => {
    renderFrame()

    expect(screen.getByTestId('desktop-workspace-frame')).toBeInTheDocument()
    const topbar = screen.getByTestId('workspace-frame-topbar')
    expect(topbar).toBeInTheDocument()
    expect(topbar.className).toContain('shell-drag')
    expect(topbar.className).toContain('shell-titlebar')
    expect(topbar.className).toContain('shell-titlebar-inset')
    expect(topbar.hasAttribute('data-tauri-drag-region')).toBe(false)
    // 侧栏头部同样是窗口拖拽区（品牌行，不是导航项）。
    const sidebarHeader = document.querySelector('[data-shell-leaf="sidebar"] > div')
    expect(sidebarHeader?.className).toContain('shell-drag')
    expect(sidebarHeader?.hasAttribute('data-tauri-drag-region')).toBe(false)
    expect(screen.getByTestId('frame-content')).toBeInTheDocument()

    // 导航项来自路由形状的所有者（lib/routes），不是这里另写一份。
    expect(screen.getByRole('link', { name: '今天' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '练习' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '资料' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '笔记' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '设置' })).toBeInTheDocument()
  })

  it('does not mount the data-dependent learning list while the backend is not ready', () => {
    renderFrame()

    // 学习列表（含文档大纲与线程）是唯一在后端未就绪时会「读成空」的区块。
    expect(screen.queryByLabelText('我的学习')).not.toBeInTheDocument()
    expect(screen.queryByText(/还没有任何学习内容/)).not.toBeInTheDocument()
    expect(screen.queryByText(/还没有资料/)).not.toBeInTheDocument()
    expect(screen.queryByText(/还没有笔记/)).not.toBeInTheDocument()
  })

  it('keeps backend-dependent write entries unavailable with a visible reason', () => {
    renderFrame()

    // 框架里没有可点击的按钮：后端未就绪时不该有「点了没反应」的入口。
    expect(screen.queryAllByRole('button')).toHaveLength(0)

    expect(screen.queryByTestId('sidebar-import-trigger')).not.toBeInTheDocument()
    expect(screen.getByTestId('sidebar-pending-hint')).toHaveTextContent(
      '本地服务启动中，导入与新建暂不可用。',
    )
  })
})
