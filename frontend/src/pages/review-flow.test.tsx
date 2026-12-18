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
import {
  getLearningUnitRelease,
  getLearningUnitsRelease,
  type ReleaseState,
} from '@/lib/clients/release'
import { saveCurrentDocument } from '@/lib/document-session'
import { AnalysisPage } from '@/pages/AnalysisPage'
import { StudyWorkbenchPage } from '@/pages/StudyWorkbenchPage'
import { WeaknessDetailPage } from '@/pages/WeaknessDetailPage'
import { WeaknessPage } from '@/pages/WeaknessPage'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

// 弱点页的复习进度来自释放投影（作答事实），不再读 `review_status` 列。
vi.mock('@/lib/clients/release', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/release')>()
  return { ...actual, getLearningUnitRelease: vi.fn(), getLearningUnitsRelease: vi.fn() }
})

vi.mock('@/lib/api', () => ({
  completeReviewTask: vi.fn(),
  generateLearningUnits: vi.fn(),
  generateQuestions: vi.fn(),
  getDocumentById: vi.fn(),
  getLearningUnits: vi.fn(),
  getTeachingOutline: vi.fn(async () => ({ documentId: 'doc-1', organizedRanges: [], unorganizedRanges: [], organizedChunkCount: 0, totalChunkCount: 0, sections: [] })),
  getUnitsPolicy: vi.fn(async () => ({ onDemand: false })),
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

// 后端错误/缺失任务：错误原文来自响应，断言读变量。
const missingTask = '复习任务不存在'
const completeFailure = '完成回看请求失败'

// 验证相关 fixture 的关键字段：断言读这些变量，不再重复写死文案。
const wrongMissingPoint = '缺少核心定义'
const staleMissingPoint = '旧轮次仍缺少定义'
const staleWrongExcerpt = '旧轮次的错误依据'
const validatedExplanation = '本轮作答已覆盖核心定义和适用条件。'
const validatedExcerpt = '验证后的原文依据'
const failedExplanation = '需要同时说明定义和适用条件。'
const failedMissingPoint = '仍缺少适用条件'
const failedExcerpt = '失败验证后的原文依据'

// 断言用的数据期望值：来自 fixture 与后端错误，不是界面文案。
const oldQuestionFeedback = 'Question A 旧题反馈'
const oldQuestionWeakness = 'Question A 旧薄弱点'
const rewatchOldFeedback = '回看前的旧题反馈'
const rewatchOldMissing = '回看前的旧题遗漏'
const unitAFeedback = '单元 A 反馈'
const unitBFeedback = '单元 B 反馈'
const nextUnitFeedback = '新单元反馈'
const staleUnitFeedback = '不应显示的旧单元反馈'
const newQuestionFeedback = '新题反馈'
const staleQuestionWeakness = '不应显示的旧题薄弱点'
const retriedFeedback = '重试后反馈'
const staleRetriedWeakness = '不应显示的重试前薄弱点'
const staleGenerationFeedback = '不应显示的旧 generation 反馈'
const staleSubmitError = '不应显示的旧单元提交错误'
const savedAnswerFeedback = '已保存的作答反馈'
const submittedAnswerFeedback = '本次答案已保存'
const withheldExplanation = '仅在提交后显示的解释'
const answerEvidence = '本题依据'
const queueRouteStub = '已有复习队列页面'
const questionAAnswer = 'Question A 答案'

const validationTaskStem = '什么是核心概念？'

/** 练习题目录（`practiceQuestions`）里第 n 题的题干：断言读它，不重复写死格式。 */
function practiceStem(index: number): string {
  return practiceQuestions(5)[index].stem
}
/** 下一个单元（`nextUnit`）里第 n 题的题干。 */
function nextUnitStem(index: number): string {
  return practiceQuestionsForUnit(nextUnit, 5)[index].stem
}

const queueError = '本地后端不可用'
const startFailure = '开始复习请求失败'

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

// R1-005 阶段 1：弱点页的数据源是 WeaknessItem 列表，不再是复习任务队列。
function mockWeaknessList(items: WeaknessItemResponse[]) {
  vi.mocked(api.getWeaknessItems).mockResolvedValue({
    documentId: 'doc-1',
    items,
    total: items.length,
  })
}

/** 弱点页展示的复习进度：单元释放投影（由作答事实派生）。 */
function releaseFixture(unitId: string, state: ReleaseState) {
  return {
    learningUnitId: unitId,
    state,
    consecutiveIndependentPasses: 0,
    isBlindSpot: false,
    conditions: {
      inSessionIndependentPass: false,
      crossDayIndependentPasses: 0,
      requiredCrossDayIndependentPasses: 1,
    },
  }
}

function weaknessReleaseState(state: ReleaseState) {
  vi.mocked(getLearningUnitsRelease).mockImplementation(async (ids) =>
    new Map(ids.map((id) => [id, releaseFixture(id, state)])),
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
        <Route path="/weakness/document/:documentId" element={<p>{queueRouteStub}</p>} />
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

/** 「待复习点」度量块：用页面已有的 `data-weakness-status/pending-count` 定位。 */
function pendingMetric(): HTMLElement {
  const metric = globalThis.document.querySelector<HTMLElement>('[data-weakness-pending-count]')
  expect(metric).not.toBeNull()
  return metric as HTMLElement
}

/** 工作台头部进度：`data-question-progress` / `data-question-position` 由页面状态派生。 */
function headerProgress(): Element | null {
  return globalThis.document.querySelector('[data-question-progress]')
}

/** 所选单元详情里「易错点与原文片段」的折叠块状态。 */
function mistakesPanel(): Element | null {
  return globalThis.document.querySelector('[data-mistakes-status]')
}

beforeEach(() => {
  vi.mocked(api.getDocumentById).mockResolvedValue(document)
  vi.mocked(getLearningUnitsRelease).mockImplementation(async (ids) =>
    new Map(ids.map((id) => [id, releaseFixture(id, 'not_started')])),
  )
  vi.mocked(getLearningUnitRelease).mockImplementation(async (id) =>
    releaseFixture(id, 'not_started'),
  )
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
  expect(outlet.querySelector('a[href="/read/doc-1/lu-1"]')).not.toBeNull()
  expect(outlet.querySelector('a[href="/read/doc-1/lu-1"]')).toHaveAttribute('href', '/read/doc-1/lu-1')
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
    expect(row).toHaveAttribute('data-weakness-status', 'none')
    await waitFor(() => expect(pendingMetric()).toHaveAttribute('data-weakness-pending-count', '0'))
    expect(mistakesPanel()).toHaveAttribute('data-mistakes-status', 'empty')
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
    await waitFor(() =>
      expect(pendingMetric()).toHaveAttribute('data-weakness-pending-count', 'unknown'),
    )
    expect(pendingMetric()).toHaveAttribute('data-weakness-status', 'error')
    expect(mistakesPanel()).toHaveAttribute('data-mistakes-status', 'error')
    expect(row).toHaveAttribute('data-weakness-status', 'none')
    expect(row).toHaveAttribute('data-weakness-pending-count', '0')
  })

  it('does not claim zero or an empty record while the weakness read is unresolved', async () => {
    const mapUnit = learningMapUnit('map-1', '学习主题一')
    const unresolvedWeaknessRequest = new Promise<WeaknessItemListResponse>(() => {})
    renderLearningMap([mapUnit], [], unresolvedWeaknessRequest)

    const row = await findLearningMapRow('学习主题一')
    await waitFor(() =>
      expect(pendingMetric()).toHaveAttribute('data-weakness-pending-count', 'unknown'),
    )
    expect(pendingMetric()).toHaveAttribute('data-weakness-status', 'loading')
    expect(mistakesPanel()).toHaveAttribute('data-mistakes-status', 'loading')
    expect(row).toHaveAttribute('data-weakness-status', 'none')
    expect(row).toHaveAttribute('data-weakness-pending-count', '0')
  })

  it('shows the active weakness state and count for a non-validated item', async () => {
    const mapUnit = learningMapUnit('map-1', '学习主题一')
    renderLearningMap([mapUnit], [weaknessItem('weak-1', mapUnit.id, 'pending')])

    const row = await findLearningMapRow('学习主题一')
    expect(row).toHaveAttribute('data-weakness-status', 'pending')
    expect(row).toHaveAttribute('data-weakness-pending-count', '1')
    expect(pendingMetric()).toHaveAttribute('data-weakness-pending-count', '1')
  })

  it('excludes a validated item without claiming permanent mastery', async () => {
    const mapUnit = learningMapUnit('map-1', '学习主题一')
    renderLearningMap([mapUnit], [weaknessItem('weak-1', mapUnit.id, 'validated')])

    const row = await findLearningMapRow('学习主题一')
    expect(row).toHaveAttribute('data-weakness-status', 'none')
    expect(pendingMetric()).toHaveAttribute('data-weakness-pending-count', '0')
    // 反向断言：不得因为验证通过就说「已掌握 / 永久掌握」。
    expect(screen.queryByText(/已掌握|永久掌握/)).not.toBeInTheDocument()
  })

  it('counts only non-validated items when a unit has mixed review states', async () => {
    const mapUnit = learningMapUnit('map-1', '学习主题一')
    renderLearningMap([mapUnit], [
      weaknessItem('weak-pending', mapUnit.id, 'pending'),
      weaknessItem('weak-validated', mapUnit.id, 'validated'),
    ])

    const row = await findLearningMapRow('学习主题一')
    expect(row).toHaveAttribute('data-weakness-status', 'pending')
    expect(row).toHaveAttribute('data-weakness-pending-count', '1')
    expect(pendingMetric()).toHaveAttribute('data-weakness-pending-count', '1')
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
    expect(firstRow).toHaveAttribute('data-weakness-pending-count', '1')
    expect(secondRow).toHaveAttribute('data-weakness-pending-count', '1')
    expect(pendingMetric()).toHaveAttribute('data-weakness-pending-count', '2')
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
  it('renders a weakness and opens its unit without starting a task', async () => {
    const user = userEvent.setup()
    const item = weaknessItem('weak-1', 'lu-1', 'pending')
    mockWeaknessList([item])
    renderQueue()

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-weakness-list-status="ready"]')).not.toBeNull(),
    )
    // R1-005 阶段 1：弱点页只读 WeaknessItem，不再读复习任务队列；
    // #579：进度来自释放投影，弱点行上冻结的 review_status 不再展示。
    const entry = await waitFor(() => {
      const article = globalThis.document.querySelector('[data-weakness-unit-release]')
      expect(article).toHaveAttribute('data-weakness-unit-release', 'not_started')
      return article as HTMLElement
    })
    expect(entry).toHaveTextContent('未开始')
    expect(globalThis.document.querySelector('[data-weakness-review-status]')).toBeNull()
    expect(globalThis.document.querySelector('[data-weakness-reason-source]')).toHaveAttribute(
      'data-weakness-reason-source',
      'missing_point',
    )
    expect(globalThis.document.querySelector('[data-weakness-reason-source]')).toHaveTextContent(
      item.missingPoint as string,
    )
    await user.click(screen.getByRole('button', { name: '回看对应单元' }))

    // 停用的队列不再写库：点击只做一次普通单元跳转，不带 reviewTaskId。
    expect(api.startReviewTask).not.toHaveBeenCalled()
    const location = await screen.findByTestId('location')
    expect(location).toHaveTextContent('/study/doc-1')
    expect(location).not.toHaveTextContent('reviewTaskId')
  })

  it('continues an in-progress weakness without starting it again', async () => {
    const user = userEvent.setup()
    mockWeaknessList([weaknessItem('weak-1', 'lu-1', 'in_progress')])
    renderQueue()

    await user.click(await screen.findByRole('button', { name: '回看对应单元' }))

    // reviewStatus 只是历史列：页面没有「开始复习」这个动作可调用。
    expect(api.startReviewTask).not.toHaveBeenCalled()
    expect(await screen.findByTestId('location')).toHaveTextContent('/study/doc-1')
  })

  it('shows the derived release state instead of the frozen review_status', async () => {
    weaknessReleaseState('consolidating')
    mockWeaknessList([weaknessItem('weak-1', 'lu-1', 'awaiting_validation')])
    renderQueue()

    const entry = await waitFor(() => {
      const article = globalThis.document.querySelector('[data-weakness-unit-release]')
      expect(article).not.toBeNull()
      return article as HTMLElement
    })
    // 弱点行上冻结的 awaiting_validation 不再当进度显示；显示的是作答事实派生的释放状态。
    expect(entry).toHaveAttribute('data-weakness-unit-release', 'consolidating')
    expect(entry).toHaveTextContent('巩固中')
    expect(entry).not.toHaveTextContent('待再次验证')
    expect(screen.queryByText('已掌握')).not.toBeInTheDocument()
    expect(screen.queryByText('永久掌握')).not.toBeInTheDocument()
  })

  it('keeps a historical validated weakness from being called mastered', async () => {
    const user = userEvent.setup()
    weaknessReleaseState('released')
    mockWeaknessList([weaknessItem('weak-1', 'lu-1', 'validated')])
    renderQueue()

    const entry = await waitFor(() => {
      const article = globalThis.document.querySelector('[data-weakness-unit-release]')
      expect(article).not.toBeNull()
      return article as HTMLElement
    })
    // 历史列 validated 不展示；展示的「已释放」也只是释放状态，不等于「已掌握」。
    expect(entry).toHaveAttribute('data-weakness-unit-release', 'released')
    expect(entry).toHaveTextContent('已释放')
    expect(screen.queryByText(/已掌握|永久掌握/)).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '回看对应单元' }))
    expect(api.startReviewTask).not.toHaveBeenCalled()
    expect(await screen.findByTestId('location')).toHaveTextContent('/study/doc-1')
  })

  it('opens the plain unit path instead of a validation mode', async () => {
    const user = userEvent.setup()
    mockWeaknessList([weaknessItem('weak-1', 'lu-1', 'awaiting_validation')])
    renderQueue()

    await user.click(await screen.findByRole('button', { name: '回看对应单元' }))

    // 旧的「进入验证模式」链接已移除，跳转只带单元上下文。
    const location = await screen.findByTestId('location')
    expect(location).toHaveTextContent('/study/doc-1')
    expect(location).not.toHaveTextContent('mode=validation')
    expect(api.startReviewTask).not.toHaveBeenCalled()
    expect(api.submitReviewValidation).not.toHaveBeenCalled()
  })

  it('renders empty and API error states', async () => {
    mockWeaknessList([])
    const first = renderQueue()
    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-weakness-list-status="empty"]')).not.toBeNull(),
    )
    first.unmount()

    vi.mocked(api.getWeaknessItems).mockRejectedValueOnce(new Error(queueError))
    renderQueue()
    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-weakness-list-status="error"]')).not.toBeNull(),
    )
    expect(globalThis.document.querySelector('[data-weakness-list-status="error"]')).toHaveTextContent(queueError)
  })

  it('never writes when opening a weakness unit, even if the retired start would fail', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startReviewTask).mockRejectedValueOnce(new Error(startFailure))
    mockWeaknessList([weaknessItem('weak-1', 'lu-1', 'pending')])
    renderQueue()

    await user.click(await screen.findByRole('button', { name: '回看对应单元' }))

    // 打开单元不依赖任何写接口，所以退役的失败路径不会把列表卡住。
    expect(api.startReviewTask).not.toHaveBeenCalled()
    expect(screen.queryByText(startFailure)).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByTestId('location')).toHaveTextContent('/study/doc-1')
  })

  it('shows the historical task state instead of the legacy weakness pending state', async () => {
    vi.mocked(api.getReviewTasks).mockResolvedValueOnce({
      documentId: 'doc-1',
      tasks: [task('awaiting_validation')],
      total: 1,
    })
    renderWeaknessDetail()

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-task-status]')).toHaveAttribute(
        'data-task-status',
        'awaiting_validation',
      ),
    )
    expect(globalThis.document.querySelector('[data-task-status-explanation]')).toHaveAttribute(
      'data-task-status-explanation',
      'awaiting_validation',
    )
    // 历史面板的文案必须说明任务已停止推进，不得再引导重新验证。
    expect(globalThis.document.querySelector('[data-task-status-explanation]')).toHaveTextContent(
      '这条历史任务停在等待验证，已停止推进。',
    )
    expect(globalThis.document.querySelector('[data-task-status-explanation]')).not.toHaveTextContent(
      /重新回答关联问题/,
    )
    // 反向断言：不得退回旧的「当前复习状态：待复习」口径，也不得说「已掌握」。
    expect(screen.queryByText(/当前复习状态：待复习|已掌握/)).not.toBeInTheDocument()
  })
})

