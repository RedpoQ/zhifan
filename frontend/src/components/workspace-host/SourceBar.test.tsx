/**
 * 来源条：只放真实字段、说清能不能回到阅读位置。
 *
 * 这些断言对应 `docs/ux/DESIGN_A_CONTENT_FIRST.md` §2.3：来源条是**陈述**，不是导航。
 * 但「不可点击」不能写成「没有可跳转的来源路由」——那个路由真实存在
 * （`routes/index.tsx` 的 `read/:documentId/:unitId`）。所以这里固定两类真实情况：
 * 有阅读位置时给一个回看链接；没有时说**真实原因**。
 */

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import { sourceBarLinkState } from '@/lib/workspace/source-link-state'

import { SourceBar } from './SourceBar'

/** 来源条的字段与状态都是测试数据；原因句由唯一入口 `sourceBarLinkState` 产出。 */
const DOC = '线性代数讲义'
const UNIT = '第二单元 · 修订 r7'
const STATUS = '无法定位原文'
const NOT_LINKABLE = '只有文档级定位，没有单元定位'
/** 已下线的假事实（反向断言）。 */
const RETIRED_REASON = '没有可跳转的来源路由'

describe('SourceBar', () => {
  it('渲染真实字段，并省略空字段而不是留占位符', () => {
    render(
      <SourceBar
        segments={[
          { key: 'document', text: DOC },
          { key: 'unit', text: UNIT, testId: 'unit-segment' },
          { key: 'missing', text: null },
          { key: 'blank', text: '   ' },
        ]}
      />,
    )

    const bar = screen.getByTestId('source-bar')
    expect(bar).toHaveTextContent(DOC)
    expect(bar).toHaveTextContent(UNIT)
    expect(screen.getByTestId('unit-segment')).toHaveTextContent(UNIT)
    // 空字段整段省略：只有两个真实片段，没有空占位符。
    expect(screen.queryByText('unknown')).toBeNull()
    expect(bar.querySelectorAll(':scope > div > span').length).toBe(2)
  })

  it('有阅读位置时给一个「回到原文」链接，且仍声明它只用于回看', () => {
    render(
      <MemoryRouter>
        <SourceBar
          segments={[{ key: 'document', text: DOC }]}
          to="/read/doc_1/unit_1"
        />
      </MemoryRouter>,
    )

    const bar = screen.getByTestId('source-bar')
    // 真实链接：`/read/:documentId/:unitId` 这个路由确实存在。
    expect(screen.getByTestId('source-bar-link')).toHaveAttribute(
      'href',
      '/read/doc_1/unit_1',
    )
    // 仍然只陈述来源：只有一个回看链接，没有第二个导航动作（P-17）。
    expect(bar.querySelectorAll('a, button')).toHaveLength(1)
    const expected = sourceBarLinkState({ inRouter: true, to: '/read/doc_1/unit_1' })
    expect(screen.getByTestId('source-bar-static')).toHaveTextContent(expected.reason)
    expect(bar).toHaveAttribute('title', expected.reason)
  })

  it('没有阅读位置时不说「没有路由」，而说这一条来源为什么没有', () => {
    render(
      <SourceBar
        segments={[{ key: 'document', text: '线性代数讲义' }]}
        notLinkableReason="只有文档级定位，没有单元定位"
      />,
    )

    const bar = screen.getByTestId('source-bar')
    expect(bar.querySelectorAll('a, button, [role="link"], [role="button"]')).toHaveLength(0)
    const reason = screen.getByTestId('source-bar-static')
    const expected = sourceBarLinkState({ inRouter: true, notLinkableReason: NOT_LINKABLE })
    expect(reason).toHaveTextContent(expected.reason)
    // 假事实不再出现：路由是有的，只是这一条来源没有可回看的位置。
    expect(reason).not.toHaveTextContent(RETIRED_REASON)
    expect(bar).toHaveAttribute('title', expected.reason)
  })

  it('缺省原因也说真实情况，不把「没有阅读位置」说成「没有路由」', () => {
    render(<SourceBar segments={[{ key: 'document', text: DOC }]} />)

    const reason = screen.getByTestId('source-bar-static')
    expect(reason).toHaveTextContent(sourceBarLinkState({ inRouter: true }).reason)
    expect(reason).not.toHaveTextContent(RETIRED_REASON)
  })

  it('渲染宿主没有路由时不渲染链接，也不声称「没有路由可去」', () => {
    // 工作区渲染器可能在无 Router 的宿主里渲染（测试直接渲染渲染器）：`<Link>` 会抛错。
    render(<SourceBar segments={[{ key: 'document', text: DOC }]} to="/read/doc_1/unit_1" />)

    expect(screen.getByTestId('source-bar').querySelectorAll('a, button')).toHaveLength(0)
    expect(screen.getByTestId('source-bar-static')).toHaveTextContent(
      sourceBarLinkState({ inRouter: false, to: '/read/doc_1/unit_1' }).reason,
    )
  })

  it('状态位只在真实状态存在时渲染', () => {
    const { rerender } = render(
      <SourceBar segments={[{ key: 'document', text: DOC }]} status={null} />,
    )
    expect(screen.queryByTestId('source-bar-status')).toBeNull()

    rerender(
      <SourceBar segments={[{ key: 'document', text: DOC }]} status={STATUS} />,
    )
    expect(screen.getByTestId('source-bar-status')).toHaveTextContent(STATUS)
  })

  it('长来源字段完整换行而不是被截断', () => {
    const longScope = `范围：resource_section（contentRevisionId=${'revision-'.repeat(12)}）`
    render(<SourceBar segments={[{ key: 'scope', text: longScope, testId: 'long-scope' }]} />)

    const segment = screen.getByTestId('long-scope')
    expect(segment).toHaveTextContent(longScope)
    expect(segment.className).not.toContain('truncate')
    expect(segment.className).toContain('break-words')
  })

  it('没有任何真实字段时整条不渲染', () => {
    const { container } = render(<SourceBar segments={[{ key: 'document', text: '' }]} />)
    expect(container).toBeEmptyDOMElement()
    expect(screen.queryByTestId('source-bar')).toBeNull()
  })
})
