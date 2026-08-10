import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as api from '@/lib/api'
import type {
  DocumentDetailResponse,
  LearningUnitResponse,
  ReviewTaskResponse,
  WeaknessItemListResponse,
  WeaknessItemResponse,
} from '@/lib/api-types'
import { AnalysisPage } from '@/pages/AnalysisPage'
import { StudyWorkbenchPage } from '@/pages/StudyWorkbenchPage'
import { WeaknessDetailPage } from '@/pages/WeaknessDetailPage'
import { WeaknessPage } from '@/pages/WeaknessPage'

vi.mock('@/lib/api', () => ({
  completeReviewTask: vi.fn(),
  generateLearningUnits: vi.fn(),
  generateQuestions: vi.fn(),
  getDocumentById: vi.fn(),
  getLearningUnits: vi.fn(),
  getWeaknessItems: vi.fn(),
  getNextPracticeQuestion: vi.fn(),
  getQuestions: vi.fn(),
  getReviewTask: vi.fn(),
  getReviewValidationQuestion: vi.fn(),
  getReviewTasks: vi.fn(),
  getWeaknessDetail: vi.fn(),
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

const staleUnit: LearningUnitResponse = {
  ...unit,
  id: 'lu-stale',
  title: '不应恢复的旧单元',
  summary: '这是本地缓存中的旧单元。',
  keyPoints: ['旧关键点'],
  sourceRefs: [{ page: 2, excerpt: '旧单元原文', chunkId: 'chunk-2' }],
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
    actionCompletedAt: ['awaiting_validation', 'validated'].includes(status) ? '2026-07-21T00:02:00Z' : null,
    validationAttemptId: status === 'validated' ? 'attempt-validation-1' : null,
    validationCount: status === 'validated' ? 1 : 0,
    validationResult: status === 'validated' ? 'correct' : null,
    validatedAt: status === 'validated' ? '2026-07-21T00:03:00Z' : null,
    validationFeedback: status === 'validated'
      ? {
          result: 'correct',
          missingPoints: [],
          errorReason: '',
          explanation: '本轮作答已覆盖核心定义和适用条件。',
          sourceRefs: [{ page: 1, excerpt: '验证后的原文依据', chunkId: 'validation-chunk-1' }],
          createdAt: '2026-07-21T00:03:00Z',
        }
      : null,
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
        <Route path="/weakness/document/:documentId" element={<><WeaknessPage /><LocationProbe /></>} />
        <Route path="/study/:documentId" element={<LocationProbe />} />
      </Routes>
    </MemoryRouter>,
  )
}

function renderReviewWorkbench() {
  return render(
    <MemoryRouter initialEntries={[{
      pathname: '/study/doc-1',
      search: '?reviewTaskId=review-1',
      state: { unitId: staleUnit.id },
    }]}>
      <Routes>
        <Route path="/study/:documentId" element={<><StudyWorkbenchPage /><LocationProbe /></>} />
        <Route path="/weakness/document/:documentId" element={<LocationProbe />} />
      </Routes>
    </MemoryRouter>,
  )
}

function renderPracticeWorkbench() {
  return render(
    <MemoryRouter initialEntries={[{
      pathname: '/study/doc-1',
      state: { unitId: unit.id },
    }]}>
      <Routes>
        <Route path="/study/:documentId" element={<StudyWorkbenchPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

function renderWeaknessDetail() {
  return render(
    <MemoryRouter initialEntries={['/weakness/detail/weakness-1']}>
      <Routes>
        <Route path="/weakness/detail/:id" element={<WeaknessDetailPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

function learningMapUnit(id: string, title: string, status = 'completed'): LearningUnitResponse {
  return {
    ...unit,
    id,
    title,
    summary: `${title} 的摘要`,
    keyPoints: [`${title} 的关键点`],
    sourceRefs: [{ page: 1, excerpt: `${title} 的原文依据`, chunkId: `${id}-chunk` }],
    status,
  }
}

function weaknessItem(
  id: string,
  learningUnitId: string,
  reviewStatus: string,
): WeaknessItemResponse {
  return {
    id,
    documentId: 'doc-1',
    learningUnitId,
    questionId: `${id}-question`,
    attemptId: `${id}-attempt`,
    concept: '核心概念',
    missingPoint: '缺少关键定义',
    errorReason: '答案不完整',
    sourceRefs: [{ page: 1, excerpt: '未掌握点依据', chunkId: `${id}-chunk` }],
    reviewStatus,
  }
}

function renderLearningMap(
  units: LearningUnitResponse[],
  items: WeaknessItemResponse[],
  weaknessRequest: Promise<WeaknessItemListResponse> = Promise.resolve({
    documentId: 'doc-1',
    items,
    total: items.length,
  }),
) {
  vi.mocked(api.getDocumentById).mockResolvedValue(document)
  vi.mocked(api.getLearningUnits).mockResolvedValue({
    documentId: 'doc-1',
    units,
    total: units.length,
  })
  vi.mocked(api.getWeaknessItems).mockReturnValue(weaknessRequest)

  return render(
    <MemoryRouter initialEntries={['/analysis/doc-1']}>
      <Routes>
        <Route path="/analysis/:documentId" element={<AnalysisPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

async function findLearningMapRow(title: string): Promise<HTMLElement> {
  const main = await screen.findByRole('main')
  const heading = within(main).getByRole('heading', { name: title })
  const row = heading.closest('article')
  expect(row).not.toBeNull()
  return row as HTMLElement
}

function pendingMetric(): HTMLElement {
  const label = screen.getByText('待复习点')
  const metric = label.parentElement
  expect(metric).not.toBeNull()
  return metric as HTMLElement
}

beforeEach(() => {
  vi.mocked(api.getDocumentById).mockResolvedValue(document)
  vi.mocked(api.getLearningUnits).mockResolvedValue({
    documentId: 'doc-1',
    units: [staleUnit, unit],
    total: 2,
  })
  vi.mocked(api.getWeaknessItems).mockResolvedValue({ documentId: 'doc-1', items: [], total: 0 })
  vi.mocked(api.getReviewTasks).mockResolvedValue({ documentId: 'doc-1', tasks: [task()], total: 1 })
  vi.mocked(api.getReviewTask).mockResolvedValue(task('in_progress'))
  vi.mocked(api.startReviewTask).mockResolvedValue(task('in_progress'))
  vi.mocked(api.completeReviewTask).mockResolvedValue(task('awaiting_validation'))
  vi.mocked(api.getReviewValidationQuestion).mockResolvedValue({
    reviewTaskId: 'review-1',
    questionId: 'question-1',
    learningUnitId: 'lu-1',
    type: 'concept_recall',
    interactionMode: 'text',
    stem: '什么是核心概念？',
    options: [],
    difficulty: 'basic',
  })
  vi.mocked(api.submitReviewValidation).mockResolvedValue({
    reviewTaskId: 'review-1',
    attemptId: 'attempt-validation-1',
    result: 'correct',
    missingPoints: [],
    errorReason: '',
    taskStatus: 'validated',
    validationCount: 1,
    validatedAt: '2026-07-21T00:03:00Z',
    replayed: false,
  })
  vi.mocked(api.getWeaknessDetail).mockResolvedValue({
    id: 'weakness-1',
    documentId: 'doc-1',
    learningUnitId: unit.id,
    questionId: 'question-1',
    attemptId: 'attempt-1',
    concept: '核心概念',
    missingPoint: '缺少核心定义',
    errorReason: '没有说明定义',
    sourceRefs: unit.sourceRefs,
    reviewStatus: 'pending',
  })
})

describe('Learning Map review state', () => {
  it('does not display a progress status when a unit has no weakness item', async () => {
    const mapUnit = learningMapUnit('map-1', '学习主题一', 'completed')
    renderLearningMap([mapUnit], [])

    const row = await findLearningMapRow('学习主题一')
    expect(within(row).queryByText('有待复习点')).not.toBeInTheDocument()
    await waitFor(() => expect(pendingMetric()).toHaveTextContent('0'))
    expect(screen.getByText('暂无易错点记录')).toBeInTheDocument()
    for (const label of ['待学习', '学习中', '已完成', '有未掌握点']) {
      expect(screen.queryByText(label)).not.toBeInTheDocument()
    }
  })

  it('shows weakness data as unavailable when the read is rejected', async () => {
    const mapUnit = learningMapUnit('map-1', '学习主题一')
    renderLearningMap(
      [mapUnit],
      [],
      Promise.reject(new Error('读取待复习数据失败')),
    )

    const row = await findLearningMapRow('学习主题一')
    await waitFor(() => expect(pendingMetric()).toHaveTextContent('—'))
    expect(pendingMetric()).not.toHaveTextContent('0')
    expect(screen.getAllByText('待复习数据暂不可用').length).toBeGreaterThan(0)
    expect(screen.queryByText('暂无易错点记录')).not.toBeInTheDocument()
    expect(within(row).queryByText('有待复习点')).not.toBeInTheDocument()
    expect(within(row).queryByText(/个待复习点/)).not.toBeInTheDocument()
  })

  it('does not claim zero or an empty record while the weakness read is unresolved', async () => {
    const mapUnit = learningMapUnit('map-1', '学习主题一')
    const unresolvedWeaknessRequest = new Promise<WeaknessItemListResponse>(() => {})
    renderLearningMap([mapUnit], [], unresolvedWeaknessRequest)

    const row = await findLearningMapRow('学习主题一')
    await waitFor(() => expect(pendingMetric()).toHaveTextContent('—'))
    expect(pendingMetric()).not.toHaveTextContent('0')
    expect(screen.getByText('正在加载待复习数据…')).toBeInTheDocument()
    expect(screen.queryByText('暂无易错点记录')).not.toBeInTheDocument()
    expect(within(row).queryByText('有待复习点')).not.toBeInTheDocument()
    expect(within(row).queryByText(/个待复习点/)).not.toBeInTheDocument()
  })

  it('shows the active weakness state and count for a non-validated item', async () => {
    const mapUnit = learningMapUnit('map-1', '学习主题一')
    renderLearningMap([mapUnit], [weaknessItem('weak-1', mapUnit.id, 'pending')])

    const row = await findLearningMapRow('学习主题一')
    expect(within(row).getByText('有待复习点')).toBeInTheDocument()
    expect(within(row).getByText('1 个待复习点')).toBeInTheDocument()
    expect(pendingMetric()).toHaveTextContent('1')
  })

  it('excludes a validated item without claiming permanent mastery', async () => {
    const mapUnit = learningMapUnit('map-1', '学习主题一')
    renderLearningMap([mapUnit], [weaknessItem('weak-1', mapUnit.id, 'validated')])

    const row = await findLearningMapRow('学习主题一')
    expect(within(row).queryByText('有待复习点')).not.toBeInTheDocument()
    expect(pendingMetric()).toHaveTextContent('0')
    expect(screen.queryByText('已掌握')).not.toBeInTheDocument()
    expect(screen.queryByText('永久掌握')).not.toBeInTheDocument()
  })

  it('counts only non-validated items when a unit has mixed review states', async () => {
    const mapUnit = learningMapUnit('map-1', '学习主题一')
    renderLearningMap([mapUnit], [
      weaknessItem('weak-pending', mapUnit.id, 'pending'),
      weaknessItem('weak-validated', mapUnit.id, 'validated'),
    ])

    const row = await findLearningMapRow('学习主题一')
    expect(within(row).getByText('有待复习点')).toBeInTheDocument()
    expect(within(row).getByText('1 个待复习点')).toBeInTheDocument()
    expect(within(row).queryByText('2 个待复习点')).not.toBeInTheDocument()
    expect(pendingMetric()).toHaveTextContent('1')
  })

  it('attributes active weaknesses only to their matching learning unit', async () => {
    const firstUnit = learningMapUnit('map-1', '学习主题一')
    const secondUnit = learningMapUnit('map-2', '学习主题二')
    renderLearningMap([firstUnit, secondUnit], [
      weaknessItem('weak-1', firstUnit.id, 'pending'),
      weaknessItem('weak-2', secondUnit.id, 'pending'),
    ])

    const firstRow = await findLearningMapRow('学习主题一')
    const secondRow = await findLearningMapRow('学习主题二')
    expect(within(firstRow).getByText('1 个待复习点')).toBeInTheDocument()
    expect(within(secondRow).getByText('1 个待复习点')).toBeInTheDocument()
    expect(pendingMetric()).toHaveTextContent('2')
  })

  it('removes fixed metrics, local fake search, and unsupported status labels', async () => {
    const mapUnit = learningMapUnit('map-1', '学习主题一', 'in_progress')
    renderLearningMap([mapUnit], [])

    await findLearningMapRow('学习主题一')
    for (const label of ['已标记', '搜索当前资料', '待学习', '学习中', '已完成', '有未掌握点']) {
      expect(screen.queryByText(label)).not.toBeInTheDocument()
    }
  })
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

    expect(await screen.findByText('需要重新回答相关问题，以确认本轮复习效果')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '开始验证' })).toBeInTheDocument()
    expect(screen.queryByText('已掌握')).not.toBeInTheDocument()
  })

  it('shows a prior successful validation as history after a new failure reopens the task', async () => {
    vi.mocked(api.getReviewTasks).mockResolvedValue({
      documentId: 'doc-1',
      tasks: [{
        ...task('pending'),
        validationAttemptId: 'attempt-validation-correct',
        validationCount: 2,
        validationResult: 'correct',
        validatedAt: '2026-07-21T00:03:00Z',
      }],
      total: 1,
    })
    renderQueue()

    expect(await screen.findByText('最近一轮验证曾通过，但此后出现新的错误；当前仍需复习。')).toBeInTheDocument()
    expect(screen.getByText(/已记录 2 次验证/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '开始复习' })).toBeInTheDocument()
    expect(screen.queryByText('本轮验证通过')).not.toBeInTheDocument()
  })

  it('opens the exact awaiting task in validation mode', async () => {
    const user = userEvent.setup()
    vi.mocked(api.getReviewTasks).mockResolvedValue({
      documentId: 'doc-1',
      tasks: [task('awaiting_validation')],
      total: 1,
    })
    renderQueue()

    await user.click(await screen.findByRole('button', { name: '开始验证' }))

    expect(api.startReviewTask).not.toHaveBeenCalled()
    expect(await screen.findByTestId('location')).toHaveTextContent(
      '/study/doc-1?reviewTaskId=review-1&mode=validation',
    )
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

  it('keeps the queue in place when starting the task fails', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startReviewTask).mockRejectedValueOnce(new Error('开始复习请求失败'))
    renderQueue()

    await user.click(await screen.findByRole('button', { name: '开始复习' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('开始复习请求失败')
    expect(screen.getByTestId('location')).toHaveTextContent('/weakness/document/doc-1')
    expect(screen.getByRole('button', { name: '开始复习' })).toBeInTheDocument()
  })

  it('shows the associated task state instead of the legacy weakness pending state', async () => {
    vi.mocked(api.getReviewTasks).mockResolvedValueOnce({
      documentId: 'doc-1',
      tasks: [task('awaiting_validation')],
      total: 1,
    })
    renderWeaknessDetail()

    expect(await screen.findByText('复习动作已完成，等待再次验证')).toBeInTheDocument()
    expect(screen.queryByText(/当前复习状态：待复习/)).not.toBeInTheDocument()
    expect(screen.queryByText('已掌握')).not.toBeInTheDocument()
  })

  it('does not call a validated task unverified', async () => {
    vi.mocked(api.getReviewTasks).mockResolvedValueOnce({
      documentId: 'doc-1',
      tasks: [task('validated')],
      total: 1,
    })
    renderWeaknessDetail()

    expect(await screen.findByText('本轮验证通过（不等于永久掌握）')).toBeInTheDocument()
    expect(screen.getByText('本轮验证已经通过；这不等于永久掌握，但当前不再处于“尚未验证”状态。')).toBeInTheDocument()
    expect(screen.queryByText(/后续答题验证前/)).not.toBeInTheDocument()
  })
})

describe('ReviewTask learning-unit view', () => {
  it('restores the exact unit from the URL and completes the persisted action', async () => {
    const user = userEvent.setup()
    window.localStorage.setItem(
      'zhifan.current-learning-unit',
      JSON.stringify({ documentId: 'doc-1', unitId: staleUnit.id }),
    )
    renderReviewWorkbench()

    expect(await screen.findByText('这是需要回看的单元摘要。')).toBeInTheDocument()
    expect(screen.getByText(/关键点一/)).toBeInTheDocument()
    expect(screen.getByText('原文依据内容')).toBeInTheDocument()
    expect(screen.queryByText('这是本地缓存中的旧单元。')).not.toBeInTheDocument()
    expect(api.getReviewTask).toHaveBeenCalledWith('review-1')
    expect(api.getQuestions).not.toHaveBeenCalled()
    expect(api.generateQuestions).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: '完成本次回看' }))
    await waitFor(() => expect(api.completeReviewTask).toHaveBeenCalledWith('review-1'))
    expect(await screen.findByTestId('location')).toHaveTextContent('/weakness/document/doc-1')
  })

  it('restores awaiting-validation mode after a direct refresh', async () => {
    vi.mocked(api.getReviewTask).mockResolvedValue(task('awaiting_validation'))
    renderReviewWorkbench()

    expect(await screen.findByText('复习验证模式')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '完成本次回看' })).not.toBeInTheDocument()
  })

  it('treats a pending task with an earlier correct validation as reopened', async () => {
    vi.mocked(api.getReviewTask).mockResolvedValue({
      ...task('pending'),
      validationAttemptId: 'attempt-validation-correct',
      validationCount: 1,
      validationResult: 'correct',
      validatedAt: '2026-07-21T00:03:00Z',
    })
    renderReviewWorkbench()

    expect(await screen.findByText('这是需要回看的单元摘要。')).toBeInTheDocument()
    expect(screen.queryByText('已从本地数据库恢复验证结果')).not.toBeInTheDocument()
    expect(screen.queryByText('本轮验证通过')).not.toBeInTheDocument()
  })

  it('shows task-loading errors on a direct URL', async () => {
    vi.mocked(api.getReviewTask).mockRejectedValue(new Error('复习任务不存在'))
    renderReviewWorkbench()

    expect(await screen.findByText('复习任务不存在')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '返回复习队列' })).toBeInTheDocument()
  })

  it('keeps the review task in progress when completion fails', async () => {
    const user = userEvent.setup()
    vi.mocked(api.completeReviewTask).mockRejectedValueOnce(new Error('完成回看请求失败'))
    renderReviewWorkbench()

    await user.click(await screen.findByRole('button', { name: '完成本次回看' }))

    expect(await screen.findByText('完成回看请求失败')).toBeInTheDocument()
    expect(screen.getByTestId('location')).toHaveTextContent(
      '/study/doc-1?reviewTaskId=review-1',
    )
    expect(screen.getByRole('button', { name: '完成本次回看' })).toBeInTheDocument()
  })
})

describe('ReviewTask validation view', () => {
  it('loads the exact safe question and persists a correct validation attempt', async () => {
    const user = userEvent.setup()
    vi.mocked(api.getReviewTask).mockResolvedValue(task('awaiting_validation'))
    renderReviewWorkbench()

    expect(await screen.findByText('复习验证模式')).toBeInTheDocument()
    expect(screen.getByText('什么是核心概念？')).toBeInTheDocument()
    expect(screen.queryByText('正确答案')).not.toBeInTheDocument()
    expect(screen.queryByText('会泄露正确答案的解释')).not.toBeInTheDocument()
    expect(screen.queryByText('会泄题的原文')).not.toBeInTheDocument()

    const input = screen.getByRole('textbox', { name: '验证答案' })
    await user.type(input, '核心概念包含完整定义和适用条件')
    await user.click(screen.getByRole('button', { name: '提交本轮验证' }))

    await waitFor(() => expect(api.submitReviewValidation).toHaveBeenCalled())
    expect(api.submitReviewValidation).toHaveBeenCalledWith(
      'review-1',
      '核心概念包含完整定义和适用条件',
      { text: '核心概念包含完整定义和适用条件' },
      expect.any(String),
    )
    expect(await screen.findByText('本轮验证通过')).toBeInTheDocument()
    expect(screen.getByText(/不等于永久掌握/)).toBeInTheDocument()
    expect(api.getQuestions).not.toHaveBeenCalled()
    expect(api.generateQuestions).not.toHaveBeenCalled()
  })

  it('renders an evidence validation as independent text input without option hints', async () => {
    vi.mocked(api.getReviewTask).mockResolvedValue(task('awaiting_validation'))
    vi.mocked(api.getReviewValidationQuestion).mockResolvedValue({
      reviewTaskId: 'review-1',
      questionId: 'question-evidence-1',
      learningUnitId: 'lu-1',
      type: 'evidence_tracing',
      interactionMode: 'text',
      stem: '请选择最能支持结论的原文依据：主动回忆要求独立作答。',
      options: [],
      difficulty: 'L3',
    })
    renderReviewWorkbench()

    expect(await screen.findByRole('textbox', { name: '验证答案' })).toBeInTheDocument()
    expect(screen.queryByText('这是相近但不能直接支持结论的干扰依据')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /依据 A/ })).not.toBeInTheDocument()
  })

  it('renders a persisted judgment as text input and submits independent text', async () => {
    const user = userEvent.setup()
    vi.mocked(api.getReviewTask).mockResolvedValue(task('awaiting_validation'))
    vi.mocked(api.getReviewValidationQuestion).mockResolvedValue({
      reviewTaskId: 'review-1',
      questionId: 'question-safe-judgment',
      learningUnitId: 'lu-1',
      type: 'judgment',
      interactionMode: 'text',
      stem: '核心概念需要结合适用条件理解。这个说法是否正确？',
      options: [],
      difficulty: 'L1',
    })
    renderReviewWorkbench()

    const input = await screen.findByRole('textbox', { name: '验证答案' })
    await user.type(input, '核心概念需要结合适用条件理解')
    expect(screen.queryByRole('button', { name: '正确' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '错误' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '提交本轮验证' }))

    expect(api.submitReviewValidation).toHaveBeenCalledWith(
      'review-1',
      '核心概念需要结合适用条件理解',
      { text: '核心概念需要结合适用条件理解' },
      expect.any(String),
    )
  })

  it('shows a wrong result as still needing review', async () => {
    const user = userEvent.setup()
    vi.mocked(api.getReviewTask).mockResolvedValue(task('awaiting_validation'))
    vi.mocked(api.submitReviewValidation).mockResolvedValue({
      reviewTaskId: 'review-1',
      attemptId: 'attempt-validation-wrong',
      result: 'wrong',
      missingPoints: ['缺少核心定义'],
      errorReason: '答案未覆盖关键点',
      taskStatus: 'pending',
      validationCount: 1,
      validatedAt: '2026-07-21T00:03:00Z',
      replayed: false,
    })
    renderReviewWorkbench()

    await user.type(await screen.findByRole('textbox', { name: '验证答案' }), '仍然错误')
    await user.click(screen.getByRole('button', { name: '提交本轮验证' }))

    expect(await screen.findByText('仍需复习')).toBeInTheDocument()
    expect(screen.getByText(/缺少核心定义/)).toBeInTheDocument()
  })

  it('treats a contradictory replay response as historical instead of current', async () => {
    const user = userEvent.setup()
    vi.mocked(api.getReviewTask).mockResolvedValue(task('awaiting_validation'))
    vi.mocked(api.submitReviewValidation).mockResolvedValue({
      reviewTaskId: 'review-1',
      attemptId: 'attempt-old-wrong',
      result: 'wrong',
      missingPoints: ['旧轮次仍缺少定义'],
      errorReason: '旧轮次答案错误',
      taskStatus: 'validated',
      validationCount: 1,
      validatedAt: '2026-07-21T00:03:00Z',
      replayed: true,
    })
    renderReviewWorkbench()

    await user.type(await screen.findByRole('textbox', { name: '验证答案' }), '旧轮次答案')
    await user.click(screen.getByRole('button', { name: '提交本轮验证' }))

    expect(await screen.findByText('任务状态已进入其他轮次')).toBeInTheDocument()
    expect(screen.getByText(/历史结果不会覆盖当前任务/)).toBeInTheDocument()
    expect(screen.queryByText(/旧轮次仍缺少定义/)).not.toBeInTheDocument()
    expect(screen.queryByText('本轮验证通过')).not.toBeInTheDocument()
    expect(screen.queryByText(/本次新作答判定正确/)).not.toBeInTheDocument()
  })

  it('does not present an old correct replay as the current result after the task reopens', async () => {
    const user = userEvent.setup()
    const reopenedTask = {
      ...task('pending'),
      sourceAttemptId: 'attempt-new-wrong',
      validationAttemptId: 'attempt-old-correct',
      validationCount: 1,
      validationResult: 'correct' as const,
      validatedAt: '2026-07-21T00:03:00Z',
    }
    vi.mocked(api.getReviewTask)
      .mockResolvedValueOnce(task('awaiting_validation'))
      .mockResolvedValueOnce(reopenedTask)
    vi.mocked(api.submitReviewValidation).mockResolvedValue({
      reviewTaskId: 'review-1',
      attemptId: 'attempt-old-correct',
      result: 'correct',
      missingPoints: [],
      errorReason: '',
      taskStatus: 'validated',
      validationCount: 1,
      validatedAt: '2026-07-21T00:03:00Z',
      replayed: true,
    })
    renderReviewWorkbench()

    await user.type(await screen.findByRole('textbox', { name: '验证答案' }), '旧轮次正确答案')
    await user.click(screen.getByRole('button', { name: '提交本轮验证' }))

    expect(await screen.findByText('任务状态已进入其他轮次')).toBeInTheDocument()
    expect(screen.getByText(/历史结果不会覆盖当前任务/)).toBeInTheDocument()
    expect(screen.getByText(/当前任务仍需复习/)).toBeInTheDocument()
    expect(screen.queryByText('本轮验证通过')).not.toBeInTheDocument()
    expect(screen.queryByText(/本次新作答判定正确/)).not.toBeInTheDocument()
  })

  it('treats an old failed replay as historical when newer failure evidence exists', async () => {
    const user = userEvent.setup()
    const newerFailure = {
      ...task('pending'),
      sourceAttemptId: 'attempt-new-ordinary-wrong',
      validationAttemptId: 'attempt-old-validation-wrong',
      validationCount: 1,
      validationResult: 'wrong' as const,
      validatedAt: '2026-07-21T00:03:00Z',
    }
    vi.mocked(api.getReviewTask)
      .mockResolvedValueOnce(task('awaiting_validation'))
      .mockResolvedValueOnce(newerFailure)
    vi.mocked(api.submitReviewValidation).mockResolvedValue({
      reviewTaskId: 'review-1',
      attemptId: 'attempt-old-validation-wrong',
      result: 'wrong',
      missingPoints: ['旧轮次的错误依据'],
      errorReason: '旧轮次错误',
      taskStatus: 'pending',
      validationCount: 1,
      validatedAt: '2026-07-21T00:03:00Z',
      replayed: true,
    })
    renderReviewWorkbench()

    await user.type(await screen.findByRole('textbox', { name: '验证答案' }), '旧轮次答案')
    await user.click(screen.getByRole('button', { name: '提交本轮验证' }))

    expect(await screen.findByText('任务状态已进入其他轮次')).toBeInTheDocument()
    expect(screen.getByText(/历史结果不会覆盖当前任务/)).toBeInTheDocument()
    expect(screen.queryByText('旧轮次的错误依据')).not.toBeInTheDocument()
  })

  it('keeps the answer and page when the validation API fails', async () => {
    const user = userEvent.setup()
    vi.mocked(api.getReviewTask).mockResolvedValue(task('awaiting_validation'))
    vi.mocked(api.submitReviewValidation).mockRejectedValueOnce(new Error('保存验证失败'))
    renderReviewWorkbench()

    const input = await screen.findByRole('textbox', { name: '验证答案' })
    await user.type(input, '不要丢失这段输入')
    await user.click(screen.getByRole('button', { name: '提交本轮验证' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('保存验证失败')
    expect(input).toHaveValue('不要丢失这段输入')
    expect(screen.getByTestId('location')).toHaveTextContent('reviewTaskId=review-1')
  })

  it('reuses a key only for the same uncertain answer and replaces it after editing', async () => {
    const user = userEvent.setup()
    vi.mocked(api.getReviewTask).mockResolvedValue(task('awaiting_validation'))
    vi.mocked(api.submitReviewValidation).mockRejectedValue(new Error('网络结果未知'))
    renderReviewWorkbench()

    const input = await screen.findByRole('textbox', { name: '验证答案' })
    await user.type(input, '第一次答案')
    await user.click(screen.getByRole('button', { name: '提交本轮验证' }))
    await waitFor(() => expect(api.submitReviewValidation).toHaveBeenCalledTimes(1))
    const firstKey = vi.mocked(api.submitReviewValidation).mock.calls[0][3]

    await user.click(screen.getByRole('button', { name: '提交本轮验证' }))
    await waitFor(() => expect(api.submitReviewValidation).toHaveBeenCalledTimes(2))
    expect(vi.mocked(api.submitReviewValidation).mock.calls[1][3]).toBe(firstKey)

    await user.clear(input)
    await user.type(input, '编辑后的答案')
    await user.click(screen.getByRole('button', { name: '提交本轮验证' }))
    await waitFor(() => expect(api.submitReviewValidation).toHaveBeenCalledTimes(3))
    expect(vi.mocked(api.submitReviewValidation).mock.calls[2][3]).not.toBe(firstKey)
  })

  it('restores a persisted validated result after refresh', async () => {
    vi.mocked(api.getReviewTask).mockResolvedValue(task('validated'))
    renderReviewWorkbench()

    expect(await screen.findByText('已从本地数据库恢复验证结果')).toBeInTheDocument()
    expect(screen.getByText('本轮验证通过')).toBeInTheDocument()
    expect(screen.getByText(/不等于永久掌握/)).toBeInTheDocument()
    expect(screen.getByText('本轮作答已覆盖核心定义和适用条件。')).toBeInTheDocument()
    expect(screen.getByText(/验证后的原文依据/)).toBeInTheDocument()
    expect(api.getReviewValidationQuestion).not.toHaveBeenCalled()
  })

  it('restores a failed validation as pending after refresh', async () => {
    vi.mocked(api.getReviewTask).mockResolvedValue({
      ...task('pending'),
      validationAttemptId: 'attempt-validation-wrong',
      validationCount: 1,
      validationResult: 'wrong',
      validatedAt: '2026-07-21T00:03:00Z',
      validationFeedback: {
        result: 'wrong',
        missingPoints: ['仍缺少适用条件'],
        errorReason: '定义不完整',
        explanation: '需要同时说明定义和适用条件。',
        sourceRefs: [{ page: 1, excerpt: '失败验证后的原文依据', chunkId: 'validation-chunk-2' }],
        createdAt: '2026-07-21T00:03:00Z',
      },
    })
    renderReviewWorkbench()

    expect(await screen.findByText('已从本地数据库恢复验证结果')).toBeInTheDocument()
    expect(screen.getByText('仍需复习')).toBeInTheDocument()
    expect(screen.getByText(/重新开始下一轮复习/)).toBeInTheDocument()
    expect(screen.getByText('需要同时说明定义和适用条件。')).toBeInTheDocument()
    expect(screen.getByText(/仍缺少适用条件/)).toBeInTheDocument()
    expect(screen.getByText(/失败验证后的原文依据/)).toBeInTheDocument()
  })
})

describe('Practice safe-read view', () => {
  it('uses independent text for evidence tracing and only renders feedback/source after submit', async () => {
    const user = userEvent.setup()
    vi.mocked(api.getQuestions).mockResolvedValue({
      learningUnitId: unit.id,
      questions: [{
        id: 'question-evidence-1',
        learningUnitId: unit.id,
        type: 'evidence_tracing',
        interactionMode: 'text',
        stem: '请独立写出支持结论的依据。',
        options: [],
        difficulty: 'L3',
      }],
      total: 1,
    })
    vi.mocked(api.getNextPracticeQuestion).mockResolvedValue({
      learningUnitId: unit.id,
      question: {
        id: 'question-evidence-1',
        learningUnitId: unit.id,
        type: 'evidence_tracing',
        interactionMode: 'text',
        stem: '请独立写出支持结论的依据。',
        options: [],
        difficulty: 'L3',
      },
      selectionReason: 'unseen',
      answeredCount: 0,
      total: 1,
    })
    vi.mocked(api.submitAnswer).mockResolvedValue({
      attemptId: 'attempt-evidence-1',
      result: 'correct',
      missingPoints: [],
      errorReason: '',
      weaknessItemId: null,
      evaluation: { interactionMode: 'text' },
      explanation: '仅在提交后显示的解释',
      sourceRefs: [{ page: 1, excerpt: 'source evidence only after submit', chunkId: 'chunk-evidence-1' }],
    })

    renderPracticeWorkbench()

    const input = await screen.findByRole('textbox')
    expect(input).toBeInTheDocument()
    expect(screen.queryByText('仅在提交后显示的解释')).not.toBeInTheDocument()
    expect(screen.queryByText('source evidence only after submit')).not.toBeInTheDocument()
    expect(screen.queryByText('本题依据')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /依据 A/ })).not.toBeInTheDocument()

    await user.type(input, '主动回忆需要独立作答')
    await user.click(screen.getByRole('button', { name: '提交答案' }))

    await waitFor(() => expect(api.submitAnswer).toHaveBeenCalledWith(
      'question-evidence-1',
      '主动回忆需要独立作答',
      { text: '主动回忆需要独立作答' },
    ))
    expect(await screen.findByText('仅在提交后显示的解释')).toBeInTheDocument()
    expect(screen.getByText('本题依据')).toBeInTheDocument()
  })
})
