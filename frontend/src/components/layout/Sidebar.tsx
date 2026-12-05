import { useState, type MouseEvent } from 'react'
import { FileUp, PanelLeftClose, PanelLeftOpen } from 'lucide-react'
import { Link, useLocation } from 'react-router-dom'

import { ImportOrCreateModal } from '@/components/layout/ImportOrCreateModal'
import { SidebarThreadsSection } from '@/components/layout/SidebarThreadsSection'
import { BrandLogo } from '@/components/ui/BrandLogo'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { navTargetPath, useActiveNavId } from '@/lib/chrome/nav-selection'
import { formatPlatformShortcut } from '@/lib/chrome/shell-layout'
import { isNavItemActive, PRIMARY_NAV, SETTINGS_NAV, UTILITY_NAV } from '@/lib/routes'
import { cn } from '@/lib/utils'
import { APP_DISPLAY_VERSION } from '@/lib/version'

interface SidebarProps {
  collapsed?: boolean
  onToggle?: () => void
  onNavigate?: (event?: MouseEvent<HTMLAnchorElement>) => void
  mobile?: boolean
  /**
   * 后端未就绪（#428）：外壳照常显示，但依赖数据的区块不在这里出现——学习列表
   * 不加载（未读取不能显示成「还没有」），导入 / 新建不可用并写明原因。
   * 默认 `false`，常规桌面外壳的行为一行都不变。
   */
  pending?: boolean
}

/** 未就绪时写入口不可用的原因：用户看到的是它，不是点了没反应。 */
const PENDING_WRITE_REASON = '本地服务启动中，导入与新建暂不可用'

/**
 * 折叠成图标轨时的命中区几何：导航、导入/新建、底部入口共用这一份。
 *
 * 之前每处各写一遍 `h-9 w-9`，`导入 / 新建` 曾经比导航短一圈又宽一点（#169）。
 * 尺寸只要还分散在三个字面量里就会再漂，所以收成一个常量，改一处就一起改。
 */
const COLLAPSED_ICON_BUTTON =
  'mx-auto h-9 min-h-0 w-9 shrink-0 justify-center px-0'

