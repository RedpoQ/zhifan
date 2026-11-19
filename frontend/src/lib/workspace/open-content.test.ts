/**
 * 打开内容的唯一实现：同类同资源只切焦点，不复制标签。
 */

import { describe, expect, it } from 'vitest'

import { createWorkspaceStore } from './workspace-store'
import { findOpenContentTab, openContent } from './open-content'

function allTabs(store: ReturnType<typeof createWorkspaceStore>) {
  return Object.values(store.getSnapshot().layout.panes).flatMap((pane) => pane.tabs)
}

describe('openContent', () => {
  it('没有打开过就新增一个标签', () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })

    const opened = openContent({ kind: 'review', id: 's1' }, store)

    expect(allTabs(store).map((tab) => tab.content)).toEqual([{ kind: 'review', id: 's1' }])
    expect(store.getSnapshot().layout.panes[opened.paneId]?.activeTabId).toBe(opened.tabId)
  })

  it('同一资源再次打开只切焦点（revision 前进也不算新内容）', () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    const first = openContent({ kind: 'note', id: 'note_1', revision: 1 }, store)

    const second = openContent({ kind: 'note', id: 'note_1', revision: 2 }, store)

    expect(allTabs(store)).toHaveLength(1)
    expect(second).toEqual(first)
  })

  it('reading 的身份是 documentId + unitId，不同单元各开一个标签', () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    openContent({ kind: 'reading', documentId: 'doc_1', unitId: 'unit_1' }, store)
    openContent({ kind: 'reading', documentId: 'doc_1', unitId: 'unit_1', contentRevisionId: 'r2' }, store)
    openContent({ kind: 'reading', documentId: 'doc_1', unitId: 'unit_2' }, store)

    expect(allTabs(store).map((tab) => tab.content)).toEqual([
      { kind: 'reading', documentId: 'doc_1', unitId: 'unit_1' },
      { kind: 'reading', documentId: 'doc_1', unitId: 'unit_2' },
    ])
  })

  it('findOpenContentTab 不把不同 kind 的同一个 id 当成同一内容', () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    openContent({ kind: 'note', id: 'shared' }, store)

    expect(findOpenContentTab({ kind: 'review', id: 'shared' }, store)).toBeNull()
    expect(findOpenContentTab({ kind: 'note', id: 'shared' }, store)).not.toBeNull()
  })
})
