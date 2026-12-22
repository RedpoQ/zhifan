import { Navigate, type RouteObject } from 'react-router-dom'

import { AppShell } from '@/components/layout/AppShell'
import { GoalsPage } from '@/pages/GoalsPage'
import { NotesPage } from '@/pages/NotesPage'
import { ReadingMapAliasPage } from '@/pages/ReadingMapAliasPage'
import { ReadingPage } from '@/pages/ReadingPage'
import { SectionReadingPage } from '@/pages/SectionReadingPage'
import { DueReviewPage } from '@/pages/DueReviewPage'
import { TodayDeskPage } from '@/pages/TodayDeskPage'
import { CoachNowPage } from '@/pages/CoachNowPage'
import { MaterialsPage, PracticePage } from '@/pages/StudyCollections'
import { UploadPage } from '@/pages/UploadPage'
import {
  AnalysisPage,
  ConceptMapPage,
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

/**
 * 路由表。
 *
 * 当前 IA：`/`（今日学习台）、`/goals`、`/goals/:goalId`（目标详情深链）、`/notes`、
 * `/learning`（中央工作区，见下）、`/settings`；资料导入在 `/upload`。
 *
 * 旧路由处置（Issue #159；产品裁决 2026-11-29、2026-12-05）：
 * - `/overview`、`/review`、`/read`、`/reading`、`/recall`、`/history` 这 6 条**裸别名已删除**：
 *   它们没有页面内入口、只服务老书签，产品负责人 2026-12-05 裁决直接删除、不做重定向保留。
 *   现在由表尾的 `*` 兜底 replace 回 `/`，与未知路径同一条落点。
 * - `/analysis` 保留：它是学习地图入口。
 * - `/learning` 保留：它是中央工作区在应用壳里的唯一显示路径
 *   （`AppShell` 按 `isWorkspacePath` 显示常驻的工作区）。它不渲染页面元素，
 *   空壳页文件已删；重定向到 `/` 会让工作区与「在工作区打开」类入口全部失效。
 *
 * 带资料/单元/卡片上下文的深链仍注册自己的页面：`/read/:documentId*`、`/reading/:documentId*`、
 * `/recall/:documentId/:unitId`、`/history/:documentId*`、`/review/due/:cardId`、`/study*`、
 * `/weakness*`、`/analysis/:documentId`、`/threads/:threadId`、`/goals/:goalId`。
 * 逐条处置见 `docs/DECISIONS.md` 2026-12-04「旧路由处置表（#159 收口）」。
 */
export function createAppRoutes(): RouteObject[] {
  return [
    {
      path: '/',
      element: <AppShell />,
      children: [
        { index: true, element: <TodayDeskPage /> },
        { path: 'materials', element: <MaterialsPage /> },
        { path: 'practice', element: <PracticePage /> },
        { path: 'goals', element: <GoalsPage /> },
        // 目标详情深链：身份只来自 URL 的 goalId（不是第五个导航项）。
        { path: 'goals/:goalId', element: <GoalsPage /> },
        // 中央工作区不在路由里渲染页面：`AppShell` 按路径常驻挂载 `WorkspaceArea`。
        // 这条记录只声明路径（`WORKSPACE_PATH`）属于应用壳，而不是未知路径。
        { path: 'learning' },
        { path: 'notes', element: <NotesPage /> },
        // 今日学习台到期卡深链：cardId 来自服务端只读队列。
        { path: 'review/due/:cardId', element: <LazyRoute><DueReviewPage /></LazyRoute> },
        { path: 'threads', element: <LazyRoute><StudyThreadsEntryPage /></LazyRoute> },
        { path: 'threads/:threadId/map', element: <LazyRoute><ConceptMapPage /></LazyRoute> },
        { path: 'threads/:threadId', element: <LazyRoute><StudyThreadPage /></LazyRoute> },
        { path: 'upload', element: <UploadPage /> },
        // 全屏教练的「现在」：只读今日事项 + 30 分钟计划，状态仍归各领域所有者。
        { path: 'coach/now', element: <CoachNowPage /> },

        // 旧资料与学习链接。`/analysis` 保留为学习地图入口。
        { path: 'analysis', element: <LazyRoute><AnalysisPage /></LazyRoute> },
        { path: 'analysis/:documentId', element: <LazyRoute><AnalysisPage /></LazyRoute> },
        // 资料自己那一段的正文：锚点来自大纲，不要求先组织教学（#387）。
        { path: 'read/:documentId', element: <SectionReadingPage /> },
        { path: 'read/:documentId/:unitId', element: <ReadingPage /> },
        { path: 'reading/:documentId', element: <ReadingMapAliasPage /> },
        { path: 'reading/:documentId/:unitId', element: <ReadingPage /> },
        // 回忆与历史只有带上下文的深链：裸 `/recall`、`/history` 没有主体，已随裸别名删除。
        { path: 'recall/:documentId/:unitId', element: <LazyRoute><RecallPage /></LazyRoute> },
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
