/**
 * 外壳布局偏好（纯 UI 层）。
 *
 * 这里只拥有「用户把外壳摆成什么样」：左栏与右 Agent 面板的**宽度（px）**与开合。
 * 它**不**读后端、不碰 `lib/workspace/**`、不保存任何内容状态（标签、草稿、
 * 滚动位置）。因此可以整体重置，也可以在刷新后恢复，而不会影响业务数据。
 *
 * 存储位置是 `localStorage` 的独立命名空间（{@link CHROME_LAYOUT_STORAGE_KEY}），
 * 与内容状态分开存放；隐私模式或配额不足时退化为本次会话内的偏好，不抛错。
 *
 * 宽度语义（2026-11-13 布局 P0）：存的是 **px**，不是比例。侧栏是工具面板，
 * 宽度由内容决定，跟窗口大小无关；窗口变宽时多出来的宽度归中央工作区
 * （机制对齐 Obsidian 的 sidedock，见 `lib/chrome/shell-layout.ts`）。
 * 拖动期间**不写这里**：`AppShell` 直接改 CSS 变量，松手才提交一次。
 *
 * 迁移分两层，都是**安全**的：
 * - 这一段之前的 v1 存储是比例（`sidebarRatio` / `agentRatio`），按
 *   {@link SHELL_REFERENCE_WIDTH} 换算成 px 继续用；
 * - 更早的 py 版存储是 px（`sidebarWidth` / `agentWidth`），语义与现在相同，直接用；
 * - 坏数据（字符串、NaN、越界）回退默认值或夹到合法区间，不影响启动。
 */

import { useSyncExternalStore } from 'react'

import {
  SHELL_EXPANDED_MIN_WIDTHS,
  SHELL_MAX_WIDTHS,
  SHELL_MIN_WIDTHS,
  SHELL_REFERENCE_WIDTH,
  SHELL_RESIZER_WIDTH,
} from '@/lib/chrome/shell-layout'

/** 侧栏展开宽度默认值（px）：够放下「知返 / 个人主动学习工作台」与四个入口。 */
export const SIDEBAR_DEFAULT_WIDTH = 220
/** Agent 面板默认宽度（px）：与旧 1440 宽下 0.75 比例（约 320px）一致。 */
export const AGENT_DEFAULT_WIDTH = 320

/** 方向键微调步长（比例，约等于 1440 宽下的 14px）。 */
export const RESIZE_STEP = 0.01

export const CHROME_LAYOUT_STORAGE_KEY = 'zhifan.chrome.layout:v1'

export type ChromeLayout = {
  /** 左栏展开时的宽度（px）。折叠时不改这个值，展开时回到它。 */
  sidebarWidth: number
  /** 左栏是否收成 48px 图标轨（入口、图标、顺序、路由都保留）。 */
  sidebarCollapsed: boolean
  /** Agent 面板展开时的宽度（px）；关闭时不改它。 */
  agentWidth: number
  /** Agent 面板是否打开；跨模块与刷新保持一致。 */
  agentOpen: boolean
}

export const DEFAULT_CHROME_LAYOUT: ChromeLayout = {
  sidebarWidth: SIDEBAR_DEFAULT_WIDTH,
  sidebarCollapsed: false,
  agentWidth: AGENT_DEFAULT_WIDTH,
  agentOpen: false,
}

export function clampSidebarWidth(width: number): number {
  return clampWidth(width, SHELL_EXPANDED_MIN_WIDTHS.sidebar, SHELL_MAX_WIDTHS.sidebar)
}

export function clampAgentWidth(width: number): number {
  return clampWidth(width, SHELL_MIN_WIDTHS.agent, SHELL_MAX_WIDTHS.agent)
}

function clampWidth(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min
  return Math.min(Math.max(value, min), max)
}

