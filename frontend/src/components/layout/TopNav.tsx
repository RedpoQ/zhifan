import { forwardRef, type ReactNode } from 'react'
import { useLocation } from 'react-router-dom'

import { MobileNavigation } from '@/components/layout/MobileNavigation'
import { hidesTopNav } from '@/lib/routes'

interface TopNavProps {
  onNavigationClose?: (restoreFocus: () => void) => void
  /** 顶栏右端的壳层动作（Agent 恢复入口）。中央内容自己的操作留在内容里。 */
  actions?: ReactNode
  /**
   * 中央内容槽：当前是工作区的内容标签条（单分区时由 `AppShell` 传入）。
   * 没有它时中间仍然是纯伸缩空间——顶栏不自己决定画什么。
   */
  tabs?: ReactNode
  /** 半屏（760px–1000px）收紧间距，为中央标签条留足宽度。 */
  compact?: boolean
}

/**
 * 内容顶栏：**一层**，紧凑档高度（36px 级）。
 *
 * 这里**不再渲染页面名**（`.logs/AUDIT_UX_20261112.md` V4）：页标题的唯一所有者是
 * `PageHeader` 的 h1（30px）。之前顶栏再写一遍 `pageTitleForPath` 的结果
 * （`text-sm`），`/goals` 是「目标」+「目标与计划」近义重复、旧复习页与内容标题同屏重复；
 * 同一件事写两遍不增加信息，只多一行小字。中间只留伸缩空间，让动作停在右端。
 *
 * 版本号、预览/验收工具、常驻说明条也都不在这里：版本号在侧栏底部低频区
 * （`Sidebar` 的 footer），开发工具不进产品界面。高度（`md:h-9`）与左右窗格顶部
 * 对齐（`AgentDock` 标题行同为 36px），本批只去掉中间那行文字，不改高度与元素。
 *
 * 不靠 `sticky` 固定（`.logs/AUDIT_UX_20261112.md` F4）：中央列是唯一的滚动所有者，
 * 顶栏是它上方的 `shrink-0` 兄弟节点，本来就不会被滚走。之前那个 `sticky` 是为了
 * 抵消文档滚动，文档不再滚动后它是多余的第二套“固定”逻辑（叠 `z-index` 去抢层叠）。
 */
export const TopNav = forwardRef<HTMLDivElement, TopNavProps>(function TopNav(
  { onNavigationClose, actions, tabs, compact = false },
  slotRef,
) {
  const location = useLocation()
  if (hidesTopNav(location.pathname)) return null

  return (
    <header
      data-testid="shell-topbar"
      data-compact={compact ? 'true' : undefined}
      data-tauri-drag-region
      className={
        compact
          ? 'flex min-h-11 shrink-0 items-center gap-1 border-b border-[var(--border-soft)] bg-[var(--app-bg)]/85 px-2 backdrop-blur-sm md:h-9 md:min-h-9 md:px-3'
          : 'flex min-h-11 shrink-0 items-center gap-2 border-b border-[var(--border-soft)] bg-[var(--app-bg)]/85 px-3 backdrop-blur-sm md:h-9 md:min-h-9 md:px-4'
      }
    >
      <MobileNavigation onNavigationClose={onNavigationClose} />
      {/*
        中央只有两层可能：内容标签条（有），或纯伸缩空间 / 路由页面 portal（没有）。
        两者都不写冗余页名，顶栏也不抢第二行高度。
      */}
      <div
        ref={tabs ? undefined : slotRef}
        data-tauri-drag-region={tabs ? undefined : true}
        className={tabs ? 'flex min-w-0 flex-1 items-center' : 'flex min-w-0 flex-1 items-center'}
        data-testid={tabs ? 'shell-topbar-tabs' : 'shell-topbar-slot'}
      >
        {tabs ?? null}
      </div>
      {actions ? (
        <div className={compact ? 'flex shrink-0 items-center gap-1' : 'flex shrink-0 items-center gap-2'}>
          {actions}
        </div>
      ) : null}
    </header>
  )
})