describe('ReviewTask learning-unit view', () => {
  it('restores the exact unit from the URL without offering to complete it', async () => {
    window.localStorage.setItem(
      'zhifan.current-learning-unit',
      JSON.stringify({ documentId: 'doc-1', unitId: staleUnit.id }),
    )
    renderReviewWorkbench()

    expect(await screen.findByText(unit.summary)).toBeInTheDocument()
    expect(screen.getByText(new RegExp(unit.keyPoints[0]))).toBeInTheDocument()
    expect(screen.getByText(unit.sourceRefs[0].excerpt)).toBeInTheDocument()
    expect(screen.queryByText(staleUnit.summary)).not.toBeInTheDocument()
    expect(api.getReviewTask).toHaveBeenCalledWith('review-1')
    expect(api.getQuestions).not.toHaveBeenCalled()
    expect(api.generateQuestions).not.toHaveBeenCalled()

    // R1-005 阶段 1：reviewTaskId 深链只是历史只读，没有完成动作。
    expect(globalThis.document.querySelector('[data-review-view-status="historical"]')).not.toBeNull()
    expect(screen.queryByRole('button', { name: '完成本次回看' })).not.toBeInTheDocument()
    expect(api.completeReviewTask).not.toHaveBeenCalled()
    expect(screen.getByTestId('location')).toHaveTextContent('/study/doc-1?reviewTaskId=review-1')
  })

  it('restores a historical awaiting-validation deep link without a validation input', async () => {
    vi.mocked(api.getReviewTask).mockResolvedValue(task('awaiting_validation'))
    renderReviewWorkbench()

    const historical = await waitFor(() => {
      const view = globalThis.document.querySelector('[data-review-view-status="historical"]')
      expect(view).not.toBeNull()
      return view as HTMLElement
    })
    // 即使历史状态是 awaiting_validation，也不再重建验证流程。
    expect(historical).toHaveAttribute('data-task-status', 'awaiting_validation')
    expect(historical).toHaveTextContent('这条任务已停止推进')
    expect(screen.queryByRole('textbox', { name: '验证答案' })).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: /提交本轮验证|完成本次回看/ }),
    ).not.toBeInTheDocument()
    expect(api.getReviewValidationQuestion).not.toHaveBeenCalled()
    expect(api.submitReviewValidation).not.toHaveBeenCalled()
  })

  it('treats a pending task with an earlier correct validation as historical', async () => {
    vi.mocked(api.getReviewTask).mockResolvedValue({
      ...task('pending'),
      validationAttemptId: 'attempt-validation-correct',
      validationCount: 1,
      validationResult: 'correct',
      validatedAt: '2026-07-21T00:03:00Z',
    })
    renderReviewWorkbench()

    expect(await screen.findByText(unit.summary)).toBeInTheDocument()
    // 历史验证字段不再被渲染成当前验证结果。
    expect(globalThis.document.querySelector('[data-review-view-status="historical"]')).not.toBeNull()
    expect(globalThis.document.querySelector('[data-validation-source="persisted"]')).toBeNull()
    expect(globalThis.document.querySelector('[data-validation-status="passed"]')).toBeNull()
    expect(screen.queryByText(/本轮验证通过/)).not.toBeInTheDocument()
  })

  it('shows task-loading errors on a direct URL', async () => {
    vi.mocked(api.getReviewTask).mockRejectedValue(new Error('复习任务不存在'))
    renderReviewWorkbench()

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-validation-status="load_error"]')).not.toBeNull(),
    )
    expect(globalThis.document.querySelector('[data-validation-status="load_error"]')).toHaveTextContent(
      missingTask,
    )
    expect(globalThis.document.querySelector('a[href="/weakness/document/doc-1"]')).not.toBeNull()
  })

  it('blocks a superseded review-task deep link with the current-scope message', async () => {
    vi.mocked(api.getReviewTask).mockRejectedValueOnce(new ContentRevisionSupersededError())
    renderReviewWorkbench()

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-review-task-status="error"]')).not.toBeNull(),
    )
    expect(globalThis.document.querySelector('a[href="/weakness/document/doc-1"]')).not.toBeNull()
    // 空态关键句：旧学习内容不能继续执行，必须写出来。
    expect(globalThis.document.querySelector('[data-review-task-status="error"]')).toHaveTextContent(
      /旧学习内容不能继续执行/,
    )
    expect(api.getReviewValidationQuestion).not.toHaveBeenCalled()
    expect(api.completeReviewTask).not.toHaveBeenCalled()
  })

  it('never sends a completion request from the historical view', async () => {
    vi.mocked(api.completeReviewTask).mockRejectedValueOnce(new Error(completeFailure))
    renderReviewWorkbench()

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-review-view-status="historical"]')).not.toBeNull(),
    )
    // 完成按钮已被移除，因此退役的失败路径不可能被触发。
    expect(screen.queryByRole('button', { name: '完成本次回看' })).not.toBeInTheDocument()
    expect(api.completeReviewTask).not.toHaveBeenCalled()
    expect(screen.queryByText(completeFailure)).not.toBeInTheDocument()
    expect(screen.getByTestId('location')).toHaveTextContent('/study/doc-1?reviewTaskId=review-1')
  })
})

