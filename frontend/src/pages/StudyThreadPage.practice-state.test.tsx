import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { agentSession } from '@/lib/agent/session-store'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'
import {
  getAgentCapability,
  getLearningContext,
  listMessages,
} from '@/lib/clients/agent'
import { getUnitExplanation, type UnitExplainerResponse } from '@/lib/clients/artifacts'
import { runExplainerGeneration } from '@/lib/study-thread/explainer-generation'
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
  submitPracticePackItem,
  type StudyThreadBundle,
  type PracticePackReadResponse,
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

/** 生成的讲解响应：#782 的无资料模式，交互 HTML 正文。 */
function generatedExplainerResponse(summary: string): UnitExplainerResponse {
  return {
    status: 'generated',
    complexity: 'interactive',
    provenance: 'model',
    materialScope: 'none',
    artifact: {
      artifactId: 'art_generated_782',
      kind: 'lesson',
      title: '本节精讲',
      rendererKind: 'interactive_html',
      schemaVersion: 1,
      catalogVersion: 1,
      raw: '',
      document: {
        kind: 'interactive_html',
        complexity: 'interactive',
        materialScope: 'none',
        title: '本节精讲',
        summaryMarkdown: summary,
        html: '<!doctype html><html><body><p>dns</p></body></html>',
        fallbackBlocks: [],
        provenance: 'model',
      },
      sources: [],
      ephemeral: false,
      revision: 1,
      runId: null,
      createdAt: '2026-01-01T00:00:00+00:00',
      updatedAt: '2026-01-01T00:00:00+00:00',
    },
  } as UnitExplainerResponse
}

