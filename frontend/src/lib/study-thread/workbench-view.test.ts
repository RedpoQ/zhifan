import { beforeEach, describe, expect, it } from 'vitest'

import {
  DEFAULT_WORKBENCH_VIEW,
  WORKBENCH_VIEWS,
  centralTabForView,
  viewForCentralTab,
  viewFromShortcutEvent,
  viewShortcutKey,
  viewSpecOf,
  viewTitle,
  workbenchViewStore,
} from './workbench-view'

function shortcut(overrides: Partial<Parameters<typeof viewFromShortcutEvent>[0]>) {
  return viewFromShortcutEvent({
    key: '',
    metaKey: false,
    ctrlKey: false,
    altKey: false,
    shiftKey: false,
    ...overrides,
  })
}

beforeEach(() => {
  workbenchViewStore.resetForTests()
  localStorage.clear()
})

describe('workbench view store（视图顺序与快捷键的唯一所有者）', () => {
  it('三个视图按 1/2/3 编号，可见标题带序号', () => {
    expect(WORKBENCH_VIEWS.map((spec) => viewTitle(spec))).toEqual([
      '1. 建模理解',
      '2. 巩固测验',
      '3. 坑点笔记',
    ])
    expect(WORKBENCH_VIEWS.map(viewShortcutKey)).toEqual(['1', '2', '3'])
    expect(DEFAULT_WORKBENCH_VIEW).toBe('model')
    expect(viewSpecOf('quiz').position).toBe(2)
  })

  it('默认是视图 1，切视图后按线程记住并落 localState（刷新后恢复）', () => {
    expect(workbenchViewStore.getView('thread-a')).toBe('model')

    workbenchViewStore.setView('thread-a', 'pitfall')
    expect(workbenchViewStore.getView('thread-a')).toBe('pitfall')
    // 另一个线程不受影响
    expect(workbenchViewStore.getView('thread-b')).toBe('model')

    // 模拟刷新：内存清空后从 localStorage 读回
    const stored = localStorage.getItem('zhifan.thread.workbench-view:thread-a')
    expect(stored).toBe('pitfall')
  })

  it('localStorage 里的脏值不当成视图', () => {
    localStorage.setItem('zhifan.thread.workbench-view:thread-a', 'explain')
    expect(workbenchViewStore.getView('thread-a')).toBe('model')
  })

  it('切到同一视图不触发订阅（不产生无意义的渲染）', () => {
    let calls = 0
    const unsubscribe = workbenchViewStore.subscribe(() => {
      calls += 1
    })
    workbenchViewStore.setView('thread-a', 'model')
    expect(calls).toBe(0)
    workbenchViewStore.setView('thread-a', 'quiz')
    expect(calls).toBe(1)
    workbenchViewStore.setView('thread-a', 'quiz')
    expect(calls).toBe(1)
    unsubscribe()
  })

  it('只认 ⌘/Ctrl + 1/2/3，其它组合与输入法组合都不切视图', () => {
    expect(shortcut({ key: '1', ctrlKey: true })).toBe('model')
    expect(shortcut({ key: '2', metaKey: true })).toBe('quiz')
    expect(shortcut({ key: '3', ctrlKey: true })).toBe('pitfall')
    // 小键盘/自定义键位走 code
    expect(shortcut({ key: '3', code: 'Digit3', ctrlKey: true })).toBe('pitfall')

    expect(shortcut({ key: '1' })).toBeNull()
    expect(shortcut({ key: '1', ctrlKey: true, shiftKey: true })).toBeNull()
    expect(shortcut({ key: '1', ctrlKey: true, altKey: true })).toBeNull()
    expect(shortcut({ key: '1', ctrlKey: true, isComposing: true })).toBeNull()
    expect(shortcut({ key: '4', ctrlKey: true })).toBeNull()
    expect(shortcut({ key: 'x', ctrlKey: true })).toBeNull()
  })

  it('桥接标签与视图一一对应，未请求时没有视图', () => {
    expect(viewForCentralTab('source')).toBe('model')
    expect(viewForCentralTab('explainer')).toBe('model')
    expect(viewForCentralTab('challenge')).toBe('quiz')
    expect(viewForCentralTab('draft')).toBe('pitfall')
    expect(viewForCentralTab(null)).toBeNull()

    expect(centralTabForView('model')).toBe('explainer')
    expect(centralTabForView('quiz')).toBe('challenge')
    expect(centralTabForView('pitfall')).toBe('draft')
  })
})
