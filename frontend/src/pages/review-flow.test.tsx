import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as api from '@/lib/api'
import { ContentRevisionSupersededError } from '@/lib/api-errors'
import type {
  AnswerSubmitResponse,
  DocumentDetailResponse,
  LearningUnitResponse,
  NextPracticeQuestionResponse,
  QuestionResponse,
  ReviewTaskResponse,
  WeaknessItemListResponse,
  WeaknessItemResponse,
} from '@/lib/api-types'
import { AppShell } from '@/components/layout/AppShell'
import { saveCurrentDocument } from '@/lib/document-session'
import { AnalysisPage } from '@/pages/AnalysisPage'
import { StudyWorkbenchPage } from '@/pages/StudyWorkbenchPage'
import { WeaknessDetailPage } from '@/pages/WeaknessDetailPage'
import { WeaknessPage } from '@/pages/WeaknessPage'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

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

const nextUnit: LearningUnitResponse = {
  ...unit,
  id: 'lu-2',
  title: '学习单元 02 · 后续概念',
}

function PracticeUnitSwitcher() {
  const navigate = useNavigate()
  return (
    <>
      <button type="button" onClick={() => navigate('/study/doc-1', { state: { unitId: 'lu-2' } })}>
        切换测试单元
      </button>
      <button type="button" onClick={() => navigate('/study/doc-1', { state: { unitId: 'lu-1' } })}>
        返回原测试单元
      </button>
    </>
  )
}

