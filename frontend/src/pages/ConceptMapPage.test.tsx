import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  getConceptCandidates,
  getStudyThreadBundle,
  previewConceptCandidates,
  type ConceptCandidateProjection,
  type StudyThreadBundle,
} from '@/lib/clients/study-threads'
import { ConceptMapPage } from './ConceptMapPage'

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    getConceptCandidates: vi.fn(),
    getStudyThreadBundle: vi.fn(),
    previewConceptCandidates: vi.fn(),
  }
})

const getBundleMock = vi.mocked(getStudyThreadBundle)
const getCandidatesMock = vi.mocked(getConceptCandidates)
const previewMock = vi.mocked(previewConceptCandidates)

function makeBundle(overrides: Partial<StudyThreadBundle> = {}): StudyThreadBundle {
  return {
    thread: {
      id: 't-1',
      title: '图 3 汇报',
      problemStatement: '整理实验报告',
      checkpointSummary: null,
      nextAction: null,
      revision: 3,
      sourceRef: null,
      noteId: 'note-1',
      conversationId: null,
      reviewSessionId: null,
      objectiveVersionId: null,
      createdAt: '2026-01-01T00:00:00Z',
      updatedAt: '2026-01-01T00:00:00Z',
    },
    artifactNoteState: { status: 'missing', note: null },
    sourceState: { status: 'none', source: null, detail: null },
    checkpoints: [
      {
        id: 'checkpoint-1',
        threadId: 't-1',
        sequence: 1,
        entryKind: 'learning_record',
        learnerQuote: '断点里记录的挑战回顾',
        source: null,
        evidenceQuote: null,
        checkpointSummary: '复盘摘要',
        nextAction: null,
        noteId: 'note-1',
        noteRevision: 1,
        reviewSessionId: null,
        promptId: null,
        responseId: null,
        createdAt: '2026-01-01T00:00:00Z',
      },
    ],
    activeChallenge: {
      id: 'challenge-1',
      threadId: 't-1',
      reviewSessionId: 'review-session-1',
      promptId: 'prompt-1',
      promptBody: '挑战题：计算子网掩码',
      interaction: 'text',
      origin: 'user',
      mode: 'manual',
      state: 'active',
      targetSource: null,
      createdAt: '2026-01-01T00:00:00Z',
      updatedAt: '2026-01-01T00:00:00Z',
    },
    latestSubmission: null,
    schedule: null,
    ...overrides,
  }
}

const PROJECTION: ConceptCandidateProjection = {
  projectionVersion: 'concept_candidate_projection_v1',
  workspace: { id: 't-1', revision: 3 },
  stamp: 'sha256:projection',
  readOnly: true,
  writesFormalFacts: false,
  limitations: ['所有候选保持未确认，不写入正式事实。'],
  concepts: [
    {
      id: 'concept-a',
      label: '图 3',
      description: '实验报告里的图 3',
      status: 'unconfirmed',
      confirmed: false,
      uncertainty: { state: 'unconfirmed', basis: 'candidate_only' },
      origin: 'derived',
      proposedBy: [],
      sources: [
        {
          sourceType: 'learning_unit',
          revision: 'rev-1',
          locator: { documentId: 'doc-1', learningUnitId: 'unit-1' },
        },
        {
          sourceType: 'note',
          revision: 2,
          locator: { noteId: 'note-1', field: 'title' },
        },
      ],
    },
    {
      id: 'concept-b',
      label: '摘要',
      description: null,
      status: 'unconfirmed',
      confirmed: false,
      uncertainty: { state: 'unconfirmed', basis: 'candidate_only' },
      origin: 'derived',
      proposedBy: [],
      sources: [
        {
          sourceType: 'learning_unit',
          revision: 'rev-1',
          locator: { documentId: 'doc-1', learningUnitId: 'unit-1' },
        },
        {
          sourceType: 'checkpoint',
          revision: 1,
          locator: { threadId: 't-1', checkpointId: 'checkpoint-1' },
        },
        {
          sourceType: 'note',
          revision: 2,
          locator: { noteId: 'note-1', field: 'body' },
        },
      ],
    },
  ],
  relations: [
    {
      id: 'relation-a',
      fromConceptId: 'concept-a',
      toConceptId: 'concept-b',
      fromLabel: '图 3',
      toLabel: '摘要',
      relationType: 'co_occurs_in_source',
      expression: '图 3 与摘要同源共现',
      status: 'unconfirmed',
      confirmed: false,
      uncertainty: { state: 'unconfirmed', basis: 'candidate_only' },
      origin: 'derived',
      proposedBy: [],
      sources: [
        {
          sourceType: 'learning_unit',
          revision: 'rev-1',
          locator: { documentId: 'doc-1', learningUnitId: 'unit-1' },
        },
        {
          sourceType: 'note',
          revision: 2,
          locator: { noteId: 'note-1', field: 'body' },
        },
      ],
    },
  ],
}

