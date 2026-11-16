import type { ReactNode } from 'react'
import { useLocation } from 'react-router-dom'

import { MobileNavigation } from '@/components/layout/MobileNavigation'
import { hidesTopNav } from '@/lib/routes'

interface TopNavProps {
  onNavigationClose?: (restoreFocus: () => void) => void
  /** 顶栏右端的壳层动作（Agent 恢复入口）。中央内容自己的操作留在内容里。 */
  actions?: ReactNode
}

/**
 * 内容顶栏：**一层**，紧凑档高度（36px 级）。
 *
 * 这里**不再渲染页面名**（`.logs/AUDIT_UX_20261112.md` V4）：页标题的唯一所有者是
 * `PageHeader` 的 h1（30px）。之前顶栏再写一遍 `pageTitleForPath` 的结果
 * （`text-sm`），`/review` 是同屏字面重复、`/goals` 是「目标」+「目标与计划」近义重复；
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
export function TopNav({ onNavigationClose, actions }: TopNavProps) {
  const location = useLocation()
  if (hidesTopNav(location.pathname)) return null

  return (
    <header
      data-testid="shell-topbar"
      className="flex min-h-11 shrink-0 items-center gap-2 border-b border-[var(--border)] bg-[var(--panel-bg)] px-2 md:h-9 md:min-h-9 md:px-4"
    >
      <MobileNavigation onNavigationClose={onNavigationClose} />
      {/* 只有伸缩空间，没有页面名：标题在内容里的 PageHeader。 */}
      <div className="min-w-0 flex-1" />
      {actions ? <div className="flex shrink-0 items-center gap-1">{actions}</div> : null}
    </header>
  )
}
