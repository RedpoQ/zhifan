import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { agentSession } from '@/lib/agent/session-store'
import { getStudyThreadEntryExtras, resetStudyThreadBootstrapForTests } from '@/lib/clients/study-threads'
import { bindEntryReadScope, unbindEntryReadScope } from '@/lib/clients/thread-read-seed'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { studyThreadDraftStore } from '@/lib/study-thread/draft-persistence'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'
import { workbenchViewStore } from '@/lib/study-thread/workbench-view'
import { workspaceStore } from '@/lib/workspace/workspace-store'
import { StudyThreadPage } from './StudyThreadPage'

const THREAD_ID = 'thread-bootstrap-page'
const CONVERSATION_ID = 'conv-bootstrap-page'
const DOCUMENT_ID = 'doc-bootstrap-page'
const UNIT_ID = 'unit-bootstrap-page'
const OBJECTIVE_ID = 'obj-bootstrap-page'
const OBJECTIVE_VERSION_ID = 'ov-bootstrap-page'

const BUNDLE = {
  thread: {
    id: THREAD_ID,
    title: '网络分层',
    problemStatement: '理解网络分层',
    checkpointSummary: '已说明每一层职责',
    nextAction: '继续巩固',
    revision: 3,
    sourceRef: { documentId: DOCUMENT_ID, learningUnitId: UNIT_ID },
    noteId: 'note-bootstrap-page',
    conversationId: CONVERSATION_ID,
    reviewSessionId: null,
    objectiveVersionId: OBJECTIVE_VERSION_ID,
    createdAt: '2026-01-01T00:00:00+00:00',
    updatedAt: '2026-01-01T00:00:00+00:00',
  },
  artifactNoteState: {
    status: 'ready',
    note: {
      id: 'note-bootstrap-page',
      title: '网络分层',
      bodyMarkdown: '每一层只依赖下一层提供的服务。',
      revision: 1,
      deletedAt: null,
      folderId: null,
      createdAt: '2026-01-01T00:00:00+00:00',
      updatedAt: '2026-01-01T00:00:00+00:00',
    },
  },
  sourceState: {
    status: 'ready',
    source: { documentId: DOCUMENT_ID, learningUnitId: UNIT_ID },
    detail: null,
  },
  explainerState: {
    status: 'ready',
    artifactId: 'artifact-explainer',
    revision: 1,
    materialScope: 'material',
  },
  checkpoints: [],
  activeChallenge: null,
  latestSubmission: null,
  schedule: null,
}

const BOOTSTRAP = {
  threadId: THREAD_ID,
  threadRevision: 3,
  bundle: BUNDLE,
}

const EXPLAINER_RESPONSE = {
  status: 'cached',
  complexity: 'static_card',
  provenance: 'model',
  materialScope: 'material',
  artifact: {
    artifactId: 'artifact-explainer',
    kind: 'lesson',
    title: '网络分层',
    rendererKind: 'static_card',
    schemaVersion: 1,
    catalogVersion: 1,
    raw: '',
    document: {
      kind: 'static_card',
      complexity: 'static_card',
      materialScope: 'material',
      title: '网络分层',
      summaryMarkdown: '每一层只依赖下一层提供的服务。',
      steps: [{ label: '分层', text: '网络分层把通信问题拆成若干层。', page: null }],
      fallbackBlocks: [],
      provenance: 'model',
    },
    sources: [{ kind: 'study_thread', id: THREAD_ID }],
    ephemeral: false,
  },
}

