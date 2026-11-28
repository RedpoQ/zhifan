import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AgentDock } from '@/components/layout/AgentDock'
import { AgentToggle } from '@/components/layout/AgentToggle'
import { TopNav } from '@/components/layout/TopNav'
import { getDocuments, getLearningUnitReading, getLearningUnits } from '@/lib/api'
import { agentSession } from '@/lib/agent/session-store'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'
import {
  createRun,
  getAgentCapability,
  getLearningContext,
  getRun,
  getRunEvents,
  listMessages,
} from '@/lib/clients/agent'
import { generateUnitExplanation, getUnitExplanation } from '@/lib/clients/artifacts'
import { updateNote } from '@/lib/clients/notes'
import { getReviewSession } from '@/lib/clients/review'
import { getConfigStatus } from '@/lib/desktop-config-api'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))
import {
  generatePracticePack,
  getPracticePack,
  getStudyThreadBundle,
  startThreadChallenge,
  StudyThreadApiError,
  submitPracticePackItem,
  submitThreadChallenge,
  type StudyThreadBundle,
  type StudyThreadChallenge,
  type StudyThreadCheckpoint,
  type SubmitPracticePackItemResult,
} from '@/lib/clients/study-threads'
import { studyThreadDraftStore } from '@/lib/study-thread/draft-persistence'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'
import { findOpenContentTab } from '@/lib/workspace/open-content'
import { workspaceStore } from '@/lib/workspace/workspace-store'
import { StudyThreadPage } from './StudyThreadPage'

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    getStudyThreadBundle: vi.fn(),
    updateStudyThread: vi.fn(),
    getPracticePack: vi.fn(),
    generatePracticePack: vi.fn(),
    submitPracticePackItem: vi.fn(),
    startThreadChallenge: vi.fn(),
    submitThreadChallenge: vi.fn(),
  }
})

vi.mock('@/lib/clients/review', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/review')>()
  return {
    ...actual,
    getReviewSession: vi.fn(),
  }
})

vi.mock('@/lib/clients/artifacts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/artifacts')>()
  return {
    ...actual,
    getUnitExplanation: vi.fn(),
    generateUnitExplanation: vi.fn(),
  }
})

vi.mock('@/lib/clients/notes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/notes')>()
  return {
    ...actual,
    updateNote: vi.fn(),
    createNote: vi.fn(),
  }
})

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return {
    ...actual,
    getAgentCapability: vi.fn(),
    getLearningContext: vi.fn(),
    createRun: vi.fn(),
    getRun: vi.fn(),
    getRunEvents: vi.fn(),
    listMessages: vi.fn(),
    listConversationArtifacts: vi.fn().mockResolvedValue([]),
  }
})

vi.mock('@/lib/desktop-config-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/desktop-config-api')>()
  return {
    ...actual,
    getConfigStatus: vi.fn(),
  }
})

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getDocuments: vi.fn(),
    getLearningUnits: vi.fn(),
    getLearningUnitReading: vi.fn(),
  }
})

const getBundleMock = vi.mocked(getStudyThreadBundle)
const updateNoteMock = vi.mocked(updateNote)
const getCapabilityMock = vi.mocked(getAgentCapability)
const getLearningContextMock = vi.mocked(getLearningContext)
const getConfigStatusMock = vi.mocked(getConfigStatus)
const createRunMock = vi.mocked(createRun)
const getRunMock = vi.mocked(getRun)
const getRunEventsMock = vi.mocked(getRunEvents)
const listMessagesMock = vi.mocked(listMessages)
const getDocumentsMock = vi.mocked(getDocuments)
const getLearningUnitsMock = vi.mocked(getLearningUnits)
const getLearningUnitReadingMock = vi.mocked(getLearningUnitReading)
const getExplanationMock = vi.mocked(getUnitExplanation)
const generateExplanationMock = vi.mocked(generateUnitExplanation)
const getPracticePackMock = vi.mocked(getPracticePack)
const generatePracticePackMock = vi.mocked(generatePracticePack)
const submitPracticePackItemMock = vi.mocked(submitPracticePackItem)
const startThreadChallengeMock = vi.mocked(startThreadChallenge)
const submitThreadChallengeMock = vi.mocked(submitThreadChallenge)
const getReviewSessionMock = vi.mocked(getReviewSession)

function fixtureBundle(): StudyThreadBundle {
  return {
    thread: {
      id: 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3',
      title: '周五实验报告汇报',
      problemStatement: '向同事说明图表结果及其证据边界',
      checkpointSummary: null,
      nextAction: null,
      revision: 3,
      sourceRef: null,
      noteId: 'note-5c19747c0201496082482b17937b806a',
      conversationId: 'conversation-9b445780b0374f639c082018923a681f',
      reviewSessionId: 'review-session-abaae2eca4d74097999db022804b8b9a',
      createdAt: '2026-11-18T03:37:49+00:00',
      updatedAt: '2026-11-18T03:37:49+00:00',
    },
    artifactNoteState: {
      status: 'ready',
      note: {
        id: 'note-5c19747c0201496082482b17937b806a',
        title: '周五实验报告汇报',
        bodyMarkdown: '初稿：图 3 显示相关性。',
        revision: 2,
        deletedAt: null,
        folderId: null,
        createdAt: '2026-11-18T03:37:49+00:00',
        updatedAt: '2026-11-18T03:37:49+00:00',
      },
    },
    sourceState: {
      status: 'none',
      source: null,
      detail: null,
    },
    checkpoints: [],
    activeChallenge: null,
    latestSubmission: null,
    schedule: null,
  }
}

