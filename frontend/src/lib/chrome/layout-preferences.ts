/**
 * 外壳布局偏好（纯 UI 层）。
 *
 * 这里只拥有「用户把外壳摆成什么样」：左栏与右 Agent 面板的**比例**与开合。
 * 它**不**读后端、不碰 `lib/workspace/**`、不保存任何内容状态（标签、草稿、
 * 滚动位置）。因此可以整体重置，也可以在刷新后恢复，而不会影响业务数据。
 *
 * 存储位置是 `localStorage` 的独立命名空间（{@link CHROME_LAYOUT_STORAGE_KEY}），
 * 与内容状态分开存放；隐私模式或配额不足时退化为本次会话内的偏好，不抛错。
 *
 * 宽度语义（2026-11-09 外壳切片）：存的是 **0–1 的比例**，不是像素。像素只在
 * 渲染时由 flex-grow + 最小宽度算出，所以窗口改变大小时三栏按比例跟随，也不再
 * 有 260/480 这类硬上限。比例与折叠的换算在 `lib/chrome/shell-layout.ts`。
 *
 * 迁移：同一个命名空间里可能还留着旧的 `sidebarWidth` / `agentWidth`（px）。
 * 读到它们时按 {@link SHELL_REFERENCE_WIDTH} 换算成比例继续使用，不清空用户设置。
 */

import { useSyncExternalStore } from 'react'

import {
  SHELL_REFERENCE_WIDTH,
  clampMainRatio,
  clampSidebarRatio,
} from '@/lib/chrome/shell-layout'

/** 侧栏比例（R1）默认值：约等于 1440 宽下的 172px。 */
export const SIDEBAR_DEFAULT_RATIO = 0.12
/** 中央在「中央 + Agent」一层里占的比例默认值：约等于 1440 宽下的 320px Agent。 */
export const AGENT_DEFAULT_RATIO = 0.75

/** 方向键微调步长（比例，约等于 1440 宽下的 14px）。 */
export const RESIZE_STEP = 0.01

export const CHROME_LAYOUT_STORAGE_KEY = 'zhifan.chrome.layout:v1'

export type ChromeLayout = {
  /** R1：左栏占整个外壳的比例（0–1）。折叠时不改这个值，展开时回到它。 */
  sidebarRatio: number
  /** 左栏是否收成图标栏（= 比例 0）。 */
  sidebarCollapsed: boolean
  /** R2：中央在「中央 + Agent」一层里的比例（0–1）；Agent 关闭时不改它。 */
  agentRatio: number
  /** Agent 面板是否打开；跨模块与刷新保持一致。 */
  agentOpen: boolean
}

export const DEFAULT_CHROME_LAYOUT: ChromeLayout = {
  sidebarRatio: SIDEBAR_DEFAULT_RATIO,
  sidebarCollapsed: false,
  agentRatio: AGENT_DEFAULT_RATIO,
  agentOpen: false,
}

function readRatio(value: unknown, clamp: (input: number) => number): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? clamp(value) : null
}

/**
 * 旧版本的 px 偏好 → 比例。旧 `agentWidth` 是「中央 + Agent」这一层里的绝对
 * 宽度，所以先折算成整壳比例，再换算成第二层的比例。
 */
function legacyRatios(source: Record<string, unknown>): { sidebarRatio?: number; agentRatio?: number } {
  const out: { sidebarRatio?: number; agentRatio?: number } = {}
  const sidebarWidth = readRatio(source.sidebarWidth, (value) => value)
  if (sidebarWidth !== null) {
    out.sidebarRatio = clampSidebarRatio(sidebarWidth / SHELL_REFERENCE_WIDTH)
  }
  const agentWidth = readRatio(source.agentWidth, (value) => value)
  if (agentWidth !== null) {
    const second = 1 - (out.sidebarRatio ?? SIDEBAR_DEFAULT_RATIO)
    if (second > 0) {
      const agentShareOfShell = agentWidth / SHELL_REFERENCE_WIDTH
      out.agentRatio = clampMainRatio(1 - agentShareOfShell / second)
    }
  }
  return out
}

/**
 * 把存下来的 JSON 收敛成完整偏好：缺字段用默认值，越界值按范围收敛，
 * 手改出来的坏值不影响启动。旧 px 字段（`sidebarWidth` / `agentWidth`）
 * 换算成比例后继续用，不认识的新字段忽略。
 */
export function sanitizeChromeLayout(raw: unknown): ChromeLayout {
  const source = typeof raw === 'object' && raw !== null ? (raw as Record<string, unknown>) : {}
  const legacy = legacyRatios(source)
  const sidebarRatio =
    readRatio(source.sidebarRatio, clampSidebarRatio) ?? legacy.sidebarRatio ?? SIDEBAR_DEFAULT_RATIO
  const agentRatio = readRatio(source.agentRatio, clampMainRatio) ?? legacy.agentRatio ?? AGENT_DEFAULT_RATIO
  return {
    sidebarRatio,
    sidebarCollapsed: source.sidebarCollapsed === true,
    agentRatio,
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
  const current = getChromeLayout()
  const next = { ...current, ...patch }
  if (
    next.sidebarRatio === current.sidebarRatio &&
    next.sidebarCollapsed === current.sidebarCollapsed &&
    next.agentRatio === current.agentRatio &&
    next.agentOpen === current.agentOpen
  ) {
    return
  }
  state = next
  persist(next)
  emit()
}

export function setSidebarRatio(ratio: number) {
  update({ sidebarRatio: clampSidebarRatio(ratio) })
}

export function resetSidebarRatio() {
  update({ sidebarRatio: SIDEBAR_DEFAULT_RATIO, sidebarCollapsed: false })
}

export function setSidebarCollapsed(collapsed: boolean) {
  update({ sidebarCollapsed: collapsed })
}

export function toggleSidebar() {
  update({ sidebarCollapsed: !getChromeLayout().sidebarCollapsed })
}

export function setAgentRatio(ratio: number) {
  update({ agentRatio: clampMainRatio(ratio) })
}

export function resetAgentRatio() {
  update({ agentRatio: AGENT_DEFAULT_RATIO, agentOpen: true })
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
