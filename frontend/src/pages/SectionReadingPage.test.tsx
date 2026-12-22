/**
 * Issue #387：导入后不组织教学也能从大纲读到正文。
 *
 * 这个页面只按大纲已经给出的区间锚点取正文：不建学习单元、不建线程，也不提供
 * 「先自己复述」「AI 学习任务」这类需要章节的动作。
 *
 * Issue #1185：页面上只有一个写入动作「在此处学习」——用户点了才组织一次，然后落到
 * **当前这一章**的单元线程；不点就一个写请求都不发。
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation, useParams } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { LearningUnitResponse, SectionReadingResponse } from '@/lib/api-types'
import { findOrCreateUnitThread } from '@/lib/study-thread/open-unit-thread'
import { SectionReadingPage } from '@/pages/SectionReadingPage'

vi.mock('@/lib/api', () => ({
  getDocumentSectionReading: vi.fn(),
  generateLearningUnits: vi.fn(),
  getLearningUnits: vi.fn(),
}))

vi.mock('@/lib/study-thread/open-unit-thread', () => ({
  findOrCreateUnitThread: vi.fn(),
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
        <Route path="/threads/:threadId" element={<ThreadProbe />} />
      </Routes>
    </MemoryRouter>,
  )
}

function LocationProbe({ label }: { label: string }) {
  const location = useLocation()
  return <output data-testid="path">{`${label} ${location.pathname}`}</output>
}

/** 线程页只是一个落点探针：它报出这个线程的来源单元与阅读落点。 */
function ThreadProbe() {
  const { threadId } = useParams()
  const source = THREAD_SOURCES.get(threadId ?? '')
  return (
    <output data-testid="thread">
      {source ? `${threadId} 来源 ${source.unitId}` : threadId}
    </output>
  )
}

/** 假服务端：一个单元一条线程（复用裁决在真服务端的写事务里，#389）。 */
const THREAD_SOURCES = new Map<string, { unitId: string }>()

function serveThread(unit: { id: string }): string {
  const threadId = `thread-${unit.id}`
  if (!THREAD_SOURCES.has(threadId)) THREAD_SOURCES.set(threadId, { unitId: unit.id })
  return threadId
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

  it('sends no write request and opens no thread just by reading', async () => {
    renderPage(`/read/doc-1?section=${encodeURIComponent(SECTION_KEY)}`)
    await screen.findByRole('heading', { level: 2, name: '一、分层模型' })

    expect(screen.getByTestId('learn-here')).toHaveTextContent('在此处学习')
    expect(api.generateLearningUnits).not.toHaveBeenCalled()
    expect(findOrCreateUnitThread).not.toHaveBeenCalled()
  })
})

/** 第二章的正文：chunk-3、chunk-4 属于「二、传输层」。 */
const SECTION_KEY_TWO = '计算机网络基础 / 二、传输层'

const READING_TWO: SectionReadingResponse = {
  ...READING,
  sectionKey: SECTION_KEY_TWO,
  sectionTitle: '二、传输层',
  blocks: [
    {
      id: 'block_3',
      text: '传输层负责端到端的可靠交付。',
      section: SECTION_KEY_TWO,
      chunkIds: ['chunk-3', 'chunk-4'],
      locationType: 'logical',
      sources: [],
    },
  ],
}

function chapterUnit(
  id: string,
  sectionKey: string,
  chunkIds: string[],
): LearningUnitResponse {
  return {
    id,
    documentId: 'doc-1',
    title: sectionKey.split(' / ')[1] ?? sectionKey,
    summary: `${sectionKey} 摘要`,
    keyPoints: [],
    difficulties: [],
    sourceRefs: chunkIds.map((chunkId, index) => ({ page: 1, excerpt: `第${index + 1}段`, chunkId })),
    status: 'active',
    sectionKey,
  }
}

const CHAPTER_ONE = chapterUnit('lu-1', SECTION_KEY, ['chunk-1', 'chunk-2'])
const CHAPTER_TWO = chapterUnit('lu-2', SECTION_KEY_TWO, ['chunk-3', 'chunk-4'])

