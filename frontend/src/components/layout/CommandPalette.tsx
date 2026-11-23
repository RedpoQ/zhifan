import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import {
  BookOpen,
  Bot,
  FileText,
  FolderUp,
  LayoutDashboard,
  NotebookPen,
  Palette,
  PanelLeft,
  RotateCcw,
  Search,
  Settings,
  Sparkles,
  Target,
  X,
} from 'lucide-react'
import { useNavigate } from 'react-router-dom'

import {
  setAgentOpen,
  setSidebarCollapsed,
  useChromeLayout,
} from '@/lib/chrome/layout-preferences'
import {
  setThemePreference,
  THEME_OPTIONS,
  useThemePreference,
} from '@/lib/chrome/theme-preferences'
import {
  GOALS_PATH,
  OVERVIEW_PATH,
  UPLOAD_PATH,
  WORKSPACE_PATH,
} from '@/lib/routes'
import { contentKindLabel, isUnresolvedContent } from '@/lib/workspace/content-ref'
import { useWorkspaceState, workspaceStore } from '@/lib/workspace/workspace-store'
import { cn } from '@/lib/utils'

type CommandItem = {
  id: string
  group: '导航' | '工作区标签' | '快捷操作'
  title: string
  subtitle?: string
  keywords: string
  icon: typeof Search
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
 */
export function CommandPalette({ open, onOpenChange }: CommandPaletteProps) {
  useEffect(() => {
    function onGlobalKeyDown(event: globalThis.KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        onOpenChange(!open)
      } else if (event.key === 'Escape' && open) {
        event.preventDefault()
        onOpenChange(false)
      }
    }
    window.addEventListener('keydown', onGlobalKeyDown)
    return () => window.removeEventListener('keydown', onGlobalKeyDown)
  }, [open, onOpenChange])

  if (!open) return null
  return <CommandPaletteDialog onClose={() => onOpenChange(false)} />
}

