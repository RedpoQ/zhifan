import {
  BookOpenText,
  Compass,
  LayoutDashboard,
  Library,
  Repeat,
  Settings,
} from 'lucide-react'
import { NavLink, useLocation } from 'react-router-dom'

import {
  getCurrentDocumentFromStorage,
  getCurrentLearningUnit,
} from '@/lib/document-session'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'
import { APP_DISPLAY_VERSION } from '@/lib/version'

const DOCUMENT_ID_PREFIXES = ['/analysis/', '/study/', '/weakness/document/']

function extractDocumentIdFromPath(pathname: string): string | null {
  for (const prefix of DOCUMENT_ID_PREFIXES) {
    if (pathname.startsWith(prefix)) {
      const rest = pathname.slice(prefix.length)
      const id = rest.split('/')[0]
      if (id) return id
    }
  }
  return null
}

function resolveStudyWorkbenchTo(pathname: string): string {
  // Priority 1: documentId from current URL
  const urlDocId = extractDocumentIdFromPath(pathname)
  if (urlDocId) {
    const unitId = getCurrentLearningUnit(urlDocId)
    if (unitId) return `/study/${urlDocId}`
    return `/analysis/${urlDocId}`
  }

  // Priority 2: documentId from storage
  const doc = getCurrentDocumentFromStorage()
  if (doc?.id) {
    const unitId = getCurrentLearningUnit(doc.id)
    if (unitId) return `/study/${doc.id}`
    return `/analysis/${doc.id}`
  }

  // Priority 3: no context
  return '/'
}

export function Sidebar() {
  const location = useLocation()
  const documentId = useCurrentDocumentId()

  const analysisTo = documentId ? `/analysis/${documentId}` : '/analysis'
  const studyTo = resolveStudyWorkbenchTo(location.pathname)
  const weaknessTo = documentId ? `/weakness/document/${documentId}` : '/weakness'

  const sidebarItems = [
    {
      label: '资料中心',
      icon: Library,
      to: '/',
      isActive: (pathname: string) => pathname === '/',
    },
    {
      label: '学习地图',
      icon: BookOpenText,
      to: analysisTo,
      isActive: (pathname: string) => pathname.startsWith('/analysis'),
    },
    {
      label: '学习工作台',
      icon: LayoutDashboard,
      to: studyTo,
      isActive: (pathname: string) => pathname.startsWith('/study'),
    },
    {
      label: '复习队列',
      icon: Repeat,
      to: weaknessTo,
      isActive: (pathname: string) => pathname.startsWith('/weakness'),
    },
  ]

  return (
    <aside className="hidden w-60 shrink-0 md:block">
      <div className="fixed left-0 top-0 z-20 flex h-full w-60 flex-col border-r border-[var(--border-default)] bg-white">
        <div className="p-6">
          <div className="mb-8 flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--primary)] text-white">
              <Compass className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-bold tracking-tight text-[var(--on-surface)]">知返</h1>
              <p className="mt-0.5 text-xs text-[var(--secondary)]">Zhifan Professional Learning</p>
            </div>
          </div>

          <nav className="flex flex-col gap-1">
            {sidebarItems.map((item) => {
              const Icon = item.icon
              const active = item.isActive(location.pathname)

              return (
                <NavLink
                  key={item.label}
                  to={item.to}
                  className={[
                    'mx-2 my-1 flex items-center gap-3 rounded-xl px-4 py-3 text-sm transition-colors',
                    active
                      ? 'bg-[var(--secondary-container)] font-medium text-[var(--primary)]'
                      : 'text-[var(--secondary)] hover:bg-[var(--surface-container)]',
                  ].join(' ')}
                >
                  <Icon className="h-5 w-5" />
                  <span>{item.label}</span>
                </NavLink>
              )
            })}
          </nav>
        </div>

        <div className="mt-auto flex flex-col">
          <NavLink
            to="/settings"
            className={[
              'mx-4 my-1 flex items-center gap-3 rounded-xl px-4 py-3 text-sm transition-colors',
              location.pathname === '/settings'
                ? 'bg-[var(--secondary-container)] font-medium text-[var(--primary)]'
                : 'text-[var(--secondary)] hover:bg-[var(--surface-container)]',
            ].join(' ')}
          >
            <Settings className="h-5 w-5" />
            <span>设置</span>
          </NavLink>

          <div className="p-4 text-center">
            <span className="text-[10px] font-normal text-[var(--secondary)] opacity-50">
              {APP_DISPLAY_VERSION} 本地版
            </span>
          </div>
        </div>
      </div>
    </aside>
  )
}
