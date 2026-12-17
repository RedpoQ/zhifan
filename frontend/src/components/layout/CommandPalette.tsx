import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import {
  BookOpen,
  Bot,
  Clock,
  FileText,
  LayoutDashboard,
  Map,
  NotebookPen,
  Palette,
  PanelLeft,
  Search,
  SquareCheck,
  Settings,
  Cpu,
  Target,
  X,
  type LucideIcon,
} from 'lucide-react'
import { useLocation, useNavigate } from 'react-router-dom'

import { Icon } from '@/components/ui/icon'
import { NOW_PLAN_BUDGET_MINUTES } from '@/lib/coach/now-plan'
import {
  setAgentOpen,
  setSidebarCollapsed,
  useChromeLayout,
} from '@/lib/chrome/layout-preferences'
import { commandPaletteShortcutLabel, formatPlatformShortcut } from '@/lib/chrome/shell-layout'
import {
  setThemePreference,
  THEME_OPTIONS,
  useThemePreference,
} from '@/lib/chrome/theme-preferences'
import {
  COACH_NOW_PATH,
  GOALS_PATH,
  MATERIALS_PATH,
  PRACTICE_PATH,
  WORKSPACE_PATH,
  isSettingsPath,
  navLabelForId,
  pageTitleForPath,
  studyThreadPath,
} from '@/lib/routes'
import { useRecentThreadsForPalette } from '@/lib/chrome/palette-recent-cache'
import { NOTE_TITLE_PENDING } from '@/components/workspace-host/TabStrip'
import { tabTitleFor, useTabTitlesVersion } from '@/components/workspace-host/tab-titles'
import { contentKindLabel, isUnresolvedContent } from '@/lib/workspace/content-ref'
import { useWorkspaceState, workspaceStore } from '@/lib/workspace/workspace-store'
import { useSlidingIndicator } from '@/lib/use-sliding-indicator'
import { cn } from '@/lib/utils'

type CommandItem = {
  id: string
  group: '导航' | '工作区标签' | '最近学习' | '快捷操作'
  title: string
  subtitle?: string
  shortcut?: string
  keywords: string
  icon: LucideIcon
  navigates?: boolean
  run: () => void
}

interface CommandPaletteProps {
  open: boolean
  onOpenChange: (open: boolean) => void
}

/**
 * 全局快捷跳转与命令面板（⌘K / Ctrl+K）。
 *
 * 只触发导航、外壳偏好与已打开工作区标签切焦，不发起额外网络请求。
 *
 * 条目只列**真正的落脚页**（Issue #159）：`/overview` 与 `/review` 已重定向到 `/`，
 * 不能再作为可跳转项出现（会沉到首页，等于假的入口）；保留的 `/goals`、`/analysis`
 * 与 `/learning` 都能直接到达目标页。
 */
export function CommandPalette({ open, onOpenChange }: CommandPaletteProps) {
  const openRef = useRef(open)
  const onOpenChangeRef = useRef(onOpenChange)

  useEffect(() => {
    openRef.current = open
    onOpenChangeRef.current = onOpenChange
  }, [open, onOpenChange])

  useEffect(() => {
    function onGlobalKeyDown(event: globalThis.KeyboardEvent) {
      if (event.isComposing) return
      if (document.querySelector('dialog[open]')) return
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        onOpenChangeRef.current(!openRef.current)
      } else if (event.key === 'Escape' && openRef.current) {
        event.preventDefault()
        event.stopPropagation()
        onOpenChangeRef.current(false)
      }
    }
    window.addEventListener('keydown', onGlobalKeyDown)
    return () => window.removeEventListener('keydown', onGlobalKeyDown)
  }, [])

  if (!open) return null
  return <CommandPaletteDialog onClose={() => onOpenChange(false)} />
}

