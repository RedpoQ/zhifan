import { beforeEach, describe, expect, it } from 'vitest'

import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'

/**
 * 桥接的工件锚点（#217）：右栏图解入口把「中央建模理解显示哪一份工件」写在这里，
 * 中央自己读同一份。按线程分键，所以两张图解可以分别打开、切线程不串。
 */
describe('threadWorkbenchBridge 工件锚点（#217）', () => {
  beforeEach(() => {
    threadWorkbenchBridge.resetForTests()
  })

  it('打开图解入口时切到讲解标签并记住这份工件', () => {
    threadWorkbenchBridge.switchTab('t1', 'challenge')

    threadWorkbenchBridge.openArtifact('t1', 'art_a')

    expect(threadWorkbenchBridge.getTabForThread('t1')).toBe('explainer')
    // 「返回上一处」指向用户真正离开的视图，不是被覆盖掉的那一个。
    expect(threadWorkbenchBridge.getPreviousTabForThread('t1')).toBe('challenge')
    expect(threadWorkbenchBridge.getArtifactAnchor('t1')).toBe('art_a')
  })

  it('两张图解可以分别打开，互不覆盖别的线程', () => {
    threadWorkbenchBridge.openArtifact('t1', 'art_a')
    threadWorkbenchBridge.openArtifact('t2', 'art_b')

    expect(threadWorkbenchBridge.getArtifactAnchor('t1')).toBe('art_a')
    expect(threadWorkbenchBridge.getArtifactAnchor('t2')).toBe('art_b')

    threadWorkbenchBridge.openArtifact('t1', 'art_c')
    expect(threadWorkbenchBridge.getArtifactAnchor('t1')).toBe('art_c')
    expect(threadWorkbenchBridge.getArtifactAnchor('t2')).toBe('art_b')
  })

  it('清空锚点等于回到本节讲解，且不动中央视图', () => {
    threadWorkbenchBridge.openArtifact('t1', 'art_a')

    threadWorkbenchBridge.setArtifactAnchor('t1', null)

    expect(threadWorkbenchBridge.getArtifactAnchor('t1')).toBeNull()
    expect(threadWorkbenchBridge.getTabForThread('t1')).toBe('explainer')
  })

  it('空白工件 ID 不写入，也不切视图', () => {
    threadWorkbenchBridge.switchTab('t1', 'draft')

    threadWorkbenchBridge.openArtifact('t1', '   ')
    threadWorkbenchBridge.setArtifactAnchor('t1', '  ')

    expect(threadWorkbenchBridge.getArtifactAnchor('t1')).toBeNull()
    expect(threadWorkbenchBridge.getTabForThread('t1')).toBe('draft')
  })

  it('resetForTests 清掉锚点', () => {
    threadWorkbenchBridge.openArtifact('t1', 'art_a')

    threadWorkbenchBridge.resetForTests()

    expect(threadWorkbenchBridge.getArtifactAnchor('t1')).toBeNull()
    expect(threadWorkbenchBridge.getTabForThread('t1')).toBeNull()
  })
})
