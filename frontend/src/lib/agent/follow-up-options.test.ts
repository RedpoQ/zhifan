import { describe, expect, it } from 'vitest'

import { extractCoachFollowUpOptions, formatFollowUpReply } from './follow-up-options'

describe('extractCoachFollowUpOptions', () => {
  it('extracts A/B/C options with Chinese or English punctuation and strips markdown', () => {
    const content = [
      '你想先确认哪一个边界条件？',
      '',
      '- **A.** 左闭右开 `[l, r)`',
      '- **B、** 左闭右闭 `[l, r]`',
      '- C：两种都对比一下',
    ].join('\n')

    expect(extractCoachFollowUpOptions(content)).toEqual([
      { key: 'A', text: '左闭右开 [l, r)', shortLabel: '左闭右开 [l, r)' },
      { key: 'B', text: '左闭右闭 [l, r]', shortLabel: '左闭右闭 [l, r]' },
      { key: 'C', text: '两种都对比一下', shortLabel: '两种都对比一下' },
    ])
  })

  it('ignores options inside fenced code blocks and requires at least A and B', () => {
    const fenced = '```text\nA. foo\nB. bar\n```'
    expect(extractCoachFollowUpOptions(fenced)).toEqual([])

    const onlyA = 'A. 只有一项不算选择题'
    expect(extractCoachFollowUpOptions(onlyA)).toEqual([])

    const missingA = 'B. 缺少 A\nC. 只有 B 和 C'
    expect(extractCoachFollowUpOptions(missingA)).toEqual([])
  })

  it('formats reply with and without optional reason', () => {
    expect(formatFollowUpReply('A', '')).toBe('我选 A')
    expect(formatFollowUpReply('B', '  边界不容易越界  ')).toBe('我选 B，理由：边界不容易越界')
  })
})
