/**
 * Shape of the app's routes and navigation, in one place.
 *
 * Route *registration* still lives in `src/routes/index.tsx`; this module
 * describes how existing paths are read: which ones carry the current document,
 * what each one is called, which navigation entry they activate, and what the
 * primary navigation entries are (label + path + icon from one manifest).
 *
 * 冻结的四入口（概览／目标／复习／笔记）与设置都由 {@link PRIMARY_NAV} /
 * {@link SETTINGS_NAV} 提供，Sidebar、MobileNavigation、TopNav 都从这里读，
 * 不在组件里各写一份名称或路径。**不新增**「学习」「内容库」「OpenUI」一级导航。
 *
 * 中央工作区 `/learning` 与旧路由（`/analysis`、`/read`、`/reading`、`/recall`、
 * `/history`、`/study`、`/upload`）继续可达，但**不归属任何一级分区**：它们由
 * `lib/chrome/nav-selection.ts` 的 sticky 规则点亮最后访问过的分区，而不是被
 * 硬说成某个分区的子页。旧复习队列 `/weakness` 仍显式归属“复习”。
 */

import {
  LayoutDashboard,
  NotebookPen,
  RotateCcw,
  Settings,
  Target,
  type LucideIcon,
} from 'lucide-react'

/**
 * Paths whose first segment after the prefix is the current document id.
 * The order is the match order used by `extractDocumentId`.
 */
export const DOCUMENT_ID_ROUTE_PREFIXES = [
  '/analysis/',
  '/study/',
  '/read/',
  '/reading/',
  '/recall/',
  '/history/',
  '/weakness/document/',
] as const

/** Carries the document id in router state instead of the path. */
export const WEAKNESS_DETAIL_ROUTE = '/weakness/detail/'

/** 概览页（F0）。旧首页 `/` 曾直接是资料中心，现在资料中心在 `/upload`。 */
export const OVERVIEW_PATH = '/'
/** 目标列表（一级入口「目标」）。 */
export const GOALS_PATH = '/goals'
/**
 * 目标详情深链的注册形状：`/goals/:goalId`。
 *
 * 它**不是**第五个一级导航项：身份只来自 URL 里的 `goalId`，而导航高亮与
 * 标题仍归「目标」——`primaryNavIdForPath('/goals/x')` 走 `to: '/goals'` 的
 * 前缀匹配，`pageTitleForPath` 也命中 `ROUTE_TITLES` 里的 `/goals`。
 */
export const GOAL_DETAIL_PATH = '/goals/:goalId'
/** 中央工作区：常驻在应用壳里，只有这个路径显示它。 */
export const WORKSPACE_PATH = '/learning'
/** 资料中心／资料导入入口（旧链接 `/upload` 继续可用）。 */
export const UPLOAD_PATH = '/upload'

export type PrimaryNavId = 'overview' | 'goals' | 'review' | 'notes'
export type NavId = PrimaryNavId | 'settings'

export type NavItem = {
  id: NavId
  label: string
  /** 规范化后的目标路径（不含资料上下文，上下文由页面自己解析）。 */
  to: string
  icon: LucideIcon
  /**
   * 同一分区的旧路由前缀：进入这些路径时该导航仍算当前分区。
   * `to` 本身始终参与匹配，不需要重复写在这里。
   */
  legacyPrefixes?: readonly string[]
}

/** 一级导航项：`to` 是该模块的首页/列表（“回到模块首页”的目标）。 */
export type PrimaryNavItem = NavItem & { id: PrimaryNavId }

/**
 * 四个一级导航，顺序即显示顺序（概览、笔记、目标、复习），与
 * `docs/UX_BASELINE.md` §「一级导航：四项」一致：先记录（笔记），再计划（目标），
 * 最后回到复习。
 *
 * `legacyPrefixes` 只写**明确归属**该分区的旧路由（旧复习队列属于“复习”）；
 * 资料、阅读、回忆、兼容工作台等旧路由刻意留空，交给 sticky 规则。
 */
export const PRIMARY_NAV: readonly PrimaryNavItem[] = [
  { id: 'overview', label: '概览', to: OVERVIEW_PATH, icon: LayoutDashboard },
  { id: 'notes', label: '笔记', to: '/notes', icon: NotebookPen },
  { id: 'goals', label: '目标', to: GOALS_PATH, icon: Target },
  { id: 'review', label: '复习', to: '/review', icon: RotateCcw, legacyPrefixes: ['/weakness'] },
]

