import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  getLearningWorkspaceProjection,
  type ConceptCandidate,
  type ConceptCandidateSource,
  type LearningWorkspaceProjection,
} from '@/lib/clients/study-threads'
import { learnHereInUnit } from '@/lib/study-thread/learn-here'
import { workspaceStore } from '@/lib/workspace/workspace-store'
import { ConceptMapPage } from './ConceptMapPage'

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    getLearningWorkspaceProjection: vi.fn(),
    previewConceptCandidates: vi.fn(),
  }
})

vi.mock('@/lib/study-thread/learn-here', () => ({
  learnHereInUnit: vi.fn(),
}))

const getUnifiedMock = vi.mocked(getLearningWorkspaceProjection)
const learnHereMock = vi.mocked(learnHereInUnit)

const MOUNTS = [
  {
    documentId: 'doc-1',
    learningUnitId: 'unit-1',
    contentRevisionId: 'rev-1',
  },
]

function concept(id: string, label: string, sources: ConceptCandidateSource[]): ConceptCandidate {
  return {
    id,
    label,
    description: null,
    status: 'unconfirmed',
    confirmed: false,
    uncertainty: { state: 'unconfirmed', basis: 'candidate_only' },
    origin: 'derived',
    proposedBy: [],
    sources,
  }
}

function projectionWith(concepts: ConceptCandidate[]): LearningWorkspaceProjection {
  return {
    projectionVersion: 'learning_workspace_projection_v1',
    workspace: {
      id: 't-1',
      revision: 3,
      identity: { id: 't-1', revision: 3 },
      title: '图 3 汇报',
      problemStatement: '整理实验报告',
      objectiveVersionId: null,
      sourceState: { status: 'none', source: null, detail: null },
      mounts: {
        learningUnits: MOUNTS,
        objectiveVersionId: null,
        activities: {
          noteId: 'note-1',
          conversationId: null,
          reviewSessionId: null,
          activeChallengeId: null,
          checkpointCount: 0,
        },
        sources: [],
      },
    },
    focusQuestion: {
      text: '整理实验报告',
      source: '来自学习工作区 · 核心问题',
      basis: 'problemStatement',
      alternatives: { problemStatement: '整理实验报告', title: '图 3 汇报' },
    },
    revision: 3,
    stamp: 'sha256:unified',
    readOnly: true,
    writesFormalFacts: false,
    limitations: [],
    concepts,
    relations: [],
    sources: concepts.flatMap((item) => item.sources),
    objective: {
      objectiveVersionId: null,
      available: false,
      actionText: null,
      contentText: null,
      criterionAcceptedTexts: [],
      basis: 'thread.objectiveVersionId',
    },
    activities: [],
    evidenceOverlays: [],
    overlayLimitations: [],
    recordSummary: null,
    checkpointSummary: null,
    nextAction: null,
    subProjections: {
      conceptCandidates: {
        projectionVersion: 'concept_candidate_projection_v1',
        stamp: 'sha256:candidates',
      },
      conceptOverlays: {
        projectionVersion: 'concept_overlay_projection_v1',
        stamp: 'sha256:overlays',
      },
      recordSummary: null,
      workspace: { id: 't-1', revision: 3 },
    },
  }
}

