/**
 * 一级导航的选中规则。
 *
 * 冻结的四入口（概览、目标、复习、笔记）只覆盖各自分区的路径。中央工作区
 * `/learning` 与旧路由（`/upload`、`/analysis`、`/read`、`/reading`、`/recall`、
 * `/study`、`/history`）不属于任何一级分区——它们**不**被硬说成某个分区的
 * 子页。对这些路径使用 **sticky 最后访问分区**：高亮上一次真实访问过的一级
 * 分区；冷启动没有记忆时回落到「概览」。
 *
 * 这是本切片的 `assumption`：产品尚未冻结「再次点击当前一级入口是回列表还是
 * 恢复最近页面」，所以这里只决定高亮，不决定导航目标。
 */

import { useEffect, useSyncExternalStore } from 'react'

import { isSettingsPath, primaryNavIdForPath, type PrimaryNavId } from '@/lib/routes'

/** 冷启动（没有任何记忆）时的回落分区。 */
export const DEFAULT_PRIMARY_NAV_ID: PrimaryNavId = 'overview'

let lastSection: PrimaryNavId | null = null
const listeners = new Set<() => void>()

function emit() {
  for (const listener of listeners) listener()
}

function rememberSection(id: PrimaryNavId) {
  if (lastSection === id) return
  lastSection = id
  emit()
}

export function getRememberedSection(): PrimaryNavId | null {
  return lastSection
}

export function subscribeNavMemory(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** 测试用：清空记忆，模拟冷启动。 */
export function resetRememberedSection() {
  if (lastSection === null) return
  lastSection = null
  emit()
}

/**
 * 当前应高亮的一级导航项；`null` 表示都不高亮（设置页自带底部入口）。
 *
 * 直接归属某个分区时用真实归属，同时把它记成「最后分区」；否则用记忆值。
 * 设置页不参与 sticky：否则底部“设置”已高亮，主区还亮着上一次的分区。
 */
export function useActiveNavId(pathname: string): PrimaryNavId | null {
  const direct = primaryNavIdForPath(pathname)
  const remembered = useSyncExternalStore(subscribeNavMemory, getRememberedSection, getRememberedSection)

  useEffect(() => {
    if (direct) rememberSection(direct)
  }, [direct])

  if (isSettingsPath(pathname)) return null
  return direct ?? remembered ?? DEFAULT_PRIMARY_NAV_ID
}
