import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import path from 'node:path'

import { describe, expect, it, vi } from 'vitest'

import {
  VEGA_LITE_LIMITS,
  createOfflineVegaLoader,
  describeVegaLiteSpec,
  normalizeVegaLiteSvg,
  renderVegaLiteOffline,
} from './vega-lite-renderer'

const GOLDEN_PATH = path.resolve(process.cwd(), 'src/lib/visual/fixtures/bar-chart.golden.svg')

const BAR_SPEC = {
  description: '两类数值对比',
  width: 240,
  height: 120,
  data: {
    values: [
      { x: '甲', y: 1 },
      { x: '乙', y: 2 },
    ],
  },
  mark: 'bar',
  encoding: {
    x: { field: 'x', type: 'nominal', title: '类别' },
    y: { field: 'y', type: 'quantitative', title: '数量' },
  },
}

async function expectFallback(spec: unknown, reason: string | string[]) {
  const result = await renderVegaLiteOffline(spec)
  expect(result.status).toBe('fallback')
  if (result.status !== 'fallback') throw new Error('unreachable')
  if (Array.isArray(reason)) expect(reason).toContain(result.reason)
  else expect(result.reason).toBe(reason)
  expect(result.textAlternative.length).toBeGreaterThan(0)
  return result
}

describe('Vega-Lite 受控离线渲染', () => {
  it('同一 spec 输出稳定可复现，并匹配规范化黄金快照', async () => {
    const golden = readFileSync(GOLDEN_PATH, 'utf8')
    const first = await renderVegaLiteOffline(BAR_SPEC)
    const second = await renderVegaLiteOffline(BAR_SPEC)

    expect(first.status).toBe('rendered')
    expect(second.status).toBe('rendered')
    if (first.status !== 'rendered' || second.status !== 'rendered') return
    expect(first.svg).toBe(second.svg)
    expect(normalizeVegaLiteSvg(first.svg)).toBe(normalizeVegaLiteSvg(golden))
    expect(first.svg).toContain('<svg')
    expect(first.svg).not.toMatch(/<script|<image|<foreignObject|<iframe/i)
    expect(first.svg).not.toMatch(/\s(?:href|src)=/i)

    expect(first.textAlternative).toContain('两类数值对比')
    expect(first.textAlternative).toContain('图表类型：bar')
    expect(first.textAlternative).toContain('字段：x、y')
    expect(first.textAlternative).toContain('数据：2 行')
    expect(describeVegaLiteSpec(BAR_SPEC, '自定义文字替代')).toBe('自定义文字替代')
    expect(describeVegaLiteSpec(null)).toBe('图表')

    const withAlt = await renderVegaLiteOffline(BAR_SPEC, { textAlternative: '甲类 1，乙类 2' })
    expect(withAlt.textAlternative).toBe('甲类 1，乙类 2')
  })

  it('走 CSP 兼容解释器，不调用 Function 构造函数', async () => {
    const result = await (async () => {
      const originalFunction = globalThis.Function
      try {
        const blocked = function blockedFunctionConstructor(): never {
          throw new Error('Function constructor blocked')
        }
        globalThis.Function = blocked as unknown as FunctionConstructor
        return await renderVegaLiteOffline(BAR_SPEC)
      } finally {
        globalThis.Function = originalFunction
      }
    })()
    expect(result.status).toBe('rendered')
  })

  it('非法与越界输入显式返回可读文字降级，不抛宿主错误', async () => {
    const externalData = { ...BAR_SPEC, data: { url: 'https://example.com/data.json' } }
    await expectFallback(externalData, ['forbidden_key', 'external_reference_forbidden'])

    const externalText = { ...BAR_SPEC, description: '参考 https://example.com/chart' }
    await expectFallback(externalText, 'external_reference_forbidden')

    const tooLong = { ...BAR_SPEC, description: 'a'.repeat(VEGA_LITE_LIMITS.maxStringLength + 1) }
    await expectFallback(tooLong, 'string_too_long')

    const tooLarge = {
      ...BAR_SPEC,
      usermeta: Object.fromEntries(
        Array.from({ length: 18 }, (_, index) => [`k${index}`, 'a'.repeat(1900)]),
      ),
    }
    await expectFallback(tooLarge, 'spec_too_large')

    const tooManyRows = {
      ...BAR_SPEC,
      data: {
        values: Array.from({ length: VEGA_LITE_LIMITS.maxDataRows + 1 }, (_, index) => ({
          x: `r${index}`,
          y: index,
        })),
      },
    }
    await expectFallback(tooManyRows, 'max_data_rows_exceeded')

    let deep: unknown = 1
    for (let index = 0; index < VEGA_LITE_LIMITS.maxDepth + 2; index += 1) deep = [deep]
    await expectFallback({ ...BAR_SPEC, usermeta: { nested: deep } }, 'max_depth_exceeded')

    await expectFallback({ ...BAR_SPEC, mark: 'image' }, 'unsupported_mark')
    await expectFallback({ ...BAR_SPEC, mark: { type: 'bar', signal: 'x' } }, 'forbidden_key')
    await expectFallback({ encoding: {} }, 'spec_mark_missing')
    await expectFallback(null, 'spec_not_object')

    const circular: Record<string, unknown> = { mark: 'bar' }
    circular.self = circular
    await expectFallback(circular, 'spec_not_json')
  })

  it('禁止网络与外部 loader：渲染和降级路径都不发起 fetch', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    try {
      const rendered = await renderVegaLiteOffline(BAR_SPEC)
      expect(rendered.status).toBe('rendered')
      if (rendered.status === 'rendered') {
        expect(rendered.svg).not.toMatch(/<a\b|<image\b|\shref=|\ssrc=/i)
      }
      const external = await renderVegaLiteOffline({
        ...BAR_SPEC,
        data: { url: 'https://example.com/data.json' },
      })
      expect(external.status).toBe('fallback')
      expect(fetchMock).not.toHaveBeenCalled()
    } finally {
      vi.unstubAllGlobals()
    }

    const loader = createOfflineVegaLoader()
    await expect(loader.load('https://example.com/data.json')).rejects.toThrow(/blocked/)
    await expect(
      loader.sanitize('https://example.com/a.png', { context: 'dataflow', response: 'json' }),
    ).rejects.toThrow(/blocked/)
    await expect(loader.http('https://example.com/data.json', {})).rejects.toThrow(/blocked/)
    await expect(loader.file('/tmp/data.json')).rejects.toThrow(/blocked/)
    expect(fetchMock).not.toHaveBeenCalled()
  })
})

