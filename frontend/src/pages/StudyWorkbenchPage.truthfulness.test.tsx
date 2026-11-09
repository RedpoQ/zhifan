import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as api from '@/lib/api'
import type {
  DocumentDetailResponse,
  LearningUnitResponse,
  QuestionResponse,
  ReviewTaskResponse,
} from '@/lib/api-types'
import { StudyWorkbenchPage } from '@/pages/StudyWorkbenchPage'

vi.mock('@/lib/api', () => ({
  completeReviewTask: vi.fn(),
  generateLearningUnits: vi.fn(),
  generateQuestions: vi.fn(),
  getDocumentById: vi.fn(),
  getLearningUnits: vi.fn(),
  getNextPracticeQuestion: vi.fn(),
  getQuestions: vi.fn(),
  getReviewTask: vi.fn(),
  getReviewValidationQuestion: vi.fn(),
  getReviewTasks: vi.fn(),
  getWeaknessDetail: vi.fn(),
  getWeaknessItems: vi.fn(),
  startReviewTask: vi.fn(),
  submitAnswer: vi.fn(),
  submitReviewValidation: vi.fn(),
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

const activeUnit: LearningUnitResponse = {
  id: 'lu-1',
  documentId: 'doc-1',
  title: '学习单元 01 · 核心概念',
  summary: '这是当前单元的摘要。',
  keyPoints: ['关键点一', '关键点二'],
  difficulties: ['不要混淆两个概念'],
  sourceRefs: [{ page: 1, excerpt: '原文依据内容', chunkId: 'chunk-1' }],
  status: 'active',
}

const otherUnit: LearningUnitResponse = {
  ...activeUnit,
  id: 'lu-2',
  title: '学习单元 02 · 后续概念',
}

// The delivery layer only ships a textarea, so the persisted question type must
// never be rendered as a learner-facing claim.
function persistedTypeQuestions(count: number): QuestionResponse[] {
  return Array.from({ length: count }, (_, index) => ({
    id: `question-${index + 1}`,
    learningUnitId: activeUnit.id,
    type: 'single_choice',
    interactionMode: 'text',
    stem: `本轮第 ${index + 1} 题。`,
    options: [],
    difficulty: 'L1',
  }))
}

function reviewTask(status: ReviewTaskResponse['status']): ReviewTaskResponse {
  return {
    id: 'review-1',
    weaknessItemId: 'weakness-1',
    documentId: 'doc-1',
    learningUnitId: activeUnit.id,
    learningUnitTitle: activeUnit.title,
    questionId: 'question-1',
    questionStem: '什么是核心概念？',
    sourceAttemptId: 'attempt-1',
    actionType: 'review_learning_unit',
    status,
    concept: '核心概念',
    missingPoint: '缺少核心定义',
    errorReason: '没有说明定义',
    sourceRefs: activeUnit.sourceRefs,
    createdAt: '2026-07-21T00:00:00Z',
    startedAt: '2026-07-21T00:01:00Z',
    actionCompletedAt: '2026-07-21T00:02:00Z',
    validationAttemptId: null,
    validationCount: 0,
    validationResult: null,
    validatedAt: null,
    validationFeedback: null,
  }
}

function renderPracticeWorkbench() {
  const questions = persistedTypeQuestions(5)
  vi.mocked(api.getDocumentById).mockResolvedValue(document)
  vi.mocked(api.getLearningUnits).mockResolvedValue({
    documentId: 'doc-1',
    units: [activeUnit, otherUnit],
    total: 2,
  })
  vi.mocked(api.getQuestions).mockResolvedValue({
    learningUnitId: activeUnit.id,
    questions,
    total: questions.length,
  })
  vi.mocked(api.getNextPracticeQuestion).mockResolvedValue({
    learningUnitId: activeUnit.id,
    question: questions[0],
    selectionReason: 'unseen',
    answeredCount: 0,
    total: questions.length,
  })

  return render(
    <MemoryRouter initialEntries={[{
      pathname: '/study/doc-1',
      state: { unitId: activeUnit.id },
    }]}>
      <Routes>
        <Route path="/study/:documentId" element={<StudyWorkbenchPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

function renderReviewWorkbench() {
  vi.mocked(api.getDocumentById).mockResolvedValue(document)
  vi.mocked(api.getLearningUnits).mockResolvedValue({
    documentId: 'doc-1',
    units: [activeUnit],
    total: 1,
  })
  vi.mocked(api.getReviewTask).mockResolvedValue(reviewTask('awaiting_validation'))
  vi.mocked(api.getReviewValidationQuestion).mockResolvedValue({
    reviewTaskId: 'review-1',
    questionId: 'question-1',
    learningUnitId: activeUnit.id,
    type: 'multiple_choice',
    interactionMode: 'text',
    stem: '什么是核心概念？',
    options: [],
    difficulty: 'L1',
  })

  return render(
    <MemoryRouter initialEntries={[{ pathname: '/study/doc-1', search: '?reviewTaskId=review-1' }]}>
      <Routes>
        <Route path="/study/:documentId" element={<StudyWorkbenchPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.mocked(api.getDocumentById).mockResolvedValue(document)
  vi.mocked(api.getLearningUnits).mockResolvedValue({
    documentId: 'doc-1',
    units: [activeUnit],
    total: 1,
  })
  vi.mocked(api.getQuestions).mockResolvedValue({
    learningUnitId: activeUnit.id,
    questions: persistedTypeQuestions(1),
    total: 1,
  })
  vi.mocked(api.getNextPracticeQuestion).mockResolvedValue({
    learningUnitId: activeUnit.id,
    question: persistedTypeQuestions(1)[0],
    selectionReason: 'unseen',
    answeredCount: 0,
    total: 1,
  })
  vi.mocked(api.getWeaknessItems).mockResolvedValue({ documentId: 'doc-1', items: [], total: 0 })
  vi.mocked(api.getReviewTasks).mockResolvedValue({ documentId: 'doc-1', tasks: [], total: 0 })
  vi.mocked(api.getReviewTask).mockResolvedValue(reviewTask('in_progress'))
  vi.mocked(api.startReviewTask).mockResolvedValue(reviewTask('in_progress'))
  vi.mocked(api.completeReviewTask).mockResolvedValue(reviewTask('awaiting_validation'))
})

describe('StudyWorkbench copy truthfulness', () => {
  it('names the header progress as this round progress instead of a learning progress', async () => {
    renderPracticeWorkbench()

    expect(await screen.findByText('本轮题目进度')).toBeInTheDocument()
    expect(screen.queryByText('学习进度')).not.toBeInTheDocument()
  })

  it('never claims a unit progress state and marks only the current unit', async () => {
    const user = userEvent.setup()
    const { container } = renderPracticeWorkbench()

    await user.click(await screen.findByRole('button', { name: /查看全部单元/ }))
    const list = container.querySelector('#study-unit-list') as HTMLElement
    expect(list).not.toBeNull()

    expect(screen.queryByText('训练中')).not.toBeInTheDocument()
    expect(screen.queryByText('未开始')).not.toBeInTheDocument()

    const unitButtons = within(list).getAllByRole('button')
    expect(unitButtons).toHaveLength(2)
    expect(within(unitButtons[0]).getByText('当前')).toBeInTheDocument()
    expect(within(unitButtons[1]).queryByText('当前')).not.toBeInTheDocument()
    expect(unitButtons[1]).toHaveTextContent('学习单元 02')
  })

  it('offers answering advice instead of hints', async () => {
    const user = userEvent.setup()
    renderPracticeWorkbench()

    expect(await screen.findByText('作答建议：先用自己的话回答，提交后再查看解析。')).toBeInTheDocument()
    expect(screen.queryByText(/提示：/)).not.toBeInTheDocument()

    const toggle = screen.getByRole('button', { name: '查看作答建议' })
    await user.click(toggle)

    expect(screen.getByRole('button', { name: '收起作答建议' })).toBeInTheDocument()
    expect(screen.getByText('作答建议')).toBeInTheDocument()
    expect(screen.queryByText('查看提示')).not.toBeInTheDocument()
    expect(screen.queryByText('收起提示')).not.toBeInTheDocument()
  })

  it('labels the submitted explanation as an explanation instead of answering advice', async () => {
    const user = userEvent.setup()
    vi.mocked(api.submitAnswer).mockResolvedValueOnce({
      attemptId: 'attempt-1',
      result: 'partial',
      missingPoints: ['关键点二'],
      errorReason: '遗漏了适用条件',
      weaknessItemId: null,
      evaluation: {},
      explanation: '本题的完整解析内容。',
      sourceRefs: [],
    })
    renderPracticeWorkbench()

    expect(await screen.findByText('作答建议：先用自己的话回答，提交后再查看解析。')).toBeInTheDocument()

    await user.type(screen.getByRole('textbox'), '我的回答')
    await user.click(screen.getByRole('button', { name: '提交答案' }))

    expect(await screen.findByText('解析：本题的完整解析内容。')).toBeInTheDocument()
    expect(screen.queryByText(/作答建议/)).not.toBeInTheDocument()
    expect(screen.queryByText(/本题未提供额外提示/)).not.toBeInTheDocument()
  })

  it('does not call a missing submitted explanation answering advice', async () => {
    const user = userEvent.setup()
    vi.mocked(api.submitAnswer).mockResolvedValueOnce({
      attemptId: 'attempt-1',
      result: 'wrong',
      missingPoints: [],
      errorReason: '未说明定义',
      weaknessItemId: null,
      evaluation: {},
      explanation: '',
      sourceRefs: [],
    })
    renderPracticeWorkbench()

    await user.type(await screen.findByRole('textbox'), '我的回答')
    await user.click(screen.getByRole('button', { name: '提交答案' }))

    expect(await screen.findByText('解析：本题未提供额外解析')).toBeInTheDocument()
    expect(screen.queryByText(/作答建议/)).not.toBeInTheDocument()
  })

  it('describes the delivered answering mode instead of the persisted question type', async () => {
    renderPracticeWorkbench()

    expect(await screen.findByText('作答方式：文本输入')).toBeInTheDocument()
    expect(screen.getByRole('textbox')).toBeInTheDocument()
    expect(screen.queryByText(/题型/)).not.toBeInTheDocument()
    expect(screen.queryByText('单选题')).not.toBeInTheDocument()
    expect(screen.queryByText('多选题')).not.toBeInTheDocument()
  })

  it('describes review validation as text answering without a question type label', async () => {
    renderReviewWorkbench()

    expect(await screen.findByText('复习验证模式')).toBeInTheDocument()
    expect(screen.getByText('文本作答')).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: '验证答案' })).toBeInTheDocument()
    expect(screen.queryByText(/题型/)).not.toBeInTheDocument()
    expect(screen.queryByText('单选题')).not.toBeInTheDocument()
    expect(screen.queryByText('多选题')).not.toBeInTheDocument()
  })
})

/**
 * U2: after a submitted answer, a failed "next question" fetch must leave the
 * whole visible session on screen and offer a retry that only re-fetches the
 * next question. On the unfixed hook the failure advanced the question number,
 * wiped the feedback and showed no error at all.
 */
describe('U2: next-question failure keeps the submitted session visible', () => {
  function nextPracticeFor(index: number, answeredCount: number) {
    return {
      learningUnitId: 'lu-1',
      question: persistedTypeQuestions(5)[index],
      selectionReason: 'unseen' as const,
      answeredCount,
      total: 5,
    }
  }

  beforeEach(() => {
    vi.mocked(api.getNextPracticeQuestion).mockReset()
    vi.mocked(api.submitAnswer).mockReset()
    vi.mocked(api.getWeaknessDetail).mockReset()
  })

  it('R1 keeps the feedback, answer, weakness, progress and question on screen and shows a retryable error', async () => {
    const user = userEvent.setup()
    vi.mocked(api.submitAnswer).mockResolvedValue({
      attemptId: 'attempt-1',
      result: 'wrong',
      missingPoints: ['关键点二'],
      errorReason: '遗漏了适用条件',
      weaknessItemId: 'weakness-1',
      evaluation: {},
      explanation: '本题的完整解析内容。',
      sourceRefs: [{ page: 1, excerpt: '原文依据内容', chunkId: 'chunk-1' }],
    })
    vi.mocked(api.getWeaknessDetail).mockResolvedValue({
      id: 'weakness-1',
      documentId: 'doc-1',
      learningUnitId: 'lu-1',
      questionId: 'question-1',
      attemptId: 'attempt-1',
      concept: '核心概念',
      missingPoint: '缺少核心定义',
      errorReason: '没有说明定义',
      sourceRefs: [{ page: 1, excerpt: '原文依据内容', chunkId: 'chunk-1' }],
      reviewStatus: 'pending',
    })
    renderPracticeWorkbench()

    await user.type(await screen.findByRole('textbox'), '我的回答')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByText('解析：本题的完整解析内容。')).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: '查看已有复习队列' })).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()
    expect(screen.getByText('第 1 / 5 题')).toBeInTheDocument()

    // The initial progress read has settled; make only the next-question fetch fail.
    vi.mocked(api.getNextPracticeQuestion).mockRejectedValueOnce(new Error('网络中断'))
    await user.click(screen.getByRole('button', { name: '下一题' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('网络中断')
    expect(screen.getByText('第 1 / 5 题')).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()
    expect(screen.getByText('解析：本题的完整解析内容。')).toBeInTheDocument()
    expect(screen.getByText('我的回答')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '查看已有复习队列' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '重新作答' })).toBeInTheDocument()
    expect(screen.queryByText('第 2 / 5 题')).not.toBeInTheDocument()
    // Visible *and* retryable: both the banner action and the footer action work.
    expect(screen.getByRole('button', { name: '重试获取下一题' })).toBeEnabled()
    expect(screen.getByRole('button', { name: '下一题' })).toBeEnabled()
  })

  it('R2 retries only the next-question fetch, clears the error and switches question', async () => {
    const user = userEvent.setup()
    vi.mocked(api.submitAnswer).mockResolvedValue({
      attemptId: 'attempt-1',
      result: 'correct',
      missingPoints: [],
      errorReason: '',
      weaknessItemId: null,
      evaluation: {},
      explanation: '第一题解析',
      sourceRefs: [],
    })
    renderPracticeWorkbench()

    await user.type(await screen.findByRole('textbox'), '第一题答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByText('解析：第一题解析')).toBeInTheDocument()
    const submitCalls = vi.mocked(api.submitAnswer).mock.calls.length
    expect(submitCalls).toBe(1)

    vi.mocked(api.getNextPracticeQuestion)
      .mockRejectedValueOnce(new Error('网络中断'))
      .mockResolvedValueOnce(nextPracticeFor(1, 1))

    await user.click(screen.getByRole('button', { name: '下一题' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('网络中断')
    expect(screen.getByText('第 1 / 5 题')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '重试获取下一题' }))

    expect(await screen.findByText('第 2 / 5 题')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByText('网络中断')).not.toBeInTheDocument()
    expect(screen.queryByText('解析：第一题解析')).not.toBeInTheDocument()
    expect(screen.getByRole('textbox')).toBeInTheDocument()
    // No duplicate submission; exactly one extra next-question fetch.
    expect(vi.mocked(api.submitAnswer).mock.calls.length).toBe(submitCalls)
    expect(vi.mocked(api.getNextPracticeQuestion).mock.calls.length).toBe(3)
    await waitFor(() => expect(screen.getByText('20%')).toBeInTheDocument())
  })
})
