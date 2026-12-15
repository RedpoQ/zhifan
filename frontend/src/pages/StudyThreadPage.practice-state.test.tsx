import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { agentSession } from '@/lib/agent/session-store'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'
import {
  getAgentCapability,
  getLearningContext,
  listMessages,
} from '@/lib/clients/agent'
import { getUnitExplanation } from '@/lib/clients/artifacts'
import {
  getObjectiveClaimProfile,
  getObjectiveEvidence,
  getObjectiveVersion,
} from '@/lib/clients/objectives'
import { getReviewSession } from '@/lib/clients/review'
import {
  getPracticePack,
  getStudyThreadBundle,
  listThreadPracticeQuestions,
  type StudyThreadBundle,
} from '@/lib/clients/study-threads'
import { getConfigStatus } from '@/lib/desktop-config-api'
import { getDocuments, getLearningUnitReading, getLearningUnits } from '@/lib/api'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { pitfallCandidateStore } from '@/lib/study-thread/pitfall-candidates'
import { studyThreadDraftStore } from '@/lib/study-thread/draft-persistence'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'
import { workbenchViewStore } from '@/lib/study-thread/workbench-view'
import { workspaceStore } from '@/lib/workspace/workspace-store'
import { StudyThreadPage } from './StudyThreadPage'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    getStudyThreadBundle: vi.fn(),
    listThreadPracticeQuestions: vi.fn(),
    getPracticePack: vi.fn(),
    generatePracticePack: vi.fn(),
    submitPracticePackItem: vi.fn(),
  }
})