function CommandPaletteDialog({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate()
  const { agentOpen, sidebarCollapsed } = useChromeLayout()
  const activeTheme = useThemePreference()
  const workspace = useWorkspaceState(workspaceStore)
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      inputRef.current?.focus()
    })
    return () => window.cancelAnimationFrame(frame)
  }, [])

  const items = useMemo<CommandItem[]>(() => {
    const go = (to: string) => () => {
      navigate(to)
      onClose()
    }

    const navItems: CommandItem[] = [
      {
        id: 'nav-threads',
        group: '导航',
        title: '开始新学习 / 正在做的事',
        subtitle: '进入问题驱动的学习线程工作区',
        keywords: 'threads thread study xuexi 首页',
        icon: LayoutDashboard,
        run: go('/'),
      },
      {
        id: 'nav-overview',
        group: '导航',
        title: '旧版概览',
        subtitle: '今天的学习起点与最近记录',
        keywords: 'overview gailan',
        icon: LayoutDashboard,
        run: go(OVERVIEW_PATH),
      },
      {
        id: 'nav-notes',
        group: '导航',
        title: '笔记',
        subtitle: '查看、搜索或新建学习笔记',
        keywords: 'notes biji markdown',
        icon: NotebookPen,
        run: go('/notes'),
      },
      {
        id: 'nav-goals',
        group: '导航',
        title: '目标',
        subtitle: '管理学习方向与阶段计划',
        keywords: 'goals mubiao 计划',
        icon: Target,
        run: go(GOALS_PATH),
      },
      {
        id: 'nav-review',
        group: '导航',
        title: '复习',
        subtitle: '查看待复习会话与安排',
        keywords: 'review fuxi 记忆',
        icon: RotateCcw,
        run: go('/review'),
      },
      {
        id: 'nav-workspace',
        group: '导航',
        title: '学习工作区',
        subtitle: '多标签与分屏阅读/笔记工作台',
        keywords: 'learning workspace 工作区 分屏',
        icon: BookOpen,
        run: go(WORKSPACE_PATH),
      },
      {
        id: 'nav-upload',
        group: '导航',
        title: '导入学习资料',
        subtitle: '上传 PDF / DOCX / Markdown / PPTX',
        keywords: 'upload ziliao pdf markdown docx pptx 上传',
        icon: FolderUp,
        run: go(UPLOAD_PATH),
      },
      {
        id: 'nav-settings',
        group: '导航',
        title: '设置与模型配置',
        subtitle: '配置 AI 服务商、API Key 与查看运行状态',
        keywords: 'settings shezhi api key deepseek mimo',
        icon: Settings,
        run: go('/settings'),
      },
    ]

    const openTabItems: CommandItem[] = Object.values(workspace.layout.panes).flatMap((pane) =>
      pane.tabs.map((tab) => {
        const label = contentKindLabel(tab.content.kind)
        const idHint = !isUnresolvedContent(tab.content) && 'id' in tab.content ? tab.content.id : ''
        return {
          id: `tab-${tab.tabId}`,
          group: '工作区标签',
          title: `${label}${idHint ? ` · ${idHint.slice(0, 12)}` : ''}`,
          subtitle: '切换到工作区中的该标签',
          keywords: `${label} ${idHint} tab`,
          icon: FileText,
          run: () => {
            workspaceStore.focusTab(pane.paneId, tab.tabId)
            navigate(WORKSPACE_PATH)
            onClose()
          },
        }
      }),
    )

    const actionItems: CommandItem[] = [
      {
        id: 'action-agent',
        group: '快捷操作',
        title: agentOpen ? '收起 AI 学习助手' : '打开 AI 学习助手',
        subtitle: '在右侧面板提问或获取学习协助',
        keywords: 'agent ai assistant 助手',
        icon: Bot,
        run: () => {
          setAgentOpen(!agentOpen)
          onClose()
        },
      },
      {
        id: 'action-split-horizontal',
        group: '快捷操作',
        title: '向右分屏',
        subtitle: '在工作区右侧新建分屏分区并排对照',
        keywords: 'split pane fenping 分屏 并排',
        icon: BookOpen,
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

    return [...openTabItems, ...navItems, ...actionItems]
  }, [activeTheme, agentOpen, navigate, onClose, sidebarCollapsed, workspace.layout.panes])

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

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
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
      target.run()
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-[var(--on-surface)]/30 px-4 pt-20 backdrop-blur-sm"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="快速跳转与操作"
        data-testid="command-palette"
        onKeyDown={onKeyDown}
        className="w-full max-w-lg overflow-hidden rounded-panel border border-[var(--border)] bg-[var(--panel-bg)] shadow-panel"
      >
        <div className="flex items-center gap-2.5 border-b border-[var(--border)] bg-[var(--surface)] px-4 py-3">
          <Search aria-hidden="true" className="h-4 w-4 shrink-0 text-[var(--secondary)]" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value)
              setActiveIndex(0)
            }}
            placeholder="跳转页面、导入资料、开关 AI 助手…"
            aria-label="搜索命令或页面"
            className="min-w-0 flex-1 bg-transparent text-sm text-[var(--ink)] placeholder:text-[var(--secondary)] focus:outline-none"
          />
          <button
            type="button"
            aria-label="关闭快速跳转"
            onClick={onClose}
            className="inline-flex h-7 w-7 items-center justify-center rounded-control text-[var(--secondary)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)]"
          >
            <X aria-hidden="true" className="h-4 w-4" />
          </button>
        </div>

        <div className="max-h-80 overflow-y-auto p-2">
          {filtered.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-1.5 py-8 text-center">
              <Sparkles aria-hidden="true" className="h-5 w-5 text-[var(--secondary)]" />
              <p className="text-sm text-[var(--secondary)]">没有找到匹配的入口</p>
            </div>
          ) : (
            <ul role="listbox" aria-label="可用操作" className="space-y-0.5">
              {filtered.map((item, index) => {
                const Icon = item.icon
                const active = index === safeIndex
                return (
                  <li key={item.id}>
                    <button
                      type="button"
                      role="option"
                      aria-selected={active}
                      onMouseEnter={() => setActiveIndex(index)}
                      onClick={() => item.run()}
                      className={cn(
                        'flex w-full items-center gap-3 rounded-card px-3 py-2.5 text-left transition-colors',
                        active
                          ? 'bg-[var(--surface-container)] text-[var(--ink)]'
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
                        <Icon aria-hidden="true" className="h-4 w-4" />
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium">{item.title}</span>
                        {item.subtitle ? (
                          <span className="block truncate text-xs text-[var(--secondary)]">{item.subtitle}</span>
                        ) : null}
                      </span>
                      <span className="shrink-0 rounded-control bg-[var(--surface-soft)] px-2 py-0.5 text-xs text-[var(--secondary)]">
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
          <span>⌘K / Ctrl+K</span>
        </div>
      </div>
    </div>
  )
}
