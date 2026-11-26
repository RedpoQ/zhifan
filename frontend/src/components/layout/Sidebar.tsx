import { useState, type MouseEvent } from 'react'
import { Compass, FileUp, PanelLeftClose, PanelLeftOpen } from 'lucide-react'
import { Link, useLocation } from 'react-router-dom'

import { ImportOrCreateModal } from '@/components/layout/ImportOrCreateModal'
import { SidebarThreadsSection } from '@/components/layout/SidebarThreadsSection'
import { Button } from '@/components/ui/button'
import { navTargetPath, useActiveNavId } from '@/lib/chrome/nav-selection'
import { isNavItemActive, PRIMARY_NAV, SETTINGS_NAV, UTILITY_NAV } from '@/lib/routes'
import { cn } from '@/lib/utils'
import { APP_DISPLAY_VERSION } from '@/lib/version'

interface SidebarProps {
  collapsed?: boolean
  onToggle?: () => void
  onNavigate?: (event?: MouseEvent<HTMLAnchorElement>) => void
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
 * 宽度由壳层提供：`--shell-sidebar-width` 是用户选定的 px（折叠时是 48px 图标轨），
 * 左侧面板 `flex: 0 0 auto`，窗口变宽时多出来的宽度归中央工作区。**没有宽度硬下限**，
 * 拖动时宽度连续变化；文字是否显示由 container query 按栏宽自己决定（≥130px 显示，
 * 更窄只留图标 + tooltip）。这与 Obsidian 一致：它的活动栏窄时只有图标，拉宽后才
 * 出现文字，而不是把文字截断成「概…」。
 *
 * 用 container query 而不是 JS 测量的原因：拖动是每帧发生的，React state 会滞后一帧
 * 并触发重渲染；`@container` 由浏览器在布局阶段解析，拖动过程无抖动。
 * `contain: layout style` 让这一栏的尺寸变化不触发整棵外壳的布局重算（P0 拖动流畅性）；
 * 不用 `paint`/`strict`，避免把焦点环或弹层裁掉。
 *
 * 滚动只有**一层**（`.logs/AUDIT_UX_20261112.md` F4）：导航列表自己滚，面板本身
 * 不滚。之前 `aside` 与 `nav` 各有一个 `overflow-y-auto`，鼠标落在侧栏时会先滚
 * 列表再滚面板，与中央列由文档滚动造成的“两个滚动条”叠加。侧栏高度由外壳的定长
 * 高度撑满（不再 `sticky h-dvh` 去躲文档滚动）。
 */
export function Sidebar({ collapsed = false, onToggle, onNavigate, mobile = false }: SidebarProps) {
  const { pathname } = useLocation()
  const activeNavId = useActiveNavId(pathname)
  const activeUtilityItem = UTILITY_NAV.find((item) => isNavItemActive(item, pathname)) ?? null
  const [importOpen, setImportOpen] = useState(false)
  const [refreshNonce, setRefreshNonce] = useState(0)
  const primaryLinkClass = (active: boolean) =>
    cn(
      'shell-nav-link flex min-h-10 items-center gap-2.5 rounded-control py-2 text-sm transition-[color,background-color,border-color,transform] duration-150 ease-[var(--ease-desktop)] active:scale-[0.985]',
      mobile
        ? 'justify-start px-3'
        : collapsed
          ? 'mx-auto h-9 min-h-0 w-9 justify-center px-0'
          : 'justify-center px-0 @[130px]:justify-start @[130px]:px-3',
      active
        ? 'border border-[var(--primary)] bg-[var(--primary)] font-semibold text-[var(--on-primary)] shadow-card hover:bg-[var(--primary-hover)]'
        : 'border border-[var(--brand-border)] bg-[var(--brand-blue-soft)] font-medium text-[var(--primary)] hover:bg-[var(--surface-container)]',
    )
  const linkClass = (active: boolean) =>
    cn(
      // 导航项：8px 圆角（控件层）、≥40px 可点高度、14px 正文；窄拖或折叠时自动居中成图标按钮。
      'shell-nav-link flex min-h-10 items-center gap-3 rounded-control py-2 text-sm transition-[color,background-color,border-color,transform] duration-150 ease-[var(--ease-desktop)] active:scale-[0.985]',
      mobile
        ? 'justify-start px-3'
        : collapsed
          ? 'mx-auto h-9 min-h-0 w-9 justify-center px-0'
          : 'justify-center px-0 @[130px]:justify-start @[130px]:px-3',
      active
        ? 'border border-[var(--brand-border)] bg-[var(--panel-bg)] font-semibold text-[var(--primary)]'
        : 'border border-transparent text-[var(--secondary)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)]',
    )

  return (
    <aside
      className={cn(
        'shell-sidebar @container flex flex-col overflow-x-hidden border-r border-[var(--border)] bg-[var(--surface)] transition-[width] duration-150 ease-[var(--ease-desktop)]',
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
          <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-control border border-[var(--brand-border)] bg-[var(--accent)] text-[var(--primary)]">
            <Compass aria-hidden="true" className="h-3.5 w-3.5" />
          </span>
          <div className="min-w-0">
            <p className="truncate text-xs font-semibold leading-tight text-[var(--ink)]">知返</p>
            <p className="truncate text-xs leading-tight text-[var(--secondary)]" title="个人主动学习工作台">主动学习工作台</p>
          </div>
        </div>
        <span className="sr-only">知返 · 个人主动学习工作台</span>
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
        className="flex shrink-0 flex-col gap-1 px-2 pb-2 pt-2"
      >
        <p
          className={cn(
            'px-2.5 pb-1 text-xs font-medium text-[var(--outline)]',
            mobile ? 'block' : collapsed ? 'hidden' : 'hidden @[130px]:block',
          )}
        >
          学习空间
        </p>
        {PRIMARY_NAV.map((item) => {
          const active = !activeUtilityItem && activeNavId === item.id
          const target = navTargetPath(item, activeNavId)
          const Icon = item.icon
          return (
            <Link
              key={item.id}
              to={target}
              replace={target === pathname}
              onClick={onNavigate}
              aria-current={active ? 'page' : false}
              aria-label={item.label}
              title={item.label}
              className={primaryLinkClass(active)}
              data-nav-id={item.id}
            >
              <Icon aria-hidden="true" className="h-4 w-4 shrink-0" />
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
        <button
          type="button"
          aria-label="导入或新建"
          title="导入资料、提问或粘贴片段"
          data-testid="sidebar-import-trigger"
          onClick={() => setImportOpen(true)}
          className={cn(
            'flex min-h-9 items-center gap-2.5 rounded-control border border-transparent bg-transparent py-1.5 text-xs font-medium text-[var(--secondary)] transition-colors hover:border-[var(--border)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]',
            mobile
              ? 'w-full justify-start px-3'
              : collapsed
                ? 'mx-auto h-9 min-h-0 w-9 justify-center px-0'
                : 'w-full justify-center px-0 @[130px]:justify-start @[130px]:px-3',
          )}
        >
          <FileUp aria-hidden="true" className="h-4 w-4 shrink-0 text-[var(--secondary)]" />
          <span
            className={cn(
              'truncate whitespace-nowrap',
              mobile ? 'inline' : collapsed ? 'hidden' : 'hidden @[130px]:inline',
            )}
          >
            导入 / 新建
          </span>
        </button>
      </nav>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        <SidebarThreadsSection
          collapsed={Boolean(collapsed && !mobile)}
          onNavigate={onNavigate ? () => onNavigate() : undefined}
          refreshNonce={refreshNonce}
        />
      </div>
      <ImportOrCreateModal
        open={importOpen}
        onClose={() => setImportOpen(false)}
        onImported={() => setRefreshNonce((n) => n + 1)}
      />
      <footer className="mt-auto shrink-0 border-t border-[var(--border)] bg-[var(--surface)] px-2 py-2.5">
        <div
          role="group"
          aria-label="工具入口"
          className="mb-1.5 space-y-0.5 border-b border-[var(--border-soft)] pb-1.5"
        >
          {UTILITY_NAV.map((item) => {
            const Icon = item.icon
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
                <Icon aria-hidden="true" className="h-5 w-5 shrink-0" />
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
          <SETTINGS_NAV.icon aria-hidden="true" className="h-5 w-5 shrink-0" />
          <span
            className={cn(
              'truncate',
              mobile ? 'inline' : collapsed ? 'hidden' : 'hidden @[130px]:inline',
            )}
          >
            {SETTINGS_NAV.label}
          </span>
        </Link>
        {/* 版本号是低频信息，不允许折行（UX 审计 V6）：折叠时 48px 栏宽放不下
            “v0.2-alpha.1 本地版”一行，`break-all` 会把它切成 2–3 段无意义的字。
            折叠态只保留给读屏与悬停的完整文本，展开态单行截断。 */}
        <div
          className="pt-1 text-center text-xs leading-tight text-[var(--secondary)]"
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