vi.mock('@/lib/clients/objectives', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/objectives')>()
  return {
    ...actual,
    getObjectiveVersion: vi.fn(),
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
const getPackMock = vi.mocked(getPracticePack)
const getExplanationMock = vi.mocked(getUnitExplanation)

const THREAD_ID = 'thread-782-no-material'

/**
 * 无资料、无能力目标版本的线程。#782 之前它在所有地方都「不能练习」。
 *
 * `explainerState` 是 #782 新增的 bundle 字段：题包目标与练习入口都从它读同一份
 * 「有没有讲解」。
 */
function noMaterialBundle(options: { explainerReady: boolean }): StudyThreadBundle {
  const bundle: StudyThreadBundle = {
    thread: {
      id: THREAD_ID,
      title: 'DNS 是什么',
      problemStatement: 'DNS 是什么？',
      checkpointSummary: null,
      nextAction: null,
      revision: 2,
      sourceRef: null,
      noteId: null,
      conversationId: null,
      reviewSessionId: null,
      objectiveVersionId: null,
      createdAt: '2026-01-01T00:00:00+00:00',
      updatedAt: '2026-01-01T00:00:00+00:00',
    },
    artifactNoteState: { status: 'missing', note: null },
    sourceState: { status: 'none', source: null, detail: null },
    checkpoints: [],
    activeChallenge: null,
    latestSubmission: null,
    schedule: null,
  }
  bundle.explainerState = options.explainerReady
    ? {
        status: 'ready',
        artifactId: 'art_explainer',
        revision: 1,
        materialScope: 'none',
      }
    : null
  return bundle
}

function renderThread() {
  return render(
    <MemoryRouter initialEntries={[`/threads/${THREAD_ID}?tab=challenge`]}>
      <Routes>
        <Route path="/threads/:threadId" element={<StudyThreadPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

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
  workspaceStore.reset()

  vi.mocked(getAgentCapability).mockResolvedValue({
    runtime_ready: false,
    profile_ready: false,
    credential_configured: false,
    reason: 'no_active_provider',
  })
  vi.mocked(getConfigStatus).mockResolvedValue({
    configured: false,
    provider: null,
    has_api_key: false,
    base_url: null,
    model: null,
    llm_enabled: false,
    state: 'unconfigured',
    last_test_message: null,
  })
  vi.mocked(listMessages).mockResolvedValue({
    conversationId: '',
    messages: [],
    nextCursor: 0,
    hasMore: false,
  })
  vi.mocked(getLearningContext).mockResolvedValue({
    goal: null,
    material: null,
    thread: {
      id: THREAD_ID,
      revision: 2,
      updatedAt: null,
      conversationId: null,
      title: 'DNS 是什么',
      problemStatement: 'DNS 是什么？',
      checkpointSummary: null,
      nextAction: null,
      sourceState: 'unbound',
      source: null,
      noteId: null,
      noteState: 'missing',
      note: null,
      checkpoints: [],
      omittedCheckpoints: 0,
      checkpointLimit: 20,
    },
    stamp: { snapshotAt: '2026-01-01T00:00:00Z' },
  })
  vi.mocked(getDocuments).mockResolvedValue({ documents: [], total: 0 })
  vi.mocked(getLearningUnits).mockResolvedValue({
    documentId: '',
    units: [],
    total: 0,
  })
  vi.mocked(getLearningUnitReading).mockResolvedValue({
    documentId: '',
    documentTitle: '',
    learningUnitId: '',
    unitTitle: '',
    contentRevisionId: 'rev-1',
    status: 'RESOLVED',
    limitations: [],
    blocks: [],
  })
  getExplanationMock.mockRejectedValue(new Error('no explanation cached'))
  vi.mocked(getObjectiveVersion).mockRejectedValue(new Error('no objective'))
  vi.mocked(getObjectiveEvidence).mockRejectedValue(new Error('no objective'))
  vi.mocked(getObjectiveClaimProfile).mockRejectedValue(new Error('no objective'))
  vi.mocked(getReviewSession).mockRejectedValue(new Error('no session'))
  vi.mocked(listThreadPracticeQuestions).mockResolvedValue({
    threadId: THREAD_ID,
    learningUnitId: null,
    sourceStatus: 'none',
    reason: 'thread_has_no_source_unit',
    questions: [],
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('无资料线程的练习入口（#782）', () => {
  it('没有讲解时两侧都不显示待作答，并说明练习要先有能力目标', async () => {
    getBundleMock.mockResolvedValue(noMaterialBundle({ explainerReady: false }))
    getPackMock.mockResolvedValue({
      threadId: THREAD_ID,
      unitId: null,
      status: 'missing',
      pack: null,
      reason: 'thread_has_no_source_unit',
      submissions: {},
    })

    renderThread()

    await screen.findByRole('heading', { name: 'DNS 是什么' })
    // 中央练习区：没有讲解就不挂题包，也不冒充「待作答」。
    expect(await screen.findByTestId('practice-pack-needs-source')).toBeInTheDocument()
    // 右侧教练栏读的是同一份 bundle：没有有效题目就没有题面可显示。
    await waitFor(() =>
      expect(threadWorkbenchBridge.getSnapshot().challengePromptBody).toBeNull(),
    )
    expect(getPackMock).not.toHaveBeenCalled()
  })

  it('有讲解时中央直接进入普通练习，不要求填写或密封能力目标', async () => {
    getBundleMock.mockResolvedValue(noMaterialBundle({ explainerReady: true }))
    getPackMock.mockResolvedValue({
      threadId: THREAD_ID,
      unitId: null,
      status: 'missing',
      pack: null,
      reason: 'not_generated',
      submissions: {},
    })

    renderThread()

    await screen.findByRole('heading', { name: 'DNS 是什么' })
    // 题包窗格挂上了：讲解就是练习上下文，普通练习入口可用（还没有题时给出
    // 「生成本节练习」，而不是让用户先去密封能力目标）。
    expect(
      await screen.findByRole('button', { name: /生成本节练习/ }),
    ).toBeInTheDocument()
    expect(screen.queryByTestId('practice-pack-needs-source')).not.toBeInTheDocument()
    // 右侧教练栏读同一份 bundle：没有题干就没有待作答提示。
    await waitFor(() =>
      expect(threadWorkbenchBridge.getSnapshot().challengePromptBody).toBeNull(),
    )
  })
})
