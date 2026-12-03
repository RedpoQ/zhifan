/**
 * Issue #387：导入后不组织教学也能从大纲读到正文。
 *
 * 这个页面只按大纲已经给出的区间锚点取正文：不建学习单元、不建线程，也不提供
 * 「先自己复述」「AI 学习任务」这类需要章节的动作。
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { SectionReadingResponse } from '@/lib/api-types'
import { SectionReadingPage } from '@/pages/SectionReadingPage'

vi.mock('@/lib/api', () => ({
  getDocumentSectionReading: vi.fn(),
}))

import * as api from '@/lib/api'

const SECTION_KEY = '计算机网络基础 / 一、分层模型'

const READING: SectionReadingResponse = {
  documentId: 'doc-1',
  sectionKey: SECTION_KEY,
  sectionTitle: '一、分层模型',
  contentRevisionId: 'rev_a',
  documentTitle: '计算机网络基础',
  status: 'RESOLVED',
  limitations: ['文本型阅读；标题和表格以基础文本结构展示，不还原原始版面。'],
  blocks: [
    {
      id: 'block_1',
      text: '网络分层把通信问题拆成若干可独立演进的层。',
      section: SECTION_KEY,
      chunkIds: ['chunk-1'],
      locationType: 'logical',
      sources: [
        {
          quote: '网络分层把通信问题拆成若干可独立演进的层。',
          locator: { format: 'markdown', lines1BasedHalfOpen: [3, 4] },
        },
      ],
    },
  ],
}

function renderPage(entry: string) {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/read/:documentId" element={<SectionReadingPage />} />
        <Route path="/analysis/:documentId" element={<LocationProbe label="学习地图" />} />
      </Routes>
    </MemoryRouter>,
  )
}

function LocationProbe({ label }: { label: string }) {
  const location = useLocation()
  return <output data-testid="path">{`${label} ${location.pathname}`}</output>
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.getDocumentSectionReading).mockResolvedValue(READING)
})

describe('reading one outline section before teaching exists', () => {
  it('reads the section body by its anchor without any unit identity', async () => {
    renderPage(`/read/doc-1?section=${encodeURIComponent(SECTION_KEY)}`)

    expect(await screen.findByRole('heading', { level: 2, name: '一、分层模型' })).toBeInTheDocument()
    await waitFor(() =>
      expect(api.getDocumentSectionReading).toHaveBeenCalledWith('doc-1', SECTION_KEY),
    )
    expect(screen.getByTestId('section-reading')).toBeInTheDocument()
    expect((await screen.findAllByText(/网络分层把通信问题拆成若干可独立演进的层/)).length).toBeGreaterThan(0)
    expect(document.querySelector('[data-reading-body-status="loaded"]')).not.toBeNull()
    // 正文与来源都来自持久化结构，不是前端拼装。
    expect(screen.getByText(/原文依据与逻辑位置/)).toBeInTheDocument()
    expect(screen.getByText(/内容修订：rev_a/)).toBeInTheDocument()
    // 需要章节的动作不出现：这一段还没有学习单元。
    expect(screen.queryByRole('link', { name: /先自己复述一遍/ })).toBeNull()
    expect(screen.queryByRole('link', { name: /AI 学习任务/ })).toBeNull()
    // 回学习地图的显式出口一直在。
    expect(screen.getByRole('link', { name: /返回学习地图/ })).toBeInTheDocument()
  })

  it('shows the read failure with a retry instead of an empty body', async () => {
    vi.mocked(api.getDocumentSectionReading).mockRejectedValue(new Error('该区间不在资料的当前结构中。'))
    renderPage(`/read/doc-1?section=${encodeURIComponent('不存在的章节')}`)

    expect(await screen.findByRole('alert')).toHaveTextContent('该区间不在资料的当前结构中。')
    fireEvent.click(screen.getByRole('button', { name: /重新尝试/ }))
    await waitFor(() => expect(api.getDocumentSectionReading).toHaveBeenCalledTimes(2))
  })

  it('falls back to the learning map when the link carries no anchor', async () => {
    renderPage('/read/doc-1')

    expect(await screen.findByTestId('path')).toHaveTextContent('学习地图 /analysis/doc-1')
    expect(api.getDocumentSectionReading).not.toHaveBeenCalled()
  })
})