function renderSwitchablePracticeWorkbench() {
  return render(
    <MemoryRouter initialEntries={[{
      pathname: '/study/doc-1',
      state: { unitId: unit.id },
    }]}>
      <Routes>
        <Route
          path="/study/:documentId"
          element={<><StudyWorkbenchPage /><PracticeUnitSwitcher /></>}
        />
        <Route path="/weakness/document/:documentId" element={<p>已有复习队列页面</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

function PracticeReviewTaskSwitcher() {
  const navigate = useNavigate()
  return (
    <>
      <button
        type="button"
        onClick={() => navigate('/study/doc-1?reviewTaskId=review-1', { state: { unitId: unit.id } })}
      >
        进入复习任务
      </button>
      <button
        type="button"
        onClick={() => navigate('/study/doc-1', { state: { unitId: unit.id } })}
      >
        返回练习
      </button>
    </>
  )
}

function renderPracticeReviewSwitchWorkbench() {
  return render(
    <MemoryRouter initialEntries={[{
      pathname: '/study/doc-1',
      state: { unitId: unit.id },
    }]}>
      <Routes>
        <Route
          path="/study/:documentId"
          element={<><StudyWorkbenchPage /><PracticeReviewTaskSwitcher /></>}
        />
      </Routes>
    </MemoryRouter>,
  )
}

function practiceQuestionsForUnit(
  targetUnit: LearningUnitResponse,
  count: number,
  prefix = 'question',
): QuestionResponse[] {
  return Array.from({ length: count }, (_, index) => ({
    id: `${prefix}-${index + 1}`,
    learningUnitId: targetUnit.id,
    type: 'concept_recall',
    interactionMode: 'text',
    stem: `${targetUnit.title}第 ${index + 1} 题。`,
    options: [],
    difficulty: 'L1',
  }))
}

function practiceQuestions(count: number): QuestionResponse[] {
  return practiceQuestionsForUnit(unit, count)
}

function mockSwitchablePracticeUnits(
  firstQuestions: QuestionResponse[],
  nextQuestions: QuestionResponse[],
) {
  vi.mocked(api.getLearningUnits).mockResolvedValue({
    documentId: 'doc-1',
    units: [unit, nextUnit],
    total: 2,
  })
  vi.mocked(api.getQuestions).mockImplementation(async (learningUnitId) => ({
    learningUnitId,
    questions: learningUnitId === nextUnit.id ? nextQuestions : firstQuestions,
    total: learningUnitId === nextUnit.id ? nextQuestions.length : firstQuestions.length,
  }))
}

function mockPracticeSession(
  questions: QuestionResponse[],
  answeredCount: number,
  selectionReason: NextPracticeQuestionResponse['selectionReason'] = 'unseen',
) {
  vi.mocked(api.getQuestions).mockResolvedValue({
    learningUnitId: unit.id,
    questions,
    total: questions.length,
  })
  vi.mocked(api.getNextPracticeQuestion).mockResolvedValue({
    learningUnitId: unit.id,
    question: questions[0] ?? null,
    selectionReason,
    answeredCount,
    total: questions.length,
  })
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
  // 学习单元列表区块是 `section[aria-labelledby="units-heading"]`（页面不再自带
  // `main`，壳才是唯一 landmark，UX 审计 F6）。按区块限定作用域，避免匹配到
  // 右侧详情面板里的同标题点。
  const units = await screen.findByRole('region', { name: '学习单元' })
  const heading = await within(units).findByRole('heading', { name: title })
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

it('keeps the real workbench inside the unpadded full-width Shell contract', async () => {
  mockPracticeSession(practiceQuestions(1), 0)
  const { container } = render(<MemoryRouter initialEntries={[{ pathname: '/study/doc-1', state: { unitId: unit.id } }]}>
    <Routes><Route element={<AppShell />}><Route path="/study/:documentId" element={<StudyWorkbenchPage />} /></Route></Routes>
  </MemoryRouter>)
  await screen.findByRole('button', { name: '提交答案' })
  const outlet = container.querySelector('#main-content > div')!
  expect(outlet).toHaveClass('w-full', 'min-w-0')
  expect(outlet.className).not.toMatch(/(?:^|\s)(?:\w+:)?-m[xy]-/)
  expect(outlet.querySelector('header')).not.toBeNull()
  expect(outlet.querySelector('footer')).not.toBeNull()
  expect(within(outlet as HTMLElement).getByRole('link', { name: '阅读完整正文' })).toHaveAttribute('href', '/read/doc-1/lu-1')
})

it('keeps every unit reachable in a bounded menu and closes it without altering selection semantics', async () => {
  const user = userEvent.setup()
  const units = Array.from({ length: 18 }, (_, index) => ({ ...unit, id: index ? `lu-${index + 1}` : unit.id, title: `学习单元 ${index + 1} · ${'LongTitle'.repeat(30)}` }))
  const original = structuredClone(units)
  vi.mocked(api.getLearningUnits).mockResolvedValue({ documentId: document.id, units, total: units.length })
  mockPracticeSession(practiceQuestions(20), 0)
  const { container } = renderPracticeWorkbench()
  const trigger = await screen.findByRole('button', { name: /当前单元.*查看全部单元/ })
  expect(trigger).toHaveAttribute('aria-expanded', 'false')
  await user.click(trigger)
  expect(trigger).toHaveAttribute('aria-expanded', 'true')
  const list = container.querySelector('#study-unit-list') as HTMLElement
  expect(trigger).toHaveAttribute('aria-controls', list.id)
  expect(list).toHaveClass('max-h-[min(24rem,50dvh)]', 'w-[min(18rem,calc(100vw-3.5rem))]', 'overflow-y-auto', 'left-0')
  expect(list.parentElement?.parentElement).toHaveClass('relative', 'flex-wrap')
  expect(within(list).getAllByRole('button')).toHaveLength(18)
  await user.click(within(list).getAllByRole('button')[17])
  await waitFor(() => expect(api.getQuestions).toHaveBeenLastCalledWith(units[17].id))
  expect(trigger).toHaveAttribute('aria-expanded', 'false')
  expect(container.querySelector('#study-unit-list')).toBeNull()
  await user.click(trigger)
  await user.click(trigger)
  expect(container.querySelector('#study-unit-list')).toBeNull()
  expect(units).toEqual(original)
})

it('lets all progress segments shrink without hiding the count or changing progress facts', async () => {
  mockPracticeSession(practiceQuestions(20), 7)
  renderPracticeWorkbench()
  await screen.findByRole('button', { name: '提交答案' })
  const progress = screen.getByRole('progressbar', { name: '本轮完成进度' })
  expect(progress).toHaveAttribute('aria-valuemax', '20')
  expect(progress).toHaveAttribute('aria-valuenow', '7')
  expect(progress).toHaveClass('min-w-0', 'flex-1')
  expect(progress.children).toHaveLength(20)
  for (const segment of progress.children) {
    expect(segment).toHaveClass('min-w-0', 'flex-1')
    expect(segment).not.toHaveClass('w-8')
  }
  expect(progress.parentElement).toHaveClass('min-w-0', 'flex-1')
  expect(progress.previousElementSibling).toHaveClass('shrink-0', 'whitespace-nowrap')
  expect(screen.getByText('PDF', { exact: true })).toHaveClass('shrink-0', 'whitespace-nowrap')
})

it.each(['getDocumentById', 'getLearningUnits', 'getQuestions'] as const)('wraps the complete %s error without clipping or changing its text', async (method) => {
  const message = 'TechnicalErrorIdentifier_'.repeat(20)
  vi.mocked(api[method]).mockRejectedValueOnce(new Error(message))
  const { container } = renderPracticeWorkbench()
  expect(await screen.findByText(message)).toHaveTextContent(message)
  expect(container.firstElementChild).toHaveClass('min-w-0', '[overflow-wrap:anywhere]')
  expect(container.firstElementChild?.className).not.toMatch(/overflow-hidden|truncate|line-clamp/)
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

  it('falls back to the no-task copy for a status outside the contract', async () => {
    // The page used to end its status ladder in an unconditional fallback; an
    // unexpected status must not render an empty panel.
    vi.mocked(api.getReviewTasks).mockResolvedValueOnce({
      documentId: 'doc-1',
      tasks: [{ ...task('pending'), status: 'archived' } as unknown as ReviewTaskResponse],
      total: 1,
    })
    renderWeaknessDetail()

    expect(await screen.findByText('薄弱点仍待验证')).toBeInTheDocument()
    expect(
      screen.getByText('尚未找到可用的复习任务，因此当前薄弱点尚未进入验证流程。'),
    ).toBeInTheDocument()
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

  it('blocks a superseded review-task deep link with the current-scope message', async () => {
    vi.mocked(api.getReviewTask).mockRejectedValueOnce(new ContentRevisionSupersededError())
    renderReviewWorkbench()

    expect(await screen.findByRole('link', { name: '返回复习队列' })).toBeInTheDocument()
    expect(screen.getByText('资料已重新解析，旧学习内容不能继续执行，请返回当前资料。')).toBeInTheDocument()
    expect(api.getReviewValidationQuestion).not.toHaveBeenCalled()
    expect(api.completeReviewTask).not.toHaveBeenCalled()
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
  it('shows an unknown validation as unobserved without claiming failure', async () => {
    const user = userEvent.setup()
    vi.mocked(api.getReviewTask).mockResolvedValue(task('awaiting_validation'))
    vi.mocked(api.submitReviewValidation).mockResolvedValue({
      reviewTaskId: 'review-1', attemptId: 'unknown-attempt', result: 'unknown',
      missingPoints: [], errorReason: '', taskStatus: 'awaiting_validation',
      validationCount: 1, validatedAt: '2026-07-21T00:03:00Z', replayed: false,
    })
    renderReviewWorkbench()
    await user.type(await screen.findByRole('textbox', { name: '验证答案' }), '无法判定的提交')
    await user.click(screen.getByRole('button', { name: '提交本轮验证' }))
    expect(await screen.findByText('本次未产生可判定结果')).toBeInTheDocument()
    expect(screen.queryByText('仍需复习')).not.toBeInTheDocument()
    expect(screen.queryByText(/任务已回到待复习/)).not.toBeInTheDocument()
  })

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

  it('shows a committed historical replay without fetching or reactivating its task', async () => {
    const user = userEvent.setup()
    vi.mocked(api.getReviewTask).mockResolvedValueOnce(task('awaiting_validation'))
    vi.mocked(api.submitReviewValidation).mockResolvedValue({
      reviewTaskId: 'review-1',
      attemptId: 'attempt-before-reprocess',
      result: 'correct',
      missingPoints: [],
      errorReason: '',
      taskStatus: 'validated',
      validationCount: 1,
      validatedAt: '2026-07-21T00:03:00Z',
      replayed: true,
      historical: true,
    })
    renderReviewWorkbench()

    await user.type(await screen.findByRole('textbox', { name: '验证答案' }), '已提交的答案')
    await user.click(screen.getByRole('button', { name: '提交本轮验证' }))

    expect(await screen.findByText('本轮验证通过')).toBeInTheDocument()
    expect(screen.getByText(/该结果来自资料重新解析前已提交的验证/)).toBeInTheDocument()
    expect(screen.getByText(/旧任务不会恢复为当前任务/)).toBeInTheDocument()
    expect(screen.queryByText(/本次新作答判定正确/)).not.toBeInTheDocument()
    expect(api.getReviewTask).toHaveBeenCalledTimes(1)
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

  it('falls back to the pending copy when a stale replay reports an unknown status', async () => {
    const user = userEvent.setup()
    const unexpectedTask = {
      ...task('pending'),
      status: 'archived',
    } as unknown as ReviewTaskResponse
    vi.mocked(api.getReviewTask)
      .mockResolvedValueOnce(task('awaiting_validation'))
      .mockResolvedValueOnce(unexpectedTask)
    vi.mocked(api.submitReviewValidation).mockResolvedValue({
      reviewTaskId: 'review-1',
      attemptId: 'attempt-replayed',
      result: 'unknown',
      missingPoints: [],
      errorReason: '',
      taskStatus: 'pending',
      validationCount: 1,
      validatedAt: '2026-07-21T00:03:00Z',
      replayed: true,
    })
    renderReviewWorkbench()

    await user.type(await screen.findByRole('textbox', { name: '验证答案' }), '旧轮次答案')
    await user.click(screen.getByRole('button', { name: '提交本轮验证' }))

    expect(await screen.findByText('任务状态已进入其他轮次')).toBeInTheDocument()
    expect(screen.getByText(/当前任务仍需复习/)).toBeInTheDocument()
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
  it('keeps an old local selection explicit instead of choosing the current unit by position', async () => {
    vi.mocked(api.getLearningUnits).mockResolvedValue({
      documentId: 'doc-1',
      units: [unit],
      total: 1,
    })
    render(
      <MemoryRouter initialEntries={[{
        pathname: '/study/doc-1',
        state: { unitId: staleUnit.id },
      }]}
      >
        <Routes>
          <Route path="/study/:documentId" element={<StudyWorkbenchPage />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('之前选择的学习单元已失效')).toBeInTheDocument()
    expect(screen.getByText(/旧学习单元不能继续执行/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '返回学习地图' })).toHaveAttribute('href', '/analysis/doc-1')
    expect(api.getQuestions).not.toHaveBeenCalled()
  })

  it.each([
    [0, '0%', 0],
    [1, '20%', 1],
    [5, '100%', 5],
    [-1, '0%', 0],
    [6, '100%', 5],
  ] as const)('renders completed count %i out of five as %s', async (
    answeredCount,
    expectedPercent,
    expectedCompletedCount,
  ) => {
    mockPracticeSession(
      practiceQuestions(5),
      answeredCount,
      answeredCount === 5 ? 'completed_review' : 'unseen',
    )

    renderPracticeWorkbench()

    await screen.findByRole('textbox')
    expect(screen.getByText(expectedPercent)).toBeInTheDocument()
    expect(screen.getAllByText('本轮 1 / 5')).toHaveLength(2)
    const segmentedProgress = screen.getByRole('progressbar', { name: '本轮完成进度' })
    expect(segmentedProgress).toHaveAttribute('aria-valuenow', String(expectedCompletedCount))
    expect(segmentedProgress).toHaveAttribute(
      'aria-valuetext',
      `已完成 ${expectedCompletedCount} / 5 题`,
    )
    expect(Array.from(segmentedProgress.children).filter((segment) => (
      segment.classList.contains('bg-[var(--primary)]')
    ))).toHaveLength(expectedCompletedCount)
  })

  it('shows unavailable progress when persisted completion cannot be loaded', async () => {
    const questions = practiceQuestions(5)
    vi.mocked(api.getQuestions).mockResolvedValue({
      learningUnitId: unit.id,
      questions,
      total: questions.length,
    })
    vi.mocked(api.getNextPracticeQuestion).mockRejectedValue(new Error('进度读取失败'))

    renderPracticeWorkbench()

    await screen.findByRole('textbox')
    expect(screen.getByText('—')).toBeInTheDocument()
    expect(screen.queryByText('0%')).not.toBeInTheDocument()
    const segmentedProgress = screen.getByRole('progressbar', { name: '本轮完成进度' })
    expect(segmentedProgress).not.toHaveAttribute('aria-valuenow')
    expect(Array.from(segmentedProgress.children).some((segment) => (
      segment.classList.contains('bg-[var(--primary)]')
    ))).toBe(false)
  })

  it('does not fall back to another stale local question after a revision conflict', async () => {
    const user = userEvent.setup()
    const questions = practiceQuestions(3)
    vi.mocked(api.getQuestions).mockResolvedValue({
      learningUnitId: unit.id,
      questions,
      total: questions.length,
    })
    vi.mocked(api.getNextPracticeQuestion)
      .mockResolvedValueOnce({
        learningUnitId: unit.id,
        question: questions[0],
        selectionReason: 'unseen',
        answeredCount: 0,
        total: questions.length,
      })
      .mockRejectedValueOnce(new ContentRevisionSupersededError())
    vi.mocked(api.submitAnswer).mockResolvedValueOnce({
      attemptId: 'attempt-current-before-reprocess',
      result: 'correct',
      missingPoints: [],
      errorReason: '',
      weaknessItemId: null,
      evaluation: {},
      explanation: '本次答案已保存',
      sourceRefs: [],
    })
    renderPracticeWorkbench()

    const input = await screen.findByRole('textbox')
    await user.type(input, '本次答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByText('本次答案已保存')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '下一题' }))

    expect(await screen.findByText('本次作答已保存')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('结果：回答正确')
    expect(screen.getByRole('link', { name: '返回当前学习地图' })).toHaveAttribute('href', '/analysis/doc-1')
    expect(api.getNextPracticeQuestion).toHaveBeenCalledTimes(2)
    expect(api.submitAnswer).toHaveBeenCalledTimes(1)
  })

  it('keeps a committed answer successful when its follow-up weakness read is superseded', async () => {
    const user = userEvent.setup()
    const questions = practiceQuestions(1)
    mockPracticeSession(questions, 0)
    vi.mocked(api.submitAnswer).mockResolvedValueOnce({
      attemptId: 'attempt-committed',
      result: 'wrong',
      missingPoints: ['关键定义'],
      errorReason: '未说明定义',
      weaknessItemId: 'weakness-historical',
      evaluation: {},
      explanation: '已保存的作答反馈',
      sourceRefs: [],
    })
    vi.mocked(api.getWeaknessDetail).mockRejectedValueOnce(new ContentRevisionSupersededError())
    renderPracticeWorkbench()

    const input = await screen.findByRole('textbox')
    await user.type(input, '我的回答')
    await user.click(screen.getByRole('button', { name: '提交答案' }))

    expect(await screen.findByText('已保存的作答反馈')).toBeInTheDocument()
    expect(screen.getByText('结果：回答有误')).toBeInTheDocument()
    expect(api.submitAnswer).toHaveBeenCalledTimes(1)
  })

  it('keeps submitted Question A isolated while the next question is pending', async () => {
    const user = userEvent.setup()
    const questions = practiceQuestions(5)
    let resolveOldWeakness!: (weakness: WeaknessItemResponse) => void
    const oldWeakness = new Promise<WeaknessItemResponse>((resolve) => {
      resolveOldWeakness = resolve
    })
    let resolveNext!: (result: NextPracticeQuestionResponse) => void
    const pendingNext = new Promise<NextPracticeQuestionResponse>((resolve) => {
      resolveNext = resolve
    })
    vi.mocked(api.getQuestions).mockResolvedValue({
      learningUnitId: unit.id,
      questions,
      total: questions.length,
    })
    vi.mocked(api.getNextPracticeQuestion)
      .mockResolvedValueOnce({
        learningUnitId: unit.id,
        question: questions[0],
        selectionReason: 'unseen',
        answeredCount: 0,
        total: questions.length,
      })
      .mockReturnValueOnce(pendingNext)
    vi.mocked(api.submitAnswer).mockResolvedValueOnce({
      attemptId: 'attempt-question-a',
      result: 'wrong',
      missingPoints: ['Question A 的遗漏'],
      errorReason: 'Question A 的错误',
      weaknessItemId: 'weakness-question-a',
      evaluation: {},
      explanation: 'Question A 旧题反馈',
      sourceRefs: [],
    })
    vi.mocked(api.getWeaknessDetail).mockReturnValue(oldWeakness)

    renderPracticeWorkbench()

    const input = await screen.findByRole('textbox')
    await user.type(input, 'Question A 答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByText('Question A 旧题反馈')).toBeInTheDocument()
    await waitFor(() => expect(api.getWeaknessDetail).toHaveBeenCalledWith('weakness-question-a'))

    const nextButton = screen.getByRole('button', { name: '下一题' })
    await user.click(nextButton)
    await waitFor(() => expect(api.getNextPracticeQuestion).toHaveBeenCalledTimes(2))

    expect(nextButton).toBeDisabled()
    expect(screen.getByText('Question A 旧题反馈')).toBeInTheDocument()
    // U2: a pending next-question request keeps the last valid progress.
    expect(screen.getByText('20%')).toBeInTheDocument()
    const staleAnswerInput = screen.queryByRole('textbox')

    await user.click(nextButton)
    if (staleAnswerInput) {
      await user.type(staleAnswerInput, '不应提交的旧题答案')
      await user.click(screen.getByRole('button', { name: '提交答案' }))
    }
    expect(staleAnswerInput).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '重新作答' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: '重新作答' }))
    expect(api.submitAnswer).toHaveBeenCalledTimes(1)
    expect(api.getNextPracticeQuestion).toHaveBeenCalledTimes(2)
    expect(api.submitAnswer).toHaveBeenCalledWith(
      questions[0].id,
      'Question A 答案',
      { text: 'Question A 答案' },
      undefined,
      expect.any(String),
    )

    await act(async () => {
      resolveNext({
        learningUnitId: unit.id,
        question: questions[1],
        selectionReason: 'unseen',
        answeredCount: 1,
        total: questions.length,
      })
    })

    expect(await screen.findByText('学习单元 01 · 核心概念第 2 题。')).toBeInTheDocument()
    expect(screen.queryByText('Question A 旧题反馈')).not.toBeInTheDocument()

    await act(async () => {
      resolveOldWeakness({
        id: 'weakness-question-a',
        documentId: 'doc-1',
        learningUnitId: unit.id,
        questionId: questions[0].id,
        attemptId: 'attempt-question-a',
        concept: 'Question A 旧薄弱点',
        missingPoint: '旧题遗漏',
        errorReason: '旧题错误',
        sourceRefs: [],
        reviewStatus: 'pending',
      })
    })

    expect(screen.queryByText('Question A 旧题反馈')).not.toBeInTheDocument()
    expect(screen.queryByText('Question A 旧薄弱点')).not.toBeInTheDocument()
  })

  it('resets practice state when returning from review with a pending next-question request', async () => {
    const user = userEvent.setup()
    const questions = practiceQuestions(5)
    let resolveOldNext!: (result: NextPracticeQuestionResponse) => void
    const oldNext = new Promise<NextPracticeQuestionResponse>((resolve) => {
      resolveOldNext = resolve
    })
    let nextCalls = 0
    vi.mocked(api.getQuestions).mockResolvedValue({
      learningUnitId: unit.id,
      questions,
      total: questions.length,
    })
    vi.mocked(api.getNextPracticeQuestion).mockImplementation((learningUnitId) => {
      nextCalls += 1
      if (nextCalls === 2) return oldNext
      return Promise.resolve({
        learningUnitId,
        question: questions[0],
        selectionReason: 'unseen',
        answeredCount: 0,
        total: questions.length,
      })
    })
    vi.mocked(api.submitAnswer).mockResolvedValueOnce({
      attemptId: 'attempt-before-review',
      result: 'wrong',
      missingPoints: ['回看前的旧题遗漏'],
      errorReason: '回看前的旧题错误',
      weaknessItemId: null,
      evaluation: {},
      explanation: '回看前的旧题反馈',
      sourceRefs: [],
    })

    renderPracticeReviewSwitchWorkbench()

    const input = await screen.findByRole('textbox')
    await user.type(input, '回看前的旧题答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByText('回看前的旧题反馈')).toBeInTheDocument()

    const nextButton = screen.getByRole('button', { name: '下一题' })
    await user.click(nextButton)
    await waitFor(() => expect(api.getNextPracticeQuestion).toHaveBeenCalledTimes(2))
    expect(nextButton).toBeDisabled()
    expect(screen.getByRole('button', { name: '重新作答' })).toBeDisabled()

    await user.click(screen.getByRole('button', { name: '进入复习任务' }))
    expect(await screen.findByText('复习任务 · 回看学习单元')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '返回练习' }))
    const restoredInput = await screen.findByRole('textbox')
    await waitFor(() => expect(api.getNextPracticeQuestion).toHaveBeenCalledTimes(3))

    expect(await screen.findByText('学习单元 01 · 核心概念第 1 题。')).toBeInTheDocument()
    expect(restoredInput).toBeEnabled()
    expect(screen.getByRole('button', { name: '提交答案' })).toBeDisabled()
    await user.type(restoredInput, '回到练习后的新答案')
    expect(screen.getByRole('button', { name: '提交答案' })).toBeEnabled()
    expect(screen.getByRole('button', { name: '下一题' })).toBeDisabled()
    expect(screen.getByText('0%')).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: '本轮完成进度' })).toHaveAttribute(
      'aria-valuenow',
      '0',
    )
    expect(screen.queryByText('回看前的旧题反馈')).not.toBeInTheDocument()
    expect(screen.queryByText('回看前的旧题遗漏')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '重新作答' })).not.toBeInTheDocument()

    await act(async () => {
      resolveOldNext({
        learningUnitId: unit.id,
        question: questions[4],
        selectionReason: 'completed_review',
        answeredCount: questions.length,
        total: questions.length,
      })
    })

    expect(screen.getByText('学习单元 01 · 核心概念第 1 题。')).toBeInTheDocument()
    expect(screen.getByText('0%')).toBeInTheDocument()
    expect(screen.queryByText('100%')).not.toBeInTheDocument()
  })

  it('clears weakness queue confirmation when switching learning units', async () => {
    const user = userEvent.setup()
    const firstQuestions = practiceQuestions(5)
    const nextQuestions = practiceQuestionsForUnit(nextUnit, 5, 'next-unit-question')
    mockSwitchablePracticeUnits(firstQuestions, nextQuestions)
    vi.mocked(api.getNextPracticeQuestion).mockImplementation(async (learningUnitId) => ({
      learningUnitId,
      question: learningUnitId === nextUnit.id ? nextQuestions[0] : firstQuestions[0],
      selectionReason: 'unseen',
      answeredCount: 0,
      total: 5,
    }))
    vi.mocked(api.submitAnswer)
      .mockResolvedValueOnce({
        attemptId: 'attempt-unit-a',
        result: 'wrong',
        missingPoints: ['单元 A 的遗漏'],
        errorReason: '单元 A 的错误',
        weaknessItemId: 'weakness-unit-a',
        evaluation: {},
        explanation: '单元 A 反馈',
        sourceRefs: [],
      })
      .mockResolvedValueOnce({
        attemptId: 'attempt-unit-b',
        result: 'wrong',
        missingPoints: ['单元 B 的遗漏'],
        errorReason: '单元 B 的错误',
        weaknessItemId: 'weakness-unit-b',
        evaluation: {},
        explanation: '单元 B 反馈',
        sourceRefs: [],
      })
    vi.mocked(api.getWeaknessDetail)
      .mockResolvedValueOnce({
        id: 'weakness-unit-a',
        documentId: 'doc-1',
        learningUnitId: unit.id,
        questionId: firstQuestions[0].id,
        attemptId: 'attempt-unit-a',
        concept: '单元 A 薄弱点',
        missingPoint: '单元 A 遗漏',
        errorReason: '单元 A 错误',
        sourceRefs: [],
        reviewStatus: 'pending',
      })
      .mockResolvedValueOnce({
        id: 'weakness-unit-b',
        documentId: 'doc-1',
        learningUnitId: nextUnit.id,
        questionId: nextQuestions[0].id,
        attemptId: 'attempt-unit-b',
        concept: '单元 B 薄弱点',
        missingPoint: '单元 B 遗漏',
        errorReason: '单元 B 错误',
        sourceRefs: [],
        reviewStatus: 'pending',
      })

    renderSwitchablePracticeWorkbench()

    const firstInput = await screen.findByRole('textbox')
    await user.type(firstInput, '单元 A 答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByText('单元 A 反馈')).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: '查看已有复习队列' })).toBeEnabled()
    expect(screen.queryByText('✓ 已加入复习队列')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '切换测试单元' }))
    const secondInput = await screen.findByRole('textbox')
    expect(await screen.findByText('学习单元 02 · 后续概念第 1 题。')).toBeInTheDocument()
    expect(screen.queryByText('✓ 已加入复习队列')).not.toBeInTheDocument()

    await user.type(secondInput, '单元 B 答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByText('单元 B 反馈')).toBeInTheDocument()
    await user.click(await screen.findByRole('button', { name: '查看已有复习队列' }))
    expect(await screen.findByText('已有复习队列页面')).toBeInTheDocument()
    expect(screen.queryByText('✓ 已加入复习队列')).not.toBeInTheDocument()
  })

  it('ignores a rejected progress read after switching to another learning unit', async () => {
    const user = userEvent.setup()
    const firstQuestions = practiceQuestions(5)
    const nextQuestions = practiceQuestionsForUnit(nextUnit, 5, 'next-question')
    let rejectFirstProgress!: (reason: Error) => void
    const firstProgress = new Promise<NextPracticeQuestionResponse>((_, reject) => {
      rejectFirstProgress = reject
    })
    mockSwitchablePracticeUnits(firstQuestions, nextQuestions)
    vi.mocked(api.getNextPracticeQuestion).mockImplementation((learningUnitId) => (
      learningUnitId === unit.id
        ? firstProgress
        : Promise.resolve({
            learningUnitId: nextUnit.id,
            question: nextQuestions[1],
            selectionReason: 'unseen',
            answeredCount: 1,
            total: 5,
          })
    ))

    renderSwitchablePracticeWorkbench()

    await waitFor(() => expect(api.getNextPracticeQuestion).toHaveBeenCalledWith(unit.id))
    await user.click(screen.getByRole('button', { name: '切换测试单元' }))
    expect(await screen.findByText('学习单元 02 · 后续概念第 2 题。')).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()

    await act(async () => {
      rejectFirstProgress(new Error('旧单元进度读取失败'))
    })

    expect(screen.getByText('学习单元 02 · 后续概念第 2 题。')).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()
    expect(screen.queryByText('—')).not.toBeInTheDocument()
  })

  it('ignores an old answer submission after switching to another learning unit', async () => {
    const user = userEvent.setup()
    const firstQuestions = practiceQuestions(5)
    const nextQuestions = practiceQuestionsForUnit(nextUnit, 5, 'next-question')
    let resolveOldSubmission!: (result: AnswerSubmitResponse) => void
    const oldSubmission = new Promise<AnswerSubmitResponse>((resolve) => {
      resolveOldSubmission = resolve
    })
    let resolveNewSubmission!: (result: AnswerSubmitResponse) => void
    const newSubmission = new Promise<AnswerSubmitResponse>((resolve) => {
      resolveNewSubmission = resolve
    })
    mockSwitchablePracticeUnits(firstQuestions, nextQuestions)
    vi.mocked(api.getNextPracticeQuestion).mockImplementation(async (learningUnitId) => ({
      learningUnitId,
      question: learningUnitId === nextUnit.id ? nextQuestions[1] : firstQuestions[0],
      selectionReason: 'unseen',
      answeredCount: learningUnitId === nextUnit.id ? 1 : 0,
      total: 5,
    }))
    vi.mocked(api.submitAnswer)
      .mockReturnValueOnce(oldSubmission)
      .mockReturnValueOnce(newSubmission)

    renderSwitchablePracticeWorkbench()

    const firstInput = await screen.findByRole('textbox')
    await user.type(firstInput, '旧单元答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(api.submitAnswer).toHaveBeenCalledTimes(1))

    await user.click(screen.getByRole('button', { name: '切换测试单元' }))
    expect(await screen.findByText('学习单元 02 · 后续概念第 2 题。')).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()

    const nextInput = screen.getByRole('textbox')
    await user.type(nextInput, '新单元答案')
    expect(screen.getByRole('button', { name: '提交答案' })).toBeEnabled()
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(api.submitAnswer).toHaveBeenCalledTimes(2))
    expect(screen.getByRole('button', { name: '提交中...' })).toBeDisabled()

    await act(async () => {
      resolveOldSubmission({
        attemptId: 'old-attempt',
        result: 'correct',
        missingPoints: [],
        errorReason: '',
        weaknessItemId: null,
        evaluation: {},
        explanation: '不应显示的旧单元反馈',
        sourceRefs: [],
      })
    })

    expect(screen.getByText('学习单元 02 · 后续概念第 2 题。')).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()
    expect(screen.queryByText('不应显示的旧单元反馈')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '提交中...' })).toBeDisabled()

    await act(async () => {
      resolveNewSubmission({
        attemptId: 'new-attempt',
        result: 'correct',
        missingPoints: [],
        errorReason: '',
        weaknessItemId: null,
        evaluation: {},
        explanation: '新单元反馈',
        sourceRefs: [],
      })
    })

    expect(screen.getByText('新单元反馈')).toBeInTheDocument()
    expect(screen.getByText('40%')).toBeInTheDocument()
  })

  it('ignores an old answer submission error after switching to another learning unit', async () => {
    const user = userEvent.setup()
    const firstQuestions = practiceQuestions(5)
    const nextQuestions = practiceQuestionsForUnit(nextUnit, 5, 'next-question')
    let rejectOldSubmission!: (reason: Error) => void
    const oldSubmission = new Promise<AnswerSubmitResponse>((_, reject) => {
      rejectOldSubmission = reject
    })
    mockSwitchablePracticeUnits(firstQuestions, nextQuestions)
    vi.mocked(api.getNextPracticeQuestion).mockImplementation(async (learningUnitId) => ({
      learningUnitId,
      question: learningUnitId === nextUnit.id ? nextQuestions[1] : firstQuestions[0],
      selectionReason: 'unseen',
      answeredCount: learningUnitId === nextUnit.id ? 1 : 0,
      total: 5,
    }))
    vi.mocked(api.submitAnswer).mockReturnValue(oldSubmission)

    renderSwitchablePracticeWorkbench()

    const firstInput = await screen.findByRole('textbox')
    await user.type(firstInput, '旧单元答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(api.submitAnswer).toHaveBeenCalledTimes(1))

    await user.click(screen.getByRole('button', { name: '切换测试单元' }))
    expect(await screen.findByText('学习单元 02 · 后续概念第 2 题。')).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()

    await act(async () => {
      rejectOldSubmission(new Error('不应显示的旧单元提交错误'))
    })

    expect(screen.getByText('学习单元 02 · 后续概念第 2 题。')).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()
    expect(screen.queryByText('不应显示的旧单元提交错误')).not.toBeInTheDocument()
  })

  it('invalidates a pending weakness read when moving to the next question', async () => {
    const user = userEvent.setup()
    const questions = practiceQuestions(5)
    let resolveOldWeakness!: (weakness: WeaknessItemResponse) => void
    const oldWeakness = new Promise<WeaknessItemResponse>((resolve) => {
      resolveOldWeakness = resolve
    })
    let nextCalls = 0
    vi.mocked(api.getQuestions).mockResolvedValue({
      learningUnitId: unit.id,
      questions,
      total: questions.length,
    })
    vi.mocked(api.getNextPracticeQuestion).mockImplementation(async () => {
      nextCalls += 1
      return {
        learningUnitId: unit.id,
        question: questions[nextCalls === 1 ? 0 : 1],
        selectionReason: 'unseen',
        answeredCount: nextCalls === 1 ? 0 : 1,
        total: questions.length,
      }
    })
    vi.mocked(api.submitAnswer)
      .mockResolvedValueOnce({
        attemptId: 'attempt-with-slow-weakness',
        result: 'wrong',
        missingPoints: ['旧题遗漏'],
        errorReason: '旧题错误',
        weaknessItemId: 'old-weakness',
        evaluation: {},
        explanation: '旧题反馈',
        sourceRefs: [],
      })
      .mockResolvedValueOnce({
        attemptId: 'next-attempt',
        result: 'correct',
        missingPoints: [],
        errorReason: '',
        weaknessItemId: null,
        evaluation: {},
        explanation: '新题反馈',
        sourceRefs: [],
      })
    vi.mocked(api.getWeaknessDetail).mockReturnValue(oldWeakness)

    renderPracticeWorkbench()

    const firstInput = await screen.findByRole('textbox')
    await user.type(firstInput, '第一题答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    await user.click(await screen.findByRole('button', { name: '下一题' }))

    const nextInput = await screen.findByRole('textbox')
    expect(screen.getByText('学习单元 01 · 核心概念第 2 题。')).toBeInTheDocument()
    await user.type(nextInput, '第二题答案')
    expect(screen.getByRole('button', { name: '提交答案' })).toBeEnabled()
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByText('新题反馈')).toBeInTheDocument()

    await act(async () => {
      resolveOldWeakness({
        id: 'old-weakness',
        documentId: 'doc-1',
        learningUnitId: unit.id,
        questionId: questions[0].id,
        attemptId: 'attempt-with-slow-weakness',
        concept: '不应显示的旧题薄弱点',
        missingPoint: '旧题遗漏',
        errorReason: '旧题错误',
        sourceRefs: [],
        reviewStatus: 'pending',
      })
    })

    expect(screen.getByText('新题反馈')).toBeInTheDocument()
    expect(screen.getByText('40%')).toBeInTheDocument()
    expect(screen.queryByText('不应显示的旧题薄弱点')).not.toBeInTheDocument()
  })

  it('invalidates a pending weakness read when retrying the same question', async () => {
    const user = userEvent.setup()
    const questions = practiceQuestions(5)
    let resolveOldWeakness!: (weakness: WeaknessItemResponse) => void
    const oldWeakness = new Promise<WeaknessItemResponse>((resolve) => {
      resolveOldWeakness = resolve
    })
    mockPracticeSession(questions, 0)
    vi.mocked(api.submitAnswer)
      .mockResolvedValueOnce({
        attemptId: 'attempt-before-retry',
        result: 'wrong',
        missingPoints: ['旧题遗漏'],
        errorReason: '旧题错误',
        weaknessItemId: 'old-retry-weakness',
        evaluation: {},
        explanation: '重试前反馈',
        sourceRefs: [],
      })
      .mockResolvedValueOnce({
        attemptId: 'attempt-after-retry',
        result: 'correct',
        missingPoints: [],
        errorReason: '',
        weaknessItemId: null,
        evaluation: {},
        explanation: '重试后反馈',
        sourceRefs: [],
      })
    vi.mocked(api.getWeaknessDetail).mockReturnValue(oldWeakness)

    renderPracticeWorkbench()

    const firstInput = await screen.findByRole('textbox')
    await user.type(firstInput, '第一题答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    await user.click(await screen.findByRole('button', { name: '重新作答' }))

    const retryInput = await screen.findByRole('textbox')
    await user.clear(retryInput)
    await user.type(retryInput, '修正后的答案')
    expect(screen.getByRole('button', { name: '提交答案' })).toBeEnabled()
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByText('重试后反馈')).toBeInTheDocument()

    await act(async () => {
      resolveOldWeakness({
        id: 'old-retry-weakness',
        documentId: 'doc-1',
        learningUnitId: unit.id,
        questionId: questions[0].id,
        attemptId: 'attempt-before-retry',
        concept: '不应显示的重试前薄弱点',
        missingPoint: '旧题遗漏',
        errorReason: '旧题错误',
        sourceRefs: [],
        reviewStatus: 'pending',
      })
    })

    expect(screen.getByText('重试后反馈')).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()
    expect(screen.queryByText('不应显示的重试前薄弱点')).not.toBeInTheDocument()
  })

  it('ignores an old submission after switching away and back to the same question', async () => {
    const user = userEvent.setup()
    const firstQuestions = practiceQuestions(5)
    const nextQuestions = practiceQuestionsForUnit(nextUnit, 5, 'next-question')
    let resolveOldSubmission!: (result: AnswerSubmitResponse) => void
    const oldSubmission = new Promise<AnswerSubmitResponse>((resolve) => {
      resolveOldSubmission = resolve
    })
    mockSwitchablePracticeUnits(firstQuestions, nextQuestions)
    vi.mocked(api.getNextPracticeQuestion).mockImplementation(async (learningUnitId) => ({
      learningUnitId,
      question: learningUnitId === nextUnit.id ? nextQuestions[1] : firstQuestions[0],
      selectionReason: 'unseen',
      answeredCount: learningUnitId === nextUnit.id ? 1 : 0,
      total: 5,
    }))
    vi.mocked(api.submitAnswer).mockReturnValue(oldSubmission)

    renderSwitchablePracticeWorkbench()

    const firstInput = await screen.findByRole('textbox')
    await user.type(firstInput, '旧 generation 答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(api.submitAnswer).toHaveBeenCalledTimes(1))

    await user.click(screen.getByRole('button', { name: '切换测试单元' }))
    await screen.findByText('学习单元 02 · 后续概念第 2 题。')
    await user.click(screen.getByRole('button', { name: '返回原测试单元' }))
    expect(await screen.findByText('学习单元 01 · 核心概念第 1 题。')).toBeInTheDocument()
    expect(screen.getByText('0%')).toBeInTheDocument()

    await act(async () => {
      resolveOldSubmission({
        attemptId: 'old-generation-attempt',
        result: 'correct',
        missingPoints: [],
        errorReason: '',
        weaknessItemId: null,
        evaluation: {},
        explanation: '不应显示的旧 generation 反馈',
        sourceRefs: [],
      })
    })

    expect(screen.getByText('学习单元 01 · 核心概念第 1 题。')).toBeInTheDocument()
    expect(screen.getByText('0%')).toBeInTheDocument()
    expect(screen.queryByText('不应显示的旧 generation 反馈')).not.toBeInTheDocument()
  })

  it('ignores an old next-question response after switching to another learning unit', async () => {
    const user = userEvent.setup()
    const firstQuestions = practiceQuestions(5)
    const nextQuestions = practiceQuestionsForUnit(nextUnit, 5, 'next-question')
    let resolveOldNext!: (result: NextPracticeQuestionResponse) => void
    const oldNext = new Promise<NextPracticeQuestionResponse>((resolve) => {
      resolveOldNext = resolve
    })
    let firstUnitNextCalls = 0
    mockSwitchablePracticeUnits(firstQuestions, nextQuestions)
    vi.mocked(api.getNextPracticeQuestion).mockImplementation((learningUnitId) => {
      if (learningUnitId === nextUnit.id) {
        return Promise.resolve({
          learningUnitId,
          question: nextQuestions[1],
          selectionReason: 'unseen',
          answeredCount: 1,
          total: 5,
        })
      }
      firstUnitNextCalls += 1
      if (firstUnitNextCalls === 2) return oldNext
      return Promise.resolve({
            learningUnitId,
            question: firstQuestions[0],
            selectionReason: 'unseen',
            answeredCount: 0,
            total: 5,
          })
    })
    vi.mocked(api.submitAnswer).mockResolvedValue({
      attemptId: 'first-attempt',
      result: 'correct',
      missingPoints: [],
      errorReason: '',
      weaknessItemId: null,
      evaluation: {},
      explanation: '',
      sourceRefs: [],
    })

    renderSwitchablePracticeWorkbench()

    const firstInput = await screen.findByRole('textbox')
    await user.type(firstInput, '第一题答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    await user.click(await screen.findByRole('button', { name: '下一题' }))
    await waitFor(() => expect(firstUnitNextCalls).toBe(2))
    // U2: a pending next-question request keeps the last valid progress.
    expect(screen.getByText('20%')).toBeInTheDocument()
    expect(screen.queryByText('—')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '切换测试单元' }))
    expect(await screen.findByText('学习单元 02 · 后续概念第 2 题。')).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '返回原测试单元' }))
    expect(await screen.findByText('学习单元 01 · 核心概念第 1 题。')).toBeInTheDocument()
    expect(screen.getByText('0%')).toBeInTheDocument()

    await act(async () => {
      resolveOldNext({
        learningUnitId: unit.id,
        question: firstQuestions[4],
        selectionReason: 'completed_review',
        answeredCount: 5,
        total: 5,
      })
    })

    expect(screen.getByText('学习单元 01 · 核心概念第 1 题。')).toBeInTheDocument()
    expect(screen.getByText('0%')).toBeInTheDocument()
    expect(screen.queryByText('100%')).not.toBeInTheDocument()
  })

  it('updates unseen-question progress after success, but not after failure or retry', async () => {
    const user = userEvent.setup()
    mockPracticeSession(practiceQuestions(5), 0)
    vi.mocked(api.submitAnswer)
      .mockRejectedValueOnce(new Error('提交答案失败'))
      .mockResolvedValue({
        attemptId: 'attempt-progress-1',
        result: 'correct',
        missingPoints: [],
        errorReason: '',
        weaknessItemId: null,
        evaluation: {},
        explanation: '',
        sourceRefs: [],
      })

    renderPracticeWorkbench()

    const input = await screen.findByRole('textbox')
    expect(screen.getByText('0%')).toBeInTheDocument()
    await user.type(input, '第一次答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))

    await screen.findByText('提交答案失败')
    expect(screen.getByText('0%')).toBeInTheDocument()
    expect(input).toHaveValue('第一次答案')

    await user.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(api.submitAnswer).toHaveBeenCalledTimes(2))
    expect(screen.getByText('20%')).toBeInTheDocument()

    await user.click(await screen.findByRole('button', { name: '重新作答' }))
    await screen.findByRole('textbox')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(api.submitAnswer).toHaveBeenCalledTimes(3))
    expect(screen.getByText('20%')).toBeInTheDocument()
  })

  it.each(['retry_wrong', 'completed_review'] as const)(
    'does not double-count a %s question',
    async (selectionReason) => {
      const user = userEvent.setup()
      const questions = practiceQuestions(5)
      vi.mocked(api.getQuestions).mockResolvedValue({
        learningUnitId: unit.id,
        questions,
        total: questions.length,
      })
      vi.mocked(api.getNextPracticeQuestion)
        .mockResolvedValueOnce({
          learningUnitId: unit.id,
          question: questions[0],
          selectionReason: 'unseen',
          answeredCount: 0,
          total: questions.length,
        })
        .mockResolvedValueOnce({
          learningUnitId: unit.id,
          question: questions[1],
          selectionReason,
          answeredCount: 1,
          total: questions.length,
        })
      vi.mocked(api.submitAnswer).mockResolvedValue({
        attemptId: 'attempt-progress-2',
        result: 'correct',
        missingPoints: [],
        errorReason: '',
        weaknessItemId: null,
        evaluation: {},
        explanation: '',
        sourceRefs: [],
      })

      renderPracticeWorkbench()

      const firstInput = await screen.findByRole('textbox')
      await user.type(firstInput, '第一题答案')
      await user.click(screen.getByRole('button', { name: '提交答案' }))
      await screen.findByRole('button', { name: '下一题' })
      expect(screen.getByText('20%')).toBeInTheDocument()

      await user.click(screen.getByRole('button', { name: '下一题' }))
      await waitFor(() => expect(api.getNextPracticeQuestion).toHaveBeenCalledTimes(2))
      expect(screen.getByText('第 2 / 5 题')).toBeInTheDocument()
      expect(screen.getByText('20%')).toBeInTheDocument()

      const secondInput = await screen.findByRole('textbox')
      await user.type(secondInput, '第二题答案')
      await user.click(screen.getByRole('button', { name: '提交答案' }))
      await waitFor(() => expect(api.submitAnswer).toHaveBeenCalledTimes(2))
      expect(screen.getByText('20%')).toBeInTheDocument()
    },
  )

  it('keeps the submitted question and progress when the next-question request fails', async () => {
    const user = userEvent.setup()
    const questions = practiceQuestions(5)
    vi.mocked(api.getQuestions).mockResolvedValue({
      learningUnitId: unit.id,
      questions,
      total: questions.length,
    })
    vi.mocked(api.getNextPracticeQuestion)
      .mockResolvedValueOnce({
        learningUnitId: unit.id,
        question: questions[0],
        selectionReason: 'unseen',
        answeredCount: 0,
        total: questions.length,
      })
      .mockRejectedValueOnce(new Error('下一题进度读取失败'))
      .mockResolvedValueOnce({
        learningUnitId: unit.id,
        question: questions[1],
        selectionReason: 'unseen',
        answeredCount: 1,
        total: questions.length,
      })
    vi.mocked(api.submitAnswer).mockResolvedValue({
      attemptId: 'attempt-progress-fallback',
      result: 'correct',
      missingPoints: [],
      errorReason: '',
      weaknessItemId: null,
      evaluation: {},
      explanation: '',
      sourceRefs: [],
    })

    renderPracticeWorkbench()

    const firstInput = await screen.findByRole('textbox')
    await user.type(firstInput, '第一题答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    await screen.findByRole('button', { name: '下一题' })
    expect(screen.getByText('20%')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '下一题' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('下一题进度读取失败')
    // U2: a failed fetch leaves the submitted question, feedback and progress in place.
    expect(screen.getByText('第 1 / 5 题')).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()
    expect(screen.queryByText('第 2 / 5 题')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '重新作答' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '重试获取下一题' }))
    expect(await screen.findByText('第 2 / 5 题')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()
    // The retry only re-fetched the next question; no second answer was submitted.
    expect(api.submitAnswer).toHaveBeenCalledTimes(1)
    expect(api.getNextPracticeQuestion).toHaveBeenCalledTimes(3)
  })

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
      undefined,
      expect.any(String),
    ))
    expect(await screen.findByText('仅在提交后显示的解释')).toBeInTheDocument()
    expect(screen.getByText('本题依据')).toBeInTheDocument()
  })
  it('records explicit skip without claiming failure or queuing a weakness', async () => {
    const user = userEvent.setup()
    const questions = practiceQuestions(2)
    mockPracticeSession(questions, 0)
    vi.mocked(api.submitAnswer).mockResolvedValue({
      attemptId: 'skip-attempt', result: 'unknown', missingPoints: [], errorReason: '',
      weaknessItemId: null, evaluation: {}, explanation: '', sourceRefs: [],
      observation: {
        observationKind: 'skip', instrumentSnapshotId: 'instrument:question-1:v1',
        criterionApplicable: false, scorerRan: false, performanceResult: null,
        provenance: 'answer_api', legacyReconstruction: false,
      },
    })
    renderPracticeWorkbench()
    await user.click(await screen.findByRole('button', { name: '跳过本题' }))
    expect(api.submitAnswer).toHaveBeenCalledWith(questions[0].id, '', undefined, 'skip', expect.any(String))
    expect(await screen.findByText('已记录跳过本题')).toBeInTheDocument()
    expect(screen.queryByText('已标记为未掌握')).not.toBeInTheDocument()
    expect(screen.queryByText('系统已将该知识点加入复习队列。')).not.toBeInTheDocument()
    expect(api.getWeaknessDetail).not.toHaveBeenCalled()
    expect(await screen.findByRole('button', { name: '下一题' })).toBeEnabled()
  })

  it('submits free-text 我不会 as ordinary text', async () => {
    const user = userEvent.setup()
    const questions = practiceQuestions(2)
    mockPracticeSession(questions, 0)
    vi.mocked(api.submitAnswer).mockResolvedValue({
      attemptId: 'text-attempt', result: 'wrong', missingPoints: ['缺少内容'], errorReason: '',
      weaknessItemId: null, evaluation: {}, explanation: '', sourceRefs: [],
    })
    renderPracticeWorkbench()
    await user.type(await screen.findByRole('textbox'), '我不会')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    expect(api.submitAnswer).toHaveBeenCalledWith(
      questions[0].id, '我不会', { text: '我不会' }, undefined, expect.any(String),
    )
    expect(await screen.findByText('结果：回答有误')).toBeInTheDocument()
    expect(screen.queryByText('已记录跳过本题')).not.toBeInTheDocument()
  })

})

