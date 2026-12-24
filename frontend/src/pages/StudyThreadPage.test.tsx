import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AgentDock } from '@/components/layout/AgentDock'
import { AgentToggle } from '@/components/layout/AgentToggle'
import { TopNav } from '@/components/layout/TopNav'
import { getDocuments, getLearningUnitReading, getLearningUnits } from '@/lib/api'
import { agentSession } from '@/lib/agent/session-store'
import { ModelNotConfiguredError } from '@/lib/api-errors'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'
import {
  createRun,
  getAgentCapability,
  getLearningContext,
  getRun,
  getRunEvents,
  listMessages,
} from '@/lib/clients/agent'
import { ArtifactApiError, getUnitExplanation } from '@/lib/clients/artifacts'
import { runExplainerGeneration } from '@/lib/study-thread/explainer-generation'
import { updateNote } from '@/lib/clients/notes'
import {
  getObjectiveClaimProfile,
  getObjectiveEvidence,
  getObjectiveVersion,
  sealThreadObjective,
  type ObjectiveClaimProfile,
  type ObjectiveEvidenceLedger,
  type ObjectiveVersion,
} from '@/lib/clients/objectives'
import { getReviewSession, recordReviewPrompt } from '@/lib/clients/review'
import { pitfallReviewDedupeKey } from '@/lib/review/review-facts'
import { getConfigStatus } from '@/lib/desktop-config-api'


// #1229：出题走会话链（发起 → 轮询 → 读题包）。这些用例断言的是面板行为，所以
// 把编排层接到同一个 `generatePracticePack` mock 上：一次返回即一次已完成的会话。
// 会话语义本身在 `lib/study-thread/practice-pack-generation.test.ts` 里断言。
vi.mock('@/lib/study-thread/practice-pack-generation', async (importOriginal) => {
  const actual =
    await importOriginal<typeof import('@/lib/study-thread/practice-pack-generation')>()
  const { practicePackGenerationShim } = await import('@/test/practice-pack-session-shim')
  return { ...actual, ...practicePackGenerationShim }
})

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))
import {
  generatePracticePack,
  getPracticePack,
  getStudyThreadBundle,
  listThreadPracticeQuestions,
  returnThreadToMainline,
  shelveThreadQuestion,
  startThreadChallenge,
  StudyThreadApiError,
  submitPracticePackItem,
  submitThreadChallenge,
  wrapUpThread,
  type StudyThreadBundle,
  type StudyThreadChallenge,
  type StudyThreadCheckpoint,
  type SubmitPracticePackItemResult,
} from '@/lib/clients/study-threads'
import { studyThreadDraftStore } from '@/lib/study-thread/draft-persistence'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'
import { pitfallCandidateStore } from '@/lib/study-thread/pitfall-candidates'
import { workbenchViewStore } from '@/lib/study-thread/workbench-view'
import { findOpenContentTab } from '@/lib/workspace/open-content'
import { workspaceStore } from '@/lib/workspace/workspace-store'
import { StudyThreadPage } from './StudyThreadPage'

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    getStudyThreadBundle: vi.fn(),
    listThreadPracticeQuestions: vi.fn(),
    updateStudyThread: vi.fn(),
    shelveThreadQuestion: vi.fn(),
    returnThreadToMainline: vi.fn(),
    wrapUpThread: vi.fn(),
    getPracticePack: vi.fn(),
    generatePracticePack: vi.fn(),
    submitPracticePackItem: vi.fn(),
    startThreadChallenge: vi.fn(),
    submitThreadChallenge: vi.fn(),
  }
})

vi.mock('@/lib/clients/objectives', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/objectives')>()
  return {
    ...actual,
    getObjectiveVersion: vi.fn(),
    createObjectiveInstrument: vi.fn(),
    getObjectiveEvidence: vi.fn(),
    getObjectiveClaimProfile: vi.fn(),
    sealThreadObjective: vi.fn(),
  }
})

vi.mock('@/lib/clients/review', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/review')>()
  return {
    ...actual,
    getReviewSession: vi.fn(),
    recordReviewPrompt: vi.fn(),
  }
})

vi.mock('@/lib/clients/artifacts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/artifacts')>()
  return {
    ...actual,
    getUnitExplanation: vi.fn(),
  }
})

