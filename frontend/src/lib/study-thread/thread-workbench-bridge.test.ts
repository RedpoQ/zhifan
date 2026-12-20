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

  it('按线程保存中央当前工件和交互步骤，切换到无工件视图时可以明确清空', () => {
    threadWorkbenchBridge.setCentralWorkbench('t1', {
      tab: 'explainer',
      artifact: {
        artifactId: 'art_a',
        revision: 2,
        title: '二分查找',
        kind: 'interactive_html',
        summary: '每次把区间折半。',
        currentStep: { step: 2, total: 4, label: '缩小区间', text: '保留左半段。', page: 3 },
        interaction: null,
      },
    })

    expect(threadWorkbenchBridge.getCentralWorkbench('t1')).toEqual({
      threadId: 't1',
      tab: 'explainer',
      artifact: expect.objectContaining({ artifactId: 'art_a', currentStep: { step: 2, total: 4, label: '缩小区间', text: '保留左半段。', page: 3 } }),
    })

    threadWorkbenchBridge.setCentralWorkbench('t1', { tab: 'challenge', artifact: null })
    expect(threadWorkbenchBridge.getCentralWorkbench('t1')).toEqual({
      threadId: 't1',
      tab: 'challenge',
      artifact: null,
    })
  })
})
