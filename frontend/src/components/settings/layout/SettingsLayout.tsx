import { useLayoutEffect, type RefObject } from 'react'
import { Outlet } from 'react-router-dom'

import { SettingsNav } from '@/components/settings/layout/SettingsNav'
import { useActiveSettingsSection } from '@/lib/chrome/use-settings-section'
import { resetScrollTop } from '@/lib/chrome/scroll-reset'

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
 * - 正文限宽 880px（规范要求 800–1000px）并与左侧导航**左对齐**（居中会在宽屏上
 *   把正文推到离导航很远的地方）；窄屏只剩左右 16px 内边距，不横向滚动；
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
        // 中央是唯一吃剩余宽度的一栏；左侧导航是固定 208px（md 以上）。
        style={{ flex: '1 1 0' }}
      >
        <main
          id="main-content"
          ref={mainRef}
          tabIndex={-1}
          className="flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto"
        >
          <div
            className={
              activeSection === 'settings-learning'
                ? 'w-full max-w-[1040px] px-4 pb-10 pt-4 md:px-6 md:pt-6'
                : 'w-full max-w-[880px] px-4 pb-10 pt-4 md:px-6 md:pt-6'
            }
          >
            <Outlet />
          </div>
        </main>
      </div>
    </>
  )
}
