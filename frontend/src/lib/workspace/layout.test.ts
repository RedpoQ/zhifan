import { describe, expect, it } from 'vitest'

import type { ContentRef } from './content-ref'
import {
  clampRatio,
  closeTab,
  countPanes,
  createLayout,
  DEFAULT_MAX_PANES,
  findTab,
  focusTab,
  insertTab,
  listPaneIds,
  MAX_SPLIT_RATIO,
  MIN_SPLIT_RATIO,
  moveTab,
  normalize,
  removePane,
  setRatio,
  splitPane,
  type WorkspaceLayout,
} from './layout'

const noteRef: ContentRef = { kind: 'note', id: 'note_1' }
const otherNoteRef: ContentRef = { kind: 'note', id: 'note_2' }
const docRef: ContentRef = { kind: 'document', id: 'doc_1' }

function onePaneWithTabs(): WorkspaceLayout {
  const base = createLayout('pane_1')
  const withNote = insertTab(base, 'pane_1', { tabId: 'tab_1', content: noteRef })
  return insertTab(withNote, 'pane_1', { tabId: 'tab_2', content: docRef })
}

function twoPanes(): WorkspaceLayout {
  return splitPane(onePaneWithTabs(), 'pane_1', {
    axis: 'horizontal',
    newPaneId: 'pane_2',
    newSplitId: 'split_1',
  })
}

describe('createLayout', () => {
  it('创建单个空分区', () => {
    const layout = createLayout('pane_1')
    expect(layout.root).toEqual({ kind: 'pane', paneId: 'pane_1' })
    expect(layout.panes.pane_1).toEqual({ paneId: 'pane_1', tabs: [], activeTabId: null })
    expect(countPanes(layout)).toBe(1)
  })
})

describe('insertTab / focusTab', () => {
  it('插入后成为活动标签，原标签保留', () => {
    const layout = onePaneWithTabs()
    expect(layout.panes.pane_1.tabs.map((tab) => tab.tabId)).toEqual(['tab_1', 'tab_2'])
    expect(layout.panes.pane_1.activeTabId).toBe('tab_2')
  })

  it('按 index 插入', () => {
    const layout = insertTab(onePaneWithTabs(), 'pane_1', { tabId: 'tab_0', content: otherNoteRef }, 0)
    expect(layout.panes.pane_1.tabs.map((tab) => tab.tabId)).toEqual(['tab_0', 'tab_1', 'tab_2'])
  })

  it('同一 pane 内重复 tabId 只聚焦，不复制', () => {
    const layout = onePaneWithTabs()
    const next = insertTab(layout, 'pane_1', { tabId: 'tab_1', content: docRef })
    expect(next.panes.pane_1.tabs).toHaveLength(2)
    expect(next.panes.pane_1.activeTabId).toBe('tab_1')
  })

  it('tabId 已存在于其它 pane 时是 no-op', () => {
    const layout = twoPanes()
    const next = insertTab(layout, 'pane_2', { tabId: 'tab_1', content: noteRef })
    expect(next).toBe(layout)
  })

  it('未知 pane 是 no-op', () => {
    const layout = onePaneWithTabs()
    expect(insertTab(layout, 'pane_missing', { tabId: 'tab_9', content: noteRef })).toBe(layout)
    expect(focusTab(layout, 'pane_1', 'tab_missing')).toBe(layout)
  })

  it('focusTab 切换活动标签', () => {
    const layout = onePaneWithTabs()
    expect(focusTab(layout, 'pane_1', 'tab_1').panes.pane_1.activeTabId).toBe('tab_1')
  })
})