/** 设置是全局低频入口，固定在侧栏底部，不属于一级导航。 */
export const SETTINGS_NAV: NavItem = { id: 'settings', label: '设置', to: '/settings', icon: Settings }

function matchesPrefix(pathname: string, prefix: string): boolean {
  if (prefix === '/') return pathname === '/'
  return pathname === prefix || pathname.startsWith(`${prefix}/`)
}

/** 当前路径是否属于该导航项（含显式归属的旧路由）。 */
export function isNavItemActive(item: NavItem, pathname: string): boolean {
  if (matchesPrefix(pathname, item.to)) return true
  return (item.legacyPrefixes ?? []).some((prefix) => matchesPrefix(pathname, prefix))
}

/**
 * 路径直接归属的一级分区；不归属任何分区时返回 `null`。
 *
 * `/learning`（中央工作区）与资料/阅读/回忆/兼容工作台等旧路由按设计返回
 * `null`——它们的导航高亮由 sticky 规则决定，见 `lib/chrome/nav-selection.ts`。
 */
export function primaryNavIdForPath(pathname: string): PrimaryNavId | null {
  for (const item of PRIMARY_NAV) {
    if (isNavItemActive(item, pathname)) return item.id
  }
  return null
}

/** 当前路径是否渲染中央工作区（只有 `/learning` 精确匹配）。 */
export function isWorkspacePath(pathname: string): boolean {
  return pathname === WORKSPACE_PATH
}

/** 目标详情的路径：`/goals/<encoded id>`。列表与详情共用一个分区。 */
export function goalDetailPath(goalId: string): string {
  return `${GOALS_PATH}/${encodeURIComponent(goalId)}`
}

/**
 * 从路径里读回目标 id；不是 `/goals/:goalId` 形状时返回 `null`。
 *
 * 目标身份只来自这里（URL），不来自列表下标或名称。
 */
export function goalIdFromPath(pathname: string): string | null {
  if (!pathname.startsWith(`${GOALS_PATH}/`)) return null
  const raw = pathname.slice(GOALS_PATH.length + 1)
  // 只接受单段 id：`/goals/a/b` 不是详情路径。
  if (!raw || raw.includes('/')) return null
  try {
    return decodeURIComponent(raw)
  } catch {
    return raw
  }
}

/** 概览是 `/`；标题与侧栏激活都以它为准，而不是“路径为空”。 */
export function isOverviewPath(pathname: string): boolean {
  return pathname === OVERVIEW_PATH
}

/** Prefix → page title, first match wins. */
export const ROUTE_TITLES = [
  { prefix: '/goals', title: '目标' },
  { prefix: '/learning', title: '工作区' },
  { prefix: '/upload', title: '资料中心' },
  { prefix: '/notes', title: '笔记' },
  { prefix: '/review', title: '复习' },
  { prefix: '/analysis', title: '学习地图' },
  { prefix: '/reading', title: '阅读' },
  { prefix: '/read/', title: '阅读' },
  { prefix: '/recall/', title: '主动回忆' },
  { prefix: '/history/', title: '本资料学习历史' },
  { prefix: '/weakness', title: '旧复习队列' },
  { prefix: '/settings', title: '设置' },
] as const

export function isHomePath(pathname: string): boolean {
  return pathname === OVERVIEW_PATH
}

/** The study workbench renders its own header, so the top bar is hidden there. */
export function hidesTopNav(pathname: string): boolean {
  return pathname === '/study' || pathname.startsWith('/study/')
}

export function pageTitleForPath(pathname: string): string {
  if (isOverviewPath(pathname)) return '概览'
  for (const route of ROUTE_TITLES) {
    if (pathname.startsWith(route.prefix)) return route.title
  }
  return '知返'
}

/** 旧路由 `/analysis`、`/read`、`/recall` 仍然属于学习地图分区。 */
const LEARNING_MAP_SEGMENTS = ['analysis', 'read', 'recall'] as const

const LEARNING_MAP_PATTERN = new RegExp(`^/(${LEARNING_MAP_SEGMENTS.join('|')})(/|$)`)

export function isLearningMapPath(pathname: string): boolean {
  return LEARNING_MAP_PATTERN.test(pathname)
}

export function isDocumentHistoryPath(pathname: string): boolean {
  return pathname.startsWith('/history/')
}

export function isSettingsPath(pathname: string): boolean {
  return pathname.startsWith('/settings')
}