function LocationProbe() {
  const location = useLocation()
  return <div data-testid="location">{`${location.pathname}${location.search}`}</div>
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/threads/t-1/map']}>
      <LocationProbe />
      <Routes>
        <Route path="/threads/:threadId/map" element={<ConceptMapPage />} />
        <Route path="/learning" element={<p>工作区</p>} />
        <Route path="/threads/:threadId" element={<p>学习线程</p>} />
        <Route path="/read/:documentId/:unitId" element={<p>阅读</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

async function selectConcept(label: string) {
  fireEvent.click(await screen.findByRole('button', { name: new RegExp(`^${label}，`) }))
  return screen.getByRole('region', { name: '概念详情' })
}

function workspaceTabContents() {
  return Object.values(workspaceStore.getSnapshot().layout.panes).flatMap((pane) =>
    pane.tabs.map((tab) => tab.content),
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  workspaceStore.reset()
})

afterEach(() => {
  workspaceStore.reset()
})

describe('Concept Map node navigation (#1192)', () => {
  it('resolves every source item separately with its own status and only links verified sources', async () => {
    const mixed = concept('c-mixed', '混合来源', [
      {
        sourceType: 'learning_unit',
        revision: 'rev-1',
        locator: {
          documentId: 'doc-1',
          learningUnitId: 'unit-1',
          chunkIds: ['chunk-9', 'chunk-10'],
        },
      },
      {
        sourceType: 'learning_unit',
        revision: 'rev-old',
        locator: { documentId: 'doc-1', learningUnitId: 'unit-1', chunkIds: ['chunk-1'] },
      },
      {
        sourceType: 'learning_unit',
        revision: null,
        locator: { documentId: 'doc-1', learningUnitId: 'unit-1' },
      },
      {
        sourceType: 'learning_unit',
        revision: 'rev-1',
        locator: { documentId: 'doc-1', chunkIds: ['chunk-1'] },
      },
      {
        sourceType: 'note',
        revision: 2,
        locator: { noteId: 'note-1', field: 'title' },
      },
      {
        sourceType: 'model_inference',
        revision: null,
        locator: {},
      },
      {
        sourceType: 'mystery_source',
        revision: 1,
        locator: { id: 'x' },
      },
    ])
    getUnifiedMock.mockResolvedValue(projectionWith([mixed]))
    renderPage()

    const detail = await selectConcept('混合来源')
    const items = within(detail).getAllByTestId('concept-map-source-item')
    expect(items.map((item) => item.getAttribute('data-source-status'))).toEqual([
      'available',
      'stale-revision',
      'unknown',
      'unavailable',
      'available',
      'unavailable',
      'unknown',
    ])

    const link = within(detail).getByTestId('concept-map-source-reading-link')
    expect(link).toHaveAttribute('href', '/read/doc-1/unit-1?chunkId=chunk-9')
    expect(link).toHaveTextContent('回到原文')

    const stale = items[1]!
    expect(within(stale).getByTestId('concept-map-source-status')).toHaveTextContent(
      '来源已失效（修订已变化）',
    )
    expect(within(stale).getByTestId('concept-map-source-reason')).toHaveTextContent(
      '资料重新处理后，这份修订已不可读。来源已失效，不做跳转。',
    )
    expect(within(stale).queryByTestId('concept-map-source-reading-link')).toBeNull()

    expect(items[2]).toHaveAttribute('data-source-status', 'unknown')
    expect(within(items[2]!).getByText(/缺少修订信息/)).toBeInTheDocument()
    expect(within(items[2]!).queryByTestId('concept-map-source-reading-link')).toBeNull()

    expect(items[3]).toHaveAttribute('data-source-status', 'unavailable')
    expect(within(items[3]!).getByText(/缺少原文定位信息/)).toBeInTheDocument()
    expect(within(items[3]!).queryByTestId('concept-map-source-reading-link')).toBeNull()

    const note = items[4]!
    const noteButton = within(note).getByTestId('concept-map-source-note-action')
    expect(noteButton).toHaveTextContent('打开笔记')
    expect(noteButton).toHaveAttribute('data-note-id', 'note-1')

    expect(items[5]).toHaveAttribute('data-source-status', 'unavailable')
    expect(within(items[5]!).getByTestId('concept-map-source-reason')).toHaveTextContent(/系统推断/)
    expect(within(items[6]!).getByTestId('concept-map-source-status')).toHaveTextContent(
      '未知来源',
    )
    // Only the verified source has a navigation target; nothing fakes a jump.
    expect(within(detail).getAllByTestId('concept-map-source-reading-link')).toHaveLength(1)
    expect(within(detail).getAllByTestId('concept-map-source-note-action')).toHaveLength(1)
    expect(screen.getByTestId('location')).toHaveTextContent('/threads/t-1/map')
  })

  it('opens a note source through the shared workspace entry with its revision', async () => {
    const noteOnly = concept('c-note', '笔记来源', [
      { sourceType: 'note', revision: 2, locator: { noteId: 'note-1', field: 'title' } },
    ])
    getUnifiedMock.mockResolvedValue(projectionWith([noteOnly]))
    renderPage()

    const detail = await selectConcept('笔记来源')
    fireEvent.click(within(detail).getByTestId('concept-map-source-note-action'))

    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent('/learning'),
    )
    expect(workspaceTabContents()).toContainEqual({
      kind: 'note',
      id: 'note-1',
      revision: 2,
    })
  })

  it('enters the StudyThread through learnHereInUnit and navigates to its path', async () => {
    learnHereMock.mockResolvedValue('thread-99')
    const withUnit = concept('c-unit', '可学习单元', [
      {
        sourceType: 'learning_unit',
        revision: 'rev-1',
        locator: { documentId: 'doc-1', learningUnitId: 'unit-1' },
      },
    ])
    getUnifiedMock.mockResolvedValue(projectionWith([withUnit]))
    renderPage()

    const detail = await selectConcept('可学习单元')
    const button = within(detail).getByTestId('concept-map-continue-learning')
    expect(button).toHaveTextContent('继续学习')
    expect(button).toHaveAttribute('data-thread-unit-id', 'unit-1')
    fireEvent.click(button)

    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent('/threads/thread-99'),
    )
    expect(learnHereMock).toHaveBeenCalledWith(
      { documentId: 'doc-1', unitId: 'unit-1' },
      expect.any(AbortSignal),
    )
  })

  it('stays on the page with a readable reason and retry when opening the StudyThread fails', async () => {
    learnHereMock.mockRejectedValueOnce(new Error('读取学习单元失败')).mockResolvedValueOnce('thread-99')
    const withUnit = concept('c-unit', '可学习单元', [
      {
        sourceType: 'learning_unit',
        revision: 'rev-1',
        locator: { documentId: 'doc-1', learningUnitId: 'unit-1' },
      },
    ])
    getUnifiedMock.mockResolvedValue(projectionWith([withUnit]))
    renderPage()

    const detail = await selectConcept('可学习单元')
    fireEvent.click(within(detail).getByTestId('concept-map-continue-learning'))

    const failure = await within(detail).findByTestId('concept-map-thread-error')
    expect(failure).toHaveTextContent('读取学习单元失败')
    expect(screen.getByTestId('location')).toHaveTextContent('/threads/t-1/map')

    fireEvent.click(within(detail).getByTestId('concept-map-thread-retry'))
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent('/threads/thread-99'),
    )
    expect(learnHereMock).toHaveBeenCalledTimes(2)
  })

  it('marks a concept without learningUnitId as unable to enter a StudyThread', async () => {
    const noUnit = concept('c-nounit', '无单元概念', [
      { sourceType: 'model_inference', revision: null, locator: {} },
    ])
    getUnifiedMock.mockResolvedValue(projectionWith([noUnit]))
    renderPage()

    const detail = await selectConcept('无单元概念')
    expect(within(detail).getByTestId('concept-map-thread-unavailable')).toHaveTextContent(
      '暂不能继续学习',
    )
    expect(within(detail).queryByTestId('concept-map-continue-learning')).toBeNull()
  })
})