describe('learning here on a non-first chapter that is not organized yet', () => {
  beforeEach(() => {
    THREAD_SOURCES.clear()
    vi.mocked(api.getDocumentSectionReading).mockResolvedValue(READING_TWO)
    vi.mocked(api.generateLearningUnits).mockResolvedValue({
      documentId: 'doc-1',
      generated: 2,
      units: [CHAPTER_ONE, CHAPTER_TWO],
      created: 2,
    })
    vi.mocked(findOrCreateUnitThread).mockImplementation(async (unit) => serveThread(unit))
  })

  it('organizes once and lands in the thread of chapter two, not the first one', async () => {
    renderPage(`/read/doc-1?section=${encodeURIComponent(SECTION_KEY_TWO)}`)
    expect(await screen.findByRole('heading', { level: 2, name: '二、传输层' })).toBeInTheDocument()

    await userEvent.click(screen.getByTestId('learn-here'))

    // 落点就是第二章那条线程：线程的来源单元是 lu-2，不是第一章的 lu-1。
    await waitFor(() => expect(screen.getByTestId('thread')).toHaveTextContent('thread-lu-2 来源 lu-2'))
    expect(screen.getByTestId('thread')).not.toHaveTextContent('lu-1')
    expect(api.generateLearningUnits).toHaveBeenCalledTimes(1)
    // 选中的单元是第二章对应的那个，不是列表里的第一个。
    expect(vi.mocked(findOrCreateUnitThread).mock.calls.map(([unit]) => unit.id)).toEqual(['lu-2'])
    expect(THREAD_SOURCES.size).toBe(1)
  })

  it('writes once even when the action is clicked twice in a row', async () => {
    let release: (() => void) | undefined
    vi.mocked(api.generateLearningUnits).mockImplementation(
      () =>
        new Promise((resolve) => {
          release = () =>
            resolve({ documentId: 'doc-1', generated: 2, units: [CHAPTER_ONE, CHAPTER_TWO], created: 2 })
        }),
    )
    renderPage(`/read/doc-1?section=${encodeURIComponent(SECTION_KEY_TWO)}`)
    const action = await screen.findByTestId('learn-here')

    await userEvent.click(action)
    await userEvent.click(action)
    release?.()

    await waitFor(() => expect(screen.getByTestId('thread')).toHaveTextContent('thread-lu-2'))
    expect(api.generateLearningUnits).toHaveBeenCalledTimes(1)
    expect(findOrCreateUnitThread).toHaveBeenCalledTimes(1)
    // 重复点击没有多出第二条线程。
    expect(THREAD_SOURCES.size).toBe(1)
  })

  it('stays on the chapter with a readable reason when organizing fails', async () => {
    vi.mocked(api.generateLearningUnits).mockRejectedValue(new Error('文档还未完成解析，请稍后再试'))
    renderPage(`/read/doc-1?section=${encodeURIComponent(SECTION_KEY_TWO)}`)

    await userEvent.click(await screen.findByTestId('learn-here'))

    const alert = await screen.findByTestId('learn-here-error')
    expect(alert).toHaveTextContent('文档还未完成解析，请稍后再试')
    expect(findOrCreateUnitThread).not.toHaveBeenCalled()
    // 失败后仍在这一章的正文里，有重试与继续阅读两条出口。
    expect(screen.getByRole('heading', { level: 2, name: '二、传输层' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '重试' })).toBeInTheDocument()
    fireEvent.click(screen.getByTestId('learn-here-continue-reading'))
    expect(await screen.findByTestId('learn-here')).toBeInTheDocument()
  })

  it('opens no thread when this chapter ends up without a unit', async () => {
    vi.mocked(api.generateLearningUnits).mockResolvedValue({
      documentId: 'doc-1',
      generated: 1,
      units: [CHAPTER_ONE],
    })
    renderPage(`/read/doc-1?section=${encodeURIComponent(SECTION_KEY_TWO)}`)

    await userEvent.click(await screen.findByTestId('learn-here'))

    expect(await screen.findByTestId('learn-here-error')).toHaveTextContent('没有生成这一章对应的学习单元')
    expect(findOrCreateUnitThread).not.toHaveBeenCalled()
  })
})