const EXTRAS = {
  threadId: THREAD_ID,
  sourceRecovery: {
    threadId: THREAD_ID,
    source: { documentId: DOCUMENT_ID, learningUnitId: UNIT_ID },
    oldReference: { status: 'not_applicable' },
    currentVersion: null,
    candidates: [],
  },
  practicePack: {
    threadId: THREAD_ID,
    unitId: UNIT_ID,
    objectiveVersionId: OBJECTIVE_VERSION_ID,
    status: 'ready',
    pack: {
      packId: 'pack-bootstrap',
      hint: '先回想每一层的职责。',
      items: [
        {
          itemId: 'item-1',
          questionId: 'q-1',
          kind: 'true_false',
          prompt: '每一层只依赖下一层提供的服务。',
          options: [
            { key: 'true', label: '正确' },
            { key: 'false', label: '错误' },
          ],
        },
        {
          itemId: 'item-2',
          questionId: 'q-2',
          kind: 'single_choice',
          prompt: '分层模型让每一层关心什么？',
          options: [
            { key: 'A', label: '自己提供的服务与下一层的接口' },
            { key: 'B', label: '所有层的内部实现' },
          ],
        },
      ],
    },
    reason: null,
    submissions: {},
  },
  practiceQuestions: {
    threadId: THREAD_ID,
    learningUnitId: UNIT_ID,
    sourceStatus: 'ready',
    reason: null,
    questions: [
      {
        questionId: 'q-1',
        stem: '每一层只依赖下一层提供的服务。',
        questionType: 'true_false',
        interactionMode: 'choice',
        options: [
          { key: 'true', text: '正确' },
          { key: 'false', text: '错误' },
        ],
        judgeable: true,
        reason: null,
      },
    ],
  },
  sourceReading: {
    documentId: DOCUMENT_ID,
    documentTitle: '网络资料',
    learningUnitId: UNIT_ID,
    unitTitle: '网络分层',
    contentRevisionId: 'rev-1',
    status: 'RESOLVED',
    limitations: [],
    blocks: [
      {
        id: 'block-1',
        number: 1,
        section: null,
        chunkIds: [],
        locationType: 'logical',
        text: '网络分层把通信问题拆成若干可独立演进的层。',
        sources: [],
      },
    ],
  },
  release: {
    learning_unit_id: UNIT_ID,
    state: 'learning',
    consecutive_independent_passes: 1,
    is_blind_spot: false,
    conditions: {
      in_session_independent_pass: true,
      cross_day_independent_passes: 0,
      required_cross_day_independent_passes: 2,
    },
  },
  objective: {
    versionId: OBJECTIVE_VERSION_ID,
    version: {
      id: OBJECTIVE_VERSION_ID,
      objective_id: OBJECTIVE_ID,
      version_no: 1,
      action_text: '说明网络分层',
      content_text: '能说出每一层的职责',
      condition: {
        appDeliverySourceExposure: 'none_before_submission',
        appDeliveryAssistance: 'none',
      },
      criterion: {
        type: 'retrieval_text_set_v1',
        responseMode: 'text',
        completion: 'all_required',
        requiredElements: [{ id: 'r1', acceptedTexts: ['每一层只依赖下一层提供的服务'] }],
      },
      constructFamily: 'retrieval_access',
      grounding: {
        formatVersion: 1,
        capturedAt: '2026-01-01T00:00:00Z',
        sourceMode: 'material',
        limitations: [],
        sources: [],
      },
      freshness: { overall: 'not_applicable', sources: [] },
      sealedAt: '2026-01-01T00:00:00Z',
      createdAt: '2026-01-01T00:00:00Z',
    },
    evidence: { objectiveVersionId: OBJECTIVE_VERSION_ID, records: [] },
    claimProfile: {
      objectiveVersionId: OBJECTIVE_VERSION_ID,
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
    },
  },
  threads: { threads: [], nextCursor: null },
  workspaceSnapshot: null,
  conversation: null,
  learningContext: { status: 'unavailable', error: { code: null, message: '' } },
}

const LEGACY_READ_SUFFIXES = [
  '/workspace-projection',
  '/source-recovery',
  '/practice-pack',
  '/practice-questions',
  '/reading',
  '/release',
  '/evidence',
  '/claim-profile',
]

