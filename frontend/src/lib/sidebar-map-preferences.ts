export const SIDEBAR_MAP_EXPANSION_STORAGE_KEY = 'zhifan.sidebar.map-expansion:v1'

export type SidebarMapExpansion = Record<string, boolean>

export function readSidebarMapExpansion(): SidebarMapExpansion {
  if (typeof window === 'undefined') return {}
  try {
    const raw = window.localStorage.getItem(SIDEBAR_MAP_EXPANSION_STORAGE_KEY)
    if (raw === null) return {}
    const value: unknown = JSON.parse(raw)
    if (typeof value !== 'object' || value === null || Array.isArray(value)) return {}
    return Object.fromEntries(
      Object.entries(value).filter((entry): entry is [string, boolean] => typeof entry[1] === 'boolean'),
    )
  } catch {
    return {}
  }
}

export function writeSidebarMapExpansion(expansion: SidebarMapExpansion): void {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(SIDEBAR_MAP_EXPANSION_STORAGE_KEY, JSON.stringify(expansion))
  } catch {
    // 隐私模式或配额不足时只保留本次会话的展开状态。
  }
}
