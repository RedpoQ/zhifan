/**
 * Shape of the app's routes and navigation, in one place.
 *
 * Route *registration* still lives in `src/routes/index.tsx`; this module
 * describes how existing paths are read: which ones carry the current document,
 * what each one is called, which navigation entry they activate, and what the
 * primary navigation entries are (label + path + icon from one manifest).
 *
 * 一级导航、抽屉和命令面板复用同一分区定义。中央工作区沿用上次访问的分区。
 */
import { Book, Clock3, PencilLine, Settings, SquareCheck, type LucideIcon } from 'lucide-react'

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

/** 目标列表。 */
export const GOALS_PATH = '/goals'
/**
 * 目标详情深链的注册形状：`/goals/:goalId`。
 */
export const GOAL_DETAIL_PATH = '/goals/:goalId'
/**
 * 中央工作区。它是应用壳的常驻挂载点（`components/layout/WorkspaceArea`），
 * 不是一张独立页面：路由只登记路径、不渲染页面元素。
 */
export const WORKSPACE_PATH = '/learning'
/** 到期卡作答深链：`/review/due/<cardId>`。旧 `/review` 仍重定向到首页。 */
export const DUE_REVIEW_PATH_PREFIX = '/review/due/'

export function dueReviewPath(cardId: string): string {
  return `${DUE_REVIEW_PATH_PREFIX}${encodeURIComponent(cardId)}`
}

/** 资料库／资料导入入口。 */
export const UPLOAD_PATH = '/upload'
/**
 * 全屏教练的「现在」入口（W4）。
 *
 * 它不是新的工作台族：只读今天的事项并渲染 30 分钟计划，教练会话仍在右侧面板。
 */
export const COACH_NOW_PATH = '/coach/now'
/** 学习线程主入口 `/`（同时兼容 `/threads`）与工作台详情路径。 */
export const THREADS_PATH = '/threads'

export function studyThreadPath(threadId: string): string {
  return `${THREADS_PATH}/${encodeURIComponent(threadId)}`
}

/** 独立 Concept Map 视图：带 Focus Question 的只读候选地图。 */
export function studyThreadMapPath(threadId: string): string {
  return `${studyThreadPath(threadId)}/map`
}

/**
 * 学习线程工作台的线程 id；其余路径一律 `null`。
 *
 * 只有工作台这一条路径有入口投影（#1226）。`/threads` 列表页与
 * `/threads/:threadId/map` 是另外两个界面，它们不读工作台的那份数据，绑定它们
 * 只会让读取方等一份自己用不上的投影。
 */