function renderThread(id = 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3') {
  return render(
    <MemoryRouter initialEntries={[`/threads/${id}`]}>
      <Routes>
        <Route path="/threads/:threadId" element={<StudyThreadPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('StudyThreadPage (V4 multi-pane workbench)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    resetChromeLayout()
    studyThreadDraftStore.resetForTests()
    paneContentStore.resetForTests()
    threadWorkbenchBridge.resetForTests()
    agentSession.reset()
    // 工作区是模块级单例：本文件会往里开标签，用例之间必须清掉。
    workspaceStore.reset()
    getCapabilityMock.mockResolvedValue({
      runtime_ready: false,
      profile_ready: false,
      credential_configured: false,
      reason: 'no_active_provider',
    })
    getConfigStatusMock.mockResolvedValue({
      configured: false,
      provider: null,
      has_api_key: false,
      base_url: null,
      model: null,
      llm_enabled: false,
      state: 'unconfigured',
      last_test_message: null,
    })
    listMessagesMock.mockResolvedValue({
      conversationId: 'conversation-9b445780b0374f639c082018923a681f',
      messages: [],
      nextCursor: 0,
      hasMore: false,
    })
    getLearningContextMock.mockResolvedValue({
      goal: null,
      material: null,
      thread: {
        id: 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3',
        revision: 3,
        updatedAt: null,
        conversationId: 'conversation-9b445780b0374f639c082018923a681f',
        title: '周五实验报告汇报',
        problemStatement: '向同事说明图表结果及其证据边界',
        checkpointSummary: null,
        nextAction: null,
        sourceState: 'unbound',
        source: null,
        noteId: 'note-5c19747c0201496082482b17937b806a',
        noteState: 'ready',
        note: null,
        checkpoints: [],
        omittedCheckpoints: 0,
        checkpointLimit: 20,
      },
      stamp: { snapshotAt: '2026-11-25T00:00:00Z' },
    })
    getDocumentsMock.mockResolvedValue({ documents: [], total: 0 })
    getLearningUnitsMock.mockResolvedValue({ documentId: 'doc-1', units: [], total: 0 })
    getLearningUnitReadingMock.mockResolvedValue({
      documentId: 'doc-1',
      documentTitle: '示例资料',
      learningUnitId: 'lu-1',
      unitTitle: '示例单元',
      contentRevisionId: 'rev-1',
      status: 'RESOLVED',
      limitations: [],
      blocks: [],
    })
    getExplanationMock.mockRejectedValue(new Error('not cached'))
    getReviewSessionMock.mockRejectedValue(new Error('no hints in this test'))
    getPracticePackMock.mockResolvedValue({
      threadId: 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3',
      unitId: null,
      status: 'missing',
      pack: null,
      reason: 'not_generated',
      submissions: {},
    })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('keeps source-free challenge controls and saved learning records available after reload', async () => {
    getBundleMock.mockReset()
    startThreadChallengeMock.mockReset()
    submitThreadChallengeMock.mockReset()
    const initial = fixtureBundle()
    const promptBody = '相关性在什么条件下不能推出因果性？'
    const challenge: StudyThreadChallenge = {
      id: 'challenge-1',
      threadId: initial.thread.id,
      reviewSessionId: 'review-session-challenge-1',
      promptId: 'prompt-1',
      promptBody,
      interaction: 'text',
      origin: 'user',
      mode: 'manual',
      state: 'active',
      targetSource: null,
      createdAt: '2026-11-18T04:00:00+00:00',
      updatedAt: '2026-11-18T04:00:00+00:00',
    }
    const answerText = '同时变化只能说明相关，还需要排除混杂因素。'
    const responseId = 'response-1'
    const checkpoint: StudyThreadCheckpoint = {
      id: 'checkpoint-challenge-1',
      threadId: initial.thread.id,
      sequence: 1,
      entryKind: 'challenge_result',
      learnerQuote: answerText,
      source: null,
      evidenceQuote: null,
      checkpointSummary: null,
      nextAction: null,
      noteId: initial.thread.noteId,
      noteRevision: 2,
      reviewSessionId: challenge.reviewSessionId,
      promptId: challenge.promptId,
      responseId,
      createdAt: '2026-11-18T04:05:00+00:00',
    }
    const submission = {
      threadId: initial.thread.id,
      reviewSessionId: challenge.reviewSessionId,
      promptId: challenge.promptId,
      response: {
        id: responseId,
        sessionId: challenge.reviewSessionId,
        promptId: challenge.promptId,
        body: answerText,
        selfAssessment: null,
        selfAssessmentSource: null,
        sourceType: 'user_report' as const,
        hintUsed: false,
        occurredAt: checkpoint.createdAt,
        observationId: null,
        createdAt: checkpoint.createdAt,
        feedbacks: [],
        verification: null,
        capabilityConclusion: null,
      },
      hintUsed: false,
      hints: [],
      formalJudgement: {
        result: 'unknown',
        source: 'not_judged',
        reason: 'no_frozen_rubric',
        capabilityStatus: 'unverified',
      },
    }
    const savedBundle: StudyThreadBundle = {
      ...initial,
      thread: { ...initial.thread, revision: 5 },
      checkpoints: [checkpoint],
      activeChallenge: { ...challenge, state: 'submitted' },
      latestSubmission: {
        ...submission,
        challengeId: challenge.id,
        promptBody: challenge.promptBody,
        interaction: challenge.interaction,
        challengeState: 'submitted',
        answerText,
        responseId,
        submittedAt: checkpoint.createdAt,
        feedbacks: [],
      },
    }
    getBundleMock
      .mockResolvedValueOnce(initial)
      .mockResolvedValueOnce({ ...initial, thread: { ...initial.thread, revision: 4 }, activeChallenge: challenge })
      .mockResolvedValueOnce(savedBundle)
    startThreadChallengeMock.mockResolvedValue({
      status: 'applied',
      challenge,
      thread: { ...initial.thread, revision: 4 },
    })
    submitThreadChallengeMock.mockResolvedValue({
      status: 'applied',
      submission,
      checkpoint,
      thread: savedBundle.thread,
    })

    localStorage.setItem(
      `zhifan.thread.open-panes:${initial.thread.id}`,
      JSON.stringify(['explain', 'note', 'practice']),
    )
    const first = renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    const practicePane = screen.getByRole('region', { name: '练习' })
    expect(within(practicePane).getByRole('button', { name: 'AI 出题检验' })).toBeEnabled()
    fireEvent.click(within(practicePane).getByRole('button', { name: '手动出题继续' }))
    fireEvent.change(within(practicePane).getByLabelText('手动题面（无模型时同样可保存演练记录）'), {
      target: { value: promptBody },
    })
    fireEvent.click(within(practicePane).getByRole('button', { name: '启动手动演练题' }))
    expect(await within(practicePane).findByLabelText('独立作答')).toBeInTheDocument()
    expect(within(practicePane).getByText(promptBody)).toBeInTheDocument()
    fireEvent.change(within(practicePane).getByLabelText('独立作答'), { target: { value: answerText } })
    fireEvent.click(within(practicePane).getByRole('button', { name: '保存本次作答' }))
    expect(await within(practicePane).findByText('作答已保存')).toBeInTheDocument()
    expect(within(practicePane).getByRole('heading', { name: '学习记录' })).toBeInTheDocument()
    expect(within(practicePane).getByRole('region', { name: '学习记录' })).toHaveTextContent(answerText)
    first.unmount()

    getBundleMock.mockResolvedValueOnce(savedBundle)
    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    const reloadedPane = screen.getByRole('region', { name: '练习' })
    expect(await within(reloadedPane).findByText('作答已保存')).toBeInTheDocument()
    expect(within(reloadedPane).getByRole('heading', { name: '学习记录' })).toBeInTheDocument()
    expect(within(reloadedPane).getByText('挑战结果')).toBeInTheDocument()
    expect(within(reloadedPane).getByRole('region', { name: '学习记录' })).toHaveTextContent(answerText)
  })

  it('restores bundle purely via GET without model calls and saves unified note edits', async () => {
    const bundle = fixtureBundle()
    getBundleMock.mockResolvedValue(bundle)
    updateNoteMock.mockResolvedValue({
      status: 'applied',
      resourceIds: [bundle.artifactNoteState.note!.id],
      revisions: { [bundle.artifactNoteState.note!.id]: 3 },
      note: {
        ...bundle.artifactNoteState.note!,
        bodyMarkdown: '已修正为证据边界版本。',
        revision: 3,
        updatedAt: '2026-11-18T03:40:00+00:00',
      },
    })

    renderThread()

    expect(await screen.findByRole('heading', { name: '周五实验报告汇报' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '讲解' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: '笔记' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: '练习' })).toHaveAttribute('aria-pressed', 'false')

    // Zero model calls on load
    expect(generateExplanationMock).not.toHaveBeenCalled()
    expect(generatePracticePackMock).not.toHaveBeenCalled()

    // No legacy checkpoints UI
    expect(screen.queryByText(/学习经过（已确认断点）/)).not.toBeInTheDocument()

    const draftBody = screen.getByLabelText('作品笔记正文') as HTMLTextAreaElement
    expect(draftBody.value).toBe('初稿：图 3 显示相关性。')

    fireEvent.change(draftBody, { target: { value: '已修正为证据边界版本。' } })
    fireEvent.click(screen.getByRole('button', { name: '立即保存' }))

    await waitFor(() => expect(updateNoteMock).toHaveBeenCalledTimes(1))
    expect(updateNoteMock).toHaveBeenCalledWith(
      'note-5c19747c0201496082482b17937b806a',
      expect.objectContaining({
        expectedRevision: 2,
        bodyMarkdown: '已修正为证据边界版本。',
      }),
    )
  })

  it('generates an explanation for a thread with no bound material (#172)', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    generateExplanationMock.mockResolvedValue({
      status: 'generated',
      complexity: 'static_card',
      provenance: 'model',
      materialScope: 'none',
      artifact: {
        artifactId: 'art-no-material',
        kind: 'interactive_html',
        title: '子网掩码在做什么',
        rendererKind: 'interactive_html',
        schemaVersion: 1,
        revision: 1,
        runId: null,
        // 无资料讲解没有 chunk/资料来源（后端只记 study_thread  provenance）。
        sources: [],
        raw: '',
        catalogVersion: 1,
        ephemeral: false,
        createdAt: '2026-11-19T00:00:00Z',
        updatedAt: '2026-11-19T00:00:00Z',
        document: {
          kind: 'interactive_html',
          complexity: 'static_card',
          materialScope: 'none',
          title: '子网掩码在做什么',
          summaryMarkdown: '这不是来自你的资料：掩码把 IP 分成网络号与主机号。',
          html: '',
          fallbackBlocks: [],
          provenance: 'model',
        },
      },
    })

    renderThread()

    // 无资料不再阻塞：讲解按钮可用，且仍是主操作。
    const generateBtn = await screen.findByRole('button', { name: '生成本节讲解' })
    expect(generateBtn).toBeEnabled()
    expect(generateBtn.className).toContain('bg-[var(--primary)]')
    expect(generateBtn).not.toHaveAttribute('title')

    // 「去绑定资料」降为次要按钮，不再是唯一出路。
    const bindBtn = screen.getByRole('button', { name: '去绑定资料' })
    expect(bindBtn.className).not.toContain('bg-[var(--primary)]')

    // 标题下说明「会用一般知识」。
    expect(screen.getByTestId('explainer-no-material')).toHaveTextContent('一般知识')
    // 缓存读取仍然走一次 GET（无缓存 → 404 → 空态），不再是「不请求」。
    expect(getExplanationMock).toHaveBeenCalledWith(
      { studyThreadId: 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3' },
      expect.anything(),
    )

    fireEvent.click(generateBtn)

    expect(await screen.findByText(/这不是来自你的资料/)).toBeInTheDocument()
    expect(screen.getByTestId('explainer-no-material')).toHaveTextContent(
      '不是来自你的资料',
    )
    expect(generateExplanationMock).toHaveBeenCalledWith({
      studyThreadId: 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3',
      forceInteractive: undefined,
      regenerate: undefined,
    })
  })

  it('renders interactive_html explainer in sandboxed iframe and appends to unified note', async () => {
    const boundBundle = fixtureBundle()
    boundBundle.sourceState = {
      status: 'ready',
      source: {
        documentId: 'doc-1',
        learningUnitId: 'lu-1',
        chunkId: null,
        contentRevisionId: 'rev-1',
      },
      detail: null,
    }
    getBundleMock.mockResolvedValue(boundBundle)
    getExplanationMock.mockResolvedValue({
      status: 'cached',
      complexity: 'interactive',
      provenance: 'model',
      artifact: {
        artifactId: 'art-1',
        kind: 'interactive_html',
        title: '二分查找边界演示',
        rendererKind: 'interactive_html',
        schemaVersion: 1,
        revision: 1,
        runId: null,
        sources: [],
        raw: '',
        catalogVersion: 1,
        ephemeral: false,
        createdAt: '2026-11-19T00:00:00Z',
        updatedAt: '2026-11-19T00:00:00Z',
        document: {
          kind: 'interactive_html',
          complexity: 'interactive',
          title: '二分查找边界演示',
          summaryMarkdown: '右边界收缩时需要注意开闭区间。',
          html: '<html><body><div id="demo">interactive</div></body></html>',
          fallbackBlocks: [{ kind: 'bullet', text: '区间为空时退出循环' }],
          provenance: 'model',
        },
      },
    })

    renderThread()

    const iframe = await screen.findByTitle('二分查找边界演示')
    expect(iframe).toHaveAttribute('sandbox', 'allow-scripts')

    fireEvent.click(screen.getByRole('button', { name: /演示状态记入笔记/ }))
    const draftBody = screen.getByLabelText('作品笔记正文') as HTMLTextAreaElement
    expect(draftBody.value).toContain('【演示要点 · 二分查找边界演示】')

    // In-place 看原文 toggle inside 讲解
    fireEvent.click(screen.getByRole('button', { name: '看原文' }))
    expect(screen.getByRole('button', { name: '返回讲解' })).toBeInTheDocument()

    // V4 U2: draggable separator between open panes supports keyboard stepping and Home reset
    const resizer = screen.getByTestId('thread-resizer-explain-note')
    expect(resizer).toHaveAttribute('role', 'separator')
    fireEvent.keyDown(resizer, { key: 'ArrowRight' })
    const stored = JSON.parse(localStorage.getItem('zhifan.thread.pane-weights:v1') ?? '{}')
    expect(stored.explain).toBeGreaterThan(1)
    fireEvent.keyDown(resizer, { key: 'Home' })
    const resetStored = JSON.parse(localStorage.getItem('zhifan.thread.pane-weights:v1') ?? '{}')
    expect(resetStored.explain).toBe(1)
  })


  it('opens the explainer as its own workspace tab (independent content, not the thread pane)', async () => {
    const boundBundle = fixtureBundle()
    boundBundle.sourceState = {
      status: 'ready',
      source: {
        documentId: 'doc-1',
        learningUnitId: 'lu-1',
        chunkId: null,
        contentRevisionId: 'rev-1',
      },
      detail: null,
    }
    getBundleMock.mockResolvedValue(boundBundle)
    getExplanationMock.mockResolvedValue({
      status: 'cached',
      complexity: 'interactive',
      provenance: 'model',
      artifact: {
        artifactId: 'art-workspace-1',
        kind: 'interactive_html',
        title: '二分查找边界演示',
        rendererKind: 'interactive_html',
        schemaVersion: 1,
        revision: 4,
        runId: null,
        sources: [],
        raw: '',
        catalogVersion: 1,
        ephemeral: false,
        createdAt: '2026-11-19T00:00:00Z',
        updatedAt: '2026-11-19T00:00:00Z',
        document: {
          kind: 'interactive_html',
          complexity: 'interactive',
          title: '二分查找边界演示',
          summaryMarkdown: '右边界收缩时需要注意开闭区间。',
          html: '<html><body><div id="demo">interactive</div></body></html>',
          fallbackBlocks: [],
          provenance: 'model',
        },
      },
    })

    render(
      <MemoryRouter initialEntries={[`/threads/thread-dc690bdda0044b4ab4e0c9cb0ada34e3`]}>
        <Routes>
          <Route path="/threads/:threadId" element={<StudyThreadPage />} />
          <Route path="/learning" element={<p>中央工作区</p>} />
        </Routes>
      </MemoryRouter>,
    )

    await screen.findByTitle('二分查找边界演示')
    fireEvent.click(screen.getByTestId('explainer-open-in-workspace'))

    // 打开的是 explainer 引用（带版本），不是匿名标签；切换是独立内容。
    expect(
      findOpenContentTab({ kind: 'explainer', id: 'art-workspace-1', revision: 4 }, workspaceStore),
    ).not.toBeNull()
    // 切到中央工作区（工作区标签在那边可见）。
    expect(await screen.findByText('中央工作区')).toBeInTheDocument()
    workspaceStore.reset()
  })

  it('submits structured practice pack item and appends takeaway to unified note', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    const pack = {
      packId: 'pack-1',
      hint: '注意因果方向',
      items: [
        {
          itemId: 'item-1',
          questionId: 'q-1',
          kind: 'true_false' as const,
          prompt: '相关性可以直接推导因果性。',
          options: [
            { key: 'true', label: '正确' },
            { key: 'false', label: '错误' },
          ],
          noteTakeaway: '相关性不等于因果性。',
        },
      ],
    }
    const result: SubmitPracticePackItemResult = {
      status: 'applied',
      itemId: 'item-1',
      questionId: 'q-1',
      unitId: 'unit-1',
      cardId: 'card-1',
      result: 'correct',
      selectedKey: 'false',
      selectedLabel: '错误',
      correctKey: 'false',
      correctLabel: '错误',
      correctExplanation: '观察相关性无法直接推出因果关系。',
      hintUsed: false,
      noteTakeaway: '相关性不等于因果性。',
      wrongOrHint: false,
    }
    getPracticePackMock.mockResolvedValue({
      threadId: 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3',
      unitId: 'unit-1',
      status: 'ready',
      pack,
      submissions: {},
    })
    submitPracticePackItemMock.mockResolvedValue(result)

    const first = renderThread()

    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    fireEvent.click(screen.getByRole('button', { name: '练习' }))

    const practicePane = screen.getByRole('region', { name: '练习' })
    expect(await within(practicePane).findByText(/相关性可以直接推导因果性/)).toBeInTheDocument()

    fireEvent.click(within(practicePane).getByRole('button', { name: '错误' }))
    await within(practicePane).findByText('回答正确')

    fireEvent.click(within(practicePane).getByRole('button', { name: '记入笔记' }))
    const draftBody = screen.getByLabelText('作品笔记正文') as HTMLTextAreaElement
    expect(draftBody.value).toContain('相关性不等于因果性。')
    first.unmount()

    const reloadedResponse = {
      threadId: 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3',
      unitId: 'unit-1',
      status: 'ready',
      pack,
      submissions: { 'item-1': result },
    }
    getPracticePackMock.mockResolvedValue(reloadedResponse)
    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    const reloadedPane = screen.getByRole('region', { name: '练习' })
    expect(await within(reloadedPane).findByText('回答正确')).toBeInTheDocument()
    expect(within(reloadedPane).getByRole('button', { name: '正确' })).toBeDisabled()
    expect(within(reloadedPane).getByRole('button', { name: '错误' })).toBeDisabled()

    generatePracticePackMock.mockResolvedValue({
      threadId: fixtureBundle().thread.id,
      unitId: 'unit-1',
      status: 'ready',
      pack,
    })
    fireEvent.click(within(reloadedPane).getByRole('button', { name: '换一组练习' }))
    await waitFor(() => expect(generatePracticePackMock).toHaveBeenCalled())
    expect(await within(reloadedPane).findByText('回答正确')).toBeInTheDocument()
    expect(within(reloadedPane).getByRole('button', { name: '正确' })).toBeDisabled()
  })

  it('degrades honestly when bound artifact note is deleted or thread returns 404', async () => {
    const deleted = fixtureBundle()
    deleted.artifactNoteState = {
      status: 'deleted',
      note: { ...fixtureBundle().artifactNoteState.note!, deletedAt: '2026-11-19T00:00:00Z' },
    }
    getBundleMock.mockResolvedValueOnce(deleted)

    const { unmount } = renderThread()
    expect(await screen.findByText(/绑定的作品笔记已被删除/)).toBeInTheDocument()
    unmount()

    getBundleMock.mockRejectedValueOnce(new StudyThreadApiError('STUDY_THREAD_NOT_FOUND', '没有找到', 404))
    renderThread('missing-thread')
    expect(await screen.findByText(/读取学习线程失败/)).toBeInTheDocument()
  })

  it('keeps 生成本节讲解 primary and demotes 去绑定资料 to secondary when unbound (#172)', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    getDocumentsMock.mockResolvedValue({
      documents: [
        {
          id: 'doc-1',
          title: '实验报告材料',
          fileName: 'lab.pdf',
          pageCount: 3,
          chunkCount: 6,
          status: 'ready',
          createdAt: '2026-11-20T00:00:00Z',
        },
      ],
      total: 1,
    })

    renderThread()

    const generateBtn = await screen.findByRole('button', { name: '生成本节讲解' })
    expect(generateBtn).toBeEnabled()
    expect(generateBtn.className).toContain('bg-[var(--primary)]')

    const bindBtn = screen.getByRole('button', { name: '去绑定资料' })
    expect(bindBtn.className).not.toContain('bg-[var(--primary)]')

    // 无资料时「看原文」仍可用：它现在是绑定资料的次要入口，而不是被隐藏。
    expect(screen.getByRole('button', { name: '看原文' })).toBeInTheDocument()
    expect(screen.getByTestId('explainer-no-material')).toHaveTextContent('一般知识')

    fireEvent.click(bindBtn)
    expect(await screen.findByLabelText('资料文档')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '确认绑定资料' }).className).toContain(
      'bg-[var(--primary)]',
    )
  })

  it('shows 前往资料库上传资料 as sole primary without disabled 确认绑定资料 when no documents exist (#157)', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    getDocumentsMock.mockResolvedValue({ documents: [], total: 0 })

    renderThread()

    fireEvent.click(await screen.findByRole('button', { name: '去绑定资料' }))
    const uploadLink = await screen.findByRole('link', { name: '前往资料库上传资料' })
    expect(uploadLink.className).toContain('bg-[var(--primary)]')
    expect(screen.queryByRole('button', { name: '确认绑定资料' })).not.toBeInTheDocument()
  })

  it('guides empty draft before asking coach without opening AgentDock (#157)', async () => {
    const emptyDraftBundle = fixtureBundle()
    emptyDraftBundle.artifactNoteState.note!.bodyMarkdown = ''
    getBundleMock.mockResolvedValue(emptyDraftBundle)

    render(
      <MemoryRouter initialEntries={['/threads/thread-dc690bdda0044b4ab4e0c9cb0ada34e3']}>
        <TopNav actions={<AgentToggle />} />
        <Routes>
          <Route path="/threads/:threadId" element={<StudyThreadPage />} />
        </Routes>
        <AgentDock />
      </MemoryRouter>,
    )

    const askBtn = await screen.findByRole('button', { name: '请教练检查这稿' })
    fireEvent.click(askBtn)

    expect(await screen.findByTestId('draft-coach-empty-hint')).toHaveTextContent('草稿正文还是空的')
    expect(document.activeElement).toBe(screen.getByLabelText('作品笔记正文'))
    expect(screen.queryByTestId('agent-panel-header')).not.toBeInTheDocument()
    expect(createRunMock).not.toHaveBeenCalled()
  })

  it('auto-expands and focuses AgentDock on 请教练检查这稿 and supports one-click 追加到草稿 (#141)', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: null,
      selectionReady: true,
    })
    getConfigStatusMock.mockResolvedValue({
      configured: true,
      provider: 'deepseek',
      has_api_key: true,
      base_url: 'https://api.deepseek.com',
      model: 'deepseek-chat',
      llm_enabled: true,
      state: 'configured',
      last_test_message: null,
    })
    createRunMock.mockResolvedValue({
      runId: 'run-coach-1',
      conversationId: 'conversation-9b445780b0374f639c082018923a681f',
      state: 'completed',
      runtimeKind: 'dsh',
      finishReason: 'completed',
      errorCode: null,
      errorMessage: null,
      httpStatus: null,
      providerCode: null,
      lastSeq: 1,
      createdAt: '2026-11-25T00:00:00Z',
      updatedAt: '2026-11-25T00:00:01Z',
    })
    getRunMock.mockResolvedValue({
      runId: 'run-coach-1',
      conversationId: 'conversation-9b445780b0374f639c082018923a681f',
      state: 'completed',
      runtimeKind: 'dsh',
      finishReason: 'completed',
      errorCode: null,
      errorMessage: null,
      httpStatus: null,
      providerCode: null,
      lastSeq: 1,
      createdAt: '2026-11-25T00:00:00Z',
      updatedAt: '2026-11-25T00:00:01Z',
    })
    getRunEventsMock.mockResolvedValue({
      runId: 'run-coach-1',
      events: [],
      nextCursor: 1,
      hasMore: false,
    })
    listMessagesMock
      .mockResolvedValueOnce({
        conversationId: 'conversation-9b445780b0374f639c082018923a681f',
        messages: [],
        nextCursor: 0,
        hasMore: false,
      })
      .mockResolvedValue({
        conversationId: 'conversation-9b445780b0374f639c082018923a681f',
        messages: [
          {
            id: 'msg-coach-1',
            conversationId: 'conversation-9b445780b0374f639c082018923a681f',
            seq: 1,
            role: 'assistant',
            content: '建议先写明样本量与对照条件。',
            refs: [{ kind: 'agent_run', runId: 'run-coach-1', state: 'completed' }],
            createdAt: '2026-11-25T00:00:01Z',
          },
        ],
        nextCursor: 1,
        hasMore: false,
      })

    render(
      <MemoryRouter initialEntries={['/threads/thread-dc690bdda0044b4ab4e0c9cb0ada34e3']}>
        <TopNav actions={<AgentToggle />} />
        <Routes>
          <Route path="/threads/:threadId" element={<StudyThreadPage />} />
        </Routes>
        <AgentDock />
      </MemoryRouter>,
    )

    const askBtn = await screen.findByRole('button', { name: '请教练检查这稿' })
    fireEvent.click(askBtn)

    const agentInput = await screen.findByLabelText('给教练的消息')
    await waitFor(() => expect(document.activeElement).toBe(agentInput))
    await waitFor(() => expect(createRunMock).toHaveBeenCalledTimes(1))

    const appendBtn = await screen.findByTestId('agent-append-to-draft')
    fireEvent.click(appendBtn)
    expect((screen.getByLabelText('作品笔记正文') as HTMLTextAreaElement).value).toContain(
      '建议先写明样本量与对照条件。',
    )
  })

  it('auto-expands and focuses AgentDock when clicking 解释第 1 段 (#141)', async () => {
    const boundBundle = fixtureBundle()
    boundBundle.sourceState = {
      status: 'ready',
      source: {
        documentId: 'doc-1',
        learningUnitId: 'lu-1',
        chunkId: null,
        contentRevisionId: 'rev-1',
      },
      detail: null,
    }
    getBundleMock.mockResolvedValue(boundBundle)
    getLearningUnitReadingMock.mockResolvedValue({
      documentId: 'doc-1',
      documentTitle: '实验报告材料',
      learningUnitId: 'lu-1',
      unitTitle: '相关性与因果边界',
      contentRevisionId: 'rev-1',
      status: 'RESOLVED',
      limitations: [],
      blocks: [
        {
          id: 'blk-1',
          text: '相关性只衡量变量协同变化，不能直接证明因果关系。',
          section: null,
          chunkIds: ['chunk-1'],
          locationType: 'page',
          number: 1,
          sources: [],
        },
      ],
    })
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: null,
      selectionReady: true,
    })
    getConfigStatusMock.mockResolvedValue({
      configured: true,
      provider: 'deepseek',
      has_api_key: true,
      base_url: 'https://api.deepseek.com',
      model: 'deepseek-chat',
      llm_enabled: true,
      state: 'configured',
      last_test_message: null,
    })

    render(
      <MemoryRouter initialEntries={['/threads/thread-dc690bdda0044b4ab4e0c9cb0ada34e3']}>
        <TopNav actions={<AgentToggle />} />
        <Routes>
          <Route path="/threads/:threadId" element={<StudyThreadPage />} />
        </Routes>
        <AgentDock />
      </MemoryRouter>,
    )

    fireEvent.click(await screen.findByRole('button', { name: '看原文' }))
    const explainExcerptBtn = await screen.findByRole('button', { name: '解释第 1 段' })
    fireEvent.click(explainExcerptBtn)

    const agentInput = await screen.findByLabelText('给教练的消息')
    await waitFor(() => expect(document.activeElement).toBe(agentInput))
  })

  it('uses compact topbar and single-pane tablist below lg while preserving draft across tab switches (#154)', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === '(max-width: 1023px)',
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }))
    getBundleMock.mockResolvedValue(fixtureBundle())

    renderThread()

    const compactTopbar = await screen.findByTestId('thread-topbar-compact')
    expect(compactTopbar).toHaveAttribute('data-thread-revision', '3')
    expect(within(compactTopbar).getByRole('heading', { name: '周五实验报告汇报' })).toHaveAttribute(
      'title',
      '周五实验报告汇报 · rev.3',
    )
    expect(within(compactTopbar).queryByText('rev.3')).not.toBeInTheDocument()
    expect(screen.queryByRole('group', { name: '学习视图分栏切换' })).not.toBeInTheDocument()

    const tablist = screen.getByRole('tablist', { name: '学习视图切换' })
    const explainTab = within(tablist).getByRole('tab', { name: '讲解' })
    const noteTab = within(tablist).getByRole('tab', { name: '笔记' })
    const practiceTab = within(tablist).getByRole('tab', { name: '练习' })

    expect(explainTab).toHaveAttribute('aria-selected', 'true')
    expect(noteTab).toHaveAttribute('aria-selected', 'false')

    const explainPane = document.querySelector('section[aria-label="讲解"]') as HTMLElement
    // 笔记 pane 是 div；标签按钮也有同名 aria-label，所以按元素类型取窗格。
    const notePane = document.querySelector('div[aria-label="笔记"]') as HTMLElement
    const practicePane = document.querySelector('section[aria-label="练习"]') as HTMLElement
    expect(explainPane.hidden).toBe(false)
    expect(notePane.hidden).toBe(true)
    expect(practicePane.hidden).toBe(true)

    fireEvent.click(noteTab)
    expect(noteTab).toHaveAttribute('aria-selected', 'true')
    expect(explainPane.hidden).toBe(true)
    expect(notePane.hidden).toBe(false)

    const draftBody = screen.getByLabelText('作品笔记正文') as HTMLTextAreaElement
    fireEvent.change(draftBody, { target: { value: '窄屏切换前写下的未保存草稿' } })

    fireEvent.click(practiceTab)
    expect(practiceTab).toHaveAttribute('aria-selected', 'true')
    expect(notePane.hidden).toBe(true)
    expect(practicePane.hidden).toBe(false)

    fireEvent.click(noteTab)
    expect(notePane.hidden).toBe(false)
    expect((screen.getByLabelText('作品笔记正文') as HTMLTextAreaElement).value).toBe(
      '窄屏切换前写下的未保存草稿',
    )
  })

  it('enforces heading hierarchy, touch visibility, aria-live save status, and title focus ring (#162)', async () => {
    const boundBundle = fixtureBundle()
    boundBundle.sourceState = {
      status: 'ready',
      source: {
        documentId: 'doc-1',
        learningUnitId: 'lu-1',
        chunkId: null,
        contentRevisionId: 'rev-1',
      },
      detail: null,
    }
    getBundleMock.mockResolvedValue(boundBundle)
    getExplanationMock.mockResolvedValue({
      status: 'cached',
      complexity: 'static_card',
      provenance: 'model',
      artifact: {
        artifactId: 'art-simple-1',
        kind: 'interactive_html',
        title: '核心边界精讲',
        rendererKind: 'interactive_html',
        schemaVersion: 1,
        revision: 1,
        runId: null,
        sources: [],
        raw: '',
        catalogVersion: 1,
        ephemeral: false,
        createdAt: '2026-11-19T00:00:00Z',
        updatedAt: '2026-11-19T00:00:00Z',
        document: {
          kind: 'interactive_html',
          complexity: 'static_card',
          title: '核心边界精讲',
          summaryMarkdown: '总结内容',
          html: '',
          fallbackBlocks: [{ kind: 'bullet', text: '要点一' }],
          provenance: 'model',
        },
      },
    })

    renderThread()

    const heading = await screen.findByRole('heading', { name: '周五实验报告汇报' })
    expect(heading.className).toContain('text-lg')

    const explainBtn = screen.getByRole('button', { name: '讲解' })
    expect(explainBtn.className).toContain('h-8')

    const saveStatus = screen.getByTestId('draft-save-status')
    expect(saveStatus).toHaveAttribute('role', 'status')
    expect(saveStatus).toHaveAttribute('aria-live', 'polite')

    const titleInput = screen.getByLabelText('作品笔记标题')
    expect(titleInput.className).toContain('focus-visible:outline-2')
    expect(titleInput.className).toContain('placeholder:text-[var(--muted)]')

    const appendButtons = await screen.findAllByRole('button', { name: '记入笔记' })
    expect(appendButtons).toHaveLength(2)
    for (const btn of appendButtons) {
      expect(btn.className).not.toContain('opacity-0')
      expect(btn.className).toContain('min-h-11')
    }
  })

  it('uses text-base h1 and 44px compact tab touch targets below lg (#162)', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === '(max-width: 1023px)',
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }))
    getBundleMock.mockResolvedValue(fixtureBundle())

    renderThread()

    const compactTopbar = await screen.findByTestId('thread-topbar-compact')
    const heading = within(compactTopbar).getByRole('heading', { name: '周五实验报告汇报' })
    expect(heading.className).toContain('text-base')

    const tablist = screen.getByRole('tablist', { name: '学习视图切换' })
    for (const tab of within(tablist).getAllByRole('tab')) {
      expect(tab.className).toContain('min-h-11')
    }
  })

  it('uses compact auto-sizing draft textarea instead of oversized fixed rows (#160)', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    renderThread()

    const draftBody = (await screen.findByLabelText('作品笔记正文')) as HTMLTextAreaElement
    expect(draftBody).toHaveAttribute('rows', '3')
    expect(draftBody.className).toContain('min-h-[88px]')
    expect(draftBody.className).toContain('max-h-[480px]')
    expect(draftBody.className).toContain('resize-y')
    expect(draftBody.className).toContain('focus-visible:outline-2')
    expect(draftBody.className).toContain('placeholder:text-[var(--muted)]')
  })

  it('does not render a redundant coach-entry-hint banner and toggles panes with ⌘1/2/3 or Ctrl+1/2/3', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    renderThread()

    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    expect(screen.queryByTestId('coach-entry-hint')).not.toBeInTheDocument()

    const explainBtn = screen.getByRole('button', { name: '讲解' })
    const notesBtn = screen.getByRole('button', { name: '笔记' })
    const practiceBtn = screen.getByRole('button', { name: '练习' })

    expect(explainBtn).toHaveAttribute('aria-pressed', 'true')
    expect(notesBtn).toHaveAttribute('aria-pressed', 'true')
    expect(practiceBtn).toHaveAttribute('aria-pressed', 'false')

    // ⌘3 / Ctrl+3 toggles 练习 pane on desktop
    fireEvent.keyDown(window, { key: '3', ctrlKey: true })
    expect(practiceBtn).toHaveAttribute('aria-pressed', 'true')

    // ⌘1 toggles 讲解 pane off when 笔记/练习 remain open
    fireEvent.keyDown(window, { key: '1', metaKey: true })
    expect(explainBtn).toHaveAttribute('aria-pressed', 'false')

    // Ignore IME composition
    fireEvent.keyDown(window, { key: '1', ctrlKey: true, isComposing: true })
    expect(explainBtn).toHaveAttribute('aria-pressed', 'false')

    // Restore 讲解 with Ctrl+1
    fireEvent.keyDown(window, { key: '1', ctrlKey: true })
    expect(explainBtn).toHaveAttribute('aria-pressed', 'true')

    // Ignore when an open modal dialog is present
    const dialog = document.createElement('dialog')
    dialog.setAttribute('open', '')
    document.body.appendChild(dialog)
    try {
      fireEvent.keyDown(window, { key: '2', ctrlKey: true })
      expect(notesBtn).toHaveAttribute('aria-pressed', 'true')
    } finally {
      dialog.remove()
    }
  })

  it('switches compact pane tabs with ⌘1/2/3 or Ctrl+1/2/3 below lg', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === '(max-width: 1023px)',
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }))
    getBundleMock.mockResolvedValue(fixtureBundle())
    renderThread()

    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    const tablist = screen.getByRole('tablist', { name: '学习视图切换' })
    const explainTab = within(tablist).getByRole('tab', { name: '讲解' })
    const practiceTab = within(tablist).getByRole('tab', { name: '练习' })

    expect(explainTab).toHaveAttribute('aria-selected', 'true')
    fireEvent.keyDown(window, { key: '3', metaKey: true })
    expect(practiceTab).toHaveAttribute('aria-selected', 'true')
    fireEvent.keyDown(window, { key: '1', ctrlKey: true })
    expect(explainTab).toHaveAttribute('aria-selected', 'true')
  })

  it('gives 调整任务/下一步 a bordered secondary control, fills vertical space, and shows task overview when unbound', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    renderThread()

    const editBtn = await screen.findByRole('button', { name: '调整任务/下一步' })
    expect(editBtn.className).toContain('border-[var(--border)]')
    expect(editBtn).toHaveAttribute('aria-expanded', 'false')

    const overview = screen.getByTestId('thread-task-overview')
    expect(overview).toHaveTextContent('向同事说明图表结果及其证据边界')

    const expandPractice = within(overview).getByRole('button', { name: '展开练习分栏' })
    fireEvent.click(expandPractice)
    expect(screen.getByRole('button', { name: '练习' })).toHaveAttribute('aria-pressed', 'true')

    const draftBody = screen.getByLabelText('作品笔记正文')
    expect(draftBody.className).toContain('lg:flex-1')
    expect(draftBody.className).toContain('lg:min-h-[340px]')
  })

  it('uses bordered secondary control for compact 调整任务 below lg', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === '(max-width: 1023px)',
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }))
    getBundleMock.mockResolvedValue(fixtureBundle())
    renderThread()

    const compactControls = await screen.findByTestId('thread-compact-controls')
    const editBtn = within(compactControls).getByRole('button', { name: '调整任务' })
    expect(editBtn.className).toContain('border-[var(--border)]')
    expect(editBtn.className).toContain('min-h-11')
    expect(editBtn).toHaveAttribute('aria-expanded', 'false')
  })

  // #189：三个 pane 的标签必须反映内容状态，而不只是展开状态。
  describe('pane 内容状态', () => {
    function cachedExplanation(summary = '缓存讲解') {
      return {
        status: 'cached',
        complexity: 'static_card' as const,
        provenance: 'model',
        artifact: {
          artifactId: 'art-status-1',
          kind: 'interactive_html' as const,
          title: '本节精讲',
          rendererKind: 'interactive_html',
          schemaVersion: 1,
          revision: 1,
          runId: null,
          sources: [],
          raw: '',
          catalogVersion: 1,
          ephemeral: false,
          createdAt: '2026-11-19T00:00:00Z',
          updatedAt: '2026-11-19T00:00:00Z',
          document: {
            kind: 'interactive_html' as const,
            complexity: 'static_card' as const,
            title: '本节精讲',
            summaryMarkdown: summary,
            html: '',
            fallbackBlocks: [],
            provenance: 'model',
          },
        },
      }
    }

    it('桌面标签显示内容状态词，展开状态仍由 aria-pressed 表达', async () => {
      getBundleMock.mockResolvedValue(fixtureBundle())
      getExplanationMock.mockResolvedValue(cachedExplanation())

      renderThread()

      const explainBtn = await screen.findByRole('button', { name: '讲解' })
      const explainStatus = await screen.findByTestId('thread-pane-status-toolbar-explain')
      await waitFor(() => expect(explainStatus).toHaveTextContent('已就绪'))
      expect(explainStatus).toHaveAttribute('data-state', 'ready')
      expect(explainBtn).toHaveAttribute('aria-describedby', explainStatus.id)

      // 笔记正文非空且已保存
      expect(screen.getByTestId('thread-pane-status-toolbar-note')).toHaveTextContent('已保存')
      // 练习还没有题包
      expect(screen.getByTestId('thread-pane-status-toolbar-practice')).toHaveTextContent('未生成')

      expect(explainBtn).toHaveAttribute('aria-pressed', 'true')
      expect(screen.getByRole('button', { name: '练习' })).toHaveAttribute('aria-pressed', 'false')
    })

    it('生成失败后标签变失败，收起再展开不丢内容、也不重复请求', async () => {
      getBundleMock.mockResolvedValue(fixtureBundle())
      getExplanationMock.mockResolvedValue(cachedExplanation('已有讲解'))
      generateExplanationMock.mockRejectedValueOnce(new Error('请求超时 (15000ms)'))

      renderThread()

      expect(await screen.findByText('已有讲解')).toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: '重新生成' }))

      const failure = await screen.findByTestId('explainer-failure')
      expect(failure).not.toHaveTextContent('15000')
      await waitFor(() => {
        expect(screen.getByTestId('thread-pane-status-toolbar-explain')).toHaveTextContent('失败')
      })

      // 收起讲解（笔记仍打开），再展开
      fireEvent.click(screen.getByRole('button', { name: '讲解' }))
      expect(screen.getByRole('button', { name: '讲解' })).toHaveAttribute('aria-pressed', 'false')
      fireEvent.click(screen.getByRole('button', { name: '讲解' }))

      expect(await screen.findByText('已有讲解')).toBeInTheDocument()
      expect(screen.getByTestId('explainer-failure')).toBeInTheDocument()
      expect(generateExplanationMock).toHaveBeenCalledTimes(1)
      expect(getExplanationMock).toHaveBeenCalledTimes(1)
    })

    it('窄屏 tab 也显示内容状态词，切 tab 不丢已生成内容', async () => {
      vi.stubGlobal('matchMedia', (query: string) => ({
        matches: query === '(max-width: 1023px)',
        media: query,
        onchange: null,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        addListener: vi.fn(),
        removeListener: vi.fn(),
        dispatchEvent: vi.fn(),
      }))
      getBundleMock.mockResolvedValue(fixtureBundle())
      getExplanationMock.mockResolvedValue(cachedExplanation('窄屏讲解'))
      getPracticePackMock.mockResolvedValue({
        threadId: 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3',
        unitId: null,
        status: 'ready',
        pack: {
          packId: 'pack-status-1',
          hint: null,
          items: [
            {
              itemId: 'item-1',
              questionId: 'q-1',
              kind: 'true_false',
              prompt: '相关性能否推出因果？',
              options: [
                { key: 'A', label: '能' },
                { key: 'B', label: '不能' },
              ],
            },
          ],
        },
        submissions: {},
      })

      renderThread()

      const tablist = await screen.findByRole('tablist', { name: '学习视图切换' })
      const explainTab = within(tablist).getByRole('tab', { name: '讲解' })
      const practiceTab = within(tablist).getByRole('tab', { name: '练习' })

      await waitFor(() => {
        expect(screen.getByTestId('thread-pane-status-tabs-explain')).toHaveTextContent('已就绪')
      })
      await waitFor(() => {
        expect(screen.getByTestId('thread-pane-status-tabs-practice')).toHaveTextContent('已就绪')
      })
      expect(screen.getByTestId('thread-pane-status-tabs-note')).toHaveTextContent('已保存')
      expect(explainTab).toHaveAttribute('aria-describedby', 'thread-pane-status-tabs-explain')

      expect(await screen.findByText('窄屏讲解')).toBeInTheDocument()
      fireEvent.click(practiceTab)
      expect(await screen.findByText('相关性能否推出因果？')).toBeInTheDocument()
      fireEvent.click(explainTab)
      expect(screen.getByText('窄屏讲解')).toBeInTheDocument()
    })

    it('笔记相位从既有 owner 派生：空草稿是未写，笔记缺失是失败', async () => {
      const threadId = 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3'
      const emptyDraft = fixtureBundle()
      emptyDraft.artifactNoteState.note!.bodyMarkdown = ''
      getBundleMock.mockResolvedValue(emptyDraft)

      const view = renderThread()
      await waitFor(() => {
        expect(screen.getByTestId('thread-pane-status-toolbar-note')).toHaveTextContent('未写')
      })
      // 让两个 pane 的缓存读落地，避免卸载后还留着待触发的读取。
      await screen.findByRole('button', { name: '生成本节讲解' })
      await waitFor(() => {
        expect(paneContentStore.read(threadId).practice.phase).not.toBe('loading')
      })

      view.unmount()
      studyThreadDraftStore.resetForTests()
      paneContentStore.resetForTests()

      const missingNote = fixtureBundle()
      missingNote.artifactNoteState = { status: 'missing', note: null }
      getBundleMock.mockResolvedValue(missingNote)

      renderThread()
      await waitFor(() => {
        expect(screen.getByTestId('thread-pane-status-toolbar-note')).toHaveTextContent('失败')
      })
      expect(screen.getByRole('button', { name: '新建并绑定作品笔记' })).toBeInTheDocument()
      await screen.findByRole('button', { name: '生成本节讲解' })
    })
  })
  })
