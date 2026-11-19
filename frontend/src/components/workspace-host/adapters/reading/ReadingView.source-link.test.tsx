/**
 * 阅读视图的来源条**接线**：阅读标签里不给 router 出口。
 *
 * 为什么单独成文件：`ReadingView.next-step.test.tsx` 直接渲染渲染器（**没有**
 * Router），那里的「来源条没有可点元素」锁定的是无路由宿主的情形；这里补的是
 * **有路由宿主**里的同一结论——工作区里的阅读标签已经在这次的阅读位置上，来源条
 * 指向自身的「回到原文」既是冗余动作，也会把 App 从 `/learning` 导到独立页
 * `ReadingPage`（`routes/index.tsx` 的 `read/:documentId/:unitId`），绕过
 * `lib/workspace/open-content.ts`「对象一律以标签打开」的规则。
 *
 * 同时要锁住一条不许回退的事实：来源条**不可点**不等于「没有可跳转的来源路由」，
 * 所以真实原因必须写出来（这次的位置就在手边、导航由工作区的标签承担），
 * 而不是退回旧文案。
 */

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getLearningUnitReading, getLearningUnits } from '@/lib/api'
import type { ReadingResponse } from '@/lib/api-types'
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
  limitations: [],
  blocks: [],
}

/** 保留的文案（唯一来源）：来源条的原因句；资料名是 fixture 数据。 */
const COPY = {
  inPlace: '已经在这次的阅读位置',
  noRoute: '没有可跳转的来源路由',
}

const CONTENT: ContentRef = { kind: 'reading', documentId: 'doc_1', unitId: 'unit_1' }
const INIT = { paneId: 'pane_1', tabId: 'tab_1' }

beforeEach(() => {
  vi.mocked(getLearningUnitReading).mockReset()
  vi.mocked(getLearningUnitReading).mockResolvedValue(READING)
  vi.mocked(getLearningUnits).mockReset()
  vi.mocked(getLearningUnits).mockResolvedValue({ documentId: 'doc_1', units: [], total: 0 })
  workspaceStore.reset()
})

describe('阅读来源条不承担导航', () => {
  it('有路由的宿主里也不给「回到原文」路由链接：已经在这次的阅读位置', async () => {
    const adapter = createReadingAdapter(INIT)
    render(
      <MemoryRouter>
        <ReadingView content={CONTENT} paneId={INIT.paneId} tabId={INIT.tabId} active adapter={adapter} />
      </MemoryRouter>,
    )
    await adapter.load(CONTENT)

    const bar = await screen.findByTestId('source-bar')
    // 有 Router 也不能出现路由出口：整个来源条里零个链接 / 按钮。
    expect(bar.querySelectorAll('a, button, [role="link"], [role="button"]')).toHaveLength(0)
    expect(screen.queryByTestId('source-bar-link')).toBeNull()
    expect(bar).not.toHaveAttribute('href')

    const reason = screen.getByTestId('source-bar-static')
    // 不许退回假事实「没有可跳转的来源路由」：原因是这次的阅读位置就在手边。
    expect(reason).not.toHaveTextContent(COPY.noRoute)
    expect(reason).toHaveTextContent(COPY.inPlace)
    // 来源字段照旧是真实字段。
    expect(bar).toHaveTextContent(READING.documentTitle)
    adapter.release()
  })
})
