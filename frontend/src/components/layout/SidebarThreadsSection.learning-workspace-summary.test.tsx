/**
 * #1156：侧栏只消费学习线程的只读投影，展示可继续学习摘要、继续入口与初始入口，
 * 同时保留原有资料章节入口。
 */
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { SidebarThreadsSection } from '@/components/layout/SidebarThreadsSection'
import type { ReleaseState, UnitRelease } from '@/lib/clients/release'
import type {
  LearningWorkspaceProjection,
  StudyThreadSummary,
  ThreadRecordBucket,
  ThreadRecordSummary,
  ThreadRecordSummaryItem,
} from '@/lib/clients/study-threads'
import { studyThreadPath, studyThreadQuizPath } from '@/lib/routes'

const {
  getDocumentsMock,
  getLearningUnitsMock,
  getTeachingOutlineMock,
  hideLearningUnitMock,
  mergeLearningUnitsMock,
  listStudyThreadsMock,
  createStudyThreadMock,
  getLearningUnitsReleaseMock,
  getLearningWorkspaceProjectionMock,
} = vi.hoisted(() => ({
  getDocumentsMock: vi.fn(),
  getLearningUnitsMock: vi.fn(),
  getTeachingOutlineMock: vi.fn(),
  hideLearningUnitMock: vi.fn(),
  mergeLearningUnitsMock: vi.fn(),
  listStudyThreadsMock: vi.fn(),
  createStudyThreadMock: vi.fn(),
  getLearningUnitsReleaseMock: vi.fn(),
  getLearningWorkspaceProjectionMock: vi.fn(),
}))

vi.mock('@/lib/api', () => ({
  getDocuments: getDocumentsMock,
  getLearningUnits: getLearningUnitsMock,
  getTeachingOutline: getTeachingOutlineMock,
  hideLearningUnit: hideLearningUnitMock,
  mergeLearningUnits: mergeLearningUnitsMock,
}))

vi.mock('@/lib/clients/release', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/release')>()
  return { ...actual, getLearningUnitsRelease: getLearningUnitsReleaseMock }
})

vi.mock('@/lib/clients/study-threads', () => ({
  createStudyThread: createStudyThreadMock,
  getLearningWorkspaceProjection: getLearningWorkspaceProjectionMock,
  listStudyThreads: listStudyThreadsMock,
  nextIdempotencyKey: vi.fn(() => 'idem-1'),
  notifyStudyThreadsChanged: vi.fn(),
  subscribeStudyThreadsChanged: vi.fn(() => () => undefined),
}))

const DOC = {
  id: 'doc-1',
  title: '线性代数导论',
  fileName: 'linear-algebra.pdf',
  pageCount: 12,
  chunkCount: 24,
  status: 'ready' as const,
  createdAt: '2026-11-20T00:00:00Z',
}

const UNIT = {
  id: 'unit-1',
  documentId: 'doc-1',
  title: '第一章 向量空间',
  summary: '向量空间基础',
  keyPoints: ['资料要点不该拼进摘要'],
  difficulties: ['资料难点不该拼进摘要'],
  sourceRefs: [],
  status: 'ready' as const,
  dueCount: 0,
}

function releaseFixture(unitId: string, state: ReleaseState): UnitRelease {
  return {
    learningUnitId: unitId,
    state,
    consecutiveIndependentPasses: 0,
    isBlindSpot: false,
    conditions: {
      inSessionIndependentPass: false,
      crossDayIndependentPasses: 0,
      requiredCrossDayIndependentPasses: 2,
    },
  }
}

function recordItem(overrides: {
  taskLabel: string
  bucket: ThreadRecordBucket
  basis: string
  kind: string
  recordId?: string
}): ThreadRecordSummaryItem {
  return {
    threadId: 'thread-1',
    taskKey: `${overrides.kind}:${overrides.recordId ?? 'r1'}`,
    taskLabel: overrides.taskLabel,
    category: 'unknown',
    categoryLabel: '未知',
    bucket: overrides.bucket,
    basis: overrides.basis,
    limitations: [],
    occurredAt: '2026-12-01T10:00:00Z',
    record: {
      kind: overrides.kind,
      id: overrides.recordId ?? 'r1',
      threadId: 'thread-1',
    },
    recordId: overrides.recordId ?? 'r1',
  }
}

