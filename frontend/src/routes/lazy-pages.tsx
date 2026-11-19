import { lazy, Suspense, type ReactNode } from 'react'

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
export const StudyThreadPage = lazy(() =>
  import('@/pages/StudyThreadPage').then((m) => ({ default: m.StudyThreadPage })),
)
export const WeaknessDetailPage = lazy(() =>
  import('@/pages/WeaknessDetailPage').then((m) => ({ default: m.WeaknessDetailPage })),
)
export const WeaknessPage = lazy(() =>
  import('@/pages/WeaknessPage').then((m) => ({ default: m.WeaknessPage })),
)

function RouteFallback() {
  return (
    <div role="status" className="space-y-4 py-2">
      <span className="sr-only">正在加载页面…</span>
      <Skeleton className="h-9 w-48" />
      <Skeleton className="h-4 w-80 max-w-full" />
      <Skeleton className="h-36 w-full rounded-panel" />
    </div>
  )
}

export function LazyRoute({ children }: { children: ReactNode }) {
  return <Suspense fallback={<RouteFallback />}>{children}</Suspense>
}
