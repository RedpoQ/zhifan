import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import {
  ExplainerDegradedNotice,
  ExplainerSummaryDegradedHint,
} from './ExplainerDegradedNotice'
import { describeExplainerDegradedReason } from './explainer-frame-protocol'

describe('ExplainerDegradedNotice（#884）', () => {
  it('把服务端降级原因码映射成用户可理解说明并保留核心语义', () => {
    const cases: Array<[string, string]> = [
      ['scene:relation:plot', '二维图示未生成'],
      ['scene:relation:variables', '参数关系图示未通过校验'],
      ['scene:process:entities', '流程时序图示未通过校验'],
      ['scene:trace:pointers', '步骤追踪图示未通过校验'],
      ['scene:kind', '交互图示未通过校验'],
      ['param:family', '参数交互演示未能完整生成'],
      ['mechanism:participants', '机制交互图示未能完整生成'],
      ['html:untrusted', '演示内容未通过安全校验'],
      ['retry:provider', '交互演示重试生成未成功'],
      ['demo:unknown-shape', '这次演示形态没能完整渲染'],
    ]

    for (const [reason, expected] of cases) {
      const copy = describeExplainerDegradedReason(reason)
      expect(copy.headline).toContain(expected)
      expect(copy.headline).toContain('已降级为可读内容')
      expect(copy.detail.length).toBeGreaterThan(0)
    }
  })

  it('reason 为空时不渲染任何提示；有 reason 且提供重新生成回调时给出可操作入口', () => {
    const { rerender } = render(
      <>
        <ExplainerDegradedNotice reason={null} testId="degraded" />
        <ExplainerSummaryDegradedHint reason={null} testId="hint" />
      </>,
    )
    expect(screen.queryByTestId('degraded')).toBeNull()
    expect(screen.queryByTestId('hint')).toBeNull()

    const onRegenerate = vi.fn()
    rerender(
      <>
        <ExplainerDegradedNotice
          reason="scene:relation:plot"
          testId="degraded"
          onRegenerate={onRegenerate}
        />
        <ExplainerSummaryDegradedHint reason="scene:relation:plot" testId="hint" />
      </>,
    )

    const notice = screen.getByTestId('degraded')
    expect(notice).toHaveAttribute('role', 'status')
    expect(notice).toHaveAttribute('aria-live', 'polite')
    expect(notice).toHaveAttribute('data-degraded-reason', 'scene:relation:plot')
    expect(notice).toHaveTextContent('二维图示未生成')

    fireEvent.click(screen.getByTestId('degraded-regenerate'))
    expect(onRegenerate).toHaveBeenCalledTimes(1)

    expect(screen.getByTestId('hint')).toHaveTextContent('以当前界面实际可见控件为准')
  })
})
