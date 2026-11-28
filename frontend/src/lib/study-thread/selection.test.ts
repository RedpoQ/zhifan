import { beforeEach, describe, expect, it } from 'vitest'

import {
  QUOTE_MAX_LENGTH,
  anchorFromNode,
  anchorLabel,
  normalizeQuote,
  readQuoteWithin,
} from './selection'

function selectText(element: Element) {
  const range = document.createRange()
  range.selectNodeContents(element)
  const selection = window.getSelection()
  selection?.removeAllRanges()
  selection?.addRange(range)
}

beforeEach(() => {
  window.getSelection()?.removeAllRanges()
  document.body.innerHTML = ''
})

describe('划词选区读取（#216 S3）', () => {
  it('规整空白、去掉首尾，并按上限截断', () => {
    expect(normalizeQuote('  相关性\n\n不等于   因果 ')).toBe('相关性 不等于 因果')
    expect(normalizeQuote('   ')).toBe('')
    const long = 'a'.repeat(QUOTE_MAX_LENGTH + 40)
    const normalized = normalizeQuote(long)
    expect(normalized).toHaveLength(QUOTE_MAX_LENGTH)
    expect(normalized.endsWith('…')).toBe(true)
  })

  it('从原文段落落点读出页码与 chunk（DOM 事实，不猜）', () => {
    const article = document.createElement('article')
    article.innerHTML = `
      <section>
        <span id="chunk-chunk-7"></span>
        <h3 data-block-location-status="page:3">PDF 页 3</h3>
        <pre>相关性只衡量协同变化。</pre>
      </section>
    `
    document.body.appendChild(article)
    const pre = article.querySelector('pre')!

    expect(anchorFromNode(pre.firstChild)).toEqual({ page: 3, chunkId: 'chunk-7' })
    expect(anchorLabel({ page: 3, chunkId: 'chunk-7' })).toBe('原文第 3 页 · 段落 chunk-7')
  })

  it('幻灯片用同一个读数；逻辑段落没有页码就是 null', () => {
    const article = document.createElement('article')
    article.innerHTML = `
      <section><h3 data-block-location-status="slide:2">幻灯片 2</h3><pre>要点</pre></section>
      <section><pre>逻辑段落</pre></section>
    `
    document.body.appendChild(article)
    const blocks = article.querySelectorAll('pre')

    expect(anchorFromNode(blocks[0]!.firstChild).page).toBe(2)
    expect(anchorFromNode(blocks[1]!.firstChild)).toEqual({ page: null, chunkId: null })
    expect(anchorLabel({ page: null, chunkId: null })).toBeNull()
  })

  it('选区在范围外或为空时不返回引文', () => {
    const inside = document.createElement('div')
    inside.textContent = '这段在范围里'
    const outside = document.createElement('p')
    outside.textContent = '这段在范围外'
    document.body.append(inside, outside)

    selectText(inside)
    expect(readQuoteWithin(inside)?.quote).toBe('这段在范围里')

    selectText(outside)
    expect(readQuoteWithin(inside)).toBeNull()

    window.getSelection()?.removeAllRanges()
    expect(readQuoteWithin(inside)).toBeNull()
  })
})
