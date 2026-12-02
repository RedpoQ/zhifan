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

import { Icon } from '@/components/ui/icon'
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
 * 设置页的分类导航（左竖导航；窄屏为两段式顶部导航栏：上行「返回工作台」，下行完整分类条）。
 *
 * 三条约束：
 * - 分类名、顺序、id 只来自 `lib/routes.ts::SETTINGS_SECTIONS`，组件不再写一份；
 * - 内部 id 是深链的一部分（`?tab=settings-learning` 等），所以这里只显示
 *   `label`，链接一律用 `settingsSectionHref`，不手拼字符串；
 * - 导航项与 `Sidebar` 同一套形态（`min-h-10 rounded-control` + `aria-current`
 *   + `hover:bg-[var(--state-hover)]`），不新造第二套视觉。
 *
 * 窄屏不折行：容器 `overflow-x-auto` + 每项 `shrink-0 whitespace-nowrap`；
 * 通过让「返回工作台」独占上行与紧凑内边距，390px 下 5 个分类可全部完整展示而不被截断。
 */
export function SettingsNav({ activeSection }: SettingsNavProps) {
  // 返回目标由外壳记忆（`lib/chrome/shell-route`）：回到用户真正离开的那个工作台
  // 路径，而不是硬编码首页。点链接走正常导航，历史里可以再前进回设置。
  const returnTo = lastWorkspaceLocation()

  return (
    <aside
      aria-label="设置导航"
      data-testid="settings-nav"
      className="flex shrink-0 flex-col border-b border-[var(--border)] bg-[var(--surface)] md:w-56 md:border-b-0 md:border-r"
    >
      <nav
        aria-label="设置分类"
        className="flex min-w-0 justify-between gap-1 overflow-x-auto px-3 py-2 sm:justify-start md:flex-none md:flex-col md:overflow-x-visible md:px-3 md:pt-4"
      >
        {SETTINGS_SECTIONS.map((section) => {
          const active = section.id === activeSection
          const SectionIcon = SECTION_ICONS[section.id]
          return (
            <Link
              key={section.id}
              to={settingsSectionHref(section.id)}
              aria-current={active ? 'page' : false}
              data-settings-section={section.id}
              className={cn(
                'flex min-h-10 shrink-0 items-center gap-2 whitespace-nowrap rounded-control px-2 py-2 text-xs transition-[color,background-color,border-color] duration-[var(--duration-micro)] ease-[var(--ease-desktop)] md:gap-2 md:px-3 md:text-sm',
                'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]',
                active
                  ? 'border border-[var(--brand-border)] bg-[var(--panel-bg)] font-semibold text-[var(--primary)] shadow-card'
                  : 'border border-transparent text-[var(--secondary)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)]',
              )}
            >
              <Icon icon={SectionIcon} className="hidden md:inline-flex" />
              {section.label}
            </Link>
          )
        })}
      </nav>
      <div className="order-first shrink-0 border-b border-[var(--border-soft)] px-2 py-2 md:order-last md:mt-auto md:border-b-0 md:border-t md:border-[var(--border)] md:px-2 md:py-2">
        <Link
          to={returnTo}
          data-testid="settings-back-to-workspace"
          className="inline-flex min-h-10 items-center gap-2 whitespace-nowrap rounded-control px-3 py-2 text-sm text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)] md:flex"
        >
          <Icon icon={ArrowLeft} />
          返回工作台
        </Link>
      </div>
    </aside>
  )
}
