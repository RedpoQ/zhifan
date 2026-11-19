import { describe, expect, it } from 'vitest'

import { hoistsTabStrip } from './topbar-tabs'
import { createLayout, splitPane } from '@/lib/workspace/layout'

describe('hoistsTabStrip', () => {
  it('只有一个分区时把标签条交给顶栏', () => {
    expect(hoistsTabStrip(createLayout('pane_1'))).toBe(true)
  })

  it('分屏后每个分区都要有自己的标签条，顶栏不再画', () => {
    const split = splitPane(createLayout('pane_1'), 'pane_1', {
      axis: 'horizontal',
      newPaneId: 'pane_2',
      newSplitId: 'split_1',
    })
    expect(hoistsTabStrip(split)).toBe(false)

    const three = splitPane(split, 'pane_2', {
      axis: 'vertical',
      newPaneId: 'pane_3',
      newSplitId: 'split_2',
    })
    expect(hoistsTabStrip(three)).toBe(false)
  })
})
