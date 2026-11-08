import { describe, expect, it } from 'vitest'

import { createAdapterIndex, type ViewAdapter } from './view-adapter'

function fakeAdapter(rendererKey: string): ViewAdapter {
  return {
    rendererKey,
    async load() {
      return undefined
    },
    readContext() {
      return null
    },
    serializeState() {
      return null
    },
    restoreState() {
      return undefined
    },
    isDirty() {
      return false
    },
    release() {
      return undefined
    },
  }
}

describe('AdapterIndex', () => {
  it('挂载登记、卸载删除，键与 view state 一致', () => {
    const index = createAdapterIndex()
    const adapter = fakeAdapter('reading')

    index.set('pane_1::tab_1', adapter)
    expect(index.get('pane_1::tab_1')).toBe(adapter)
    expect(index.keys()).toEqual(['pane_1::tab_1'])
    expect(index.size()).toBe(1)

    index.delete('pane_1::tab_1')
    expect(index.get('pane_1::tab_1')).toBeNull()
    expect(index.size()).toBe(0)
  })

  it('同一个视图换 adapter 时指向最新实例，且不会累积', () => {
    const index = createAdapterIndex()
    const first = fakeAdapter('first')
    const second = fakeAdapter('second')

    index.set('pane_1::tab_1', first)
    index.set('pane_1::tab_1', second)

    expect(index.get('pane_1::tab_1')).toBe(second)
    expect(index.size()).toBe(1)
  })

  it('删除不存在的键是 no-op', () => {
    const index = createAdapterIndex()
    index.delete('missing')
    expect(index.size()).toBe(0)
  })
})
