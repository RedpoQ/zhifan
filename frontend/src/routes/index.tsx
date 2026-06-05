import { createBrowserRouter, Navigate } from 'react-router-dom'

import { AppShell } from '@/components/layout/AppShell'
import { SettingsPage } from '@/pages/SettingsPage'
import { WorkspaceProcessingPage } from '@/pages/WorkspaceProcessingPage'
import { WorkspaceQAPage } from '@/pages/WorkspaceQAPage'
import { WorkspaceQuizPage } from '@/pages/WorkspaceQuizPage'
import { WrongQuestionsPage } from '@/pages/WrongQuestionsPage'
import { WrongReviewPage } from '@/pages/WrongReviewPage'

export const router = createBrowserRouter([
  {
    path: '/',
    element: <AppShell />,
    children: [
      { index: true, element: <Navigate to="/workspace/processing" replace /> },
      { path: 'workspace/processing', element: <WorkspaceProcessingPage /> },
      { path: 'workspace/qa', element: <WorkspaceQAPage /> },
      { path: 'workspace/quiz', element: <WorkspaceQuizPage /> },
      { path: 'wrong-questions', element: <WrongQuestionsPage /> },
      { path: 'wrong-questions/:id', element: <WrongReviewPage /> },
      { path: 'settings', element: <SettingsPage /> },
    ],
  },
])
