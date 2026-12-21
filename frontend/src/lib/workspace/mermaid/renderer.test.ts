import mermaid from 'mermaid'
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

  it('不受支持的语句在进入 Mermaid 前返回稳定错误码', async () => {
    const renderSpy = vi.spyOn(mermaid, 'render')
    try {
      for (const source of [
        'flowchart TD\nA--B\n',
        'flowchart TD\nA[a|b] --> B\n',
        'sequenceDiagram\nparticipant A\nloop L\nelse X\nA->>A: x\nend\n',
      ]) {
        const result = await renderMermaidDeterministic(source)
        expect(result).toMatchObject({ ok: false, diagnostic: { code: 'unsupported_statement' } })
      }
      expect(renderSpy).not.toHaveBeenCalled()
    } finally {
      renderSpy.mockRestore()
    }
  })

  it('受控语句子集都能被 renderer 渲染', async () => {
    for (const source of [
      'flowchart TD\nA<-->B\n',
      'flowchart TD\nA---B\n',
      'flowchart TD\nA--oB\n',
      'flowchart TD\nA~~~B\n',
      'flowchart TD\nA["a|b(c)"] --> B\n',
      'sequenceDiagram\nparticipant A\nalt X\nA->>A: x\nelse Y\nA->>A: y\nend\n',
      'sequenceDiagram\nparticipant A\npar X\nA->>A: x\nand Y\nA->>A: y\nend\n',
      'sequenceDiagram\nparticipant A\ncritical X\nA->>A: x\noption Y\nA->>A: y\nend\n',
    ]) {
      const result = await renderMermaidDeterministic(source)
      expect(result.ok).toBe(true)
    }
  })

  it('renderer 异常不向诊断消息泄露原始底层异常', async () => {
    const renderSpy = vi.spyOn(mermaid, 'render').mockRejectedValueOnce(new Error('SECRET_STACK_TRACE'))
    try {
      const result = await renderMermaidDeterministic('flowchart TD\nA --> B\n')
      expect(result).toMatchObject({
        ok: false,
        diagnostic: {
          code: 'render_failed',
          textAlternative: 'flowchart TD\nA --> B',
        },
      })
      if (result.ok) return
      expect(result.diagnostic.message).not.toContain('SECRET_STACK_TRACE')
      expect(result.diagnostic.message).not.toContain('Error:')
    } finally {
      renderSpy.mockRestore()
    }
  })
})