describe('splitPane', () => {
  it('把叶子替换为 split，并新增空 pane', () => {
    const layout = twoPanes()
    expect(countPanes(layout)).toBe(2)
    expect(listPaneIds(layout)).toEqual(['pane_1', 'pane_2'])
    expect(layout.panes.pane_2).toEqual({ paneId: 'pane_2', tabs: [], activeTabId: null })
    expect(layout.root.kind).toBe('split')
  })

  it('比例会 clamp', () => {
    const layout = splitPane(createLayout('pane_1'), 'pane_1', {
      axis: 'vertical',
      newPaneId: 'pane_2',
      newSplitId: 'split_1',
      ratio: 0.99,
    })
    expect(layout.root.kind === 'split' && layout.root.ratio).toBe(MAX_SPLIT_RATIO)
  })

  it('达到 maxPanes 上限时是 no-op', () => {
    const layout = twoPanes()
    const next = splitPane(layout, 'pane_1', {
      axis: 'horizontal',
      newPaneId: 'pane_3',
      newSplitId: 'split_2',
      maxPanes: 2,
    })
    expect(next).toBe(layout)
  })

  it('默认上限是 4 个可见 pane', () => {
    expect(DEFAULT_MAX_PANES).toBe(4)
  })

  it('重复 id 与未知 pane 是 no-op', () => {
    const layout = twoPanes()
    expect(
      splitPane(layout, 'pane_1', { axis: 'horizontal', newPaneId: 'pane_2', newSplitId: 'split_9' }),
    ).toBe(layout)
    expect(
      splitPane(layout, 'pane_1', { axis: 'horizontal', newPaneId: 'pane_9', newSplitId: 'split_1' }),
    ).toBe(layout)
    expect(
      splitPane(layout, 'pane_missing', { axis: 'horizontal', newPaneId: 'pane_9', newSplitId: 'split_9' }),
    ).toBe(layout)
  })
})

describe('removePane', () => {
  it('移除后父 split 塌缩为兄弟子树', () => {
    const layout = removePane(twoPanes(), 'pane_2')
    expect(layout.root).toEqual({ kind: 'pane', paneId: 'pane_1' })
    expect(layout.panes.pane_2).toBeUndefined()
  })

  it('只剩一个 pane 时是 no-op', () => {
    const layout = onePaneWithTabs()
    expect(removePane(layout, 'pane_1')).toBe(layout)
  })
})

describe('setRatio / clampRatio', () => {
  it('写回 clamp 后的比例', () => {
    const layout = twoPanes()
    const next = setRatio(layout, 'split_1', 0.05)
    expect(next.root.kind === 'split' && next.root.ratio).toBe(MIN_SPLIT_RATIO)
    expect(next.panes).toBe(layout.panes)
  })

  it('相同比例与未知 splitId 是 no-op', () => {
    const layout = twoPanes()
    expect(setRatio(layout, 'split_1', 0.5)).toBe(layout)
    expect(setRatio(layout, 'split_missing', 0.3)).toBe(layout)
  })

  it('非有限值回到默认 0.5', () => {
    expect(clampRatio(Number.NaN)).toBe(0.5)
    expect(clampRatio(Number.POSITIVE_INFINITY)).toBe(0.5)
  })
})

describe('closeTab', () => {
  it('活动标签关闭后回落到左邻', () => {
    const layout = closeTab(onePaneWithTabs(), 'pane_1', 'tab_2')
    expect(layout.panes.pane_1.tabs.map((tab) => tab.tabId)).toEqual(['tab_1'])
    expect(layout.panes.pane_1.activeTabId).toBe('tab_1')
  })

  it('关闭最后一个标签后 pane 变空但保留', () => {
    const layout = closeTab(onePaneWithTabs(), 'pane_1', 'tab_1')
    const empty = closeTab(layout, 'pane_1', 'tab_2')
    expect(empty.panes.pane_1.tabs).toEqual([])
    expect(empty.panes.pane_1.activeTabId).toBeNull()
    expect(countPanes(empty)).toBe(1)
  })

  it('关闭非活动标签不改变活动标签', () => {
    const layout = closeTab(onePaneWithTabs(), 'pane_1', 'tab_1')
    expect(layout.panes.pane_1.activeTabId).toBe('tab_2')
  })
})

