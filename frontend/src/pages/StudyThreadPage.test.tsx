import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { agentSession } from '@/lib/agent/session-store'
import { getAgentCapability } from '@/lib/clients/agent'
import { generateUnitExplanation, getUnitExplanation } from '@/lib/clients/artifacts'
import { updateNote } from '@/lib/clients/notes'
import {
  generatePracticePack,
  getPracticePack,
  getStudyThreadBundle,
  StudyThreadApiError,
  submitPracticePackItem,
  type StudyThreadBundle,
} from '@/lib/clients/study-threads'
import { studyThreadDraftStore } from '@/lib/study-thread/draft-persistence'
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
  }
})

const getBundleMock = vi.mocked(getStudyThreadBundle)
const updateNoteMock = vi.mocked(updateNote)
const getCapabilityMock = vi.mocked(getAgentCapability)
const getExplanationMock = vi.mocked(getUnitExplanation)
const generateExplanationMock = vi.mocked(generateUnitExplanation)
const getPracticePackMock = vi.mocked(getPracticePack)
const generatePracticePackMock = vi.mocked(generatePracticePack)
const submitPracticePackItemMock = vi.mocked(submitPracticePackItem)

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
    studyThreadDraftStore.resetForTests()
    agentSession.reset()
    // 工作区是模块级单例：本文件会往里开标签，用例之间必须清掉。
    workspaceStore.reset()
    getCapabilityMock.mockResolvedValue({
      runtime_ready: false,
      profile_ready: false,
      credential_configured: false,
      reason: 'no_active_provider',
    })
    getExplanationMock.mockRejectedValue(new Error('not cached'))
    getPracticePackMock.mockResolvedValue({
      threadId: 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3',
      unitId: null,
      status: 'missing',
      pack: null,
      reason: 'not_generated',
    })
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

  it('does not request explainer when thread has no bound learning unit', async () => {
    getBundleMock.mockResolvedValue(fixtureBundle())
    renderThread()
    await screen.findByText('去绑定资料')
    expect(getExplanationMock).not.toHaveBeenCalled()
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
    getPracticePackMock.mockResolvedValue({
      threadId: 'thread-dc690bdda0044b4ab4e0c9cb0ada34e3',
      unitId: 'unit-1',
      status: 'ready',
      pack: {
        packId: 'pack-1',
        hint: '注意因果方向',
        items: [
          {
            itemId: 'item-1',
            questionId: 'q-1',
            kind: 'true_false',
            prompt: '相关性可以直接推导因果性。',
            options: [
              { key: 'true', label: '正确' },
              { key: 'false', label: '错误' },
            ],
            noteTakeaway: '相关性不等于因果性。',
          },
        ],
      },
    })
    submitPracticePackItemMock.mockResolvedValue({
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
    })

    renderThread()

    await screen.findByRole('heading', { name: '周五实验报告汇报' })
    fireEvent.click(screen.getByRole('button', { name: '练习' }))

    const practicePane = screen.getByRole('region', { name: '练习' })
    expect(await within(practicePane).findByText(/相关性可以直接推导因果性/)).toBeInTheDocument()

    fireEvent.click(within(practicePane).getByRole('button', { name: '错误' }))
    await within(practicePane).findByText('回答正确')

    fireEvent.click(within(practicePane).getByRole('button', { name: '记入笔记' }))
    const draftBody = screen.getByLabelText('作品笔记正文') as HTMLTextAreaElement
    expect(draftBody.value).toContain('相关性不等于因果性。')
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
})
