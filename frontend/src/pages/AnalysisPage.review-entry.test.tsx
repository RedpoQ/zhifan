import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as api from '@/lib/api'
import type { DocumentDetailResponse, LearningUnitResponse } from '@/lib/api-types'
import { workspaceStore } from '@/lib/workspace/workspace-store'
import {
  createReviewSession,
  recordReviewPrompt,
  type ReviewPrompt,
  type ReviewSession,
} from '@/lib/clients/review'
import { AnalysisPage } from '@/pages/AnalysisPage'

vi.mock('@/lib/api', () => ({
  generateLearningUnits: vi.fn(),
  getDocumentById: vi.fn(),
  getLearningUnits: vi.fn(),
  getTeachingOutline: vi.fn(async () => ({ documentId: 'doc-1', organizedRanges: [], unorganizedRanges: [], organizedChunkCount: 0, totalChunkCount: 0, sections: [] })),
  getUnitsPolicy: vi.fn(async () => ({ onDemand: false })),
  getWeaknessItems: vi.fn(),
  reprocessDocument: vi.fn(),
}))

vi.mock('@/lib/clients/review', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/clients/review')>()),
  createReviewSession: vi.fn(),
  recordReviewPrompt: vi.fn(),
}))

const createReviewSessionMock = vi.mocked(createReviewSession)
const recordReviewPromptMock = vi.mocked(recordReviewPrompt)

const documentFixture: DocumentDetailResponse = {
  id: 'doc-1',
  title: '测试资料',
  fileName: 'test.pdf',
  pageCount: 1,
  chunkCount: 1,
  status: 'ready',
  createdAt: '2026-11-10T00:00:00Z',
}

const unitFixture: LearningUnitResponse = {
  id: 'lu-1',
  documentId: documentFixture.id,
  title: '主题一 内存模型',
  summary: '这是当前学习单元的摘要。',
  keyPoints: ['要点一', '要点二'],
  difficulties: ['规则生成的补充句子'],
  sourceRefs: [{ page: 1, excerpt: '原文依据内容', chunkId: 'chunk-1' }],
  status: 'active',
}

function makeSession(overrides: Partial<ReviewSession> = {}): ReviewSession {
  return {
    id: 's-new',
    scopeKind: 'resource_section',
    scope: { documentId: 'doc-1', unitId: 'lu-1', title: '主题一 内存模型' },
    state: 'prepared',
    revision: 1,
    activityId: null,
    title: null,
    createdAt: '2026-11-10T00:00:00Z',
    updatedAt: '2026-11-10T00:00:00Z',
    startedAt: null,
    endedAt: null,
    mastery: null,
    capabilityConclusion: null,
    records: { prompts: [], hints: [], responses: [], teachingSegments: [] },
    ...overrides,
  }
}

function makePrompt(overrides: Partial<ReviewPrompt> = {}): ReviewPrompt {
  return {
    id: 'p-new',
    sessionId: 's-new',
    sequence: 1,
    interaction: 'recall',
    body: '不看原文，回忆「主题一 内存模型」讲了什么。',
    origin: 'user',
    originRef: null,
    createdAt: '2026-11-10T00:00:00Z',
    ...overrides,
  }
}

function WorkspacePathProbe() {
  const location = useLocation()
  return <p data-testid="workspace-path">{location.pathname}</p>
}

function workspaceContent() {
  const state = workspaceStore.getSnapshot()
  return Object.values(state.layout.panes).flatMap((pane) => pane.tabs.map((tab) => tab.content))
}

