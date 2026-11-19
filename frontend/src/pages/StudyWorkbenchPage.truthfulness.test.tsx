import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { createApiError } from '@/lib/api-errors'
import { modelGuidance, MODEL_GUIDANCE_SETTINGS_TAB } from '@/lib/model-guidance'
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

// 断言用的数据期望值集中在这里：页面文案改动不该影响这些断言（它们是数据，不是文案）。
const submittedAnswer = '我的回答'
const networkFailure = '网络中断'
const firstExplanation = '第一题解析'
const firstOfFive = '1/5'
const secondOfFive = '2/5'

/** 单元标题按 `formatLearningUnitTitle` 的口径读取，断言不再重复写死文案。 */
const unitMenuLabels = ['学习单元 01', '学习单元 02']
const submitExplanation = '本题的完整解析内容。'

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

function renderPracticeWorkbench(questions: QuestionResponse[] = persistedTypeQuestions(5)) {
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
    question: questions[0] ?? null,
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

/** 工作台的状态锚点：属性都由页面已有状态派生，断言不再依赖逐字文案。 */
function workbenchCard(): HTMLElement | null {
  return globalThis.document.querySelector<HTMLElement>('[data-answer-status]')
}
function headerProgress(): HTMLElement | null {
  return globalThis.document.querySelector<HTMLElement>('[data-question-progress]')
}

describe('StudyWorkbench copy truthfulness', () => {
  it('names the header progress as this round progress instead of a learning progress', async () => {
    renderPracticeWorkbench()

    await waitFor(() => expect(headerProgress()).not.toBeNull())
    expect(headerProgress()).not.toBeNull()
    // 反向断言：不得出现「学习进度」这种把本轮进度说成学习进度的说法。
    expect(screen.queryByText(/学习进度/)).not.toBeInTheDocument()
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
    expect(unitButtons[0]).toHaveAttribute('data-unit-status', 'current')
    expect(unitButtons[1]).toHaveAttribute('data-unit-status', 'other')
    expect(unitButtons[1]).toHaveTextContent(unitMenuLabels[1])
  })

  it('offers answering advice instead of hints', async () => {
    const user = userEvent.setup()
    renderPracticeWorkbench()

    await waitFor(() => expect(workbenchCard()).toHaveAttribute('data-answer-status', 'answering'))
    expect(workbenchCard()).toHaveAttribute('data-hint-status', 'hidden')
    // 反向断言：不得出现旧口径「提示：」。
    expect(screen.queryByText(/提示：/)).not.toBeInTheDocument()

    const toggle = globalThis.document.querySelector('[data-hint-toggle-status="hidden"]')
    expect(toggle).not.toBeNull()
    await user.click(toggle as HTMLElement)

    await waitFor(() => expect(workbenchCard()).toHaveAttribute('data-hint-status', 'shown'))
    expect(workbenchCard()!.querySelector('[data-hint-panel-status]')).toHaveAttribute('data-hint-panel-status', 'shown')
    expect(
      screen.queryByRole('button', { name: /查看提示|收起提示/ }),
    ).not.toBeInTheDocument()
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

    await waitFor(() => expect(workbenchCard()).toHaveAttribute('data-answer-status', 'answering'))

    await user.type(screen.getByRole('textbox'), '我的回答')
    await user.click(screen.getByRole('button', { name: '提交答案' }))

    await waitFor(() => expect(workbenchCard()).toHaveAttribute('data-explanation-status', 'present'))
    expect(workbenchCard()).toHaveTextContent(submitExplanation)
    expect(workbenchCard()).toHaveAttribute('data-answer-status', 'submitted')
    expect(screen.queryByText(/作答建议/)).not.toBeInTheDocument()
    expect(screen.queryByText(/作答建议/)).not.toBeInTheDocument()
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

    await waitFor(() => expect(workbenchCard()).toHaveAttribute('data-explanation-status', 'empty'))
    expect(workbenchCard()).toHaveAttribute('data-explanation-status', 'empty')
  })

  it('describes the delivered answering mode instead of the persisted question type', async () => {
    renderPracticeWorkbench()

    await waitFor(() => expect(workbenchCard()!.querySelector('[data-answer-mode]')).not.toBeNull())
    expect(workbenchCard()!.querySelector('[data-answer-mode]')).toHaveAttribute('data-answer-mode', 'text')
    expect(screen.getByRole('textbox')).toBeInTheDocument()
    expect(screen.queryByText(/题型|单选题|多选题/)).not.toBeInTheDocument()
  })

  it('shows a deep-linked historical review task as read-only instead of validation', async () => {
    renderReviewWorkbench()

    // R1-005 phase 1: the deep link still restores the unit, but the retired
    // validation flow is not offered — no answer box, no submit control.
    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-review-view-status]')).toHaveAttribute(
        'data-review-view-status',
        'historical',
      ),
    )
    expect(globalThis.document.querySelector('[data-validation-status]')).toHaveAttribute(
      'data-validation-status',
      'relearning',
    )
    expect(screen.queryByRole('textbox', { name: '验证答案' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '完成本次回看' })).not.toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: '返回弱点' }).length).toBeGreaterThan(0)
  })
})

