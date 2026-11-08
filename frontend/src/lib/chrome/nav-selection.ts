/**
 * 一级导航的**会话记忆**：决定高亮哪一项，以及点下去要去哪里。
 *
 * 两条已在 2026-11-07 冻结的点击行为（用户裁定，不在本文件重述 IA）：
 *
 * 1. **再次点击当前已选中的一级入口 → 回该模块首页/列表**（概览 `/`、目标
 *    `/goals`、复习 `/review`、笔记 `/notes`）；已经在该模块首页时是空操作
 *    （`Sidebar` 用 `replace` 导航到同一路径，不新增历史、不重建页面状态）。
 * 2. **从其他模块进入同一模块 → 优先恢复最近工作上下文**（本会话里该模块最后
 *    停留的路径）；没有记忆时回模块首页。
 *
 * 记忆的边界：
 * - **只在当前会话的内存里**（模块级变量），不写 localStorage/SQLite，也不读
 *   路由 history；刷新即失忆。
 * - 只记录**明确归属**某个一级分区的路径（见 `primaryNavIdForPath`）。`/learning`
 *   与资料/阅读/回忆等旧路由不归属任何分区，不会被记成某个模块的“最近上下文”，
 *   也就不会把临时高亮推断成持久对象关系。
 * - 恢复前再校验一次归属：记忆路径若已不再属于该分区（路由表变化、数据过期），
 *   回落模块首页而不是跳到可疑位置。
 *
 * 高亮规则没有变：明确归属的路由按真实分区高亮；`/learning` 等无明确归属的路由
 * 沿用本会话最后真实访问过的分区（sticky）；冷启动回落「概览」，`/settings` 主区
 * 不高亮。
 */

import { useEffect, useSyncExternalStore } from 'react'

import {
  isSettingsPath,
  primaryNavIdForPath,
  type PrimaryNavId,
  type PrimaryNavItem,
} from '@/lib/routes'

/** 冷启动（没有任何记忆）时的回落分区。 */
export const DEFAULT_PRIMARY_NAV_ID: PrimaryNavId = 'overview'

type NavMemory = {
  /** 本会话最后真实访问过的一级分区（sticky 高亮的依据）。 */
  section: PrimaryNavId | null
  /** 本会话里每个一级分区最后停留的、明确归属该分区的路径。 */
  paths: Partial<Record<PrimaryNavId, string>>
}

const EMPTY_MEMORY: NavMemory = { section: null, paths: {} }

let memory: NavMemory = EMPTY_MEMORY
const listeners = new Set<() => void>()

function emit() {
  for (const listener of listeners) listener()
}

export function getRememberedSection(): PrimaryNavId | null {
  return memory.section
}

/**
 * 本会话里该一级分区最后停留的路径；冷启动、从未进入过、或该路径不归属该分区时
 * 返回 `null`。调用方负责把它与模块首页比较，本函数不猜“首页”。
 */
export function getRememberedSectionPath(id: PrimaryNavId): string | null {
  const remembered = memory.paths[id] ?? null
  if (remembered === null) return null
  // 记忆只在归属仍然成立时可信：不把过期/无关路径当成该模块的上下文。
  return primaryNavIdForPath(remembered) === id ? remembered : null
}

export function subscribeNavMemory(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** 记录一次“真实身处某个分区”。路径没变时不通知，避免无意义重渲染。 */
function remember(section: PrimaryNavId, pathname: string) {
  const sectionChanged = memory.section !== section
  const pathChanged = memory.paths[section] !== pathname
  if (!sectionChanged && !pathChanged) return
  memory = {
    section,
    paths: pathChanged ? { ...memory.paths, [section]: pathname } : memory.paths,
  }
  emit()
}

/** 测试用：清空高亮与路径记忆，模拟冷启动。 */
export function resetRememberedSection() {
  if (memory.section === null && Object.keys(memory.paths).length === 0) return
  memory = EMPTY_MEMORY
  emit()
}

/**
 * 点击某个一级入口应当到达的路径。
 *
 * - `item` 已是当前选中分区（含 sticky 高亮）→ 该模块首页（规则 1）；
 * - 否则用本会话记忆里该分区最后停留的路径（规则 2），无记忆/不可信 → 首页。
 *
 * 只返回路径，不做导航：组件层仍然是普通 `<Link>`，中键/复制链接等浏览器语义
 * 与 `href` 一致。`pathname` 不参与判定（“是否当前选中”已由 `activeNavId` 回答），
 * 同路径时的 `replace` 决策留在组件里。
 */
export function navTargetPath(item: PrimaryNavItem, activeNavId: PrimaryNavId | null): string {
  if (activeNavId === item.id) return item.to
  return getRememberedSectionPath(item.id) ?? item.to
}

/**
 * 当前应高亮的一级导航项；`null` 表示都不高亮（设置页自带底部入口）。
 *
 * 直接归属某个分区时用真实归属，同时把它记成「最后分区 + 最后路径」；否则用记忆值。
 * 设置页不参与 sticky：否则底部“设置”已高亮，主区还亮着上一次的分区。
 */
export function useActiveNavId(pathname: string): PrimaryNavId | null {
  const direct = primaryNavIdForPath(pathname)
  const remembered = useSyncExternalStore(subscribeNavMemory, getRememberedSection, getRememberedSection)

  useEffect(() => {
    if (direct) remember(direct, pathname)
  }, [direct, pathname])

  if (isSettingsPath(pathname)) return null
  return direct ?? remembered ?? DEFAULT_PRIMARY_NAV_ID
}
