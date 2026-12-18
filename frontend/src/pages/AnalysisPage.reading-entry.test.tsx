/**
 * Issue #945：资料导入后直接呈现阅读与按章节学习入口。
 *
 * 首屏先给「已导入，可以阅读」与两个清晰选择：直接阅读原文、按章节学习。
 * 阅读只读正文，不建单元、不建线程、不调模型；按章节学习是显式组织动作。
 */

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as api from '@/lib/api'
import type {
  DocumentDetailResponse,
  GenerateLearningUnitsResponse,
  LearningUnitResponse,
  TeachingCoverageSection,
  TeachingOutlineResponse,
} from '@/lib/api-types'
import { documentSectionReadingPath } from '@/lib/routes'
import { findOrCreateUnitThread } from '@/lib/study-thread/open-unit-thread'
import { resetUnitsPolicyCache } from '@/lib/units-policy'
import { AnalysisPage } from '@/pages/AnalysisPage'

vi.mock('@/lib/api', () => ({
  generateLearningUnits: vi.fn(),
  getDocumentById: vi.fn(),
  getLearningUnits: vi.fn(),
  getTeachingOutline: vi.fn(),
  getUnitsPolicy: vi.fn(async () => ({ onDemand: true })),
  getWeaknessItems: vi.fn(),
  reprocessDocument: vi.fn(),
}))

vi.mock('@/lib/study-thread/open-unit-thread', () => ({
  findOrCreateUnitThread: vi.fn(),
}))

const DOCUMENT: DocumentDetailResponse = {
  id: 'doc-1',
  title: '计算机网络基础',
  fileName: 'network.md',
  pageCount: 1,
  chunkCount: 6,
  status: 'ready',
  createdAt: '2026-11-10T00:00:00Z',
}

function section(overrides: Partial<TeachingCoverageSection>): TeachingCoverageSection {
  return {
    key: 'network / 一、分层模型',
    title: '一、分层模型',
    section: 'network / 一、分层模型',
    chunkIds: ['chunk-1', 'chunk-2'],
    charCount: 40,
    pageStart: 1,
    pageEnd: 1,
    unitIds: [],
    ...overrides,
  }
}

const CHAPTERS: TeachingCoverageSection[] = [
  section({}),
  section({
    key: 'network / 二、传输层',
    title: '二、传输层',
    section: 'network / 二、传输层',
    chunkIds: ['chunk-3', 'chunk-4'],
  }),
  section({
    key: 'network / 三、应用层',
    title: '三、应用层',
    section: 'network / 三、应用层',
    chunkIds: ['chunk-5', 'chunk-6'],
  }),
]

function outline(sections: TeachingCoverageSection[]): TeachingOutlineResponse {
  return {
    documentId: DOCUMENT.id,
    organizedRanges: [],
    unorganizedRanges: [],
    organizedChunkCount: 0,
    totalChunkCount: sections.reduce((total, item) => total + item.chunkIds.length, 0),
    sections,
  }
}

const OUTLINE_WITH_CHAPTERS = outline(CHAPTERS)
const OUTLINE_WITHOUT_CHAPTERS = outline([
  section({
    key: '__run-0000',
    title: '未命名小节',
    section: '',
    chunkIds: ['chunk-1', 'chunk-2', 'chunk-3'],
    charCount: 120,
  }),
])

const EMPTY_OUTLINE = outline([])

const UNIT: LearningUnitResponse = {
  id: 'lu-1',
  documentId: DOCUMENT.id,
  title: '一、分层模型',
  summary: '摘要',
  keyPoints: ['要点一'],
  difficulties: [],
  sourceRefs: [{ page: 1, excerpt: '原文', chunkId: 'chunk-1' }],
  status: 'active',
  sectionKey: 'network / 一、分层模型',
}

const UNIT_2: LearningUnitResponse = {
  ...UNIT,
  id: 'lu-2',
  title: '二、传输层',
  sectionKey: 'network / 二、传输层',
}

function ReadingProbe() {
  const location = useLocation()
  return (
    <p data-testid="reading-path">
      {JSON.stringify({ pathname: location.pathname, search: location.search })}
    </p>
  )
}