function renderLearningMap() {
  vi.mocked(api.getDocumentById).mockResolvedValue(documentFixture)
  vi.mocked(api.getLearningUnits).mockResolvedValue({
    documentId: documentFixture.id,
    units: [unitFixture],
    total: 1,
  })
  vi.mocked(api.getWeaknessItems).mockResolvedValue({
    documentId: documentFixture.id,
    items: [],
    total: 0,
  })

  return render(
    <MemoryRouter initialEntries={['/analysis/doc-1']}>
      <Routes>
        <Route path="/analysis/:documentId" element={<AnalysisPage />} />
        <Route path="/learning" element={<WorkspacePathProbe />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
  workspaceStore.reset()
  createReviewSessionMock.mockResolvedValue({ status: 'applied', session: makeSession() })
  recordReviewPromptMock.mockResolvedValue({ status: 'applied', prompt: makePrompt() })
})

describe('学习地图：为单元创建一次真实复习', () => {
  it('creates a resource_section session, records the first prompt and opens /review', async () => {
    const user = userEvent.setup()
    renderLearningMap()

    const entry = (await screen.findAllByRole('button', { name: '为这个单元开始复习' }))[0]
    await user.click(entry)

    await waitFor(() => expect(createReviewSessionMock).toHaveBeenCalledTimes(1))
    const payload = createReviewSessionMock.mock.calls[0][0]
    expect(payload.scopeKind).toBe('resource_section')
    expect(payload.scope).toEqual({
      documentId: 'doc-1',
      unitId: 'lu-1',
      title: '主题一 内存模型',
    })
    // 幂等键由内容派生：同一天、同一单元重复点击不会创建第二个会话。
    expect(payload.idempotencyKey).toMatch(/^review-page-session:/)

    // 同一交互里必须记录题目，否则工作区恒为「还没有题目」。
    await waitFor(() => expect(recordReviewPromptMock).toHaveBeenCalledTimes(1))
    const [sessionId, promptInput] = recordReviewPromptMock.mock.calls[0]
    expect(sessionId).toBe('s-new')
    expect(promptInput.interaction).toBe('recall')
    expect(promptInput.origin).toBe('user')
    expect(promptInput.body).toContain('主题一 内存模型')
    expect(promptInput.dedupeKey).toMatch(/^review-page-prompt:/)

    // 创建成功后把同一个会话开进中央工作区，而不是跳到已被重定向的旧复习页。
    await waitFor(() =>
      expect(workspaceContent()).toContainEqual({ kind: 'review', id: 's-new' }),
    )
    expect(await screen.findByTestId('workspace-path')).toHaveTextContent('/learning')
  })

  it('opens a new round when today’s earlier review for this unit is already finished', async () => {
    const user = userEvent.setup()
    createReviewSessionMock
      .mockResolvedValueOnce({
        status: 'already_applied',
        session: makeSession({
          id: 's-closed',
          state: 'completed',
          revision: 3,
          endedAt: '2026-11-10T03:00:00Z',
        }),
      })
      .mockResolvedValueOnce({ status: 'applied', session: makeSession({ id: 's-round2' }) })
    renderLearningMap()

    const entry = (await screen.findAllByRole('button', { name: '为这个单元开始复习' }))[0]
    await user.click(entry)

    await waitFor(() => expect(createReviewSessionMock).toHaveBeenCalledTimes(2))
    const firstKey = createReviewSessionMock.mock.calls[0][0].idempotencyKey!
    const secondKey = createReviewSessionMock.mock.calls[1][0].idempotencyKey!
    // 新一轮用不同的幂等键，但仍然是内容派生的（不覆盖已结束的那一轮）。
    expect(secondKey).toMatch(/^review-page-session:/)
    expect(secondKey).not.toBe(firstKey)
    expect(secondKey).toBe(`${firstKey}:after-s-closed`)

    await waitFor(() => expect(recordReviewPromptMock).toHaveBeenCalledTimes(1))
    expect(recordReviewPromptMock.mock.calls[0][0]).toBe('s-round2')
    await waitFor(() =>
      expect(workspaceContent()).toContainEqual({ kind: 'review', id: 's-round2' }),
    )
    expect(await screen.findByTestId('workspace-path')).toHaveTextContent('/learning')
  })

  it('reports a failed creation instead of pretending the session exists', async () => {
    createReviewSessionMock.mockRejectedValue(new Error('资料不存在。'))
    const user = userEvent.setup()
    renderLearningMap()

    const entry = (await screen.findAllByRole('button', { name: '为这个单元开始复习' }))[0]
    await user.click(entry)

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('资料不存在。')
    expect(recordReviewPromptMock).not.toHaveBeenCalled()
    expect(workspaceContent()).not.toContainEqual({ kind: 'review', id: 's-new' })
    expect(screen.queryByTestId('workspace-path')).not.toBeInTheDocument()
  })

  it('keeps the session visible when only the prompt write fails', async () => {
    recordReviewPromptMock.mockRejectedValue(new Error('写入超时'))
    const user = userEvent.setup()
    renderLearningMap()

    const entry = (await screen.findAllByRole('button', { name: '为这个单元开始复习' }))[0]
    await user.click(entry)

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('复习会话已创建，但题目没有写入')
    // 会话真的存在：入口必须能把人送到那个真实会话，而不是一个被重定向的旧页面。
    await user.click(within(alert).getByRole('button', { name: '在工作区打开这次复习' }))
    await waitFor(() =>
      expect(workspaceContent()).toContainEqual({ kind: 'review', id: 's-new' }),
    )
    expect(await screen.findByTestId('workspace-path')).toHaveTextContent('/learning')
  })
})


describe('章节菜单与复习身份', () => {
  const secondUnit: LearningUnitResponse = {
    ...unitFixture,
    id: 'lu-2',
    title: '主题二 并发模型',
    summary: '第二个单元的摘要。',
  }

  it('does not create a review on menu open and reviews the chapter selected by the menu', async () => {
    const user = userEvent.setup()
    vi.mocked(api.getDocumentById).mockResolvedValue(documentFixture)
    vi.mocked(api.getLearningUnits).mockResolvedValue({
      documentId: documentFixture.id,
      units: [unitFixture, secondUnit],
      total: 2,
    })
    vi.mocked(api.getWeaknessItems).mockResolvedValue({
      documentId: documentFixture.id,
      items: [],
      total: 0,
    })
    createReviewSessionMock.mockResolvedValue({
      status: 'applied',
      session: makeSession({
        id: 's-second',
        scope: { documentId: 'doc-1', unitId: 'lu-2', title: secondUnit.title },
      }),
    })
    render(
      <MemoryRouter initialEntries={['/analysis/doc-1']}>
        <Routes>
          <Route path="/analysis/:documentId" element={<AnalysisPage />} />
          <Route path="/learning" element={<WorkspacePathProbe />} />
        </Routes>
      </MemoryRouter>,
    )

    await waitFor(() =>
      expect(globalThis.document.querySelectorAll('article[data-unit-id]')).toHaveLength(2),
    )
    const secondTrigger = globalThis.document.querySelectorAll<HTMLElement>(
      'article[data-unit-id] > div details > summary',
    )[1]
    await user.click(secondTrigger)

    expect(createReviewSessionMock).not.toHaveBeenCalled()
    expect(recordReviewPromptMock).not.toHaveBeenCalled()
    const panel = globalThis.document.querySelector<HTMLElement>('[data-unit-detail-status="ready"]')!
    expect(panel).toHaveAttribute('data-unit-id', 'lu-2')
    expect(panel).toHaveTextContent(secondUnit.title)

    await user.click(within(panel).getByRole('button', { name: '为这个单元开始复习' }))

    await waitFor(() => expect(createReviewSessionMock).toHaveBeenCalledTimes(1))
    expect(createReviewSessionMock.mock.calls[0][0].scope).toEqual({
      documentId: 'doc-1',
      unitId: 'lu-2',
      title: secondUnit.title,
    })
    await waitFor(() => expect(recordReviewPromptMock).toHaveBeenCalledTimes(1))
    expect(recordReviewPromptMock.mock.calls[0][1].body).toContain(secondUnit.title)
  })
})
