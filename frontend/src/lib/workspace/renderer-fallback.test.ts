import { describe, expect, it } from 'vitest'

import { createWorkspaceContentRegistry } from '@/components/workspace-host/registry'
import {
  EXPLAINER_RENDERER_ORDER,
  RENDERER_FALLBACK_REASONS,
  RENDERER_KINDS,
  rendererChainLabel,
  selectArtifactRenderer,
  type ArtifactRendererFacts,
} from '@/lib/workspace/renderer-fallback'

const facts = (overrides: Partial<ArtifactRendererFacts> = {}): ArtifactRendererFacts => ({
  artifactId: 'art_1',
  revision: 3,
  html: '<html><body><h1>讲解</h1></body></html>',
  summaryMarkdown: '## 讲解\n\n要点',
  blocks: [{ kind: 'steps', text: '第一步' }],
  degraded: false,
  degradationReason: null,
  textAlternative: null,
  ...overrides,
})

describe('统一 renderer 选择与降级链', () => {
  it('受控 HTML 可用时选它，链上只有一级，不算降级', () => {
    const selection = selectArtifactRenderer(facts())

    expect(selection.renderer).toBe('controlled_html')
    expect(selection.degraded).toBe(false)
    expect(selection.reason).toBeNull()
    expect(rendererChainLabel(selection)).toBe('controlled_html')
  })

  it('没有 HTML 时降级到 OpenUI 静态块，并保留服务端给的降级理由原文', () => {
    const selection = selectArtifactRenderer(
      facts({ html: '', degradationReason: 'demoFallbackReason:shape', degraded: true }),
    )

    expect(selection.renderer).toBe('openui')
    expect(selection.degraded).toBe(true)
    expect(selection.reason).toBe('demoFallbackReason:shape')
    expect(selection.chain.map((attempt) => attempt.reason)).toEqual([
      'no-renderable-content',
      null,
    ])
  })

  it('客户端挂不上受控 HTML 时按 renderer-unavailable 跳过，而不是说工件没内容', () => {
    const selection = selectArtifactRenderer(facts(), {
      available: ['openui', 'text'],
    })

    expect(selection.renderer).toBe('openui')
    expect(selection.chain[0]).toEqual({
      renderer: 'controlled_html',
      status: 'skipped',
      reason: 'renderer-unavailable',
    })
    expect(selection.reason).toBe('renderer-unavailable')
  })

  it('三种 renderer 都不可用时报 no-renderable-content，不抛错', () => {
    const selection = selectArtifactRenderer(facts({ html: '', blocks: [], summaryMarkdown: '' }))

    expect(selection.renderer).toBeNull()
    expect(selection.degraded).toBe(true)
    expect(selection.reason).toBe('no-renderable-content')
    expect(rendererChainLabel(selection)).toBe('controlled_html>openui>text')
  })

  it('只有摘要时直接落到文字 renderer', () => {
    const selection = selectArtifactRenderer(
      facts({ html: '', blocks: [], summaryMarkdown: '## 只有文字' }),
    )

    expect(selection.renderer).toBe('text')
    expect(rendererChainLabel(selection)).toBe('controlled_html>openui>text')
  })

  it('切换 renderer 不改身份：同一工件与 revision 原样带出', () => {
    const first = selectArtifactRenderer(facts())
    const second = selectArtifactRenderer(facts({ html: '' }))
    const third = selectArtifactRenderer(facts({ html: '', blocks: [], summaryMarkdown: '' }))

    expect(second.identity).toEqual(first.identity)
    expect(third.identity).toEqual(first.identity)
    expect(identityKeys(first)).toEqual(identityKeys(third))
    expect(first.renderer).not.toBe(third.renderer)
  })

  it('降级与失败都不产出完成状态：选择结果里没有这类字段', () => {
    const selection = selectArtifactRenderer(
      facts({ html: '', blocks: [], summaryMarkdown: '', degraded: true }),
    )

    expect(Object.keys(selection).sort()).toEqual([
      'chain',
      'degraded',
      'identity',
      'reason',
      'renderer',
    ])
    expect(Object.keys(selection.identity).sort()).toEqual(['artifactId', 'revision'])
  })

  it('renderer 种类与降级原因词表与后端逐项一致的长度', () => {
    expect([...RENDERER_KINDS]).toEqual(['openui', 'controlled_html', 'static_svg', 'text'])
    expect([...RENDERER_FALLBACK_REASONS]).toEqual([
      'renderer-unavailable',
      'renderer-failed',
      'no-renderable-content',
      'text-incomplete',
    ])
    for (const candidate of EXPLAINER_RENDERER_ORDER) {
      expect(RENDERER_KINDS).toContain(candidate)
    }
  })

  it('注册表为可登记的内容类型声明 renderer，不猜其它类型', () => {
    const registry = createWorkspaceContentRegistry({
      openui: { resolveArtifact: async () => null },
    })

    expect(registry.get('explainer')?.rendererKind).toBe('controlled_html')
    expect(registry.get('openui')?.rendererKind).toBe('openui')
    expect(registry.get('note')?.rendererKind).toBeUndefined()
    expect(registry.get('review')?.rendererKind).toBeUndefined()
  })
})

function identityKeys(selection: ReturnType<typeof selectArtifactRenderer>): string {
  return `${selection.identity.artifactId}@${selection.identity.revision}`
}