describe('Vega-Lite 合同一致性与空白图拦截', () => {
  it('合法柱状图与曲线图渲染并输出可审计 artifact digest', async () => {
    const bar = await renderVegaLiteOffline(BAR_SPEC)
    expect(bar.status).toBe('rendered')
    if (bar.status !== 'rendered') return
    expect(bar.artifactDigest).toMatch(/^[0-9a-f]{64}$/)
    expect(bar.artifactDigest).toBe(
      createHash('sha256').update(bar.svg, 'utf8').digest('hex'),
    )

    const lineSpec = {
      description: '趋势',
      data: { values: [{ x: 1, y: 1 }, { x: 2, y: 2 }] },
      mark: 'line',
      encoding: {
        x: { field: 'x', type: 'quantitative' },
        y: { field: 'y', type: 'quantitative' },
      },
    }
    const line = await renderVegaLiteOffline(lineSpec)
    expect(line.status).toBe('rendered')
    if (line.status !== 'rendered') return
    expect(line.svg).toContain('mark-line')
    expect(line.artifactDigest).toBe(
      createHash('sha256').update(line.svg, 'utf8').digest('hex'),
    )
  })

  it('空图形标记与零面积柱状图返回结构化空白图降级', async () => {
    const empty = await renderVegaLiteOffline({
      ...BAR_SPEC,
      data: { values: [] },
    })
    expect(empty.status).toBe('fallback')
    if (empty.status !== 'fallback') return
    expect(empty.reason).toBe('empty_chart')
    expect(empty.message.length).toBeGreaterThan(0)
    expect(empty.markDiagnostics?.visibleMarks).toBe(0)
    expect(empty.artifactDigest).toMatch(/^[0-9a-f]{64}$/)

    const zeroBars = await renderVegaLiteOffline({
      ...BAR_SPEC,
      data: { values: [{ x: '甲', y: 0 }, { x: '乙', y: 0 }] },
    })
    expect(zeroBars.status).toBe('fallback')
    if (zeroBars.status !== 'fallback') return
    expect(zeroBars.reason).toBe('empty_chart')
    expect(zeroBars.markDiagnostics?.marks).toBeGreaterThan(0)
    expect(zeroBars.markDiagnostics?.visibleMarks).toBe(0)
  })

  it('tooltip 支持范围与后端一致，未知字段与零像素组合被拒绝', async () => {
    const tooltip = {
      ...BAR_SPEC,
      mark: { type: 'bar', tooltip: true },
      encoding: { ...BAR_SPEC.encoding, tooltip: { content: 'data' } },
    }
    const rendered = await renderVegaLiteOffline(tooltip)
    expect(rendered.status).toBe('rendered')

    const badTooltip = {
      ...BAR_SPEC,
      encoding: { ...BAR_SPEC.encoding, tooltip: { content: 'expr' } },
    }
    await expectFallback(badTooltip, 'invalid_tooltip')

    const unknownKey = {
      ...BAR_SPEC,
      encoding: { ...BAR_SPEC.encoding, y: { ...BAR_SPEC.encoding.y, bogus: 1 } },
    }
    await expectFallback(unknownKey, 'unsupported_key')

    const barLog = {
      ...BAR_SPEC,
      encoding: { ...BAR_SPEC.encoding, y: { ...BAR_SPEC.encoding.y, scale: { type: 'log' } } },
    }
    await expectFallback(barLog, 'zero_pixel_combination')
  })
})

