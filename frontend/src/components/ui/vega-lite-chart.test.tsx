import { render, screen, waitFor } from '@testing-library/react'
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
