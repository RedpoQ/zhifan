/**
 * 下一步条：失败态整条不渲染（宁可不显示，也不猜）。
 */

import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'

import type { NextStep } from '@/lib/workspace/next-step'

import { NextStepBar } from './NextStepBar'

/** 保留的文案：步骤条的无障碍名（调用方声明的事实来源）；步骤标签是 fixture 数据。 */
const COPY = { barLabel: '只来自当前已加载的事实' }

const NEXT: NextStep = {
  id: 'next:unit_2',
  label: '下一个单元',
  content: { kind: 'reading', documentId: 'doc_1', unitId: 'unit_2' },
}

describe('NextStepBar', () => {
  it('没有步骤（失败/未知/未加载）时整条不渲染', () => {
    const onOpen = vi.fn()
    const { container, rerender } = render(<NextStepBar steps={null} onOpen={onOpen} />)
    expect(container).toBeEmptyDOMElement()
    expect(screen.queryByTestId('next-step-bar')).toBeNull()

    rerender(<NextStepBar steps={[]} onOpen={onOpen} />)
    expect(container).toBeEmptyDOMElement()
    expect(onOpen).not.toHaveBeenCalled()
  })

  it('有步骤时每个步骤是一个真实按钮，点击交出内容引用', () => {
    const onOpen = vi.fn()
    render(<NextStepBar steps={[NEXT]} onOpen={onOpen} />)

    const bar = screen.getByTestId('next-step-bar')
    expect(bar).toHaveAccessibleName(expect.stringContaining(COPY.barLabel))

    fireEvent.click(screen.getByRole('button', { name: NEXT.label }))
    expect(onOpen).toHaveBeenCalledWith(NEXT)
  })
})

describe('页面链接步骤', () => {
  const ROUTE_STEP: NextStep = {
    id: 'note-review:start',
    label: '这条笔记还没有复习任务',
    to: '/review',
  }

  it('没有路由上下文时退回普通锚点（不抛错、不造假动作）', () => {
    const onOpen = vi.fn()
    render(<NextStepBar steps={[ROUTE_STEP]} onOpen={onOpen} />)

    const link = screen.getByRole('link', { name: '这条笔记还没有复习任务' })
    expect(link).toHaveAttribute('href', '/review')
    expect(screen.queryByRole('button')).toBeNull()
    expect(onOpen).not.toHaveBeenCalled()
  })

  it('有路由上下文时是站内链接，而不是整页刷新', () => {
    const onOpen = vi.fn()
    render(
      <MemoryRouter>
        <NextStepBar steps={[ROUTE_STEP]} onOpen={onOpen} />
      </MemoryRouter>,
    )

    expect(screen.getByRole('link')).toHaveAttribute('href', '/review')
    expect(onOpen).not.toHaveBeenCalled()
  })
})
