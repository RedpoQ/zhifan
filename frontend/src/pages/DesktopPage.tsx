import { useCallback, useEffect, useState } from 'react'
import { useLocation, useNavigate, useRoutes } from 'react-router-dom'

import { LauncherPanel } from '@/components/desktop/LauncherPanel'
import { DesktopSettingsCard } from '@/components/settings/DesktopSettingsCard'
import { getConfigStatus } from '@/lib/desktop-api'
import { createAppRoutes } from '@/routes'

type View = 'launcher' | 'settings'

function DesktopLauncherShell({
  onOpenApp,
  autoOpen,
}: {
  onOpenApp: () => void
  autoOpen: boolean
}) {
  const [view, setView] = useState<View>('launcher')
  const [loadingStatus, setLoadingStatus] = useState(true)

  useEffect(() => {
    let cancelled = false

    async function loadStatus() {
      try {
        const status = await getConfigStatus()
        if (cancelled) {
          return
        }
        setView(status.configured ? 'launcher' : 'settings')
      } catch {
        // Backend not ready yet — stay on launcher view (not settings).
        // LauncherPanel will retry via its own polling.
      } finally {
        if (!cancelled) {
          setLoadingStatus(false)
        }
      }
    }

    void loadStatus()
    return () => {
      cancelled = true
    }
  }, [])

  if (loadingStatus) {
    return (
      <div className="min-h-screen bg-[var(--surface)]">
        <main className="mx-auto max-w-4xl px-6 py-12">
          <div className="rounded-[32px] border border-[var(--border)] bg-white px-8 py-10 shadow-[0_18px_38px_rgba(17,24,39,0.05)]">
            <p className="text-sm font-medium text-[var(--primary-dark)]">知返桌面版</p>
            <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">正在准备启动器</h1>
          </div>
        </main>
      </div>
    )
  }

  return (
    <div className="min-h-screen bg-[var(--surface)]">
      <header className="sticky top-0 z-10 border-b border-[var(--border)] bg-white/80 backdrop-blur-sm">
        <div className="mx-auto flex max-w-4xl items-center justify-between px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-[var(--primary)] text-lg font-bold text-white">
              知
            </div>
            <div>
              <h1 className="text-lg font-semibold text-[var(--ink)]">知返</h1>
              <p className="text-xs text-[var(--secondary)]">AI 学习训练系统</p>
            </div>
          </div>
          <nav className="flex gap-1 rounded-2xl bg-gray-100 p-1">
            <button
              type="button"
              onClick={() => setView('launcher')}
              className={`rounded-xl px-4 py-2 text-sm font-medium transition-all ${
                view === 'launcher'
                  ? 'bg-white text-[var(--ink)] shadow-sm'
                  : 'text-[var(--secondary)] hover:text-[var(--ink)]'
              }`}
            >
              准备知返
            </button>
            <button
              type="button"
              onClick={() => setView('settings')}
              className={`rounded-xl px-4 py-2 text-sm font-medium transition-all ${
                view === 'settings'
                  ? 'bg-white text-[var(--ink)] shadow-sm'
                  : 'text-[var(--secondary)] hover:text-[var(--ink)]'
              }`}
            >
              AI 配置
            </button>
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-4xl px-6 py-8">
        {view === 'launcher' ? (
          <LauncherPanel
            onOpenApp={onOpenApp}
            onOpenSettings={() => setView('settings')}
            autoOpen={autoOpen}
          />
        ) : (
          <DesktopSettingsCard
            onConfigSaved={(status) => {
              if (status.configured) {
                setView('launcher')
              }
            }}
          />
        )}
      </main>
    </div>
  )
}

export function DesktopPage() {
  const location = useLocation()
  const navigate = useNavigate()
  const [showApp, setShowApp] = useState(false)
  // Track whether user has ever entered the main app in this session.
  // Once they return from app, autoOpen is disabled so launcher stays visible.
  const [hasBeenInApp, setHasBeenInApp] = useState(false)

  const handleOpenApp = useCallback(() => {
    setHasBeenInApp(true)
    setShowApp(true)
  }, [])

  const handleBackToLauncher = useCallback(() => {
    setShowApp(false)
    navigate('/', { replace: true })
  }, [navigate])

  const appElement = useRoutes(createAppRoutes(handleBackToLauncher))
  const isAppMode = showApp || location.pathname !== '/'

  if (isAppMode) {
    return appElement
  }

  // First launch: autoOpen=true so LauncherPanel auto-navigates to app after startup.
  // Returning from app: autoOpen=false so user stays on launcher to manage backend.
  return (
    <DesktopLauncherShell
      onOpenApp={handleOpenApp}
      autoOpen={!hasBeenInApp}
    />
  )
}
