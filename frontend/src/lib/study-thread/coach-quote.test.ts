import { beforeEach, describe, expect, it, vi } from 'vitest'

import { agentSession } from '@/lib/agent/session-store'
import { coachPromptForQuote, openCoachWith } from './coach-quote'

vi.mock('@/lib/chrome/layout-preferences', () => ({
  openAgentAndFocus: vi.fn(),
}))

const { openAgentAndFocus } = await import('@/lib/chrome/layout-preferences')

beforeEach(() => {
  vi.clearAllMocks()
  agentSession.reset()
})

describe('coach-quote（#216 S3：问教练的唯一入口）', () => {
  it('prompt 带上引文、出处页码，并要求验证例子', () => {
    const prompt = coachPromptForQuote({
      quote: '相关性不等于因果性',
      sourceTitle: '相关性与因果',
      anchor: { page: 4, chunkId: 'c-9' },
    })
    expect(prompt).toContain('相关性与因果 · 原文第 4 页 · 段落 c-9')
    expect(prompt).toContain('「相关性不等于因果性」')
    expect(prompt).toContain('核心条件')
  })

  it('没有出处时不编一个资料名', () => {
    const prompt = coachPromptForQuote({ quote: '随便一句' })
    expect(prompt).toBe(
      '我在原文里选中了这段：\n\n「随便一句」\n\n请说明这段的核心条件、容易误判的边界，以及我该用哪个具体例子验证自己真的懂了。',
    )
  })

  it('锚点缺 chunk 时用线程绑定的 sourceRef 补齐', () => {
    const prompt = coachPromptForQuote({
      quote: '某段',
      sourceRef: { documentId: 'd1', learningUnitId: 'u1', chunkId: 'chunk-3' },
    })
    expect(prompt).toContain('段落 chunk-3')
  })

  it('openCoachWith 只填草稿并打开教练，不发请求', () => {
    const returned = openCoachWith({ quote: '这段', sourceTitle: '书名' })

    expect(agentSession.getDraft()).toBe(returned)
    expect(agentSession.getDraft()).toContain('「这段」')
    expect(openAgentAndFocus).toHaveBeenCalledTimes(1)
    expect(agentSession.getSnapshot().messages).toHaveLength(0)
  })
})
