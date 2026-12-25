import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  getLearningWorkspaceProjection,
  previewConceptCandidates,
  type ConceptCandidate,
  type ConceptCandidateProjection,
  type ConceptRelationCandidate,
  type LearningWorkspaceProjection,
} from '@/lib/clients/study-threads'
import { ConceptMapPage } from './ConceptMapPage'

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    getLearningWorkspaceProjection: vi.fn(),
    previewConceptCandidates: vi.fn(),
  }
})

const getUnifiedMock = vi.mocked(getLearningWorkspaceProjection)
const previewMock = vi.mocked(previewConceptCandidates)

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

const OVERLAYS: {
  projectionVersion: string
  workspace: { id: string; revision: number }
  stamp: string
  readOnly: boolean
  writesFormalFacts: boolean
  limitations: string[]
  objective: LearningWorkspaceProjection['objective']
  concepts: LearningWorkspaceProjection['evidenceOverlays']
} = {
  projectionVersion: 'concept_overlay_projection_v1',
  workspace: { id: 't-1', revision: 3 },
  stamp: 'sha256:overlay',
  readOnly: true,
  writesFormalFacts: false,
  limitations: [
    '覆盖层只读呈现现有 Objective、Activity 与 Observation 事实，不写入正式事实或掌握判定',
    '状态区域仅由现有 Activity 与 Observation 事实派生，不代表掌握结论',
  ],
  objective: {
    objectiveVersionId: 'ov-1',
    available: true,
    actionText: '整理实验报告',
    contentText: '图 3 与摘要',
    criterionAcceptedTexts: ['摘要'],
    basis: 'thread.objectiveVersionId',
  },
  concepts: [
    {
      conceptId: 'concept-a',
      label: '图 3',
      state: 'difficulty',
      stateLabel: '存在困难',
      stateBasis: {
        facts: [
          { fact: 'hint_used', observationId: 'obs-1', occurredAt: '2026-01-02T00:00:00Z' },
          { fact: 'result', value: 'wrong', observationId: 'obs-1' },
        ],
        basis: '已有观察记录显示使用了提示或作答结果为错误/部分正确',
        limitations: ['状态区域仅由现有 Activity 与 Observation 事实派生，不代表掌握结论'],
      },
      objective: {
        objectiveVersionId: 'ov-1',
        associated: true,
        match: 'definition',
        matchedFields: ['contentText'],
        basis: '概念标签出现在 Objective 定义字段：contentText',
      },
      activities: [
        {
          activityId: 'act-question',
          title: '题目图 3',
          activityKind: 'practice',
          activityType: 'question',
          activityTypeLabel: '题目',
          activityTypeBasis: {
            activityKind: 'practice',
            resourceKinds: ['practice'],
            rule: 'activity_kind_or_resource_practice',
          },
          status: 'completed',
          startedAt: '2026-01-02T00:00:00Z',
          endedAt: '2026-01-02T00:10:00Z',
          resources: [{ kind: 'practice', id: 'pack-1', revision: null }],
          goalIds: [],
          matchBasis: ['activity_title_label'],
        },
        {
          activityId: 'act-diagram',
          title: '图解图 3',
          activityKind: 'reading',
          activityType: 'diagram',
          activityTypeLabel: '图解',
          activityTypeBasis: {
            activityKind: 'reading',
            resourceKinds: ['openui'],
            rule: 'resource_openui',
          },
          status: 'completed',
          startedAt: '2026-01-01T23:00:00Z',
          endedAt: '2026-01-01T23:10:00Z',
          resources: [{ kind: 'openui', id: 'openui-1', revision: null }],
          goalIds: [],
          matchBasis: ['activity_title_label'],
        },
      ],
      recentEvidence: [
        {
          observationId: 'obs-1',
          activityId: 'act-question',
          occurredAt: '2026-01-02T00:00:00Z',
          sourceType: 'app_observed',
          method: 'self_check',
          hintUsed: true,
          result: 'wrong',
          judged: true,
          resourceRef: { kind: 'practice', id: 'pack-1', revision: null },
          observedRevision: null,
          body: '图 3 作答错误',
          bodyTruncated: false,
          matchBasis: ['observation_prompt_label'],
          capabilityConclusion: null,
        },
      ],
      nextActivity: {
        activityKind: 'review',
        activityType: 'review',
        activityTypeLabel: '复习',
        title: '复习「图 3」',
        objectiveVersionId: 'ov-1',
        objectiveAligned: true,
        resource: { kind: 'lesson', id: 'unit-1', revision: 'rev-1' },
        basis: 'state=difficulty; objective=ov-1; objective_match=definition',
        limitations: [
          '下一步 Activity 入口只是由当前状态与 Objective 指针派生的建议，不写入活动或掌握结论',
        ],
      },
      limitations: ['近期表现只列观察记录事实，不直接给出掌握结论'],
    },
    {
      conceptId: 'concept-b',
      label: '摘要',
      state: 'learning',
      stateLabel: '正在学习',
      stateBasis: {
        facts: [{ fact: 'active_activity', activityId: 'act-active', status: 'active' }],
        basis: '已有与该 Concept 相关的进行中 Activity',
        limitations: ['状态区域仅由现有 Activity 与 Observation 事实派生，不代表掌握结论'],
      },
      objective: {
        objectiveVersionId: 'ov-1',
        associated: true,
        match: 'workspace_pointer',
        matchedFields: [],
        basis: '当前工作区的 objectiveVersionId 指向该 ObjectiveVersion；概念定义未直接命中',
      },
      activities: [],
      recentEvidence: [],
      nextActivity: {
        activityKind: 'practice',
        activityType: 'question',
        activityTypeLabel: '题目',
        title: '练习「摘要」',
        objectiveVersionId: 'ov-1',
        objectiveAligned: true,
        resource: null,
        basis: 'state=learning; objective=ov-1; objective_match=workspace_pointer',
        limitations: [
          '下一步 Activity 入口只是由当前状态与 Objective 指针派生的建议，不写入活动或掌握结论',
        ],
      },
      limitations: ['近期表现只列观察记录事实，不直接给出掌握结论'],
    },
  ],
}

