import { describe, expect, it } from 'vitest'

import { parseChallengeCorrection } from './challenge-correction'

describe('parseChallengeCorrection', () => {
  it('reads cause, correction, approach and transfer from the stored body', () => {
    const body = [
      '错因：把 /24 的块大小当成 256，漏了主机位边界。',
      '纠正：先算块大小 2^(32-24)=256，再从 0 起分段。',
      '换一种讲法：对照',
      '迁移题（同知识点、新情境，作答后自动判定）：换成 /26，192.168.1.62 的网络地址是什么？',
      '迁移题题目标识：question-transfer-abc',
    ].join('\n')

    expect(parseChallengeCorrection(body)).toEqual({
      cause: '把 /24 的块大小当成 256，漏了主机位边界。',
      correction: '先算块大小 2^(32-24)=256，再从 0 起分段。',
      approach: '对照',
      transfer: {
        prompt: '换成 /26，192.168.1.62 的网络地址是什么？',
        questionId: 'question-transfer-abc',
      },
    })
  })

  it('parses a first wrong answer without an approach switch or transfer', () => {
    const body = '错因：漏了前提。\n纠正：先写成立前提再结论。'
    expect(parseChallengeCorrection(body)).toEqual({
      cause: '漏了前提。',
      correction: '先写成立前提再结论。',
      approach: null,
      transfer: null,
    })
  })

  it('keeps a multi-line correction and requires both prompt and id for a transfer', () => {
    const multiline = parseChallengeCorrection(
      '错因：第一步就错了。\n纠正：先分块，\n再判断同网。',
    )
    expect(multiline?.correction).toBe('先分块，\n再判断同网。')

    const missingId = parseChallengeCorrection(
      '错因：漏了边界。\n纠正：补上边界。\n迁移题（同知识点、新情境，作答后自动判定）：换一道题。',
    )
    expect(missingId?.transfer).toBeNull()
  })

  it('returns null for legacy prose commentary', () => {
    expect(parseChallengeCorrection('模型要点：先按掩码分块，再判断同网。')).toBeNull()
    expect(parseChallengeCorrection('错因：只有错因没有纠正。')).toBeNull()
  })
})
