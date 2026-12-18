/**
 * 接线（PR1）：学习地图单元 → `reading` 内容引用 → 中央工作区。
 *
 * 断言的是「从列表点一下就能让中央区出现该对象」，即 `ContentRef` 与工作区
 * store 真的连上了，而不是又跳到一个列表页。
 */

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as api from '@/lib/api'
import type { DocumentDetailResponse, LearningUnitResponse } from '@/lib/api-types'
import { workspaceStore } from '@/lib/workspace/workspace-store'
import { AnalysisPage } from '@/pages/AnalysisPage'

vi.mock('@/lib/api', () => ({
  generateLearningUnits: vi.fn(),
  getDocumentById: vi.fn(),
  getLearningUnits: vi.fn(),
  getTeachingOutline: vi.fn(async () => ({ documentId: 'doc-1', organizedRanges: [], unorganizedRanges: [], organizedChunkCount: 0, totalChunkCount: 0, sections: [] })),
  getUnitsPolicy: vi.fn(async () => ({ onDemand: false })),
  getWeaknessItems: vi.fn(),
  reprocessDocument: vi.fn(),
}))

const DOCUMENT: DocumentDetailResponse = {
  id: 'doc-1',
  title: '测试资料',
  fileName: 'test.pdf',
  pageCount: 1,
  chunkCount: 1,
  status: 'ready',
  createdAt: '2026-11-10T00:00:00Z',
}

const UNIT: LearningUnitResponse = {
  id: 'lu-1',
  documentId: DOCUMENT.id,
  title: '主题一 内存模型',
  summary: '这是当前学习单元的摘要。',
  keyPoints: ['要点一'],
  difficulties: [],
  sourceRefs: [{ page: 1, excerpt: '原文依据内容', chunkId: 'chunk-1' }],
  status: 'active',
}

function LocationProbe() {
  const location = useLocation()
  return <p data-testid="path">{location.pathname}</p>
}

function renderMap() {
  vi.mocked(api.getDocumentById).mockResolvedValue(DOCUMENT)
  vi.mocked(api.getLearningUnits).mockResolvedValue({
    documentId: DOCUMENT.id,
    units: [UNIT],
    total: 1,
  })
  vi.mocked(api.getWeaknessItems).mockResolvedValue({
    documentId: DOCUMENT.id,
    items: [],
    total: 0,
  })

  return render(
    <MemoryRouter initialEntries={['/analysis/doc-1']}>
      <Routes>
        <Route path="/analysis/:documentId" element={<AnalysisPage />} />
        <Route path="/learning" element={<LocationProbe />} />
      </Routes>
    </MemoryRouter>,
  )
}

function workspaceTabs() {
  const state = workspaceStore.getSnapshot()
  return Object.values(state.layout.panes).flatMap((pane) => pane.tabs)
}

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
  workspaceStore.reset()
})

describe('学习地图 → 中央工作区', () => {
  it('点「在工作区阅读」打开 reading 引用并离开列表页', async () => {
    const user = userEvent.setup()
    renderMap()

    await user.click(await screen.findByRole('button', { name: '在工作区阅读' }))

    await waitFor(() =>
      expect(workspaceTabs().map((tab) => tab.content)).toContainEqual({
        kind: 'reading',
        documentId: 'doc-1',
        unitId: 'lu-1',
      }),
    )
    expect(await screen.findByTestId('path')).toHaveTextContent('/learning')
  })

  it('同一单元重复打开只切焦点，不复制标签', async () => {
    const user = userEvent.setup()
    renderMap()

    const button = await screen.findByRole('button', { name: '在工作区阅读' })
    await user.click(button)
    await waitFor(() => expect(workspaceTabs()).toHaveLength(1))

    await user.click(button)
    await waitFor(() => expect(workspaceTabs()).toHaveLength(1))
  })
})