function renderMap() {
  return render(
    <MemoryRouter initialEntries={['/analysis/doc-1']}>
      <Routes>
        <Route path="/analysis/:documentId" element={<AnalysisPage />} />
        <Route path="/read/:documentId" element={<ReadingProbe />} />
        <Route path="/read/:documentId/:unitId" element={<ReadingProbe />} />
        <Route path="/threads/:threadId" element={<ReadingProbe />} />
      </Routes>
    </MemoryRouter>,
  )
}

function countsLine(): HTMLElement {
  const node = document.querySelector<HTMLElement>('[data-unit-counts-status]')
  expect(node).not.toBeNull()
  return node as HTMLElement
}

function expectNoStudySideEffects() {
  expect(api.generateLearningUnits).not.toHaveBeenCalled()
  expect(findOrCreateUnitThread).not.toHaveBeenCalled()
}

beforeEach(() => {
  vi.clearAllMocks()
  resetUnitsPolicyCache()
  vi.mocked(api.getUnitsPolicy).mockResolvedValue({ onDemand: true })
  vi.mocked(api.getDocumentById).mockResolvedValue(DOCUMENT)
  vi.mocked(api.getLearningUnits).mockResolvedValue({
    documentId: DOCUMENT.id,
    units: [],
    total: 0,
  })
  vi.mocked(api.getTeachingOutline).mockResolvedValue(OUTLINE_WITH_CHAPTERS)
  vi.mocked(api.getWeaknessItems).mockResolvedValue({
    documentId: DOCUMENT.id,
    items: [],
    total: 0,
  })
  vi.mocked(findOrCreateUnitThread).mockResolvedValue('thread-9')
})

describe('imported material first screen', () => {
  it('states that the material is imported and readable, with both reading and chapter study choices', async () => {
    renderMap()

    expect(await screen.findByText('已导入，可以阅读')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '资料已可阅读，尚未组织教学' })).toBeInTheDocument()
    expect(document.querySelector('[data-unit-list-status="unorganized"]')).toHaveAttribute(
      'data-import-reading-status',
      'ready',
    )

    const direct = screen.getByRole('link', { name: '直接阅读原文' })
    expect(direct).toHaveAttribute(
      'href',
      documentSectionReadingPath(DOCUMENT.id, CHAPTERS[0]!.key),
    )
    expect(screen.getByRole('heading', { name: '按章节学习' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '组织教学' })).toBeEnabled()

    await waitFor(() => expect(api.getTeachingOutline).toHaveBeenCalledWith(DOCUMENT.id))
    expectNoStudySideEffects()
  })

  it('does not present ungenerated unit statistics as a computed zero, while a confirmed zero stays zero', async () => {
    renderMap()
    await screen.findByText('已导入，可以阅读')

    expect(countsLine()).toHaveAttribute('data-unit-counts-status', 'not-generated')
    expect(countsLine()).not.toHaveAttribute('data-unit-count')
    expect(countsLine()).not.toHaveTextContent(/0 个学习单元/)
    expect(screen.queryByText(/0 个学习单元/)).not.toBeInTheDocument()

    vi.mocked(api.generateLearningUnits).mockResolvedValue({
      documentId: DOCUMENT.id,
      generated: 0,
      units: [],
    })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '组织教学' }))

    await waitFor(() => expect(countsLine()).toHaveAttribute('data-unit-counts-status', 'ready'))
    expect(countsLine()).toHaveAttribute('data-unit-count', '0')
    expect(countsLine()).toHaveAttribute('data-keypoint-count', '0')
    expect(countsLine()).toHaveTextContent('0 个学习单元 · 0 个核心要点')
    expect(document.querySelector('[data-unit-list-status="empty"]')).not.toBeNull()
    expect(document.querySelector('[data-unit-list-status="unorganized"]')).toBeNull()
  })
})