function makeUnifiedProjection(
  overrides: Partial<LearningWorkspaceProjection> = {},
): LearningWorkspaceProjection {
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
        learningUnits: [],
        objectiveVersionId: null,
        activities: {
          noteId: 'note-1',
          conversationId: null,
          reviewSessionId: null,
          activeChallengeId: null,
          checkpointCount: 1,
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
    limitations: ['所有候选保持未确认，不写入正式事实。'],
    concepts: PROJECTION.concepts,
    relations: PROJECTION.relations,
    sources: PROJECTION.concepts.flatMap((concept) => concept.sources),
    objective: OVERLAYS.objective,
    activities: OVERLAYS.concepts.flatMap((concept) => concept.activities),
    evidenceOverlays: OVERLAYS.concepts,
    overlayLimitations: OVERLAYS.limitations,
    recordSummary: null,
    checkpointSummary: null,
    nextAction: null,
    subProjections: {
      conceptCandidates: {
        projectionVersion: PROJECTION.projectionVersion,
        stamp: PROJECTION.stamp,
      },
      conceptOverlays: {
        projectionVersion: OVERLAYS.projectionVersion,
        stamp: OVERLAYS.stamp,
      },
      recordSummary: null,
      workspace: { id: 't-1', revision: 3 },
    },
    ...overrides,
  }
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

function conceptNode(
  id: string,
  label: string,
  overrides: Partial<ConceptCandidate> = {},
): ConceptCandidate {
  return {
    id,
    label,
    description: null,
    status: 'unconfirmed',
    confirmed: false,
    uncertainty: { state: 'unconfirmed', basis: 'candidate_only' },
    origin: 'derived',
    proposedBy: [],
    sources: [{ sourceType: 'learning_unit', revision: 'rev-1', locator: { learningUnitId: 'unit-1' } }],
    ...overrides,
  }
}

function relationEdge(
  id: string,
  from: ConceptCandidate,
  to: ConceptCandidate,
  relationType = 'related_to',
): ConceptRelationCandidate {
  return {
    id,
    fromConceptId: from.id,
    toConceptId: to.id,
    fromLabel: from.label,
    toLabel: to.label,
    relationType,
    expression: '',
    status: 'unconfirmed',
    confirmed: false,
    uncertainty: { state: 'unconfirmed', basis: 'candidate_only' },
    origin: 'derived',
    proposedBy: [],
    sources: [{ sourceType: 'learning_unit', revision: 'rev-1', locator: {} }],
  }
}

describe('ConceptMapPage (#1158)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    getUnifiedMock.mockResolvedValue(makeUnifiedProjection())
  })

  it('shows an explicit 聚焦问题 from the workspace and lets the user switch it', async () => {
    renderPage()

    const focus = await screen.findByTestId('concept-map-focus-question')
    expect(focus).toHaveTextContent('整理实验报告')
    expect(screen.getByTestId('concept-map-focus-source')).toHaveTextContent(
      '来自学习工作区 · 核心问题',
    )

    fireEvent.click(screen.getByRole('button', { name: '改用学习空间标题' }))
    expect(screen.getByTestId('concept-map-focus-question')).toHaveTextContent('图 3 汇报')
    expect(screen.getByTestId('concept-map-focus-source')).toHaveTextContent(
      '来自学习空间标题',
    )

    fireEvent.click(screen.getByRole('button', { name: '恢复默认聚焦问题' }))
    expect(screen.getByTestId('concept-map-focus-question')).toHaveTextContent('整理实验报告')

    fireEvent.change(screen.getByLabelText('自定义聚焦问题'), {
      target: { value: '为什么图 3 与摘要相关？' },
    })
    fireEvent.click(screen.getByRole('button', { name: '应用聚焦问题' }))
    expect(screen.getByTestId('concept-map-focus-question')).toHaveTextContent(
      '为什么图 3 与摘要相关？',
    )
    expect(screen.getByTestId('concept-map-focus-source')).toHaveTextContent(
      '来自你的自定义视角',
    )
  })

  it('renders concept nodes and relation edges with proportional SVG and unconfirmed visual state', async () => {
    renderPage()

    const nodes = await screen.findAllByTestId('concept-node')
    expect(nodes).toHaveLength(2)
    expect(nodes.map((node) => node.querySelector('.concept-map-node-label')?.textContent)).toEqual([
      '图 3',
      '摘要',
    ])
    expect(screen.getByRole('button', { name: /^图 3，有困难信号，未确认，2 个来源$/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^摘要，学习中，未确认，3 个来源$/ })).toBeInTheDocument()

    const svg = screen.getByRole('group', { name: '概念关系连线' })
    expect(svg).toHaveAttribute('preserveAspectRatio', 'xMidYMid meet')

    const relation = screen.getByTestId('concept-relation')
    expect(relation).toHaveAttribute('data-relation-state', 'unconfirmed')
    expect(relation).toHaveAttribute('data-confirmed', 'false')
    expect(relation).toHaveAttribute('data-relation-type', 'co_occurs_in_source')
    expect(relation).toHaveClass('concept-map-relation--unconfirmed')
    expect(relation.querySelector('path.concept-map-relation-path')).not.toBeNull()
    expect(screen.queryByTestId('concept-relation-label-preview')).not.toBeInTheDocument()

    fireEvent.mouseEnter(relation)
    fireEvent.focus(relation)
    expect(await screen.findByTestId('concept-relation-label-preview')).toHaveTextContent('同源 · 图 3 与摘要同源共现')

    expect(screen.getByTestId('concept-map-page-tech-details')).toHaveAttribute('data-state', 'closed')
  })

  it('shows cross-source provenance, SURFACE_FLAT source groups, and Chinese terms in node and relation detail', async () => {
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: /^图 3，/ }))
    const conceptDetail = screen.getByRole('region', { name: '概念详情' })
    expect(conceptDetail).toBe(screen.getByTestId('concept-map-detail'))
    expect(within(conceptDetail).getByText('跨 2 类来源 · 共 2 条')).toBeInTheDocument()
    expect(within(conceptDetail).getByText('资料原文')).toBeInTheDocument()
    expect(within(conceptDetail).getByText('我的笔记')).toBeInTheDocument()
    expect(within(conceptDetail).getByTestId('concept-map-detail-status')).toHaveTextContent(
      '未确认',
    )
    expect(within(conceptDetail).getByTestId('concept-map-detail-uncertainty')).toHaveTextContent(
      '仅作候选线索，未确认为正式事实',
    )
    expect(within(conceptDetail).getAllByTestId('concept-map-source-group')[0]).toHaveClass(
      'rounded-card',
      'bg-[var(--surface-soft)]',
    )
    expect(within(conceptDetail).getAllByTestId('concept-map-source-group')[0].className).not.toContain('border ')
    expect(conceptDetail.textContent ?? '').not.toMatch(/StudyThread|sourceType|model_inference|ObjectiveVersion|当前状态/)

    fireEvent.click(screen.getByTestId('concept-relation'))
    const relationDetail = screen.getByRole('region', { name: '关系详情' })
    expect(within(relationDetail).getByText('图 3 → 摘要')).toBeInTheDocument()
    expect(within(relationDetail).getByText('图 3 与摘要同源共现')).toBeInTheDocument()
    expect(within(relationDetail).getByText('关系类型：同源')).toBeInTheDocument()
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
    expect(screen.getByTestId('concept-map-counts')).toHaveTextContent('2 个概念 · 1 条关系')
  })

  it('keeps the structure visible with an empty state and creation entry when no material exists', async () => {
    getUnifiedMock.mockResolvedValue(
      makeUnifiedProjection({ concepts: [], relations: [] }),
    )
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
    getUnifiedMock.mockResolvedValue(
      makeUnifiedProjection({ concepts: [], relations: [] }),
    )
    const preview: ConceptCandidateProjection = {
      ...PROJECTION,
      limitations: [],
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
    expect(screen.getByRole('button', { name: /^模型概念，学习状态暂不可用，未确认，0 个来源$/ })).toBeInTheDocument()
    const relation = screen.getByTestId('concept-relation')
    expect(relation).toHaveAttribute('data-relation-type', 'prerequisite_for')
    fireEvent.focus(relation)
    expect(await screen.findByTestId('concept-relation-label-preview')).toHaveTextContent('前置 · 先理解模型概念')

    fireEvent.click(screen.getByRole('button', { name: /^模型概念，/ }))
    const detail = screen.getByRole('region', { name: '概念详情' })
    expect(within(detail).getByText(/没有来源/)).toBeInTheDocument()
  })

  it('reports a load failure with retry', async () => {
    getUnifiedMock
      .mockRejectedValueOnce(new Error('网络中断'))
      .mockResolvedValue(makeUnifiedProjection())
    renderPage()

    const failed = await screen.findByTestId('concept-map-load-failed')
    expect(failed).toHaveTextContent('网络中断')
    fireEvent.click(screen.getByRole('button', { name: '重试读取' }))

    expect(await screen.findByTestId('concept-map-focus-question')).toHaveTextContent(
      '整理实验报告',
    )
    expect(
      await screen.findByRole('button', { name: /^图 3，/ }),
    ).toBeInTheDocument()
  })

  it('shows the read-only learning state legend with technical metadata collapsed in Disclosure', async () => {
    renderPage()

    const summary = await screen.findByTestId('concept-map-overlay-summary')
    expect(summary).toHaveTextContent('学习状态')
    expect(screen.getByTestId('concept-map-overlay-objective')).toHaveTextContent(
      '整理实验报告 · 图 3 与摘要',
    )
    const legend = screen.getByTestId('concept-map-overlay-state-legend')
    const items = within(legend).getAllByTestId('concept-map-overlay-state-legend-item')
    expect(items.map((item) => [item.getAttribute('data-overlay-state'), item.textContent])).toEqual([
      ['untouched', '○未开始 0'],
      ['touched', '◔已接触 0'],
      ['learning', '●学习中 1'],
      ['difficulty', '◆有困难信号 1'],
      ['unavailable', '–学习状态暂不可用 0'],
    ])
    expect(screen.getByTestId('concept-map-overlay-tech-details')).toHaveAttribute('data-state', 'closed')
    fireEvent.click(within(screen.getByTestId('concept-map-overlay-tech-details')).getByRole('button'))
    expect(screen.getByTestId('concept-map-overlay-objective-version')).toHaveTextContent('ov-1')
    expect(screen.getByTestId('concept-map-overlay-limitations')).toHaveTextContent(
      '不写入正式事实或掌握判定',
    )

    const nodes = await screen.findAllByTestId('concept-node')
    expect(nodes[0]).toHaveAttribute('data-overlay-state', 'difficulty')
    expect(within(nodes[0]).getByTestId('concept-node-overlay-state')).toHaveTextContent('有困难信号')
    expect(nodes[1]).toHaveAttribute('data-overlay-state', 'learning')
    expect(within(nodes[1]).getByTestId('concept-node-overlay-state')).toHaveTextContent('学习中')
  })

  it('shows a single Primary 继续学习 action, Chinese learning records, and technical details in Disclosure', async () => {
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: /^图 3，/ }))
    const detail = screen.getByRole('region', { name: '概念详情' })

    const primaryAction = within(detail).getByTestId('concept-map-continue-learning')
    expect(primaryAction).toHaveTextContent('继续学习')
    expect(primaryAction).toHaveAttribute('href', '/threads/t-1?tab=challenge&objective=ov-1')

    const overlay = within(detail).getByTestId('concept-overlay-detail')
    expect(within(overlay).getByTestId('concept-overlay-state')).toHaveTextContent('有困难信号')
    expect(within(overlay).getByTestId('concept-overlay-state-basis')).toHaveTextContent('不作为掌握结论')

    const activities = within(overlay).getAllByTestId('concept-overlay-activity')
    expect(activities).toHaveLength(2)
    expect(activities.map((item) => item.getAttribute('data-activity-type'))).toEqual([
      'question',
      'diagram',
    ])
    expect(activities[0]).toHaveTextContent('练习')
    expect(activities[0]).toHaveTextContent('已完成')
    expect(activities[1]).toHaveTextContent('图解')

    const evidence = within(overlay).getByTestId('concept-overlay-evidence-item')
    expect(evidence).toHaveAttribute('data-observation-id', 'obs-1')
    expect(evidence).toHaveTextContent('使用了提示')
    expect(evidence).toHaveTextContent('错误')
    expect(evidence).toHaveTextContent('不判定掌握')
    expect(evidence).not.toHaveTextContent('已掌握')

    const techDetails = within(overlay).getByTestId('concept-overlay-tech-details')
    expect(techDetails).toHaveAttribute('data-state', 'closed')
    fireEvent.click(within(techDetails).getByRole('button'))
    expect(within(overlay).getByTestId('concept-overlay-state-facts')).toHaveTextContent('hint_used')
    expect(within(overlay).getByTestId('concept-overlay-objective-version')).toHaveAttribute(
      'data-objective-version-id',
      'ov-1',
    )
  })

  it('reads the unified workspace projection once instead of stitching separate endpoints', async () => {
    getUnifiedMock.mockRejectedValueOnce(new Error('统一投影暂不可用'))
    renderPage()

    expect(await screen.findByTestId('concept-map-load-failed')).toHaveTextContent(
      '统一投影暂不可用',
    )
    expect(getUnifiedMock).toHaveBeenCalledTimes(1)
    expect(getUnifiedMock).toHaveBeenCalledWith('t-1', expect.objectContaining({
      signal: expect.any(AbortSignal),
    }))
    expect(screen.queryByTestId('concept-map-overlay-failed')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '重试读取' }))
    expect(await screen.findAllByTestId('concept-node')).toHaveLength(2)
    expect(getUnifiedMock).toHaveBeenCalledTimes(2)
  })

  it('keeps revision and stamp inside the collapsed technical Disclosure', async () => {
    renderPage()

    const tech = await screen.findByTestId('concept-map-page-tech-details')
    expect(tech).toHaveAttribute('data-state', 'closed')
    fireEvent.click(within(tech).getByRole('button'))
    expect(screen.getByTestId('concept-map-workspace-revision')).toHaveTextContent('工作区修订：3')
    expect(screen.getByTestId('concept-map-stamp')).toHaveTextContent('投影印章：sha256:unified')
  })

  it('gives every relation type a stable tone on the default map', async () => {
    const focus = conceptNode('c-focus', '中心')
    const upstream = conceptNode('c-in', '上游')
    const downstream = conceptNode('c-out', '下游')
    getUnifiedMock.mockResolvedValue(
      makeUnifiedProjection({
        concepts: [focus, upstream, downstream],
        relations: [
          relationEdge('r-in', upstream, focus, 'prerequisite_for'),
          relationEdge('r-out', focus, downstream, 'contrasts_with'),
        ],
      }),
    )
    renderPage()

    const relations = await screen.findAllByTestId('concept-relation')
    expect(relations.map((relation) => relation.getAttribute('data-relation-type'))).toEqual([
      'prerequisite_for',
      'contrasts_with',
    ])
    expect(relations.map((relation) => relation.getAttribute('data-relation-type-tone'))).toEqual([
      'prerequisite',
      'contrast',
    ])
    expect(relations[0]).toHaveClass('concept-map-relation--prerequisite')
    expect(relations[1]).toHaveClass('concept-map-relation--contrast')
    expect(screen.queryAllByTestId('concept-relation-type')).toHaveLength(0)
  })

  it('highlights 1-hop in place on click, then enters and exits 局部聚焦 explicitly without 继续展开', async () => {
    const focus = conceptNode('c-focus', '中心')
    const upstream = conceptNode('c-in', '上游')
    const downstream = conceptNode('c-out', '下游')
    const faraway = conceptNode('c-far', '远端')
    getUnifiedMock.mockResolvedValue(
      makeUnifiedProjection({
        concepts: [focus, upstream, downstream, faraway],
        relations: [
          relationEdge('r-in', upstream, focus, 'prerequisite_for'),
          relationEdge('r-out', focus, downstream, 'contrasts_with'),
          relationEdge('r-far', downstream, faraway, 'related_to'),
        ],
      }),
    )
    renderPage()

    const centerNode = await screen.findByRole('button', { name: /^中心，/ })
    fireEvent.click(centerNode)

    // Click keeps the full map and highlights 1-hop in place.
    expect(screen.queryByTestId('concept-map-focus-view')).not.toBeInTheDocument()
    expect(screen.getAllByTestId('concept-node')).toHaveLength(4)
    expect(screen.getByTestId('concept-map-canvas')).toHaveAttribute('data-focus-concept-id', '')
    const hopMap = Object.fromEntries(
      screen.getAllByTestId('concept-node').map((node) => [
        node.getAttribute('data-concept-id'),
        node.getAttribute('data-hop'),
      ]),
    )
    expect(hopMap).toEqual({
      'c-focus': 'focus',
      'c-in': 'neighbor',
      'c-out': 'neighbor',
      'c-far': 'dimmed',
    })

    // Explicitly enter 局部聚焦.
    fireEvent.click(screen.getByTestId('concept-map-focus-enter'))
    const focusView = screen.getByTestId('concept-map-focus-view')
    expect(focusView).toHaveAttribute('data-focus-concept-id', 'c-focus')
    expect(screen.getByTestId('concept-map-focus-summary')).toHaveTextContent(
      '局部聚焦「中心」：3 个概念 · 2 条关系',
    )
    expect(screen.getAllByTestId('concept-node').map((n) => n.getAttribute('data-concept-id'))).toEqual([
      'c-focus',
      'c-in',
      'c-out',
    ])
    expect(screen.getAllByTestId('concept-relation')).toHaveLength(2)
    expect(screen.queryByRole('button', { name: /继续展开/ })).not.toBeInTheDocument()

    // Return to full map.
    fireEvent.click(screen.getByTestId('concept-map-focus-clear'))
    expect(screen.queryByTestId('concept-map-focus-view')).not.toBeInTheDocument()
    expect(screen.getAllByTestId('concept-node')).toHaveLength(4)
  })

  it('supports zoom in, zoom out, and fit-to-canvas without losing nodes', async () => {
    renderPage()

    const canvas = await screen.findByTestId('concept-map-canvas')
    expect(canvas).toHaveAttribute('data-zoom', '1')
    expect(screen.getByTestId('concept-map-zoom-level')).toHaveTextContent('100%')

    fireEvent.click(screen.getByTestId('concept-map-zoom-in'))
    expect(canvas).toHaveAttribute('data-zoom', '1.2')
    expect(screen.getByTestId('concept-map-zoom-level')).toHaveTextContent('120%')

    fireEvent.click(screen.getByTestId('concept-map-zoom-out'))
    expect(canvas).toHaveAttribute('data-zoom', '1')

    fireEvent.click(screen.getByTestId('concept-map-zoom-in'))
    fireEvent.click(screen.getByTestId('concept-map-fit-canvas'))
    expect(canvas).toHaveAttribute('data-zoom', '1')
    expect(canvas).toHaveAttribute('data-pan-x', '0')
    expect(canvas).toHaveAttribute('data-pan-y', '0')
  })

  it('never renders 继续展开 when a node has more than 12 neighbors', async () => {
    const focus = conceptNode('c-focus', '中心')
    const neighbours = Array.from({ length: 14 }, (_, index) =>
      conceptNode('n-' + index, '邻接 ' + index),
    )
    getUnifiedMock.mockResolvedValue(
      makeUnifiedProjection({
        concepts: [focus, ...neighbours],
        relations: neighbours.map((neighbour, index) =>
          relationEdge('r-' + index, focus, neighbour, 'related_to'),
        ),
      }),
    )
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: /^中心，/ }))
    fireEvent.click(screen.getByTestId('concept-map-focus-enter'))
    expect(screen.getAllByTestId('concept-node')).toHaveLength(12)
    expect(screen.queryByTestId('concept-map-focus-expand')).not.toBeInTheDocument()
    expect(screen.getByTestId('concept-map-focus-limit-note')).toHaveTextContent(
      '另有 3 个相邻概念未在局部视图中显示，可返回全图查看。',
    )

    fireEvent.click(screen.getByTestId('concept-map-focus-clear'))
    expect(screen.queryByTestId('concept-map-focus-view')).not.toBeInTheDocument()
    expect(screen.getAllByTestId('concept-node')).toHaveLength(15)
  })

  it('supports keyboard selection of relations and layered Esc exit with focus restoration', async () => {
    renderPage()

    const relation = await screen.findByTestId('concept-relation')
    relation.focus()
    fireEvent.keyDown(relation, { key: 'Enter' })
    expect(screen.getByRole('region', { name: '关系详情' })).toBeInTheDocument()

    // Collapse desktop detail panel and re-expand it without losing selection.
    fireEvent.click(screen.getByTestId('concept-map-detail-collapse'))
    expect(screen.queryByTestId('concept-map-detail')).not.toBeInTheDocument()
    fireEvent.click(screen.getByTestId('concept-map-detail-expand'))
    expect(screen.getByRole('region', { name: '关系详情' })).toBeInTheDocument()

    // Esc clears selection and restores focus to the selected relation.
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.getByRole('region', { name: '学习地图详情' })).toBeInTheDocument()
  })

  it('filters by the overlay difficulty state and by confirmed sources', async () => {
    const difficult = conceptNode('c-difficult', '难点')
    const inferred = conceptNode('c-model', '模型推断', {
      sources: [{ sourceType: 'model_inference', revision: null, locator: {} }],
    })
    const plain = conceptNode('c-plain', '普通')
    getUnifiedMock.mockResolvedValue(
      makeUnifiedProjection({
        concepts: [difficult, inferred, plain],
        relations: [relationEdge('r-1', difficult, plain, 'related_to')],
        evidenceOverlays: [
          { ...OVERLAYS.concepts[0], conceptId: 'c-difficult', label: '难点', state: 'difficulty', stateLabel: '有困难信号' },
          { ...OVERLAYS.concepts[1], conceptId: 'c-plain', label: '普通' },
        ],
      }),
    )
    renderPage()

    await screen.findAllByTestId('concept-node')
    const difficulty = screen.getByTestId('concept-map-filter-difficulty')
    expect(difficulty).toHaveTextContent('只看有困难信号（1）')
    expect(difficulty).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(difficulty)
    expect(difficulty).toHaveAttribute('aria-pressed', 'true')
    expect(
      screen.getAllByTestId('concept-node').map((node) => node.getAttribute('data-concept-id')),
    ).toEqual(['c-difficult'])
    expect(screen.queryAllByTestId('concept-relation')).toHaveLength(0)
    fireEvent.click(difficulty)

    const confirmed = screen.getByTestId('concept-map-filter-confirmed-source')
    expect(confirmed).toHaveTextContent('只看有资料或笔记来源（2）')
    fireEvent.click(confirmed)
    expect(
      screen.getAllByTestId('concept-node').map((node) => node.getAttribute('data-concept-id')),
    ).toEqual(['c-difficult', 'c-plain'])
    expect(screen.getAllByTestId('concept-relation')).toHaveLength(1)
  })

  it('renders unknown and unavailable states as explicit gaps instead of mastery', async () => {
    const unknown = conceptNode('c-unknown', '未知概念', {
      uncertainty: { state: 'unknown', basis: 'no_state_fact' },
    })
    const noOverlay = conceptNode('c-no-overlay', '无覆盖')
    getUnifiedMock.mockResolvedValue(
      makeUnifiedProjection({
        concepts: [unknown, noOverlay],
        relations: [],
        activities: [],
        evidenceOverlays: [],
        objective: {
          objectiveVersionId: null,
          available: false,
          actionText: null,
          contentText: null,
          criterionAcceptedTexts: [],
          basis: 'thread.objectiveVersionId',
        },
      }),
    )
    renderPage()

    expect(await screen.findByTestId('concept-map-overlay-objective-unavailable')).toHaveTextContent(
      '学习目标暂不可用：当前没有可关联的学习目标，不表示未对齐。',
    )
    expect(screen.getByTestId('concept-map-absent-state-note')).toHaveTextContent(
      '状态未知与学习状态暂不可用仅表示当前没有相关记录，不表示未掌握或已掌握。',
    )

    const unknownNode = await screen.findByRole('button', { name: /^未知概念，学习状态暂不可用，状态未知，1 个来源$/ })
    expect(unknownNode).toHaveAttribute('data-uncertainty-tone', 'unknown')
    const unknownChip = within(unknownNode).getByTestId('concept-node-uncertainty')
    expect(unknownChip).toHaveAttribute('data-uncertainty-tone', 'unknown')
    expect(unknownChip).toHaveTextContent('状态未知 · 不表示未掌握')
    expect(unknownNode.textContent ?? '').not.toMatch(/已掌握|未掌握$/)

    const noOverlayNode = screen.getByRole('button', { name: /^无覆盖，学习状态暂不可用，未确认，1 个来源$/ })
    expect(noOverlayNode).toHaveAttribute('data-overlay-state', 'unavailable')
    expect(within(noOverlayNode).getByTestId('concept-node-overlay-state')).toHaveTextContent(
      '学习状态暂不可用',
    )

    fireEvent.click(noOverlayNode)
    expect(await screen.findByTestId('concept-map-overlay-unavailable')).toHaveTextContent(
      '学习状态暂不可用：当前没有该概念的学习活动与观察记录，不表示未掌握。',
    )
  })

  it('marks an unavailable overlay objective association as unavailable, not as unaligned', async () => {
    getUnifiedMock.mockResolvedValue(
      makeUnifiedProjection({
        evidenceOverlays: [
          {
            ...OVERLAYS.concepts[0],
            objective: {
              ...OVERLAYS.concepts[0].objective,
              objectiveVersionId: null,
              associated: false,
              match: 'unavailable',
              matchedFields: [],
              basis: 'no_objective_version',
            },
          },
        ],
      }),
    )
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: /^图 3，/ }))
    expect(screen.getByTestId('concept-overlay-objective-unavailable')).toHaveTextContent(
      '学习目标暂不可用：当前没有可关联的学习目标，不表示未对齐。',
    )
  })

  it('keeps the blind-spot filter in the material unit map, not in the Concept Map', async () => {
    renderPage()

    await screen.findAllByTestId('concept-node')
    expect(screen.queryByRole('button', { name: /盲区/ })).not.toBeInTheDocument()
    expect(screen.getByTestId('concept-map-filters')).not.toHaveTextContent('盲区')
  })

  it('uses an overlay drawer, collapsed 聚焦问题, and layered Esc focus restoration at narrow viewports', async () => {
    const originalMatchMedia = window.matchMedia
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: query === '(max-width: 1023px)',
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }))
    try {
      renderPage()

      const focusToggle = await screen.findByTestId('concept-map-focus-toggle')
      expect(focusToggle).toHaveAttribute('aria-expanded', 'false')

      const node = await screen.findByRole('button', { name: /^图 3，/ })
      fireEvent.click(node)

      const drawer = screen.getByTestId('concept-map-drawer')
      expect(drawer).toHaveAttribute('role', 'dialog')
      expect(drawer).toHaveAttribute('aria-modal', 'true')

      // Open technical Disclosure inside the drawer, then Esc closes only that layer first.
      const techButton = within(within(drawer).getByTestId('concept-map-tech-details')).getByRole('button')
      fireEvent.click(techButton)
      expect(techButton).toHaveAttribute('aria-expanded', 'true')

      fireEvent.keyDown(window, { key: 'Escape' })
      expect(techButton).toHaveAttribute('aria-expanded', 'false')
      expect(screen.getByTestId('concept-map-drawer')).toBeInTheDocument()

      // Next Esc closes the drawer.
      fireEvent.keyDown(window, { key: 'Escape' })
      expect(screen.queryByTestId('concept-map-drawer')).not.toBeInTheDocument()
    } finally {
      window.matchMedia = originalMatchMedia
    }
  })

  it('uses exactly one primary button (继续学习) in concept detail', async () => {
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: /^图 3，/ }))
    const detail = screen.getByRole('region', { name: '概念详情' })
    const primaryControls = detail.querySelectorAll('.bg-\\[var\\(--primary\\)\\]')
    expect(primaryControls).toHaveLength(1)
    expect(primaryControls[0]).toHaveTextContent('继续学习')
  })

  it('enforces neutral non-red/green state tokens, zero transition-all, and reduced-motion rules in CSS', () => {
    const cssPath = path.resolve(
      __dirname,
      '../components/study-thread/concept-map/concept-map.css',
    )
    const css = readFileSync(cssPath, 'utf-8')
    expect(css).not.toContain('--error-text')
    expect(css).not.toContain('--success-text')
    expect(css).not.toContain('transition-all')
    expect(css).toContain('prefers-reduced-motion: reduce')
    expect(css).toContain('var(--duration-micro)')
    expect(css).toContain('var(--duration-panel)')
    expect(css).toContain('var(--ease-desktop)')
  })

  it('supports pointer drag panning on the canvas background without dragging nodes', async () => {
    renderPage()

    const canvas = await screen.findByTestId('concept-map-canvas')
    fireEvent.pointerDown(canvas, { button: 0, pointerId: 1, clientX: 100, clientY: 100 })
    fireEvent.pointerMove(canvas, { pointerId: 1, clientX: 160, clientY: 130 })
    fireEvent.pointerUp(canvas, { pointerId: 1, clientX: 160, clientY: 130 })

    expect(canvas).toHaveAttribute('data-pan-x', '60')
    expect(canvas).toHaveAttribute('data-pan-y', '30')

    // Dragging starting on a node does not pan the canvas.
    const node = screen.getAllByTestId('concept-node')[0]
    fireEvent.pointerDown(node, { button: 0, pointerId: 2, clientX: 160, clientY: 130 })
    fireEvent.pointerMove(canvas, { pointerId: 2, clientX: 260, clientY: 230 })
    fireEvent.pointerUp(canvas, { pointerId: 2, clientX: 260, clientY: 230 })
    expect(canvas).toHaveAttribute('data-pan-x', '60')
    expect(canvas).toHaveAttribute('data-pan-y', '30')
  })
})
