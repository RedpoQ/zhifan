/**
 * 「把一个内容引用放进中央工作区」的唯一实现。
 *
 * 之前只有 `pages/NotesPage.tsx` 内联了这段逻辑，于是 `reading` / `review` /
 * `openui` 三类已注册的视图没有生产入口（`USER_TASK_MAP.md` §0 事实 3）。
 * 这里把它提升为共享函数：**同类同资源只切焦点，不复制标签**；否则就新开一个。
 *
 * 边界：
 * - 只操作 `workspaceStore` 的布局（打开/聚焦标签），不发请求、不做路由跳转：
 *   列表页负责「打开后离开列表」，工作区视图已经在这里，不需要导航；
 * - 资源身份用 `contentRefIdentity`（kind + 领域 ID，不含 revision），与笔记页
 *   原有行为一致：同一份笔记 revision 前进了仍是同一个标签；
 * - 不可恢复的占位引用永远不匹配，也不会被当成可打开内容。
 */

import { contentRefIdentity, isUnresolvedContent, type ContentRef } from './content-ref'
import { workspaceStore, type WorkspaceStore } from './workspace-store'

export type OpenContentOptions = {
  /**
   * 新标签落在哪个分区；省略时落在当前焦点分区。
   *
   * 只有「分区自己的打开入口」（分屏后每个分区标签条上的 ＋）需要它：那时用户
   * 点的不是焦点分区，但打开的内容必须进他按下的那个分区。已打开的同类内容仍然
   * 只切焦点，不会被搬到这个分区里来（同一资源不复制标签）。
   */
  paneId?: string
}

/** 找到同一资源已经打开的标签；没有就返回 `null`。 */
export function findOpenContentTab(
  content: ContentRef,
  store: WorkspaceStore = workspaceStore,
): { paneId: string; tabId: string } | null {
  const identity = contentRefIdentity(content)
  for (const pane of Object.values(store.getSnapshot().layout.panes)) {
    for (const tab of pane.tabs) {
      if (isUnresolvedContent(tab.content)) continue
      if (contentRefIdentity(tab.content) !== identity) continue
      return { paneId: pane.paneId, tabId: tab.tabId }
    }
  }
  return null
}

export function artifactContentRef(artifact: {
  artifactId: string
  artifactKind?: string | null
  rendererKind?: string | null
  revision?: number | null
}): ContentRef {
  const kind = artifact.rendererKind ?? artifact.artifactKind
  if (kind === 'interactive_html') {
    return {
      kind: 'explainer',
      id: artifact.artifactId,
      ...(typeof artifact.revision === 'number' && artifact.revision > 0
        ? { revision: artifact.revision }
        : {}),
    }
  }
  return { kind: 'openui', id: artifact.artifactId }
}

/**
 * 在工作区并排打开两份内容：主内容落在当前焦点分区，副内容优先复用已有其它分区，
 * 仅在只有一个分区时横向分屏，不生成无意义的空分区。
 */
export function openContentInSplit(
  primary: ContentRef,
  secondary: ContentRef,
  store: WorkspaceStore = workspaceStore,
): { primary: { paneId: string; tabId: string }; secondary: { paneId: string; tabId: string } } {
  const primaryCoord = openContent(primary, store)
  const existingSecondary = findOpenContentTab(secondary, store)
  if (existingSecondary && existingSecondary.paneId !== primaryCoord.paneId) {
    store.focusTab(existingSecondary.paneId, existingSecondary.tabId)
    return { primary: primaryCoord, secondary: existingSecondary }
  }
  const snapshot = store.getSnapshot()
  const otherPaneIds = Object.keys(snapshot.layout.panes).filter((id) => id !== primaryCoord.paneId)
  let targetPaneId = otherPaneIds[0] ?? null
  if (!targetPaneId) {
    const before = new Set(Object.keys(snapshot.layout.panes))
    store.split(primaryCoord.paneId, 'horizontal')
    const afterPanes = Object.keys(store.getSnapshot().layout.panes)
    targetPaneId = afterPanes.find((id) => !before.has(id)) ?? primaryCoord.paneId
  }
  if (existingSecondary) {
    if (targetPaneId !== primaryCoord.paneId) {
      store.moveTab(existingSecondary.tabId, targetPaneId)
      return {
        primary: primaryCoord,
        secondary: { paneId: targetPaneId, tabId: existingSecondary.tabId },
      }
    }
    store.focusTab(existingSecondary.paneId, existingSecondary.tabId)
    return { primary: primaryCoord, secondary: existingSecondary }
  }
  const secondaryCoord = openContent(secondary, store, { paneId: targetPaneId })
  return { primary: primaryCoord, secondary: secondaryCoord }
}

/**
 * 打开内容：已打开就只切焦点，否则新增一个标签。
 *
 * 返回被打开（或聚焦）的标签坐标，调用方可以据此写测试或做后续反馈。
 */
export function openContent(
  content: ContentRef,
  store: WorkspaceStore = workspaceStore,
  options: OpenContentOptions = {},
): { paneId: string; tabId: string } {
  const existing = findOpenContentTab(content, store)
  if (existing) {
    store.focusTab(existing.paneId, existing.tabId)
    return existing
  }
  const snapshot = store.getSnapshot()
  const paneId = options.paneId && snapshot.layout.panes[options.paneId]
    ? options.paneId
    : snapshot.focusedPaneId
  const tabId = store.openTab(content, { paneId })
  return { paneId, tabId }
}
