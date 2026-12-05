import { createBrowserRouter, Navigate, type RouteObject } from 'react-router-dom'

import { AppShell } from '@/components/layout/AppShell'
import { GoalsPage } from '@/pages/GoalsPage'
import { NotesPage } from '@/pages/NotesPage'
import { ReadingMapAliasPage } from '@/pages/ReadingMapAliasPage'
import { ReadingPage } from '@/pages/ReadingPage'
import { SectionReadingPage } from '@/pages/SectionReadingPage'
import { DueReviewPage } from '@/pages/DueReviewPage'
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
 * 当前 IA：`/`（今日学习台）、`/goals`、`/goals/:goalId`（目标详情深链）、`/notes`、
 * `/learning`（中央工作区，见下）、`/settings`；资料导入在 `/upload`。
 *
 * 旧路由处置（Issue #159，产品裁决 2026-11-29）：
 * - `/overview`、`/review` 在**路由层**重定向到 `/`：单帧内完成替换，不靠组件内
 *   `useEffect` 跳转（那会先闪一帧空白页）；对应页面已删除，标题也不再登记。
 * - `/analysis` 保留：它是学习地图入口。
 * - `/learning` 保留：它是中央工作区在应用壳里的唯一显示路径
 *   （`AppShell` 按 `isWorkspacePath` 显示常驻的工作区）。它不渲染页面元素，
 *   空壳页文件已删；重定向到 `/` 会让工作区与「在工作区打开」类入口全部失效。
 *
 * 其余旧链接的逐条处置写在 `docs/DECISIONS.md` 2026-12-04「旧路由处置表（#159 收口）」：
 * - 不带主体的旧入口在**路由层**重定向：`/read`、`/reading` → `/analysis`（去学习地图选资料）、
 *   `/history` → `/upload`、`/recall` → `/`；
 * - 带资料/单元上下文的深链仍注册自己的页面：`/read/:documentId*`、`/reading/:documentId*`、
 *   `/recall/:documentId/:unitId`、`/history/:documentId*`、`/study*`、`/weakness*`；
 * - 未知路径回落到首页，与旧行为一致；没有任何旧链接会 404。
 */
export function createAppRoutes(): RouteObject[] {
  return [
    {
      path: '/',
      element: <AppShell />,
      children: [
        { index: true, element: <TodayDeskPage /> },
        // 旧概览页已下线：页面内容已由今日学习台覆盖。
        { path: 'overview', element: <Navigate to='/' replace /> },
        { path: 'goals', element: <GoalsPage /> },
        // 目标详情深链：身份只来自 URL 的 goalId（不是第五个导航项）。
        { path: 'goals/:goalId', element: <GoalsPage /> },
        // 中央工作区不在路由里渲染页面：`AppShell` 按路径常驻挂载 `WorkspaceArea`。
        // 这条记录只声明路径（`WORKSPACE_PATH`）属于应用壳，而不是未知路径。
        { path: 'learning' },
        { path: 'notes', element: <NotesPage /> },
        // 旧复习页已下线：今日复查在首页，会话在工作区标签里打开。
        { path: 'review', element: <Navigate to='/' replace /> },
        // 今日学习台到期卡深链：cardId 来自服务端只读队列。
        { path: 'review/due/:cardId', element: <LazyRoute><DueReviewPage /></LazyRoute> },
        { path: 'threads', element: <LazyRoute><StudyThreadsEntryPage /></LazyRoute> },
        { path: 'threads/:threadId', element: <LazyRoute><StudyThreadPage /></LazyRoute> },
        { path: 'upload', element: <UploadPage /> },

        // 旧资料与学习链接。`/analysis` 保留为学习地图入口。
        { path: 'analysis', element: <LazyRoute><AnalysisPage /></LazyRoute> },
        { path: 'analysis/:documentId', element: <LazyRoute><AnalysisPage /></LazyRoute> },
        { path: 'read', element: <Navigate to='/analysis' replace /> },
        // 资料自己那一段的正文：锚点来自大纲，不要求先组织教学（#387）。
        { path: 'read/:documentId', element: <SectionReadingPage /> },
        { path: 'read/:documentId/:unitId', element: <ReadingPage /> },
        { path: 'reading', element: <Navigate to='/analysis' replace /> },
        { path: 'reading/:documentId', element: <ReadingMapAliasPage /> },
        { path: 'reading/:documentId/:unitId', element: <ReadingPage /> },
        // 主动回忆的落脚点也是首页（复习页已下线，不再多一跳）。
        { path: 'recall', element: <Navigate to='/' replace /> },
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