function readWidth(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

/** 旧比例 → px。`ratio` 是占整壳（已扣分隔线）的比例，按参考宽换算。 */
function widthFromSidebarRatio(ratio: number | null): number | null {
  return ratio === null ? null : clampSidebarWidth(ratio * SHELL_REFERENCE_WIDTH)
}

/**
 * 旧 Agent 比例 → px。旧比例是「中央在第二层里的份额」，所以先按参考宽算出
 * 第二层跨度（整壳 - 两条分隔线 - 侧栏），再取它的另一半。
 */
function widthFromAgentRatio(ratio: number | null, sidebarWidth: number): number | null {
  if (ratio === null) return null
  const second = SHELL_REFERENCE_WIDTH - SHELL_RESIZER_WIDTH * 2 - sidebarWidth
  if (!(second > 0)) return null
  return clampAgentWidth((1 - ratio) * second)
}

/**
 * 把存下来的 JSON 收敛成完整偏好：缺字段用默认值，越界值按范围收敛，
 * 手改出来的坏值不影响启动。优先级：新 px 字段 > v1 比例字段 > 默认值；
 * 不认识的字段忽略。
 */
export function sanitizeChromeLayout(raw: unknown): ChromeLayout {
  const source = typeof raw === 'object' && raw !== null ? (raw as Record<string, unknown>) : {}

  const sidebarPx = readWidth(source.sidebarWidth)
  const sidebarRatio = readWidth(source.sidebarRatio)
  const sidebarWidth =
    (sidebarPx === null ? null : clampSidebarWidth(sidebarPx)) ??
    widthFromSidebarRatio(sidebarRatio === null ? null : sidebarRatio) ??
    SIDEBAR_DEFAULT_WIDTH

  const agentPx = readWidth(source.agentWidth)
  const agentRatio = readWidth(source.agentRatio)
  const agentWidth =
    (agentPx === null ? null : clampAgentWidth(agentPx)) ??
    widthFromAgentRatio(agentRatio === null ? null : agentRatio, sidebarWidth) ??
    AGENT_DEFAULT_WIDTH

  return {
    sidebarWidth,
    sidebarCollapsed: source.sidebarCollapsed === true,
    agentWidth,
    agentOpen: source.agentOpen === true,
  }
}

function readStoredLayout(): ChromeLayout {
  if (typeof window === 'undefined') return { ...DEFAULT_CHROME_LAYOUT }
  try {
    const raw = window.localStorage.getItem(CHROME_LAYOUT_STORAGE_KEY)
    return raw === null ? { ...DEFAULT_CHROME_LAYOUT } : sanitizeChromeLayout(JSON.parse(raw))
  } catch {
    return { ...DEFAULT_CHROME_LAYOUT }
  }
}

let state: ChromeLayout | null = null
const listeners = new Set<() => void>()
let agentFocusSeq = 0
const focusListeners = new Set<() => void>()

function emit() {
  for (const listener of listeners) listener()
}

function emitFocus() {
  for (const listener of focusListeners) listener()
}

function persist(next: ChromeLayout) {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(CHROME_LAYOUT_STORAGE_KEY, JSON.stringify(next))
  } catch {
    // 隐私模式/配额不足：偏好只在本次会话内有效，不影响布局本身。
  }
}

/** 当前偏好快照（首次调用时才读 localStorage）。 */
export function getChromeLayout(): ChromeLayout {
  state ??= readStoredLayout()
  return state
}

export function subscribeChromeLayout(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

function update(patch: Partial<ChromeLayout>) {
  const current = getChromeLayout()
  const next = { ...current, ...patch }
  if (
    next.sidebarWidth === current.sidebarWidth &&
    next.sidebarCollapsed === current.sidebarCollapsed &&
    next.agentWidth === current.agentWidth &&
    next.agentOpen === current.agentOpen
  ) {
    return
  }
  state = next
  persist(next)
  emit()
}

export function setSidebarWidth(width: number) {
  update({ sidebarWidth: clampSidebarWidth(width) })
}

export function resetSidebarWidth() {
  update({ sidebarWidth: SIDEBAR_DEFAULT_WIDTH, sidebarCollapsed: false })
}

export function setSidebarCollapsed(collapsed: boolean) {
  update({ sidebarCollapsed: collapsed })
}

export function setAgentWidth(width: number) {
  update({ agentWidth: clampAgentWidth(width) })
}

export function resetAgentWidth() {
  update({ agentWidth: AGENT_DEFAULT_WIDTH, agentOpen: true })
}

export function setAgentOpen(open: boolean) {
  update({ agentOpen: open })
}

/** 显式请求将焦点移入已展开的 Agent 面板输入区或引导动作。 */
export function requestAgentFocus() {
  agentFocusSeq += 1
  emitFocus()
}

/** 展开 Agent 面板（若已展开则保持）并请求将焦点移入面板内部。 */
export function openAgentAndFocus() {
  setAgentOpen(true)
  requestAgentFocus()
}

function subscribeAgentFocus(listener: () => void): () => void {
  focusListeners.add(listener)
  return () => {
    focusListeners.delete(listener)
  }
}

function getAgentFocusSeq(): number {
  return agentFocusSeq
}

export function useAgentFocusSeq(): number {
  return useSyncExternalStore(subscribeAgentFocus, getAgentFocusSeq, getAgentFocusSeq)
}

/** 重置所有外壳布局偏好（含 localStorage 命名空间），内容状态不受影响。 */
export function resetChromeLayout() {
  state = { ...DEFAULT_CHROME_LAYOUT }
  agentFocusSeq = 0
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.removeItem(CHROME_LAYOUT_STORAGE_KEY)
    } catch {
      // 清不掉也只是偏好残留，不影响布局。
    }
  }
  emit()
  emitFocus()
}

export function useChromeLayout(): ChromeLayout {
  return useSyncExternalStore(subscribeChromeLayout, getChromeLayout, getChromeLayout)
}
