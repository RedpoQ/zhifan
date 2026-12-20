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

describe('evidence-recovery-v1 switch-gated E6 now-plan behavior', () => {
  it('keeps now-plan default behavior unchanged when flag is off', () => {
    const plan = buildNowPlan(EMPTY_NEXT_ACTION_FACTS)
    expect(plan.actions[0]?.kind).toBe('onboarding')
    expect(plan.actions[0]?.to).toBe('/threads')
  })

  it('derives direct thread continuation when flag is on', () => {
    window.localStorage.setItem(EVIDENCE_RECOVERY_V1_STORAGE_KEY, '1')

    const plan = buildNowPlan(EMPTY_NEXT_ACTION_FACTS)
    expect(plan.actions[0]?.kind).toBe('continue-thread')
    expect(plan.actions[0]?.to).toBe('/threads/thread-tree-1')
  })
})

describe('centralWorkbench practiceItem anti-spoiler gate is on by default (#1069)', () => {
  function challengePracticeContext() {
    return {
      tab: 'challenge' as const,
      artifact: null,
      practiceItem: {
        itemId: 'item-1',
        kind: 'true_false' as const,
        prompt: '左右子结点互换后仍是同一棵二叉树。',
        visibleOptions: [
          { key: 'true', label: '正确' },
          { key: 'false', label: '错误' },
        ],
        attemptCount: 0,
        hintViewed: false,
      },
    }
  }

  it('preserves challenge practiceItem without any switch configured', () => {
    threadWorkbenchBridge.setCentralWorkbench('thread-tree-1', challengePracticeContext())
    threadWorkbenchBridge.setCentralTab('thread-tree-1', 'challenge')
    expect(
      threadWorkbenchBridge.getCentralWorkbench('thread-tree-1')?.practiceItem?.itemId,
    ).toBe('item-1')
  })

  it('does not keep practiceItem when switching away from the challenge tab', () => {
    threadWorkbenchBridge.setCentralWorkbench('thread-tree-1', challengePracticeContext())
    threadWorkbenchBridge.setCentralTab('thread-tree-1', 'source')
    expect(threadWorkbenchBridge.getCentralWorkbench('thread-tree-1')?.practiceItem).toBeUndefined()
  })
})
