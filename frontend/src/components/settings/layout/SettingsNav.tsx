import {
  Activity,
  ArrowLeft,
  Database,
  Info,
  SlidersHorizontal,
  Sparkles,
  type LucideIcon,
} from 'lucide-react'
import { Link } from 'react-router-dom'

import { lastWorkspaceLocation } from '@/lib/chrome/shell-route'
import { SETTINGS_SECTIONS, settingsSectionHref, type SettingsSectionId } from '@/lib/routes'
import { cn } from '@/lib/utils'

const SECTION_ICONS: Record<SettingsSectionId, LucideIcon> = {
  'settings-appearance': SlidersHorizontal,
  'settings-learning': Sparkles,
  'settings-data': Database,
  'settings-service': Activity,
  'settings-about': Info,
}

interface SettingsNavProps {
  activeSection: SettingsSectionId
}

/**
 * 设置页的分类导航（左竖导航；窄屏是一条可横滚的分类带）。
 *
 * 三条约束：
 * - 分类名、顺序、id 只来自 `lib/routes.ts::SETTINGS_SECTIONS`，组件不再写一份；
 * - 内部 id 是深链的一部分（`?tab=settings-learning` 等），所以这里只显示
 *   `label`，链接一律用 `settingsSectionHref`，不手拼字符串；
 * - 导航项与 `Sidebar` 同一套形态（`min-h-10 rounded-control` + `aria-current`
 *   + `hover:bg-[var(--state-hover)]`），不新造第二套视觉。
 *
 * 窄屏不折行：容器 `overflow-x-auto` + 每项 `shrink-0 whitespace-nowrap`，
 * 与顶栏标签条同一机制（1280px 下曾把 5 个标签折成 3+2 两行）。
 */
export function SettingsNav({ activeSection }: SettingsNavProps) {
  // 返回目标由外壳记忆（`lib/chrome/shell-route`）：回到用户真正离开的那个工作台
  // 路径，而不是硬编码首页。点链接走正常导航，历史里可以再前进回设置。
  const returnTo = lastWorkspaceLocation()

  return (
    <aside
      aria-label="设置导航"
      data-testid="settings-nav"
      className="flex shrink-0 items-center gap-1 border-b border-[var(--border)] bg-[var(--surface)] md:w-56 md:flex-col md:items-stretch md:border-b-0 md:border-r"
    >
      <nav
        aria-label="设置分类"
        className="flex min-w-0 flex-1 gap-1 overflow-x-auto px-2 py-2 md:flex-none md:flex-col md:overflow-x-visible md:px-2.5 md:pt-4"
      >
        {SETTINGS_SECTIONS.map((section) => {
          const active = section.id === activeSection
          const Icon = SECTION_ICONS[section.id]
          return (
            <Link
              key={section.id}
              to={settingsSectionHref(section.id)}
              aria-current={active ? 'page' : false}
              data-settings-section={section.id}
              className={cn(
                'flex min-h-10 shrink-0 items-center gap-2.5 whitespace-nowrap rounded-control px-3 py-2 text-sm transition-[color,background-color,border-color] duration-150',
                'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]',
                active
                  ? 'border border-[var(--brand-border)] bg-[var(--panel-bg)] font-semibold text-[var(--primary)] shadow-card'
                  : 'border border-transparent text-[var(--secondary)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)]',
              )}
            >
              <Icon aria-hidden="true" className="h-4 w-4 shrink-0" />
              {section.label}
            </Link>
          )
        })}
      </nav>
      <div className="shrink-0 px-2 py-2 md:mt-auto md:border-t md:border-[var(--border)]">
        <Link
          to={returnTo}
          data-testid="settings-back-to-workspace"
          className="flex min-h-10 items-center gap-2 whitespace-nowrap rounded-control px-3 py-2 text-sm text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
        >
          <ArrowLeft aria-hidden="true" className="h-4 w-4 shrink-0" />
          返回工作台
        </Link>
      </div>
    </aside>
  )
}