// 生成经会话编排（#1228）发起，面板不再直接调 `generateUnitExplanation`。
vi.mock('@/lib/study-thread/explainer-generation', async (importOriginal) => {
  const actual =
    await importOriginal<typeof import('@/lib/study-thread/explainer-generation')>()
  return {
    ...actual,
    runExplainerGeneration: vi.fn(),
    cancelExplainerGeneration: vi.fn(),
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
const listPracticeQuestionsMock = vi.mocked(listThreadPracticeQuestions)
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
const generateExplanationMock = vi.mocked(runExplainerGeneration)
const getPracticePackMock = vi.mocked(getPracticePack)
const generatePracticePackMock = vi.mocked(generatePracticePack)
const submitPracticePackItemMock = vi.mocked(submitPracticePackItem)
const startThreadChallengeMock = vi.mocked(startThreadChallenge)
const submitThreadChallengeMock = vi.mocked(submitThreadChallenge)
const shelveQuestionMock = vi.mocked(shelveThreadQuestion)
const returnToMainlineMock = vi.mocked(returnThreadToMainline)
const wrapUpThreadMock = vi.mocked(wrapUpThread)
const getObjectiveVersionMock = vi.mocked(getObjectiveVersion)
const getObjectiveEvidenceMock = vi.mocked(getObjectiveEvidence)
const getObjectiveClaimProfileMock = vi.mocked(getObjectiveClaimProfile)
const sealObjectiveMock = vi.mocked(sealThreadObjective)
const getReviewSessionMock = vi.mocked(getReviewSession)
const recordReviewPromptMock = vi.mocked(recordReviewPrompt)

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
      objectiveVersionId: null,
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

function objectiveVersionFixture(id = 'ov-saved'): ObjectiveVersion {
  return {
    id,
    objectiveId: 'obj-1',
    versionNo: 1,
    actionText: '回忆并写出',
    contentText: '函数定义的三个必要条件',
    condition: {
      appDeliverySourceExposure: 'none_before_submission',
      appDeliveryAssistance: 'none',
    },
    criterion: {
      type: 'retrieval_text_set_v1',
      responseMode: 'text',
      completion: 'all_required',
      requiredElements: [
        { id: 'r1', acceptedTexts: ['三个必要条件：定义域、对应法则、值域。'] },
      ],
    },
    constructFamily: 'retrieval_access',
    grounding: {
      formatVersion: 1,
      capturedAt: '2026-12-01T00:00:00Z',
      sourceMode: 'no_material',
      limitations: ['bounded_definition_grounding_only'],
      sources: [],
    },
    freshness: { overall: 'not_applicable', sources: [] },
    sealedAt: '2026-12-01T00:00:00Z',
    createdAt: '2026-12-01T00:00:00Z',
  }
}

function objectiveLedgerFixture(versionId = 'ov-saved'): ObjectiveEvidenceLedger {
  return { objectiveVersionId: versionId, records: [] }
}

function objectiveProfileFixture(versionId = 'ov-saved'): ObjectiveClaimProfile {
  return {
    objectiveVersionId: versionId,
    profileVersion: 'zhifan_warranted_claim_profile_v1',
    interpretationVersion: 'zhifan_evidence_interpretation_v1',
    supported: false,
    contested: false,
    coverageStatus: 'unobserved',
    coverageReasonCodes: [],
    requiredDimensions: ['criterion_text_contract'],
    unobservedDimensions: ['criterion_text_contract'],
    relevantUnobserved: true,
    supportingAttemptIds: [],
    counterAttemptIds: [],
    unjudgeableRecords: [],
    excludedRecords: [],
    limitations: [],
  }
}

function selectText(element: Element) {
  const range = document.createRange()
  range.selectNodeContents(element)
  const selection = window.getSelection()
  selection?.removeAllRanges()
  selection?.addRange(range)
}

function viewTab(name: RegExp | string) {
  return within(screen.getByRole('tablist', { name: '学习视图切换' })).getByRole('tab', { name })
}

/** 切到某个中央工作台视图（顺序与文案归 lib/study-thread/workbench-view.ts）。 */
async function openView(name: '讲解' | '巩固测验' | '坑点笔记') {
  const tab = await screen.findByRole('tab', { name: new RegExp(name) })
  fireEvent.click(tab)
  return tab
}

/** 等笔记读回来拿到正文编辑器（视图 3 的正文始终可见）。 */
async function openNoteEditor(): Promise<HTMLTextAreaElement> {
  await screen.findByTestId('draft-save-status')
  return (await screen.findByLabelText('坑点笔记正文')) as HTMLTextAreaElement
}

function renderThread(id = 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3', search = '') {
  return render(
    <MemoryRouter initialEntries={[`/threads/${id}${search}`]}>
      <Link to="?tab=challenge">打开测验深链</Link>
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
    workbenchViewStore.resetForTests()
    pitfallCandidateStore.resetForTests()
    agentSession.reset()
    // 工作区是模块级单例：本文件会往里开标签，用例之间必须清掉。
    workspaceStore.reset()
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: null,
      selectionReady: true,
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
    getObjectiveVersionMock.mockResolvedValue(objectiveVersionFixture())
    getObjectiveEvidenceMock.mockResolvedValue(objectiveLedgerFixture())
    getObjectiveClaimProfileMock.mockResolvedValue(objectiveProfileFixture())
    sealObjectiveMock.mockResolvedValue({
      status: 'applied',
      objectiveVersion: objectiveVersionFixture(),
    })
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

  it('opens a different tab from the URL without rereading the bundle', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    renderThread(undefined, '?tab=source')
    await screen.findByRole('heading', { name: '周五实验报告汇报' })

    fireEvent.click(screen.getByRole('link', { name: '打开测验深链' }))

    await waitFor(() => expect(viewTab(/巩固测验/)).toHaveAttribute('aria-selected', 'true'))
    expect(getBundleMock).toHaveBeenCalledTimes(1)
  })

  it('opens a coach-requested stored question in the central practice pane by id only', async () => {
    const initial = fixtureBundle()
    const source = { documentId: 'doc-subnet', learningUnitId: 'unit-subnet' }
    initial.thread.sourceRef = source
    initial.sourceState = { status: 'ready', source, detail: null }
    const challenge: StudyThreadChallenge = {
      id: 'challenge-coach',
      threadId: initial.thread.id,
      reviewSessionId: 'review-session-coach',
      promptId: 'prompt-coach',
      promptBody: '两台主机的网络地址分别是？',
      interaction: 'multiple_choice',
      origin: 'user',
      mode: 'manual',
      state: 'active',
      targetSource: source,
      practiceQuestionId: 'question-24',
      practiceChoice: {
        interactionMode: 'multiple_choice',
        options: [{ key: 'A', text: '192.168.1.0' }],
      },
      createdAt: '2026-11-18T04:00:00+00:00',
      updatedAt: '2026-11-18T04:00:00+00:00',
    }
    const updated: StudyThreadBundle = {
      ...initial,
      thread: { ...initial.thread, revision: initial.thread.revision + 1, reviewSessionId: challenge.reviewSessionId },
      activeChallenge: challenge,
    }
    getBundleMock.mockResolvedValue(initial)
    startThreadChallengeMock.mockImplementation(async () => {
      getBundleMock.mockResolvedValue(updated)
      return {
        status: 'applied',
        challenge,
        thread: updated.thread,
      }
    })

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await waitFor(() => expect(threadWorkbenchBridge.getSnapshot().threadId).toBe(initial.thread.id))

    act(() => threadWorkbenchBridge.requestPractice(initial.thread.id, 'question-24'))

    await waitFor(() => expect(startThreadChallengeMock).toHaveBeenCalledTimes(1))
    expect(startThreadChallengeMock).toHaveBeenCalledWith(
      initial.thread.id,
      expect.objectContaining({
        mode: 'manual',
        practiceQuestionId: 'question-24',
        expectedThreadRevision: initial.thread.revision,
      }),
    )
    expect(startThreadChallengeMock.mock.calls[0][1].promptBody).toBeUndefined()
    expect(listPracticeQuestionsMock).not.toHaveBeenCalled()
    expect(await screen.findByText('两台主机的网络地址分别是？')).toBeVisible()
    expect(viewTab(/巩固测验/)).toHaveAttribute('aria-selected', 'true')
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

    const first = renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('巩固测验')
    const practicePane = await screen.findByRole('region', { name: '巩固测验' })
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
    // #303: a source-free thread renders one practice entry (the capability goal) and
    // no unit-scoped pack, so the saved record is read from the challenge section.
    expect(within(practicePane).getByTestId('practice-pack-needs-source')).toBeInTheDocument()
    first.unmount()

    getBundleMock.mockResolvedValueOnce(savedBundle)
    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('巩固测验')
    const reloadedPane = await screen.findByRole('region', { name: '巩固测验' })
    expect(await within(reloadedPane).findByText('作答已保存')).toBeInTheDocument()
    expect(await within(reloadedPane).findByText('作答已保存')).toBeInTheDocument()
    expect(within(reloadedPane).getByTestId('practice-pack-needs-source')).toBeInTheDocument()
  })

  it('hides the previous question snapshot while a new transfer challenge is active', async () => {
    const initial = fixtureBundle()
    const reviewSessionId = 'review-session-previous'
    const transferChallenge: StudyThreadChallenge = {
      id: 'challenge-transfer',
      threadId: initial.thread.id,
      reviewSessionId,
      promptId: 'prompt-transfer',
      promptBody: '迁移题：换成 /26 判断同网。',
      interaction: 'choice',
      origin: 'model',
      mode: 'manual',
      state: 'active',
      targetSource: null,
      practiceQuestionId: 'question-transfer',
      practiceChoice: {
        interactionMode: 'single_choice',
        options: [{ key: 'A', text: '192.168.1.0' }],
      },
      createdAt: '2026-11-18T04:00:00+00:00',
      updatedAt: '2026-11-18T04:00:00+00:00',
    }
    const previousResponse = {
      id: 'response-previous',
      sessionId: reviewSessionId,
      promptId: 'prompt-previous',
      body: '上一题作答摘要',
      selfAssessment: null,
      selfAssessmentSource: null,
      sourceType: 'user_report' as const,
      hintUsed: false,
      occurredAt: '2026-11-18T03:50:00+00:00',
      observationId: null,
      createdAt: '2026-11-18T03:50:00+00:00',
      feedbacks: [],
      verification: null,
      capabilityConclusion: null,
    }
    const bundle: StudyThreadBundle = {
      ...initial,
      activeChallenge: transferChallenge,
      latestSubmission: {
        threadId: initial.thread.id,
        challengeId: 'challenge-previous',
        reviewSessionId,
        promptId: previousResponse.promptId,
        promptBody: '上一题题面',
        interaction: 'text',
        challengeState: 'submitted',
        answerText: previousResponse.body,
        responseId: previousResponse.id,
        submittedAt: previousResponse.occurredAt,
        response: previousResponse,
        hintUsed: false,
        hints: [],
        formalJudgement: {
          result: 'wrong',
          source: 'app_judged',
          reason: null,
          capabilityStatus: 'not_yet',
          attemptId: 'attempt-previous',
          weaknessItemId: null,
          missingPoints: [],
          errorReason: '',
        },
        feedbacks: [
          {
            id: 'feedback-previous',
            responseId: previousResponse.id,
            sourceType: 'model_inference',
            verdict: null,
            body: '错因：把 /24 的块大小当成 256。\n纠正：先算块大小 2^(32-24)=256。',
            modelRef: 'fixture',
            producedAt: '2026-11-18T03:51:00+00:00',
            createdAt: '2026-11-18T03:51:00+00:00',
            mastery: null,
            capabilityConclusion: null,
          },
        ],
      },
    }
    getBundleMock.mockResolvedValue(bundle)

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('巩固测验')
    const practicePane = await screen.findByRole('region', { name: '巩固测验' })
    expect(await within(practicePane).findByText('迁移题：换成 /26 判断同网。')).toBeInTheDocument()
    expect(within(practicePane).getByRole('group', { name: '冻结选项' })).toBeInTheDocument()
    expect(within(practicePane).queryByText('作答已保存')).not.toBeInTheDocument()
    expect(within(practicePane).queryByTestId('challenge-correction')).not.toBeInTheDocument()
    expect(within(practicePane).queryByText('上一题作答摘要')).not.toBeInTheDocument()
    expect(within(practicePane).queryByTestId('challenge-facts-judgement')).not.toBeInTheDocument()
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
    expect(viewTab(/讲解/)).toHaveAttribute('aria-selected', 'true')
    expect(viewTab(/巩固测验/)).toHaveAttribute('aria-selected', 'false')
    expect(viewTab(/坑点笔记/)).toHaveAttribute('aria-selected', 'false')

    // Zero model calls on load
    expect(generateExplanationMock).not.toHaveBeenCalled()
    expect(generatePracticePackMock).not.toHaveBeenCalled()

    // No legacy checkpoints UI
    expect(screen.queryByText(/学习经过（已确认断点）/)).not.toBeInTheDocument()

    await openView('坑点笔记')
    const draftBody = await openNoteEditor()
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
      { studyThreadId: 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3', checkModel: true },
      expect.anything(),
    )

    fireEvent.click(generateBtn)

    expect(await screen.findByText(/这不是来自你的资料/)).toBeInTheDocument()
    expect(screen.getByTestId('explainer-no-material')).toHaveTextContent(
      '不是来自你的资料',
    )
    expect(generateExplanationMock).toHaveBeenCalledWith(
      {
        studyThreadId: 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3',
        forceInteractive: undefined,
        regenerate: undefined,
        idempotencyKey: expect.any(String),
      },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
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

    const iframe = (await screen.findByTitle('二分查找边界演示')) as HTMLIFrameElement
    expect(iframe).toHaveAttribute('sandbox', 'allow-scripts')

    const postMessage = vi.fn()
    const fakeFrameWin = { postMessage } as unknown as Window
    Object.defineProperty(iframe, 'contentWindow', {
      configurable: true,
      get: () => fakeFrameWin,
    })

    fireEvent.click(screen.getByRole('button', { name: /记录当前步骤到本线程笔记/ }))
    expect(postMessage).toHaveBeenCalledWith(
      expect.objectContaining({ type: 'zhifan:explainer:request-snapshot' }),
      '*',
    )
    const [{ requestId }] = postMessage.mock.calls[0] as [{ requestId: string }]
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: {
            type: 'zhifan:explainer:snapshot',
            summary: '## 二分查找边界演示\n\n- 步骤 2/4：右边界收缩',
            requestId,
          },
          source: fakeFrameWin,
          origin: 'null',
        }),
      )
    })
    await openView('坑点笔记')
    const draftBody = await openNoteEditor()
    expect(draftBody.value).toContain('## 二分查找边界演示')
    expect(draftBody.value).toContain('右边界收缩')
    await openView('讲解')

    // 原文对照可展开/收起，展开时讲解仍显示（对照，不是替换）
    const compareToggle = screen.getByRole('button', { name: '原文对照' })
    expect(compareToggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(compareToggle)
    expect(screen.getByRole('button', { name: '收起原文对照' })).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('region', { name: '原文对照' })).toBeInTheDocument()
    expect(screen.getByTitle('二分查找边界演示')).toBeInTheDocument()
  })

  it('does not falsely report saved when interactive snapshot arrives while thread note is unavailable', async () => {
    const noNoteBundle = fixtureBundle()
    noNoteBundle.artifactNoteState = {
      status: 'missing',
      note: null,
      detail: '笔记尚未创建',
    } as typeof noNoteBundle.artifactNoteState
    getBundleMock.mockResolvedValue(noNoteBundle)
    getExplanationMock.mockResolvedValue({
      status: 'cached',
      complexity: 'interactive',
      provenance: 'model',
      artifact: {
        artifactId: 'art-no-note-1',
        kind: 'interactive_html',
        title: '无笔记状态演示',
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
          title: '无笔记状态演示',
          summaryMarkdown: '摘要正文。',
          html: '<html><body><div id="demo">interactive</div></body></html>',
          fallbackBlocks: [],
          provenance: 'model',
        },
      },
    })

    renderThread()

    const iframe = (await screen.findByTitle('无笔记状态演示')) as HTMLIFrameElement
    const postMessage = vi.fn()
    const fakeFrameWin = { postMessage } as unknown as Window
    Object.defineProperty(iframe, 'contentWindow', {
      configurable: true,
      get: () => fakeFrameWin,
    })

    fireEvent.click(screen.getByRole('button', { name: /记录当前步骤到本线程笔记/ }))
    const [{ requestId }] = postMessage.mock.calls[0] as [{ requestId: string }]
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: {
            type: 'zhifan:explainer:snapshot',
            summary: '## 实时状态快照',
            requestId,
          },
          source: fakeFrameWin,
          origin: 'null',
        }),
      )
    })

    const notice = screen.getByTestId('explainer-snapshot-notice')
    expect(notice).toHaveAttribute('data-snapshot-state', 'write-failed')
    expect(notice).toHaveTextContent('未能写入笔记')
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
    // The pack is source-bound (#303): exercise it on a thread that has a unit.
    const sourceBundle = fixtureBundle()
    const source = { documentId: 'doc-pack', learningUnitId: 'unit-pack' }
    sourceBundle.thread.sourceRef = source
    sourceBundle.sourceState = { status: 'ready', source, detail: null }
    getBundleMock.mockResolvedValue(sourceBundle)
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
    await openView('巩固测验')

    const practicePane = await screen.findByRole('region', { name: '巩固测验' })
    expect(await within(practicePane).findByText(/相关性可以直接推导因果性/)).toBeInTheDocument()

    fireEvent.click(within(practicePane).getByRole('button', { name: '错误' }))
    await within(practicePane).findByText('回答正确')
    expect(pitfallCandidateStore.list(fixtureBundle().thread.id)).toEqual([])
    expect(within(practicePane).queryByTestId('practice-back-to-model')).not.toBeInTheDocument()

    fireEvent.click(within(practicePane).getByRole('button', { name: '记入笔记' }))
    await openView('坑点笔记')
    const draftBody = await openNoteEditor()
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
    await openView('巩固测验')
    const reloadedPane = await screen.findByRole('region', { name: '巩固测验' })
    expect(await within(reloadedPane).findByText('回答正确')).toBeInTheDocument()
    expect(within(reloadedPane).getByRole('button', { name: '正确' })).toBeDisabled()
    expect(within(reloadedPane).getByRole('button', { name: '错误' })).toBeDisabled()
    // 历史判定只回显，不重新产生候选。
    expect(pitfallCandidateStore.list(fixtureBundle().thread.id)).toEqual([])

    generatePracticePackMock.mockResolvedValue({
      threadId: fixtureBundle().thread.id,
      unitId: 'unit-1',
      status: 'ready',
      pack,
    })
    fireEvent.click(within(reloadedPane).getByRole('button', { name: '换一组练习' }))
    const regenerateConfirm = await screen.findByTestId('practice-regenerate-confirm')
    expect(regenerateConfirm).toHaveTextContent(/已作答 1 \/ 1/)
    expect(generatePracticePackMock).not.toHaveBeenCalled()
    fireEvent.click(within(regenerateConfirm).getByRole('button', { name: '继续换组' }))
    await waitFor(() => expect(generatePracticePackMock).toHaveBeenCalled())
    expect(await within(reloadedPane).findByText('回答正确')).toBeInTheDocument()
    expect(within(reloadedPane).getByRole('button', { name: '正确' })).toBeDisabled()
  })

  it('wrong answer proposes one confirmed-only pitfall and can return to the same pack after modeling', async () => {
    const bundle = fixtureBundle()
    const packSource = { documentId: 'doc-pack-wrong', learningUnitId: 'unit-pack-wrong' }
    bundle.thread.sourceRef = packSource
    bundle.sourceState = { status: 'ready', source: packSource, detail: null }
    getBundleMock.mockResolvedValue(bundle)
    const practicePack = {
      packId: 'pack-wrong-1',
      hint: '注意因果方向',
      items: [
        {
          itemId: 'item-wrong-1',
          questionId: 'q-wrong-1',
          kind: 'true_false' as const,
          prompt: '相关性可以直接推导因果性。',
          options: [
            { key: 'true', label: '正确' },
            { key: 'false', label: '错误' },
          ],
        },
      ],
    }
    const wrongResult: SubmitPracticePackItemResult = {
      status: 'applied',
      itemId: 'item-wrong-1',
      questionId: 'q-wrong-1',
      unitId: 'unit-1',
      cardId: 'card-wrong-1',
      result: 'wrong',
      selectedKey: 'true',
      selectedLabel: '正确',
      correctKey: 'false',
      correctLabel: '错误',
      correctExplanation: '观察相关性无法直接推出因果关系。',
      hintUsed: false,
      noteTakeaway: '相关性不等于因果性。',
      wrongOrHint: true,
      review: { cardId: 'card-wrong-1', scheduled: true },
    }
    getPracticePackMock.mockResolvedValue({
      threadId: bundle.thread.id,
      unitId: 'unit-1',
      status: 'ready',
      pack: practicePack,
      submissions: {},
    })
    submitPracticePackItemMock.mockResolvedValue(wrongResult)

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('巩固测验')
    const practicePane = await screen.findByRole('region', { name: '巩固测验' })
    await within(practicePane).findByText('相关性可以直接推导因果性。')
    fireEvent.click(within(practicePane).getByRole('button', { name: '正确' }))

    await within(practicePane).findByText('参考答案：错误')
    expect(within(practicePane).getByTestId('practice-review-receipt')).toHaveTextContent(
      '已按服务端回执排入下次复查。',
    )
    const candidates = pitfallCandidateStore.list(bundle.thread.id)
    expect(candidates).toHaveLength(1)
    expect(candidates[0]).toMatchObject({
      origin: 'wrong_answer',
      quote: '相关性可以直接推导因果性。\n相关性不等于因果性。',
    })
    expect(screen.getByTestId('practice-pitfall-candidate-notice')).toHaveTextContent('待确认')

    fireEvent.click(within(practicePane).getByTestId('practice-back-to-model'))
    expect(viewTab(/讲解/)).toHaveAttribute('aria-selected', 'true')
    await openView('巩固测验')
    const returnedPane = await screen.findByRole('region', { name: '巩固测验' })
    expect(await within(returnedPane).findByText('参考答案：错误')).toBeInTheDocument()

    await openView('坑点笔记')
    const candidate = screen.getByTestId(`pitfall-candidate-${candidates[0].id}`)
    expect(candidate).toHaveTextContent('错题提炼 · 待确认')
    fireEvent.click(within(candidate).getByRole('button', { name: '采纳' }))
    const draftBody = await openNoteEditor()
    expect(draftBody.value).toContain('相关性不等于因果性。')
    expect(pitfallCandidateStore.list(bundle.thread.id)).toEqual([])
  })

  it('degrades honestly when bound artifact note is deleted or thread returns 404', async () => {
    const deleted = fixtureBundle()
    deleted.artifactNoteState = {
      status: 'deleted',
      note: { ...fixtureBundle().artifactNoteState.note!, deletedAt: '2026-11-19T00:00:00Z' },
    }
    getBundleMock.mockResolvedValueOnce(deleted)

    const { unmount } = renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')
    expect(await screen.findByText(/绑定的坑点笔记已被删除/)).toBeInTheDocument()
    unmount()

    getBundleMock.mockRejectedValueOnce(new StudyThreadApiError('STUDY_THREAD_NOT_FOUND', '没有找到', 404))
    renderThread('missing-thread')
    expect(await screen.findByText(/读取学习记录失败/)).toBeInTheDocument()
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

    // 未绑定资料时隐藏「原文对照」，提供「去绑定资料」次按钮，避免点开空框。
    expect(screen.queryByRole('button', { name: '原文对照' })).not.toBeInTheDocument()
    expect(screen.getByTestId('explainer-no-material')).toHaveTextContent('一般知识')

    fireEvent.click(bindBtn)
    expect(await screen.findByLabelText('资料文档')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '确认绑定资料' }).className).toContain(
      'bg-[var(--primary)]',
    )
  })

  it('shows inline 上传资料 as sole primary without disabled 确认绑定资料 when no documents exist (#157/#1061)', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    getDocumentsMock.mockResolvedValue({ documents: [], total: 0 })

    renderThread()

    fireEvent.click(await screen.findByRole('button', { name: '去绑定资料' }))
    const uploadButton = await screen.findByRole('button', { name: '上传资料' })
    expect(uploadButton.className).toContain('bg-[var(--primary)]')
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

    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')
    const quizMeBtn = await screen.findByTestId('pitfall-quiz-me')
    fireEvent.click(quizMeBtn)

    expect(await screen.findByTestId('draft-coach-empty-hint')).toHaveTextContent('笔记正文还是空的')
    expect(screen.queryByTestId('agent-panel-header')).not.toBeInTheDocument()
    expect(createRunMock).not.toHaveBeenCalled()
  })

  it('auto-expands and focuses AgentDock on 按我的笔记考我 and supports one-click 追加到草稿 (#141)', async () => {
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

    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')
    fireEvent.click(await screen.findByTestId('pitfall-quiz-me'))

    const agentInput = await screen.findByLabelText('给教练的消息')
    await waitFor(() => expect(document.activeElement).toBe(agentInput))
    await waitFor(() => expect(createRunMock).toHaveBeenCalledTimes(1))

    const appendBtn = await screen.findByTestId('agent-append-to-draft')
    fireEvent.click(appendBtn)
    expect((await openNoteEditor()).value).toContain('建议先写明样本量与对照条件。')
  })

  // D-30：线程页此前自己判定就绪（`credential_configured !== false` 等三个条件），
  // 服务端已经说「认证不了」时它仍会替用户发出去。现在只问唯一的判定模块。
  it('只在服务端说可发送时才替用户发问，不自算就绪 (#575)', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: 'no_credential',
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

    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')
    fireEvent.click(await screen.findByTestId('pitfall-quiz-me'))

    // 面板打开并说明原因，但不替用户发一条注定被拒的请求。
    expect(await screen.findByTestId('agent-unconfigured')).toBeInTheDocument()
    expect(createRunMock).not.toHaveBeenCalled()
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

    fireEvent.click(await screen.findByRole('button', { name: '原文对照' }))
    const explainExcerptBtn = await screen.findByRole('button', { name: '解释第 1 段' })
    fireEvent.click(explainExcerptBtn)

    const agentInput = await screen.findByLabelText('给教练的消息')
    await waitFor(() => expect(document.activeElement).toBe(agentInput))
  })

  it('switches the three workbench views from the top bar and keeps draft across switches (#216 S1)', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    renderThread()

    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    const modelTab = viewTab(/讲解/)
    const quizTab = viewTab(/巩固测验/)
    const pitfallTab = viewTab(/坑点笔记/)

    expect(modelTab).toHaveAttribute('aria-selected', 'true')
    expect(quizTab).toHaveAttribute('aria-selected', 'false')

    // 同一时刻只渲染当前视图：另外两个视图的窗格不在 DOM 里。
    expect(screen.getByRole('region', { name: '讲解' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: '巩固测验' })).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: '坑点笔记' })).not.toBeInTheDocument()

    fireEvent.click(pitfallTab)
    expect(pitfallTab).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByRole('region', { name: '讲解' })).not.toBeInTheDocument()
    const draftBody = await openNoteEditor()
    fireEvent.change(draftBody, { target: { value: '切换视图前写下的未保存草稿' } })

    fireEvent.click(quizTab)
    expect(quizTab).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByLabelText('坑点笔记正文')).not.toBeInTheDocument()

    fireEvent.click(pitfallTab)
    expect((await openNoteEditor()).value).toBe('切换视图前写下的未保存草稿')
  })

  it('offers 进入巩固测验 when no explanation exists and 看懂了，测一下这一节 once generated (#216 S2)', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    renderThread()

    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    const cta = await screen.findByTestId('workbench-go-quiz')
    await waitFor(() => expect(cta).toHaveTextContent(/^进入巩固测验$/))

    fireEvent.click(cta)

    expect(viewTab(/巩固测验/)).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('region', { name: '巩固测验' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: '讲解' })).not.toBeInTheDocument()
  })

  it('shows 看懂了，测一下这一节 without raw arrow when an explanation is loaded', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    getExplanationMock.mockResolvedValue({
      status: 'cached',
      complexity: 'static_card',
      provenance: 'model',
      artifact: {
        artifactId: 'art-cta-1',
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
          fallbackBlocks: [],
          provenance: 'model',
        },
      },
    })
    renderThread()

    await screen.findByText('总结内容')
    const cta = screen.getByTestId('workbench-go-quiz')
    expect(cta).toHaveTextContent(/^看懂了，测一下这一节$/)
    expect(cta.textContent).not.toContain('→')
  })

  it('clamps long material unit summary under 本节摘要 with expand toggle', async () => {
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
    boundBundle.thread.problemStatement = '本节讲解自注意力机制的缩放因子设计原因、点积方差随维度增长的推导过程以及多头投影如何并行捕获不同子空间特征。'.repeat(2)
    getBundleMock.mockResolvedValue(boundBundle)

    renderThread()

    const overview = await screen.findByTestId('thread-task-overview')
    expect(within(overview).getByRole('heading', { name: '本节摘要' })).toBeInTheDocument()
    expect(within(overview).queryByRole('button', { name: '修改目标' })).not.toBeInTheDocument()
    const summaryParagraph = within(overview).getByText(/本节讲解自注意力机制/)
    expect(summaryParagraph.className).toContain('line-clamp-4')

    fireEvent.click(within(overview).getByRole('button', { name: '展开全文' }))
    expect(summaryParagraph.className).not.toContain('line-clamp-4')
    fireEvent.click(within(overview).getByRole('button', { name: '收起摘要' }))
    expect(summaryParagraph.className).toContain('line-clamp-4')
  })

  it('restores the last view after a reload and opens 导图 from that view', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    const first = renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')
    first.unmount()

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    expect(viewTab(/坑点笔记/)).toHaveAttribute('aria-selected', 'true')

    const prototype = HTMLDialogElement.prototype
    const methods = ['showModal', 'close'] as const
    const originals = methods.map((method) => Object.getOwnPropertyDescriptor(prototype, method))
    Object.defineProperties(prototype, {
      showModal: { configurable: true, value(this: HTMLDialogElement) { this.setAttribute('open', '') } },
      close: { configurable: true, value(this: HTMLDialogElement) { this.removeAttribute('open') } },
    })
    try {
      fireEvent.click(screen.getByRole('button', { name: '导图' }))
      const map = screen.getByRole('dialog', { name: '资料范围导图' })
      expect(within(map).getByTestId('knowledge-map-no-document')).toHaveTextContent(
        '自由课题',
      )
      fireEvent.click(within(map).getByRole('button', { name: '关闭导图' }))
      expect(map).not.toBeInTheDocument()
      expect(viewTab(/坑点笔记/)).toHaveAttribute('aria-selected', 'true')
    } finally {
      methods.forEach((method, index) => {
        const original = originals[index]
        if (original) Object.defineProperty(prototype, method, original)
        else Reflect.deleteProperty(prototype, method)
      })
    }
  })

  it('switches views with ⌘1/2/3 or Ctrl+1/2/3 and ignores IME and modal dialogs (#216 S1)', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    renderThread()

    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    const modelTab = viewTab(/讲解/)
    const quizTab = viewTab(/巩固测验/)
    const pitfallTab = viewTab(/坑点笔记/)
    expect(modelTab).toHaveAttribute('aria-selected', 'true')

    fireEvent.keyDown(window, { key: '2', metaKey: true })
    expect(quizTab).toHaveAttribute('aria-selected', 'true')

    fireEvent.keyDown(window, { key: '3', ctrlKey: true })
    expect(pitfallTab).toHaveAttribute('aria-selected', 'true')

    // 输入法组合中不切视图
    fireEvent.keyDown(window, { key: '1', ctrlKey: true, isComposing: true })
    expect(pitfallTab).toHaveAttribute('aria-selected', 'true')

    // 带 shift / alt 的组合不是视图快捷键
    fireEvent.keyDown(window, { key: '1', ctrlKey: true, shiftKey: true })
    expect(pitfallTab).toHaveAttribute('aria-selected', 'true')
    fireEvent.keyDown(window, { key: '1', ctrlKey: true, altKey: true })
    expect(pitfallTab).toHaveAttribute('aria-selected', 'true')

    // 模态对话框打开时不抢快捷键
    const dialog = document.createElement('dialog')
    dialog.setAttribute('open', '')
    document.body.appendChild(dialog)
    try {
      fireEvent.keyDown(window, { key: '1', ctrlKey: true })
      expect(pitfallTab).toHaveAttribute('aria-selected', 'true')
    } finally {
      dialog.remove()
    }

    fireEvent.keyDown(window, { key: '1', ctrlKey: true })
    expect(modelTab).toHaveAttribute('aria-selected', 'true')
    expect(viewTab(/坑点笔记/)).toHaveAttribute('aria-selected', 'false')
  })

  it('enforces heading hierarchy, touch visibility, aria-live save status, and focus ring (#162)', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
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
    expect(heading.className).toContain('text-base')
    expect(viewTab(/讲解/).className).toContain('min-h-8')

    const appendButtons = await screen.findAllByRole('button', { name: '记入笔记' })
    expect(appendButtons).toHaveLength(1)
    for (const btn of appendButtons) {
      expect(btn.className).not.toContain('opacity-0')
      expect(btn.className).toContain('min-h-11')
    }

    await openView('坑点笔记')
    const saveStatus = screen.getByTestId('draft-save-status')
    expect(saveStatus).toHaveAttribute('role', 'status')
    expect(saveStatus).toHaveAttribute('aria-live', 'polite')

    expect(screen.queryByLabelText('坑点笔记标题')).not.toBeInTheDocument()
  })

  it('keeps the draft textarea auto-friendly markup in the 坑点笔记 view (#160)', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')

    const draftBody = await openNoteEditor()
    expect(draftBody).toHaveAttribute('rows', '3')
    expect(draftBody.className).toContain('min-h-[240px]')
    expect(draftBody.className).toContain('flex-1')
    expect(draftBody.className).toContain('resize-y')
    expect(draftBody.className).toContain('focus-visible:outline-2')
    expect(draftBody.className).toContain('placeholder:text-[var(--muted)]')
  })

  it('gives 调整任务 a bordered secondary control and keeps the task overview in 讲解', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    renderThread()

    const editBtn = await screen.findByRole('button', { name: '调整任务' })
    expect(editBtn.className).toContain('border-[var(--border)]')
    expect(editBtn).toHaveAttribute('aria-expanded', 'false')

    const overview = screen.getByTestId('thread-task-overview')
    expect(overview).toHaveTextContent('向同事说明图表结果及其证据边界')

    const continuityDetails = screen.getByTestId('thread-continuity').querySelector('details')
    expect(continuityDetails).not.toHaveAttribute('open')

    await openView('坑点笔记')
    const draftBody = await openNoteEditor()
    expect(draftBody.className).toContain('resize-y')
    expect(draftBody.className).toContain('flex-1')
  })

  it('划词「问教练」把带引用的提问填进教练输入区，不自动发送 (#216 S3)', async () => {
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

    render(
      <MemoryRouter initialEntries={['/threads/thread-dc690bdda0044b4ab4e0c9cb0ada34e3']}>
        <TopNav actions={<AgentToggle />} />
        <Routes>
          <Route path="/threads/:threadId" element={<StudyThreadPage />} />
        </Routes>
        <AgentDock />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    fireEvent.click(screen.getByRole('button', { name: '原文对照' }))
    const block = await screen.findByText(/相关性只衡量变量协同变化/)
    selectText(block)
    fireEvent.mouseUp(document)

    fireEvent.click(await screen.findByTestId('selection-ask-coach'))

    const agentInput = (await screen.findByLabelText('给教练的消息')) as HTMLTextAreaElement
    await waitFor(() => expect(agentInput.value).toContain('相关性只衡量变量协同变化'))
    expect(agentInput.value).toContain('原文第 1 页')
    // 只填不发：没有创建 run，也没有模型调用
    expect(createRunMock).not.toHaveBeenCalled()
  })

  it('划词「记进坑点」生成带原文锚点的待确认候选，不写笔记 (#216 S3)', async () => {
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

    renderThread()

    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    fireEvent.click(screen.getByRole('button', { name: '原文对照' }))
    selectText(await screen.findByText(/相关性只衡量变量协同变化/))
    fireEvent.mouseUp(document)
    fireEvent.click(await screen.findByTestId('selection-save-pitfall'))

    await waitFor(() => {
      expect(pitfallCandidateStore.list(boundBundle.thread.id)).toHaveLength(1)
    })
    const [candidate] = pitfallCandidateStore.list(boundBundle.thread.id)
    expect(candidate?.quote).toContain('相关性只衡量变量协同变化')
    expect(candidate?.anchor).toEqual({ page: 1, chunkId: 'chunk-1' })
    expect(candidate?.origin).toBe('selection')

    expect(await screen.findByTestId('pitfall-candidate-notice')).toHaveTextContent('待确认')
    // 候选还没确认：不写笔记
    expect(updateNoteMock).not.toHaveBeenCalled()
  })

  it('采纳划词候选写进笔记（带锚点行）并落库，候选从队列里消失 (#216 P4)', async () => {
    const bundle = fixtureBundle()
    bundle.artifactNoteState.note!.bodyMarkdown = ''
    bundle.sourceState = {
      status: 'ready',
      source: {
        documentId: 'doc-1',
        learningUnitId: 'lu-1',
        chunkId: null,
        contentRevisionId: 'rev-1',
      },
      detail: null,
    }
    getBundleMock.mockResolvedValue(bundle)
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
    updateNoteMock.mockResolvedValue({
      status: 'applied',
      resourceIds: [bundle.artifactNoteState.note!.id],
      revisions: { [bundle.artifactNoteState.note!.id]: 3 },
      note: { ...bundle.artifactNoteState.note!, revision: 3 },
    })

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })

    // 划词产生一条待确认候选（视图 1 的原文对照里，带页码锚点）
    await openView('讲解')
    fireEvent.click(screen.getByRole('button', { name: '原文对照' }))
    selectText(await screen.findByText(/相关性只衡量变量协同变化/))
    fireEvent.mouseUp(document)
    fireEvent.click(await screen.findByTestId('selection-save-pitfall'))
    await waitFor(() => expect(pitfallCandidateStore.list(bundle.thread.id)).toHaveLength(1))

    // 到视图 3 采纳它
    await openView('坑点笔记')
    const strip = await screen.findByTestId('pitfall-candidate-strip')
    expect(within(strip).getByText('划词候选 · 待确认')).toBeInTheDocument()
    fireEvent.click(within(strip).getByRole('button', { name: '采纳' }))

    // 候选消失，条目出现
    await waitFor(() => expect(pitfallCandidateStore.list(bundle.thread.id)).toHaveLength(0))
    const flow = await screen.findByTestId('pitfall-entry-flow')
    expect(within(flow).getAllByRole('listitem')).toHaveLength(1)
    // 条目保留原文锚点（可回跳），并且带出来源行
    expect(within(flow).getByTestId('pitfall-anchor-0')).toHaveTextContent('原文第 1 页')

    // 静默自动保存：手动 flush 一次后笔记正文落库（带锚点行，正文里可见）
    fireEvent.click(await screen.findByRole('button', { name: '立即保存' }))
    await waitFor(() => expect(updateNoteMock).toHaveBeenCalledTimes(1))
    expect(updateNoteMock.mock.calls[0]?.[1]).toMatchObject({ expectedRevision: 2 })
    expect(String(updateNoteMock.mock.calls[0]?.[1].bodyMarkdown)).toContain('出处：')
  })

  it('stays in view 1 and checks one source blank per step without a model or a record write', async () => {
    const bundle = fixtureBundle()
    bundle.sourceState = {
      status: 'ready',
      source: { documentId: 'doc-1', learningUnitId: 'lu-1', chunkId: null },
      detail: null,
    }
    getBundleMock.mockResolvedValue(bundle)
    getLearningUnitReadingMock.mockResolvedValue({
      documentId: 'doc-1', documentTitle: '练习资料', learningUnitId: 'lu-1', unitTitle: '学习方法',
      contentRevisionId: 'rev-1', status: 'RESOLVED', limitations: [],
      blocks: [
        { id: 'b1', text: '主动回忆是指先从记忆中检索答案。\n批大小 = 16', section: null, chunkIds: ['c1'], locationType: 'logical', sources: [] },
        { id: 'b2', text: '间隔 = 3', section: null, chunkIds: ['c2'], locationType: 'logical', sources: [] },
      ],
    })
    renderThread()
    fireEvent.click(await screen.findByRole('button', { name: '原文对照' }))
    const region = within(screen.getByRole('region', { name: '原文对照' }))
    const first = await region.findByRole('textbox', { name: /先从记忆中检索答案/ })
    expect(region.getAllByRole('textbox')).toEqual([first])
    expect(region.queryByText('间隔 = 3')).not.toBeInTheDocument()
    fireEvent.change(first, { target: { value: '回忆' } })
    fireEvent.click(region.getByRole('button', { name: '核对答案' }))
    expect(region.getByRole('status')).toHaveTextContent('答案不匹配')
    fireEvent.change(first, { target: { value: ' 主动回忆 ' } })
    fireEvent.click(region.getByRole('button', { name: '核对答案' }))
    expect(region.getByRole('status')).toHaveTextContent('答对了')
    fireEvent.click(region.getByRole('button', { name: '下一步' }))
    expect(region.queryByText(/主动回忆是指/)).not.toBeInTheDocument()
    const second = region.getByRole('textbox', { name: /间隔/ })
    expect(second).toHaveValue('')
    fireEvent.change(second, { target: { value: '３' } })
    fireEvent.click(region.getByRole('button', { name: '核对答案' }))
    expect(region.getByRole('status')).toHaveTextContent('答对了')
    expect(viewTab(/讲解/)).toHaveAttribute('aria-selected', 'true')
    expect(generateExplanationMock).not.toHaveBeenCalled()
    expect(createRunMock).not.toHaveBeenCalled()
    expect(submitPracticePackItemMock).not.toHaveBeenCalled()
    expect(submitThreadChallengeMock).not.toHaveBeenCalled()
    expect(pitfallCandidateStore.list(bundle.thread.id)).toEqual([])
    expect(recordReviewPromptMock).not.toHaveBeenCalled()
    expect(updateNoteMock).not.toHaveBeenCalled()
  })

  it('坑点锚点回跳：切回讲解并展开原文对照 (#216 P4)', async () => {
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
    boundBundle.artifactNoteState.note!.bodyMarkdown = [
      '- 相关性不等于因果性',
      '  出处：原文第 2 页 · 段落 chunk-2',
    ].join('\n')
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
        {
          id: 'blk-2', text: '第 2 页的原文', section: null, chunkIds: ['chunk-2'], locationType: 'page', number: 2, sources: [],
        },
      ],
    })

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')

    expect(screen.queryByTestId('explainer-source-compare')).not.toBeInTheDocument()
    fireEvent.click(await screen.findByTestId('pitfall-anchor-0'))

    expect(viewTab(/讲解/)).toHaveAttribute('aria-selected', 'true')
    expect(await screen.findByTestId('explainer-source-compare')).toBeInTheDocument()
    // 回跳目标就是那个 chunk 锚点
    await screen.findByText('第 2 页的原文')
    expect(document.getElementById('chunk-chunk-2')).not.toBeNull()
    expect(document.getElementById('chunk-chunk-1')).toBeNull()
  })

  it('「加入复查」在既有复查会话里记一条 recall prompt，并以服务端确认提示成功 (#216 P4, #942)', async () => {
    const bundle = fixtureBundle()
    bundle.artifactNoteState.note!.bodyMarkdown = '- 相关性不等于因果性'
    getBundleMock.mockResolvedValue(bundle)
    recordReviewPromptMock.mockResolvedValue({
      status: 'applied',
      prompt: { id: 'prompt-1' },
    } as unknown as Awaited<ReturnType<typeof recordReviewPrompt>>)

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')
    fireEvent.click(await screen.findByTestId('pitfall-add-review-0'))

    await waitFor(() => expect(recordReviewPromptMock).toHaveBeenCalledTimes(1))
    expect(recordReviewPromptMock).toHaveBeenCalledWith(
      bundle.thread.reviewSessionId,
      expect.objectContaining({
        interaction: 'recall',
        body: '相关性不等于因果性',
        origin: 'user',
        dedupeKey: pitfallReviewDedupeKey(bundle.thread.reviewSessionId!, '相关性不等于因果性'),
      }),
    )
    expect(await screen.findByTestId('pitfall-review-notice')).toHaveTextContent('已加入复查')
  })

  it('自由课题无复查会话：给出线程内可达下一步，走一次手动挑战后回到坑点笔记可加入复查 (#942)', async () => {
    getBundleMock.mockReset()
    startThreadChallengeMock.mockReset()
    recordReviewPromptMock.mockReset()
    const initial = fixtureBundle()
    initial.thread = { ...initial.thread, reviewSessionId: null, sourceRef: null }
    initial.sourceState = { status: 'none', source: null, detail: null }
    initial.artifactNoteState.note!.bodyMarkdown = '- 相关性不等于因果性'
    const challenge: StudyThreadChallenge = {
      id: 'challenge-manual-1',
      threadId: initial.thread.id,
      reviewSessionId: 'review-session-manual-1',
      promptId: 'prompt-manual-1',
      promptBody: '相关性能否推出因果？',
      interaction: 'text',
      origin: 'user',
      mode: 'manual',
      state: 'active',
      targetSource: null,
      createdAt: '2026-12-18T04:00:00+00:00',
      updatedAt: '2026-12-18T04:00:00+00:00',
    }
    const updated: StudyThreadBundle = {
      ...initial,
      thread: {
        ...initial.thread,
        revision: initial.thread.revision + 1,
        reviewSessionId: challenge.reviewSessionId,
      },
      activeChallenge: challenge,
    }
    getBundleMock.mockResolvedValue(initial)
    startThreadChallengeMock.mockImplementation(async () => {
      getBundleMock.mockResolvedValue(updated)
      return { status: 'applied', challenge, thread: updated.thread }
    })
    recordReviewPromptMock.mockResolvedValue({
      status: 'applied',
      prompt: { id: 'prompt-1' },
    } as unknown as Awaited<ReturnType<typeof recordReviewPrompt>>)

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')

    const add = await screen.findByTestId('pitfall-add-review-0')
    expect(add).toBeDisabled()
    expect(add).toHaveAttribute('aria-describedby', 'pitfall-review-restriction')
    const restriction = screen.getByTestId('pitfall-review-restriction')
    expect(restriction).toHaveTextContent('自由课题')
    expect(restriction).toHaveTextContent('笔记会保留')
    expect(restriction).toHaveTextContent('巩固测验')
    expect(restriction).toHaveTextContent('换题 / 进阶检验')
    expect(restriction).toHaveTextContent('手动出题继续')
    // 语义断言：自由课题不给出不存在的资料章节或 /analysis 指引。
    expect(restriction).not.toHaveTextContent(/资料章节|学习地图/)
    expect(screen.queryByRole('link', { name: /学习地图|资料/ })).not.toBeInTheDocument()
    expect(document.querySelector('a[href^="/analysis/"]')).toBeNull()
    expect(recordReviewPromptMock).not.toHaveBeenCalled()
    expect(screen.getByLabelText('坑点笔记正文')).toHaveValue('- 相关性不等于因果性')

    const guide = screen.getByTestId('pitfall-review-guide')
    expect(guide.tagName).toBe('BUTTON')
    fireEvent.click(guide)
    expect(viewTab(/巩固测验/)).toHaveAttribute('aria-selected', 'true')

    fireEvent.click(await screen.findByRole('button', { name: '手动出题继续' }))
    fireEvent.change(
      await screen.findByLabelText('手动题面（无模型时同样可保存演练记录）'),
      { target: { value: '相关性能否推出因果？' } },
    )
    fireEvent.click(screen.getByRole('button', { name: '启动手动演练题' }))

    await waitFor(() => expect(startThreadChallengeMock).toHaveBeenCalledTimes(1))
    expect(startThreadChallengeMock).toHaveBeenCalledWith(
      initial.thread.id,
      expect.objectContaining({
        mode: 'manual',
        promptBody: '相关性能否推出因果？',
      }),
    )

    await openView('坑点笔记')
    const addAfter: HTMLButtonElement = await screen.findByTestId('pitfall-add-review-0')
    await waitFor(() => expect(addAfter).toBeEnabled())
    fireEvent.click(addAfter)

    await waitFor(() => expect(recordReviewPromptMock).toHaveBeenCalledTimes(1))
    expect(recordReviewPromptMock).toHaveBeenCalledWith(
      challenge.reviewSessionId,
      expect.objectContaining({
        interaction: 'recall',
        body: '相关性不等于因果性',
        origin: 'user',
      }),
    )
    expect(await screen.findByTestId('pitfall-review-notice')).toHaveTextContent('已加入复查')
  })

  it('资料课题无复查会话：指向本单元标准题挑战路径，走通后可回到坑点笔记加入复查 (#942)', async () => {
    getBundleMock.mockReset()
    startThreadChallengeMock.mockReset()
    listPracticeQuestionsMock.mockReset()
    recordReviewPromptMock.mockReset()
    const source = {
      documentId: 'doc-1',
      learningUnitId: 'lu-1',
      chunkId: null,
      contentRevisionId: 'rev-1',
    }
    const initial = fixtureBundle()
    initial.thread = { ...initial.thread, reviewSessionId: null, sourceRef: source }
    initial.sourceState = { status: 'ready', source, detail: null }
    initial.artifactNoteState.note!.bodyMarkdown = '- 相关性不等于因果性'
    const challenge: StudyThreadChallenge = {
      id: 'challenge-unit-1',
      threadId: initial.thread.id,
      reviewSessionId: 'review-session-unit-1',
      promptId: 'prompt-unit-1',
      promptBody: '相关性在什么条件下不能推出因果性？',
      interaction: 'single_choice',
      origin: 'user',
      mode: 'manual',
      state: 'active',
      targetSource: source,
      practiceQuestionId: 'question-24',
      createdAt: '2026-12-18T04:00:00+00:00',
      updatedAt: '2026-12-18T04:00:00+00:00',
    }
    const updated: StudyThreadBundle = {
      ...initial,
      thread: {
        ...initial.thread,
        revision: initial.thread.revision + 1,
        reviewSessionId: challenge.reviewSessionId,
      },
      activeChallenge: challenge,
    }
    getBundleMock.mockResolvedValue(initial)
    listPracticeQuestionsMock.mockResolvedValue({
      threadId: initial.thread.id,
      learningUnitId: 'lu-1',
      sourceStatus: 'ready',
      reason: null,
      detail: null,
      questions: [
        {
          questionId: 'question-24',
          stem: '相关性在什么条件下不能推出因果性？',
          questionType: 'single_choice',
          interactionMode: 'single_choice',
          options: [{ key: 'A', text: '存在混杂因素时' }],
          judgeable: true,
          reason: null,
        },
      ],
    })
    startThreadChallengeMock.mockImplementation(async () => {
      getBundleMock.mockResolvedValue(updated)
      return { status: 'applied', challenge, thread: updated.thread }
    })
    recordReviewPromptMock.mockResolvedValue({
      status: 'applied',
      prompt: { id: 'prompt-1' },
    } as unknown as Awaited<ReturnType<typeof recordReviewPrompt>>)

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')

    expect(await screen.findByTestId('pitfall-add-review-0')).toBeDisabled()
    const restriction = screen.getByTestId('pitfall-review-restriction')
    expect(restriction).toHaveTextContent('还没有关联复习会话')
    expect(restriction).toHaveTextContent('lu-1')
    expect(restriction).toHaveTextContent('doc-1')
    expect(restriction).toHaveTextContent('用本单元标准题检验')
    expect(restriction).not.toHaveTextContent(/学习地图|对应资料章节|为这个单元开始复习/)
    expect(document.querySelector('a[href^="/analysis/"]')).toBeNull()
    expect(recordReviewPromptMock).not.toHaveBeenCalled()

    const guide = screen.getByTestId('pitfall-review-guide')
    expect(guide.tagName).toBe('BUTTON')
    fireEvent.click(guide)
    expect(viewTab(/巩固测验/)).toHaveAttribute('aria-selected', 'true')

    fireEvent.click(await screen.findByRole('button', { name: '用本单元标准题检验' }))
    await waitFor(() => expect(listPracticeQuestionsMock).toHaveBeenCalledWith(initial.thread.id))
    fireEvent.click(await screen.findByRole('button', { name: '用这道题' }))

    await waitFor(() => expect(startThreadChallengeMock).toHaveBeenCalledTimes(1))
    expect(startThreadChallengeMock).toHaveBeenCalledWith(
      initial.thread.id,
      expect.objectContaining({ mode: 'manual', practiceQuestionId: 'question-24' }),
    )

    await openView('坑点笔记')
    const addAfter: HTMLButtonElement = await screen.findByTestId('pitfall-add-review-0')
    await waitFor(() => expect(addAfter).toBeEnabled())
    fireEvent.click(addAfter)
    await waitFor(() => expect(recordReviewPromptMock).toHaveBeenCalledTimes(1))
    expect(recordReviewPromptMock).toHaveBeenCalledWith(
      challenge.reviewSessionId,
      expect.objectContaining({ interaction: 'recall', body: '相关性不等于因果性' }),
    )
    expect(await screen.findByTestId('pitfall-review-notice')).toHaveTextContent('已加入复查')
  })

  it('资料课题无复查会话且未绑定单元时退回手动出题路径 (#942)', async () => {
    const noSession = fixtureBundle()
    noSession.thread = { ...noSession.thread, reviewSessionId: null, sourceRef: null }
    noSession.sourceState = {
      status: 'ready',
      source: {
        documentId: 'doc-1',
        learningUnitId: 'lu-1',
        chunkId: null,
        contentRevisionId: 'rev-1',
      },
      detail: null,
    }
    noSession.artifactNoteState.note!.bodyMarkdown = '- 相关性不等于因果性'
    getBundleMock.mockResolvedValue(noSession)

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')

    const restriction = await screen.findByTestId('pitfall-review-restriction')
    expect(restriction).toHaveTextContent('还没有关联复习会话')
    expect(restriction).toHaveTextContent('lu-1')
    expect(restriction).toHaveTextContent('手动出题继续')
    expect(restriction).not.toHaveTextContent(/学习地图|对应资料章节|为这个单元开始复习/)
    expect(document.querySelector('a[href^="/analysis/"]')).toBeNull()
    expect(screen.getByTestId('pitfall-review-guide').tagName).toBe('BUTTON')
  })

  it.each(['missing', 'unlocatable'] as const)(
    '资料课题资料已失效（%s）时不产生死链 (#942)',
    async (status) => {
      const noSession = fixtureBundle()
      noSession.thread = { ...noSession.thread, reviewSessionId: null }
      noSession.sourceState = {
        status,
        source: {
          documentId: 'doc-1',
          learningUnitId: 'lu-1',
          chunkId: null,
          contentRevisionId: 'rev-1',
        },
        detail: status === 'missing' ? 'document_missing' : 'chunk_unlocatable',
      }
      noSession.artifactNoteState.note!.bodyMarkdown = '- 相关性不等于因果性'
      getBundleMock.mockResolvedValue(noSession)

      renderThread()
      await screen.findByRole('heading', { name: '周五实验报告汇报' })
      await openView('坑点笔记')

      expect(await screen.findByTestId('pitfall-add-review-0')).toBeDisabled()
      const restriction = screen.getByTestId('pitfall-review-restriction')
      expect(restriction).toHaveTextContent('笔记会保留')
      expect(restriction).not.toHaveTextContent(/资料章节|学习地图/)
      expect(screen.queryByTestId('pitfall-review-guide')).not.toBeInTheDocument()
      expect(document.querySelector('a[href^="/analysis/"]')).toBeNull()
      expect(recordReviewPromptMock).not.toHaveBeenCalled()
    },
  )

  it('加入复查失败后重试并刷新页面仍复用同一个确定性 dedupeKey (#942)', async () => {
    const bundle = fixtureBundle()
    bundle.artifactNoteState.note!.bodyMarkdown = '- 相关性不等于因果性'
    getBundleMock.mockResolvedValue(bundle)
    recordReviewPromptMock
      .mockRejectedValueOnce(new Error('网络断开'))
      .mockResolvedValueOnce({
        status: 'applied',
        prompt: { id: 'prompt-1' },
      } as unknown as Awaited<ReturnType<typeof recordReviewPrompt>>)

    const first = renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')
    const add = await screen.findByTestId('pitfall-add-review-0')

    fireEvent.click(add)
    await waitFor(() => {
      expect(screen.getByTestId('pitfall-review-notice')).toHaveTextContent(
        '加入复查失败：网络断开',
      )
    })
    fireEvent.click(add)
    await waitFor(() => {
      expect(screen.getByTestId('pitfall-review-notice')).toHaveTextContent('已加入复查')
    })
    expect(recordReviewPromptMock).toHaveBeenCalledTimes(2)
    const firstKey = (
      recordReviewPromptMock.mock.calls[0]?.[1] as { dedupeKey?: string } | undefined
    )?.dedupeKey
    const secondKey = (
      recordReviewPromptMock.mock.calls[1]?.[1] as { dedupeKey?: string } | undefined
    )?.dedupeKey
    expect(firstKey).toBe(
      pitfallReviewDedupeKey(bundle.thread.reviewSessionId!, '相关性不等于因果性'),
    )
    expect(secondKey).toBe(firstKey)
    first.unmount()

    // 刷新/重新挂载：不能换成随机 key，否则跨刷新重试会重复写入。
    recordReviewPromptMock.mockClear()
    recordReviewPromptMock.mockResolvedValue({
      status: 'applied',
      prompt: { id: 'prompt-1' },
    } as unknown as Awaited<ReturnType<typeof recordReviewPrompt>>)
    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')
    fireEvent.click(await screen.findByTestId('pitfall-add-review-0'))
    await waitFor(() => expect(recordReviewPromptMock).toHaveBeenCalledTimes(1))
    const refreshedKey = (
      recordReviewPromptMock.mock.calls[0]?.[1] as { dedupeKey?: string } | undefined
    )?.dedupeKey
    expect(refreshedKey).toBe(firstKey)
  })

  it('合法会话下连点加入复查只发一次写请求，成功以服务端确认为准 (#942)', async () => {
    const bundle = fixtureBundle()
    bundle.artifactNoteState.note!.bodyMarkdown = '- 相关性不等于因果性'
    getBundleMock.mockResolvedValue(bundle)
    let resolvePrompt!: (value: unknown) => void
    const pending = new Promise((resolve) => {
      resolvePrompt = resolve
    })
    recordReviewPromptMock.mockReturnValue(
      pending as unknown as ReturnType<typeof recordReviewPrompt>,
    )

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')
    const add = await screen.findByTestId('pitfall-add-review-0')

    fireEvent.click(add)
    fireEvent.click(add)
    await waitFor(() => expect(recordReviewPromptMock).toHaveBeenCalledTimes(1))
    expect(screen.getByTestId('pitfall-review-notice')).not.toHaveTextContent('已加入复查')

    await act(async () => {
      resolvePrompt({ status: 'applied', prompt: { id: 'prompt-1' } })
    })
    await waitFor(() => {
      expect(screen.getByTestId('pitfall-review-notice')).toHaveTextContent('已加入复查')
    })
    expect(recordReviewPromptMock).toHaveBeenCalledTimes(1)
    expect(recordReviewPromptMock).toHaveBeenCalledWith(
      bundle.thread.reviewSessionId,
      expect.objectContaining({
        dedupeKey: pitfallReviewDedupeKey(bundle.thread.reviewSessionId!, '相关性不等于因果性'),
      }),
    )
  })

  it('前 80 字符相同、后文不同的两条坑点分别加入：dedupeKey 不同且后端各写一条 (#942)', async () => {
    const sharedPrefix = '前'.repeat(80)
    const firstText = `${sharedPrefix}甲`
    const secondText = `${sharedPrefix}乙`
    const bundle = fixtureBundle()
    bundle.artifactNoteState.note!.bodyMarkdown = `- ${firstText}\n\n- ${secondText}`
    getBundleMock.mockResolvedValue(bundle)
    const records = new Map<string, string>()
    recordReviewPromptMock.mockImplementation((async (_sessionId, input) => {
      const dedupeKey = input.dedupeKey ?? ''
      const prior = records.get(dedupeKey)
      if (prior !== undefined && prior !== input.body) {
        throw new Error('409 IDEMPOTENCY_CONFLICT: 同一记录标识不能写入不同的题目。')
      }
      if (prior !== undefined) {
        return {
          status: 'already_applied',
          prompt: { id: 'prompt-prior' },
        } as unknown as Awaited<ReturnType<typeof recordReviewPrompt>>
      }
      records.set(dedupeKey, input.body)
      return {
        status: 'applied',
        prompt: { id: `prompt-${records.size}` },
      } as unknown as Awaited<ReturnType<typeof recordReviewPrompt>>
    }) as typeof recordReviewPrompt)

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')
    fireEvent.click(await screen.findByTestId('pitfall-add-review-0'))
    await waitFor(() => expect(recordReviewPromptMock).toHaveBeenCalledTimes(1))
    await waitFor(() => {
      expect(screen.getByTestId('pitfall-review-notice')).toHaveTextContent('已加入复查')
      expect(screen.getByTestId('pitfall-review-notice')).not.toHaveTextContent('失败')
    })

    fireEvent.click(await screen.findByTestId('pitfall-add-review-1'))
    await waitFor(() => expect(recordReviewPromptMock).toHaveBeenCalledTimes(2))
    await waitFor(() => {
      expect(screen.getByTestId('pitfall-review-notice')).toHaveTextContent('已加入复查')
      expect(screen.getByTestId('pitfall-review-notice')).not.toHaveTextContent('失败')
    })
    const calls = recordReviewPromptMock.mock.calls as unknown as Array<
      [string, { body: string; dedupeKey?: string }]
    >
    expect(calls.map((call) => call[1].dedupeKey)).toHaveLength(2)
    expect(calls[0]?.[1].dedupeKey).not.toBe(calls[1]?.[1].dedupeKey)
    expect(calls[0]?.[1].body).toBe(firstText)
    expect(calls[1]?.[1].body).toBe(secondText)
    expect(records.size).toBe(2)
    expect([...records.values()]).toEqual([firstText, secondText])
  })

  it('不同会话即使标识前 80 字符相同，同一坑点的 dedupeKey 也不同 (#942)', async () => {
    const sharedSessionPrefix = 's'.repeat(80)
    const sessionA = `${sharedSessionPrefix}-a`
    const sessionB = `${sharedSessionPrefix}-b`
    const bundleA = fixtureBundle()
    bundleA.thread = { ...bundleA.thread, reviewSessionId: sessionA }
    bundleA.artifactNoteState.note!.bodyMarkdown = '- 相关性不等于因果性'
    const bundleB = fixtureBundle()
    bundleB.thread = { ...bundleB.thread, reviewSessionId: sessionB }
    bundleB.artifactNoteState.note!.bodyMarkdown = '- 相关性不等于因果性'
    recordReviewPromptMock.mockResolvedValue({
      status: 'applied',
      prompt: { id: 'prompt-1' },
    } as unknown as Awaited<ReturnType<typeof recordReviewPrompt>>)

    getBundleMock.mockResolvedValue(bundleA)
    const first = renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')
    fireEvent.click(await screen.findByTestId('pitfall-add-review-0'))
    await waitFor(() => expect(recordReviewPromptMock).toHaveBeenCalledTimes(1))
    const keyA = (
      recordReviewPromptMock.mock.calls[0]?.[1] as { dedupeKey?: string } | undefined
    )?.dedupeKey
    first.unmount()

    recordReviewPromptMock.mockClear()
    getBundleMock.mockResolvedValue(bundleB)
    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')
    fireEvent.click(await screen.findByTestId('pitfall-add-review-0'))
    await waitFor(() => expect(recordReviewPromptMock).toHaveBeenCalledTimes(1))
    const keyB = (
      recordReviewPromptMock.mock.calls[0]?.[1] as { dedupeKey?: string } | undefined
    )?.dedupeKey
    expect(keyA).toBeTruthy()
    expect(keyB).toBeTruthy()
    expect(keyA).not.toBe(keyB)
  })

  it('长中文、换行与 Unicode 坑点重复点击复用同键，前 80 字符相同后文不同则分别写入 (#942)', async () => {
    const sharedPrefix = '坑'.repeat(80)
    const firstText = `${sharedPrefix}甲\n第二行：换行 😀 e\u0301 \u200b 𠀀`
    const secondText = `${sharedPrefix}乙\n第二行：换行 😀 e\u0301 \u200b 𠀀`
    const bundle = fixtureBundle()
    bundle.artifactNoteState.note!.bodyMarkdown = `- ${firstText}\n\n- ${secondText}`
    getBundleMock.mockResolvedValue(bundle)
    const records = new Map<string, string>()
    recordReviewPromptMock.mockImplementation((async (_sessionId, input) => {
      const dedupeKey = input.dedupeKey ?? ''
      const prior = records.get(dedupeKey)
      if (prior !== undefined && prior !== input.body) {
        throw new Error('409 IDEMPOTENCY_CONFLICT: 同一记录标识不能写入不同的题目。')
      }
      if (prior !== undefined) {
        return {
          status: 'already_applied',
          prompt: { id: 'prompt-prior' },
        } as unknown as Awaited<ReturnType<typeof recordReviewPrompt>>
      }
      records.set(dedupeKey, input.body)
      return {
        status: 'applied',
        prompt: { id: `prompt-${records.size}` },
      } as unknown as Awaited<ReturnType<typeof recordReviewPrompt>>
    }) as typeof recordReviewPrompt)

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')
    const firstAdd = await screen.findByTestId('pitfall-add-review-0')
    fireEvent.click(firstAdd)
    await waitFor(() => expect(recordReviewPromptMock).toHaveBeenCalledTimes(1))
    await waitFor(() => {
      expect(screen.getByTestId('pitfall-review-notice')).toHaveTextContent('已加入复查')
    })

    fireEvent.click(firstAdd)
    await waitFor(() => expect(recordReviewPromptMock).toHaveBeenCalledTimes(2))
    await waitFor(() => {
      expect(screen.getByTestId('pitfall-review-notice')).toHaveTextContent('已有这条记录')
    })

    fireEvent.click(await screen.findByTestId('pitfall-add-review-1'))
    await waitFor(() => expect(recordReviewPromptMock).toHaveBeenCalledTimes(3))
    await waitFor(() => {
      expect(screen.getByTestId('pitfall-review-notice')).toHaveTextContent('已加入复查')
      expect(screen.getByTestId('pitfall-review-notice')).not.toHaveTextContent('失败')
    })

    const calls = recordReviewPromptMock.mock.calls as unknown as Array<
      [string, { body: string; dedupeKey?: string }]
    >
    const keys = calls.map((call) => call[1].dedupeKey)
    expect(keys[0]).toBe(keys[1])
    expect(keys[2]).not.toBe(keys[0])
    expect(keys.every((key) => key && key.length <= 21)).toBe(true)
    expect(calls[0]?.[1].body).toBe(firstText)
    expect(calls[1]?.[1].body).toBe(firstText)
    expect(calls[2]?.[1].body).toBe(secondText)
    expect(calls.every((call) => call[1].dedupeKey === pitfallReviewDedupeKey(call[0], call[1].body))).toBe(true)
    expect(records.size).toBe(2)
    expect([...records.values()]).toEqual([firstText, secondText])
  })

  it('加入复查成功以服务端 applied/already_applied 为准，未确认不算成功 (#942)', async () => {
    const bundle = fixtureBundle()
    bundle.artifactNoteState.note!.bodyMarkdown = '- 相关性不等于因果性'
    getBundleMock.mockResolvedValue(bundle)
    recordReviewPromptMock
      .mockResolvedValueOnce({
        status: 'already_applied',
        prompt: { id: 'prompt-1' },
      } as unknown as Awaited<ReturnType<typeof recordReviewPrompt>>)
      .mockResolvedValueOnce({
        status: 'rejected',
        prompt: { id: 'prompt-2' },
      } as unknown as Awaited<ReturnType<typeof recordReviewPrompt>>)

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')
    const add = await screen.findByTestId('pitfall-add-review-0')

    fireEvent.click(add)
    await waitFor(() => {
      expect(screen.getByTestId('pitfall-review-notice')).toHaveTextContent('已加入复查')
    })
    expect(screen.getByTestId('pitfall-review-notice')).toHaveTextContent('已有这条记录')

    fireEvent.click(add)
    await waitFor(() => {
      expect(screen.getByTestId('pitfall-review-notice')).toHaveTextContent('加入复查失败')
    })
    expect(screen.getByTestId('pitfall-review-notice')).not.toHaveTextContent('已加入复查')
  })

  it('切换线程清空上一个线程的复查提示 (#942)', async () => {
    const first = fixtureBundle()
    first.artifactNoteState.note!.bodyMarkdown = '- 相关性不等于因果性'
    const second = fixtureBundle()
    second.thread = {
      ...second.thread,
      id: 'thread-switch-other',
      title: '另一个课题',
      noteId: 'note-switch-other',
      reviewSessionId: 'review-session-other',
    }
    second.artifactNoteState = {
      status: 'ready',
      note: {
        ...second.artifactNoteState.note!,
        id: 'note-switch-other',
        title: '另一个课题',
        bodyMarkdown: '- 另一个线程的坑点',
      },
    }
    getBundleMock.mockImplementation(async (id: string) =>
      id === second.thread.id ? second : first,
    )
    recordReviewPromptMock.mockResolvedValue({
      status: 'applied',
      prompt: { id: 'prompt-1' },
    } as unknown as Awaited<ReturnType<typeof recordReviewPrompt>>)

    render(
      <MemoryRouter initialEntries={[`/threads/${first.thread.id}`]}>
        <Link to={`/threads/${second.thread.id}`}>切换到另一个线程</Link>
        <Routes>
          <Route path="/threads/:threadId" element={<StudyThreadPage />} />
        </Routes>
      </MemoryRouter>,
    )
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')
    fireEvent.click(await screen.findByTestId('pitfall-add-review-0'))
    await waitFor(() => {
      expect(screen.getByTestId('pitfall-review-notice')).toHaveTextContent('已加入复查')
    })

    fireEvent.click(screen.getByRole('link', { name: '切换到另一个线程' }))
    await screen.findByRole('heading', { name: '另一个课题' })
    await openView('坑点笔记')
    expect(await screen.findByTestId('pitfall-add-review-0')).toBeInTheDocument()
    expect(screen.queryByTestId('pitfall-review-notice')).not.toBeInTheDocument()
  })

  it('「按我的笔记考我」把笔记正文交给教练；无模型配置时只打开面板 (#216 P4)', async () => {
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
      runId: 'run-quiz',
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
      runId: 'run-quiz',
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
    getRunEventsMock.mockResolvedValue({ runId: 'run-quiz', events: [], nextCursor: 1, hasMore: false })

    const bundle = fixtureBundle()
    bundle.artifactNoteState.note!.bodyMarkdown = '- 相关性不等于因果性'
    getBundleMock.mockResolvedValue(bundle)

    render(
      <MemoryRouter initialEntries={['/threads/thread-dc690bdda0044b4ab4e0c9cb0ada34e3']}>
        <TopNav actions={<AgentToggle />} />
        <Routes>
          <Route path="/threads/:threadId" element={<StudyThreadPage />} />
        </Routes>
        <AgentDock />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await openView('坑点笔记')
    fireEvent.click(await screen.findByTestId('pitfall-quiz-me'))

    await waitFor(() => expect(createRunMock).toHaveBeenCalledTimes(1))
    const sent = JSON.stringify(createRunMock.mock.calls[0])
    expect(sent).toContain('相关性不等于因果性')
    expect(sent).toContain('先不要给答案')

    const sentInput = (createRunMock.mock.calls[0]![0] as { input: string }).input
    listMessagesMock.mockResolvedValue({
      conversationId: 'conversation-9b445780b0374f639c082018923a681f',
      messages: [
        {
          id: 'msg-quiz-1',
          seq: 1,
          conversationId: 'conversation-9b445780b0374f639c082018923a681f',
          role: 'user',
          content: sentInput,
          createdAt: '2026-11-25T00:00:00Z',
          refs: [],
        },
      ],
      hasMore: false,
      nextCursor: 1,
    })
    await agentSession.refreshTranscript()
    const userBubble = await screen.findByTestId('agent-message-user')
    expect(userBubble).toHaveTextContent('请根据我刚写的坑点笔记出几道易错题考我')
    expect(userBubble).not.toHaveTextContent('先挑出 3 处')
    expect(userBubble).not.toHaveTextContent('我的笔记正文')
  })

  // #189：三个视图的标签必须反映内容状态，而不只是「当前选中」。
  describe('视图内容状态', () => {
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

    it('每个视图标签显示内容状态词，选中与否仍由 aria-selected 表达', async () => {
      getBundleMock.mockResolvedValue(fixtureBundle())
      getExplanationMock.mockResolvedValue(cachedExplanation())

      renderThread()

      const explainStatus = await screen.findByTestId('workbench-view-status-model')
      await waitFor(() => expect(explainStatus).toHaveTextContent('已就绪'))
      expect(explainStatus).toHaveAttribute('data-state', 'ready')
      expect(viewTab(/讲解/)).toHaveAttribute('aria-describedby', explainStatus.id)

      // 笔记正文非空且已保存
      expect(screen.getByTestId('workbench-view-status-pitfall')).toHaveTextContent('已保存')
      expect(viewTab(/讲解/)).toHaveAttribute('aria-selected', 'true')
      expect(viewTab(/巩固测验/)).toHaveAttribute('aria-selected', 'false')

      // 没打开过视图 2 时不给一个假的「读取中」；无来源线程没有题包，所以打开后也不给
      // 状态词（#303），而不是显示一个永远不会发生的「未生成」。
      expect(screen.queryByTestId('workbench-view-status-quiz')).not.toBeInTheDocument()
      await openView('巩固测验')
      expect(screen.queryByTestId('workbench-view-status-quiz')).not.toBeInTheDocument()
      expect(screen.getByTestId('practice-pack-needs-source')).toBeInTheDocument()
      expect(viewTab(/巩固测验/)).toHaveAttribute('aria-selected', 'true')
    })

    it('切走讲解时取消缓存读取，迟到的 503 不影响下次读取', async () => {
      getBundleMock.mockResolvedValue(fixtureBundle())
      let rejectRead: (error: ModelNotConfiguredError) => void = () => undefined
      getExplanationMock
        .mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectRead = reject }))
        .mockResolvedValue(cachedExplanation())
      renderThread()

      await waitFor(() => expect(getExplanationMock).toHaveBeenCalledTimes(1))
      const signal = getExplanationMock.mock.calls[0][1] as AbortSignal
      await openView('坑点笔记')
      expect(signal.aborted).toBe(true)
      await act(async () => rejectRead(new ModelNotConfiguredError('no_profile')))
      expect(viewTab(/讲解/)).not.toHaveAccessibleDescription('失败')

      await openView('讲解')
      await waitFor(() => expect(screen.getByTestId('workbench-view-status-model')).toHaveTextContent('已就绪'))
    })

    it.each(['坑点笔记', '巩固测验'] as const)('缺模型时显示建模失败，从 %s 的右栏进设置后能恢复', async returnView => {
      const bundle = fixtureBundle()
      const entry = `/threads/${bundle.thread.id}`
      if (returnView === '巩固测验') {
        const source = { documentId: 'doc-1', learningUnitId: 'lu-1', chunkId: null }
        bundle.thread.sourceRef = source
        bundle.sourceState = { status: 'ready', source, detail: null }
      }
      getBundleMock.mockResolvedValue(bundle)
      getExplanationMock.mockRejectedValue(new ModelNotConfiguredError('no_profile'))
      getCapabilityMock.mockResolvedValue({
        runtime_ready: false, profile_ready: false, credential_configured: false, reason: 'no_runtime',
      })

      render(
        <MemoryRouter initialEntries={[entry]}>
          <Routes>
            <Route path="/threads/:threadId" element={<><TopNav actions={<AgentToggle />} /><StudyThreadPage /><AgentDock /></>} />
            <Route path="/settings" element={<Link to={entry}>返回工作台</Link>} />
          </Routes>
        </MemoryRouter>,
      )

      const failure = await screen.findByTestId('explainer-failure')
      expect(failure).toHaveTextContent('讲解需要模型。')
      expect(failure).toHaveTextContent('还没有可用的模型')
      expect(within(failure).getByRole('link', { name: '去设置配置模型' })).toHaveAttribute('href', '/settings?tab=settings-learning')
      expect(screen.getByTestId('workbench-view-status-model')).toHaveTextContent('失败')
      expect(screen.queryByRole('button', { name: '生成本节讲解' })).not.toBeInTheDocument()
      if (returnView === '巩固测验') {
        expect(screen.getByRole('button', { name: '原文对照' })).toBeEnabled()
      } else {
        expect(screen.queryByRole('button', { name: '原文对照' })).not.toBeInTheDocument()
      }
      expect(generateExplanationMock).not.toHaveBeenCalled()

      await openView(returnView)
      fireEvent.click(screen.getByRole('button', { name: '打开教练' }))
      const dock = screen.getByRole('complementary', { name: 'Agent' })
      expect(dock).toHaveTextContent('讲解需要模型。')
      fireEvent.click(within(dock).getByRole('link', { name: '去设置配置模型' }))

      getExplanationMock.mockRejectedValue(new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404))
      getCapabilityMock.mockResolvedValue({
        runtime_ready: true, profile_ready: true, credential_configured: true, reason: null,
      })
      fireEvent.click(await screen.findByRole('link', { name: '返回工作台' }))
      expect(await screen.findByRole('tab', { name: new RegExp(returnView), selected: true })).toBeInTheDocument()
      await waitFor(() => expect(screen.getByTestId('workbench-view-status-model')).toHaveTextContent('未生成'))
      expect(await within(screen.getByRole('complementary', { name: 'Agent' })).findByRole('textbox')).toBeEnabled()
      expect(screen.queryByTestId('agent-explainer-model-unavailable')).not.toBeInTheDocument()
    })

    it('讲解被模型阻塞时，非 no_profile 原因也带「讲解需要模型」前缀而不是工程词', async () => {
      getBundleMock.mockResolvedValue(fixtureBundle())
      getExplanationMock.mockRejectedValue(new ModelNotConfiguredError('no_active_provider'))

      renderThread()

      const failure = await screen.findByTestId('explainer-failure')
      expect(failure).toHaveTextContent('讲解需要模型。')
      expect(failure).toHaveTextContent('已保存多个提供商时不会自动替你选一个')
      expect(failure).not.toHaveTextContent('建模理解')
    })

    it('生成失败后状态词变失败，切走再切回不丢内容、也不重复生成', async () => {
      getBundleMock.mockResolvedValue(fixtureBundle())
      getExplanationMock.mockResolvedValue(cachedExplanation('已有讲解'))
      generateExplanationMock.mockRejectedValueOnce(new Error('请求超时 (15000ms)'))

      renderThread()

      expect(await screen.findByText('已有讲解')).toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: '重新生成' }))

      const failure = await screen.findByTestId('explainer-failure')
      expect(failure).not.toHaveTextContent('15000')
      await waitFor(() => {
        expect(screen.getByTestId('workbench-view-status-model')).toHaveTextContent('失败')
      })

      // 切到坑点笔记再切回来：内容还在，且没有第二次生成（只允许重新读缓存）。
      await openView('坑点笔记')
      await openView('讲解')

      expect(await screen.findByText('已有讲解')).toBeInTheDocument()
      // 重新读到缓存后，上一次的失败条被清掉：失败是瞬时的，不留在界面上误导。
      await waitFor(() => {
        expect(screen.queryByTestId('explainer-failure')).not.toBeInTheDocument()
      })
      expect(generateExplanationMock).toHaveBeenCalledTimes(1)
      expect(getExplanationMock.mock.calls.length).toBeGreaterThanOrEqual(1)
    })

    it('笔记相位从既有 owner 派生：空草稿是未写，笔记缺失是失败', async () => {
      const emptyDraft = fixtureBundle()
      emptyDraft.artifactNoteState.note!.bodyMarkdown = ''
      getBundleMock.mockResolvedValue(emptyDraft)

      const view = renderThread()
      await waitFor(() => {
        expect(screen.getByTestId('workbench-view-status-pitfall')).toHaveTextContent('未写')
      })
      await screen.findByRole('button', { name: '生成本节讲解' })

      view.unmount()
      studyThreadDraftStore.resetForTests()
      paneContentStore.resetForTests()

      const missingNote = fixtureBundle()
      missingNote.artifactNoteState = { status: 'missing', note: null }
      getBundleMock.mockResolvedValue(missingNote)

      renderThread()
      await waitFor(() => {
        expect(screen.getByTestId('workbench-view-status-pitfall')).toHaveTextContent('失败')
      })
      await openView('坑点笔记')
      expect(screen.getByRole('button', { name: '新建并绑定笔记' })).toBeInTheDocument()
      await openView('讲解')
      await screen.findByRole('button', { name: '生成本节讲解' })
    })
  })

  it('从线程列表重开时用线程保存的目标版本，URL 不必带 objective 参数', async () => {
    const bundle = fixtureBundle()
    bundle.thread.objectiveVersionId = 'ov-saved'
    getBundleMock.mockResolvedValue(bundle)

    renderThread()
    await openView('巩固测验')

    await waitFor(() => expect(getObjectiveVersionMock).toHaveBeenCalledWith('ov-saved'))
    await waitFor(() =>
      expect(screen.getByTestId('thread-objective-section')).toHaveAttribute(
        'data-objective-version-id',
        'ov-saved',
      ),
    )
    // 账本读的是同一个版本：续学恢复的是版本身份，不是重新密封。
    expect(getObjectiveEvidenceMock).toHaveBeenCalledWith('ov-saved')
    expect(sealObjectiveMock).not.toHaveBeenCalled()
  })

  it('无资料的线程密封了能力目标后就有题包入口，题包练的是这个目标版本', async () => {
    // #718: a source-free thread practises against its sealed Objective version,
    // so the pack pane must be mounted and read — not replaced by the #303
    // "bind material first" note that pointed the learner away from it.
    const bundle = fixtureBundle()
    bundle.thread.objectiveVersionId = 'ov-saved'
    getBundleMock.mockResolvedValue(bundle)
    const objectivePack = {
      packId: 'practice-pack-objective-1',
      unitId: null,
      objectiveVersionId: 'ov-saved',
      hint: null,
      items: [
        {
          itemId: 'item-objective-1',
          questionId: 'q-objective-1',
          kind: 'single_choice' as const,
          prompt: '函数定义必须同时满足哪一组要求？',
          options: [
            { key: 'A', label: '定义域、对应法则、值域' },
            { key: 'B', label: '只要定义域非空即可' },
          ],
        },
      ],
    }
    getPracticePackMock.mockResolvedValue({
      threadId: bundle.thread.id,
      unitId: null,
      objectiveVersionId: 'ov-saved',
      status: 'ready',
      pack: objectivePack,
      submissions: {},
    })

    renderThread()
    await openView('巩固测验')

    const practicePane = await screen.findByRole('region', { name: '巩固测验' })
    expect(
      await within(practicePane).findByText('函数定义必须同时满足哪一组要求？'),
    ).toBeInTheDocument()
    expect(getPracticePackMock).toHaveBeenCalledWith(
      bundle.thread.id,
      expect.anything(),
    )
    expect(screen.queryByTestId('practice-pack-needs-source')).not.toBeInTheDocument()
    expect(screen.getByTestId('workbench-view-status-quiz')).toBeInTheDocument()
    // 巩固练习优先呈现，自定义自测标准收在巩固练习与挑战下方。
    const objectiveSection = screen.getByTestId('thread-objective-section')
    expect(objectiveSection).toBeInTheDocument()
    expect(
      Boolean(
        practicePane.compareDocumentPosition(objectiveSection) & Node.DOCUMENT_POSITION_FOLLOWING,
      ),
    ).toBe(true)
  })

  it('URL 里显式写的旧版本优先于线程保存的版本', async () => {
    const bundle = fixtureBundle()
    bundle.thread.objectiveVersionId = 'ov-saved'
    getBundleMock.mockResolvedValue(bundle)
    getObjectiveVersionMock.mockImplementation(async (id: string) =>
      objectiveVersionFixture(id),
    )

    renderThread('thread-dc690bdda0044b4ab4e0c9cb0ada34e3', '?objective=ov-explicit')
    await openView('巩固测验')

    await waitFor(() =>
      expect(screen.getByTestId('thread-objective-section')).toHaveAttribute(
        'data-objective-version-id',
        'ov-explicit',
      ),
    )
    expect(getObjectiveVersionMock).toHaveBeenCalledWith('ov-explicit')
    expect(getObjectiveVersionMock).not.toHaveBeenCalledWith('ov-saved')
  })

  it('「换一个能力目标」只清掉本屏选择，线程保存的版本不被改写', async () => {
    const bundle = fixtureBundle()
    bundle.thread.objectiveVersionId = 'ov-saved'
    getBundleMock.mockResolvedValue(bundle)

    renderThread()
    await openView('巩固测验')
    await waitFor(() =>
      expect(screen.getByTestId('thread-objective-section')).toHaveAttribute(
        'data-objective-version-id',
        'ov-saved',
      ),
    )

    fireEvent.click(screen.getByTestId('objective-replace'))

    // 回到空白的密封表单：线程的指针仍然指向 ov-saved，刷新后会再回到它。
    expect(await screen.findByLabelText('你要做什么')).toBeInTheDocument()
    expect(screen.getByTestId('thread-objective-section')).toHaveAttribute(
      'data-objective-version-id',
      '',
    )
    expect(sealObjectiveMock).not.toHaveBeenCalled()
  })

  it('保存岔开疑问时保留主线位置，并显示搁置中的疑问与返回点', async () => {
    const initial = fixtureBundle()
    initial.thread.checkpointSummary = '讲稿已到图 3'
    initial.thread.nextAction = '拿图 3 再讲一次'
    initial.continuityState = {
      mainline: { checkpointSummary: '讲稿已到图 3', nextAction: '拿图 3 再讲一次' },
      activeQuestion: null,
    }
    const checkpoint: StudyThreadCheckpoint = {
      id: 'checkpoint-question-1',
      threadId: initial.thread.id,
      sequence: 1,
      entryKind: 'open_question',
      learnerQuote: 'CDN 为什么先查缓存？',
      source: null,
      evidenceQuote: null,
      checkpointSummary: '讲稿已到图 3',
      nextAction: '拿图 3 再讲一次',
      noteId: null,
      noteRevision: null,
      reviewSessionId: null,
      promptId: null,
      responseId: null,
      createdAt: '2026-12-16T08:00:00+00:00',
    }
    const updated: StudyThreadBundle = {
      ...initial,
      thread: { ...initial.thread, revision: initial.thread.revision + 1 },
      checkpoints: [checkpoint],
      continuityState: {
        mainline: { checkpointSummary: '讲稿已到图 3', nextAction: '拿图 3 再讲一次' },
        activeQuestion: {
          checkpointId: checkpoint.id,
          question: checkpoint.learnerQuote,
          mainlineCheckpointSummary: checkpoint.checkpointSummary,
          mainlineNextAction: checkpoint.nextAction,
          sequence: checkpoint.sequence,
          createdAt: checkpoint.createdAt,
        },
      },
    }
    getBundleMock.mockResolvedValueOnce(initial).mockResolvedValueOnce(updated)
    shelveQuestionMock.mockResolvedValue({
      status: 'applied',
      checkpoint,
      thread: updated.thread,
      continuityState: updated.continuityState!,
    })

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    expect(screen.getByTestId('mainline-position')).toHaveTextContent('拿图 3 再讲一次')

    fireEvent.change(screen.getByTestId('shelve-question-input'), {
      target: { value: 'CDN 为什么先查缓存？' },
    })
    fireEvent.click(screen.getByTestId('shelve-question-submit'))

    await waitFor(() =>
      expect(shelveQuestionMock).toHaveBeenCalledWith(
        initial.thread.id,
        expect.objectContaining({
          expectedThreadRevision: initial.thread.revision,
          question: 'CDN 为什么先查缓存？',
        }),
      ),
    )
    const active = await screen.findByTestId('active-question')
    expect(active).toHaveTextContent('搁置中的疑问：CDN 为什么先查缓存？')
    expect(active).toHaveTextContent('回到主线后继续：拿图 3 再讲一次')
    expect(screen.getByTestId('mainline-position')).toHaveTextContent('拿图 3 再讲一次')
    expect(screen.getByTestId('active-question-return')).toBeInTheDocument()
  })

  it('回到主线后能读到原下一步，且当前没有搁置疑问', async () => {
    const initial = fixtureBundle()
    initial.thread.nextAction = '拿图 3 再讲一次'
    initial.thread.revision = 4
    initial.continuityState = {
      mainline: { checkpointSummary: null, nextAction: '拿图 3 再讲一次' },
      activeQuestion: {
        checkpointId: 'checkpoint-question-1',
        question: 'CDN 为什么先查缓存？',
        mainlineCheckpointSummary: null,
        mainlineNextAction: '拿图 3 再讲一次',
        sequence: 1,
        createdAt: '2026-12-16T08:00:00+00:00',
      },
    }
    const updated: StudyThreadBundle = {
      ...initial,
      thread: { ...initial.thread, revision: 5 },
      continuityState: {
        mainline: { checkpointSummary: null, nextAction: '拿图 3 再讲一次' },
        activeQuestion: null,
      },
    }
    getBundleMock.mockResolvedValueOnce(initial).mockResolvedValueOnce(updated)
    returnToMainlineMock.mockResolvedValue({
      status: 'applied',
      checkpoint: {
        id: 'checkpoint-return-1',
        threadId: initial.thread.id,
        sequence: 2,
        entryKind: 'next_action',
        learnerQuote: null,
        source: null,
        evidenceQuote: null,
        checkpointSummary: null,
        nextAction: '拿图 3 再讲一次',
        noteId: null,
        noteRevision: null,
        reviewSessionId: null,
        promptId: null,
        responseId: null,
        createdAt: '2026-12-16T08:05:00+00:00',
      },
      thread: updated.thread,
      continuityState: updated.continuityState!,
    })

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    fireEvent.click(await screen.findByTestId('active-question-return'))

    await waitFor(() =>
      expect(returnToMainlineMock).toHaveBeenCalledWith(
        initial.thread.id,
        expect.objectContaining({
          expectedThreadRevision: 4,
          nextAction: '拿图 3 再讲一次',
        }),
      ),
    )
    await waitFor(() =>
      expect(screen.queryByTestId('active-question')).not.toBeInTheDocument(),
    )
    expect(screen.getByTestId('mainline-position')).toHaveTextContent('拿图 3 再讲一次')
  })

  it('收尾可以跳过总结，只记下一步且线程仍可继续', async () => {
    const initial = fixtureBundle()
    initial.thread.nextAction = '旧下一步'
    const updated: StudyThreadBundle = {
      ...initial,
      thread: { ...initial.thread, revision: initial.thread.revision + 1, nextAction: '明天复述图 3' },
      continuityState: {
        mainline: { checkpointSummary: null, nextAction: '明天复述图 3' },
        activeQuestion: null,
      },
    }
    getBundleMock.mockResolvedValueOnce(initial).mockResolvedValueOnce(updated)
    wrapUpThreadMock.mockResolvedValue({
      status: 'applied',
      checkpoint: {
        id: 'checkpoint-wrap-1',
        threadId: initial.thread.id,
        sequence: 1,
        entryKind: 'next_action',
        learnerQuote: null,
        source: null,
        evidenceQuote: null,
        checkpointSummary: null,
        nextAction: '明天复述图 3',
        noteId: null,
        noteRevision: null,
        reviewSessionId: null,
        promptId: null,
        responseId: null,
        createdAt: '2026-12-16T08:10:00+00:00',
      },
      thread: updated.thread,
      summarySkipped: true,
      continuityState: updated.continuityState!,
    })

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    fireEvent.change(screen.getByTestId('wrap-up-next-action-input'), {
      target: { value: '明天复述图 3' },
    })
    fireEvent.click(screen.getByTestId('wrap-up-skip-summary'))

    await waitFor(() =>
      expect(wrapUpThreadMock).toHaveBeenCalledWith(
        initial.thread.id,
        expect.objectContaining({
          expectedThreadRevision: initial.thread.revision,
          nextAction: '明天复述图 3',
        }),
      ),
    )
    expect(wrapUpThreadMock.mock.calls[0]?.[1]).not.toHaveProperty('checkpointSummary')
    expect(await screen.findByText(/已跳过总结，只记下下一步/)).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '周五实验报告汇报' })).toBeInTheDocument()
    expect(screen.queryByText('找不到这个学习记录')).not.toBeInTheDocument()
  })

  it('收尾带上可选总结时才发送 checkpointSummary', async () => {
    const initial = fixtureBundle()
    initial.thread.nextAction = '旧下一步'
    const updated: StudyThreadBundle = {
      ...initial,
      thread: {
        ...initial.thread,
        revision: initial.thread.revision + 1,
        checkpointSummary: '收尾总结',
        nextAction: '明天继续',
      },
    }
    getBundleMock.mockResolvedValueOnce(initial).mockResolvedValueOnce(updated)
    wrapUpThreadMock.mockResolvedValue({
      status: 'applied',
      checkpoint: {
        id: 'checkpoint-wrap-2',
        threadId: initial.thread.id,
        sequence: 1,
        entryKind: 'next_action',
        learnerQuote: null,
        source: null,
        evidenceQuote: null,
        checkpointSummary: '收尾总结',
        nextAction: '明天继续',
        noteId: null,
        noteRevision: null,
        reviewSessionId: null,
        promptId: null,
        responseId: null,
        createdAt: '2026-12-16T08:15:00+00:00',
      },
      thread: updated.thread,
      summarySkipped: false,
      continuityState: {
        mainline: { checkpointSummary: '收尾总结', nextAction: '明天继续' },
        activeQuestion: null,
      },
    })

    renderThread()
    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    fireEvent.change(screen.getByTestId('wrap-up-summary-input'), {
      target: { value: '收尾总结' },
    })
    fireEvent.change(screen.getByTestId('wrap-up-next-action-input'), {
      target: { value: '明天继续' },
    })
    fireEvent.click(screen.getByTestId('wrap-up-submit'))

    await waitFor(() =>
      expect(wrapUpThreadMock).toHaveBeenCalledWith(
        initial.thread.id,
        expect.objectContaining({
          expectedThreadRevision: initial.thread.revision,
          nextAction: '明天继续',
          checkpointSummary: '收尾总结',
        }),
      ),
    )
    expect(await screen.findByText(/收尾已记录，下一步已明确/)).toBeInTheDocument()
  })

  it('keeps ?tab=challenge on 2. 巩固测验 even when 3. 坑点笔记 was previously remembered in view store and bridge', async () => {
    const bundle = fixtureBundle()
    bundle.hasPracticePack = true
    let resolveBundle!: (value: StudyThreadBundle) => void
    getBundleMock.mockImplementation(
      () =>
        new Promise<StudyThreadBundle>((resolve) => {
          resolveBundle = resolve
        }),
    )
    getPracticePackMock.mockResolvedValue({
      threadId: bundle.thread.id,
      unitId: null,
      status: 'ready',
      pack: {
        packId: 'pack-p0-2a',
        hint: null,
        items: [
          {
            itemId: 'item-1',
            questionId: 'q-1',
            kind: 'true_false',
            prompt: '复现跳回测验标签页的题目',
            options: [
              { key: 'true', label: '正确' },
              { key: 'false', label: '错误' },
            ],
          },
        ],
      },
      submissions: {},
    })

    // Simulate leaving the thread from 3. 坑点笔记 (both localStorage and bridge remember it).
    workbenchViewStore.setView(bundle.thread.id, 'pitfall')
    threadWorkbenchBridge.switchTab(bundle.thread.id, 'draft')

    renderThread(bundle.thread.id, '?tab=challenge')
    resolveBundle(bundle)

    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    await waitFor(() => expect(viewTab(/巩固测验/)).toHaveAttribute('aria-selected', 'true'))
    expect(viewTab(/坑点笔记/)).toHaveAttribute('aria-selected', 'false')
    expect(await screen.findByText('复现跳回测验标签页的题目')).toBeInTheDocument()
  })

  it('mounts and restores persisted practice pack on return even when explainerState became null after note edits', async () => {
    const bundle = fixtureBundle()
    bundle.explainerState = null
    bundle.hasPracticePack = true
    getBundleMock.mockResolvedValue(bundle)
    getPracticePackMock.mockResolvedValue({
      threadId: bundle.thread.id,
      unitId: null,
      status: 'ready',
      pack: {
        packId: 'pack-restored-4',
        hint: null,
        items: [
          {
            itemId: 'item-1',
            questionId: 'q-1',
            kind: 'true_false',
            prompt: '第 1 题',
            options: [
              { key: 'true', label: '正确' },
              { key: 'false', label: '错误' },
            ],
          },
          {
            itemId: 'item-2',
            questionId: 'q-2',
            kind: 'multiple_choice',
            prompt: '第 2 题多选',
            options: [
              { key: 'A', label: '选项 A' },
              { key: 'B', label: '选项 B' },
            ],
          },
        ],
      },
      submissions: {
        'item-1': {
          status: 'applied',
          itemId: 'item-1',
          questionId: 'q-1',
          unitId: null,
          cardId: null,
          result: 'correct',
          selectedKey: 'true',
          selectedLabel: '正确',
          selectedKeys: ['true'],
          selectedLabels: ['正确'],
          correctKey: 'true',
          correctLabel: '正确',
          correctKeys: ['true'],
          correctLabels: ['正确'],
          correctExplanation: '正确解析',
          answerText: '',
          expectedAnswer: '',
          judged: true,
          hintUsed: false,
          wrongOrHint: false,
          review: null,
        },
      },
    })

    renderThread(bundle.thread.id, '?tab=challenge')

    expect(await screen.findByText('进度：1 / 2 题已作答')).toBeInTheDocument()
    expect(screen.getByText('第 2 题多选')).toBeInTheDocument()
    expect(screen.queryByTestId('practice-pack-needs-source')).not.toBeInTheDocument()
    expect(getPracticePackMock).toHaveBeenCalledWith(bundle.thread.id, expect.any(AbortSignal))
  })