describe('ReviewTask validation view', () => {
  it('shows an unknown validation as unobserved without claiming failure', async () => {
    vi.mocked(api.getReviewTask).mockResolvedValue(task('awaiting_validation'))
    vi.mocked(api.submitReviewValidation).mockResolvedValue({
      reviewTaskId: 'review-1', attemptId: 'unknown-attempt', result: 'unknown',
      missingPoints: [], errorReason: '', taskStatus: 'awaiting_validation',
      validationCount: 1, validatedAt: '2026-07-21T00:03:00Z', replayed: false,
    })
    renderReviewWorkbench()

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-review-view-status="historical"]')).not.toBeNull(),
    )
    // 历史深链不重建验证流程：没有提交入口，也就不会产生「未知结果」面板。
    expect(screen.queryByRole('textbox', { name: '验证答案' })).not.toBeInTheDocument()
    expect(globalThis.document.querySelector('[data-validation-status="unknown"]')).toBeNull()
    expect(globalThis.document.querySelector('[data-validation-status="failed"]')).toBeNull()
    expect(api.submitReviewValidation).not.toHaveBeenCalled()
    // 反向断言：未知结果不得写成「任务已回到待复习」。
    expect(screen.queryByText(/任务已回到待复习/)).not.toBeInTheDocument()
  })

  it('loads the historical unit without restoring the safe validation question', async () => {
    vi.mocked(api.getReviewTask).mockResolvedValue(task('awaiting_validation'))
    renderReviewWorkbench()

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-review-view-status="historical"]')).not.toBeNull(),
    )
    expect(screen.queryByRole('textbox', { name: '验证答案' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: validationTaskStem })).not.toBeInTheDocument()
    expect(api.getReviewValidationQuestion).not.toHaveBeenCalled()
    expect(api.submitReviewValidation).not.toHaveBeenCalled()
    expect(api.getQuestions).not.toHaveBeenCalled()
    expect(api.generateQuestions).not.toHaveBeenCalled()
    expect(globalThis.document.querySelector('a[href="/weakness/document/doc-1"]')).not.toBeNull()
  })

  it('renders an evidence validation as a historical unit instead of an input', async () => {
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

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-review-view-status="historical"]')).not.toBeNull(),
    )
    // 验证题根本不加载：既没有文本输入，也不会渲染依据选项提示。
    expect(screen.queryByRole('textbox', { name: '验证答案' })).not.toBeInTheDocument()
    expect(screen.queryByText('这是相近但不能直接支持结论的干扰依据')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /依据 A/ })).not.toBeInTheDocument()
    expect(api.getReviewValidationQuestion).not.toHaveBeenCalled()
  })

  it('does not turn a persisted judgment into a text input', async () => {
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

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-review-view-status="historical"]')).not.toBeNull(),
    )
    expect(screen.queryByRole('textbox', { name: '验证答案' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '正确' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '错误' })).not.toBeInTheDocument()
    expect(api.submitReviewValidation).not.toHaveBeenCalled()
  })

  it('shows a wrong result as still needing review', async () => {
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

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-review-view-status="historical"]')).not.toBeNull(),
    )
    // 历史记录的原因可以展示，但不得出现「验证失败 / 仍需复习」的当前结论。
    expect(
      screen.getByText(new RegExp(`当时记录的原因：${wrongMissingPoint}`)),
    ).toBeInTheDocument()
    expect(screen.queryByText(/仍需复习/)).not.toBeInTheDocument()
    expect(globalThis.document.querySelector('[data-validation-status="failed"]')).toBeNull()
    expect(api.submitReviewValidation).not.toHaveBeenCalled()
  })

  it('does not surface a contradictory replay as a current result', async () => {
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

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-review-view-status="historical"]')).not.toBeNull(),
    )
    expect(globalThis.document.querySelector('[data-validation-status="stale_round"]')).toBeNull()
    expect(screen.queryByText(/历史结果不会覆盖当前任务/)).not.toBeInTheDocument()
    expect(screen.queryByText(staleMissingPoint)).not.toBeInTheDocument()
    expect(api.submitReviewValidation).not.toHaveBeenCalled()
  })

  it('shows a committed historical replay without fetching or reactivating its task', async () => {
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

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-review-view-status="historical"]')).not.toBeNull(),
    )
    // 深链没有提交动作，所以不会重新取任务，也不会出现「已通过」结果卡。
    expect(globalThis.document.querySelector('[data-validation-status="passed"]')).toBeNull()
    expect(globalThis.document.querySelector('[data-validation-source]')).toBeNull()
    expect(screen.queryByText(/旧任务不会恢复为当前任务/)).not.toBeInTheDocument()
    expect(api.getReviewTask).toHaveBeenCalledTimes(1)
    expect(api.submitReviewValidation).not.toHaveBeenCalled()
  })

  it('does not present an old correct replay as the current result after the task reopens', async () => {
    const reopenedTask = {
      ...task('pending'),
      sourceAttemptId: 'attempt-new-wrong',
      validationAttemptId: 'attempt-old-correct',
      validationCount: 1,
      validationResult: 'correct' as const,
      validatedAt: '2026-07-21T00:03:00Z',
    }
    vi.mocked(api.getReviewTask).mockResolvedValue(reopenedTask)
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

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-review-view-status="historical"]')).not.toBeNull(),
    )
    expect(globalThis.document.querySelector('[data-validation-status="stale_round"]')).toBeNull()
    expect(globalThis.document.querySelector('[data-validation-status="passed"]')).toBeNull()
    expect(globalThis.document.querySelector('[data-review-view-status="historical"]')).toHaveAttribute(
      'data-task-status',
      'pending',
    )
    expect(api.getReviewTask).toHaveBeenCalledTimes(1)
    expect(api.submitReviewValidation).not.toHaveBeenCalled()
  })

  it('keeps an unknown historical status verbatim instead of the pending copy', async () => {
    const unexpectedTask = {
      ...task('pending'),
      status: 'archived',
    } as unknown as ReviewTaskResponse
    vi.mocked(api.getReviewTask).mockResolvedValue(unexpectedTask)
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

    const historical = await waitFor(() => {
      const view = globalThis.document.querySelector('[data-review-view-status="historical"]')
      expect(view).not.toBeNull()
      return view as HTMLElement
    })
    // 未知状态原样冻结，不套用「待复习」的旧文案。
    expect(historical).toHaveAttribute('data-task-status', 'archived')
    expect(historical).toHaveTextContent('archived')
    expect(screen.queryByText(/当前任务仍需复习/)).not.toBeInTheDocument()
    expect(api.submitReviewValidation).not.toHaveBeenCalled()
  })

  it('treats an old failed replay as historical when newer failure evidence exists', async () => {
    const newerFailure = {
      ...task('pending'),
      sourceAttemptId: 'attempt-new-ordinary-wrong',
      validationAttemptId: 'attempt-old-validation-wrong',
      validationCount: 1,
      validationResult: 'wrong' as const,
      validatedAt: '2026-07-21T00:03:00Z',
    }
    vi.mocked(api.getReviewTask).mockResolvedValue(newerFailure)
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

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-review-view-status="historical"]')).not.toBeNull(),
    )
    expect(globalThis.document.querySelector('[data-validation-status="stale_round"]')).toBeNull()
    expect(screen.queryByText(/历史结果不会覆盖当前任务/)).not.toBeInTheDocument()
    expect(screen.queryByText(staleWrongExcerpt)).not.toBeInTheDocument()
    expect(api.getReviewTask).toHaveBeenCalledTimes(1)
    expect(api.submitReviewValidation).not.toHaveBeenCalled()
  })

  it('keeps the page and input around when the validation API fails', async () => {
    vi.mocked(api.getReviewTask).mockResolvedValue(task('awaiting_validation'))
    vi.mocked(api.submitReviewValidation).mockRejectedValueOnce(new Error('保存验证失败'))
    renderReviewWorkbench()

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-review-view-status="historical"]')).not.toBeNull(),
    )
    // 没有验证表单，也就没有会丢失的输入；页面停留在同一条历史深链上。
    expect(screen.queryByRole('textbox', { name: '验证答案' })).not.toBeInTheDocument()
    expect(screen.queryByText('保存验证失败')).not.toBeInTheDocument()
    expect(api.submitReviewValidation).not.toHaveBeenCalled()
    expect(screen.getByTestId('location')).toHaveTextContent('reviewTaskId=review-1')
  })

  it('never reuses a validation key because no validation request is sent', async () => {
    vi.mocked(api.getReviewTask).mockResolvedValue(task('awaiting_validation'))
    vi.mocked(api.submitReviewValidation).mockRejectedValue(new Error('网络结果未知'))
    renderReviewWorkbench()

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-review-view-status="historical"]')).not.toBeNull(),
    )
    expect(screen.queryByRole('textbox', { name: '验证答案' })).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: /提交本轮验证|完成本次回看/ }),
    ).not.toBeInTheDocument()
    expect(api.submitReviewValidation).not.toHaveBeenCalled()
  })

  it('restores a persisted validated result only as frozen history', async () => {
    vi.mocked(api.getReviewTask).mockResolvedValue(task('validated'))
    renderReviewWorkbench()

    const historical = await waitFor(() => {
      const view = globalThis.document.querySelector('[data-review-view-status="historical"]')
      expect(view).not.toBeNull()
      return view as HTMLElement
    })
    expect(historical).toHaveAttribute('data-task-status', 'validated')
    // 已保存的验证解释与原文出处不再作为当前结果展示。
    expect(globalThis.document.querySelector('[data-validation-status="passed"]')).toBeNull()
    expect(screen.queryByText(validatedExplanation)).not.toBeInTheDocument()
    expect(screen.queryByText(validatedExcerpt)).not.toBeInTheDocument()
    expect(api.getReviewValidationQuestion).not.toHaveBeenCalled()
  })

  it('restores a failed validation as frozen history without its feedback', async () => {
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

    const historical = await waitFor(() => {
      const view = globalThis.document.querySelector('[data-review-view-status="historical"]')
      expect(view).not.toBeNull()
      return view as HTMLElement
    })
    expect(historical).toHaveAttribute('data-task-status', 'pending')
    expect(globalThis.document.querySelector('[data-validation-status="failed"]')).toBeNull()
    expect(screen.queryByText(failedExplanation)).not.toBeInTheDocument()
    expect(screen.queryByText(failedMissingPoint)).not.toBeInTheDocument()
    expect(screen.queryByText(failedExcerpt)).not.toBeInTheDocument()
    expect(screen.queryByText(/重新开始下一轮复习/)).not.toBeInTheDocument()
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

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-unit-selection-status]')).toHaveAttribute(
        'data-unit-selection-status',
        'stale_selection',
      ),
    )
    expect(globalThis.document.querySelector('[data-unit-selection-status]')).toHaveAttribute(
      'data-unit-selection-status',
      'stale_selection',
    )
    // 空态关键句：旧学习单元不能继续执行，必须写出来。
    expect(globalThis.document.querySelector('[data-unit-selection-status]')).toHaveTextContent(
      /旧学习单元不能继续执行/,
    )
    expect(globalThis.document.querySelector('a[href="/analysis/doc-1"]')).not.toBeNull()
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
    expect(headerProgress()).toHaveAttribute('data-question-position', '1/5')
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
      explanation: submittedAnswerFeedback,
      sourceRefs: [],
    })
    renderPracticeWorkbench()

    const input = await screen.findByRole('textbox')
    await user.type(input, '本次答案')
    await user.click(globalThis.document.querySelector('[data-submit-status="idle"]') as HTMLElement)
    expect(await screen.findByText(submittedAnswerFeedback)).toBeInTheDocument()
    await user.click(globalThis.document.querySelector('[data-next-action-status="idle"]') as HTMLElement)

    expect(await screen.findByRole('status')).toHaveTextContent(/回答正确/)
    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-page-status]')).toHaveAttribute(
        'data-page-status',
        'saved_before_reparse',
      ),
    )
    expect(globalThis.document.querySelector('[data-page-status]')).toHaveAttribute(
      'data-page-status',
      'saved_before_reparse',
    )
    expect(globalThis.document.querySelector('a[href="/analysis/doc-1"]')).toHaveAttribute(
      'href',
      '/analysis/doc-1',
    )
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
      explanation: savedAnswerFeedback,
      sourceRefs: [],
    })
    vi.mocked(api.getWeaknessDetail).mockRejectedValueOnce(new ContentRevisionSupersededError())
    renderPracticeWorkbench()

    const input = await screen.findByRole('textbox')
    await user.type(input, '我的回答')
    await user.click(screen.getByRole('button', { name: '提交答案' }))

    expect(await screen.findByText(savedAnswerFeedback)).toBeInTheDocument()
    expect(globalThis.document.querySelector('[data-result-status]')).toHaveAttribute(
      'data-result-status',
      'wrong',
    )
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
      explanation: oldQuestionFeedback,
      sourceRefs: [],
    })
    vi.mocked(api.getWeaknessDetail).mockReturnValue(oldWeakness)

    renderPracticeWorkbench()

    const input = await screen.findByRole('textbox')
    await user.type(input, questionAAnswer)
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByText(oldQuestionFeedback)).toBeInTheDocument()
    await waitFor(() => expect(api.getWeaknessDetail).toHaveBeenCalledWith('weakness-question-a'))

    const nextButton = screen.getByRole('button', { name: '下一题' })
    await user.click(nextButton)
    await waitFor(() => expect(api.getNextPracticeQuestion).toHaveBeenCalledTimes(2))

    expect(nextButton).toBeDisabled()
    expect(screen.getByText(oldQuestionFeedback)).toBeInTheDocument()
    // U2: a pending next-question request keeps the last valid progress.
    expect(screen.getByText('20%')).toBeInTheDocument()
    const staleAnswerInput = screen.queryByRole('textbox')

    await user.click(nextButton)
    if (staleAnswerInput) {
      await user.type(staleAnswerInput, '不应提交的旧题答案')
      await user.click(screen.getByRole('button', { name: '提交答案' }))
    }
    expect(staleAnswerInput).not.toBeInTheDocument()
    expect(globalThis.document.querySelector('[data-retry-answer-status]')).toBeDisabled()
    await user.click(globalThis.document.querySelector('[data-retry-answer-status]') as HTMLElement)
    expect(api.submitAnswer).toHaveBeenCalledTimes(1)
    expect(api.getNextPracticeQuestion).toHaveBeenCalledTimes(2)
    expect(api.submitAnswer).toHaveBeenCalledWith(
      questions[0].id,
      questionAAnswer,
      { text: questionAAnswer },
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

    expect(await screen.findByRole('heading', { name: practiceStem(1) })).toBeInTheDocument()
    expect(screen.queryByText(oldQuestionFeedback)).not.toBeInTheDocument()

    await act(async () => {
      resolveOldWeakness({
        id: 'weakness-question-a',
        documentId: 'doc-1',
        learningUnitId: unit.id,
        questionId: questions[0].id,
        attemptId: 'attempt-question-a',
        concept: oldQuestionWeakness,
        missingPoint: '旧题遗漏',
        errorReason: '旧题错误',
        sourceRefs: [],
        reviewStatus: 'pending',
      })
    })

    expect(screen.queryByText(oldQuestionFeedback)).not.toBeInTheDocument()
    expect(screen.queryByText(oldQuestionWeakness)).not.toBeInTheDocument()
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
      missingPoints: [rewatchOldMissing],
      errorReason: '回看前的旧题错误',
      weaknessItemId: null,
      evaluation: {},
      explanation: rewatchOldFeedback,
      sourceRefs: [],
    })

    renderPracticeReviewSwitchWorkbench()

    const input = await screen.findByRole('textbox')
    await user.type(input, '回看前的旧题答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByText(rewatchOldFeedback)).toBeInTheDocument()

    const nextButton = screen.getByRole('button', { name: '下一题' })
    await user.click(nextButton)
    await waitFor(() => expect(api.getNextPracticeQuestion).toHaveBeenCalledTimes(2))
    expect(nextButton).toBeDisabled()
    expect(globalThis.document.querySelector('[data-retry-answer-status]')).toBeDisabled()

    await user.click(screen.getByRole('button', { name: '进入复习任务' }))
    await waitFor(() => expect(globalThis.document.querySelector('[data-validation-status="relearning"]')).not.toBeNull())

    await user.click(screen.getByRole('button', { name: '返回练习' }))
    const restoredInput = await screen.findByRole('textbox')
    await waitFor(() => expect(api.getNextPracticeQuestion).toHaveBeenCalledTimes(3))

    expect(await screen.findByRole('heading', { name: practiceStem(0) })).toBeInTheDocument()
    expect(restoredInput).toBeEnabled()
    expect(globalThis.document.querySelector('[data-submit-status="idle"]')).toBeDisabled()
    await user.type(restoredInput, '回到练习后的新答案')
    expect(globalThis.document.querySelector('[data-submit-status="idle"]')).toBeEnabled()
    expect(globalThis.document.querySelector('[data-next-action-status]')).toBeDisabled()
    expect(screen.getByText('0%')).toBeInTheDocument()
    expect(screen.getByRole('progressbar')).toHaveAttribute(
      'aria-valuenow',
      '0',
    )
    expect(screen.queryByText(rewatchOldFeedback)).not.toBeInTheDocument()
    expect(screen.queryByText(rewatchOldMissing)).not.toBeInTheDocument()
    expect(globalThis.document.querySelector('[data-retry-answer-status]')).not.toBeInTheDocument()

    await act(async () => {
      resolveOldNext({
        learningUnitId: unit.id,
        question: questions[4],
        selectionReason: 'completed_review',
        answeredCount: questions.length,
        total: questions.length,
      })
    })

    expect(screen.getByRole('heading', { name: practiceStem(0) })).toBeInTheDocument()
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
        explanation: unitAFeedback,
        sourceRefs: [],
      })
      .mockResolvedValueOnce({
        attemptId: 'attempt-unit-b',
        result: 'wrong',
        missingPoints: ['单元 B 的遗漏'],
        errorReason: '单元 B 的错误',
        weaknessItemId: 'weakness-unit-b',
        evaluation: {},
        explanation: unitBFeedback,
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
    expect(await screen.findByText(unitAFeedback)).toBeInTheDocument()
    expect(
      await waitFor(() => globalThis.document.querySelector('[data-queue-weakness-status="idle"]')),
    ).toBeEnabled()
    expect(screen.queryByText('✓ 已加入复习队列')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '切换测试单元' }))
    const secondInput = await screen.findByRole('textbox')
    expect(await screen.findByRole('heading', { name: nextUnitStem(0) })).toBeInTheDocument()
    expect(screen.queryByText('✓ 已加入复习队列')).not.toBeInTheDocument()

    await user.type(secondInput, '单元 B 答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByText(unitBFeedback)).toBeInTheDocument()
    await user.click(await screen.findByRole('button', { name: '查看已有弱点' }))
    expect(await screen.findByText(queueRouteStub)).toBeInTheDocument()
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
    expect(await screen.findByRole('heading', { name: nextUnitStem(1) })).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()

    await act(async () => {
      rejectFirstProgress(new Error('旧单元进度读取失败'))
    })

    expect(screen.getByRole('heading', { name: nextUnitStem(1) })).toBeInTheDocument()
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
    expect(await screen.findByRole('heading', { name: nextUnitStem(1) })).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()

    const nextInput = screen.getByRole('textbox')
    await user.type(nextInput, '新单元答案')
    expect(globalThis.document.querySelector('[data-submit-status="idle"]')).toBeEnabled()
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(api.submitAnswer).toHaveBeenCalledTimes(2))
    expect(globalThis.document.querySelector('[data-submit-status="submitting"]')).toBeDisabled()

    await act(async () => {
      resolveOldSubmission({
        attemptId: 'old-attempt',
        result: 'correct',
        missingPoints: [],
        errorReason: '',
        weaknessItemId: null,
        evaluation: {},
        explanation: staleUnitFeedback,
        sourceRefs: [],
      })
    })

    expect(screen.getByRole('heading', { name: nextUnitStem(1) })).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()
    expect(screen.queryByText(staleUnitFeedback)).not.toBeInTheDocument()
    expect(globalThis.document.querySelector('[data-submit-status="submitting"]')).toBeDisabled()

    await act(async () => {
      resolveNewSubmission({
        attemptId: 'new-attempt',
        result: 'correct',
        missingPoints: [],
        errorReason: '',
        weaknessItemId: null,
        evaluation: {},
        explanation: nextUnitFeedback,
        sourceRefs: [],
      })
    })

    expect(screen.getByText(nextUnitFeedback)).toBeInTheDocument()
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
    expect(await screen.findByRole('heading', { name: nextUnitStem(1) })).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()

    await act(async () => {
      rejectOldSubmission(new Error(staleSubmitError))
    })

    expect(screen.getByRole('heading', { name: nextUnitStem(1) })).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()
    expect(screen.queryByText(staleSubmitError)).not.toBeInTheDocument()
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
        explanation: newQuestionFeedback,
        sourceRefs: [],
      })
    vi.mocked(api.getWeaknessDetail).mockReturnValue(oldWeakness)

    renderPracticeWorkbench()

    const firstInput = await screen.findByRole('textbox')
    await user.type(firstInput, '第一题答案')
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    await user.click(await screen.findByRole('button', { name: '下一题' }))

    const nextInput = await screen.findByRole('textbox')
    expect(screen.getByRole('heading', { name: practiceStem(1) })).toBeInTheDocument()
    await user.type(nextInput, '第二题答案')
    expect(globalThis.document.querySelector('[data-submit-status="idle"]')).toBeEnabled()
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByText(newQuestionFeedback)).toBeInTheDocument()

    await act(async () => {
      resolveOldWeakness({
        id: 'old-weakness',
        documentId: 'doc-1',
        learningUnitId: unit.id,
        questionId: questions[0].id,
        attemptId: 'attempt-with-slow-weakness',
        concept: staleQuestionWeakness,
        missingPoint: '旧题遗漏',
        errorReason: '旧题错误',
        sourceRefs: [],
        reviewStatus: 'pending',
      })
    })

    expect(screen.getByText(newQuestionFeedback)).toBeInTheDocument()
    expect(screen.getByText('40%')).toBeInTheDocument()
    expect(screen.queryByText(staleQuestionWeakness)).not.toBeInTheDocument()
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
        explanation: retriedFeedback,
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
    expect(globalThis.document.querySelector('[data-submit-status="idle"]')).toBeEnabled()
    await user.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByText(retriedFeedback)).toBeInTheDocument()

    await act(async () => {
      resolveOldWeakness({
        id: 'old-retry-weakness',
        documentId: 'doc-1',
        learningUnitId: unit.id,
        questionId: questions[0].id,
        attemptId: 'attempt-before-retry',
        concept: staleRetriedWeakness,
        missingPoint: '旧题遗漏',
        errorReason: '旧题错误',
        sourceRefs: [],
        reviewStatus: 'pending',
      })
    })

    expect(screen.getByText(retriedFeedback)).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()
    expect(screen.queryByText(staleRetriedWeakness)).not.toBeInTheDocument()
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
    await screen.findByRole('heading', { name: nextUnitStem(1) })
    await user.click(screen.getByRole('button', { name: '返回原测试单元' }))
    expect(await screen.findByRole('heading', { name: practiceStem(0) })).toBeInTheDocument()
    expect(screen.getByText('0%')).toBeInTheDocument()

    await act(async () => {
      resolveOldSubmission({
        attemptId: 'old-generation-attempt',
        result: 'correct',
        missingPoints: [],
        errorReason: '',
        weaknessItemId: null,
        evaluation: {},
        explanation: staleGenerationFeedback,
        sourceRefs: [],
      })
    })

    expect(screen.getByRole('heading', { name: practiceStem(0) })).toBeInTheDocument()
    expect(screen.getByText('0%')).toBeInTheDocument()
    expect(screen.queryByText(staleGenerationFeedback)).not.toBeInTheDocument()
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
    expect(await screen.findByRole('heading', { name: nextUnitStem(1) })).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '返回原测试单元' }))
    expect(await screen.findByRole('heading', { name: practiceStem(0) })).toBeInTheDocument()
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

    expect(screen.getByRole('heading', { name: practiceStem(0) })).toBeInTheDocument()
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
      expect(headerProgress()).toHaveAttribute('data-question-position', '2/5')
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
    expect(headerProgress()).toHaveAttribute('data-question-position', '1/5')
    expect(screen.getByText('20%')).toBeInTheDocument()
    expect(headerProgress()).not.toHaveAttribute('data-question-position', '2/5')
    expect(globalThis.document.querySelector('[data-retry-answer-status]')).not.toBeNull()

    await user.click(screen.getByRole('button', { name: '重试获取下一题' }))
    await waitFor(() => expect(headerProgress()).toHaveAttribute('data-question-position', '2/5'))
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
      explanation: withheldExplanation,
      sourceRefs: [{ page: 1, excerpt: 'source evidence only after submit', chunkId: 'chunk-evidence-1' }],
    })

    renderPracticeWorkbench()

    const input = await screen.findByRole('textbox')
    expect(input).toBeInTheDocument()
    expect(screen.queryByText(withheldExplanation)).not.toBeInTheDocument()
    expect(screen.queryByText('source evidence only after submit')).not.toBeInTheDocument()
    expect(screen.queryByText(answerEvidence)).not.toBeInTheDocument()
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
    expect(await screen.findByText(withheldExplanation)).toBeInTheDocument()
    expect(screen.getByText(answerEvidence)).toBeInTheDocument()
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
    await waitFor(() => expect(globalThis.document.querySelector('[data-result-status]')).toHaveAttribute('data-result-status', 'skipped'))
    expect(screen.queryByText('已标记为未掌握')).not.toBeInTheDocument()
    expect(screen.queryByText('系统已将该知识点加入复习队列。')).not.toBeInTheDocument()
    expect(api.getWeaknessDetail).not.toHaveBeenCalled()
    expect(await waitFor(() => globalThis.document.querySelector('[data-next-action-status]'))).toBeEnabled()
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
    await waitFor(() => expect(globalThis.document.querySelector('[data-result-status]')).toHaveAttribute('data-result-status', 'wrong'))
    expect(globalThis.document.querySelector('[data-result-status="skipped"]')).toBeNull()
  })

})

