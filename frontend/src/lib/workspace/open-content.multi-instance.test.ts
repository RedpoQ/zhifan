/**
 * 同类内容多实例：同一 kind 的不同 artifact / 不同版本可以同时打开，互不覆盖。
 *
 * 去重键是 `contentRefIdentity`：
 * - `explainer` 的身份含版本（同一 artifact id 的每一次重新生成都是新内容）；
 * - `note`/`reading` 的身份不含版本（版本前进仍是同一份共享正文）。
 * 可见上限是 `DEFAULT_MAX_PANES = 4`（分屏数），不是标签数：一个 pane 里可以挂
 * 任意多个同类标签。
 */

import { describe, expect, it } from 'vitest'

import { DEFAULT_MAX_PANES } from './layout'
import { artifactContentRef, findOpenContentTab, openContent, openContentInSplit } from './open-content'
import { createWorkspaceStore } from './workspace-store'

function allTabs(store: ReturnType<typeof createWorkspaceStore>) {
  return Object.values(store.getSnapshot().layout.panes).flatMap((pane) =>
    pane.tabs.map((tab) => ({ paneId: pane.paneId, tabId: tab.tabId, content: tab.content })),
  )
}

describe('同一讲解的多个实例', () => {
  it('不同 artifact 各开一个标签，不互相聚焦也不覆盖', () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })

    const first = openContent({ kind: 'explainer', id: 'art_a', revision: 1 }, store)
    const second = openContent({ kind: 'explainer', id: 'art_b', revision: 1 }, store)

    expect(first.tabId).not.toBe(second.tabId)
    expect(allTabs(store).map((tab) => tab.content)).toEqual([
      { kind: 'explainer', id: 'art_a', revision: 1 },
      { kind: 'explainer', id: 'art_b', revision: 1 },
    ])
  })

  it('同一 artifact 的不同版本是两个实例（重新生成后旧版本不被替换）', () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })

    const older = openContent({ kind: 'explainer', id: 'art_a', revision: 1 }, store)
    const newer = openContent({ kind: 'explainer', id: 'art_a', revision: 2 }, store)

    expect(newer.tabId).not.toBe(older.tabId)
    expect(allTabs(store).map((tab) => tab.content)).toEqual([
      { kind: 'explainer', id: 'art_a', revision: 1 },
      { kind: 'explainer', id: 'art_a', revision: 2 },
    ])
  })

  it('同一 artifact 同一版本重复打开只切焦点（不复制标签）', () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })

    const first = openContent({ kind: 'explainer', id: 'art_a', revision: 2 }, store)
    const again = openContent({ kind: 'explainer', id: 'art_a', revision: 2 }, store)

    expect(again).toEqual(first)
    expect(allTabs(store)).toHaveLength(1)
    expect(store.getSnapshot().layout.panes[first.paneId]?.activeTabId).toBe(first.tabId)
  })

  it('四个分区各开一份不同讲解：默认上限 4 个 pane，标签互不覆盖', () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    openContent({ kind: 'explainer', id: 'art_1', revision: 1 }, store)

    let paneId = store.getSnapshot().focusedPaneId
    const panes = [paneId]
    for (let index = 2; index <= DEFAULT_MAX_PANES; index += 1) {
      const next = store.split(paneId, index % 2 === 0 ? 'horizontal' : 'vertical')
      if (!next) throw new Error('split failed')
      panes.push(next)
      openContent({ kind: 'explainer', id: `art_${index}`, revision: 1 }, store, {
        paneId: next,
      })
      paneId = next
    }

    expect(panes).toHaveLength(DEFAULT_MAX_PANES)
    // 每个分区一个标签，四份不同内容都还在。
    expect(allTabs(store).map((tab) => tab.paneId)).toEqual(panes)
    expect(allTabs(store).map((tab) => (tab.content as { id: string }).id)).toEqual([
      'art_1',
      'art_2',
      'art_3',
      'art_4',
    ])
    // 第 5 个分区被默认上限拒绝，不会把已有标签挤掉。
    expect(store.split(panes[0]!, 'horizontal')).toBeNull()
    expect(allTabs(store)).toHaveLength(DEFAULT_MAX_PANES)
  })

  it('一个分区里挂四份同类内容：标签数不受 pane 上限影响', () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })

    for (const revision of [1, 2, 3, 4]) {
      openContent({ kind: 'explainer', id: 'art_same', revision }, store)
    }

    expect(allTabs(store)).toHaveLength(4)
    expect(store.getSnapshot().layout.panes[store.getSnapshot().focusedPaneId]?.tabs).toHaveLength(4)
  })

  it('同类多实例在关闭其中一个后，其它实例的引用与焦点都不变', () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    const first = openContent({ kind: 'explainer', id: 'art_a', revision: 1 }, store)
    const second = openContent({ kind: 'explainer', id: 'art_a', revision: 2 }, store)

    store.closeTab(first.tabId)

    expect(findOpenContentTab({ kind: 'explainer', id: 'art_a', revision: 1 }, store)).toBeNull()
    expect(findOpenContentTab({ kind: 'explainer', id: 'art_a', revision: 2 }, store)).toEqual(second)
    expect(allTabs(store)).toHaveLength(1)
  })

  it('分屏打开主讲解和副图解：单分区时横切一次，已有副分区时直接复用，不产生空分区（#1059）', () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_split' })
    const primary = artifactContentRef({
      artifactId: 'art_lesson',
      artifactKind: 'interactive_html',
      revision: 2,
    })
    const secondary = artifactContentRef({
      artifactId: 'art_card',
      artifactKind: 'openui',
    })
    expect(primary).toEqual({ kind: 'explainer', id: 'art_lesson', revision: 2 })
    expect(secondary).toEqual({ kind: 'openui', id: 'art_card' })

    const first = openContentInSplit(primary, secondary, store)
    expect(first.primary.paneId).not.toBe(first.secondary.paneId)
    expect(Object.keys(store.getSnapshot().layout.panes)).toHaveLength(2)

    const third = artifactContentRef({ artifactId: 'art_other', rendererKind: 'interactive_html', revision: 1 })
    const reused = openContentInSplit(primary, third, store)
    expect(reused.secondary.paneId).toBe(first.secondary.paneId)
    expect(Object.keys(store.getSnapshot().layout.panes)).toHaveLength(2)
  })

  it('副图解已打开在主分区时直接移到副分区，不留空分区（#1059）', () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_move' })
    const primary = artifactContentRef({
      artifactId: 'art_primary',
      artifactKind: 'interactive_html',
      revision: 1,
    })
    const secondary = artifactContentRef({
      artifactId: 'art_secondary',
      artifactKind: 'openui',
    })
    const opened = openContent(secondary, store)
    expect(Object.keys(store.getSnapshot().layout.panes)).toHaveLength(1)

    const result = openContentInSplit(primary, secondary, store)
    const panes = store.getSnapshot().layout.panes
    expect(Object.keys(panes)).toHaveLength(2)
    expect(result.primary.paneId).toBe(opened.paneId)
    expect(result.secondary.paneId).not.toBe(result.primary.paneId)
    expect(panes[result.primary.paneId]?.tabs.map((tab) => tab.content)).toEqual([primary])
    expect(panes[result.secondary.paneId]?.tabs.map((tab) => tab.content)).toEqual([secondary])
  })
})
