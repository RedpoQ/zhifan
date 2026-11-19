/**
 * 阅读视图的来源条与下一步条（PR1）。
 *
 * - 来源条只显示 `ReadingResponse` 里真实存在的字段，且没有可点元素；
 * - 下一步条只从**已加载**的兄弟单元派生；兄弟单元读取失败时整条不渲染。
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
      section: '第一节',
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
/** 保留的文案：来源状态位/链接名是用户可见的固定句式；其余按 fixture 数据断言。 */
const COPY = { limitations: '有 1 条限制说明', unlocatable: '无法定位原文' }
const UNIT_LINE = `${READING.unitTitle} · 修订 ${READING.contentRevisionId}`

const CONTENT: ContentRef = { kind: 'reading', documentId: 'doc_1', unitId: 'unit_1' }
const INIT = { paneId: 'pane_1', tabId: 'tab_1' }

function renderReading() {
  const adapter = createReadingAdapter(INIT)
  const view = render(
    <ReadingView content={CONTENT} paneId={INIT.paneId} tabId={INIT.tabId} active adapter={adapter} />,
  )
  return { adapter, view }
}

function workspaceTabs() {
  const state = workspaceStore.getSnapshot()
  return Object.values(state.layout.panes).flatMap((pane) => pane.tabs)
}

beforeEach(() => {
  vi.mocked(getLearningUnitReading).mockReset()
  vi.mocked(getLearningUnitReading).mockResolvedValue(READING)
  vi.mocked(getLearningUnits).mockReset()
  vi.mocked(getLearningUnits).mockResolvedValue({ documentId: 'doc_1', units: UNITS, total: 2 })
  workspaceStore.reset()
})

describe('阅读来源条', () => {
  it('显示资料标题、单元与修订，并保留 reading-meta 钩子', async () => {
    const { adapter } = renderReading()
    await adapter.load(CONTENT)

    const bar = await screen.findByTestId('source-bar')
    expect(bar).toHaveTextContent(READING.documentTitle)
    expect(bar).toHaveTextContent(UNIT_LINE)
    // 限制说明是真实状态：只报条数，不展开成装饰卡。
    expect(screen.getByTestId('source-bar-status')).toHaveTextContent(COPY.limitations)
    expect(screen.getByTestId('reading-meta')).toHaveTextContent(UNIT_LINE)
    // 不可点：来源条里没有链接或按钮。
    expect(bar.querySelectorAll('a, button')).toHaveLength(0)
  })

  it('UNLOCATABLE 时状态位写明无法定位原文', async () => {
    vi.mocked(getLearningUnitReading).mockResolvedValue({
      ...READING,
      status: 'UNLOCATABLE',
      blocks: [],
      limitations: [],
    })
    const { adapter } = renderReading()
    await adapter.load(CONTENT)

    expect(await screen.findByTestId('source-bar-status')).toHaveTextContent(COPY.unlocatable)
  })
})

describe('阅读下一步条', () => {
  it('只从已加载的兄弟单元派生，点击把下一个单元开成 reading 标签', async () => {
    const { adapter } = renderReading()
    await adapter.load(CONTENT)

    // 右侧只有一个动作入口（下一步/上一步是同一个位置），且从不渲染禁用占位。
    const nextArea = await screen.findByTestId('reading-context-next')
    const next = within(nextArea).getByRole('button')
    expect(within(nextArea).getAllByRole('button')).toHaveLength(1)

    fireEvent.click(next)

    await waitFor(() =>
      expect(workspaceTabs().map((tab) => tab.content)).toContainEqual({
        kind: 'reading',
        documentId: 'doc_1',
        unitId: 'unit_2',
      }),
    )
  })

  it('兄弟单元读取失败时整条不渲染（失败不是进展）', async () => {
    vi.mocked(getLearningUnits).mockRejectedValue(new Error('单元列表不可用'))
    const { adapter } = renderReading()
    await adapter.load(CONTENT)

    // 正文照常渲染，来源条也在；只有下一步条不出现。
    await waitFor(() =>
      expect(screen.getByTestId('reading-view')).toHaveTextContent(READING.blocks[0]!.text),
    )
    expect(screen.getByTestId('source-bar')).toBeInTheDocument()
    await waitFor(() => expect(getLearningUnits).toHaveBeenCalledWith('doc_1'))
    expect(screen.queryByTestId('next-step-bar')).toBeNull()
  })
})
