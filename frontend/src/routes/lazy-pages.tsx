import { lazy, Suspense, useEffect, useState, type ReactNode } from 'react'

import { Skeleton } from '@/components/ui/skeleton'

export const AnalysisPage = lazy(() =>
  import('@/pages/AnalysisPage').then((m) => ({ default: m.AnalysisPage })),
)
export const DesktopPage = lazy(() =>
  import('@/pages/DesktopPage').then((m) => ({ default: m.DesktopPage })),
)
export const LearningHistoryPage = lazy(() =>
  import('@/pages/LearningHistoryPage').then((m) => ({ default: m.LearningHistoryPage })),
)
export const RecallPage = lazy(() =>
  import('@/pages/RecallPage').then((m) => ({ default: m.RecallPage })),
)
export const SettingsPage = lazy(() =>
  import('@/pages/SettingsPage').then((m) => ({ default: m.SettingsPage })),
)
export const StudyWorkbenchPage = lazy(() =>
  import('@/pages/StudyWorkbenchPage').then((m) => ({ default: m.StudyWorkbenchPage })),
)
export const StudyThreadsEntryPage = lazy(() =>
  import('@/pages/StudyThreadsEntryPage').then((m) => ({ default: m.StudyThreadsEntryPage })),
)
type ThreadModule = typeof import('@/pages/StudyThreadPage')

export function StudyThreadPage() {
  const [page, setPage] = useState<ThreadModule | null>(null)
  useEffect(() => {
    let active = true
    void import('@/pages/StudyThreadPage').then(
      (module) => { if (active) setPage(module) },
      (error: unknown) => { if (active) setPage(() => { throw error }) },
    )
    return () => { active = false }
  }, [])
  return page ? <page.StudyThreadPage /> : <RouteFallback />
}
export const ConceptMapPage = lazy(() =>
  import('@/pages/ConceptMapPage').then((m) => ({ default: m.ConceptMapPage })),
)
export const WeaknessDetailPage = lazy(() =>
  import('@/pages/WeaknessDetailPage').then((m) => ({ default: m.WeaknessDetailPage })),
)
export const WeaknessPage = lazy(() =>
  import('@/pages/WeaknessPage').then((m) => ({ default: m.WeaknessPage })),
)

function RouteFallback() {
  return (
    <div
      role="status"
      data-testid="route-fallback"
      className="mx-auto w-full max-w-4xl space-y-6 py-4"
    >
      <span className="sr-only">正在加载页面…</span>
      <div className="space-y-2">
        <Skeleton className="h-8 w-44 rounded-control bg-[var(--surface-container)]" />
        <Skeleton className="h-4 w-72 max-w-full rounded-control bg-[var(--surface-container)]" />
      </div>
      <div className="space-y-3 rounded-card border border-[var(--border-soft)] bg-[var(--panel-bg)] p-4">
        <Skeleton className="h-5 w-1/3 rounded-control bg-[var(--surface-container)]" />
        <Skeleton className="h-4 w-full rounded-control bg-[var(--surface-container)]" />
        <Skeleton className="h-4 w-5/6 rounded-control bg-[var(--surface-container)]" />
      </div>
      <div className="space-y-3 rounded-card border border-[var(--border-soft)] bg-[var(--panel-bg)] p-4">
        <Skeleton className="h-5 w-1/4 rounded-control bg-[var(--surface-container)]" />
        <Skeleton className="h-12 w-full rounded-control bg-[var(--surface-container)]" />
      </div>
    </div>
  )
}

export function LazyRoute({ children }: { children: ReactNode }) {
  return <Suspense fallback={<RouteFallback />}>{children}</Suspense>
}
