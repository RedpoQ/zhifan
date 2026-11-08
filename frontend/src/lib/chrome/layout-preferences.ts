/**
 * 外壳布局偏好（纯 UI 层）。
 *
 * 这里只拥有「用户把外壳摆成什么样」：左栏宽度与开合、右 Agent 面板宽度与开合。
 * 它**不**读后端、不碰 `lib/workspace/**`、不保存任何内容状态（标签、草稿、
 * 滚动位置）。因此可以整体重置，也可以在刷新后恢复，而不会影响业务数据。
 *
 * 存储位置是 `localStorage` 的独立命名空间（{@link CHROME_LAYOUT_STORAGE_KEY}），
 * 与内容状态分开存放；隐私模式或配额不足时退化为本次会话内的偏好，不抛错。
 */

import { useSyncExternalStore } from 'react'

/** 侧栏展开后的宽度范围（px）。收起的图标栏另算，不在此范围。 */
export const SIDEBAR_MIN_WIDTH = 160
export const SIDEBAR_MAX_WIDTH = 360
export const SIDEBAR_DEFAULT_WIDTH = 240

/** 右 Agent 面板宽度范围（px）。可用宽度不足时由布局压缩栏位，见 `AppShell`。 */
export const AGENT_MIN_WIDTH = 260
export const AGENT_MAX_WIDTH = 560
export const AGENT_DEFAULT_WIDTH = 384

/** 方向键微调步长（px）。 */
export const RESIZE_STEP = 16

export const CHROME_LAYOUT_STORAGE_KEY = 'zhifan.chrome.layout:v1'

export type ChromeLayout = {
  /** 左栏展开宽度（px）。 */
  sidebarWidth: number
  /** 左栏是否收成图标栏。 */
  sidebarCollapsed: boolean
  /** 右 Agent 面板宽度（px）。 */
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

export function clampWidth(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min
  return Math.min(Math.max(Math.round(value), min), max)
}

export function clampSidebarWidth(value: number): number {
  return clampWidth(value, SIDEBAR_MIN_WIDTH, SIDEBAR_MAX_WIDTH)
}

export function clampAgentWidth(value: number): number {
  return clampWidth(value, AGENT_MIN_WIDTH, AGENT_MAX_WIDTH)
}

function readNumber(value: unknown, fallback: number, clamp: (input: number) => number): number {
  return typeof value === 'number' && Number.isFinite(value) ? clamp(value) : fallback
}

/**
 * 把存下来的 JSON 收敛成完整偏好：缺字段用默认值，越界值按范围收敛，
 * 手改出来的坏值不影响启动。
 */
export function sanitizeChromeLayout(raw: unknown): ChromeLayout {
  const source = typeof raw === 'object' && raw !== null ? (raw as Record<string, unknown>) : {}
  return {
    sidebarWidth: readNumber(source.sidebarWidth, SIDEBAR_DEFAULT_WIDTH, clampSidebarWidth),
    sidebarCollapsed: source.sidebarCollapsed === true,
    agentWidth: readNumber(source.agentWidth, AGENT_DEFAULT_WIDTH, clampAgentWidth),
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

function emit() {
  for (const listener of listeners) listener()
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
  const next = { ...getChromeLayout(), ...patch }
  if (
    next.sidebarWidth === state?.sidebarWidth &&
    next.sidebarCollapsed === state?.sidebarCollapsed &&
    next.agentWidth === state?.agentWidth &&
    next.agentOpen === state?.agentOpen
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
  update({ sidebarWidth: SIDEBAR_DEFAULT_WIDTH })
}

export function setSidebarCollapsed(collapsed: boolean) {
  update({ sidebarCollapsed: collapsed })
}

export function toggleSidebar() {
  update({ sidebarCollapsed: !getChromeLayout().sidebarCollapsed })
}

export function setAgentWidth(width: number) {
  update({ agentWidth: clampAgentWidth(width) })
}

export function resetAgentWidth() {
  update({ agentWidth: AGENT_DEFAULT_WIDTH })
}

export function setAgentOpen(open: boolean) {
  update({ agentOpen: open })
}

/** 重置所有外壳布局偏好（含 localStorage 命名空间），内容状态不受影响。 */
export function resetChromeLayout() {
  state = { ...DEFAULT_CHROME_LAYOUT }
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.removeItem(CHROME_LAYOUT_STORAGE_KEY)
    } catch {
      // 清不掉也只是偏好残留，不影响布局。
    }
  }
  emit()
}

export function useChromeLayout(): ChromeLayout {
  return useSyncExternalStore(subscribeChromeLayout, getChromeLayout, getChromeLayout)
}
