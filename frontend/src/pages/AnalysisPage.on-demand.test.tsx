/**
 * Issue #287 P1/P3：打开学习地图不是教学组织动作。
 *
 * 开关打开时，没有章节的资料显示资料结构与显式「组织教学」入口；点按钮才写库。
 */

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  DocumentDetailResponse,
  LearningUnitResponse,
  TeachingOutlineResponse,
} from '@/lib/api-types'
import { documentSectionReadingPath } from '@/lib/routes'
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

import * as api from '@/lib/api'

const DOCUMENT: DocumentDetailResponse = {
  id: 'doc-1',
  title: '计算机网络基础',
  fileName: 'network.md',
  pageCount: 1,
  chunkCount: 6,
  status: 'ready',
  createdAt: '2026-11-10T00:00:00Z',
}

const UNIT: LearningUnitResponse = {
  id: 'lu-1',
  documentId: 'doc-1',
  title: '一、分层模型',
  summary: '摘要',
  keyPoints: [],
  difficulties: [],
  sourceRefs: [{ page: 1, excerpt: '原文', chunkId: 'chunk-1' }],
  status: 'active',
  sectionKey: '计算机网络基础 / 一、分层模型',
}

const OUTLINE: TeachingOutlineResponse = {
  documentId: 'doc-1',
  organizedRanges: [],
  unorganizedRanges: [],
  organizedChunkCount: 0,
  totalChunkCount: 6,
  sections: [
    {
      key: '计算机网络基础 / 一、分层模型',
      title: '一、分层模型',
      section: '计算机网络基础 / 一、分层模型',
      chunkIds: ['chunk-1', 'chunk-2'],
      charCount: 40,
      pageStart: 1,
      pageEnd: 1,
      unitIds: [],
    },
    {
      key: '计算机网络基础 / 二、传输层',
      title: '二、传输层',
      section: '计算机网络基础 / 二、传输层',
      chunkIds: ['chunk-3', 'chunk-4'],
      charCount: 40,
      pageStart: 1,
      pageEnd: 1,
      unitIds: [],
    },
  ],
}

function renderMap() {
  return render(
    <MemoryRouter initialEntries={['/analysis/doc-1']}>
      <Routes>
        <Route path="/analysis/:documentId" element={<AnalysisPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  resetUnitsPolicyCache()
  vi.mocked(api.getUnitsPolicy).mockResolvedValue({ onDemand: true })
  vi.mocked(api.getDocumentById).mockResolvedValue(DOCUMENT)
  vi.mocked(api.getLearningUnits).mockResolvedValue({
    documentId: 'doc-1',
    units: [],
    total: 0,
  })
  vi.mocked(api.getTeachingOutline).mockResolvedValue(OUTLINE)
  vi.mocked(api.getWeaknessItems).mockResolvedValue({
    documentId: 'doc-1',
    items: [],
    total: 0,
  })
})

describe('a readable document with no teaching group', () => {
  it('does not organize teaching just because the map was opened', async () => {
    renderMap()

    await waitFor(() =>
      expect(screen.getByText('资料已可阅读，尚未组织教学')).toBeInTheDocument(),
    )
    expect(api.generateLearningUnits).not.toHaveBeenCalled()
    // 空态是「有资料、未组织」，不是旧文案「暂无学习单元」。
    expect(document.querySelector('[data-unit-list-status="unorganized"]')).not.toBeNull()
    expect(document.querySelector('[data-unit-list-status="empty"]')).toBeNull()
  })

  it('points at the outline as the reading entrance instead of requiring organization', async () => {
    renderMap()

    await waitFor(() =>
      expect(screen.getByText('资料已可阅读，尚未组织教学')).toBeInTheDocument(),
    )
    // 空态的那句话必须可执行：正文入口是资料大纲，不是「组织教学」。
    expect(
      screen.getByText(/现在就能从资料大纲点开任意一段正文/),
    ).toBeInTheDocument()
    expect(api.generateLearningUnits).not.toHaveBeenCalled()
  })

  it('organizes teaching once for two same-tick clicks', async () => {
    vi.mocked(api.generateLearningUnits).mockResolvedValue({ documentId: 'doc-1', generated: 1, units: [UNIT] })
    renderMap()
    const organize = await screen.findByRole('button', { name: '组织教学' })
    act(() => {
      fireEvent.click(organize)
      fireEvent.click(organize)
    })

    await waitFor(() => expect(screen.getAllByText('一、分层模型').length).toBeGreaterThan(0))
    expect(api.generateLearningUnits).toHaveBeenCalledTimes(1)
  })

  it('organizes teaching only when the explicit entry is used', async () => {
    vi.mocked(api.generateLearningUnits).mockResolvedValue({
      documentId: 'doc-1',
      generated: 1,
      units: [UNIT],
      created: 1,
    })
    renderMap()

    fireEvent.click(await screen.findByRole('button', { name: '组织教学' }))

    await waitFor(() => expect(api.generateLearningUnits).toHaveBeenCalledWith('doc-1'))
    await waitFor(() => expect(screen.getAllByText('一、分层模型').length).toBeGreaterThan(0))
  })
})

describe('the imported reading entry before teaching is organized', () => {
  it('offers direct reading and a chapter directory on the first screen without writing units', async () => {
    renderMap()

    expect(await screen.findByText('已导入，可以阅读')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '直接阅读原文' })).toHaveAttribute(
      'href',
      documentSectionReadingPath('doc-1', OUTLINE.sections[0].key),
    )
    const directory = screen.getByRole('navigation', { name: '资料目录' })
    expect(directory).toHaveTextContent('一、分层模型')
    expect(directory).toHaveTextContent('二、传输层')
    expect(api.generateLearningUnits).not.toHaveBeenCalled()
  })

  it('keeps the reading entry and retries the explicit organize action after a failure', async () => {
    vi.mocked(api.generateLearningUnits)
      .mockRejectedValueOnce(new Error('组织服务暂不可用'))
      .mockResolvedValueOnce({ documentId: 'doc-1', generated: 1, units: [UNIT] })
    renderMap()

    fireEvent.click(await screen.findByRole('button', { name: '组织教学' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('组织服务暂不可用')
    expect(screen.getByRole('link', { name: '直接阅读原文' })).toBeInTheDocument()
    expect(document.querySelector('[data-unit-counts-status]')).toHaveAttribute(
      'data-unit-counts-status',
      'not-generated',
    )

    fireEvent.click(screen.getByRole('button', { name: '重试' }))

    await waitFor(() => expect(screen.getAllByText('一、分层模型').length).toBeGreaterThan(0))
    expect(api.generateLearningUnits).toHaveBeenCalledTimes(2)
  })
})

describe('the rollback path keeps the previous behaviour', () => {
  it('generates units when the switch is off', async () => {
    vi.mocked(api.getUnitsPolicy).mockResolvedValue({ onDemand: false })
    resetUnitsPolicyCache()
    vi.mocked(api.generateLearningUnits).mockResolvedValue({
      documentId: 'doc-1',
      generated: 1,
      units: [UNIT],
    })
    renderMap()

    await waitFor(() => expect(api.generateLearningUnits).toHaveBeenCalledWith('doc-1'))
  })
})
