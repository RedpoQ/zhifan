import { Outlet, useLocation } from 'react-router-dom'

import { Sidebar } from '@/components/layout/Sidebar'
import { TopNav } from '@/components/layout/TopNav'

const sourcePanelRoutes = [
  '/workspace/processing',
  '/workspace/qa',
  '/workspace/quiz',
  '/wrong-questions/',
]

export function AppShell() {
  const location = useLocation()
  const showSourcePanel = sourcePanelRoutes.some((route) =>
    location.pathname.startsWith(route),
  )

  return (
    <div className="min-h-screen bg-[var(--paper)] text-[var(--ink)]">
      <TopNav />
      <div className="mx-auto flex min-h-[calc(100vh-4rem)] w-full max-w-[1600px]">
        <Sidebar />
        <main
          className={`flex-1 px-6 py-8 lg:px-8 ${showSourcePanel ? 'xl:max-w-[calc(100%-22rem)]' : ''}`}
        >
          <Outlet />
        </main>
      </div>
    </div>
  )
}
