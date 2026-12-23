import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { LessonTabContent } from './LessonTabContent'
import { getDocuments, getLearningUnits } from '@/lib/api'
import { getUnitExplanation } from '@/lib/clients/artifacts'
import { getAgentCapability, listConversationArtifacts } from '@/lib/clients/agent'
import { resumeExplainerGeneration } from '@/lib/study-thread/explainer-generation'
import {
  getStudyThreadBundle,
  updateStudyThread,
  type StudyThreadBundle,
} from '@/lib/clients/study-threads'
import { studyThreadDraftStore } from '@/lib/study-thread/draft-persistence'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return { ...actual, getDocuments: vi.fn(), getLearningUnits: vi.fn() }
})

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return { ...actual, getStudyThreadBundle: vi.fn(), updateStudyThread: vi.fn() }
})

vi.mock('@/lib/study-thread/explainer-generation', async (importOriginal) => {
  const actual =
    await importOriginal<typeof import('@/lib/study-thread/explainer-generation')>()
  return { ...actual, resumeExplainerGeneration: vi.fn() }
})

vi.mock('@/lib/clients/artifacts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/artifacts')>()
  return { ...actual, getUnitExplanation: vi.fn() }
})

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return { ...actual, listConversationArtifacts: vi.fn(), getAgentCapability: vi.fn() }
})

vi.mock('@/lib/desktop-config-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/desktop-config-api')>()
  return { ...actual, getConfigStatus: vi.fn().mockResolvedValue(null) }
})

const getBundleMock = vi.mocked(getStudyThreadBundle)
const resumeGenerationMock = vi.mocked(resumeExplainerGeneration)
const updateThreadMock = vi.mocked(updateStudyThread)
const getDocumentsMock = vi.mocked(getDocuments)
const getLearningUnitsMock = vi.mocked(getLearningUnits)
const getExplanationMock = vi.mocked(getUnitExplanation)
const listArtifactsMock = vi.mocked(listConversationArtifacts)
const getCapabilityMock = vi.mocked(getAgentCapability)

function makeBundle(noteReady: boolean): StudyThreadBundle {
  return {
    thread: {
      id: 'thread-lesson-tab-1',
      title: '工作区讲解标签测试',
      problemStatement: '验证笔记未就绪时不假报已写入',
      checkpointSummary: null,
      nextAction: null,
      revision: 1,
      sourceRef: null,
      noteId: noteReady ? 'note-tab-1' : null,
      conversationId: 'conv-tab-1',
      reviewSessionId: null,
      objectiveVersionId: null,
      createdAt: '2026-12-17T00:00:00Z',
      updatedAt: '2026-12-17T00:00:00Z',
    },
    sourceState: { status: 'none', source: null, detail: null },
    artifactNoteState: noteReady
      ? {
          status: 'ready',
          note: {
            id: 'note-tab-1',
            title: '本节笔记',
            bodyMarkdown: '已有内容',
            revision: 1,
            createdAt: '2026-12-17T00:00:00Z',
            updatedAt: '2026-12-17T00:00:00Z',
          },
          error: null,
        }
      : {
          status: 'error',
          note: null,
          error: '笔记加载失败',
        },
    explainerState: null,
    practicePackState: null,
    latestSubmission: null,
    checkpoints: [],
    reviewSummary: null,
    objective: null,
    continuity: null,
  } as unknown as StudyThreadBundle
}

const INTERACTIVE_EXPLAINER = {
  status: 'cached',
  complexity: 'interactive',
  provenance: 'model',
  materialScope: 'none',
  artifact: {
    artifactId: 'art-tab-1',
    kind: 'lesson',
    title: '二次函数演示',
    rendererKind: 'interactive_html',
    schemaVersion: 1,
    catalogVersion: 1,
    raw: '',
    document: {
      kind: 'interactive_html',
      complexity: 'interactive',
      materialScope: 'none',
      title: '二次函数演示',
      summaryMarkdown: '拖动参数观察图像变化。',
      html: '<!DOCTYPE html><html><head></head><body><div class="explainer"></div></body></html>',
      fallbackBlocks: [],
      provenance: 'model',
    },
    sources: [{ kind: 'study_thread', id: 'thread-lesson-tab-1' }],
    ephemeral: false,
    revision: 1,
    runId: null,
    createdAt: '2026-12-17T00:00:00Z',
    updatedAt: '2026-12-17T00:00:00Z',
  },
}

