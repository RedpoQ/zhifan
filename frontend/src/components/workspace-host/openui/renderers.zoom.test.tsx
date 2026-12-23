import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { createOpenUIState } from '@/lib/workspace/openui/state'
import { OpenUIBlock } from './renderers'

describe('OpenUI diagram and plot zoom lightbox', () => {
  it('preserves full node/edge labels in SVG titles and opens expanded diagram lightbox', () => {
    const longNodeLabel = '这是一段超过十二个字符的结构图节点名称用于验证完整展示'
    const longEdgeLabel = '这是一条超过十二个字符的关系标签'
    const node = {
      id: 'd1',
      component: 'diagram' as const,
      props: {
        title: '传播路径图',
        nodes: [
          { id: 'a', label: longNodeLabel },
          { id: 'b', label: '输出层' },
        ],
        edges: [{ from: 'a', to: 'b', label: longEdgeLabel }],
      },
    }

    render(
      <OpenUIBlock
        node={node}
        state={createOpenUIState({ artifactId: 'a1', revision: 1 })}
        documentNodes={[node]}
        handlers={{ local: vi.fn(), submit: vi.fn() }}
      />,
    )

    const inlineDiagram = screen.getByTestId('openui-diagram')
    expect(inlineDiagram.textContent).toContain(longNodeLabel)
    expect(inlineDiagram.textContent).toContain(longEdgeLabel)

    const trigger = screen.getByTestId('openui-diagram-zoom')
    trigger.focus()
    fireEvent.click(trigger)

    expect(screen.getByTestId('openui-diagram-expanded')).toBeInTheDocument()
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.queryByTestId('openui-diagram-lightbox')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })

  it('opens plot zoom lightbox and zooms cleanly', () => {
    const node = {
      id: 'p1',
      component: 'plot' as const,
      props: {
        title: '梯度衰减曲线',
        xLabel: '网络层数',
        yLabel: '梯度幅值',
        xMin: 0,
        xMax: 10,
        yMin: 0,
        yMax: 1,
        points: [
          { x: 0, y: 1 },
          { x: 10, y: 0.1 },
        ],
      },
    }

    render(
      <OpenUIBlock
        node={node}
        state={createOpenUIState({ artifactId: 'a1', revision: 1 })}
        documentNodes={[node]}
        handlers={{ local: vi.fn(), submit: vi.fn() }}
      />,
    )

    fireEvent.click(screen.getByTestId('openui-plot-zoom'))
    expect(screen.getByTestId('openui-plot-expanded')).toBeInTheDocument()
    fireEvent.click(screen.getByTestId('openui-plot-lightbox-in'))
    expect(screen.getByTestId('openui-plot-lightbox-level')).toHaveTextContent('125%')
  })
})
