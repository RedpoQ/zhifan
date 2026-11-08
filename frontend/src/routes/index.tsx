import { createBrowserRouter, Navigate, type RouteObject } from 'react-router-dom'

import { AppShell } from '@/components/layout/AppShell'
import { AnalysisPage } from '@/pages/AnalysisPage'
import { DesktopPage } from '@/pages/DesktopPage'
import { GoalsPage } from '@/pages/GoalsPage'
import { LearningPage } from '@/pages/LearningPage'
import { LearningHistoryPage } from '@/pages/LearningHistoryPage'
import { NotesPage } from '@/pages/NotesPage'
import { OverviewPage } from '@/pages/OverviewPage'
import { ReadingMapAliasPage } from '@/pages/ReadingMapAliasPage'
import { ReadingPage } from '@/pages/ReadingPage'
import { RecallPage } from '@/pages/RecallPage'
import { ReviewPage } from '@/pages/ReviewPage'
import { SettingsPage } from '@/pages/SettingsPage'
import { StudyWorkbenchPage } from '@/pages/StudyWorkbenchPage'
import { UploadPage } from '@/pages/UploadPage'
import { WeaknessDetailPage } from '@/pages/WeaknessDetailPage'
import { WeaknessPage } from '@/pages/WeaknessPage'

const isTauri = typeof window !== 'undefined' && '__TAURI__' in window

/**
 * 路由表。
 *
 * 新 IA：`/`（概览）、`/goals`、`/goals/:goalId`（目标详情深链）、`/learning`
 * （中央工作区）、`/notes`、`/review`、`/settings`；资料导入在 `/upload`。
 *
 * 旧链接全部保留可达（不 404）：
 * - `/upload` 仍是资料中心；
 * - `/analysis`、`/read`、`/recall`、`/history`、`/study`、`/weakness` 原样注册；
 * - `/reading` 系列是 `/analysis` / `/read` 的别名（旧书签与旧文档里的写法）；
 * - 未知路径回落到概览，与旧行为一致。
 */
export function createAppRoutes(): RouteObject[] {
  return [
    {
      path: '/',
      element: <AppShell />,
      children: [
        { index: true, element: <OverviewPage /> },
        { path: 'goals', element: <GoalsPage /> },
        // 目标详情深链：身份只来自 URL 的 goalId（不是第五个导航项）。
        { path: 'goals/:goalId', element: <GoalsPage /> },
        { path: 'learning', element: <LearningPage /> },
        { path: 'notes', element: <NotesPage /> },
        { path: 'review', element: <ReviewPage /> },
        { path: 'upload', element: <UploadPage /> },

        // 旧资料与学习链接
        { path: 'analysis', element: <AnalysisPage /> },
        { path: 'analysis/:documentId', element: <AnalysisPage /> },
        { path: 'read', element: <Navigate to='/analysis' replace /> },
        { path: 'read/:documentId/:unitId', element: <ReadingPage /> },
        { path: 'reading', element: <Navigate to='/analysis' replace /> },
        { path: 'reading/:documentId', element: <ReadingMapAliasPage /> },
        { path: 'reading/:documentId/:unitId', element: <ReadingPage /> },
        { path: 'recall', element: <Navigate to='/learning' replace /> },
        { path: 'recall/:documentId/:unitId', element: <RecallPage /> },
        { path: 'history', element: <Navigate to='/learning' replace /> },
        { path: 'history/:documentId', element: <LearningHistoryPage /> },
        { path: 'history/:documentId/:attemptId', element: <LearningHistoryPage /> },
        { path: 'study', element: <StudyWorkbenchPage /> },
        { path: 'study/:documentId', element: <StudyWorkbenchPage /> },

        // 旧复习队列（ReviewTask 只读兼容入口）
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
