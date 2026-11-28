import { createBrowserRouter, Navigate, type RouteObject } from 'react-router-dom'

import { AppShell } from '@/components/layout/AppShell'
import { GoalsPage } from '@/pages/GoalsPage'
import { LearningPage } from '@/pages/LearningPage'
import { NotesPage } from '@/pages/NotesPage'
import { OverviewPage } from '@/pages/OverviewPage'
import { ReadingMapAliasPage } from '@/pages/ReadingMapAliasPage'
import { ReadingPage } from '@/pages/ReadingPage'
import { ReviewPage } from '@/pages/ReviewPage'
import { TodayDeskPage } from '@/pages/TodayDeskPage'
import { UploadPage } from '@/pages/UploadPage'
import {
  AnalysisPage,
  DesktopPage,
  LazyRoute,
  LearningHistoryPage,
  RecallPage,
  SettingsPage,
  StudyThreadPage,
  StudyThreadsEntryPage,
  StudyWorkbenchPage,
  WeaknessDetailPage,
  WeaknessPage,
} from '@/routes/lazy-pages'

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
        { index: true, element: <TodayDeskPage /> },
        { path: 'overview', element: <OverviewPage /> },
        { path: 'goals', element: <GoalsPage /> },
        // 目标详情深链：身份只来自 URL 的 goalId（不是第五个导航项）。
        { path: 'goals/:goalId', element: <GoalsPage /> },
        { path: 'learning', element: <LearningPage /> },
        { path: 'notes', element: <NotesPage /> },
        { path: 'review', element: <ReviewPage /> },
        { path: 'threads', element: <LazyRoute><StudyThreadsEntryPage /></LazyRoute> },
        { path: 'threads/:threadId', element: <LazyRoute><StudyThreadPage /></LazyRoute> },
        { path: 'upload', element: <UploadPage /> },

        // 旧资料与学习链接
        { path: 'analysis', element: <LazyRoute><AnalysisPage /></LazyRoute> },
        { path: 'analysis/:documentId', element: <LazyRoute><AnalysisPage /></LazyRoute> },
        { path: 'read', element: <Navigate to='/analysis' replace /> },
        { path: 'read/:documentId/:unitId', element: <ReadingPage /> },
        { path: 'reading', element: <Navigate to='/analysis' replace /> },
        { path: 'reading/:documentId', element: <ReadingMapAliasPage /> },
        { path: 'reading/:documentId/:unitId', element: <ReadingPage /> },
        { path: 'recall', element: <Navigate to='/review' replace /> },
        { path: 'recall/:documentId/:unitId', element: <LazyRoute><RecallPage /></LazyRoute> },
        { path: 'history', element: <Navigate to='/upload' replace /> },
        { path: 'history/:documentId', element: <LazyRoute><LearningHistoryPage /></LazyRoute> },
        { path: 'history/:documentId/:attemptId', element: <LazyRoute><LearningHistoryPage /></LazyRoute> },
        { path: 'study', element: <LazyRoute><StudyWorkbenchPage /></LazyRoute> },
        { path: 'study/:documentId', element: <LazyRoute><StudyWorkbenchPage /></LazyRoute> },

        // 弱点（ReviewTask 只读兼容入口）
        { path: 'weakness', element: <LazyRoute><WeaknessPage /></LazyRoute> },
        { path: 'weakness/document/:documentId', element: <LazyRoute><WeaknessPage /></LazyRoute> },
        { path: 'weakness/detail/:id', element: <LazyRoute><WeaknessDetailPage /></LazyRoute> },

        { path: 'settings', element: <LazyRoute><SettingsPage /></LazyRoute> },
        { path: '*', element: <Navigate to='/' replace /> },
      ],
    },
  ]
}

export const router = isTauri
  ? createBrowserRouter([
      {
        path: '*',
        element: <LazyRoute><DesktopPage /></LazyRoute>,
      },
    ])
  : createBrowserRouter(createAppRoutes())
