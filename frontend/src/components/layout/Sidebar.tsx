import {
  BookOpenText,
  LayoutDashboard,
  Library,
  Repeat,
  Settings,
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
    { label: '资料中心', icon: Library, to: '/' },
    { label: '学习地图', icon: BookOpenText, to: analysisTo },
    { label: '学习工作台', icon: LayoutDashboard, to: studyTo },
    { label: '复习队列', icon: Repeat, to: weaknessTo },
  ]

  function isActive(target: string) {
    if (target === '/') return location.pathname === '/'
    if (target.startsWith('/analysis/')) return location.pathname.startsWith('/analysis/')
    if (target.startsWith('/study/')) return location.pathname.startsWith('/study/')
    if (target.startsWith('/weakness')) return location.pathname.startsWith('/weakness')
    return location.pathname === target
  }

  return (
    <aside className="hidden w-64 shrink-0 lg:block">
      <div className="fixed bottom-0 left-0 top-0 z-40 flex w-64 flex-col border-r border-[var(--border-strong)] bg-white py-6">
        <div className="mb-8 flex items-center gap-3 px-6">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--primary)] text-sm font-bold text-white">
            Z
          </div>
          <div>
            <h1 className="text-[1.1rem] font-bold leading-none text-[var(--ink)]">知返</h1>
            <p className="mt-1 text-[10px] text-[var(--secondary)]">Zhifan Professional Learning</p>
          </div>
        </div>

        <nav className="flex flex-1 flex-col gap-2">
          {sidebarItems.map((item) => {
            const Icon = item.icon
            const active = isActive(item.to)

            return (
              <NavLink
                key={item.label}
                to={item.to}
                className={[
                  'mx-2 flex items-center gap-3 rounded-lg px-4 py-3 text-sm transition-colors',
                  active
                    ? 'bg-[#dce1ff] font-bold text-[#001551]'
                    : 'text-[#434655] hover:bg-[#f3f2fe]',
                ].join(' ')}
              >
                <Icon className="h-5 w-5" />
                <span>{item.label}</span>
              </NavLink>
            )
          })}
        </nav>

        <div className="mt-auto px-2">
          <NavLink
            to="/settings"
            className={[
              'mx-2 flex items-center gap-3 rounded-lg px-4 py-3 text-sm transition-colors',
              location.pathname === '/settings'
                ? 'bg-[#dce1ff] font-bold text-[#001551]'
                : 'text-[#434655] hover:bg-[#f3f2fe]',
            ].join(' ')}
          >
            <Settings className="h-5 w-5" />
            <span>设置</span>
          </NavLink>

          <div className="mt-4 flex items-center gap-3 border-t border-[var(--border-strong)] px-4 pt-4">
            <div className="flex h-8 w-8 items-center justify-center rounded-full bg-[#e8e7f3] text-xs font-medium text-[#434655]">
              U
            </div>
            <div>
              <p className="text-xs font-semibold text-[var(--ink)]">用户</p>
              <p className="text-[10px] text-[#434655]">个人设置</p>
            </div>
          </div>
        </div>
      </div>
    </aside>
  )
}