describe('Queue document identity without a route param', () => {
  it('follows a session document written while it is mounted, without a reload', async () => {
    // R1-006: the queue used to read localStorage directly, so a session write
    // neither re-rendered it nor went through the shared identity rule.
    vi.mocked(api.getDocumentById).mockResolvedValue({ ...document, id: 'doc-live' })
    mockWeaknessList([])

    render(
      <MemoryRouter initialEntries={['/weakness']}>
        <Routes>
          <Route path="/weakness" element={<WeaknessPage />} />
        </Routes>
      </MemoryRouter>,
    )

    // no URL param and no session yet: the page has no document context
    expect(
      globalThis.document.querySelector('[data-weakness-list-status="missing_context"]'),
    ).not.toBeNull()
    expect(api.getWeaknessItems).not.toHaveBeenCalled()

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

    await waitFor(() => expect(api.getWeaknessItems).toHaveBeenCalledWith('doc-live'))
    await waitFor(() => expect(globalThis.document.querySelector('[data-weakness-list-status="empty"]')).not.toBeNull())
    expect(
      globalThis.document.querySelector('[data-weakness-list-status="missing_context"]'),
    ).toBeNull()
  })

  it('still prefers the route document over a different session document', async () => {
    // The fallback changed owner, not priority: URL > session, exactly as
    // useCurrentDocumentId orders them for every other document page.
    vi.mocked(api.getDocumentById).mockResolvedValue({ ...document, id: 'doc-url' })
    // R1-005 阶段 1：队列读取已换成弱点列表读取，身份优先级不变。
    vi.mocked(api.getWeaknessItems).mockImplementation(async (documentId) => ({
      documentId,
      items: [weaknessItem('weak-1', 'lu-1', 'pending')],
      total: 1,
    }))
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

    await waitFor(() => expect(api.getWeaknessItems).toHaveBeenCalledWith('doc-url'))
    expect(api.getWeaknessItems).not.toHaveBeenCalledWith('doc-session')
  })
})

describe('Document session projection from the queue read', () => {
  it('records a ready document with the parsed page count', async () => {
    localStorage.clear()
    mockWeaknessList([weaknessItem('weak-1', 'lu-1', 'pending')])
    renderQueue()
    await screen.findByRole('heading', { name: '核心概念' })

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
    mockWeaknessList([weaknessItem('weak-1', 'lu-1', 'pending')])
    renderQueue()
    await screen.findByRole('heading', { name: '核心概念' })

    expect(localStorage.getItem('zhifan.current-document')).toBeNull()
  })
})
