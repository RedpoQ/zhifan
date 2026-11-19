import { beforeEach, describe, expect, it } from 'vitest'

import { reportTabTitle, resetTabTitles, tabTitleFor, tabTitlesVersion } from './tab-titles'
import type { ContentRef, UnresolvedContentRef } from '@/lib/workspace/content-ref'

const NOTE: ContentRef = { kind: 'note', id: 'note_1', revision: 1 }
/** 缓存里的标题是数据（由内容视图上报），不是界面文案。 */
const TITLE = '二分查找笔记'
const SHARED_TITLE = '共享标题'
const UNRESOLVED: UnresolvedContentRef = {
  kind: 'unresolved',
  reason: 'unknown-kind',
  rawKind: 'plan',
  raw: '{"kind":"plan"}',
}

describe('标签标题缓存', () => {
  beforeEach(() => {
    resetTabTitles()
  })

  it('按资源身份缓存：revision 变化后仍是同一个标题', () => {
    reportTabTitle(NOTE, TITLE)

    expect(tabTitleFor(NOTE)).toBe(TITLE)
    expect(tabTitleFor({ ...NOTE, revision: 9 })).toBe(TITLE)
  })

  it('空白标题与不可恢复引用不写入缓存', () => {
    reportTabTitle(NOTE, '   ')

    expect(tabTitleFor(NOTE)).toBeNull()
    reportTabTitle(UNRESOLVED, '不该出现')
    expect(tabTitleFor(UNRESOLVED)).toBeNull()
  })

  it('只有真正变化时才通知订阅者（同标题重复报告是 no-op）', () => {
    const before = tabTitlesVersion()

    reportTabTitle(NOTE, '二分查找笔记')
    expect(tabTitlesVersion()).toBe(before + 1)

    reportTabTitle(NOTE, '二分查找笔记')
    expect(tabTitlesVersion()).toBe(before + 1)

    reportTabTitle(NOTE, '二分查找入门')
    expect(tabTitlesVersion()).toBe(before + 2)
  })

  it('同一资源在两个 pane 打开时共用一个标题', () => {
    const secondPaneCopy: ContentRef = { kind: 'note', id: 'note_1', revision: 4 }
    reportTabTitle(NOTE, SHARED_TITLE)

    expect(tabTitleFor(secondPaneCopy)).toBe(SHARED_TITLE)
  })
})
