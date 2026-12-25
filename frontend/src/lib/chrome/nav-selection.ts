/** 桌面四个分区使用固定入口。中央工作区保留进入它之前的导航高亮。 */
import { useEffect, useSyncExternalStore } from 'react'

import {
  isSettingsPath,
  primaryNavIdForPath,
  type PrimaryNavId,
} from '@/lib/routes'

/** 冷启动（没有任何记忆）时的回落分区。 */
export const DEFAULT_PRIMARY_NAV_ID: PrimaryNavId = 'threads'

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