export function studyThreadIdFromPath(pathname: string): string | null {
  const match = /^\/threads\/([^/?#]+)\/?$/.exec(pathname)
  if (!match) return null
  try {
    return decodeURIComponent(match[1])
  } catch {
    return match[1]
  }
}

/** 线程工作台直接落到「巩固测验」视图：`?tab=challenge` 是线程页认识的深链取值。 */
export function studyThreadQuizPath(threadId: string): string {
  return `${studyThreadPath(threadId)}?tab=challenge`
}

/** 首页续学直达指定未答题：视图仍是巩固测验，`item` 只改变初始定位（#949）。 */
export function studyThreadPracticeItemPath(threadId: string, itemId: string): string {
  const query = new URLSearchParams({ tab: 'challenge', item: itemId })
  return `${studyThreadPath(threadId)}?${query.toString()}`
}

/** 全部作答后的首页续学直达小结：视图仍是巩固测验，`summary=1` 只改变初始焦点（#949）。 */
export function studyThreadPracticeSummaryPath(threadId: string): string {
  const query = new URLSearchParams({ tab: 'challenge', summary: '1' })
  return `${studyThreadPath(threadId)}?${query.toString()}`
}

/**
 * 资料结构区间的正文路径：`/read/<documentId>?section=<锚点>`。
 *
 * 锚点就是大纲里已经显示的 `section.key`（标题路径可能带 `/` 与空格，所以放查询串、
 * 不占路径段）。资料还没有教学单元时也成立，阅读不以组织教学为前提（#387）。
 */
export function documentSectionReadingPath(documentId: string, sectionKey: string): string {
  const query = new URLSearchParams({ section: sectionKey })
  return `/read/${encodeURIComponent(documentId)}?${query.toString()}`
}

export type PrimaryNavId = 'threads' | 'materials' | 'practice' | 'notes'
export type NavId = PrimaryNavId | 'settings'

export type NavItem = {
  id: NavId
  label: string
  /** 规范化后的目标路径（不含资料上下文，上下文由页面自己解析）。 */
  to: string
  icon: LucideIcon
  /**
   * 同一分区的旧路由前缀：进入这些路径时该导航仍算当前分区。
   */
  legacyPrefixes?: readonly string[]
}

export type PrimaryNavItem = NavItem & { id: PrimaryNavId }

export const MATERIALS_PATH = '/materials'
export const PRACTICE_PATH = '/practice'

export const PRIMARY_NAV: readonly PrimaryNavItem[] = [
  { id: 'threads', label: '今天', to: '/', icon: Clock3, legacyPrefixes: ['/threads', '/review/due', COACH_NOW_PATH] },
  { id: 'materials', label: '资料', to: MATERIALS_PATH, icon: Book, legacyPrefixes: [UPLOAD_PATH, GOALS_PATH, '/analysis', '/read', '/reading'] },
  { id: 'practice', label: '练习', to: PRACTICE_PATH, icon: SquareCheck, legacyPrefixes: ['/recall', '/history', '/weakness', '/study'] },
  { id: 'notes', label: '笔记', to: '/notes', icon: PencilLine },
]

/** 设置是全局低频入口，固定在侧栏底部。 */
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
 * `/learning`（中央工作区）等没有固定归属的路由按设计返回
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

/**
 * Prefix → page title, first match wins.
 *
 * 重定向到 `/` 的旧路径（`/overview`、`/review`）**不在这里**：标题属于页面，
 * 页面不存在就不该继续显示旧导航口径的名字（Issue #159）。
 */
export const ROUTE_TITLES = [
  // 页面自己的 H1 是「现在」（`CoachNowPage`），标题与 H1 必须同一个词。
  { prefix: COACH_NOW_PATH, title: '现在' },
  { prefix: '/review/due/', title: '到期复习' },
  { prefix: '/threads/', title: '学习工作台' },
  { prefix: '/threads', title: '学习记录' },
  { prefix: '/goals', title: '目标' },
  { prefix: '/learning', title: '工作区' },
  { prefix: MATERIALS_PATH, title: '资料' },
  { prefix: PRACTICE_PATH, title: '练习' },
  { prefix: '/upload', title: '资料库' },
  { prefix: '/notes', title: '笔记' },
  { prefix: '/analysis', title: '学习地图' },
  { prefix: '/reading', title: '阅读' },
  { prefix: '/read/', title: '阅读' },
  { prefix: '/recall/', title: '主动回忆' },
  { prefix: '/history/', title: '资料学习历史' },
  { prefix: '/weakness', title: '弱点' },
  { prefix: '/settings', title: '设置' },
] as const

/** All desktop pages keep TopNav visible (including /study) so navigation and command palette remain reachable. */
export function hidesTopNav(pathname: string): boolean {
  void pathname
  return false
}

export function pageTitleForPath(pathname: string): string {
  if (pathname === '/') return '今日学习台'
  if (/^\/threads\/[^/]+\/map\/?$/.test(pathname)) return '概念地图'
  for (const route of ROUTE_TITLES) {
    if (pathname.startsWith(route.prefix)) return route.title
  }
  return '知返'
}

export function navLabelForId(id: NavId): string {
  const found =
    PRIMARY_NAV.find((item) => item.id === id) ??
    (SETTINGS_NAV.id === id ? SETTINGS_NAV : undefined)
  return found?.label ?? ''
}

export function isSettingsPath(pathname: string): boolean {
  return pathname.startsWith('/settings')
}

/**
 * 设置页的分类清单（S1 起：分类导航的唯一所有者）。
 *
 * 职责边界与 `PRIMARY_NAV` 一致：**名称、顺序、路径只在这里写一份**，
 * `SettingsNav`（左竖导航）与 `SettingsPage`（分区可见性）都读它，组件不再
 * 各自维护一份“设置里有哪些页”。
 *
 * `id` 是**内部 ID，且是对外深链的一部分**（`/settings?tab=settings-learning`、
 * `/settings#settings-learning`），所以只改 `label`、永不改 `id`：
 * - `settings-learning` 的显示名是「AI 与模型」；
 * - `settings-service` 的显示名是「运行与诊断」。
 * `AgentDock` 的「去设置」入口、旧书签与既有测试都依赖这些字符串不变。
 */
export const SETTINGS_SECTIONS = [
  { id: 'settings-appearance', label: '通用' },
  { id: 'settings-learning', label: 'AI 与模型' },
  { id: 'settings-data', label: '数据与备份' },
  { id: 'settings-service', label: '运行与诊断' },
  { id: 'settings-about', label: '关于' },
] as const

export type SettingsSectionId = (typeof SETTINGS_SECTIONS)[number]['id']

/** 没有 `?tab=` / `#id`（或都不是已知分类）时的落脚点：不猜。 */
export const DEFAULT_SETTINGS_SECTION: SettingsSectionId = 'settings-appearance'

export function isSettingsSectionId(value: string | null | undefined): value is SettingsSectionId {
  return SETTINGS_SECTIONS.some((section) => section.id === value)
}

/**
 * 分类的规范链接（导航唯一写入口）。
 *
 * 用查询参数而不是子路径：`/settings/ai` 这类子路径会与 `?tab=` 形成两套状态，
 * 而 `?tab=` 已经被 `AgentDock` 的「去设置」和旧深链占用。
 */
export function settingsSectionHref(id: SettingsSectionId): string {
  return `/settings?tab=${id}`
}

/**
 * 从 URL 读活动分类：`?tab=` 优先，`#id` 是深链兜底，都不是就回默认。
 *
 * 两种写法共用同一个判定，所以深链、导航高亮与分区可见性不会算出不同结论。
 */
export function resolveSettingsSection(
  search: { get(name: string): string | null },
  hash: string,
): SettingsSectionId {
  const fromQuery = search.get('tab')
  if (isSettingsSectionId(fromQuery)) return fromQuery
  const fromHash = hash.startsWith('#') ? hash.slice(1) : hash
  return isSettingsSectionId(fromHash) ? fromHash : DEFAULT_SETTINGS_SECTION
}