const EMPTY_PROJECTION: ConceptCandidateProjection = {
  ...PROJECTION,
  limitations: [],
  concepts: [],
  relations: [],
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/threads/t-1/map']}>
      <Routes>
        <Route path="/threads/:threadId/map" element={<ConceptMapPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('ConceptMapPage (#1158)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    getBundleMock.mockResolvedValue(makeBundle())
    getCandidatesMock.mockResolvedValue(PROJECTION)
  })

  it('shows an explicit Focus Question from the workspace and lets the user switch it', async () => {
    renderPage()

    const focus = await screen.findByTestId('concept-map-focus-question')
    expect(focus).toHaveTextContent('整理实验报告')
    expect(screen.getByTestId('concept-map-focus-source')).toHaveTextContent(
      '来自学习工作区 · 核心问题',
    )

    fireEvent.click(screen.getByRole('button', { name: '改用工作区标题' }))
    expect(screen.getByTestId('concept-map-focus-question')).toHaveTextContent('图 3 汇报')
    expect(screen.getByTestId('concept-map-focus-source')).toHaveTextContent(
      '来自学习工作区 · 标题',
    )

    fireEvent.click(screen.getByRole('button', { name: '恢复工作区问题' }))
    expect(screen.getByTestId('concept-map-focus-question')).toHaveTextContent('整理实验报告')

    fireEvent.change(screen.getByLabelText('自定义 Focus Question'), {
      target: { value: '为什么图 3 与摘要相关？' },
    })
    fireEvent.click(screen.getByRole('button', { name: '应用自定义 Focus Question' }))
    expect(screen.getByTestId('concept-map-focus-question')).toHaveTextContent(
      '为什么图 3 与摘要相关？',
    )
    expect(screen.getByTestId('concept-map-focus-source')).toHaveTextContent(
      '用户自定义 Focus Question',
    )
  })

  it('renders concept nodes and relation edges with expression and unconfirmed visual state', async () => {
    renderPage()

    const nodes = await screen.findAllByTestId('concept-node')
    expect(nodes).toHaveLength(2)
    expect(nodes.map((node) => node.querySelector('.concept-map-node-label')?.textContent)).toEqual([
      '图 3',
      '摘要',
    ])
    expect(screen.getByRole('button', { name: '图 3，未确认，2 个来源' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '摘要，未确认，3 个来源' })).toBeInTheDocument()

    const relation = screen.getByTestId('concept-relation')
    expect(relation).toHaveAttribute('data-relation-state', 'unconfirmed')
    expect(relation).toHaveAttribute('data-confirmed', 'false')
    expect(relation).toHaveAttribute('data-relation-type', 'co_occurs_in_source')
    expect(relation).toHaveClass('concept-map-relation--unconfirmed')
    expect(within(relation).getByTestId('concept-relation-label')).toHaveTextContent(
      '图 3 与摘要同源共现',
    )
    expect(within(relation).getByTestId('concept-relation-meta')).toHaveTextContent(
      'co_occurs_in_source · 未确认 · 2 个来源',
    )
    expect(relation.querySelector('path')).toHaveClass('concept-map-relation-path')
    expect(screen.getByTestId('concept-map-projection-info')).toHaveTextContent('只读候选投影')
    expect(screen.getByTestId('concept-map-projection-info')).toHaveTextContent('不写入正式事实')
  })

  it('shows cross-source provenance, source counts and uncertainty in node and relation detail', async () => {
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: '图 3，未确认，2 个来源' }))
    const conceptDetail = screen.getByRole('region', { name: '概念节点详情' })
    expect(conceptDetail).toBe(screen.getByTestId('concept-map-detail'))
    expect(within(conceptDetail).getByText('跨 2 类来源 · 共 2 条')).toBeInTheDocument()
    expect(within(conceptDetail).getByText('资料单元')).toBeInTheDocument()
    expect(within(conceptDetail).getByText('笔记')).toBeInTheDocument()
    expect(within(conceptDetail).getByTestId('concept-map-detail-status')).toHaveTextContent(
      '未确认',
    )
    expect(within(conceptDetail).getByTestId('concept-map-detail-uncertainty')).toHaveTextContent(
      '仅为候选，未确认为正式事实',
    )

    fireEvent.click(screen.getByTestId('concept-relation'))
    const relationDetail = screen.getByRole('region', { name: '关系边详情' })
    expect(within(relationDetail).getByText('图 3 → 摘要')).toBeInTheDocument()
    expect(within(relationDetail).getByText('图 3 与摘要同源共现')).toBeInTheDocument()
    expect(within(relationDetail).getByText('关系类型：同源共现（co_occurs_in_source）')).toBeInTheDocument()
    expect(within(relationDetail).getByText('跨 2 类来源 · 共 2 条')).toBeInTheDocument()
    expect(within(relationDetail).getByTestId('concept-map-detail-status')).toHaveTextContent(
      '未确认',
    )
  })

  it('never renders Activity, challenges or checkpoints as concept nodes', async () => {
    renderPage()

    const nodes = await screen.findAllByTestId('concept-node')
    expect(nodes).toHaveLength(PROJECTION.concepts.length)
    expect(nodes.map((node) => node.querySelector('.concept-map-node-label')?.textContent)).toEqual(
      PROJECTION.concepts.map((concept) => concept.label),
    )
    expect(screen.queryByText(/挑战题/)).not.toBeInTheDocument()
    for (const node of nodes) {
      expect(node.textContent ?? '').not.toMatch(/Activity|挑战|断点/)
    }
    expect(screen.queryByText(/断点里记录的挑战回顾/)).not.toBeInTheDocument()
    expect(screen.getByTestId('concept-map-counts')).toHaveTextContent('2 个 Concept · 1 条 Relation')
  })

  it('keeps the structure visible with an empty state and creation entry when no material exists', async () => {
    getCandidatesMock.mockResolvedValue(EMPTY_PROJECTION)
    renderPage()

    expect(await screen.findByTestId('concept-map-focus-question')).toHaveTextContent(
      '整理实验报告',
    )
    expect(screen.getByTestId('concept-map-no-material')).toHaveTextContent('没有绑定资料')
    const empty = screen.getByTestId('concept-map-empty')
    expect(empty).toHaveTextContent('还没有概念候选')
    expect(empty).toHaveTextContent('没有资料来源的候选也可以先建立')

    fireEvent.click(screen.getByRole('button', { name: '创建概念候选' }))
    expect(screen.getByTestId('concept-map-composer')).toBeInTheDocument()
    expect(screen.getByLabelText('概念名称')).toBeInTheDocument()
  })

  it('previews proposed concepts and relations without mutating the formal projection', async () => {
    getCandidatesMock.mockResolvedValue(EMPTY_PROJECTION)
    const preview: ConceptCandidateProjection = {
      ...EMPTY_PROJECTION,
      concepts: [
        {
          id: 'concept-proposed-1',
          label: '模型概念',
          description: null,
          status: 'unconfirmed',
          confirmed: false,
          uncertainty: { state: 'unconfirmed', basis: 'candidate_only' },
          origin: 'proposed',
          proposedBy: ['learner'],
          sources: [],
        },
        {
          id: 'concept-proposed-2',
          label: '带来源概念',
          description: null,
          status: 'unconfirmed',
          confirmed: false,
          uncertainty: { state: 'unconfirmed', basis: 'candidate_only' },
          origin: 'proposed',
          proposedBy: ['learner'],
          sources: [],
        },
      ],
      relations: [
        {
          id: 'relation-proposed-1',
          fromConceptId: 'concept-proposed-1',
          toConceptId: 'concept-proposed-2',
          fromLabel: '模型概念',
          toLabel: '带来源概念',
          relationType: 'prerequisite_for',
          expression: '先理解模型概念',
          status: 'unconfirmed',
          confirmed: false,
          uncertainty: { state: 'unconfirmed', basis: 'candidate_only' },
          origin: 'proposed',
          proposedBy: ['learner'],
          sources: [],
        },
      ],
    }
    previewMock.mockResolvedValue(preview)
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: '创建概念候选' }))

    fireEvent.change(screen.getByLabelText('概念名称'), { target: { value: '模型概念' } })
    fireEvent.click(screen.getByRole('button', { name: '添加概念' }))
    fireEvent.change(screen.getByLabelText('概念名称'), { target: { value: '带来源概念' } })
    fireEvent.click(screen.getByRole('button', { name: '添加概念' }))
    fireEvent.change(screen.getByLabelText('关系起点概念'), { target: { value: '模型概念' } })
    fireEvent.change(screen.getByLabelText('关系终点概念'), { target: { value: '带来源概念' } })
    fireEvent.change(screen.getByLabelText('关系类型'), { target: { value: 'prerequisite_for' } })
    fireEvent.change(screen.getByLabelText('关系表达'), {
      target: { value: '先理解模型概念' },
    })
    fireEvent.click(screen.getByRole('button', { name: '添加关系' }))
    fireEvent.click(screen.getByRole('button', { name: '预览候选' }))

    await waitFor(() =>
      expect(previewMock).toHaveBeenCalledWith('t-1', {
        proposedConcepts: [
          { label: '模型概念', proposedBy: 'learner' },
          { label: '带来源概念', proposedBy: 'learner' },
        ],
        proposedRelations: [
          {
            fromLabel: '模型概念',
            toLabel: '带来源概念',
            relationType: 'prerequisite_for',
            expression: '先理解模型概念',
            proposedBy: 'learner',
          },
        ],
      }),
    )

    expect(await screen.findByTestId('concept-map-preview-badge')).toHaveTextContent('预览')
    expect(screen.getByRole('button', { name: '模型概念，未确认，0 个来源' })).toBeInTheDocument()
    expect(screen.getByTestId('concept-relation')).toHaveAttribute(
      'data-relation-type',
      'prerequisite_for',
    )
    expect(within(screen.getByTestId('concept-relation')).getByTestId('concept-relation-label')).toHaveTextContent(
      '先理解模型概念',
    )

    fireEvent.click(screen.getByRole('button', { name: '模型概念，未确认，0 个来源' }))
    const detail = screen.getByRole('region', { name: '概念节点详情' })
    expect(within(detail).getByText(/没有资料来源/)).toBeInTheDocument()
  })

  it('reports a load failure with retry', async () => {
    getCandidatesMock.mockRejectedValueOnce(new Error('网络中断')).mockResolvedValue(PROJECTION)
    renderPage()

    const failed = await screen.findByTestId('concept-map-load-failed')
    expect(failed).toHaveTextContent('网络中断')
    fireEvent.click(screen.getByRole('button', { name: '重试读取' }))

    expect(await screen.findByTestId('concept-map-focus-question')).toHaveTextContent(
      '整理实验报告',
    )
    expect(
      await screen.findByRole('button', { name: '图 3，未确认，2 个来源' }),
    ).toBeInTheDocument()
  })
})