describe('moveTab', () => {
  it('跨 pane 移动：源 pane 回落到左邻，目标 pane 聚焦被移动的标签', () => {
    const layout = moveTab(twoPanes(), {
      tabId: 'tab_2',
      fromPaneId: 'pane_1',
      toPaneId: 'pane_2',
      index: 0,
    })
    expect(layout.panes.pane_1.tabs.map((tab) => tab.tabId)).toEqual(['tab_1'])
    expect(layout.panes.pane_1.activeTabId).toBe('tab_1')
    expect(layout.panes.pane_2.tabs.map((tab) => tab.tabId)).toEqual(['tab_2'])
    expect(layout.panes.pane_2.activeTabId).toBe('tab_2')
  })

  it('同一 pane 内重排', () => {
    const layout = moveTab(onePaneWithTabs(), {
      tabId: 'tab_2',
      fromPaneId: 'pane_1',
      toPaneId: 'pane_1',
      index: 0,
    })
    expect(layout.panes.pane_1.tabs.map((tab) => tab.tabId)).toEqual(['tab_2', 'tab_1'])
    expect(layout.panes.pane_1.activeTabId).toBe('tab_2')
  })

  it('原位置与目标位置相同时是 no-op', () => {
    const layout = onePaneWithTabs()
    expect(
      moveTab(layout, { tabId: 'tab_2', fromPaneId: 'pane_1', toPaneId: 'pane_1', index: 1 }),
    ).toBe(layout)
  })

  it('未知标签或 pane 是 no-op', () => {
    const layout = twoPanes()
    expect(moveTab(layout, { tabId: 'tab_missing', fromPaneId: 'pane_1', toPaneId: 'pane_2' })).toBe(layout)
    expect(moveTab(layout, { tabId: 'tab_1', fromPaneId: 'pane_1', toPaneId: 'pane_missing' })).toBe(layout)
  })
})

describe('normalize', () => {
  it('已经合法时返回同一个引用', () => {
    const layout = twoPanes()
    expect(normalize(layout)).toBe(layout)
  })

  it('去掉树外 pane 记录并修复活动标签', () => {
    const layout = onePaneWithTabs()
    const broken: WorkspaceLayout = {
      root: layout.root,
      panes: {
        ...layout.panes,
        pane_1: { ...layout.panes.pane_1, activeTabId: 'tab_missing' },
        pane_ghost: { paneId: 'pane_ghost', tabs: [], activeTabId: null },
      },
    }
    const fixed = normalize(broken)
    expect(fixed.panes.pane_ghost).toBeUndefined()
    expect(fixed.panes.pane_1.activeTabId).toBe('tab_1')
  })

  it('同一个 tabId 只保留第一次出现', () => {
    const layout = twoPanes()
    const duplicated: WorkspaceLayout = {
      root: layout.root,
      panes: {
        ...layout.panes,
        pane_2: { paneId: 'pane_2', tabs: [{ tabId: 'tab_1', content: docRef }], activeTabId: 'tab_1' },
      },
    }
    const fixed = normalize(duplicated)
    expect(fixed.panes.pane_2.tabs).toEqual([])
    expect(fixed.panes.pane_2.activeTabId).toBeNull()
    expect(fixed.panes.pane_1.tabs.map((tab) => tab.tabId)).toEqual(['tab_1', 'tab_2'])
  })

  it('重复的 pane 叶子会塌缩', () => {
    const layout = onePaneWithTabs()
    const duplicated: WorkspaceLayout = {
      root: {
        kind: 'split',
        splitId: 'split_1',
        axis: 'horizontal',
        ratio: 0.5,
        first: { kind: 'pane', paneId: 'pane_1' },
        second: { kind: 'pane', paneId: 'pane_1' },
      },
      panes: layout.panes,
    }
    const fixed = normalize(duplicated)
    expect(fixed.root).toEqual({ kind: 'pane', paneId: 'pane_1' })
    expect(countPanes(fixed)).toBe(1)
  })

  it('比例越界会被 clamp', () => {
    const layout = twoPanes()
    const broken: WorkspaceLayout = {
      root: { ...(layout.root as Extract<typeof layout.root, { kind: 'split' }>), ratio: 2 },
      panes: layout.panes,
    }
    const fixed = normalize(broken)
    expect(fixed.root.kind === 'split' && fixed.root.ratio).toBe(MAX_SPLIT_RATIO)
  })
})

describe('findTab', () => {
  it('跨 pane 定位标签', () => {
    const layout = moveTab(twoPanes(), { tabId: 'tab_2', fromPaneId: 'pane_1', toPaneId: 'pane_2' })
    expect(findTab(layout, 'tab_2')?.paneId).toBe('pane_2')
    expect(findTab(layout, 'tab_missing')).toBeNull()
  })
})
