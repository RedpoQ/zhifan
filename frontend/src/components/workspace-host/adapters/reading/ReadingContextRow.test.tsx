/**
 * 工作区阅读标签的横条精简（方案 A）。
 *
 * 目标是把工作区从「页面大标题 + 标签条 + 来源条 + 阅读视图自己的标题行 + 正文 +
 * 底部满宽下一步条」降到「标签条 + 一行上下文（+ 可选的引用跳转行）」，
 * 所以这里断言的是**结构与层级**，不靠像素：
 *
 * 1. 上下文只有一行：`h-8`（32px）、无底色、无边框，分隔符是静态文本不是导航；
 * 2. 底部不再有满宽 `NextStepBar` 整条，下一步只出现在这一行右侧；
 * 3. `ⓘ` 默认折叠，点开才看到限制说明与「为什么不可点击」的真实原因；
 * 4. 阅读视图里资料名只出现一次（旧的「阅读 / 提取正文」标题行已删）；
 * 5. 没有可派生的动作时右侧为空，不渲染任何占位。
 *
 * 既有断言（`ReadingView.test.tsx` / `ReadingView.next-step.test.tsx` /
 * `ReadingView.source-link.test.tsx` / `SourceBar.test.tsx`）一条不改：本条横条
 * 仍然保留 `source-bar` / `source-bar-status` / `source-bar-static` /
 * `reading-meta` 这些钩子，只是把它们排进一行、把长句折进 `ⓘ`。
 */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getLearningUnitReading, getLearningUnits } from '@/lib/api'
import type { LearningUnitResponse, ReadingResponse } from '@/lib/api-types'
import type { ContentRef } from '@/lib/workspace/content-ref'
import { workspaceStore } from '@/lib/workspace/workspace-store'
import { ReadingView } from './ReadingView'
import { createReadingAdapter } from './reading-adapter'

vi.mock('@/lib/api', () => ({
  getLearningUnitReading: vi.fn(),
  getLearningUnits: vi.fn(),
}))

const READING: ReadingResponse = {
  documentId: 'doc_1',
  learningUnitId: 'unit_1',
  contentRevisionId: 'rev_a',
  documentTitle: '测试资料',
  unitTitle: '第一单元',
  status: 'RESOLVED',
  limitations: ['部分段落缺少页码'],
  blocks: [
    {
      id: 'block_1',
      text: '第一段正文',
      section: null,
      chunkIds: ['chunk_1'],
      locationType: 'page',
      number: 2,
      sources: [],
    },
  ],
}

function unit(id: string, title: string): LearningUnitResponse {
  return {
    id,
    documentId: 'doc_1',
    title,
    summary: '',
    keyPoints: [],
    difficulties: [],
    sourceRefs: [],
    status: 'active',
  }
}

const UNITS = [unit('unit_1', '第一单元'), unit('unit_2', '第二单元')]
/**
 * 保留的文案（唯一来源）：来源状态位与“为什么不可点击”的原因是用户可见的固定句式；
 * 资料名/单元行来自 fixture 数据，测试按同一份数据拼出期望值。
 */
const COPY = {
  limitations: '有 1 条限制说明',
  inPlace: '已经在这次的阅读位置',
  retiredTitle: '提取正文（不是原件）',
  nextUnit: '下一个单元',
  noMoreUnit: '无更多单元',
  noMore: '没有更多',
}
const UNIT_LINE = `${READING.unitTitle} · 修订 ${READING.contentRevisionId}`

const CONTENT: ContentRef = { kind: 'reading', documentId: 'doc_1', unitId: 'unit_1' }
const INIT = { paneId: 'pane_1', tabId: 'tab_1' }

function renderReading() {
  const adapter = createReadingAdapter(INIT)
  render(
    <ReadingView content={CONTENT} paneId={INIT.paneId} tabId={INIT.tabId} active adapter={adapter} />,
  )
  return adapter
}

beforeEach(() => {
  vi.mocked(getLearningUnitReading).mockReset()
  vi.mocked(getLearningUnitReading).mockResolvedValue(READING)
  vi.mocked(getLearningUnits).mockReset()
  vi.mocked(getLearningUnits).mockResolvedValue({ documentId: 'doc_1', units: UNITS, total: 2 })
  workspaceStore.reset()
})

