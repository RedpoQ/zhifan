import { createBrowserRouter, Navigate, type RouteObject } from 'react-router-dom'

import { AppShell } from '@/components/layout/AppShell'
import { AnalysisPage } from '@/pages/AnalysisPage'
import { DesktopPage } from '@/pages/DesktopPage'
import { ReadingPage } from '@/pages/ReadingPage'
import { RecallPage } from '@/pages/RecallPage'
import { LearningHistoryPage } from '@/pages/LearningHistoryPage'
import { SettingsPage } from '@/pages/SettingsPage'
import { StudyWorkbenchPage } from '@/pages/StudyWorkbenchPage'
import { UploadPage } from '@/pages/UploadPage'
import { WeaknessDetailPage } from '@/pages/WeaknessDetailPage'
import { WeaknessPage } from '@/pages/WeaknessPage'

const isTauri = typeof window !== 'undefined' && '__TAURI__' in window

export function createAppRoutes(onBackToLauncher?: () => void): RouteObject[] {
  return [
    {
      path: '/',
      element: <AppShell onBackToLauncher={onBackToLauncher} />,
      children: [
        { index: true, element: <UploadPage /> },
        { path: 'analysis', element: <AnalysisPage /> },
        { path: 'analysis/:documentId', element: <AnalysisPage /> },
        { path: 'read/:documentId/:unitId', element: <ReadingPage /> },
        { path: 'recall/:documentId/:unitId', element: <RecallPage /> },
        { path: 'history/:documentId', element: <LearningHistoryPage /> },
        { path: 'history/:documentId/:attemptId', element: <LearningHistoryPage /> },
        { path: 'study', element: <StudyWorkbenchPage /> },
        { path: 'study/:documentId', element: <StudyWorkbenchPage /> },
        { path: 'weakness', element: <WeaknessPage /> },
        { path: 'weakness/document/:documentId', element: <WeaknessPage /> },
        { path: 'weakness/detail/:id', element: <WeaknessDetailPage /> },
        { path: 'settings', element: <SettingsPage /> },
        { path: '*', element: <Navigate to='/' replace /> },
      ],
    },
  ]
}

export const router = isTauri
  ? createBrowserRouter([
      {
        path: '*',
        element: <DesktopPage />,
      },
    ])
  : createBrowserRouter(createAppRoutes())
