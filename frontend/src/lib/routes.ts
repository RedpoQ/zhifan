/**
 * Shape of the app's routes, in one place.
 *
 * Route *registration* still lives in `src/routes/index.tsx`; this module only
 * describes how existing paths are read: which ones carry the current document,
 * what each one is called, and which navigation entry they activate. Adding a
 * route should not require hunting for prefixes in components.
 */

/**
 * Paths whose first segment after the prefix is the current document id.
 * The order is the match order used by `extractDocumentId`.
 */
export const DOCUMENT_ID_ROUTE_PREFIXES = [
  '/analysis/',
  '/study/',
  '/read/',
  '/recall/',
  '/history/',
  '/weakness/document/',
] as const

/** Carries the document id in router state instead of the path. */
export const WEAKNESS_DETAIL_ROUTE = '/weakness/detail/'

/** Route segments that the navigation treats as "learning map". */
const LEARNING_MAP_SEGMENTS = ['analysis', 'read', 'recall'] as const

const LEARNING_MAP_PATTERN = new RegExp(`^/(${LEARNING_MAP_SEGMENTS.join('|')})(/|$)`)

/** Prefix → page title, first match wins. */
export const ROUTE_TITLES = [
  { prefix: '/analysis', title: '学习地图' },
  { prefix: '/read/', title: '阅读' },
  { prefix: '/recall/', title: '主动回忆' },
  { prefix: '/history/', title: '本资料学习历史' },
  { prefix: '/weakness', title: '旧复习队列' },
  { prefix: '/settings', title: '设置' },
] as const

export function isHomePath(pathname: string): boolean {
  return pathname === '/'
}

/** The study workbench renders its own header, so the top bar is hidden there. */
export function hidesTopNav(pathname: string): boolean {
  return pathname === '/study' || pathname.startsWith('/study/')
}

export function pageTitleForPath(pathname: string): string {
  if (isHomePath(pathname)) return '资料中心'
  for (const route of ROUTE_TITLES) {
    if (pathname.startsWith(route.prefix)) return route.title
  }
  return '知返'
}

/** "学习地图" stays active on the analysis, reading and recall routes. */
export function isLearningMapPath(pathname: string): boolean {
  return LEARNING_MAP_PATTERN.test(pathname)
}

export function isDocumentHistoryPath(pathname: string): boolean {
  return pathname.startsWith('/history/')
}

export function isSettingsPath(pathname: string): boolean {
  return pathname.startsWith('/settings')
}
