import { Outlet, useLocation } from 'react-router-dom'

import { Sidebar } from '@/components/layout/Sidebar'
import { TopNav } from '@/components/layout/TopNav'

const sourcePanelRoutes = [
  '/workspace/processing',
]

export function AppShell() {
  const location = useLocation()
  const showSourcePanel = sourcePanelRoutes.some((route) =>
    location.pathname.startsWith(route),
  )
  const isDocumentCenterPage = location.pathname === '/'

  return (
    <div className="min-h-screen bg-[var(--paper)] text-[var(--ink)]">
      <TopNav />
      <div className="mx-auto flex w-full max-w-[1600px] gap-6 px-4 pb-8 pt-20 lg:px-6 xl:px-8">
        <Sidebar />
        <main className="min-w-0 flex-1">
          {isDocumentCenterPage ? (
            <div className="min-h-[calc(100vh-7rem)]">
              <Outlet />
            </div>
          ) : (
            <div
              className={[
                'min-h-[calc(100vh-7rem)] rounded-[32px] border border-[var(--border)] bg-[var(--surface-soft)]/72 p-4 shadow-[0_18px_40px_rgba(17,24,39,0.04)] sm:p-5 lg:p-6',
                showSourcePanel ? 'xl:p-6' : 'xl:p-8',
              ].join(' ')}
            >
              <Outlet />
            </div>
          )}
        </main>
      </div>
    </div>
  )
}
