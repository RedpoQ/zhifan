import { describe, expect, it } from 'vitest'

import {
  extractCoachFollowUpOptions,
  formatFollowUpBatchReply,
  formatFollowUpReply,
  parseCoachFollowUp,
} from './follow-up-options'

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

describe('parseCoachFollowUp', () => {
  it('parses closed zhifan-questions blocks with single, multi, and text questions and strips the fence', () => {
    const content = [
      '先做个快速确认，帮我找准你的卡点：',
      '',
      '```zhifan-questions',
      JSON.stringify({
        questions: [
          {
            id: 'q1',
            prompt: '这一步梯度消失的直接原因是？',
            kind: 'single',
            options: [
              { key: 'A', label: '导数小于 1 连续相乘' },
              { key: 'B', label: '学习率过大' },
            ],
            allowReason: true,
          },
          {
            id: 'q2',
            prompt: '哪些方法能缓解？（可多选）',
            kind: 'multi',
            options: [
              { label: '残差连接' },
              { label: 'ReLU' },
            ],
          },
          {
            id: 'q3',
            prompt: '用一句话描述你的直觉：',
            kind: 'text',
            placeholder: '例如：反向传越深越接近 0',
          },
        ],
      }),
      '```',
    ].join('\n')

    const parsed = parseCoachFollowUp(content)
    expect(parsed.source).toBe('structured')
    expect(parsed.streamingBlock).toBe(false)
    expect(parsed.displayContent).toBe('先做个快速确认，帮我找准你的卡点：')
    expect(parsed.questions).toHaveLength(3)
    expect(parsed.questions[1]?.options.map((o) => o.key)).toEqual(['A', 'B'])
    expect(parsed.questions[2]).toMatchObject({
      id: 'q3',
      kind: 'text',
      placeholder: '例如：反向传越深越接近 0',
    })
  })

  it('hides unclosed streaming zhifan-questions block without emitting broken options', () => {
    const content = '先确认两点：\n\n```zhifan-questions\n{"questions":[{"id":"q1","pro'
    const parsed = parseCoachFollowUp(content)
    expect(parsed.displayContent).toBe('先确认两点：')
    expect(parsed.streamingBlock).toBe(true)
    expect(parsed.questions).toEqual([])
    expect(parsed.source).toBe('none')
  })

  it('falls back to legacy A/B/C/D regex when no structured block is present', () => {
    const content = '你倾向哪种讲法？\nA. 画图\nB. 推公式'
    const parsed = parseCoachFollowUp(content)
    expect(parsed.source).toBe('regex')
    expect(parsed.questions).toHaveLength(1)
    expect(parsed.questions[0]?.kind).toBe('single')
    expect(parsed.questions[0]?.options.map((o) => o.key)).toEqual(['A', 'B'])
  })

  it('formats single, multi, text, and skipped multi-step answers cleanly', () => {
    const questions = [
      {
        id: 'q1',
        prompt: '原因是什么？',
        kind: 'single' as const,
        options: [
          { key: 'A', text: '连乘', shortLabel: '连乘' },
          { key: 'B', text: 'lr 太小', shortLabel: 'lr 太小' },
        ],
      },
      {
        id: 'q2',
        prompt: '改进方法？',
        kind: 'multi' as const,
        options: [
          { key: 'A', text: '残差', shortLabel: '残差' },
          { key: 'B', text: 'ReLU', shortLabel: 'ReLU' },
        ],
      },
      {
        id: 'q3',
        prompt: '你的直觉？',
        kind: 'text' as const,
        options: [],
      },
    ]

    expect(
      formatFollowUpBatchReply([questions[0]!], {
        q1: { selectedKeys: ['A'], text: '每层都在缩小' },
      }),
    ).toBe('我选 A，理由：每层都在缩小')

    expect(
      formatFollowUpBatchReply(questions, {
        q1: { selectedKeys: ['A'], text: '' },
        q2: { selectedKeys: ['A', 'B'], text: '都稳梯度' },
        q3: { selectedKeys: [], text: '', skipped: true },
      }),
    ).toBe(
      [
        '以下是我的回答：',
        '1. 原因是什么？',
        '   - 我选 A',
        '2. 改进方法？',
        '   - 我选 A、B，理由：都稳梯度',
        '3. 你的直觉？',
        '   - （已跳过）',
      ].join('\n'),
    )
  })
})