function CommandPaletteDialog({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate()
  const settingsMode = isSettingsPath(useLocation().pathname)
  const { agentOpen, sidebarCollapsed } = useChromeLayout()
  const activeTheme = useThemePreference()
  const workspace = useWorkspaceState(workspaceStore)
  const tabTitlesVersion = useTabTitlesVersion()
  const recentThreads = useRecentThreadsForPalette()
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const dialogRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const restoreFocusOnUnmountRef = useRef(true)

  useEffect(() => {
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const frame = window.requestAnimationFrame(() => {
      inputRef.current?.focus()
    })
    return () => {
      window.cancelAnimationFrame(frame)
      if (restoreFocusOnUnmountRef.current && previousFocus?.isConnected) {
        previousFocus.focus()
      }
    }
  }, [])

  const items = useMemo<CommandItem[]>(() => {
    void tabTitlesVersion
    const go = (to: string) => () => {
      navigate(to)
      onClose()
    }

    const navItems: CommandItem[] = [
      {
        id: 'nav-threads',
        group: '导航',
        title: navLabelForId('threads'),
        subtitle: '进入问题驱动的学习首页',
        keywords: 'threads thread study xuexi 首页 今日学习台 开始新学习',
        icon: LayoutDashboard,
        navigates: true,
        run: go('/'),
      },
      {
        id: 'nav-materials',
        group: '导航',
        title: navLabelForId('materials'),
        subtitle: '导入与管理资料、章节与学习计划',
        keywords: 'materials ziliao upload pdf markdown docx pptx 章节 计划 上传 资料库 导入',
        icon: BookOpen,
        navigates: true,
        run: go(MATERIALS_PATH),
      },
      {
        id: 'nav-practice', group: '导航', title: navLabelForId('practice'),
        keywords: 'practice lianxi 复习 回忆 作答记录', icon: SquareCheck, navigates: true, run: go(PRACTICE_PATH),
      },
      {
        id: 'nav-coach-now',
        group: '导航',
        title: pageTitleForPath(COACH_NOW_PATH),
        subtitle: `一次坐下的 ${NOW_PLAN_BUDGET_MINUTES} 分钟计划与当前交互卡`,
        keywords: 'coach now jiaolian 教练 现在 30 分钟 计划',
        icon: Clock,
        navigates: true,
        run: go(COACH_NOW_PATH),
      },
      {
        id: 'nav-notes',
        group: '导航',
        title: navLabelForId('notes'),
        subtitle: '查看、搜索或新建学习笔记',
        keywords: 'notes biji markdown',
        icon: NotebookPen,
        navigates: true,
        run: go('/notes'),
      },
      {
        id: 'nav-goals',
        group: '导航',
        title: pageTitleForPath(GOALS_PATH),
        subtitle: '管理学习方向与阶段计划',
        keywords: 'goals mubiao 计划',
        icon: Target,
        navigates: true,
        run: go(GOALS_PATH),
      },
      {
        id: 'nav-analysis',
        group: '导航',
        title: pageTitleForPath('/analysis'),
        subtitle: '查看资料、学习单元与薄弱点的地图',
        keywords: 'analysis map ditu xuexi 学习地图',
        icon: Map,
        navigates: true,
        run: go('/analysis'),
      },
      {
        id: 'nav-workspace',
        group: '导航',
        title: pageTitleForPath(WORKSPACE_PATH),
        subtitle: '多标签与分屏阅读/笔记工作台',
        keywords: 'learning workspace 工作区 分屏',
        icon: BookOpen,
        navigates: true,
        run: go(WORKSPACE_PATH),
      },
      {
        id: 'nav-settings',
        group: '导航',
        title: navLabelForId('settings'),
        subtitle: '配置 AI 服务商、API Key 与查看运行状态',
        shortcut: formatPlatformShortcut(','),
        keywords: 'settings shezhi api key deepseek mimo',
        icon: Settings,
        navigates: true,
        run: go('/settings'),
      },
    ]

    const openTabItems: CommandItem[] = Object.values(workspace.layout.panes).flatMap((pane) =>
      pane.tabs.map((tab) => {
        const label = contentKindLabel(tab.content.kind)
        const knownTitle = tabTitleFor(tab.content)
        const displayTitle = knownTitle
          ? `${label} · ${knownTitle}`
          : tab.content.kind === 'note'
            ? NOTE_TITLE_PENDING
            : label
        const idHint = !isUnresolvedContent(tab.content) && 'id' in tab.content ? tab.content.id : ''
        return {
          id: `tab-${tab.tabId}`,
          group: '工作区标签',
          title: displayTitle,
          subtitle: '切换到工作区中的该标签',
          keywords: `${label} ${knownTitle ?? ''} ${idHint} tab`,
          icon: FileText,
          navigates: true,
          run: () => {
            workspaceStore.focusTab(pane.paneId, tab.tabId)
            navigate(WORKSPACE_PATH)
            onClose()
          },
        }
      }),
    )

    const coachAction: CommandItem = {
      id: 'action-agent',
      group: '快捷操作',
      title: agentOpen ? '收起教练' : '打开教练',
      subtitle: '在右侧面板提问或获取学习协助',
      shortcut: formatPlatformShortcut('\\'),
      keywords: 'agent ai assistant 助手 教练',
      icon: Bot,
      run: () => {
        setAgentOpen(!agentOpen)
        onClose()
      },
    }
    const actionItems: CommandItem[] = [
      ...(settingsMode ? [] : [coachAction]),
      {
        id: 'action-split-horizontal',
        group: '快捷操作',
        title: '向右分屏',
        subtitle: '在工作区右侧新建分屏分区并排对照',
        keywords: 'split pane fenping 分屏 并排',
        icon: BookOpen,
        navigates: true,
        run: () => {
          const focused = workspaceStore.getSnapshot().focusedPaneId
          workspaceStore.split(focused, 'horizontal')
          navigate(WORKSPACE_PATH)
          onClose()
        },
      },
      {
        id: 'action-sidebar',
        group: '快捷操作',
        title: sidebarCollapsed ? '展开左侧导航栏' : '收起左侧导航栏',
        subtitle: '留出更多中央阅读与笔记空间',
        shortcut: formatPlatformShortcut('B'),
        keywords: 'sidebar collapse expand 侧栏 专注',
        icon: PanelLeft,
        run: () => {
          setSidebarCollapsed(!sidebarCollapsed)
          onClose()
        },
      },
      ...THEME_OPTIONS.map((option) => ({
        id: `action-theme-${option.id}`,
        group: '快捷操作' as const,
        title: `切换主题：${option.label}${activeTheme === option.id ? '（当前）' : ''}`,
        subtitle: option.description,
        keywords: `theme appearance 主题 外观 ${option.id} ${option.label}`,
        icon: Palette,
        run: () => {
          setThemePreference(option.id)
          onClose()
        },
      })),
    ]

    const recentThreadItems: CommandItem[] = recentThreads.map((thread) => ({
      id: `thread-${thread.id}`,
      group: '最近学习',
      title: thread.title,
      subtitle: thread.subtitle ?? '继续该学习记录',
      keywords: `thread xuexi 最近学习 ${thread.title} ${thread.subtitle ?? ''}`,
      icon: BookOpen,
      navigates: true,
      run: go(studyThreadPath(thread.id)),
    }))

    return [...openTabItems, ...recentThreadItems, ...navItems, ...actionItems]
  }, [activeTheme, agentOpen, navigate, onClose, recentThreads, settingsMode, sidebarCollapsed, tabTitlesVersion, workspace.layout.panes])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return items
    return items.filter(
      (item) =>
        item.title.toLowerCase().includes(q) ||
        (item.subtitle?.toLowerCase().includes(q) ?? false) ||
        item.keywords.toLowerCase().includes(q),
    )
  }, [items, query])

  const safeIndex = filtered.length === 0 ? 0 : Math.min(activeIndex, filtered.length - 1)
  const activeOptionId = filtered[safeIndex]?.id ?? ''
  const {
    containerRef: listboxRef,
    indicatorRef: optionIndicatorRef,
    ready: optionIndicatorReady,
    indicatorStyle: optionIndicatorStyle,
  } = useSlidingIndicator({
    activeKey: activeOptionId,
    resetKey: query,
    duration: 100,
  })

  function handleRun(item: CommandItem) {
    if (item.navigates) {
      restoreFocusOnUnmountRef.current = false
    }
    item.run()
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Tab') {
      const container = dialogRef.current
      if (!container) return
      const focusables = Array.from(
        container.querySelectorAll<HTMLElement>('input:not(:disabled), button:not(:disabled), a[href]'),
      )
      const first = focusables[0]
      const last = focusables.at(-1)
      if (!first || !last) return
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
      return
    }

    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActiveIndex((prev) => (filtered.length === 0 ? 0 : (prev + 1) % filtered.length))
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActiveIndex((prev) =>
        filtered.length === 0 ? 0 : (prev - 1 + filtered.length) % filtered.length,
      )
    } else if (event.key === 'Enter') {
      const target = filtered[safeIndex]
      if (!target) return
      event.preventDefault()
      handleRun(target)
    }
  }

  return (
    <div
      className="motion-backdrop-enter fixed inset-0 z-50 flex items-start justify-center bg-[var(--on-surface)]/30 px-4 pt-20 backdrop-blur-sm"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="快速跳转与操作"
        data-testid="command-palette"
        onKeyDown={onKeyDown}
        className="motion-dialog-enter w-full max-w-lg overflow-hidden rounded-panel border border-[var(--border)] bg-[var(--panel-bg)] shadow-panel"
      >
        <div
          data-testid="command-palette-search-bar"
          className="flex items-center gap-2 rounded-t-[calc(var(--radius-panel)-1px)] border-b border-[var(--border)] bg-[var(--surface)] px-4 py-3 focus-within:ring-2 focus-within:ring-inset focus-within:ring-[var(--ring)]"
        >
          <Icon icon={Search} className="text-[var(--secondary)]" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value)
              setActiveIndex(0)
            }}
            placeholder="跳转页面、导入资料、打开或收起教练…"
            aria-label="搜索命令或页面"
            className="min-w-0 flex-1 bg-transparent text-sm text-[var(--ink)] placeholder:text-[var(--secondary)] focus:outline-none"
          />
          <button
            type="button"
            aria-label="关闭快速跳转"
            onClick={onClose}
            className="inline-flex h-8 w-8 items-center justify-center rounded-control text-[var(--secondary)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)]"
          >
            <Icon icon={X} />
          </button>
        </div>

        <div className="max-h-80 overflow-y-auto p-2">
          {filtered.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-2 py-8 text-center">
              <Icon icon={Cpu} className="text-[var(--secondary)]" />
              <p className="text-sm text-[var(--secondary)]">没有找到匹配的入口</p>
            </div>
          ) : (
            <ul
              ref={(node) => {
                listboxRef.current = node
              }}
              role="listbox"
              aria-label="可用操作"
              className="relative space-y-1"
            >
              {optionIndicatorReady ? (
                <span
                  ref={optionIndicatorRef}
                  aria-hidden="true"
                  data-motion-indicator="command-palette-active"
                  className="pointer-events-none absolute rounded-card bg-[var(--surface-container)]"
                  style={optionIndicatorStyle}
                />
              ) : null}
              {filtered.map((item, index) => {
                const active = index === safeIndex
                return (
                  <li key={item.id}>
                    <button
                      type="button"
                      role="option"
                      aria-selected={active}
                      data-motion-active={active ? 'true' : undefined}
                      onMouseEnter={() => setActiveIndex(index)}
                      onClick={() => handleRun(item)}
                      className={cn(
                        'relative z-10 flex w-full items-center gap-3 rounded-card px-3 py-2 text-left transition-colors',
                        active
                          ? `${optionIndicatorReady ? 'bg-transparent' : 'bg-[var(--surface-container)]'} text-[var(--ink)]`
                          : 'text-[var(--ink)] hover:bg-[var(--state-hover)]',
                      )}
                    >
                      <span
                        className={cn(
                          'flex h-8 w-8 shrink-0 items-center justify-center rounded-control',
                          active
                            ? 'border border-[var(--border)] bg-[var(--panel-bg)] text-[var(--primary)]'
                            : 'bg-[var(--surface-soft)] text-[var(--secondary)]',
                        )}
                      >
                        <Icon icon={item.icon} />
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium">{item.title}</span>
                        {item.subtitle ? (
                          <span className="block truncate text-xs text-[var(--secondary)]">{item.subtitle}</span>
                        ) : null}
                      </span>
                      {item.shortcut ? (
                        <kbd className="shrink-0 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-xs font-normal text-[var(--secondary)]">
                          {item.shortcut}
                        </kbd>
                      ) : null}
                      <span className="shrink-0 rounded-control bg-[var(--surface-soft)] px-2 py-1 text-xs text-[var(--secondary)]">
                        {item.group}
                      </span>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
        </div>

        <div className="flex items-center justify-between border-t border-[var(--border)] bg-[var(--surface-soft)] px-4 py-2 text-xs text-[var(--secondary)]">
          <span>↑↓ 选择 · Enter 确认 · Esc 关闭</span>
          <kbd className="rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-xs text-[var(--secondary)]">
            {commandPaletteShortcutLabel()}
          </kbd>
        </div>
      </div>
    </div>
  )
}
