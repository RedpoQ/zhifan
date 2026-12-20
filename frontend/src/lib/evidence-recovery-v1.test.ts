import { afterEach, describe, expect, it } from 'vitest'

import { buildNowPlan, type NowPlanFacts } from '@/lib/coach/now-plan'
import { EVIDENCE_RECOVERY_V1_STORAGE_KEY } from '@/lib/evidence-recovery-flag'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'

const EMPTY_NEXT_ACTION_FACTS: NowPlanFacts = {
  dueReviews: [],
  todayChecks: [],
  threads: [
    {
      id: 'thread-tree-1',
      title: '数据结构的二叉树',
      problemStatement: '数据结构的二叉树',
      nextAction: null,
    },
  ],
}

afterEach(() => {
  window.localStorage.removeItem(EVIDENCE_RECOVERY_V1_STORAGE_KEY)
  threadWorkbenchBridge.resetForTests()
})

describe('evidence-recovery-v1 switch-gated E6 & E5 behavior', () => {
  it('keeps default behavior unchanged when flag is off', () => {
    const plan = buildNowPlan(EMPTY_NEXT_ACTION_FACTS)
    expect(plan.actions[0]?.kind).toBe('onboarding')
    expect(plan.actions[0]?.to).toBe('/threads')

    threadWorkbenchBridge.setCentralWorkbench('thread-tree-1', {
      tab: 'challenge',
      artifact: null,
      practiceItem: {
        itemId: 'item-1',
        kind: 'true_false',
        prompt: '左右子结点互换后仍是同一棵二叉树。',
        visibleOptions: [
          { key: 'true', label: '正确' },
          { key: 'false', label: '错误' },
        ],
        attemptCount: 0,
        hintViewed: false,
      },
    })
    threadWorkbenchBridge.setCentralTab('thread-tree-1', 'challenge')
    expect(threadWorkbenchBridge.getCentralWorkbench('thread-tree-1')?.practiceItem).toBeUndefined()
  })

  it('derives direct thread continuation and preserves challenge practiceItem when flag is on', () => {
    window.localStorage.setItem(EVIDENCE_RECOVERY_V1_STORAGE_KEY, '1')

    const plan = buildNowPlan(EMPTY_NEXT_ACTION_FACTS)
    expect(plan.actions[0]?.kind).toBe('continue-thread')
    expect(plan.actions[0]?.to).toBe('/threads/thread-tree-1')

    threadWorkbenchBridge.setCentralWorkbench('thread-tree-1', {
      tab: 'challenge',
      artifact: null,
      practiceItem: {
        itemId: 'item-1',
        kind: 'true_false',
        prompt: '左右子结点互换后仍是同一棵二叉树。',
        visibleOptions: [
          { key: 'true', label: '正确' },
          { key: 'false', label: '错误' },
        ],
        attemptCount: 0,
        hintViewed: false,
      },
    })
    threadWorkbenchBridge.setCentralTab('thread-tree-1', 'challenge')
    expect(
      threadWorkbenchBridge.getCentralWorkbench('thread-tree-1')?.practiceItem?.itemId,
    ).toBe('item-1')
  })
})