describe('reading the original text without organizing teaching', () => {
  it('offers every chapter in the directory and opens that section without creating units or a thread', async () => {
    const user = userEvent.setup()
    renderMap()
    await screen.findByText('已导入，可以阅读')

    const directory = await screen.findByRole('navigation', { name: '资料目录' })
    for (const chapter of CHAPTERS) {
      const link = within(directory).getByRole('link', { name: chapter.title })
      expect(link).toHaveAttribute(
        'href',
        documentSectionReadingPath(DOCUMENT.id, chapter.key),
      )
    }

    await user.click(within(directory).getByRole('link', { name: CHAPTERS[1]!.title }))

    const location = JSON.parse((await screen.findByTestId('reading-path')).textContent!)
    expect(location.pathname).toBe(`/read/${DOCUMENT.id}`)
    expect(new URLSearchParams(location.search).get('section')).toBe(CHAPTERS[1]!.key)
    expectNoStudySideEffects()
  })

  it('opens the first chapter from the primary direct-reading action', async () => {
    const user = userEvent.setup()
    renderMap()
    await screen.findByText('已导入，可以阅读')

    await user.click(screen.getByRole('link', { name: '直接阅读原文' }))

    const location = JSON.parse((await screen.findByTestId('reading-path')).textContent!)
    expect(location.pathname).toBe(`/read/${DOCUMENT.id}`)
    expect(new URLSearchParams(location.search).get('section')).toBe(CHAPTERS[0]!.key)
    expectNoStudySideEffects()
  })

  it('keeps a full-text reading entry when the material has no chapter directory', async () => {
    vi.mocked(api.getTeachingOutline).mockResolvedValue(OUTLINE_WITHOUT_CHAPTERS)
    const user = userEvent.setup()
    renderMap()

    await screen.findByText('已导入，可以阅读')
    expect(screen.queryByRole('navigation', { name: '资料目录' })).toBeNull()
    // 无目录资料只保留一个全文入口，不伪造章节目录。
    expect(screen.getByText('这份资料没有章节目录，可以直接阅读全文。')).toBeInTheDocument()
    const direct = screen.getByRole('link', { name: '直接阅读原文' })
    expect(direct).toHaveAttribute(
      'href',
      documentSectionReadingPath(DOCUMENT.id, '__run-0000'),
    )

    await user.click(direct)
    const location = JSON.parse((await screen.findByTestId('reading-path')).textContent!)
    expect(location.pathname).toBe(`/read/${DOCUMENT.id}`)
    expect(new URLSearchParams(location.search).get('section')).toBe('__run-0000')
    expectNoStudySideEffects()
  })

  it('shows an accurate directory failure with retry while chapter study stays available', async () => {
    vi.mocked(api.getTeachingOutline)
      .mockRejectedValueOnce(new Error('资料结构读取失败'))
      .mockResolvedValueOnce(OUTLINE_WITH_CHAPTERS)
    const user = userEvent.setup()
    renderMap()

    await screen.findByText('已导入，可以阅读')
    expect(await screen.findByText('资料目录暂不可用，暂时无法直接打开原文。')).toBeInTheDocument()
    const retry = screen.getByRole('button', { name: '重新读取目录' })
    expect(screen.getByRole('button', { name: '组织教学' })).toBeEnabled()

    await user.click(retry)

    expect(await screen.findByRole('link', { name: '直接阅读原文' })).toBeInTheDocument()
    expect(api.getTeachingOutline).toHaveBeenCalledTimes(2)
    expectNoStudySideEffects()
  })
})

describe('explicit chapter study organization', () => {
  it('triggers the existing organize action once, disables during flight, and only then shows units', async () => {
    let release!: (value: GenerateLearningUnitsResponse) => void
    vi.mocked(api.generateLearningUnits).mockReturnValue(
      new Promise((resolve) => {
        release = resolve
      }),
    )
    const user = userEvent.setup()
    renderMap()

    const organize = await screen.findByRole('button', { name: '组织教学' })
    await user.click(organize)

    await waitFor(() => expect(organize).toBeDisabled())
    expect(organize).toHaveTextContent('正在组织教学…')
    await user.click(organize)
    fireEvent.click(organize)
    expect(api.generateLearningUnits).toHaveBeenCalledTimes(1)

    await act(async () => {
      release({ documentId: DOCUMENT.id, generated: 1, units: [UNIT] })
    })

    await waitFor(() => expect(screen.getAllByText(UNIT.title).length).toBeGreaterThan(0))
    expect(api.generateLearningUnits).toHaveBeenCalledExactlyOnceWith(DOCUMENT.id)
    expect(findOrCreateUnitThread).not.toHaveBeenCalled()
    expect(document.querySelector('[data-unit-list-status="ready"]')).not.toBeNull()
  })

  it('keeps reading available after an organize failure and retries the explicit action', async () => {
    vi.mocked(api.generateLearningUnits)
      .mockRejectedValueOnce(new Error('生成服务暂不可用'))
      .mockResolvedValueOnce({ documentId: DOCUMENT.id, generated: 1, units: [UNIT] })
    const user = userEvent.setup()
    renderMap()

    await user.click(await screen.findByRole('button', { name: '组织教学' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('生成服务暂不可用')
    expect(screen.getByText('已导入，可以阅读')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '直接阅读原文' })).toBeInTheDocument()
    expect(countsLine()).toHaveAttribute('data-unit-counts-status', 'not-generated')
    expect(api.generateLearningUnits).toHaveBeenCalledTimes(1)
    expect(findOrCreateUnitThread).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: '重试' }))

    await waitFor(() => expect(api.generateLearningUnits).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.getAllByText(UNIT.title).length).toBeGreaterThan(0))
    expect(findOrCreateUnitThread).not.toHaveBeenCalled()
  })
})