function recordSummary(
  items: ThreadRecordSummaryItem[],
  state: ThreadRecordSummary['state'] = 'ready',
): ThreadRecordSummary {
  const byBucket = (bucket: ThreadRecordBucket) => items.filter((item) => item.bucket === bucket)
  const progress = byBucket('progress')
  const needsHelp = byBucket('needs_help')
  const toVerify = byBucket('to_verify')
  return {
    version: 'thread_record_summary_v1',
    threadId: 'thread-1',
    state,
    items,
    progress,
    needsHelp,
    toVerify,
    withdrawnCount: 0,
    counts: {
      progress: progress.length,
      needsHelp: needsHelp.length,
      toVerify: toVerify.length,
    },
    limitations: ['只展示已有记录，不代表长期能力或掌握结论'],
  }
}

function threadFixture(
  overrides: Partial<StudyThreadSummary> & Pick<StudyThreadSummary, 'id'>,
): StudyThreadSummary {
  return {
    title: null,
    problemStatement: '准备线性代数期中',
    checkpointSummary: null,
    nextAction: null,
    revision: 1,
    sourceRef: null,
    noteId: null,
    conversationId: null,
    reviewSessionId: null,
    objectiveVersionId: null,
    createdAt: '2026-12-01T10:00:00Z',
    updatedAt: '2026-12-01T10:00:00Z',
    schedule: null,
    recordSummary: null,
    ...overrides,
  }
}

function projectionFixture(thread: StudyThreadSummary): LearningWorkspaceProjection {
  const problem = thread.problemStatement.trim()
  const title = (thread.title ?? '').trim()
  const focus = problem
    ? { text: problem, source: '来自学习工作区 · 核心问题', basis: 'problemStatement' }
    : title
      ? { text: title, source: '来自学习工作区 · 标题', basis: 'title' }
      : { text: '尚未设置聚焦问题', source: '来源未指定', basis: 'none' }
  return {
    projectionVersion: 'learning_workspace_projection_v1',
    workspace: {
      id: thread.id,
      revision: thread.revision,
      identity: { id: thread.id, revision: thread.revision },
      title: thread.title,
      problemStatement: thread.problemStatement,
      objectiveVersionId: thread.objectiveVersionId,
      sourceState: { status: 'none', source: null, detail: null },
      mounts: {
        learningUnits: [],
        objectiveVersionId: thread.objectiveVersionId,
        activities: {
          noteId: thread.noteId,
          conversationId: thread.conversationId,
          reviewSessionId: thread.reviewSessionId,
          activeChallengeId: null,
          checkpointCount: 0,
        },
        sources: [],
      },
    },
    focusQuestion: {
      text: focus.text,
      source: focus.source,
      basis: focus.basis,
      alternatives: {
        problemStatement: problem || null,
        title: title || null,
      },
    },
    revision: thread.revision,
    stamp: `sha256:${thread.id}`,
    readOnly: true,
    writesFormalFacts: false,
    limitations: [],
    concepts: [],
    relations: [],
    sources: [],
    objective: {
      objectiveVersionId: thread.objectiveVersionId,
      available: Boolean(thread.objectiveVersionId),
      actionText: null,
      contentText: null,
      criterionAcceptedTexts: [],
      basis: thread.objectiveVersionId
        ? 'thread.objectiveVersionId'
        : 'workspace_has_no_objective_version',
    },
    activities: [],
    evidenceOverlays: [],
    overlayLimitations: [],
    recordSummary: thread.recordSummary ?? null,
    checkpointSummary: thread.checkpointSummary,
    nextAction: thread.nextAction,
    subProjections: {
      conceptCandidates: {
        projectionVersion: 'concept_candidate_projection_v1',
        stamp: 'sha256:candidates',
      },
      conceptOverlays: {
        projectionVersion: 'concept_overlay_projection_v1',
        stamp: 'sha256:overlays',
      },
      recordSummary: thread.recordSummary
        ? {
            version: thread.recordSummary.version,
            state: thread.recordSummary.state,
            counts: thread.recordSummary.counts,
          }
        : null,
      workspace: { id: thread.id, revision: thread.revision },
    },
  }
}

function mockThreads(threads: StudyThreadSummary[]) {
  listStudyThreadsMock.mockResolvedValue({ threads, nextCursor: null })
  getLearningWorkspaceProjectionMock.mockImplementation(
    async (threadId: string) => {
      const thread = threads.find((item) => item.id === threadId)
      if (!thread) throw new Error(`unknown thread ${threadId}`)
      return projectionFixture(thread)
    },
  )
}

function LocationProbe() {
  const location = useLocation()
  return <div data-testid="location-path">{location.pathname}{location.search}</div>
}