beforeEach(() => {
  paneContentStore.resetForTests()
  resumeGenerationMock.mockReset()
  getBundleMock.mockReset()
  updateThreadMock.mockReset()
  getDocumentsMock.mockReset()
  getLearningUnitsMock.mockReset()
  getExplanationMock.mockReset()
  listArtifactsMock.mockReset()
  getCapabilityMock.mockReset()
  listArtifactsMock.mockResolvedValue([])
  getExplanationMock.mockResolvedValue(INTERACTIVE_EXPLAINER as never)
  getCapabilityMock.mockResolvedValue({
    runtime_ready: true,
    profile_ready: true,
    credential_configured: true,
    reason: null,
    selectionReady: true,
  } as never)
})

describe('LessonTabContent 接上在途讲解生成（#1228）', () => {
  it('bundle 带在途生成时，工作区标签也会继续观察那次生成', async () => {
    const bundle = makeBundle(true)
    bundle.explainerGeneration = {
      sessionId: 'exs_workspace_running',
      state: 'running',
      forceInteractive: false,
      regenerate: false,
      startedAt: '2026-12-17T00:00:00Z',
    }
    getBundleMock.mockResolvedValue(bundle)
    resumeGenerationMock.mockImplementation(() => new Promise(() => {}))

    render(
      <MemoryRouter>
        <LessonTabContent
          content={{ kind: 'lesson', id: 'thread-lesson-tab-1' }}
          paneId="pane-1"
          tabId="tab-1"
          active
          adapter={null}
          reportTitle={vi.fn()}
        />
      </MemoryRouter>,
    )

    // 工作区标签与线程页共用同一个面板：漏传这个 prop 会让恢复在这里失效。
    await waitFor(() => {
      expect(resumeGenerationMock).toHaveBeenCalledWith(
        'exs_workspace_running',
        expect.objectContaining({ studyThreadId: 'thread-lesson-tab-1' }),
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      )
    })
  })
})

describe('LessonTabContent 快照写入结果诚实反馈（#884 WARNING 2）', () => {
  it('artifactNoteState 非 ready 时收到快照不假报 saved，明确提示未能写入', async () => {
    getBundleMock.mockResolvedValue(makeBundle(false))

    render(
      <MemoryRouter>
        <LessonTabContent
          content={{ kind: 'lesson', id: 'thread-lesson-tab-1' }}
          paneId="pane-1"
          tabId="tab-1"
          active
          adapter={null}
          reportTitle={vi.fn()}
        />
      </MemoryRouter>,
    )

    const frame = (await screen.findByTestId('explainer-frame')) as HTMLIFrameElement
    const postMessage = vi.fn()
    const fakeWin = { postMessage } as unknown as Window
    Object.defineProperty(frame, 'contentWindow', {
      configurable: true,
      get: () => fakeWin,
    })

    fireEvent.click(screen.getByRole('button', { name: '记录当前步骤到本线程笔记' }))
    const [{ requestId }] = postMessage.mock.calls[0] as [{ requestId: string }]

    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: {
            type: 'zhifan:explainer:snapshot',
            summary: '## 二次函数\n\n- a=2',
            requestId,
          },
          source: fakeWin,
          origin: 'null',
        }),
      )
    })

    const notice = screen.getByTestId('explainer-snapshot-notice')
    expect(notice).toHaveAttribute('data-snapshot-state', 'write-failed')
    expect(notice).toHaveTextContent('未能写入笔记')
  })

  it('artifactNoteState 为 ready 时真实写入草稿并显示 saved', async () => {
    getBundleMock.mockResolvedValue(makeBundle(true))

    render(
      <MemoryRouter>
        <LessonTabContent
          content={{ kind: 'lesson', id: 'thread-lesson-tab-1' }}
          paneId="pane-1"
          tabId="tab-1"
          active
          adapter={null}
          reportTitle={vi.fn()}
        />
      </MemoryRouter>,
    )

    const frame = (await screen.findByTestId('explainer-frame')) as HTMLIFrameElement
    const postMessage = vi.fn()
    const fakeWin = { postMessage } as unknown as Window
    Object.defineProperty(frame, 'contentWindow', {
      configurable: true,
      get: () => fakeWin,
    })

    fireEvent.click(screen.getByRole('button', { name: '记录当前步骤到本线程笔记' }))
    const [{ requestId }] = postMessage.mock.calls[0] as [{ requestId: string }]

    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: {
            type: 'zhifan:explainer:snapshot',
            summary: '## 二次函数\n\n- a=3',
            requestId,
          },
          source: fakeWin,
          origin: 'null',
        }),
      )
    })

    const notice = screen.getByTestId('explainer-snapshot-notice')
    expect(notice).toHaveAttribute('data-snapshot-state', 'saved')
    expect(studyThreadDraftStore.getSnapshot('note-tab-1')?.body).toContain('## 二次函数')
  })
})