describe('refresh, return, empty body and parse failure feedback', () => {
  it('keeps the same reading and unorganized feedback after a refresh without any automatic write', async () => {
    const first = renderMap()
    await screen.findByText('已导入，可以阅读')
    expect(countsLine()).toHaveAttribute('data-unit-counts-status', 'not-generated')
    first.unmount()

    renderMap()
    await screen.findByText('已导入，可以阅读')
    expect(document.querySelector('[data-unit-list-status="unorganized"]')).not.toBeNull()
    expect(countsLine()).toHaveAttribute('data-unit-counts-status', 'not-generated')
    expect(screen.getByRole('link', { name: '直接阅读原文' })).toBeInTheDocument()
    expectNoStudySideEffects()
  })

  it('shows the real organized units when returning to an already organized material', async () => {
    vi.mocked(api.getLearningUnits).mockResolvedValue({
      documentId: DOCUMENT.id,
      units: [UNIT, UNIT_2],
      total: 2,
    })
    renderMap()

    await waitFor(() =>
      expect(document.querySelector('[data-unit-list-status="ready"]')).not.toBeNull(),
    )
    expect(document.querySelector('[data-unit-list-status="unorganized"]')).toBeNull()
    expect(countsLine()).toHaveAttribute('data-unit-counts-status', 'ready')
    expect(countsLine()).toHaveAttribute('data-unit-count', '2')
    expect(screen.getAllByRole('button', { name: '开始学习' }).length).toBeGreaterThanOrEqual(2)
    expectNoStudySideEffects()
  })

  it('reports an empty body instead of claiming the material is readable', async () => {
    vi.mocked(api.getDocumentById).mockResolvedValue({ ...DOCUMENT, chunkCount: 0 })
    vi.mocked(api.getTeachingOutline).mockResolvedValue(EMPTY_OUTLINE)
    renderMap()

    expect(await screen.findByRole('heading', { name: '这份资料没有可读正文' })).toBeInTheDocument()
    expect(document.querySelector('[data-unit-list-status="empty-body"]')).not.toBeNull()
    expect(screen.queryByText('已导入，可以阅读')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: '直接阅读原文' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '组织教学' })).not.toBeInTheDocument()
    expect(api.getLearningUnits).toHaveBeenCalled()
    expectNoStudySideEffects()
  })

  it('reports a parse failure with its own feedback and no reading entries', async () => {
    vi.mocked(api.getDocumentById).mockResolvedValue({ ...DOCUMENT, status: 'failed' })
    renderMap()

    expect(
      await screen.findByRole('heading', { name: '资料解析失败，暂时无法阅读或学习' }),
    ).toBeInTheDocument()
    expect(document.querySelector('[data-document-status="failed"]')).not.toBeNull()
    expect(document.querySelector('[data-document-feedback="parse-failed"]')).not.toBeNull()
    expect(screen.queryByText('已导入，可以阅读')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: '直接阅读原文' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '组织教学' })).not.toBeInTheDocument()
    expect(api.getLearningUnits).not.toHaveBeenCalled()
    expect(api.generateLearningUnits).not.toHaveBeenCalled()
    expect(api.getTeachingOutline).not.toHaveBeenCalled()
    expect(findOrCreateUnitThread).not.toHaveBeenCalled()
  })
})