export function Sidebar({ collapsed = false, onToggle, onNavigate, mobile = false, pending = false }: SidebarProps) {
  const { pathname } = useLocation()
  const activeNavId = useActiveNavId(pathname)
  const activeUtilityItem = UTILITY_NAV.find((item) => isNavItemActive(item, pathname)) ?? null
  const [importOpen, setImportOpen] = useState(false)
  const [refreshNonce, setRefreshNonce] = useState(0)

  const sidebarShortcut = formatPlatformShortcut('B')
  const settingsShortcut = formatPlatformShortcut(',')

  const primaryLinkClass = (active: boolean) =>
    cn(
      'shell-nav-link flex min-h-10 items-center gap-2 rounded-control py-2 text-sm transition-[color,background-color,border-color,transform] duration-[var(--duration-micro)] ease-[var(--ease-desktop)] active:scale-[0.985]',
      mobile
        ? 'justify-start px-3'
        : collapsed
          ? COLLAPSED_ICON_BUTTON
          : 'justify-center px-0 @[130px]:justify-start @[130px]:px-3',
      active
        ? 'border border-[var(--primary)] bg-[var(--primary)] font-semibold text-[var(--on-primary)] shadow-card hover:bg-[var(--primary-hover)]'
        : 'border border-[var(--brand-border)] bg-[var(--brand-blue-soft)] font-medium text-[var(--primary)] hover:bg-[var(--surface-container)]',
    )

  const linkClass = (active: boolean) =>
    cn(
      'shell-nav-link flex min-h-10 items-center gap-3 rounded-control py-2 text-sm transition-[color,background-color,border-color,transform] duration-[var(--duration-micro)] ease-[var(--ease-desktop)] active:scale-[0.985]',
      mobile
        ? 'justify-start px-3'
        : collapsed
          ? COLLAPSED_ICON_BUTTON
          : 'justify-center px-0 @[130px]:justify-start @[130px]:px-3',
      active
        ? 'border border-[var(--border-soft)] bg-[var(--panel-bg)] font-semibold text-[var(--primary)] shadow-card'
        : 'border border-transparent text-[var(--secondary)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)]',
    )

  return (
    <aside
      className={cn(
        'shell-sidebar @container flex flex-col overflow-x-hidden border-r border-[var(--border-soft)] bg-[var(--surface)]/80',
        mobile ? 'min-h-0 w-full flex-1' : 'hidden md:flex',
      )}
      style={
        mobile
          ? undefined
          : { flex: '0 0 auto', width: 'var(--shell-sidebar-width)', contain: 'layout style' }
      }
      data-shell-leaf="sidebar"
      aria-label="应用导航"
    >
      <div
        data-tauri-drag-region
        className={cn(
          'flex shrink-0 items-center gap-1 border-b border-[var(--border-soft)] px-2 md:h-9',
          mobile ? 'justify-between' : collapsed ? 'justify-center px-0' : 'justify-center @[130px]:justify-between',
        )}
      >
        <div
          className={cn(
            'min-w-0 items-center gap-2',
            mobile ? 'flex' : collapsed ? 'hidden' : 'hidden @[130px]:flex',
          )}
        >
          <BrandLogo size="sm" />
          <p className="truncate text-sm font-semibold leading-tight text-[var(--ink)]">知返</p>
        </div>
        <span className="sr-only">知返</span>
        {onToggle && (
          <Button
            variant="ghost"
            onClick={onToggle}
            aria-label={collapsed ? '展开侧栏' : '收起侧栏'}
            title={`${collapsed ? '展开侧栏' : '收起侧栏'}（${sidebarShortcut}）`}
            aria-expanded={!collapsed}
            aria-controls="desktop-navigation"
            className="h-8 min-h-0 w-8 shrink-0 p-0"
          >
            <Icon icon={collapsed ? PanelLeftOpen : PanelLeftClose} />
          </Button>
        )}
      </div>

      <nav
        id={mobile ? 'mobile-navigation' : 'desktop-navigation'}
        aria-label={mobile ? '窄屏主导航' : '主导航'}
        className="flex shrink-0 flex-col gap-1 px-2 pb-2 pt-2"
      >
        <p
          className={cn(
            'px-2 pb-1 text-xs font-medium text-[var(--outline)]',
            mobile ? 'block' : collapsed ? 'hidden' : 'hidden @[130px]:block',
          )}
        >
          学习空间
        </p>
        {PRIMARY_NAV.map((item) => {
          const active = !activeUtilityItem && activeNavId === item.id
          const target = navTargetPath(item, activeNavId)
          return (
            <Link
              key={item.id}
              to={target}
              replace={target === pathname}
              onClick={onNavigate}
              aria-current={active ? 'page' : false}
              aria-label={item.label}
              title={item.label}
              className={item.id === 'threads' ? primaryLinkClass(active) : linkClass(active)}
              data-nav-id={item.id}
            >
              <Icon icon={item.icon} />
              <span
                className={cn(
                  'truncate',
                  mobile ? 'inline' : collapsed ? 'hidden' : 'hidden @[130px]:inline',
                )}
              >
                {item.label}
              </span>
            </Link>
          )
        })}
        {pending ? (
          <span
            data-testid="sidebar-import-trigger"
            aria-disabled="true"
            title={PENDING_WRITE_REASON}
            className={cn(
              'flex min-h-9 cursor-default items-center gap-2 rounded-control border border-transparent bg-transparent py-2 text-xs font-medium text-[var(--muted)]',
              mobile
                ? 'w-full justify-start px-3'
                : collapsed
                  ? COLLAPSED_ICON_BUTTON
                  : 'w-full justify-center px-0 @[130px]:justify-start @[130px]:px-3',
            )}
          >
            <Icon icon={FileUp} />
            <span
              className={cn(
                'truncate whitespace-nowrap',
                mobile ? 'inline' : collapsed ? 'hidden' : 'hidden @[130px]:inline',
              )}
            >
              导入 / 新建
            </span>
          </span>
        ) : (
          <button
            type="button"
            aria-label="导入或新建"
            title="导入资料、提问或粘贴片段"
            data-testid="sidebar-import-trigger"
            onClick={() => setImportOpen(true)}
            className={cn(
              'flex min-h-9 items-center gap-2 rounded-control border border-transparent bg-transparent py-2 text-xs font-medium text-[var(--secondary)] transition-colors hover:border-[var(--border)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]',
              mobile
                ? 'w-full justify-start px-3'
                : collapsed
                  ? COLLAPSED_ICON_BUTTON
                  : 'w-full justify-center px-0 @[130px]:justify-start @[130px]:px-3',
            )}
          >
            <Icon icon={FileUp} />
            <span
              className={cn(
                'truncate whitespace-nowrap',
                mobile ? 'inline' : collapsed ? 'hidden' : 'hidden @[130px]:inline',
              )}
            >
              导入 / 新建
            </span>
          </button>
        )}
        {pending ? (
          <p
            data-testid="sidebar-pending-hint"
            className={cn(
              'px-2 pt-1 text-xs leading-4 text-[var(--muted)]',
              mobile ? 'block' : collapsed ? 'hidden' : 'hidden @[130px]:block',
            )}
          >
            {`${PENDING_WRITE_REASON}。`}
          </p>
        ) : null}
        {/*
          #155 的收敛方案 (b)：入口不合并，但差异必须在一句话里说清——
          谁产出什么。折叠或窄栏时隐藏（与导航标签同一套断点）。
        */}
        <p
          data-testid="sidebar-entry-difference"
          className={cn(
            'px-2 pt-1 text-xs leading-4 text-[var(--muted)]',
            mobile ? 'block' : collapsed ? 'hidden' : 'hidden @[130px]:block',
          )}
        >
          输入问题开始学习；导入文件存入资料库。
        </p>
      </nav>

      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        {/* 未就绪时不挂载学习列表：它一挂载就会读后端，而「未读取」不能显示成空。 */}
        {pending ? null : (
          <SidebarThreadsSection
            collapsed={Boolean(collapsed && !mobile)}
            onNavigate={onNavigate ? () => onNavigate() : undefined}
            refreshNonce={refreshNonce}
          />
        )}
      </div>

      <ImportOrCreateModal
        open={importOpen}
        onClose={() => setImportOpen(false)}
        onImported={() => setRefreshNonce((n) => n + 1)}
      />

      <footer className="mt-auto shrink-0 border-t border-[var(--border)] bg-[var(--surface)] px-2 py-2">
        <div
          role="group"
          aria-label="工具入口"
          className="mb-2 space-y-1 border-b border-[var(--border-soft)] pb-2"
        >
          {UTILITY_NAV.map((item) => {
            const active = isNavItemActive(item, pathname)
            return (
              <Link
                key={item.id}
                to={item.to}
                replace={item.to === pathname}
                onClick={onNavigate}
                aria-current={active ? 'page' : false}
                aria-label={item.label}
                title={item.label}
                data-nav-id={item.id}
                className={linkClass(active)}
              >
                <Icon icon={item.icon} />
                <span
                  className={cn(
                    'truncate',
                    mobile ? 'inline' : collapsed ? 'hidden' : 'hidden @[130px]:inline',
                  )}
                >
                  {item.label}
                </span>
              </Link>
            )
          })}
        </div>
        <Link
          to={SETTINGS_NAV.to}
          onClick={onNavigate}
          aria-current={isNavItemActive(SETTINGS_NAV, pathname) ? 'page' : false}
          aria-label={SETTINGS_NAV.label}
          title={SETTINGS_NAV.label}
          className={linkClass(isNavItemActive(SETTINGS_NAV, pathname))}
        >
          <Icon icon={SETTINGS_NAV.icon} />
          <span
            className={cn(
              'min-w-0 flex-1 truncate',
              mobile ? 'inline' : collapsed ? 'hidden' : 'hidden @[130px]:inline',
            )}
          >
            {SETTINGS_NAV.label}
          </span>
          <kbd
            aria-hidden="true"
            className={cn(
              'shrink-0 text-xs font-normal text-[var(--muted)]',
              mobile ? 'inline' : collapsed ? 'hidden' : 'hidden @[130px]:inline',
            )}
          >
            {settingsShortcut}
          </kbd>
        </Link>
        <div
          className="px-3 pt-1 text-left text-xs leading-tight text-[var(--muted)]"
          title={`${APP_DISPLAY_VERSION} 本地版`}
        >
          <span className="sr-only">{`${APP_DISPLAY_VERSION} 本地版`}</span>
          <span
            aria-hidden="true"
            className={cn(
              'truncate',
              mobile ? 'block' : collapsed ? 'hidden' : 'hidden @[130px]:block',
            )}
          >
            {`${APP_DISPLAY_VERSION} 本地版`}
          </span>
        </div>
      </footer>
    </aside>
  )
}
