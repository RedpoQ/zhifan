import { describe, expect, it } from 'vitest'

import {
  NOTE_QUIZ_BUBBLE_DISPLAY,
  PITFALL_ANCHOR_PREFIX,
  appendPitfallEntry,
  displayUserAgentMessage,
  hasPitfallEntry,
  noteQuizPrompt,
  parsePitfallEntries,
  pitfallAnchorLine,
  practicePitfallEntryText,
  removePitfallEntry,
} from './pitfall-notes'

describe('pitfall-notes（坑点笔记正文的唯一解析规则）', () => {
  it('锚点行格式只有一份，没有锚点时不写', () => {
    expect(pitfallAnchorLine({ page: 3, chunkId: 'chunk-7' })).toBe(
      `${PITFALL_ANCHOR_PREFIX}原文第 3 页 · 段落 chunk-7`,
    )
    expect(pitfallAnchorLine({ page: null, chunkId: null })).toBeNull()
  })

  it('按空行分块解析条目，锚点行不属于正文', () => {
    const body = [
      '- 相关性不等于因果性',
      '  出处：原文第 3 页 · 段落 chunk-7',
      '',
      '第二段理解：混杂因素会让两者同时变化。',
    ].join('\n')

    expect(parsePitfallEntries(body)).toEqual([
      {
        id: '0',
        text: '相关性不等于因果性',
        anchor: { page: 3, chunkId: 'chunk-7' },
      },
      {
        id: '1',
        text: '第二段理解：混杂因素会让两者同时变化。',
        anchor: null,
      },
    ])
  })

  it('认不出的锚点行不猜：条目照常显示，锚点为 null', () => {
    const entries = parsePitfallEntries('- 一条坑点\n  出处：某本书里')
    expect(entries).toHaveLength(1)
    expect(entries[0]?.text).toBe('一条坑点')
    expect(entries[0]?.anchor).toEqual({ page: null, chunkId: null })
  })

  it('追加带锚点的条目，空正文时不产生前导空行', () => {
    const once = appendPitfallEntry('', { text: '第一条', anchor: { page: 1, chunkId: 'c1' } })
    expect(once).toBe('- 第一条\n  出处：原文第 1 页 · 段落 c1')

    const twice = appendPitfallEntry(once, { text: '第二条', anchor: null })
    expect(twice).toBe(`${once}\n\n- 第二条`)
    expect(parsePitfallEntries(twice).map((entry) => entry.text)).toEqual(['第一条', '第二条'])
  })

  it('删除按 id 定位，其它块原样保留', () => {
    const body = ['- 甲', '', '- 乙', '  出处：原文第 2 页', '', '- 丙'].join('\n')
    const afterRemove = removePitfallEntry(body, '1')
    expect(parsePitfallEntries(afterRemove).map((entry) => entry.text)).toEqual(['甲', '丙'])
    expect(afterRemove).not.toContain('出处：')
  })

  it('练习条目按题干与要点整块精确匹配，相似题干不同要点不会误判', () => {
    const prompt = '相关性可以直接推导因果性吗？'
    const entry = practicePitfallEntryText(prompt, '相关性不等于因果性。')
    const differentTakeaway = practicePitfallEntryText(prompt, '观察性研究不能排除混杂。')
    expect(entry).toBe(`【练习复盘】${prompt}\n要点：相关性不等于因果性。`)

    const body = `我自己的段落。\n\n- ${entry}`
    expect(hasPitfallEntry(body, entry)).toBe(true)
    expect(hasPitfallEntry(body, differentTakeaway)).toBe(false)
    expect(hasPitfallEntry('我自己的段落。', entry)).toBe(false)
    expect(hasPitfallEntry('', entry)).toBe(false)
  })

  it('「按我的笔记考我」带上笔记正文并要求先不给答案，展示文案隐藏工程模板', () => {
    const prompt = noteQuizPrompt('- 相关性不等于因果性')
    expect(prompt).toContain('相关性不等于因果性')
    expect(prompt).toContain('挑出 3 处')
    expect(prompt).toContain('先不要给答案')

    expect(displayUserAgentMessage(prompt)).toBe(NOTE_QUIZ_BUBBLE_DISPLAY)
    expect(displayUserAgentMessage('为什么相关性不能推因果？')).toBe('为什么相关性不能推因果？')
  })

  it('纯 Markdown 标题块不计为坑点条目，删除其余条目时按原块定位', () => {
    const body = ['# 链式法则', '', '- 局部导数连乘容易消失', '', '# 残差连接', '', '- 提供直达梯度通道'].join('\n')
    const entries = parsePitfallEntries(body)
    expect(entries.map((entry) => entry.text)).toEqual(['局部导数连乘容易消失', '提供直达梯度通道'])
    const afterRemove = removePitfallEntry(body, entries[0]!.id)
    expect(afterRemove).toContain('# 链式法则')
    expect(afterRemove).not.toContain('局部导数连乘容易消失')
    expect(afterRemove).toContain('提供直达梯度通道')
  })
})
