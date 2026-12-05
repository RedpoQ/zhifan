import type { CSSProperties, ReactNode } from 'react'

import { Sidebar } from '@/components/layout/Sidebar'
import { useChromeLayout } from '@/lib/chrome/layout-preferences'

/**
 * 后端就绪前的桌面工作区框架（#428）。
 *
 * 启动门在本地服务起来之前渲染它，让用户看到「知返已经打开」：左侧导航、顶栏、
 * 内容区外框都按正常形态出现，内容区给出加载态。它的边界是刻意的：
 *
 * - **不挂载依赖后端的数据区块**：学习列表（文档大纲 / 学习线程）在这里不渲染。
 *   未读取显示成「还没有任何学习内容…」是本票最容易做错的地方——数据区由启动门
 *   传入的加载态占据，空态文案一个字都不出现。
 * - **不提供会失败的写入口**：依赖后端的写操作（导入 / 新建）在这里不可用，并写明
 *   原因；不是点了没反应，也不是先答应再做。
 * - **只读既有所有者**：导航项来自 `lib/routes`，侧栏宽度/折叠来自
 *   `lib/chrome/layout-preferences`，不在这里另写一份。
 *
 * 顶栏不渲染 `TopNav`：它带 `MobileNavigation` 等需要数据的交互控件，而未就绪时
 * 框架里不应有任何可点却无反应的入口。这里只保留同高、同底色、同拖拽区的空栏，
 * 就绪后由真正的 `AppShell` 接管。
 */
export interface DesktopWorkspaceFrameProps {
  children: ReactNode
}

export function DesktopWorkspaceFrame({ children }: DesktopWorkspaceFrameProps) {
  const layout = useChromeLayout()
  const shellStyle: CSSProperties & Record<'--shell-sidebar-width', string> = {
    '--shell-sidebar-width': `${layout.sidebarWidth}px`,
  }

  return (
    <div
      data-testid="desktop-workspace-frame"
      data-sidebar={layout.sidebarCollapsed ? 'collapsed' : 'expanded'}
      data-shell-split="horizontal"
      className="app-shell flex h-dvh overflow-hidden bg-[var(--app-bg)] text-[var(--on-surface)] antialiased"
      style={shellStyle}
    >
      <Sidebar pending collapsed={layout.sidebarCollapsed} />
      <div
        className="flex min-w-0 flex-col"
        data-shell-leaf="center"
        style={{ flex: '1 1 0' }}
      >
        <div
          data-testid="workspace-frame-topbar"
          data-tauri-drag-region
          className="flex min-h-11 shrink-0 items-center gap-2 border-b border-[var(--border-soft)] bg-[var(--app-bg)]/85 px-3 backdrop-blur-sm md:h-9 md:min-h-9 md:px-4"
        >
          <div data-tauri-drag-region className="flex min-w-0 flex-1 items-center" />
        </div>
        <main
          id="main-content"
          tabIndex={-1}
          aria-busy="true"
          className="flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto"
        >
          {children}
        </main>
      </div>
    </div>
  )
}
