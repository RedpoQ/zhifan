import {
  BookOpenText,
  LayoutDashboard,
  Settings,
  Target,
  Upload,
  Brain,
} from 'lucide-react'
import { NavLink, useLocation } from 'react-router-dom'

import { useCurrentDocumentId } from '@/lib/use-current-document-id'

export function Sidebar() {
  const location = useLocation()
  const documentId = useCurrentDocumentId()

  const analysisTo = documentId ? `/analysis/${documentId}` : '/'
  const studyTo = documentId ? `/study/${documentId}` : '/'
  const weaknessTo = documentId ? `/weakness/document/${documentId}` : '/weakness'

  const sidebarItems = [
    { label: '资料中心', icon: Upload, to: '/' },
    { label: '学习地图', icon: BookOpenText, to: analysisTo, description: '查看学习单元', requiresDoc: true },
    { label: '学习工作台', icon: LayoutDashboard, to: studyTo, description: '进入当前训练', requiresDoc: true },
    { label: '复习队列', icon: Brain, to: weaknessTo, description: '处理待复习内容' },
    { label: '设置', icon: Settings, to: '/settings' },
  ]

  return (
    <aside className="hidden w-64 shrink-0 lg:block">
      <div className="sticky top-20 rounded-[28px] border border-[var(--border)] bg-white p-4 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
        <nav className="space-y-1.5">
          {sidebarItems.map((item) => {
            const Icon = item.icon
            const isActive =
              item.to === '/'
                ? location.pathname === '/'
                : location.pathname === item.to ||
                  (item.to.startsWith('/analysis') && location.pathname.startsWith('/analysis/')) ||
                  (item.to.startsWith('/study') && location.pathname.startsWith('/study/')) ||
                  (item.to.startsWith('/weakness') && location.pathname.startsWith('/weakness')) ||
                  (item.to === '/settings' && location.pathname === '/settings')

            return (
              <NavLink
                key={item.label}
                to={item.to}
                className={[
                  'flex items-center gap-3 rounded-2xl border px-3.5 py-3 text-sm transition-colors',
                  isActive
                    ? 'border-[var(--border-green)] bg-[var(--surface-soft)] text-[var(--primary-dark)]'
                    : 'border-transparent text-[var(--secondary)] hover:border-[var(--border)] hover:bg-[var(--surface-soft)]/70',
                ].join(' ')}
              >
                <div
                  className={[
                    'flex h-9 w-9 items-center justify-center rounded-2xl',
                    isActive
                      ? 'bg-white text-[var(--primary-dark)] shadow-sm'
                      : 'bg-[var(--surface-soft)] text-[var(--secondary)]',
                  ].join(' ')}
                >
                  <Icon className="h-4 w-4" />
                </div>
                <div className="min-w-0 flex-1">
                  <span className="font-medium">{item.label}</span>
                  {item.description && (
                    <p className="mt-1 text-xs text-[var(--muted)]">{item.description}</p>
                  )}
                </div>
                {isActive && <Target className="ml-auto h-4 w-4 text-[var(--primary-dark)]" />}
              </NavLink>
            )
          })}
        </nav>
      </div>
    </aside>
  )
}
