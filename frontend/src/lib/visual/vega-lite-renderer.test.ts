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