describe('工作区阅读上下文行', () => {
  it('只有一行：32px、无底色无边框、分隔符是静态文本', async () => {
    const adapter = renderReading()
    await adapter.load(CONTENT)

    const row = await screen.findByTestId('reading-context-row')
    const view = screen.getByTestId('reading-view')

    // 正文之上第一层就是这个上下文行，没有第二个标题行/说明行。
    expect(view.firstElementChild).toBe(row)
    expect(view.querySelectorAll('header')).toHaveLength(0)
    expect(screen.getAllByTestId('reading-context-row')).toHaveLength(1)
    expect(screen.getAllByTestId('source-bar')).toHaveLength(1)

    // 高度契约用类名锁定：h-8 = 32px；整行没有底色、没有边框、没有圆角。
    expect(row).toHaveClass('h-8')
    expect(row.className).not.toMatch(/\bbg-/)
    expect(row.className).not.toMatch(/\bborder(-|\b)/)

    // 两段真实字段之间只有一个静止的分隔符，它不可点也不是导航层级。
    // （`aria-hidden` 里也包括 ⓘ 的图标，所以按文本只数分隔符。）
    const separators = Array.from(row.querySelectorAll('[aria-hidden="true"]')).filter(
      (element) => element.textContent === '›',
    )
    expect(separators).toHaveLength(1)

    // 来源字段本身仍然不可点（不承诺跳转）。
    const bar = screen.getByTestId('source-bar')
    expect(bar.querySelectorAll('a, button, [role="link"], [role="button"]')).toHaveLength(0)
    expect(bar).toHaveTextContent(READING.documentTitle)
    expect(bar).toHaveTextContent(UNIT_LINE)
  })

  it('底部不再有满宽的下一步整条，动作只在这一行右侧', async () => {
    const adapter = renderReading()
    await adapter.load(CONTENT)

    const row = await screen.findByTestId('reading-context-row')
    // 底部满宽条整条消失（不是变空，而是不渲染）。
    expect(screen.queryByTestId('next-step-bar')).toBeNull()

    const right = within(row).getByTestId('reading-context-next')
    expect(right).toHaveClass('ml-auto')
    const next = within(right).getByRole('button', { name: COPY.nextUnit })
    expect(next).toBeInTheDocument()
  })

  it('ⓘ 默认折叠，点开才显示限制说明与真实原因', async () => {
    const adapter = renderReading()
    await adapter.load(CONTENT)

    const details = await screen.findByTestId('reading-context-details')
    const info = screen.getByRole('button', { name: '来源说明' })

    // 默认折叠：面板带 hidden、按钮报告 aria-expanded=false，且折叠时不可见。
    expect(info).toHaveAttribute('aria-expanded', 'false')
    expect(details).toHaveAttribute('hidden')
    expect(details).not.toBeVisible()
    // 折叠不占高度：面板是绝对定位的浮层，不把这一行撑成两行。
    expect(details).toHaveClass('absolute')

    fireEvent.click(info)

    expect(info).toHaveAttribute('aria-expanded', 'true')
    expect(details).not.toHaveAttribute('hidden')
    expect(details).toBeVisible()
    // 展开的是原先横条上的长句：状态位 + 为什么不可点击。
    expect(within(details).getByTestId('source-bar-status')).toHaveTextContent(COPY.limitations)
    expect(within(details).getByTestId('source-bar-static')).toHaveTextContent(COPY.inPlace)

    fireEvent.click(info)
    expect(details).not.toBeVisible()
  })

  it('资料名只有一份：旧的「阅读 / 提取正文」标题行不再渲染', async () => {
    const adapter = renderReading()
    await adapter.load(CONTENT)

    const view = await screen.findByTestId('reading-view')
    expect(within(view).getAllByText(READING.documentTitle as string)).toHaveLength(1)
    // 正文里没有第二个「资料名」标题层级。
    expect(view.querySelectorAll('h1, h2')).toHaveLength(0)
    expect(screen.queryByText(COPY.retiredTitle)).toBeNull()
  })

  it('读取中不渲染空的上下文行或标题行占位', () => {
    renderReading()

    expect(screen.queryByTestId('reading-context-row')).toBeNull()
    expect(screen.queryByTestId('source-bar')).toBeNull()
    expect(screen.queryByText(COPY.retiredTitle)).toBeNull()
  })

  it('没有可派生动作时右侧为空，不留占位', async () => {
    vi.mocked(getLearningUnits).mockRejectedValue(new Error('单元列表不可用'))
    const adapter = renderReading()
    await adapter.load(CONTENT)

    const row = await screen.findByTestId('reading-context-row')
    await waitFor(() => expect(getLearningUnits).toHaveBeenCalledWith('doc_1'))

    // 右侧整块不渲染：没有空容器、没有「无更多单元」这类占位文案。
    expect(screen.queryByTestId('reading-context-next')).toBeNull()
    expect(row.querySelectorAll('button')).toHaveLength(1) // 只有 ⓘ
    expect(row).not.toHaveTextContent(COPY.noMoreUnit)
    expect(row).not.toHaveTextContent(COPY.noMore)
    // 上下文行本身照常（来源事实与失败无关）。
    expect(row).toHaveTextContent(READING.documentTitle as string)
  })
})
