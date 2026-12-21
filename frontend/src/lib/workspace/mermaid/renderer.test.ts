import { describe, expect, it, vi } from 'vitest'

import { renderMermaidDeterministic } from './renderer'

describe('Mermaid 确定性离线渲染', () => {
  it('本地渲染流程图并生成稳定规范化 SVG 快照', async () => {
    const source = 'flowchart TD\n  A[开始] --> B{判断}\n  B -->|是| C[结束]\n'
    const first = await renderMermaidDeterministic(source)
    const second = await renderMermaidDeterministic(source)
    expect(first.ok).toBe(true)
    if (!first.ok || !second.ok) return
    expect(second.svg).toBe(first.svg)
    expect(first.diagramType).toContain('flowchart')
    expect(first.normalizedSource).toBe(source)
    expect(first.svg).toContain('<svg')
    expect(first.svg).not.toMatch(/https?:\/\/(?!www\.w3\.org\/2000\/svg)/i)
    expect({ ...first, warnings: [] }).toMatchSnapshot()
  })

  it('本地渲染时序图并保持确定性', async () => {
    const source = 'sequenceDiagram\n  participant A as 用户\n  participant B as 系统\n  A->>B: 请求\n  B-->>A: 响应\n'
    const first = await renderMermaidDeterministic(source)
    const second = await renderMermaidDeterministic(source)
    expect(first.ok).toBe(true)
    if (!first.ok || !second.ok) return
    expect(second.svg).toBe(first.svg)
    expect(first.diagramType).toContain('sequence')
    expect(first.svg).not.toMatch(/<a\b|<image\b|href=|url\(/i)
    expect({ ...first, warnings: [] }).toMatchSnapshot()
  })

  it('渲染过程不发起网络请求也不产生外链或脚本节点', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    try {
      const result = await renderMermaidDeterministic('flowchart TD\nA[开始] --> B[结束]\n')
      expect(result.ok).toBe(true)
      if (!result.ok) return
      expect(fetchMock).not.toHaveBeenCalled()
      expect(result.svg).not.toMatch(/<script|<foreignObject|on[a-z]+\s*=|href=/i)
      expect(result.svg.replaceAll('http://www.w3.org/2000/svg', '')).not.toMatch(/https?:\/\//i)
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('非法与危险源码在进入 Mermaid 前被显式拒绝', async () => {
    const rejected = await renderMermaidDeterministic(
      '%%{init: {"securityLevel":"loose"}}%%\nflowchart TD\nA-->B\n',
    )
    expect(rejected).toMatchObject({
      ok: false,
      diagnostic: {
        code: 'directive_not_allowed',
        textAlternative: '%%{init: {"securityLevel":"loose"}}%%\nflowchart TD\nA-->B',
      },
    })
  })
})