function jsonResponse(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={[`/threads/${THREAD_ID}`]}>
      <Routes>
        <Route path="/threads/:threadId" element={<StudyThreadPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('StudyThreadPage bootstrap read path', () => {
  const requests: string[] = []
  let capability: Promise<Response> | undefined
  let bootstrapBody: unknown = BOOTSTRAP
  let extrasBody: unknown = EXTRAS

  beforeEach(() => {
    requests.length = 0
    capability = undefined
    bootstrapBody = BOOTSTRAP
    extrasBody = EXTRAS
    localStorage.clear()
    resetChromeLayout()
    resetStudyThreadBootstrapForTests()
    studyThreadDraftStore.resetForTests()
    paneContentStore.resetForTests()
    threadWorkbenchBridge.resetForTests()
    workbenchViewStore.resetForTests()
    agentSession.reset()
    workspaceStore.reset()

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(String(input))
        const path = `${url.pathname}${url.search}`
        requests.push(path)
        if (url.pathname === `/api/study-threads/${THREAD_ID}/bootstrap`) {
          return jsonResponse(bootstrapBody)
        }
        if (url.pathname === `/api/study-threads/${THREAD_ID}/entry-extras`) {
          return jsonResponse(extrasBody)
        }
        if (url.pathname === '/api/agent/capability') {
          if (capability) return capability
          return jsonResponse({
            runtime_ready: true,
            profile_ready: true,
            credential_configured: true,
            reason: null,
            selectionReady: true,
          })
        }
        if (url.pathname === '/api/desktop/config/status') {
          return jsonResponse({
            configured: false,
            provider: null,
            has_api_key: false,
            base_url: null,
            model: null,
            llm_enabled: false,
            state: 'unconfigured',
            last_test_message: null,
          })
        }
        if (url.pathname.endsWith('/messages')) {
          return jsonResponse({
            conversationId: CONVERSATION_ID,
            messages: [],
            nextCursor: 0,
            hasMore: false,
          })
        }
        if (url.pathname.endsWith('/artifacts')) {
          return jsonResponse({ conversationId: CONVERSATION_ID, artifacts: [] })
        }
        if (url.pathname === '/api/agent/learning-context') {
          return jsonResponse({
            goal: null,
            material: null,
            thread: {
              id: THREAD_ID,
              revision: 3,
              updatedAt: null,
              conversationId: CONVERSATION_ID,
              title: '网络分层',
              problemStatement: '理解网络分层',
              checkpointSummary: '已说明每一层职责',
              nextAction: '继续巩固',
              sourceState: 'ready',
              source: { documentId: DOCUMENT_ID, learningUnitId: UNIT_ID },
              noteId: 'note-bootstrap-page',
              noteState: 'ready',
              note: null,
              checkpoints: [],
              omittedCheckpoints: 0,
              checkpointLimit: 20,
            },
            stamp: { snapshotAt: '2026-01-01T00:00:00Z' },
          })
        }
        if (url.pathname === '/api/artifacts/explainers') {
          // The explainer is read by the pane that renders it (#1226), so this
          // mock answers it the way the endpoint does for a cached explanation.
          return jsonResponse(EXPLAINER_RESPONSE)
        }
        return jsonResponse({})
      }),
    )
  })

  afterEach(() => {
    unbindEntryReadScope()
    vi.unstubAllGlobals()
  })

  it('keeps the checked miss when capability arrives after the thread', async () => {
    let resolve!: (response: Response) => void
    capability = new Promise((done) => { resolve = done })
    bindEntryReadScope({
      threadId: THREAD_ID,
      threadLimit: 20,
      deferUntilPaint: true,
      ensureExtras: () => getStudyThreadEntryExtras(THREAD_ID),
    })
    bootstrapBody = {
      ...BOOTSTRAP,
      bundle: { ...BUNDLE, explainerState: null },
      explainerMiss: {
        status: 'model_unavailable',
        error: { code: 'MODEL_NOT_CONFIGURED', reason: 'no_profile', message: '还没有可用的模型' },
      },
    }
    renderPage()
    await screen.findByTestId('release-badge')
    await act(async () => {
      resolve(jsonResponse({
        runtime_ready: false, profile_ready: false, credential_configured: false,
        authentication_ready: false, reason: 'no_runtime',
      }))
      await capability
    })
    await waitFor(() => {
      expect(screen.getByTestId('model-guidance')).toHaveAttribute('data-model-reason', 'no_profile')
    })
    expect(requests.some((path) => path.startsWith('/api/artifacts/explainers'))).toBe(false)
    expect(requests.filter((path) => path.includes('/entry-extras'))).toHaveLength(1)
  })

  it('reads the latest revision when reopening after another window edited the thread', async () => {
    const first = renderPage()
    await screen.findByTestId('release-badge')
    first.unmount()
    bootstrapBody = {
      ...BOOTSTRAP,
      threadRevision: 4,
      bundle: { ...BUNDLE, thread: { ...BUNDLE.thread, revision: 4 } },
    }
    renderPage()
    await waitFor(() => expect(document.querySelector('h1[data-thread-revision]')).toHaveAttribute('data-thread-revision', '4'))
    await waitFor(() => expect(requests.filter(path => path.includes('/entry-extras'))).toHaveLength(2))
  })

  it('opens every workbench view from the lightweight entry reads without legacy reads', async () => {
    renderPage()
    await screen.findByTestId('release-badge')

    fireEvent.click(await screen.findByRole('button', { name: '原文对照' }))
    await screen.findAllByText(/网络分层把通信问题/)
    for (const tab of ['巩固测验', '坑点笔记']) {
      fireEvent.click(await screen.findByRole('tab', { name: new RegExp(tab) }))
    }
    await waitFor(() => {
      expect(requests.filter((path) => path.includes('/bootstrap'))).toHaveLength(1)
      expect(requests.filter((path) => path.includes('/entry-extras'))).toHaveLength(1)
    })

    const legacy = requests.filter((path) =>
      LEGACY_READ_SUFFIXES.some((suffix) => path.includes(suffix)),
    )
    expect(legacy).toEqual([])
    expect(requests.filter((path) => path === `/api/study-threads/${THREAD_ID}`)).toEqual([])
  })

  it('seeds the sealed objective from the auxiliary read without rereading objective endpoints', async () => {
    bootstrapBody = {
      ...BOOTSTRAP,
      bundle: {
        ...BUNDLE,
        thread: {
          ...BUNDLE.thread,
          sourceRef: null,
          objectiveVersionId: OBJECTIVE_VERSION_ID,
        },
        sourceState: { status: 'none', source: null, detail: null },
        explainerState: null,
      },
    }
    extrasBody = {
      ...EXTRAS,
      sourceRecovery: {
        ...EXTRAS.sourceRecovery,
        source: null,
      },
      practicePack: {
        ...EXTRAS.practicePack,
        unitId: null,
        status: 'missing',
        pack: null,
        reason: 'thread_has_no_source_unit',
      },
      practiceQuestions: {
        ...EXTRAS.practiceQuestions,
        learningUnitId: null,
        sourceStatus: 'none',
        reason: 'thread_has_no_source_unit',
        questions: [],
      },
      sourceReading: null,
      release: null,
    }

    renderPage()
    await screen.findByTestId('workbench-view-quiz')
    fireEvent.click(await screen.findByRole('tab', { name: /巩固测验/ }))
    await waitFor(() => {
      expect(screen.getByTestId('thread-objective-section')).toHaveTextContent('能说出每一层的职责')
    })
    await waitFor(() => {
      expect(requests.filter((path) => path.includes('/bootstrap'))).toHaveLength(1)
      expect(requests.filter((path) => path.includes('/entry-extras'))).toHaveLength(1)
    })
    expect(
      requests.filter(
        (path) =>
          path.startsWith('/api/objectives/') ||
          path.includes('/workspace-projection') ||
          path.includes('/source-recovery') ||
          path.includes('/practice-pack') ||
          path.includes('/practice-questions') ||
          path.includes('/reading') ||
          path.includes('/release'),
      ),
    ).toEqual([])
  })
})
