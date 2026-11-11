/**
 * 标签标题缓存：标签条显示的是**标题**，不是 kind 名，也不是内部 id。
 *
 * 标签引用只带 `kind + 领域 id + 版本`（`ContentRef`），标题要等视图加载完成后
 * 才知道。所以视图在自己的加载完成时通过 `TabRendererProps.reportTitle` 登记，
 * 标签条只从这里读：未登记就显示真实的“标题尚未加载”，不编一个名字，也不把
 * `note_1` 这类内部 id 放进可见文本（只留在 `title` / `data-*` 里供诊断）。
 *
 * 键是**资源身份**（{@link contentRefIdentity}，不含 revision）而不是 `tabId`：
 * 同一份笔记在两个 pane 打开时共用一个标题；保存后 revision 前进也不会把标题
 * 弄丢。缓存只在内存里，不写 localStorage、不参与工作区快照（标题是服务端事实，
 * 不是布局状态）。标签关闭后条目留着是无害的：同一资源再打开直接命中。
 */

import { useSyncExternalStore } from 'react'

import { contentRefIdentity, isUnresolvedContent, type TabContent } from '@/lib/workspace/content-ref'

const titles = new Map<string, string>()
const listeners = new Set<() => void>()
let version = 0

function titleKey(content: TabContent): string | null {
  return isUnresolvedContent(content) ? null : contentRefIdentity(content)
}

function normalizeTitle(title: string | null | undefined): string | null {
  if (typeof title !== 'string') return null
  const trimmed = title.trim()
  return trimmed.length > 0 ? trimmed : null
}

function emit(): void {
  for (const listener of listeners) listener()
}

/**
 * 登记一个视图的标题。`null` / 空白表示“还没有标题”（删除缓存条目）；
 * 未变化时不通知，避免渲染器每次渲染都触发标签条重渲染。
 */
export function reportTabTitle(content: TabContent, title: string | null): void {
  const key = titleKey(content)
  if (key === null) return

  const next = normalizeTitle(title)
  const current = titles.get(key) ?? null
  if (next === current) return

  if (next === null) titles.delete(key)
  else titles.set(key, next)

  version += 1
  emit()
}

/** 当前已知标题；未加载返回 `null`（由标签条显示占位）。 */
export function tabTitleFor(content: TabContent): string | null {
  const key = titleKey(content)
  return key === null ? null : titles.get(key) ?? null
}

export function subscribeTabTitles(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** 缓存版本号：`useSyncExternalStore` 的快照；变化即代表有标题更新。 */
export function tabTitlesVersion(): number {
  return version
}

export function useTabTitlesVersion(): number {
  return useSyncExternalStore(subscribeTabTitles, tabTitlesVersion, tabTitlesVersion)
}

/** 只给测试用：清空缓存并通知一次。 */
export function resetTabTitles(): void {
  if (titles.size === 0) return
  titles.clear()
  version += 1
  emit()
}
