import { useLayoutEffect, type RefObject } from 'react'
import { Outlet } from 'react-router-dom'

import { SettingsNav } from '@/components/settings/layout/SettingsNav'
import { useActiveSettingsSection } from '@/lib/chrome/use-settings-section'
import { resetScrollTop } from '@/lib/chrome/scroll-reset'
import { cn } from '@/lib/utils'

interface SettingsLayoutProps {
  /** 外壳的中央列引用：`useRouteScrollReset` 在 `AppShell` 里，滚动所有权不变。 */
  mainRef: RefObject<HTMLElement | null>
}

/**
 * 设置页的独立布局：左侧设置分类导航 + 右侧内容区。
 *
 * 边界（S1 R1/R5）：
 * - **不渲染学习侧栏**（`Sidebar`）与**右侧 Agent 面板**（`AgentDock`）——它们是
 *   工作台布局的一部分，不是设置页的一部分；
 * - **也不渲染 `TopNav`**：它唯一的职责是窄屏应用导航抽屉（触发器在
 *   `MobileNavigation` 里），而那个抽屉的内容就是学习侧栏，属于工作台布局。
 *   窄屏下设置页自己的分类带就在顶部，右端是「返回工作台」，所以不会失去出路；
 * - 中央列仍然是外壳的那一个 `main#main-content`（`tabIndex={-1}`，跳过链接的
 *   落点，也是唯一滚动所有者），这里只是换了它的内容和外层排布；
 * - 通用页复用 v8 的居中 700px 画布；工具类分类仍在左对齐的 880px 栏内。
 *   窄屏保留左右 16px 内边距，不让页面横向滚动；
 * - 窄屏方向是"分类带在上、内容在下"：只有设置模式把 `.app-shell` 改成纵向
 *   （`styles/globals.css` 的 `[data-settings="true"]`），工作台永远是横向三栏。
 *
 * 排布是"两个兄弟节点直接进 `.app-shell` 的 flex 行"：`aside` + 中央列，所以不需要
 * 再套一层会吃掉 `h-dvh` 的容器。
 */
export function SettingsLayout({ mainRef }: SettingsLayoutProps) {
  const activeSection = useActiveSettingsSection()

  useLayoutEffect(() => {
    resetScrollTop(mainRef.current)
  }, [activeSection, mainRef])

  return (
    <>
      <SettingsNav activeSection={activeSection} />
      <div
        className="flex min-h-0 min-w-0 flex-col"
        data-shell-leaf="center"
        style={{ flex: '1 1 0' }}
      >
        <main
          id="main-content"
          ref={mainRef}
          tabIndex={-1}
          className="flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto bg-[var(--desk-canvas,var(--app-bg))] [scrollbar-gutter:stable]"
        >
          <div className={cn(
            'w-full px-4 pb-12 pt-6 md:px-8 md:pt-8',
            activeSection === 'settings-appearance' ? 'mx-auto max-w-[764px]' : 'max-w-[880px]',
          )}>
            <Outlet />
          </div>
        </main>
      </div>
    </>
  )
}
