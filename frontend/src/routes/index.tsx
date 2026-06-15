import { createBrowserRouter, Navigate } from 'react-router-dom'

import { AppShell } from '@/components/layout/AppShell'
import { AnalysisPage } from '@/pages/AnalysisPage'
import { SettingsPage } from '@/pages/SettingsPage'
import { StudyWorkbenchPage } from '@/pages/StudyWorkbenchPage'
import { UploadPage } from '@/pages/UploadPage'
import { WeaknessDetailPage } from '@/pages/WeaknessDetailPage'
import { WeaknessPage } from '@/pages/WeaknessPage'

export const router = createBrowserRouter([
  {
    path: '/',
    element: <AppShell />,
    children: [
      { index: true, element: <UploadPage /> },
      { path: 'analysis', element: <AnalysisPage /> },
      { path: 'analysis/:documentId', element: <AnalysisPage /> },
      { path: 'study', element: <StudyWorkbenchPage /> },
      { path: 'study/:documentId', element: <StudyWorkbenchPage /> },
      { path: 'weakness', element: <WeaknessPage /> },
      { path: 'weakness/document/:documentId', element: <WeaknessPage /> },
      { path: 'weakness/detail/:id', element: <WeaknessDetailPage /> },
      { path: 'settings', element: <SettingsPage /> },
      { path: '*', element: <Navigate to="/" replace /> },
    ],
  },
])
