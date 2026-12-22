/**
 * Issue #287 P3：侧栏在有资料但还没有教学分组时显示资料结构 + 「组织教学」入口，
 * 点章节只打开阅读视图（不再创建线程）。
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { SidebarThreadsSection } from '@/components/layout/SidebarThreadsSection'
import type { TeachingOutlineResponse } from '@/lib/api-types'
import { documentSectionReadingPath } from '@/lib/routes'
import { workspaceStore } from '@/lib/workspace/workspace-store'

const {
  getDocumentsMock,
  getLearningUnitsMock,
  getTeachingOutlineMock,
  generateLearningUnitsMock,
  createStudyThreadMock,
  listStudyThreadsMock,
  getLearningUnitsReleaseMock,
} = vi.hoisted(() => ({
  getDocumentsMock: vi.fn(),
  getLearningUnitsMock: vi.fn(),
  getTeachingOutlineMock: vi.fn(),
  generateLearningUnitsMock: vi.fn(),
  createStudyThreadMock: vi.fn(),
  listStudyThreadsMock: vi.fn(),
  getLearningUnitsReleaseMock: vi.fn(),
}))

vi.mock('@/lib/api', () => ({
  getDocuments: getDocumentsMock,
  getLearningUnits: getLearningUnitsMock,
  getTeachingOutline: getTeachingOutlineMock,
  generateLearningUnits: generateLearningUnitsMock,
  getUnitsPolicy: vi.fn(async () => ({ onDemand: true })),
  hideLearningUnit: vi.fn(),
  mergeLearningUnits: vi.fn(),
}))

vi.mock('@/lib/clients/release', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/release')>()
  return { ...actual, getLearningUnitsRelease: getLearningUnitsReleaseMock }
})

vi.mock('@/lib/clients/study-threads', () => ({
  createStudyThread: createStudyThreadMock,
  getLearningWorkspaceProjection: vi.fn(async () => ({})),
  listStudyThreads: listStudyThreadsMock,
  nextIdempotencyKey: vi.fn(() => 'idem-1'),
  notifyStudyThreadsChanged: vi.fn(),
  subscribeStudyThreadsChanged: vi.fn(() => () => undefined),
}))

const DOCUMENT = {
  id: 'doc-1',
  title: '线性代数导论',
  fileName: 'linear-algebra.pdf',
  pageCount: 12,
  chunkCount: 4,
  status: 'ready' as const,
  createdAt: '2026-11-20T00:00:00Z',
}

const UNIT = {
  id: 'unit-1',
  documentId: 'doc-1',
  title: '第一章 向量空间',
  summary: '摘要',
  keyPoints: [],
  difficulties: [],
  sourceRefs: [{ page: 1, excerpt: '原文', chunkId: 'chunk-1' }],
  status: 'active',
}

const OUTLINE: TeachingOutlineResponse = {
  documentId: 'doc-1',
  organizedRanges: [],
  unorganizedRanges: [
    {
      section: '第一章 向量空间',
      title: '第一章 向量空间',
      chunkIds: ['chunk-1', 'chunk-2'],
      unitIds: [],
    },
  ],
  organizedChunkCount: 0,
  totalChunkCount: 4,
  sections: [
    {
      key: '第一章 向量空间',
      title: '第一章 向量空间',
      section: '第一章 向量空间',
      chunkIds: ['chunk-1', 'chunk-2'],
      charCount: 820,
      pageStart: 1,
      pageEnd: 3,
      unitIds: [],
    },
    {
      key: '第二章 线性变换',
      title: '第二章 线性变换',
      section: '第二章 线性变换',
      chunkIds: ['chunk-3', 'chunk-4'],
      charCount: 640,
      pageStart: 4,
      pageEnd: 6,
      unitIds: [],
    },
  ],
}

function renderSection() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route
          path="/"
          element={
            <>
              <SidebarThreadsSection collapsed={false} />
              <RouteProbe />
            </>
          }
        />
        <Route
          path="/learning"
          element={
            <>
              <p>工作区</p>
              <RouteProbe />
            </>
          }
        />
        <Route
          path="/read/:documentId"
          element={
            <>
              <p>区间正文</p>
              <RouteProbe />
            </>
          }
        />
      </Routes>
    </MemoryRouter>,
  )
}

function RouteProbe() {
  const location = useLocation()
  return (
    <output data-testid="path">
      {location.pathname}
      {location.search}
    </output>
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  workspaceStore.reset()
  getDocumentsMock.mockResolvedValue({ documents: [DOCUMENT], total: 1 })
  listStudyThreadsMock.mockResolvedValue({ threads: [], nextCursor: null })
  getLearningUnitsReleaseMock.mockResolvedValue({ status: 'unreleased' })
  getLearningUnitsMock.mockResolvedValue({ documentId: 'doc-1', units: [], total: 0 })
  getTeachingOutlineMock.mockResolvedValue(OUTLINE)
})

describe('a document with structure but no teaching group', () => {
  it('shows the document outline and the explicit organize entry instead of an empty chapter list', async () => {
    renderSection()

    expect(await screen.findByTestId('document-outline-doc-1')).toBeInTheDocument()
    expect(screen.getByText('一', { exact: false })).toBeInTheDocument()
    expect(
      screen.getAllByText(/第一章 向量空间|第二章 线性变换/).length,
    ).toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: '组织教学' })).toBeInTheDocument()
    // 空章节列表的旧提示不再出现，因为资料本身有结构可显示。
    expect(screen.queryByText(/还没有任何学习内容/)).toBeNull()
    // 大纲是只读的：没有任何生成或线程写入。
    expect(generateLearningUnitsMock).not.toHaveBeenCalled()
    expect(createStudyThreadMock).not.toHaveBeenCalled()
  })

  it('opens one outline section as reading before any teaching is organized', async () => {
    renderSection()

    const section = await screen.findByRole('button', { name: '第二章 线性变换' })
    // 大纲节点是控件，不是纯文本：键盘与读屏都能操作它。
    expect(section.tagName).toBe('BUTTON')
    fireEvent.click(section)

    await waitFor(() =>
      expect(screen.getByTestId('path')).toHaveTextContent(
        documentSectionReadingPath('doc-1', '第二章 线性变换'),
      ),
    )
    // 打开一段正文不是教学动作：不生成单元、不建线程、不开工作区标签。
    expect(generateLearningUnitsMock).not.toHaveBeenCalled()
    expect(createStudyThreadMock).not.toHaveBeenCalled()
    const tabs = Object.values(workspaceStore.getSnapshot().layout.panes).flatMap(
      (pane) => pane.tabs,
    )
    expect(tabs).toHaveLength(0)
  })

  it('organizes teaching only after the user clicks the entry', async () => {
    generateLearningUnitsMock.mockResolvedValue({
      documentId: 'doc-1',
      generated: 1,
      units: [UNIT],
      created: 2,
    })
    // 第一次读取（挂载）还没有章节；显式组织之后的读取才有。
    getLearningUnitsMock
      .mockResolvedValueOnce({ documentId: 'doc-1', units: [], total: 0 })
      .mockResolvedValue({ documentId: 'doc-1', units: [UNIT], total: 1 })
    renderSection()

    fireEvent.click(await screen.findByRole('button', { name: '组织教学' }))

    await waitFor(() => expect(generateLearningUnitsMock).toHaveBeenCalledWith('doc-1'))
    // 组织之后按服务端单元重新读取；章节出现在同一个侧栏里。
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: /^(待复查)?第一章 向量空间/ }),
      ).toBeInTheDocument(),
    )
    expect(createStudyThreadMock).not.toHaveBeenCalled()
  })
})

describe('a chapter click is a read', () => {
  it('opens the reading view in the workspace instead of creating a thread', async () => {
    getLearningUnitsMock.mockResolvedValue({
      documentId: 'doc-1',
      units: [UNIT],
      total: 1,
    })
    renderSection()

    fireEvent.click(
      await screen.findByRole('button', { name: /^(待复查)?第一章 向量空间/ }),
    )

    await waitFor(() => expect(screen.getByTestId('path')).toHaveTextContent('/learning'))
    expect(createStudyThreadMock).not.toHaveBeenCalled()
    const tabs = Object.values(workspaceStore.getSnapshot().layout.panes).flatMap(
      (pane) => pane.tabs,
    )
    expect(tabs.map((tab) => tab.content)).toContainEqual({
      kind: 'reading',
      documentId: 'doc-1',
      unitId: 'unit-1',
    })
  })
})
