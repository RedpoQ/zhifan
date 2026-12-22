import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  getLearningWorkspaceProjection,
  previewConceptCandidates,
  type ConceptCandidate,
  type ConceptCandidateProjection,
  type ConceptMapOverlays,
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

const OVERLAYS: ConceptMapOverlays = {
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
      await screen.findByRole('button', { name: '图 3，未确认，2 个来源' }),
    ).toBeInTheDocument()
  })

  it('shows the read-only overlay summary with four deterministic state regions', async () => {
    renderPage()

    const summary = await screen.findByTestId('concept-map-overlay-summary')
    expect(summary).toHaveTextContent('学习覆盖层（只读）')
    expect(screen.getByTestId('concept-map-overlay-objective-version')).toHaveTextContent(
      'ObjectiveVersion ov-1',
    )
    expect(screen.getByTestId('concept-map-overlay-objective')).toHaveTextContent(
      '整理实验报告 · 图 3 与摘要',
    )
    const legend = screen.getByTestId('concept-map-overlay-state-legend')
    const items = within(legend).getAllByTestId('concept-map-overlay-state-legend-item')
    expect(items.map((item) => [item.getAttribute('data-overlay-state'), item.textContent])).toEqual([
      ['touched', '已接触 0'],
      ['learning', '正在学习 1'],
      ['difficulty', '存在困难 1'],
      ['untouched', '待学习 0'],
    ])
    expect(screen.getByTestId('concept-map-overlay-limitations')).toHaveTextContent(
      '不写入正式事实或掌握判定',
    )

    const nodes = await screen.findAllByTestId('concept-node')
    expect(nodes[0]).toHaveAttribute('data-overlay-state', 'difficulty')
    expect(within(nodes[0]).getByTestId('concept-node-overlay-state')).toHaveTextContent(
      '存在困难',
    )
    expect(nodes[1]).toHaveAttribute('data-overlay-state', 'learning')
    expect(within(nodes[1]).getByTestId('concept-node-overlay-state')).toHaveTextContent(
      '正在学习',
    )
  })

  it('shows objective association, activity types, evidence facts and next activity entry', async () => {
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: '图 3，未确认，2 个来源' }))
    const detail = screen.getByRole('region', { name: '概念节点详情' })
    const overlay = within(detail).getByTestId('concept-overlay-detail')
    expect(within(overlay).getByTestId('concept-overlay-state')).toHaveTextContent('存在困难')
    expect(within(overlay).getByTestId('concept-overlay-state-basis')).toHaveTextContent(
      '使用了提示或作答结果为错误/部分正确',
    )
    expect(within(overlay).getByTestId('concept-overlay-state-facts')).toHaveTextContent(
      'hint_used',
    )

    const objective = within(overlay).getByTestId('concept-overlay-objective-version')
    expect(objective).toHaveAttribute('data-objective-version-id', 'ov-1')
    expect(objective).toHaveAttribute('data-objective-match', 'definition')
    expect(objective).toHaveTextContent('ObjectiveVersion ov-1')
    expect(within(overlay).getByTestId('concept-overlay-objective-basis')).toHaveTextContent(
      'contentText',
    )

    const activities = within(overlay).getAllByTestId('concept-overlay-activity')
    expect(activities).toHaveLength(2)
    expect(activities.map((item) => item.getAttribute('data-activity-type'))).toEqual([
      'question',
      'diagram',
    ])
    expect(activities[0]).toHaveTextContent('题目')
    expect(activities[0]).toHaveTextContent('practice · completed'.replace('completed', '已完成'))
    expect(activities[1]).toHaveTextContent('图解')

    const evidence = within(overlay).getByTestId('concept-overlay-evidence-item')
    expect(evidence).toHaveAttribute('data-observation-id', 'obs-1')
    expect(evidence).toHaveAttribute('data-hint-used', 'true')
    expect(evidence).toHaveAttribute('data-result', 'wrong')
    expect(evidence).toHaveTextContent('使用了提示')
    expect(evidence).toHaveTextContent('错误（wrong）')
    expect(evidence).toHaveTextContent('不判定掌握')
    expect(evidence).not.toHaveTextContent('已掌握')
    expect(within(overlay).getByTestId('concept-overlay-evidence-note')).toHaveTextContent(
      '只显示表现事实，不给出掌握结论',
    )

    const next = within(overlay).getByTestId('concept-overlay-next-activity')
    expect(next).toHaveAttribute('data-activity-kind', 'review')
    expect(next).toHaveAttribute('data-activity-type', 'review')
    expect(next).toHaveAttribute('data-objective-version-id', 'ov-1')
    expect(next).toHaveAttribute('data-objective-aligned', 'true')
    expect(within(next).getByTestId('concept-overlay-next-activity-objective')).toHaveTextContent(
      '与当前 Objective ov-1 对齐',
    )
    expect(within(next).getByTestId('concept-overlay-next-activity-link')).toHaveAttribute(
      'href',
      '/threads/t-1?tab=challenge&objective=ov-1',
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

  it('shows the unified workspace revision and rollup stamp from the shared projection', async () => {
    renderPage()

    expect(await screen.findByTestId('concept-map-workspace-revision')).toHaveTextContent(
      '工作区 revision 3',
    )
    expect(screen.getByTestId('concept-map-stamp')).toHaveTextContent(
      '印章 sha256:unified',
    )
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
    // The type badge belongs to the focused 1-hop view, not to the full map.
    expect(screen.queryAllByTestId('concept-relation-type')).toHaveLength(0)
  })

  it('focuses the opened node and shows only its 1-hop in and out edges', async () => {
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

    fireEvent.click(await screen.findByRole('button', { name: '中心，未确认，1 个来源' }))

    const focusView = screen.getByTestId('concept-map-focus-view')
    expect(focusView).toHaveAttribute('data-focus-concept-id', 'c-focus')
    expect(screen.getByTestId('concept-map-focus-summary')).toHaveTextContent(
      '聚焦「中心」：3 个 Concept · 2 条 1-hop 关系 · 相邻 Concept 2 个',
    )
    expect(screen.getByTestId('concept-map-canvas')).toHaveAttribute(
      'data-focus-concept-id',
      'c-focus',
    )
    const nodes = screen.getAllByTestId('concept-node')
    expect(nodes.map((node) => node.getAttribute('data-concept-id'))).toEqual([
      'c-focus',
      'c-in',
      'c-out',
    ])
    expect(nodes[0]).toHaveAttribute('data-focused', 'true')

    // Only the edges that touch the focused node belong to the 1-hop view.
    expect(screen.getAllByTestId('concept-relation')).toHaveLength(2)
    const typeBadges = screen.getAllByTestId('concept-relation-type')
    expect(typeBadges.map((badge) => badge.getAttribute('data-relation-type'))).toEqual([
      'prerequisite_for',
      'contrasts_with',
    ])
    expect(typeBadges.map((badge) => badge.getAttribute('data-relation-type-tone'))).toEqual([
      'prerequisite',
      'contrast',
    ])
    expect(typeBadges.map((badge) => badge.textContent)).toEqual(['前置', '对比'])
    const legend = screen.getByTestId('concept-map-relation-type-legend')
    expect(
      within(legend)
        .getAllByTestId('concept-map-relation-type-legend-item')
        .map((item) => [item.getAttribute('data-relation-type'), item.getAttribute('data-relation-type-tone')]),
    ).toEqual([
      ['prerequisite_for', 'prerequisite'],
      ['contrasts_with', 'contrast'],
    ])
  })

  it('caps the 1-hop view at 12 concepts and can expand or return to the full map', async () => {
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

    fireEvent.click(await screen.findByRole('button', { name: '中心，未确认，1 个来源' }))
    expect(screen.getAllByTestId('concept-node')).toHaveLength(12)
    expect(screen.getByTestId('concept-map-focus-summary')).toHaveTextContent(
      '相邻 Concept 14 个',
    )

    fireEvent.click(screen.getByTestId('concept-map-focus-expand'))
    expect(screen.getAllByTestId('concept-node')).toHaveLength(15)
    expect(screen.queryByTestId('concept-map-focus-expand')).not.toBeInTheDocument()

    fireEvent.click(screen.getByTestId('concept-map-focus-clear'))
    expect(screen.queryByTestId('concept-map-focus-view')).not.toBeInTheDocument()
    expect(screen.getAllByTestId('concept-node')).toHaveLength(15)
    expect(screen.getByTestId('concept-map-canvas')).toHaveAttribute('data-focus-concept-id', '')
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
          { ...OVERLAYS.concepts[0], conceptId: 'c-difficult', label: '难点', state: 'difficulty', stateLabel: '存在困难' },
          { ...OVERLAYS.concepts[1], conceptId: 'c-plain', label: '普通' },
        ],
      }),
    )
    renderPage()

    await screen.findAllByTestId('concept-node')
    const difficulty = screen.getByTestId('concept-map-filter-difficulty')
    expect(difficulty).toHaveTextContent('只看困难（1）')
    expect(difficulty).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(difficulty)
    expect(difficulty).toHaveAttribute('aria-pressed', 'true')
    expect(
      screen.getAllByTestId('concept-node').map((node) => node.getAttribute('data-concept-id')),
    ).toEqual(['c-difficult'])
    expect(screen.queryAllByTestId('concept-relation')).toHaveLength(0)
    fireEvent.click(difficulty)

    const confirmed = screen.getByTestId('concept-map-filter-confirmed-source')
    expect(confirmed).toHaveTextContent('只看已确认来源（2）')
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
      'Objective 关联不可用：当前投影没有可用的 ObjectiveVersion，不表示未对齐。',
    )
    expect(screen.getByTestId('concept-map-absent-state-note')).toHaveTextContent(
      '状态未知与状态不可用只表示投影没有事实，不代表未掌握或已掌握。',
    )

    const unknownNode = await screen.findByRole('button', { name: '未知概念，状态未知，1 个来源' })
    expect(unknownNode).toHaveAttribute('data-uncertainty-tone', 'unknown')
    const unknownChip = within(unknownNode).getByTestId('concept-node-uncertainty')
    expect(unknownChip).toHaveAttribute('data-uncertainty-tone', 'unknown')
    expect(unknownChip).toHaveTextContent('状态未知 · 不表示未掌握')
    expect(unknownNode.textContent ?? '').not.toMatch(/已掌握|未掌握$/)

    const noOverlayNode = screen.getByRole('button', { name: '无覆盖，未确认，1 个来源' })
    expect(noOverlayNode).toHaveAttribute('data-overlay-state', 'unavailable')
    expect(within(noOverlayNode).getByTestId('concept-node-overlay-state')).toHaveTextContent(
      '覆盖状态不可用',
    )

    fireEvent.click(noOverlayNode)
    expect(await screen.findByTestId('concept-map-overlay-unavailable')).toHaveTextContent(
      '覆盖状态不可用：当前投影没有该 Concept 的活动与观察事实，不表示未掌握。',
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

    fireEvent.click(await screen.findByRole('button', { name: '图 3，未确认，2 个来源' }))
    expect(screen.getByTestId('concept-overlay-objective-unavailable')).toHaveTextContent(
      'Objective 关联不可用：当前投影没有可关联的 ObjectiveVersion，不表示该 Concept 未对齐。',
    )
  })

  it('keeps the blind-spot filter in the material unit map, not in the Concept Map', async () => {
    renderPage()

    await screen.findAllByTestId('concept-node')
    expect(screen.queryByRole('button', { name: /盲区/ })).not.toBeInTheDocument()
    expect(screen.getByTestId('concept-map-filters')).not.toHaveTextContent('盲区')
  })
})
