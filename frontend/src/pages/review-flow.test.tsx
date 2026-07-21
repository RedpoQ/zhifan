import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as api from '@/lib/api'
import type {
  DocumentDetailResponse,
  LearningUnitResponse,
  ReviewTaskResponse,
} from '@/lib/api-types'
import { StudyWorkbenchPage } from '@/pages/StudyWorkbenchPage'
import { WeaknessPage } from '@/pages/WeaknessPage'
import { render } from '@testing-library/react'

vi.mock('@/lib/api', () => ({
  completeReviewTask: vi.fn(),
  generateLearningUnits: vi.fn(),
  generateQuestions: vi.fn(),
  getDocumentById: vi.fn(),
  getLearningUnits: vi.fn(),
  getNextPracticeQuestion: vi.fn(),
  getQuestions: vi.fn(),
  getReviewTask: vi.fn(),
  getReviewTasks: vi.fn(),
  getWeaknessDetail: vi.fn(),
  startReviewTask: vi.fn(),
  submitAnswer: vi.fn(),
}))

const document: DocumentDetailResponse = {
  id: 'doc-1',
  title: '测试资料',
  fileName: 'test.pdf',
  pageCount: 2,
  chunkCount: 2,
  status: 'ready',
  createdAt: '2026-07-21T00:00:00Z',
}

const unit: LearningUnitResponse = {
  id: 'lu-1',
  documentId: 'doc-1',
  title: '学习单元 01 · 核心概念',
  summary: '这是需要回看的单元摘要。',
  keyPoints: ['关键点一', '关键点二'],
  difficulties: ['不要混淆两个概念'],
  sourceRefs: [{ page: 1, excerpt: '原文依据内容', chunkId: 'chunk-1' }],
  status: 'active',
}

function task(status: ReviewTaskResponse['status'] = 'pending'): ReviewTaskResponse {
  return {
    id: 'review-1',
    weaknessItemId: 'weakness-1',
    documentId: 'doc-1',
    learningUnitId: 'lu-1',
    learningUnitTitle: unit.title,
    questionId: 'question-1',
    questionStem: '什么是核心概念？',
    sourceAttemptId: 'attempt-1',
    actionType: 'review_learning_unit',
    status,
    concept: '核心概念',
    missingPoint: '缺少核心定义',
    errorReason: '没有说明定义',
    sourceRefs: unit.sourceRefs,
    createdAt: '2026-07-21T00:00:00Z',
    startedAt: status === 'pending' ? null : '2026-07-21T00:01:00Z',
    actionCompletedAt: status === 'awaiting_validation' ? '2026-07-21T00:02:00Z' : null,
  }
}

function LocationProbe() {
  const location = useLocation()
  return <div data-testid="location">{location.pathname}{location.search}</div>
}

function renderQueue() {
  return render(
    <MemoryRouter initialEntries={['/weakness/document/doc-1']}>
      <Routes>
        <Route path="/weakness/document/:documentId" element={<WeaknessPage />} />
        <Route path="/study/:documentId" element={<LocationProbe />} />
      </Routes>
    </MemoryRouter>,
  )
}

function renderReviewWorkbench(path = '/study/doc-1?reviewTaskId=review-1') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/study/:documentId" element={<StudyWorkbenchPage />} />
        <Route path="/weakness/document/:documentId" element={<LocationProbe />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.mocked(api.getDocumentById).mockResolvedValue(document)
  vi.mocked(api.getLearningUnits).mockResolvedValue({ documentId: 'doc-1', units: [unit], total: 1 })
  vi.mocked(api.getReviewTasks).mockResolvedValue({ documentId: 'doc-1', tasks: [task()], total: 1 })
  vi.mocked(api.getReviewTask).mockResolvedValue(task('in_progress'))
  vi.mocked(api.startReviewTask).mockResolvedValue(task('in_progress'))
  vi.mocked(api.completeReviewTask).mockResolvedValue(task('awaiting_validation'))
})

describe('ReviewTask queue', () => {
  it('renders a pending task and persists start before opening the linked unit', async () => {
    const user = userEvent.setup()
    renderQueue()

    expect((await screen.findAllByText('核心概念')).length).toBeGreaterThan(0)
    expect(screen.getByText('为什么复习：缺少核心定义')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '开始复习' }))

    await waitFor(() => expect(api.startReviewTask).toHaveBeenCalledWith('review-1'))
    expect(await screen.findByTestId('location')).toHaveTextContent(
      '/study/doc-1?reviewTaskId=review-1',
    )
  })

  it('continues an in-progress task without starting it again', async () => {
    const user = userEvent.setup()
    vi.mocked(api.getReviewTasks).mockResolvedValue({
      documentId: 'doc-1',
      tasks: [task('in_progress')],
      total: 1,
    })
    renderQueue()

    await user.click(await screen.findByRole('button', { name: '继续复习' }))
    expect(api.startReviewTask).not.toHaveBeenCalled()
    expect(await screen.findByTestId('location')).toHaveTextContent('reviewTaskId=review-1')
  })

  it('shows awaiting-validation wording without claiming mastery', async () => {
    vi.mocked(api.getReviewTasks).mockResolvedValue({
      documentId: 'doc-1',
      tasks: [task('awaiting_validation')],
      total: 1,
    })
    renderQueue()

    expect(await screen.findByText('复习动作已完成，等待再次验证')).toBeInTheDocument()
    expect(screen.queryByText('已掌握')).not.toBeInTheDocument()
  })

  it('renders empty and API error states', async () => {
    vi.mocked(api.getReviewTasks).mockResolvedValueOnce({ documentId: 'doc-1', tasks: [], total: 0 })
    const first = renderQueue()
    expect(await screen.findByText('暂无复习任务')).toBeInTheDocument()
    first.unmount()

    vi.mocked(api.getReviewTasks).mockRejectedValueOnce(new Error('本地后端不可用'))
    renderQueue()
    expect(await screen.findByText('本地后端不可用')).toBeInTheDocument()
  })
})

describe('ReviewTask learning-unit view', () => {
  it('restores the exact unit from the URL and completes the persisted action', async () => {
    const user = userEvent.setup()
    renderReviewWorkbench()

    expect(await screen.findByText('这是需要回看的单元摘要。')).toBeInTheDocument()
    expect(screen.getByText(/关键点一/)).toBeInTheDocument()
    expect(api.getReviewTask).toHaveBeenCalledWith('review-1')
    expect(api.getQuestions).not.toHaveBeenCalled()
    expect(api.generateQuestions).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: '完成本次回看' }))
    await waitFor(() => expect(api.completeReviewTask).toHaveBeenCalledWith('review-1'))
    expect(await screen.findByTestId('location')).toHaveTextContent('/weakness/document/doc-1')
  })

  it('restores awaiting-validation state after a direct refresh', async () => {
    vi.mocked(api.getReviewTask).mockResolvedValue(task('awaiting_validation'))
    renderReviewWorkbench()

    expect(await screen.findByText('等待再次验证')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '完成本次回看' })).not.toBeInTheDocument()
  })

  it('shows task-loading errors on a direct URL', async () => {
    vi.mocked(api.getReviewTask).mockRejectedValue(new Error('复习任务不存在'))
    renderReviewWorkbench()

    expect(await screen.findByText('复习任务不存在')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '返回复习队列' })).toBeInTheDocument()
  })
})
