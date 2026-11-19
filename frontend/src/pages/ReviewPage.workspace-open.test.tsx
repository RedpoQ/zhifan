/**
 * 接线（PR1）：复习页的待处理会话 → `review` 内容引用 → 中央工作区。
 */

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  getReviewSession,
  listReviewSchedules,
  listReviewSessions,
  type ReviewSession,
} from '@/lib/clients/review'
import { getConfigStatus } from '@/lib/desktop-config-api'
import { workspaceStore } from '@/lib/workspace/workspace-store'
import { ReviewPage } from './ReviewPage'

vi.mock('@/lib/clients/review', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/clients/review')>()),
  listReviewSessions: vi.fn(),
  listReviewSchedules: vi.fn(),
  getReviewSession: vi.fn(),
}))

vi.mock('@/lib/desktop-config-api', () => ({ getConfigStatus: vi.fn() }))

const SESSION: ReviewSession = {
  id: 's1',
  scopeKind: 'note',
  scope: { noteId: 'note-1', noteRevision: 2 },
  state: 'prepared',
  revision: 1,
  activityId: null,
  title: '复习笔记',
  createdAt: '2026-11-06T00:00:00Z',
  updatedAt: '2026-11-06T00:00:00Z',
  startedAt: null,
  endedAt: null,
  mastery: null,
  capabilityConclusion: null,
  records: { prompts: [], hints: [], responses: [], teachingSegments: [] },
}

function LocationProbe() {
  const location = useLocation()
  return <p data-testid="path">{location.pathname}</p>
}

function renderReviewPage() {
  return render(
    <MemoryRouter initialEntries={['/review']}>
      <Routes>
        <Route path="/review" element={<ReviewPage />} />
        <Route path="/learning" element={<LocationProbe />} />
      </Routes>
    </MemoryRouter>,
  )
}

function workspaceTabs() {
  const state = workspaceStore.getSnapshot()
  return Object.values(state.layout.panes).flatMap((pane) => pane.tabs)
}

beforeEach(() => {
  vi.resetAllMocks()
  workspaceStore.reset()
  vi.mocked(listReviewSessions).mockResolvedValue([SESSION])
  vi.mocked(listReviewSchedules).mockResolvedValue([])
  vi.mocked(getReviewSession).mockResolvedValue(SESSION)
  vi.mocked(getConfigStatus).mockResolvedValue({
    configured: true,
    provider: 'deepseek',
    has_api_key: true,
    base_url: null,
    model: 'deepseek-chat',
    llm_enabled: true,
    state: 'configured',
    last_test_message: null,
  })
})

describe('复习页 → 中央工作区', () => {
  it('点「在工作区打开」把会话 ID 开成 review 标签并离开列表页', async () => {
    const user = userEvent.setup()
    renderReviewPage()

    await user.click(await screen.findByRole('button', { name: '在工作区打开' }))

    await waitFor(() =>
      expect(workspaceTabs().map((tab) => tab.content)).toContainEqual({
        kind: 'review',
        id: 's1',
      }),
    )
    expect(await screen.findByTestId('path')).toHaveTextContent('/learning')
  })
})