describe('LessonTabContent 无模型时展示真实阻塞状态', () => {
  it('能力无可用模型时展示阻塞说明并隐藏生成入口', async () => {
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: false,
      reason: 'no_credential',
      selectionReady: false,
    } as never)
    getBundleMock.mockResolvedValue(makeBundle(true))

    render(
      <MemoryRouter>
        <LessonTabContent
          content={{ kind: 'lesson', id: 'thread-lesson-tab-1' }}
          paneId="pane-1"
          tabId="tab-1"
          active
          adapter={null}
          reportTitle={vi.fn()}
        />
      </MemoryRouter>,
    )

    const blocked = await screen.findByTestId('explainer-model-blocked')
    expect(within(blocked).getByTestId('model-guidance')).toHaveAttribute(
      'data-model-reason',
      'no_credential',
    )
    expect(screen.queryByRole('button', { name: /生成本节讲解/ })).not.toBeInTheDocument()
  })
})

describe('LessonTabContent 绑定资料刷新不卸载讲解面板（#1061）', () => {
  it('handleBindSource 刷新 bundle 时不切回 loading，保持已挂载面板', async () => {
    const boundBundle: StudyThreadBundle = {
      ...makeBundle(true),
      thread: {
        ...makeBundle(true).thread,
        revision: 2,
        sourceRef: { documentId: 'doc-1', learningUnitId: 'unit-1' },
      },
      sourceState: {
        status: 'ready',
        source: { documentId: 'doc-1', learningUnitId: 'unit-1' },
        detail: null,
      },
    }
    let resolveRefresh!: (value: StudyThreadBundle) => void
    getExplanationMock.mockRejectedValue(new Error('not found'))
    getBundleMock
      .mockResolvedValueOnce(makeBundle(true))
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveRefresh = resolve
          }),
      )
    updateThreadMock.mockResolvedValue({ status: 'applied', thread: boundBundle.thread } as never)
    getDocumentsMock.mockResolvedValue({
      documents: [
        {
          id: 'doc-1',
          title: '材料一',
          fileName: 'm1.pdf',
          pageCount: 1,
          chunkCount: 1,
          status: 'ready',
          createdAt: '2026-12-01T00:00:00Z',
        },
      ],
      total: 1,
    })
    getLearningUnitsMock.mockResolvedValue({
      documentId: 'doc-1',
      units: [
        {
          id: 'unit-1',
          documentId: 'doc-1',
          title: '单元一',
          summary: '',
          keyPoints: [],
          difficulties: [],
          sourceRefs: [],
          status: 'active',
        },
      ],
      total: 1,
    })

    render(
      <MemoryRouter>
        <LessonTabContent
          content={{ kind: 'lesson', id: 'thread-lesson-tab-1' }}
          paneId="pane-1"
          tabId="tab-1"
          active
          adapter={null}
          reportTitle={vi.fn()}
        />
      </MemoryRouter>,
    )

    const bindBtn = await screen.findByRole('button', { name: '去绑定资料' })
    const container = screen.getByTestId('lesson-tab-content')
    fireEvent.click(bindBtn)
    fireEvent.change(await screen.findByLabelText('资料文档'), { target: { value: 'doc-1' } })
    fireEvent.change(await screen.findByLabelText('学习单元'), { target: { value: 'unit-1' } })
    fireEvent.click(screen.getByRole('button', { name: '确认绑定资料' }))

    await act(async () => {
      await Promise.resolve()
    })
    expect(screen.queryByTestId('lesson-tab-loading')).not.toBeInTheDocument()
    expect(screen.getByTestId('lesson-tab-content')).toBe(container)

    await act(async () => {
      resolveRefresh(boundBundle)
      await Promise.resolve()
    })
    expect(screen.getByTestId('lesson-tab-content')).toBe(container)
    expect(updateThreadMock).toHaveBeenCalledTimes(1)
  })
})
