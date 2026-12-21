import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import {
  ExplainerDegradedNotice,
  ExplainerSummaryDegradedHint,
} from './ExplainerDegradedNotice'
import { ExplainerSandboxFrame } from './ExplainerSandboxFrame'
import {
  describeExplainerDegradedReason,
  EXPLAINER_FRAME_DEFAULT_HEIGHT,
  parseExplainerSnapshotMessage,
} from './explainer-frame-protocol'

describe('ExplainerDegradedNotice（#884）', () => {
  it('把服务端降级原因码映射成用户可理解说明并保留核心语义', () => {
    const cases: Array<[string, string]> = [
      ['scene:relation:plot', '二维图示未生成'],
      ['scene:relation:variables', '参数关系图示未通过校验'],
      ['scene:process:entities', '流程时序图示未通过校验'],
      ['scene:trace:pointers', '步骤追踪图示未通过校验'],
      ['scene:vector:domain', '二维向量图示未通过校验'],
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

  it('能力缺口降级原因显示既有降级提示与核心语义', () => {
    render(
      <ExplainerDegradedNotice
        reason="capability:capability_unavailable"
        testId="capability-degraded"
      />,
    )
    const notice = screen.getByTestId('capability-degraded')
    expect(notice).toHaveAttribute('data-degraded-reason', 'capability:capability_unavailable')
    expect(notice).toHaveTextContent('当前渲染能力不支持这次图解')
    expect(notice).toHaveTextContent('已降级为可读内容')
  })

  it('reason 为空时不渲染；有 reason 时状态区与可聚焦重新生成按钮分离（按钮不在 role="status" 内）', () => {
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
    expect(notice).toHaveAttribute('data-degraded-reason', 'scene:relation:plot')
    expect(notice).toHaveTextContent('二维图示未生成')

    const status = screen.getByRole('status')
    expect(notice.contains(status)).toBe(true)
    expect(status).toHaveAttribute('aria-live', 'polite')

    const button = screen.getByTestId('degraded-regenerate')
    expect(button.closest('[role="status"]')).toBeNull()
    fireEvent.click(button)
    expect(onRegenerate).toHaveBeenCalledTimes(1)

    expect(screen.getByTestId('hint')).toHaveTextContent('以当前界面实际可见控件为准')
  })
})

describe('parseExplainerSnapshotMessage 与同实例 srcDoc 复位（#884）', () => {
  it('忽略非对象、错误 type、非字符串/空白 summary 等畸形快照 payload，并支持 snapshot.markdown 回退', () => {
    for (const bad of [
      null,
      undefined,
      'text',
      123,
      [],
      { type: 'other', summary: 'x' },
      { type: 'zhifan:explainer:snapshot' },
      { type: 'zhifan:explainer:snapshot', summary: 42 },
      { type: 'zhifan:explainer:snapshot', summary: '   \n\t  ' },
      { type: 'zhifan:explainer:snapshot', summary: null, snapshot: null },
      { type: 'zhifan:explainer:snapshot', summary: '', snapshot: { markdown: '   ' } },
      { type: 'zhifan:explainer:snapshot', summary: '', snapshot: [] },
    ]) {
      expect(parseExplainerSnapshotMessage(bad)).toBeNull()
    }

    expect(
      parseExplainerSnapshotMessage({
        type: 'zhifan:explainer:snapshot',
        summary: '  ## 状态  ',
        requestId: '  req-1  ',
      }),
    ).toEqual({ summary: '## 状态', requestId: 'req-1' })

    expect(
      parseExplainerSnapshotMessage({
        type: 'zhifan:explainer:snapshot',
        snapshot: { markdown: '## 来自 snapshot.markdown' },
        requestId: 99,
      }),
    ).toEqual({ summary: '## 来自 snapshot.markdown', requestId: null })
  })

  it('同一个 iframe 实例的 html/srcDoc 变化时原地复位高度（不依赖卸载重挂载）', () => {
    const { rerender } = render(
      <ExplainerSandboxFrame
        title="演示"
        html="<html><head></head><body><p>v1</p></body></html>"
        testId="sandbox-frame"
      />,
    )

    const frameBefore = screen.getByTestId('sandbox-frame') as HTMLIFrameElement
    const fakeWin = { postMessage: vi.fn() } as unknown as Window
    Object.defineProperty(frameBefore, 'contentWindow', {
      configurable: true,
      get: () => fakeWin,
    })

    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'zhifan:explainer-height', height: 920 },
          source: fakeWin,
          origin: 'null',
        }),
      )
    })
    expect(frameBefore.style.height).toBe('920px')

    rerender(
      <ExplainerSandboxFrame
        title="演示"
        html="<html><head></head><body><p>v2</p></body></html>"
        testId="sandbox-frame"
      />,
    )

    const frameAfter = screen.getByTestId('sandbox-frame') as HTMLIFrameElement
    expect(frameAfter).toBe(frameBefore)
    expect(frameAfter.style.height).toBe(`${EXPLAINER_FRAME_DEFAULT_HEIGHT}px`)
  })
})