function renderSection() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route
          path="*"
          element={
            <>
              <SidebarThreadsSection collapsed={false} />
              <LocationProbe />
            </>
          }
        />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  getDocumentsMock.mockResolvedValue({ documents: [], total: 0 })
  getLearningUnitsMock.mockResolvedValue({ documentId: 'doc-1', units: [], total: 0 })
  getTeachingOutlineMock.mockResolvedValue({ documentId: 'doc-1', sections: [] })
  hideLearningUnitMock.mockResolvedValue({ status: 'hidden' })
  mergeLearningUnitsMock.mockResolvedValue({})
  getLearningUnitsReleaseMock.mockImplementation(async (unitIds: string[]) =>
    new Map(unitIds.map((id) => [id, releaseFixture(id, 'not_started')])),
  )
  listStudyThreadsMock.mockResolvedValue({ threads: [], nextCursor: null })
})

describe('侧栏学习空间摘要', () => {
  it('展示名称、学习问题、目标指针、当前困难与上次位置，并从继续入口进入巩固测验', async () => {
    mockThreads([
      threadFixture({
        id: 'thread-9',
        title: '线性代数期中',
        problemStatement: '为什么行列式等于体积缩放',
        objectiveVersionId: 'objective-v1',
        nextAction: '先复习特征值定义',
        recordSummary: recordSummary([
          recordItem({
            kind: 'challenge',
            recordId: 'challenge-1',
            taskLabel: '判断特征值定义',
            bucket: 'needs_help',
            basis: '正式作答结果错误，仍需帮助或再次验证',
          }),
        ]),
      }),
    ])
    const user = userEvent.setup()
    renderSection()

    const card = await screen.findByTestId('workspace-summary-thread-9')
    expect(within(card).getByRole('heading', { name: /线性代数期中/ })).toBeInTheDocument()
    expect(within(card).getByTestId('workspace-summary-problem')).toHaveTextContent(
      '学习问题：为什么行列式等于体积缩放',
    )
    expect(within(card).getByTestId('workspace-summary-objective')).toHaveTextContent(
      '当前目标：已记录能力目标',
    )
    expect(within(card).getByTestId('workspace-summary-status')).toHaveTextContent(
      '当前需要帮助：判断特征值定义 · 正式作答结果错误，仍需帮助或再次验证',
    )
    expect(within(card).getByTestId('workspace-summary-next-action')).toHaveTextContent(
      '下一步：先复习特征值定义',
    )
    expect(within(card).getByTestId('workspace-summary-position')).toHaveTextContent(
      '上次位置：演练题「判断特征值定义」',
    )

    const continueLink = within(card).getByRole('link', { name: '继续学习' })
    expect(continueLink).toHaveAttribute('href', studyThreadQuizPath('thread-9'))
    await user.click(continueLink)
    expect(screen.getByTestId('location-path')).toHaveTextContent(studyThreadQuizPath('thread-9'))
  })

  it('上次位置是学习记录时回到线程页，而不是凭空跳到测验', async () => {
    mockThreads([
      threadFixture({
        id: 'thread-record',
        title: '实验报告',
        problemStatement: '梳理图 3 的因果链',
        recordSummary: recordSummary([
          recordItem({
            kind: 'checkpoint',
            recordId: 'checkpoint-1',
            taskLabel: '先讲图 3 的因果链',
            bucket: 'to_verify',
            basis: '学习者自述记录，没有对应正式判定',
          }),
        ]),
      }),
    ])
    const user = userEvent.setup()
    renderSection()

    const card = await screen.findByTestId('workspace-summary-thread-record')
    expect(within(card).getByTestId('workspace-summary-status')).toHaveTextContent(
      '待验证：先讲图 3 的因果链 · 学习者自述记录，没有对应正式判定',
    )
    expect(within(card).getByTestId('workspace-summary-position')).toHaveTextContent(
      '上次位置：学习记录「先讲图 3 的因果链」',
    )
    const continueLink = within(card).getByRole('link', { name: '继续学习' })
    expect(continueLink).toHaveAttribute('href', studyThreadPath('thread-record'))
    await user.click(continueLink)
    expect(screen.getByTestId('location-path')).toHaveTextContent(studyThreadPath('thread-record'))
  })

  it('没有近期活动时给出初始入口，不把派生占位当成已完成步骤', async () => {
    mockThreads([
      threadFixture({
        id: 'thread-new',
        problemStatement: '准备线性代数期中',
        checkpointSummary: '待开始：准备线性代数期中',
        nextAction: '进入「准备线性代数期中」继续下一步',
        recordSummary: recordSummary([], 'no_records'),
      }),
    ])
    renderSection()

    const card = await screen.findByTestId('workspace-summary-thread-new')
    expect(within(card).getByTestId('workspace-summary-status')).toHaveTextContent(
      '还没有学习记录，先从这个学习问题开始。',
    )
    expect(within(card).queryByTestId('workspace-summary-next-action')).toBeNull()
    expect(within(card).getByTestId('workspace-summary-position')).toHaveTextContent(
      '上次位置：尚未开始',
    )
    const startLink = within(card).getByRole('link', { name: '开始学习' })
    expect(startLink).toHaveAttribute('href', studyThreadPath('thread-new'))
    expect(card).not.toHaveTextContent('掌握')
  })

  it('如实展示单次正确记录，不把模型推断或单次作答写成掌握结论', async () => {
    mockThreads([
      threadFixture({
        id: 'thread-progress',
        title: '特征值练习',
        problemStatement: '判断特征值定义',
        recordSummary: recordSummary([
          recordItem({
            kind: 'challenge',
            recordId: 'challenge-2',
            taskLabel: '判断特征值定义',
            bucket: 'progress',
            basis: '正式作答结果正确，作答前应用内未展示提示',
          }),
        ]),
      }),
    ])
    renderSection()

    const card = await screen.findByTestId('workspace-summary-thread-progress')
    expect(within(card).getByTestId('workspace-summary-status')).toHaveTextContent(
      '最近记录：判断特征值定义 · 正式作答结果正确，作答前应用内未展示提示',
    )
    expect(card).not.toHaveTextContent('掌握')
    expect(card).not.toHaveTextContent('长期能力')
  })

  it('保留原有资料章节入口，且不从资料要点/难点自行拼学习结构', async () => {
    getDocumentsMock.mockResolvedValue({ documents: [DOC], total: 1 })
    getLearningUnitsMock.mockResolvedValue({ documentId: 'doc-1', units: [UNIT], total: 1 })
    mockThreads([
      threadFixture({
        id: 'thread-1',
        title: '图 3 汇报',
        problemStatement: '完成图 3 的因果链汇报',
        sourceRef: { documentId: 'doc-1', learningUnitId: 'unit-1' },
        recordSummary: recordSummary([], 'no_records'),
      }),
    ])
    const user = userEvent.setup()
    renderSection()

    const card = await screen.findByTestId('workspace-summary-thread-1')
    expect(card).toHaveTextContent('完成图 3 的因果链汇报')
    expect(card).not.toHaveTextContent('资料要点不该拼进摘要')
    expect(card).not.toHaveTextContent('资料难点不该拼进摘要')

    const chapter = screen.getByRole('button', { name: /^(待复查)?第一章 向量空间/ })
    expect(chapter).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '在工作区阅读 第一章 向量空间' })).toBeInTheDocument()
    await user.click(chapter)
    expect(screen.getByTestId('location-path')).toHaveTextContent('/learning')
    expect(createStudyThreadMock).not.toHaveBeenCalled()
  })

  it('资料章节树隐藏自由课题时也不把独立课题摘要塞进树里', async () => {
    mockThreads([
      threadFixture({
        id: 'thread-free',
        title: '独立提问：为什么行列式等于体积缩放',
        problemStatement: '行列式几何含义',
        recordSummary: recordSummary([], 'no_records'),
      }),
    ])
    render(
      <MemoryRouter initialEntries={['/materials']}>
        <SidebarThreadsSection collapsed={false} showStandalone={false} />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('region', { name: '我的学习' })).toBeInTheDocument()
    expect(screen.queryByTestId('sidebar-workspace-summary')).toBeNull()
  })

  it('从统一投影派生摘要并携带同一 workspace revision 与 stamp', async () => {
    mockThreads([
      threadFixture({
        id: 'thread-shared',
        title: '同源学习空间',
        problemStatement: '侧栏与地图读同一份投影',
        recordSummary: recordSummary([], 'no_records'),
      }),
    ])
    renderSection()

    const card = await screen.findByTestId('workspace-summary-thread-shared')
    expect(card).toHaveAttribute('data-workspace-id', 'thread-shared')
    expect(card).toHaveAttribute('data-workspace-revision', '1')
    expect(card).toHaveAttribute('data-projection-stamp', 'sha256:thread-shared')
    expect(within(card).getByTestId('workspace-summary-status')).toHaveTextContent(
      '还没有学习记录，先从这个学习问题开始。',
    )
  })
})
