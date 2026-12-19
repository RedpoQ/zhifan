import { describe, expect, it } from 'vitest'

import {
  DRAFT_STEP_MAX_CHARS,
  draftStepRanges,
  draftStepSelectionError,
  readDraftStepSelection,
} from './draft-step'

describe('草稿步骤选区', () => {
  it('按空行分出步骤，并返回选中一步的精确片段', () => {
    const text = '第一步：设 $x>0$\n\n第二步：展开 $(x+1)^2$\n\n第三步：比较系数'
    const ranges = draftStepRanges(text)
    expect(ranges).toHaveLength(3)

    const outcome = readDraftStepSelection(text, {
      start: ranges[1]!.start,
      end: ranges[1]!.end,
    })
    expect(outcome).toMatchObject({
      status: 'selected',
      selection: {
        quote: '第二步：展开 $(x+1)^2$',
        charStart: ranges[1]!.start,
        charEnd: ranges[1]!.end,
        stepIndex: 1,
      },
    })
  })

  it('拒绝跨步骤选区，不静默缩窄到其中一步', () => {
    const text = '第一步\n\n第二步'
    expect(readDraftStepSelection(text, { start: 0, end: text.length })).toEqual({
      status: 'cross-step',
    })
    expect(draftStepSelectionError({ status: 'cross-step' })).toBe('选区跨了多个步骤，请只选中其中一步。')
  })

  it('空选区与超长选区给出明确结果', () => {
    const text = '只有一步内容'
    expect(readDraftStepSelection(text, { start: 2, end: 2 })).toEqual({ status: 'empty' })
    expect(readDraftStepSelection(text, null)).toEqual({ status: 'none' })
    const long = 'x'.repeat(DRAFT_STEP_MAX_CHARS + 1)
    expect(readDraftStepSelection(long, { start: 0, end: long.length })).toEqual({
      status: 'too-long',
      length: DRAFT_STEP_MAX_CHARS + 1,
      limit: DRAFT_STEP_MAX_CHARS,
    })
  })

  it('越界选区明确拒绝，不静默截断到合法范围', () => {
    const text = '只有一步内容'
    for (const selection of [
      { start: -1, end: 2 },
      { start: 0, end: text.length + 1 },
      { start: text.length + 1, end: text.length + 2 },
      { start: 2, end: 1 },
      { start: Number.NaN, end: 2 },
    ]) {
      expect(readDraftStepSelection(text, selection)).toEqual({ status: 'out-of-range' })
    }
    expect(draftStepSelectionError({ status: 'out-of-range' })).toBe(
      '选区超出了草稿范围，请重新选择这一步。',
    )
  })

  it('只裁掉选区首尾空白，保留公式与多行步骤原文', () => {
    const text = '步骤一\n$ x = 1 $\n$ y = 2 $\n\n步骤二'
    const end = text.indexOf('\n\n')
    const outcome = readDraftStepSelection(text, { start: 0, end: end + 1 })
    expect(outcome.status).toBe('selected')
    if (outcome.status !== 'selected') return
    expect(outcome.selection.quote).toBe('步骤一\n$ x = 1 $\n$ y = 2 $')
  })
})
