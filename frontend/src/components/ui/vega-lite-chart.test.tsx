import { createHash } from 'node:crypto'

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { VegaLiteChart } from './vega-lite-chart'

const BAR_SPEC = {
  description: '两类数值对比',
  width: 240,
  height: 120,
  data: { values: [{ x: '甲', y: 1 }, { x: '乙', y: 2 }] },
  mark: 'bar',
  encoding: {
    x: { field: 'x', type: 'nominal' },
    y: { field: 'y', type: 'quantitative' },
  },
}

describe('VegaLiteChart 显式渲染入口', () => {
  it('渲染受控 spec 为静态 SVG 图片并提供 alt 文字替代', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    try {
      render(<VegaLiteChart spec={BAR_SPEC} title="对比图" />)
      const image = await screen.findByTestId('vega-lite-svg')
      expect(image).toHaveAttribute('alt', '两类数值对比；图表类型：bar；字段：x、y；数据：2 行')
      expect(image.getAttribute('src')).toMatch(/^data:image\/svg\+xml;charset=utf-8,/)
      expect(screen.getByText('对比图')).toBeInTheDocument()
      expect(screen.queryByTestId('vega-lite-fallback')).not.toBeInTheDocument()
      expect(fetchMock).not.toHaveBeenCalled()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('非法输入降级为文字说明，不抛错也不联网', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    try {
      render(
        <VegaLiteChart
          spec={{ ...BAR_SPEC, data: { url: 'https://example.com/data.json' } }}
          textAlternative="甲类 1，乙类 2"
        />,
      )
      const fallback = await screen.findByTestId('vega-lite-fallback')
      expect(fallback).toHaveTextContent('甲类 1，乙类 2')
      expect(fallback.getAttribute('data-fallback-reason')).toBeTruthy()
      await waitFor(() => expect(screen.queryByTestId('vega-lite-svg')).not.toBeInTheDocument())
      expect(fetchMock).not.toHaveBeenCalled()
    } finally {
      vi.unstubAllGlobals()
    }
  })
})

describe('VegaLiteChart 空白图降级与 artifact digest', () => {
  it('渲染结果暴露可审计 artifact digest', async () => {
    render(<VegaLiteChart spec={BAR_SPEC} />)
    const image = await screen.findByTestId('vega-lite-svg')
    const digest = image.getAttribute('data-artifact-digest')
    expect(digest).toMatch(/^[0-9a-f]{64}$/)
    const src = image.getAttribute('src') ?? ''
    const svg = decodeURIComponent(src.slice(src.indexOf(',') + 1))
    expect(digest).toBe(createHash('sha256').update(svg, 'utf8').digest('hex'))
  })

  it('空白图返回结构化降级状态并暴露原因与 digest', async () => {
    render(<VegaLiteChart spec={{ ...BAR_SPEC, data: { values: [] } }} />)
    const fallback = await screen.findByTestId('vega-lite-fallback')
    expect(fallback.getAttribute('data-fallback-reason')).toBe('empty_chart')
    expect(fallback.getAttribute('data-artifact-digest')).toMatch(/^[0-9a-f]{64}$/)
    expect(screen.queryByTestId('vega-lite-svg')).not.toBeInTheDocument()
  })
})



describe('VegaLiteChart 降级体验（#1144）', () => {
  it('降级文案面向学习者且不暴露底层英文异常，提供继续阅读与可选重新生成入口', async () => {
    const onRegenerate = vi.fn()
    const spec = { ...BAR_SPEC, data: { url: 'https://example.com/data.json' } }
    const { rerender } = render(
      <VegaLiteChart spec={spec} textAlternative="甲类 1，乙类 2" onRegenerate={onRegenerate} />,
    )
    const fallback = await screen.findByTestId('vega-lite-fallback')
    const degraded = screen.getByTestId('vega-lite-degraded')
    expect(degraded).toHaveAttribute('data-degraded-reason', 'forbidden_key')
    const status = screen.getByRole('status')
    expect(status).toHaveTextContent('图表包含不受支持的设置')
    expect(status).toHaveTextContent('已降级为文字说明')
    expect(status).not.toHaveTextContent('forbidden_key')
    expect(status).not.toHaveTextContent('controlled subset')
    expect(fallback).toHaveTextContent('甲类 1，乙类 2')

    fireEvent.click(screen.getByTestId('vega-lite-continue'))
    expect(document.activeElement).toBe(fallback)

    fireEvent.click(screen.getByTestId('vega-lite-regenerate'))
    expect(onRegenerate).toHaveBeenCalledTimes(1)

    rerender(<VegaLiteChart spec={spec} textAlternative="甲类 1，乙类 2" />)
    expect(screen.queryByTestId('vega-lite-regenerate')).not.toBeInTheDocument()
  })
})
