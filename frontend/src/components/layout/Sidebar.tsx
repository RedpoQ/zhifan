import type { MouseEvent } from 'react'
import { Compass, PanelLeftClose, PanelLeftOpen } from 'lucide-react'
import { Link, useLocation } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { navTargetPath, useActiveNavId } from '@/lib/chrome/nav-selection'
import { isNavItemActive, PRIMARY_NAV, SETTINGS_NAV } from '@/lib/routes'
import { cn } from '@/lib/utils'
import { APP_DISPLAY_VERSION } from '@/lib/version'

interface SidebarProps {
  collapsed?: boolean
  /** 外壳 split tree 给侧栏的比例份额（flex-grow）。折叠时是 0。 */
  grow?: number
  onToggle?: () => void
  onNavigate?: (event: MouseEvent<HTMLAnchorElement>) => void
  mobile?: boolean
}

/**
 * 四个一级导航 + 底部设置与版本（低频区）。
 *
 * 每一项都来自 `lib/routes.ts` 的 manifest：名称、路径、图标同源，组件不再自己
 * 决定“这个分区叫什么”。高亮规则来自 `lib/chrome/nav-selection.ts`：直接归属
 * 某分区时用真实归属，中央工作区/旧路由用 sticky 最后访问分区。
 *
 * 点击同一入口有两种已冻结的去向（也归 `nav-selection.ts`）：已是当前选中分区
 * 时回该模块首页/列表；从别的模块进入时优先恢复本会话里该模块最后停留的路径。
 * 已经是模块首页时 `to` 等于当前路径，用 `replace` 导航，效果是无害空操作
 * （不新增历史、不重建页面、不丢草稿）。
 *
 * 宽度由壳层提供：`grow` 是 split tree 算出的比例份额，折叠时是 0，此时宽度落到
 * 最小可读宽度（图标栏 48px）。没有 px 硬上限，可用宽度不足时先压缩栏位、不裁正文。
 *
 * 滚动只有**一层**（`.logs/AUDIT_UX_20261112.md` F4）：导航列表自己滚，面板本身
 * 不滚。之前 `aside` 与 `nav` 各有一个 `overflow-y-auto`，鼠标落在侧栏时会先滚
 * 列表再滚面板，与中央列由文档滚动造成的“两个滚动条”叠加。侧栏高度由外壳的定长
 * 高度撑满（不再 `sticky h-dvh` 去躲文档滚动）。
 */
export function Sidebar({ collapsed = false, grow = 1, onToggle, onNavigate, mobile = false }: SidebarProps) {
  const { pathname } = useLocation()
  const activeNavId = useActiveNavId(pathname)
  const linkClass = (active: boolean) =>
    cn(
      // 导航项：8px 圆角（控件层）、≥40px 可点高度、14px 正文。
      'shell-nav-link flex min-h-10 items-center gap-3 rounded-control px-3 py-2 text-sm transition-colors',
      collapsed && 'justify-center px-0',
      active ? 'bg-[var(--accent)] font-semibold text-[var(--primary)]' : 'text-[var(--secondary)] hover:bg-[var(--state-hover)]',
    )

  return (
    <aside
      className={cn(
        'shell-sidebar flex flex-col border-r border-[var(--border)] bg-[var(--panel-bg)]',
        mobile ? 'min-h-0 w-full flex-1' : 'hidden md:flex',
      )}
      style={mobile ? undefined : { flexGrow: grow, flexBasis: 0, minWidth: '48px' }}
      data-shell-leaf="sidebar"
      aria-label="应用导航"
    >
      <div className={cn('flex shrink-0 items-center gap-1 px-2 md:h-9', collapsed ? 'justify-center' : 'justify-between')}>
        {collapsed ? (
          <span className="sr-only">知返</span>
        ) : (
          <div className="flex min-w-0 items-center gap-2">
            <Compass aria-hidden="true" className="h-6 w-6 shrink-0 text-[var(--primary)]" />
            <div className="min-w-0">
              <p className="truncate text-xs font-semibold leading-tight">知返</p>
              <p className="truncate text-xs leading-tight text-[var(--secondary)]" title="个人主动学习工作台">个人主动学习工作台</p>
            </div>
          </div>
        )}
        {onToggle && (
          <Button
            variant="ghost"
            onClick={onToggle}
            aria-label={collapsed ? '展开侧栏' : '收起侧栏'}
            title={collapsed ? '展开侧栏' : '收起侧栏'}
            aria-expanded={!collapsed}
            aria-controls="desktop-navigation"
            className="h-8 min-h-0 w-8 shrink-0 p-0"
          >
            {collapsed ? <PanelLeftOpen aria-hidden="true" className="h-4 w-4" /> : <PanelLeftClose aria-hidden="true" className="h-4 w-4" />}
          </Button>
        )}
      </div>
      <nav
        id={mobile ? 'mobile-navigation' : 'desktop-navigation'}
        aria-label={mobile ? '窄屏主导航' : '主导航'}
        className="flex min-h-14 flex-1 flex-col gap-1 overflow-y-auto px-2 pb-3 pt-1"
      >
        {PRIMARY_NAV.map((item) => {
          const active = activeNavId === item.id
          const target = navTargetPath(item, activeNavId)
          const Icon = item.icon
          return (
            <Link
              key={item.id}
              to={target}
              replace={target === pathname}
              onClick={onNavigate}
              aria-current={active ? 'page' : false}
              title={collapsed ? item.label : undefined}
              className={linkClass(active)}
              data-nav-id={item.id}
            >
              <Icon aria-hidden="true" className="h-5 w-5 shrink-0" />
              <span className={collapsed ? 'sr-only' : 'truncate'}>{item.label}</span>
            </Link>
          )
        })}
      </nav>
      <footer className="mt-auto shrink-0 border-t border-[var(--border)] bg-[var(--panel-bg)] px-2 py-2">
        <Link
          to={SETTINGS_NAV.to}
          onClick={onNavigate}
          aria-current={isNavItemActive(SETTINGS_NAV, pathname) ? 'page' : false}
          title={collapsed ? SETTINGS_NAV.label : undefined}
          className={linkClass(isNavItemActive(SETTINGS_NAV, pathname))}
        >
          <SETTINGS_NAV.icon aria-hidden="true" className="h-5 w-5 shrink-0" />
          <span className={collapsed ? 'sr-only' : undefined}>{SETTINGS_NAV.label}</span>
        </Link>
        {/* 版本号是低频信息，不允许折行（UX 审计 V6）：折叠时 48px 栏宽放不下
            “v0.2-alpha.1 本地版”一行，`break-all` 会把它切成 2–3 段无意义的字。
            折叠态只保留给读屏与悬停的完整文本，展开态单行截断。 */}
        <div
          className="pt-1 text-center text-xs leading-tight text-[var(--secondary)]"
          title={`${APP_DISPLAY_VERSION} 本地版`}
        >
          {collapsed ? (
            <span className="sr-only">{`${APP_DISPLAY_VERSION} 本地版`}</span>
          ) : (
            <span className="block truncate">{`${APP_DISPLAY_VERSION} 本地版`}</span>
          )}
        </div>
      </footer>
    </aside>
  )
}