describe('Queue document identity without a route param', () => {
  it('follows a session document written while it is mounted, without a reload', async () => {
    // R1-006: the queue used to read localStorage directly, so a session write
    // neither re-rendered it nor went through the shared identity rule.
    vi.mocked(api.getDocumentById).mockResolvedValue({ ...document, id: 'doc-live' })
    vi.mocked(api.getReviewTasks).mockResolvedValue({ documentId: 'doc-live', tasks: [], total: 0 })

    render(
      <MemoryRouter initialEntries={['/weakness']}>
        <Routes>
          <Route path="/weakness" element={<WeaknessPage />} />
        </Routes>
      </MemoryRouter>,
    )

    // no URL param and no session yet: the page has no document context
    expect(screen.getByText('缺少资料上下文')).toBeInTheDocument()
    expect(api.getReviewTasks).not.toHaveBeenCalled()

    act(() => {
      saveCurrentDocument({
        id: 'doc-live',
        title: '会话资料',
        fileName: 'live.md',
        totalPages: 1,
        parsedPages: 1,
        chunkCount: 1,
        status: 'ready',
      })
    })

    await waitFor(() => expect(api.getReviewTasks).toHaveBeenCalledWith('doc-live'))
    expect(await screen.findByText('暂无复习任务')).toBeInTheDocument()
    expect(screen.queryByText('缺少资料上下文')).not.toBeInTheDocument()
  })

  it('still prefers the route document over a different session document', async () => {
    // The fallback changed owner, not priority: URL > session, exactly as
    // useCurrentDocumentId orders them for every other document page.
    vi.mocked(api.getDocumentById).mockResolvedValue({ ...document, id: 'doc-url' })
    vi.mocked(api.getReviewTasks).mockResolvedValue({ documentId: 'doc-url', tasks: [task()], total: 1 })
    act(() => {
      saveCurrentDocument({
        id: 'doc-session',
        title: '会话资料',
        fileName: 'session.md',
        totalPages: 1,
        parsedPages: 1,
        chunkCount: 1,
        status: 'ready',
      })
    })

    render(
      <MemoryRouter initialEntries={['/weakness/document/doc-url']}>
        <Routes>
          <Route path="/weakness/document/:documentId" element={<WeaknessPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await waitFor(() => expect(api.getReviewTasks).toHaveBeenCalledWith('doc-url'))
    expect(api.getReviewTasks).not.toHaveBeenCalledWith('doc-session')
  })
})

describe('Document session projection from the queue read', () => {
  it('records a ready document with the parsed page count', async () => {
    localStorage.clear()
    renderQueue()
    await screen.findAllByText('核心概念')

    await waitFor(() => expect(localStorage.getItem('zhifan.current-document')).not.toBeNull())
    expect(JSON.parse(localStorage.getItem('zhifan.current-document')!)).toEqual({
      id: 'doc-1',
      title: '测试资料',
      fileName: 'test.pdf',
      totalPages: 2,
      parsedPages: 2,
      chunkCount: 2,
      status: 'ready',
    })
  })

  it('does not project an unparseable document status into the session', async () => {
    localStorage.clear()
    // R1-006 batch 2 decision: only ready/processing describe a usable document.
    // The queue used to write `status: 'processing'` even for a failed document,
    // claiming parsing was still running after the server said it failed.
    vi.mocked(api.getDocumentById).mockResolvedValue({ ...document, status: 'failed' })
    renderQueue()
    await screen.findAllByText('核心概念')

    expect(localStorage.getItem('zhifan.current-document')).toBeNull()
  })
})