/**
 * 反馈的证据边界：本题反馈只来自确定性判分器的参考要点匹配。界面必须说清这一点，
 * 不得把它说成错误步骤或掌握诊断，也不得在 unknown 时装出诊断。
 */
describe('答题反馈的证据边界', () => {
  function partialSubmission(result: 'partial' | 'wrong', missingPoints: string[]) {
    return {
      attemptId: 'attempt-1',
      result,
      missingPoints,
      errorReason: '遗漏了适用条件',
      weaknessItemId: null,
      evaluation: {},
      explanation: '本题的完整解析内容。',
      sourceRefs: [],
    }
  }

  it.each(['partial', 'wrong'] as const)(
    '把 %s 的缺失块命名为判分器未匹配的参考要点',
    async (result) => {
      const user = userEvent.setup()
      vi.mocked(api.submitAnswer).mockResolvedValueOnce(partialSubmission(result, ['关键点二']))
      renderPracticeWorkbench()

      await user.type(await screen.findByRole('textbox'), submittedAnswer)
      await user.click(screen.getByRole('button', { name: '提交答案' }))

      await waitFor(() =>
        expect(globalThis.document.querySelector('[data-missing-points-status]')).toHaveAttribute(
          'data-missing-points-status',
          'present',
        ),
      )
      const block = globalThis.document.querySelector('[data-missing-points-status]') as HTMLElement
      const heading = within(block).getByRole('heading')
      // 标题就是证据来源本身：判分器没有匹配到的参考要点。
      expect(heading).toHaveTextContent('判分器未匹配到的参考要点')
      expect(within(block).getByText('关键点二')).toBeInTheDocument()
      // 边界说明进 title，正文不自我解释。
      expect(heading.getAttribute('title')).toContain('判分器')
      expect(heading.getAttribute('title')).toContain('不代表')
      // 反向断言：旧口径与诊断式说法都不得出现在可见文本里。
      expect(screen.queryByText(/你遗漏了/)).not.toBeInTheDocument()
      expect(block.textContent).not.toMatch(/错误步骤|没有掌握|未掌握|混淆|哪个概念/)
    },
  )

  it('unknown 不显示遗漏或诊断块', async () => {
    const user = userEvent.setup()
    vi.mocked(api.submitAnswer).mockResolvedValueOnce({
      attemptId: 'attempt-1',
      result: 'unknown',
      missingPoints: [],
      errorReason: '',
      weaknessItemId: null,
      evaluation: {},
      explanation: '本题没有可自动比对的标准答案。',
      sourceRefs: [],
    })
    renderPracticeWorkbench()

    await user.type(await screen.findByRole('textbox'), submittedAnswer)
    await user.click(screen.getByRole('button', { name: '提交答案' }))

    await waitFor(() => expect(workbenchCard()).toHaveAttribute('data-answer-status', 'submitted'))
    expect(globalThis.document.querySelector('[data-missing-points-status]')).toBeNull()
    expect(screen.queryByText(/未匹配到的参考要点|你遗漏了/)).not.toBeInTheDocument()
  })

  it('partial 按已判定的结果呈现，不因模型不可用说成没判', async () => {
    const user = userEvent.setup()
    vi.mocked(api.submitAnswer).mockResolvedValueOnce(partialSubmission('partial', ['关键点二']))
    renderPracticeWorkbench()

    await user.type(await screen.findByRole('textbox'), submittedAnswer)
    await user.click(screen.getByRole('button', { name: '提交答案' }))

    await waitFor(() => expect(workbenchCard()).toHaveAttribute('data-answer-status', 'submitted'))
    // 这条判分路径不打模型：结果就是已判定的 partial，不是「暂未明确判定」。
    expect(globalThis.document.querySelector('[data-result-status]')).toHaveAttribute(
      'data-result-status',
      'partial',
    )
    expect(screen.queryByText(/暂未明确判定|未能稳定判定|未能判定/)).not.toBeInTheDocument()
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

    await user.type(await screen.findByRole('textbox'), submittedAnswer)
    await user.click(globalThis.document.querySelector('[data-submit-status="idle"]') as HTMLElement)
    await waitFor(() => expect(workbenchCard()).toHaveAttribute('data-explanation-status', 'present'))
    expect(workbenchCard()).toHaveTextContent(submitExplanation)
    expect(
      await waitFor(() => globalThis.document.querySelector('[data-queue-weakness-status="idle"]')),
    ).not.toBeNull()
    expect(headerProgress()).toHaveAttribute('data-question-progress', '20')
    expect(headerProgress()).toHaveAttribute('data-question-position', firstOfFive)

    // The initial progress read has settled; make only the next-question fetch fail.
    vi.mocked(api.getNextPracticeQuestion).mockRejectedValueOnce(new Error(networkFailure))
    await user.click(globalThis.document.querySelector('[data-next-action-status="idle"]') as HTMLElement)

    expect(await screen.findByRole('alert')).toHaveTextContent(networkFailure)
    expect(headerProgress()).toHaveAttribute('data-question-position', firstOfFive)
    expect(headerProgress()).toHaveAttribute('data-question-progress', '20')
    expect(workbenchCard()).toHaveAttribute('data-explanation-status', 'present')
    expect(workbenchCard()).toHaveTextContent(submittedAnswer)
    expect(globalThis.document.querySelector('[data-queue-weakness-status="idle"]')).not.toBeNull()
    expect(globalThis.document.querySelector('[data-retry-answer-status="idle"]')).not.toBeNull()
    expect(headerProgress()).not.toHaveAttribute('data-question-position', secondOfFive)
    // Visible *and* retryable: both the banner action and the footer action work.
    expect(globalThis.document.querySelector('[data-next-question-status="error"]')).not.toBeNull()
    expect(globalThis.document.querySelector('[data-next-action-status="retry"]')).toBeEnabled()
    expect(globalThis.document.querySelector('[data-next-action-status="idle"]')).toBeEnabled()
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

    await user.type(await screen.findByRole('textbox'), submittedAnswer)
    await user.click(globalThis.document.querySelector('[data-submit-status="idle"]') as HTMLElement)
    await waitFor(() => expect(workbenchCard()).toHaveAttribute('data-explanation-status', 'present'))
    expect(workbenchCard()).toHaveTextContent(firstExplanation)
    const submitCalls = vi.mocked(api.submitAnswer).mock.calls.length
    expect(submitCalls).toBe(1)

    vi.mocked(api.getNextPracticeQuestion)
      .mockRejectedValueOnce(new Error('网络中断'))
      .mockResolvedValueOnce(nextPracticeFor(1, 1))

    await user.click(globalThis.document.querySelector('[data-next-action-status="idle"]') as HTMLElement)
    expect(await screen.findByRole('alert')).toHaveTextContent(networkFailure)
    expect(headerProgress()).toHaveAttribute('data-question-position', firstOfFive)

    await user.click(globalThis.document.querySelector('[data-next-action-status="retry"]') as HTMLElement)

    await waitFor(() => expect(headerProgress()).toHaveAttribute('data-question-position', secondOfFive))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(workbenchCard()).not.toHaveTextContent(networkFailure)
    expect(workbenchCard()).not.toHaveTextContent(firstExplanation)
    expect(screen.getByRole('textbox')).toBeInTheDocument()
    // No duplicate submission; exactly one extra next-question fetch.
    expect(vi.mocked(api.submitAnswer).mock.calls.length).toBe(submitCalls)
    expect(vi.mocked(api.getNextPracticeQuestion).mock.calls.length).toBe(3)
    await waitFor(() => expect(headerProgress()).toHaveAttribute('data-question-progress', '20'))
  })
})

describe('没有可用模型：一处引导，不是错误警报', () => {
  it('出题被拒绝时显示同一份配置引导，并把题目区留空', async () => {
    vi.mocked(api.generateQuestions).mockRejectedValue(
      createApiError('MODEL_NOT_CONFIGURED', '服务端原话', 'no_profile'),
    )

    renderPracticeWorkbench([])
    const guidance = await screen.findByTestId('model-guidance')
    expect(guidance).toHaveAttribute('data-model-reason', 'no_profile')
    expect(guidance).toHaveTextContent(modelGuidance('no_profile').title)
    expect(guidance).toHaveTextContent(modelGuidance('no_profile').detail)
    // 动作就是用户能做的那一步，且指向同一个入口。
    const link = within(guidance).getByRole('link')
    expect(link).toHaveTextContent(modelGuidance('no_profile').action ?? '')
    expect(link).toHaveAttribute('href', `/settings?tab=${MODEL_GUIDANCE_SETTINGS_TAB}`)
    // 不说“出错了”，也不显示服务端原话。
    expect(screen.queryByText('服务端原话')).not.toBeInTheDocument()
    expect(guidance.textContent).not.toMatch(/出错/)
  })
})