describe('无模型降级：阅读优先、说明限制、恢复不自动生成（#946）', () => {
  const materialSource = {
    documentId: 'doc-1',
    learningUnitId: 'lu-1',
    chunkId: null,
    contentRevisionId: 'rev-1',
  }

  function materialBundle(): StudyThreadBundle {
    const bundle = fixtureBundle()
    bundle.thread.sourceRef = materialSource
    bundle.sourceState = { status: 'ready', source: materialSource, detail: null }
    return bundle
  }

  function cachedExplanation(summary = '已有的本节讲解') {
    return {
      status: 'cached',
      complexity: 'static_card' as const,
      provenance: 'model',
      artifact: {
        artifactId: 'art-946',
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

  it('有资料且明确无模型时：原文是首要动作，配置是次要动作，测验前后都不留重复生成按钮', async () => {
    getBundleMock.mockResolvedValue(materialBundle())
    getExplanationMock.mockRejectedValue(new ModelNotConfiguredError('no_profile'))
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: false,
      credential_configured: false,
      reason: 'no_profile',
    })

    renderThread()

    const guidance = await screen.findByTestId('model-guidance')
    expect(guidance).toHaveAttribute('data-model-reason', 'no_profile')
    expect(guidance).toHaveTextContent('还没有可用的模型')
    const failure = guidance.closest(
      '[data-testid="explainer-failure"], [data-testid="explainer-model-blocked"]',
    )
    expect(failure).not.toBeNull()
    const settings = within(failure as HTMLElement).getByRole('link', { name: '去设置配置模型' })
    expect(settings).toHaveAttribute('href', '/settings?tab=settings-learning')
    expect(settings.className).not.toContain('bg-[var(--primary)]')
    expect(screen.queryByRole('button', { name: '生成本节讲解' })).not.toBeInTheDocument()

    const readSource = screen.getByRole('button', { name: '查看原文对照' })
    expect(readSource.className).toContain('bg-[var(--primary)]')
    expect(generateExplanationMock).not.toHaveBeenCalled()

    await openView('巩固测验')
    const quizPane = await screen.findByRole('region', { name: '巩固测验' })
    expect(
      within(await within(quizPane).findByTestId('practice-model-blocked')).getByTestId(
        'model-guidance',
      ),
    ).toHaveAttribute('data-model-reason', 'no_profile')
    expect(within(quizPane).getByRole('link', { name: '去设置配置模型' })).toHaveAttribute(
      'href',
      '/settings?tab=settings-learning',
    )
    expect(within(quizPane).queryByRole('button', { name: '生成本节练习' })).not.toBeInTheDocument()
    expect(within(quizPane).queryByRole('button', { name: '重试出题' })).not.toBeInTheDocument()
    expect(within(quizPane).queryByTestId('practice-failure')).not.toBeInTheDocument()
    expect(within(quizPane).queryByRole('button', { name: 'AI 出题检验' })).not.toBeInTheDocument()
    expect(within(quizPane).queryByRole('button', { name: '换新情境出题' })).not.toBeInTheDocument()
    expect(within(quizPane).getByRole('button', { name: '手动出题继续' })).toBeEnabled()
    expect(within(quizPane).getByRole('button', { name: '用本单元标准题检验' })).toBeEnabled()
    expect(generatePracticePackMock).not.toHaveBeenCalled()

    const quizReadSource = await within(quizPane).findByRole('button', { name: '查看原文对照' })
    expect(quizReadSource.className).toContain('bg-[var(--primary)]')
    quizReadSource.focus()
    expect(document.activeElement).toBe(quizReadSource)
    fireEvent.click(quizReadSource)
    expect(viewTab(/讲解/)).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('region', { name: '原文对照' })).toBeInTheDocument()
  })

  it('仅凭能力事实就在调用任何生成前说明限制，不靠试调用模型探测', async () => {
    getBundleMock.mockResolvedValue(materialBundle())
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: false,
      credential_configured: false,
      reason: 'no_profile',
    })
    getExplanationMock.mockRejectedValue(
      new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404),
    )

    renderThread()

    const blocked = await screen.findByTestId('explainer-model-blocked')
    expect(within(blocked).getByTestId('model-guidance')).toHaveAttribute(
      'data-model-reason',
      'no_profile',
    )
    expect(screen.queryByRole('button', { name: '生成本节讲解' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '查看原文对照' }).className).toContain(
      'bg-[var(--primary)]',
    )
    expect(generateExplanationMock).not.toHaveBeenCalled()

    await openView('巩固测验')
    const quizPane = await screen.findByRole('region', { name: '巩固测验' })
    expect(
      within(await within(quizPane).findByTestId('practice-model-blocked')).getByTestId(
        'model-guidance',
      ),
    ).toHaveAttribute('data-model-reason', 'no_profile')
    expect(within(quizPane).queryByRole('button', { name: '生成本节练习' })).not.toBeInTheDocument()
    expect(generatePracticePackMock).not.toHaveBeenCalled()
  })

  it('自由线程无资料时不展示原文或章节指引，可记下理解并进入模型设置，只保留本地练习', async () => {
    const initial = fixtureBundle()
    getBundleMock.mockResolvedValue(initial)
    getExplanationMock.mockRejectedValue(new ModelNotConfiguredError('no_active_provider'))
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: 'no_active_provider',
      selectionReady: false,
    })
    startThreadChallengeMock.mockReset()
    const manualChallenge: StudyThreadChallenge = {
      id: 'challenge-free-manual',
      threadId: initial.thread.id,
      reviewSessionId: 'review-session-free-manual',
      promptId: 'prompt-free-manual',
      promptBody: '自由线程无模型时的手动演练题',
      interaction: 'text',
      origin: 'user',
      mode: 'manual',
      state: 'active',
      targetSource: null,
      practiceQuestionId: null,
      practiceChoice: null,
      createdAt: '2026-11-18T04:00:00+00:00',
      updatedAt: '2026-11-18T04:00:00+00:00',
    }
    startThreadChallengeMock.mockResolvedValue({
      status: 'applied',
      challenge: manualChallenge,
      thread: { ...initial.thread, revision: 4 },
    })

    renderThread()

    const failure = await screen.findByTestId('explainer-failure')
    expect(failure).toHaveTextContent('还没有选择 Agent 使用的提供商')
    expect(within(failure).getByRole('link', { name: '去设置选择' })).toHaveAttribute(
      'href',
      '/settings?tab=settings-learning',
    )
    expect(screen.queryByRole('button', { name: '原文对照' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看原文对照' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '去绑定资料' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '生成本节讲解' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '记下我的理解' }))
    expect(viewTab(/坑点笔记/)).toHaveAttribute('aria-selected', 'true')
    const editor = await openNoteEditor()
    fireEvent.change(editor, { target: { value: '自由线程里的理解草稿' } })
    expect(editor.value).toBe('自由线程里的理解草稿')

    await openView('巩固测验')
    const quizPane = await screen.findByRole('region', { name: '巩固测验' })
    expect(within(quizPane).queryByRole('button', { name: '生成本节练习' })).not.toBeInTheDocument()
    expect(within(quizPane).getByTestId('practice-pack-needs-source')).not.toHaveTextContent(
      '生成本节讲解',
    )
    expect(within(quizPane).getByRole('link', { name: '去设置选择' })).toHaveAttribute(
      'href',
      '/settings?tab=settings-learning',
    )
    expect(within(quizPane).queryByRole('button', { name: 'AI 出题检验' })).not.toBeInTheDocument()
    expect(within(quizPane).queryByRole('button', { name: '换新情境出题' })).not.toBeInTheDocument()
    const manualEntry = within(quizPane).getByRole('button', { name: '手动出题继续' })
    expect(manualEntry).toBeEnabled()
    fireEvent.click(manualEntry)
    fireEvent.change(
      within(quizPane).getByLabelText('手动题面（无模型时同样可保存演练记录）'),
      { target: { value: '自由线程无模型时的手动题面' } },
    )
    fireEvent.click(within(quizPane).getByRole('button', { name: '启动手动演练题' }))

    await waitFor(() => expect(startThreadChallengeMock).toHaveBeenCalledTimes(1))
    expect(startThreadChallengeMock).toHaveBeenCalledWith(
      initial.thread.id,
      expect.objectContaining({
        mode: 'manual',
        promptBody: '自由线程无模型时的手动题面',
      }),
    )
    expect(
      startThreadChallengeMock.mock.calls.some(
        ([, body]) => body.mode === 'model' || body.mode === 'new_condition',
      ),
    ).toBe(false)
    expect(generatePracticePackMock).not.toHaveBeenCalled()
  })

  it('已有讲解、已生成题包与笔记在无模型时继续可用，从设置返回只恢复入口不自动生成也不丢稿', async () => {
    const bundle = materialBundle()
    bundle.thread.objectiveVersionId = null
    getBundleMock.mockResolvedValue(bundle)
    getExplanationMock.mockResolvedValue(cachedExplanation())
    getPracticePackMock.mockResolvedValue({
      threadId: bundle.thread.id,
      unitId: 'lu-1',
      status: 'ready',
      pack: {
        packId: 'pack-946',
        hint: null,
        items: [
          {
            itemId: 'item-946',
            questionId: 'q-946',
            kind: 'true_false' as const,
            prompt: '已有题包里的题目仍可打开吗？',
            options: [
              { key: 'A', label: '可以' },
              { key: 'B', label: '不可以' },
            ],
          },
        ],
      },
      submissions: {},
    })
    getCapabilityMock
      .mockResolvedValueOnce({
        runtime_ready: true,
        profile_ready: false,
        credential_configured: false,
        reason: 'no_profile',
      })
      .mockResolvedValue({
        runtime_ready: true,
        profile_ready: true,
        credential_configured: true,
        reason: null,
        selectionReady: true,
      })

    renderThread()

    expect(await screen.findByText('已有的本节讲解')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '记入笔记' })).toBeEnabled()

    await openView('巩固测验')
    const quizPane = await screen.findByRole('region', { name: '巩固测验' })
    expect(await within(quizPane).findByText('已有题包里的题目仍可打开吗？')).toBeInTheDocument()
    expect(await within(quizPane).findByTestId('practice-model-blocked')).toBeInTheDocument()
    expect(within(quizPane).queryByRole('button', { name: '换一组练习' })).not.toBeInTheDocument()

    await openView('坑点笔记')
    const editor = await openNoteEditor()
    fireEvent.change(editor, { target: { value: '设置返回前的理解草稿' } })

    act(() => {
      window.dispatchEvent(new Event('focus'))
    })

    await waitFor(() => expect(getCapabilityMock.mock.calls.length).toBeGreaterThanOrEqual(2))
    await openView('巩固测验')
    const restoredPane = await screen.findByRole('region', { name: '巩固测验' })
    expect(await within(restoredPane).findByRole('button', { name: '换一组练习' })).toBeEnabled()
    expect(within(restoredPane).queryByTestId('practice-model-blocked')).not.toBeInTheDocument()
    expect(within(restoredPane).getByText('已有题包里的题目仍可打开吗？')).toBeInTheDocument()
    expect(generatePracticePackMock).not.toHaveBeenCalled()
    expect(generateExplanationMock).not.toHaveBeenCalled()

    await openView('坑点笔记')
    expect((await openNoteEditor()).value).toBe('设置返回前的理解草稿')
  })

  it('设置返回恢复换组入口后，有未提交草稿仍先确认，取消不发请求也不丢稿（#943 + #946）', async () => {
    const bundle = materialBundle()
    bundle.thread.objectiveVersionId = null
    getBundleMock.mockResolvedValue(bundle)
    getExplanationMock.mockResolvedValue(cachedExplanation())
    getPracticePackMock.mockResolvedValue({
      threadId: bundle.thread.id,
      unitId: 'lu-1',
      status: 'ready',
      pack: {
        packId: 'pack-combo',
        hint: null,
        items: [
          {
            itemId: 'item-combo',
            questionId: 'q-combo',
            kind: 'multiple_choice' as const,
            prompt: '换组确认在设置返回后仍然生效吗？',
            options: [
              { key: 'A', label: '会' },
              { key: 'B', label: '不会' },
            ],
          },
        ],
      },
      submissions: {},
    })
    getCapabilityMock
      .mockResolvedValueOnce({
        runtime_ready: true,
        profile_ready: false,
        credential_configured: false,
        reason: 'no_profile',
      })
      .mockResolvedValue({
        runtime_ready: true,
        profile_ready: true,
        credential_configured: true,
        reason: null,
        selectionReady: true,
      })

    renderThread()

    expect(await screen.findByText('已有的本节讲解')).toBeInTheDocument()
    await openView('巩固测验')
    const quizPane = await screen.findByRole('region', { name: '巩固测验' })
    expect(
      await within(quizPane).findByText('换组确认在设置返回后仍然生效吗？'),
    ).toBeInTheDocument()
    fireEvent.click(within(quizPane).getByRole('button', { name: 'B.不会' }))
    expect(within(quizPane).queryByRole('button', { name: '换一组练习' })).not.toBeInTheDocument()
    expect(generatePracticePackMock).not.toHaveBeenCalled()

    act(() => {
      window.dispatchEvent(new Event('focus'))
    })

    await waitFor(() => expect(getCapabilityMock.mock.calls.length).toBeGreaterThanOrEqual(2))
    const regenerate = await within(quizPane).findByRole('button', { name: '换一组练习' })
    expect(regenerate).toBeEnabled()
    expect(within(quizPane).queryByTestId('practice-model-blocked')).not.toBeInTheDocument()
    expect(generatePracticePackMock).not.toHaveBeenCalled()

    fireEvent.click(regenerate)
    const dialog = await screen.findByTestId('practice-regenerate-confirm')
    expect(dialog).toHaveTextContent(/未提交的草稿/)
    expect(generatePracticePackMock).not.toHaveBeenCalled()
    fireEvent.click(within(dialog).getByRole('button', { name: '取消' }))
    expect(screen.queryByTestId('practice-regenerate-confirm')).not.toBeInTheDocument()
    expect(generatePracticePackMock).not.toHaveBeenCalled()
    expect(within(quizPane).getByRole('button', { name: 'B.不会' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )

    generatePracticePackMock.mockResolvedValue({
      threadId: bundle.thread.id,
      unitId: 'lu-1',
      status: 'ready',
      pack: {
        packId: 'pack-combo-new',
        hint: null,
        items: [
          {
            itemId: 'item-combo-new',
            questionId: 'q-combo-new',
            kind: 'multiple_choice' as const,
            prompt: '新题组题目',
            options: [
              { key: 'A', label: '会' },
              { key: 'B', label: '不会' },
            ],
          },
        ],
      },
    })
    fireEvent.click(within(quizPane).getByRole('button', { name: '换一组练习' }))
    const confirm = await screen.findByTestId('practice-regenerate-confirm')
    fireEvent.click(within(confirm).getByRole('button', { name: '继续换组' }))
    await waitFor(() => expect(generatePracticePackMock).toHaveBeenCalledTimes(1))
    expect(await screen.findByText('新题组题目')).toBeInTheDocument()
  })

  it('从设置返回能力就绪后清掉上一轮模型不可用失败并恢复生成入口，不自动生成', async () => {
    getBundleMock.mockResolvedValue(materialBundle())
    getExplanationMock.mockRejectedValue(new ModelNotConfiguredError('no_profile'))
    getCapabilityMock
      .mockResolvedValueOnce({
        runtime_ready: true,
        profile_ready: false,
        credential_configured: false,
        reason: 'no_profile',
      })
      .mockResolvedValue({
        runtime_ready: true,
        profile_ready: true,
        credential_configured: true,
        reason: null,
        selectionReady: true,
      })

    renderThread()

    const failure = await screen.findByTestId('explainer-failure')
    expect(within(failure).getByTestId('model-guidance')).toHaveAttribute(
      'data-model-reason',
      'no_profile',
    )
    expect(screen.queryByRole('button', { name: '生成本节讲解' })).not.toBeInTheDocument()

    act(() => {
      window.dispatchEvent(new Event('focus'))
    })

    await waitFor(() => expect(getCapabilityMock.mock.calls.length).toBeGreaterThanOrEqual(2))
    expect(await screen.findByRole('button', { name: '生成本节讲解' })).toBeEnabled()
    expect(screen.queryByTestId('model-guidance')).not.toBeInTheDocument()
    expect(generateExplanationMock).not.toHaveBeenCalled()

    await openView('巩固测验')
    const quizPane = await screen.findByRole('region', { name: '巩固测验' })
    expect(await within(quizPane).findByRole('button', { name: '生成本节练习' })).toBeEnabled()
    expect(within(quizPane).queryByTestId('practice-model-blocked')).not.toBeInTheDocument()
    expect(generatePracticePackMock).not.toHaveBeenCalled()
  })

  it('能力读取失败视为未知，不禁用生成入口，也不冒充未配置模型', async () => {
    getBundleMock.mockResolvedValue(materialBundle())
    getCapabilityMock.mockRejectedValue(new Error('capability unavailable'))
    getExplanationMock.mockRejectedValue(
      new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404),
    )

    renderThread()

    const generate = await screen.findByRole('button', { name: '生成本节讲解' })
    expect(generate).toBeEnabled()
    expect(screen.queryByTestId('model-guidance')).not.toBeInTheDocument()
    expect(generateExplanationMock).not.toHaveBeenCalled()
  })

  it('提供商临时连不上不是未配置：能力事实已就绪但连接探测失败时仍保留生成入口', async () => {
    getBundleMock.mockResolvedValue(materialBundle())
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: null,
      selectionReady: true,
      providerConnectivity: {
        status: 'unreachable',
        providerId: 'provider-1',
        providerName: '示例服务商',
        httpStatus: 503,
        message: '无法连接服务商',
      },
    })
    getExplanationMock.mockRejectedValue(
      new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404),
    )

    renderThread()

    expect(await screen.findByRole('button', { name: '生成本节讲解' })).toBeEnabled()
    expect(screen.queryByTestId('model-guidance')).not.toBeInTheDocument()
  })

  it('未配置原因不被合并：缺少 API Key 与未选择提供商分别沿用 ModelGuidance 的文案与动作', async () => {
    getBundleMock.mockResolvedValue(materialBundle())
    getExplanationMock.mockRejectedValue(new ModelNotConfiguredError('no_credential'))
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: false,
      reason: 'no_credential',
    })

    const first = renderThread()
    const failure = await screen.findByTestId('explainer-failure')
    expect(failure).toHaveTextContent('缺少可用的 API Key')
    expect(within(failure).getByTestId('model-guidance')).toHaveAttribute(
      'data-model-reason',
      'no_credential',
    )
    expect(within(failure).getByRole('link', { name: '去设置填 API Key' })).toBeInTheDocument()
    first.unmount()

    paneContentStore.resetForTests()
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: 'no_active_provider',
      selectionReady: false,
    })
    getExplanationMock.mockRejectedValue(new ModelNotConfiguredError('no_active_provider'))
    renderThread()
    const second = await screen.findByTestId('explainer-failure')
    expect(within(second).getByTestId('model-guidance')).toHaveAttribute(
      'data-model-reason',
      'no_active_provider',
    )
    expect(within(second).getByRole('link', { name: '去设置选择' })).toBeInTheDocument()
  })

  it('本机密钥无法读取与缺少 API Key 分开：页面派生 credential_unreadable 并给出重填动作', async () => {
    getBundleMock.mockResolvedValue(materialBundle())
    getExplanationMock.mockRejectedValue(new ModelNotConfiguredError('no_credential'))
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: false,
      reason: 'no_credential',
      selectionReady: true,
      activeProviderId: 'provider-1',
      authStatus: 'credential_unreadable',
      credentialConfigured: true,
      credentialReadable: false,
      authentication_ready: false,
    })

    renderThread()

    const blocked = await screen.findByTestId('explainer-failure')
    const guidance = within(blocked).getByTestId('model-guidance')
    expect(guidance).toHaveAttribute('data-model-reason', 'credential_unreadable')
    expect(guidance).toHaveTextContent('无法读取')
    expect(guidance).not.toHaveTextContent('缺少可用的 API Key')
    expect(within(blocked).getByRole('link', { name: '去设置重新填写 API Key' })).toHaveAttribute(
      'href',
      '/settings?tab=settings-learning',
    )

    await openView('巩固测验')
    const quizPane = await screen.findByRole('region', { name: '巩固测验' })
    const quizGuidance = await within(
      await within(quizPane).findByTestId('practice-model-blocked'),
    ).findByTestId('model-guidance')
    expect(quizGuidance).toHaveAttribute('data-model-reason', 'credential_unreadable')
    expect(within(quizPane).getByRole('link', { name: '去设置重新填写 API Key' })).toBeInTheDocument()
  })
})
})