function renderThread(tab: 'explainer' | 'challenge' = 'challenge', extraQuery = '') {
  return render(
    <MemoryRouter initialEntries={[`/threads/${THREAD_ID}?tab=${tab}${extraQuery}`]}>
      <Routes>
        <Route path="/threads/:threadId" element={<StudyThreadPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  getBundleMock.mockReset()
  vi.mocked(runExplainerGeneration).mockReset()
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
    runtime_ready: true,
    profile_ready: true,
    credential_configured: true,
    reason: null,
    selectionReady: true,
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

  it('生成讲解后刷新 bundle，不重挂载切到巩固测验就能进入普通练习', async () => {
    let generated = false
    // 第一次读取（挂载）没有讲解；生成成功后重读才带上 explainerState。
    getBundleMock.mockImplementation(async () =>
      noMaterialBundle({ explainerReady: generated }),
    )
    vi.mocked(runExplainerGeneration).mockImplementation(async () => {
      generated = true
      return generatedExplainerResponse('新生成的讲解')
    })
    getPackMock.mockResolvedValue({
      threadId: THREAD_ID,
      unitId: null,
      status: 'missing',
      pack: null,
      reason: 'not_generated',
      submissions: {},
    })

    renderThread('explainer')

    const generate = await screen.findByRole('button', { name: '生成本节讲解' })
    const bundleReadsBefore = getBundleMock.mock.calls.length
    fireEvent.click(generate)

    expect(await screen.findByText('新生成的讲解')).toBeInTheDocument()
    // 生成成功后页面重读 bundle：explainerState 才会从空变成 ready。
    await waitFor(() =>
      expect(getBundleMock.mock.calls.length).toBeGreaterThan(bundleReadsBefore),
    )

    // 不重挂载，直接切「巩固测验」：题包窗格挂上，不再提示要去能力目标。
    fireEvent.click(screen.getByTestId('workbench-view-quiz'))
    expect(
      await screen.findByRole('button', { name: /生成本节练习/ }),
    ).toBeInTheDocument()
    expect(screen.queryByTestId('practice-pack-needs-source')).not.toBeInTheDocument()
  })

  it('生成后刷新 bundle 失败，不抹掉已生成的讲解', async () => {
    let bundleReads = 0
    getBundleMock.mockImplementation(async () => {
      bundleReads += 1
      if (bundleReads > 1) throw new Error('刷新线程失败')
      return noMaterialBundle({ explainerReady: false })
    })
    vi.mocked(runExplainerGeneration).mockResolvedValue(
      generatedExplainerResponse('新生成的讲解'),
    )

    renderThread('explainer')

    const generate = await screen.findByRole('button', { name: '生成本节讲解' })
    fireEvent.click(generate)

    // 刷新确实发生了并且失败了：不落入 failExplainer，状态仍是已就绪。
    await waitFor(() => expect(bundleReads).toBeGreaterThan(1))
    await waitFor(() => {
      const explain = paneContentStore.read(THREAD_ID).explain
      expect(explain.phase).toBe('ready')
      expect(explain.failure).toBeNull()
      expect(explain.explainer?.artifact.document.summaryMarkdown).toBe('新生成的讲解')
    })
  })
  it('刷新页面后恢复练习未提交草稿，且不重放提交请求', async () => {
    getBundleMock.mockResolvedValue(noMaterialBundle({ explainerReady: true }))
    const practicePack = {
      packId: 'pack-page-943',
      hint: null,
      items: [
        {
          itemId: 'item-mc',
          questionId: 'q-mc',
          kind: 'multiple_choice' as const,
          prompt: '页面级多选题干',
          options: [
            { key: 'A', label: '甲先于乙' },
            { key: 'B', label: '乙影响甲' },
          ],
        },
        {
          itemId: 'item-sa',
          questionId: 'q-sa',
          kind: 'short_answer' as const,
          prompt: '页面级简答题干',
          options: [],
        },
      ],
    }
    getPackMock.mockResolvedValue({
      threadId: THREAD_ID,
      unitId: null,
      status: 'ready',
      pack: practicePack,
      submissions: {},
    })

    const first = renderThread('challenge')
    await screen.findByText('页面级多选题干')
    fireEvent.click(screen.getByRole('button', { name: /甲先于乙/ }))
    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    fireEvent.change(await screen.findByTestId('practice-answer-text-item-sa'), {
      target: { value: '页面刷新前的简答草稿' },
    })
    const stored: Record<string, string> = {}
    for (let index = 0; index < window.localStorage.length; index += 1) {
      const key = window.localStorage.key(index)
      if (key && key.includes('practice-draft')) {
        stored[key] = window.localStorage.getItem(key) ?? ''
      }
    }
    expect(Object.keys(stored).length).toBeGreaterThan(0)

    first.unmount()
    paneContentStore.resetForTests()
    for (const [key, value] of Object.entries(stored)) {
      window.localStorage.setItem(key, value)
    }

    renderThread('challenge')
    await screen.findByText('页面级多选题干')
    expect(screen.getByRole('button', { name: /甲先于乙/ })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（未作答）' }))
    expect(await screen.findByTestId('practice-answer-text-item-sa')).toHaveValue(
      '页面刷新前的简答草稿',
    )
    expect(vi.mocked(submitPracticePackItem)).not.toHaveBeenCalled()
  })

})


describe('已完成题包小结与视图接线（#948）', () => {
  function completedPack() {
    return {
      packId: 'pack-page-summary',
      hint: null,
      items: [
        {
          itemId: 'item-1',
          questionId: 'q-1',
          kind: 'true_false' as const,
          prompt: '页面小结第 1 题',
          options: [
            { key: 'A', label: '能' },
            { key: 'B', label: '不能' },
          ],
        },
        {
          itemId: 'item-2',
          questionId: 'q-2',
          kind: 'single_choice' as const,
          prompt: '页面小结第 2 题',
          options: [
            { key: 'A', label: '说法甲' },
            { key: 'B', label: '说法乙' },
          ],
        },
      ],
    }
  }

  function completedSubmission(itemId: string, questionId: string) {
    return {
      status: 'applied',
      itemId,
      questionId,
      unitId: null,
      cardId: null,
      result: 'correct',
      selectedKey: 'B',
      selectedLabel: '不能',
      selectedKeys: ['B'],
      selectedLabels: ['不能'],
      correctKey: 'B',
      correctLabel: '不能',
      correctKeys: ['B'],
      correctLabels: ['不能'],
      correctExplanation: '相关不等于因果。',
      answerText: '',
      expectedAnswer: '',
      judged: true,
      hintUsed: false,
      wrongOrHint: false,
      review: null,
    }
  }

  function completedResponse() {
    return {
      threadId: THREAD_ID,
      unitId: null,
      status: 'ready',
      pack: completedPack(),
      submissions: {
        'item-1': completedSubmission('item-1', 'q-1'),
        'item-2': completedSubmission('item-2', 'q-2'),
      },
    }
  }

  it('刷新已完成题包仍直接显示小结，查看笔记与继续学习接到现有视图切换', async () => {
    getBundleMock.mockResolvedValue(noMaterialBundle({ explainerReady: true }))
    getPackMock.mockResolvedValue(completedResponse())

    const first = renderThread('challenge')
    const summary = await screen.findByTestId('practice-summary')
    expect(summary).toHaveTextContent('客观题答对 2 道')
    expect(summary).toHaveTextContent('共 2 道')
    expect(summary).not.toHaveTextContent(/100%/)

    fireEvent.click(within(summary).getByRole('button', { name: '查看笔记' }))
    expect(screen.getByTestId('workbench-view-pitfall')).toHaveAttribute('aria-selected', 'true')

    fireEvent.click(screen.getByTestId('workbench-view-quiz'))
    const summaryAgain = await screen.findByTestId('practice-summary')
    fireEvent.click(within(summaryAgain).getByRole('button', { name: '继续学习' }))
    expect(screen.getByTestId('workbench-view-model')).toHaveAttribute('aria-selected', 'true')

    first.unmount()
    paneContentStore.resetForTests()
    renderThread('challenge')
    expect(await screen.findByTestId('practice-summary')).toHaveTextContent(
      '客观题答对 2 道',
    )
  })
})


describe('首页直达下一题与小结深链（#949）', () => {
  function fourItemPack() {
    return {
      packId: 'pack-page-949',
      hint: null,
      items: [
        {
          itemId: 'item-1',
          questionId: 'q-1',
          kind: 'true_false' as const,
          prompt: '第 1 题：相关能否直接推出因果？',
          options: [
            { key: 'A', label: '能' },
            { key: 'B', label: '不能' },
          ],
        },
        {
          itemId: 'item-2',
          questionId: 'q-2',
          kind: 'single_choice' as const,
          prompt: '第 2 题：哪种说法更稳妥？',
          options: [
            { key: 'A', label: '说法甲' },
            { key: 'B', label: '说法乙' },
          ],
        },
        {
          itemId: 'item-3',
          questionId: 'q-3',
          kind: 'multiple_choice' as const,
          prompt: '第 3 题：哪些有原文依据？',
          options: [
            { key: 'A', label: '依据一' },
            { key: 'B', label: '依据二' },
          ],
        },
        {
          itemId: 'item-4',
          questionId: 'q-4',
          kind: 'short_answer' as const,
          prompt: '第 4 题：用自己的话说明理由。',
          options: [],
        },
      ],
    }
  }

  function submissionOf(itemId: string) {
    return {
      status: 'applied',
      itemId,
      questionId: `q-${itemId}`,
      unitId: null,
      cardId: null,
      result: 'correct',
      selectedKey: 'A',
      selectedLabel: '说法甲',
      selectedKeys: ['A'],
      selectedLabels: ['说法甲'],
      correctKey: 'A',
      correctLabel: '说法甲',
      correctKeys: ['A'],
      correctLabels: ['说法甲'],
      correctExplanation: '解释。',
      answerText: '',
      expectedAnswer: '',
      judged: true,
      hintUsed: false,
      wrongOrHint: false,
      review: null,
    }
  }

  it('深链按真正未提交的 itemId 落在第 2 题并聚焦，不按已答数加一推算', async () => {
    getBundleMock.mockResolvedValue(noMaterialBundle({ explainerReady: true }))
    getPackMock.mockResolvedValue({
      threadId: THREAD_ID,
      unitId: null,
      status: 'ready',
      pack: fourItemPack(),
      submissions: {
        'item-1': submissionOf('item-1'),
        'item-3': submissionOf('item-3'),
      },
    })

    renderThread('challenge', '&item=item-2')

    const active = await screen.findByTestId('practice-active-item')
    await waitFor(() => expect(active).toHaveFocus())
    expect(active).toHaveTextContent('第 2 题：哪种说法更稳妥？')
    expect(screen.getByText('进度：2 / 4 题已作答')).toBeInTheDocument()
  })

  it('深链 itemId 优先尊重指定的真正题目，不被默认的第一道未答题覆盖', async () => {
    getBundleMock.mockResolvedValue(noMaterialBundle({ explainerReady: true }))
    getPackMock.mockResolvedValue({
      threadId: THREAD_ID,
      unitId: null,
      status: 'ready',
      pack: fourItemPack(),
      submissions: {
        'item-1': submissionOf('item-1'),
        'item-3': submissionOf('item-3'),
      },
    })

    renderThread('challenge', '&item=item-4')

    const active = await screen.findByTestId('practice-active-item')
    await waitFor(() => expect(active).toHaveFocus())
    expect(active).toHaveTextContent('第 4 题：用自己的话说明理由。')
  })

  it('深链 summary=1 在全部作答时聚焦小结，不默认聚焦第 1 题', async () => {
    getBundleMock.mockResolvedValue(noMaterialBundle({ explainerReady: true }))
    getPackMock.mockResolvedValue({
      threadId: THREAD_ID,
      unitId: null,
      status: 'ready',
      pack: fourItemPack(),
      submissions: {
        'item-1': submissionOf('item-1'),
        'item-2': submissionOf('item-2'),
        'item-3': submissionOf('item-3'),
        'item-4': submissionOf('item-4'),
      },
    })

    renderThread('challenge', '&summary=1')

    const summary = await screen.findByTestId('practice-summary')
    await waitFor(() => expect(summary).toHaveFocus())
    expect(summary).toHaveTextContent('共 4 道')
    expect(summary).not.toHaveTextContent(/掌握|100%/)
    expect(screen.getByTestId('practice-active-item')).not.toHaveFocus()
  })

  it('切换深链参数只改变视图与定位，不重读整份 bundle（R-11）', async () => {
    getBundleMock.mockResolvedValue(noMaterialBundle({ explainerReady: true }))
    getPackMock.mockResolvedValue({
      threadId: THREAD_ID,
      unitId: null,
      status: 'ready',
      pack: fourItemPack(),
      submissions: {
        'item-3': submissionOf('item-3'),
      },
    })

    render(
      <MemoryRouter initialEntries={[`/threads/${THREAD_ID}?tab=challenge`]}>
        <Link to="?tab=challenge&item=item-2">深链到下一题</Link>
        <Routes>
          <Route path="/threads/:threadId" element={<StudyThreadPage />} />
        </Routes>
      </MemoryRouter>,
    )
    await screen.findByText('第 1 题：相关能否直接推出因果？')
    expect(getBundleMock).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('link', { name: '深链到下一题' }))

    const active = await screen.findByTestId('practice-active-item')
    await waitFor(() => expect(active).toHaveTextContent('第 2 题：哪种说法更稳妥？'))
    expect(active).toHaveFocus()
    expect(getBundleMock).toHaveBeenCalledTimes(1)
    expect(getPackMock).toHaveBeenCalledTimes(1)
  })

  it('?tab=challenge 既有深链仍直接打开巩固测验视图', async () => {
    getBundleMock.mockResolvedValue(noMaterialBundle({ explainerReady: true }))
    getPackMock.mockResolvedValue({
      threadId: THREAD_ID,
      unitId: null,
      status: 'ready',
      pack: fourItemPack(),
      submissions: {},
    })

    renderThread('challenge')

    await screen.findByText('第 1 题：相关能否直接推出因果？')
    expect(screen.getByTestId('workbench-view-quiz')).toHaveAttribute('aria-selected', 'true')
    expect(getBundleMock).toHaveBeenCalledTimes(1)
    expect(getBundleMock.mock.calls[0]?.[0]).toBe(THREAD_ID)
  })

  it('明确非 quiz 的 ?tab= 时 summary=1 不抢焦点也不进入测验视图', async () => {
    getBundleMock.mockResolvedValue(noMaterialBundle({ explainerReady: false }))
    getPackMock.mockResolvedValue({
      threadId: THREAD_ID,
      unitId: null,
      status: 'ready',
      pack: fourItemPack(),
      submissions: {
        'item-1': submissionOf('item-1'),
        'item-2': submissionOf('item-2'),
        'item-3': submissionOf('item-3'),
        'item-4': submissionOf('item-4'),
      },
    })

    renderThread('explainer', '&summary=1')

    await waitFor(() =>
      expect(screen.getByTestId('workbench-view-body')).toHaveAttribute('data-view', 'model'),
    )
    expect(screen.queryByTestId('practice-summary')).toBeNull()
    expect(screen.queryByTestId('practice-active-item')).toBeNull()
    expect(document.activeElement).not.toBe(screen.queryByTestId('practice-summary'))
  })

  it('读取完成前切到其它标签后，新数据到达与切回都不抢焦点', async () => {
    let resolveRead!: (value: PracticePackReadResponse) => void
    const pending = new Promise<PracticePackReadResponse>((resolve) => {
      resolveRead = resolve
    })
    getBundleMock.mockResolvedValue(noMaterialBundle({ explainerReady: true }))
    getPackMock.mockReturnValue(pending)

    renderThread('challenge', '&summary=1')
    await waitFor(() => expect(getPackMock).toHaveBeenCalledTimes(1))

    fireEvent.click(screen.getByTestId('workbench-view-pitfall'))
    await waitFor(() =>
      expect(screen.getByTestId('workbench-view-body')).toHaveAttribute('data-view', 'pitfall'),
    )

    await act(async () => {
      resolveRead({
        threadId: THREAD_ID,
        unitId: null,
        status: 'ready',
        pack: fourItemPack(),
        submissions: {
          'item-1': submissionOf('item-1'),
          'item-2': submissionOf('item-2'),
          'item-3': submissionOf('item-3'),
          'item-4': submissionOf('item-4'),
        },
      })
    })

    expect(screen.queryByTestId('practice-summary')).toBeNull()

    fireEvent.click(screen.getByTestId('workbench-view-quiz'))
    const summary = await screen.findByTestId('practice-summary')
    expect(summary).not.toHaveFocus()
    expect(screen.getByTestId('practice-active-item')).not.toHaveFocus()
    expect(getPackMock).toHaveBeenCalledTimes(2)
  })
})
