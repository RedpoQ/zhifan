import { describe, expect, it } from 'vitest'

import {
  MERMAID_DIAGNOSTIC_CODES,
  MERMAID_DIAGNOSTIC_COPY,
  MERMAID_LIMITS,
  MERMAID_SCHEMA_REF,
  MERMAID_VALIDATION_CODES,
  assertSafeMermaidSvg,
  isMermaidDiagnosticCode,
  mermaidDiagnosticCopy,
  mermaidTextAlternative,
  validateMermaidSource,
} from './contract'

describe('受控 Mermaid 文本 DSL 契约', () => {
  it('规范化合法流程图并统计节点与边', () => {
    const first = validateMermaidSource('flowchart TD\r\n  A[开始] --> B{判断}\r\n  B -->|是| C[结束]\r\n\r\n')
    const second = validateMermaidSource('flowchart TD\r\n  A[开始] --> B{判断}\r\n  B -->|是| C[结束]\r\n\r\n')
    expect(first).toEqual(second)
    expect(first.ok).toBe(true)
    if (!first.ok) return
    expect(first.source).toBe('flowchart TD\n  A[开始] --> B{判断}\n  B -->|是| C[结束]\n')
    expect(first.diagramType).toBe('flowchart')
    expect(first.nodeCount).toBe(3)
    expect(first.edgeCount).toBe(2)
    expect(first.textAlternative).toBe(first.source.trim())
  })

  it('接受受限时序图并统计参与者与消息', () => {
    const source = 'sequenceDiagram\n  participant A as 用户\n  participant B as 系统\n  A->>B: 请求\n  B-->>A: 响应\n'
    const result = validateMermaidSource(source)
    expect(result).toMatchObject({
      ok: true,
      diagramType: 'sequence',
      nodeCount: 2,
      edgeCount: 2,
      source,
    })
    expect(MERMAID_SCHEMA_REF).toBe('mermaid_text_dsl_v1')
    expect(MERMAID_LIMITS.renderTimeoutMs).toBeGreaterThan(0)
  })

  it.each([
    ['', 'empty_source'],
    ['x'.repeat(MERMAID_LIMITS.maxSourceLength + 1), 'source_too_long'],
    ['flowchart TD\nA-->B\u0000', 'control_character'],
    ['%%{init: {"securityLevel":"loose"}}%%\nflowchart TD\nA-->B\n', 'directive_not_allowed'],
    ['---\nconfig:\n  securityLevel: loose\n---\nflowchart TD\nA-->B\n', 'frontmatter_not_allowed'],
    ['flowchart TD\nA-->B\nclick A "https://evil.example/x"\n', 'external_url_not_allowed'],
    ['flowchart TD\nA-->B\nclick A callback\n', 'link_not_allowed'],
    ['flowchart TD\nA[<img src=x onerror=alert(1)>] --> B\n', 'markup_not_allowed'],
    ['flowchart TD\nA[url(https://evil.example/font.woff)] --> B\n', 'external_url_not_allowed'],
    ['flowchart TD\nA[data:text/html,<b>x</b>] --> B\n', 'external_url_not_allowed'],
    ['flowchart TD\nA-->B\nsecurityLevel: loose\n', 'dangerous_config_not_allowed'],
    ['pie title X\n', 'unsupported_diagram_type'],
    ['flowchart TD\nA -->\n', 'unsupported_statement'],
    ['sequenceDiagram\nA->>B without colon\n', 'unsupported_statement'],
    ['flowchart TD\nA--B\n', 'unsupported_statement'],
    ['flowchart TD\nA==B\n', 'unsupported_statement'],
    ['flowchart TD\nA<--B\n', 'unsupported_statement'],
    ['flowchart TD\nA[] --> B\n', 'unsupported_statement'],
    ['flowchart TD\nA[""] --> B\n', 'unsupported_statement'],
    ['flowchart TD\nA[a|b] --> B\n', 'unsupported_statement'],
    ['flowchart TD\nA[a"b] --> B\n', 'unsupported_statement'],
    ['flowchart TD\nA[a(b] --> B\n', 'unsupported_statement'],
    ['sequenceDiagram\nparticipant A\nloop L\nelse X\nA->>A: x\nend\n', 'unsupported_statement'],
    ['sequenceDiagram\nparticipant A\nalt X\nand Y\nA->>A: x\nend\n', 'unsupported_statement'],
    ['sequenceDiagram\nparticipant A\ncritical X\nelse Y\nA->>A: x\nend\n', 'unsupported_statement'],
  ] as const)('拒绝非法/危险源码：%s', (source, code) => {
    const result = validateMermaidSource(source)
    expect(result.ok).toBe(false)
    if (result.ok) return
    expect(result.diagnostic.code).toBe(code)
  })

  it('受控语句与 renderer 子集一致：支持箭头、引号标签与匹配的块分支', () => {
    for (const source of [
      'flowchart TD\nA<-->B\n',
      'flowchart TD\nA---B\n',
      'flowchart TD\nA-.->B\n',
      'flowchart TD\nA==>B\n',
      'flowchart TD\nA--oB\n',
      'flowchart TD\nA--xB\n',
      'flowchart TD\nA~~~B\n',
      'flowchart TD\nA["a|b(c)"] --> B\n',
      'sequenceDiagram\nparticipant A\nalt X\nA->>A: x\nelse Y\nA->>A: y\nend\n',
      'sequenceDiagram\nparticipant A\npar X\nA->>A: x\nand Y\nA->>A: y\nend\n',
      'sequenceDiagram\nparticipant A\ncritical X\nA->>A: x\noption Y\nA->>A: y\nend\n',
    ]) {
      const result = validateMermaidSource(source)
      expect(result.ok).toBe(true)
      if (result.ok) expect(result.source).toBe(source)
    }
  })

  it('诊断码有稳定集合与面向学习者的降级文案', () => {
    expect(MERMAID_VALIDATION_CODES).toHaveLength(18)
    expect(new Set(MERMAID_DIAGNOSTIC_CODES).size).toBe(MERMAID_DIAGNOSTIC_CODES.length)
    for (const code of MERMAID_DIAGNOSTIC_CODES) {
      expect(isMermaidDiagnosticCode(code)).toBe(true)
      const copy = mermaidDiagnosticCopy(code)
      expect(copy).toBe(MERMAID_DIAGNOSTIC_COPY[code])
      expect(copy.length).toBeGreaterThan(0)
      expect(copy).toMatch(/[\u4e00-\u9fff]/)
    }
    expect(isMermaidDiagnosticCode('unknown_code')).toBe(false)
    expect(isMermaidDiagnosticCode(42)).toBe(false)
  })

  it('限制源长度、节点、边、标签长度与时序嵌套', () => {
    const chain = `flowchart TD\n${Array.from({ length: MERMAID_LIMITS.maxNodes }, (_, index) => `N${index} --> N${index + 1}`).join('\n')}`
    expect(validateMermaidSource(chain)).toMatchObject({
      ok: false,
      diagnostic: { code: 'node_limit_exceeded' },
    })
    const edges = `flowchart TD\n${Array.from({ length: MERMAID_LIMITS.maxEdges + 1 }, () => 'A --> B').join('\n')}`
    expect(validateMermaidSource(edges)).toMatchObject({
      ok: false,
      diagnostic: { code: 'edge_limit_exceeded' },
    })
    const longLabel = `flowchart TD\nA[${'x'.repeat(MERMAID_LIMITS.maxLabelLength + 1)}] --> B\n`
    expect(validateMermaidSource(longLabel)).toMatchObject({
      ok: false,
      diagnostic: { code: 'label_too_long' },
    })
    const deep = `sequenceDiagram\nparticipant A\n${'loop 深层\n'.repeat(9)}A->>A: hi\n${'end\n'.repeat(9)}`
    expect(validateMermaidSource(deep)).toMatchObject({
      ok: false,
      diagnostic: { code: 'depth_limit_exceeded' },
    })
  })

  it('文字替代有界且非字符串为空', () => {
    expect(mermaidTextAlternative(null)).toBe('')
    expect(mermaidTextAlternative(' x ')).toBe('x')
    expect(mermaidTextAlternative('x'.repeat(MERMAID_LIMITS.maxSourceLength + 10))).toHaveLength(
      MERMAID_LIMITS.maxSourceLength,
    )
  })

  it('输出白名单拒绝脚本、外链、图片、CSS 资源与超限 SVG', () => {
    const safe = '<svg xmlns="http://www.w3.org/2000/svg"><text>开始</text></svg>'
    expect(assertSafeMermaidSvg(safe)).toBeNull()
    for (const unsafe of [
      '<svg><script>alert(1)</script></svg>',
      '<svg><a href="https://evil.example">x</a></svg>',
      '<svg><image href="https://evil.example/x.png"/></svg>',
      '<svg style="background:url(https://evil.example/x.png)"></svg>',
      '<svg><text onclick="alert(1)">x</text></svg>',
      `<svg>${'x'.repeat(MERMAID_LIMITS.maxOutputLength + 1)}</svg>`,
    ]) {
      expect(assertSafeMermaidSvg(unsafe)?.code).toMatch(/unsafe_output|output_limit_exceeded/)
    }
  })
})
