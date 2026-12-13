import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import { RecallPage } from './RecallPage'
import { LearningHistoryPage } from './LearningHistoryPage'
import { ReadingPage } from './ReadingPage'
import { createApiError } from '@/lib/api-errors'
import { modelGuidance } from '@/lib/model-guidance'
import * as api from '@/lib/api'
import type { LearningRecord, RecallQuestion, ReadingResponse } from '@/lib/api-types'

vi.mock('@/lib/api', () => ({ createAiTasks: vi.fn(), createRecall: vi.fn(), getRecall: vi.fn(), getRecallReview: vi.fn(), submitRecall: vi.fn(), saveSelfCheck: vi.fn(), startRecallReview: vi.fn(), getLearningHistory: vi.fn(), getLearningRecord: vi.fn(), getLearningUnitReading: vi.fn() }))
const reading: ReadingResponse = { documentId: 'doc', learningUnitId: 'unit', contentRevisionId: 'old', documentTitle: '资料', unitTitle: '主题', status: 'PAGE_SCOPE', limitations: ['页级来源'], blocks: [{ id: 'b', text: '字典查找失败时会抛出 KeyError。', section: null, chunkIds: ['c'], locationType: 'slide', number: 2, sources: [] }] }
const question: RecallQuestion = { questionId: 'q', documentId: 'doc', learningUnitId: 'unit', contentRevisionId: 'old', instrumentSnapshotId: 'snapshot', generationPath: 'source_bound_recall_v1', stem: '用自己的话复述刚阅读的内容', interactionMode: 'text' }
/** 断言用的数据期望值：引用 fixture 里的原文，而不是重复写死同一句话。 */
const referenceText = reading.blocks[0].text

const record: LearningRecord = { ...question, attemptId: 'a', stem: question.stem, rawAnswer: '  不会抛出 KeyError。\n ', answerPayload: {}, answerSubmittedAt: '2026-01-02T10:00:00Z', activity: 'unknown', systemEvaluation: { result: 'unknown', scorer: { identity: null, version: null }, scorerRan: false, limitations: ['没有可靠语义判断'] }, referenceReading: reading, frozenReference: reading.blocks[0].text, referenceSourceRefs: [{ chunkId: 'c', page: 2, excerpt: '原文' }], selfAssessments: [], selfAssessment: null, selfCheckedAt: null, reviewTaskId: null, sourceAttemptId: null, limitations: [] }

/** 回忆页与记录视图各有一处 `role="status"`：按区域取证，不按文本节点。 */
function statusTexts(): string[] {
  return screen.queryAllByRole('status').map((node) => node.textContent ?? '')
}

function renderFlow(path = '/recall/doc/unit') {
  return render(<MemoryRouter initialEntries={[path]}><Routes>
    <Route path="/recall/:documentId/:unitId" element={<RecallPage />} />
    <Route path="/history/:documentId" element={<LearningHistoryPage />} />
    <Route path="/history/:documentId/:attemptId" element={<LearningHistoryPage />} />
    <Route path="/read/:documentId/:unitId" element={<ReadingPage />} />
  </Routes></MemoryRouter>)
}
beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.createRecall).mockResolvedValue(question)
  vi.mocked(api.getRecall).mockResolvedValue(question)
  vi.mocked(api.getRecallReview).mockResolvedValue({ reviewTaskId: 'review', question, status: 'in_progress', attemptId: null })
  vi.mocked(api.submitRecall).mockResolvedValue(record)
  vi.mocked(api.getLearningUnitReading).mockResolvedValue(reading)
  vi.mocked(api.getLearningRecord).mockResolvedValue(record)
  vi.mocked(api.getLearningHistory).mockResolvedValue({ documentId: 'doc', attempts: [record] })
})

it('reader enters honest no-key recall; hides reference until saved answer; saves and reopens four-level check', async () => {
  const view = renderFlow('/read/doc/unit')
  fireEvent.click(await screen.findByRole('link', { name: '先自己复述一遍' }))
  expect(screen.queryByText(referenceText)).not.toBeInTheDocument()
  fireEvent.click(globalThis.document.querySelector('[data-recall-start-status="idle"]') as HTMLElement)
  await waitFor(() => expect(statusTexts()).toContainEqual(expect.stringContaining('正在回忆')))
  expect(globalThis.document.querySelector('[data-reference-status]')).toBeNull()
  expect(screen.queryByText(referenceText)).not.toBeInTheDocument()
  fireEvent.change(screen.getByRole('textbox', { name: '你的回答' }), { target: { value: record.rawAnswer } })
  fireEvent.click(globalThis.document.querySelector('[data-recall-submit-status="idle"]') as HTMLElement)
  await waitFor(() => expect(statusTexts()).toContainEqual(expect.stringContaining('已提交，等待自主核对')))
  expect(globalThis.document.querySelector('a[href="/analysis/doc"]')).toHaveAttribute('href', '/analysis/doc')
  expect(api.submitRecall).toHaveBeenCalledWith('q', record.rawAnswer, 'answer', expect.any(String), undefined)
  expect(view.container.querySelector('pre')?.textContent).toBe(record.rawAnswer)
  expect(globalThis.document.querySelector('[data-evaluation-status]')).toHaveAttribute('data-evaluation-status', 'unknown')
  expect(globalThis.document.querySelector('[data-block-location-status]')).toHaveAttribute(
    'data-block-location-status',
    `slide:${reading.blocks[0].number}`,
  )
  expect(globalThis.document.querySelector('[data-reference-precision-status]')).toHaveAttribute(
    'data-reference-precision-status',
    'page_scope',
  )
  expect(screen.getAllByRole('radio')).toHaveLength(4)
  const checked = { ...record, selfAssessment: 'DOES_NOT_MATCH' as const, selfCheckedAt: '2026-01-02T10:01:00Z', selfAssessments: [{ id: 1, selfAssessment: 'DOES_NOT_MATCH' as const, selfCheckedAt: '2026-01-02T10:01:00Z' }] }
  vi.mocked(api.saveSelfCheck).mockResolvedValue(checked)
  vi.mocked(api.getLearningRecord).mockResolvedValue(checked)
  fireEvent.click(globalThis.document.querySelector('input[value="DOES_NOT_MATCH"]') as HTMLElement)
  fireEvent.click(globalThis.document.querySelector('[data-self-check-save-status="idle"]') as HTMLElement)
  await waitFor(() => expect(statusTexts()).toContainEqual(expect.stringContaining('自主核对已保存')))
  expect(api.saveSelfCheck).toHaveBeenCalledWith('doc', 'a', 'DOES_NOT_MATCH', expect.any(String))
  fireEvent.click(screen.getByRole('link', { name: '查看资料学习历史' }))
  fireEvent.click(await screen.findByRole('link', { name: /初次\/普通回答 ·/ }))
  await waitFor(() => expect(statusTexts()).toContainEqual(expect.stringContaining('自主核对已保存')))
  expect(screen.getByRole('radio', { name: '不符合参考内容' })).toBeChecked()
  vi.mocked(api.saveSelfCheck).mockResolvedValue({ ...checked, selfAssessment: 'UNSURE', selfAssessments: [...checked.selfAssessments, { id: 2, selfAssessment: 'UNSURE', selfCheckedAt: '2026-01-02T10:02:00Z' }] })
  fireEvent.click(screen.getByRole('radio', { name: '无法确定' }))
  fireEvent.click(screen.getByRole('button', { name: '保存自主核对' }))
  await screen.findByText(/2026-01-02T10:02:00Z/)
  expect(globalThis.document.querySelector('[data-record-status]')).toHaveTextContent(
    `不符合参考内容 · ${checked.selfCheckedAt}`,
  )
})

it('saves one recall answer when two submit events arrive in the same tick', async () => {
  renderFlow('/recall/doc/unit?questionId=q')
  const answer = await screen.findByRole('textbox', { name: '你的回答' })
  fireEvent.change(answer, { target: { value: '同一份回答' } })
  const form = answer.closest('form')!
  act(() => {
    fireEvent.submit(form)
    fireEvent.submit(form)
  })

  await screen.findByRole('heading', { name: '已保存记录与自主核对' })
  expect(api.submitRecall).toHaveBeenCalledTimes(1)
})

it('labels due self-check without presenting it as judged release', async () => {
  const dueRecord = { ...record, activity: 'answer', dueRecall: true as const }
  vi.mocked(api.submitRecall).mockResolvedValueOnce(dueRecord)
  vi.mocked(api.saveSelfCheck).mockResolvedValueOnce({ ...dueRecord, selfAssessment: 'MATCHES_REFERENCE' })
  renderFlow('/recall/doc/unit?questionId=q&cardId=card-1&dueAt=2026-01-02T00%3A00%3A00Z')
  expect(await screen.findByRole('heading', { name: '到期复查 · 自主核对' })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: '返回今日学习台' })).toHaveAttribute('href', '/')
  fireEvent.change(await screen.findByRole('textbox', { name: '你的回答' }), { target: { value: '尝试回忆' } })
  fireEvent.click(screen.getByRole('button', { name: '提交回答' }))
  expect(await screen.findByText('本次回答已保存，下次复查时间已更新。')).toBeInTheDocument()
  expect(api.submitRecall).toHaveBeenCalledWith('q', '尝试回忆', 'answer', expect.any(String), undefined, {
    cardId: 'card-1', expectedReviewDueAt: '2026-01-02T00:00:00Z',
  })
  fireEvent.click(screen.getByRole('radio', { name: /^符合参考内容$/ }))
  fireEvent.click(screen.getByRole('button', { name: '保存自主核对' }))
  expect(await screen.findByText('自查通过（非变式释放）')).toBeInTheDocument()
  // 后端裁决码不再直接渲染给学习者（D-34）：`unknown` 只说“未评价”。
  expect(screen.getByText('未评价')).toBeInTheDocument()
  expect(screen.queryByText(/unknown/)).toBeNull()
})

it('wraps full unspaced frozen metadata without changing history or source facts', async () => {
  const reference = { ...reading, documentTitle: `${'LongFilename'.repeat(12)}.pptx`, unitTitle: 'LongUnitTitle'.repeat(12) }
  const historical = { ...record, referenceReading: reference }
  const original = structuredClone(historical)
  vi.mocked(api.getLearningRecord).mockResolvedValue(historical)
  renderFlow('/history/doc/a')
  // 来源覆盖度也只显示中文口径，不再把后端 `PAGE_SCOPE` 直接写进元数据（D-34）。
  const expected = `${reference.documentTitle} · ${reference.unitTitle} · 页级范围提取`
  const metadata = await screen.findByText(expected)
  expect(metadata.textContent).toBe(expected)
  expect(metadata.textContent).not.toMatch(/PAGE_SCOPE/)
  expect(metadata).toHaveClass('min-w-0', '[overflow-wrap:anywhere]')
  expect(metadata.closest('section')).toHaveClass('min-w-0')
  expect(metadata.className).not.toMatch(/truncate|line-clamp|overflow-hidden/)
  expect(historical).toEqual(original)
  expect(api.saveSelfCheck).not.toHaveBeenCalled()
  expect(api.submitRecall).not.toHaveBeenCalled()
})

it.each([true, false])('wraps long historical task/answer/reference content with source present=%s without rewriting frozen facts', async (hasSource) => {
  const token = 'UnspacedTechnicalIdentifier_'.repeat(20)
  const historical: LearningRecord = {
    ...record, stem: token, rawAnswer: `    ${token}\n\t${token}`, frozenReference: `    ${token}`,
    generationPath: 'grounded_ai_learning_v1', explanation: token,
    referenceReading: hasSource ? { ...reading, documentTitle: token, blocks: [{ ...reading.blocks[0], text: token }] } : null,
    limitations: [token], referenceSourceRefs: [{ chunkId: token, page: 2, excerpt: token }],
  }
  const original = structuredClone(historical)
  vi.mocked(api.getLearningRecord).mockResolvedValue(historical)
  const { container } = renderFlow('/history/doc/a')
  await screen.findByRole('heading', { name: '原始回答' })
  const answer = container.querySelector('pre')!
  expect(answer.textContent).toBe(historical.rawAnswer)
  expect(answer).toHaveClass('whitespace-pre-wrap')
  expect(answer.closest('section')).toHaveClass('[overflow-wrap:anywhere]')
  expect(Array.from(container.querySelectorAll('pre'), (node) => node.textContent)).toContain(historical.frozenReference)
  expect(container.textContent).toContain(historical.stem)
  expect(historical).toEqual(original)
  expect(api.saveSelfCheck).not.toHaveBeenCalled()
  expect(api.submitRecall).not.toHaveBeenCalled()
  expect(api.startRecallReview).not.toHaveBeenCalled()
})

it('wraps unknown historical generation labels and history errors without concealing their full value', async () => {
  const token = 'LegacyGenerationIdentifier_'.repeat(20)
  vi.mocked(api.getLearningHistory).mockResolvedValue({ documentId: 'doc', attempts: [{ ...record, generationPath: token }] })
  const view = renderFlow('/history/doc')
  const label = await screen.findByText(`历史任务 · ${token}`)
  expect(label.textContent).toBe(`历史任务 · ${token}`)
  // 学习历史页在壳里是 `section`（landmark 只有外壳那一个 main），断行规则不变。
  expect(label.closest('section')).toHaveClass('min-w-0', '[overflow-wrap:anywhere]')
  view.unmount()
  vi.mocked(api.getLearningHistory).mockRejectedValueOnce(new Error(token))
  renderFlow('/history/doc')
  const error = await screen.findByRole('alert')
  expect(error.textContent).toBe(token)
  expect(error.closest('section')).toHaveClass('[overflow-wrap:anywhere]')
})

it('declaring not knowing yet reads as its own honest record, never as a skip or a pass', async () => {
  const declared = { ...record, rawAnswer: '', activity: 'unknown_declared' }
  vi.mocked(api.getLearningRecord).mockResolvedValue(declared)
  vi.mocked(api.getLearningHistory).mockResolvedValue({ documentId: 'doc', attempts: [declared] })
  const detail = renderFlow('/history/doc/a')
  await waitFor(() => expect(statusTexts()).toContainEqual(expect.stringContaining('已声明暂时不会（不表示错误）')))
  expect(statusTexts().join(' ')).not.toContain('已跳过')
  expect(detail.container.querySelector('pre')?.textContent).toBe('已声明暂时不会，无回答')
  detail.unmount()
  renderFlow('/history/doc')
  const listed = await screen.findByText(/Revision：.*已声明不会/)
  expect(listed.textContent).toContain('已声明不会')
  expect(screen.queryByText(/已跳过/)).not.toBeInTheDocument()
})

it('explicit skip is unknown, not an error; historical review reuses original task with a new submission', async () => {
  vi.mocked(api.submitRecall).mockResolvedValue({ ...record, rawAnswer: '', activity: 'skip' })
  vi.mocked(api.startRecallReview).mockResolvedValue({ question, reviewTaskId: 'review' })
  renderFlow()
  fireEvent.click(screen.getByRole('button', { name: '开始回忆' }))
  fireEvent.click(await screen.findByRole('button', { name: '明确跳过' }))
  await waitFor(() => expect(statusTexts()).toContainEqual(expect.stringContaining('已跳过（不表示错误）')))
  expect(api.submitRecall).toHaveBeenCalledWith('q', '', 'skip', expect.any(String), undefined)
  fireEvent.click(screen.getByRole('button', { name: '再次主动回忆' }))
  await waitFor(() => expect(statusTexts()).toContainEqual(expect.stringContaining('正在回忆 · 复习再次回答')))
  expect(screen.queryByText('冻结参考内容与来源')).not.toBeInTheDocument()
  fireEvent.change(screen.getByRole('textbox'), { target: { value: '再次回答' } })
  fireEvent.click(screen.getByRole('button', { name: '提交回答' }))
  await waitFor(() => expect(api.submitRecall).toHaveBeenLastCalledWith('q', '再次回答', 'answer', expect.any(String), 'review'))
})

it('failed answer does not reveal reference and retry preserves exact answer and submission identity', async () => {
  vi.mocked(api.submitRecall).mockRejectedValueOnce(new Error('提交连接失败')).mockResolvedValueOnce(record)
  renderFlow()
  fireEvent.click(screen.getByRole('button', { name: '开始回忆' }))
  fireEvent.change(await screen.findByRole('textbox'), { target: { value: record.rawAnswer } })
  fireEvent.click(screen.getByRole('button', { name: '提交回答' }))
  await screen.findByRole('alert')
  expect(globalThis.document.querySelector('[data-reference-status]')).toBeNull()
  expect(screen.getByRole('textbox')).toBeDisabled()
  fireEvent.click(globalThis.document.querySelector('[data-recall-submit-status="retry"]') as HTMLElement)
  await waitFor(() =>
    expect(globalThis.document.querySelector('[data-reference-status="present"]')).not.toBeNull(),
  )
  expect(vi.mocked(api.submitRecall).mock.calls[0]).toEqual(vi.mocked(api.submitRecall).mock.calls[1])
})

it('no reliable task and history read failures show limits, not success', async () => {
  vi.mocked(api.createRecall).mockRejectedValue(new Error('无法建立可靠来源的回忆任务'))
  renderFlow()
  fireEvent.click(screen.getByRole('button', { name: '开始回忆' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('无法建立可靠来源')
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  expect(api.submitRecall).not.toHaveBeenCalled()
})

it('legacy incomplete history is read-only and never uses current material to fill missing references', async () => {
  vi.mocked(api.getLearningRecord).mockResolvedValue({ ...record, generationPath: 'unknown', referenceReading: null, frozenReference: '旧参考', instrumentSnapshotId: null })
  renderFlow('/history/doc/a')
  await screen.findByText('旧参考')
  expect(globalThis.document.querySelector('[data-reference-status="missing"]')).not.toBeNull()
  expect(screen.queryByText(referenceText)).not.toBeInTheDocument()
  expect(api.createRecall).not.toHaveBeenCalled()
  expect(api.submitRecall).not.toHaveBeenCalled()
  expect(api.startRecallReview).not.toHaveBeenCalled()
  expect(api.getLearningUnitReading).not.toHaveBeenCalled()
})

it('reopening a submitted review displays its saved record instead of inventing an active task', async () => {
  vi.mocked(api.getRecallReview).mockResolvedValue({ reviewTaskId: 'review', question, status: 'awaiting_validation', attemptId: 'a' })
  renderFlow('/recall/doc/unit?questionId=q&reviewTaskId=review')
  await screen.findByRole('heading', { name: '原始回答' })
  expect(statusTexts()).not.toContainEqual(expect.stringContaining('正在回忆 · 复习再次回答'))
  expect(api.createRecall).not.toHaveBeenCalled()
  expect(api.submitRecall).not.toHaveBeenCalled()
  expect(api.startRecallReview).not.toHaveBeenCalled()
})

it('self-check save failure keeps prior facts without a false saved state', async () => {
  vi.mocked(api.saveSelfCheck).mockRejectedValue(new Error('保存失败'))
  renderFlow('/history/doc/a')
  fireEvent.click(await screen.findByRole('radio', { name: '部分符合' }))
  fireEvent.click(screen.getByRole('button', { name: '保存自主核对' }))
  await screen.findByRole('alert')
  expect(statusTexts()).not.toContainEqual(expect.stringContaining('自主核对已保存'))
  expect(statusTexts()).toContainEqual(expect.stringContaining('已提交，等待自主核对'))
})


const aiQuestion: RecallQuestion = { ...question, generationPath: 'grounded_ai_learning_v1', stem: '请解释键不存在时的行为以及异常条件？', generationProvenance: { provider: 'controlled-mock', modelId: 'original-model', baseUrl: 'https://mock.invalid', generatedAt: '2026-01-01' } }
const aiRecord: LearningRecord = { ...record, ...aiQuestion, frozenReference: '不存在的键引发 KeyError。', explanation: '条件是键不存在。', generationProvenance: aiQuestion.generationProvenance }

it('AI entry shows generation state, preserves hidden reference, and reuses self-check/history/review', async () => {
  let resolve!: (value: Awaited<ReturnType<typeof api.createAiTasks>>) => void
  vi.mocked(api.createAiTasks).mockReturnValue(new Promise(done => { resolve = done }))
  vi.mocked(api.submitRecall).mockResolvedValue(aiRecord)
  vi.mocked(api.startRecallReview).mockResolvedValue({ question: aiQuestion, reviewTaskId: 'ai-review' })
  vi.mocked(api.getRecallReview).mockResolvedValue({ reviewTaskId: 'ai-review', question: aiQuestion, status: 'in_progress', attemptId: null })
  renderFlow('/read/doc/unit')
  fireEvent.click(await screen.findByRole('link', { name: 'AI 学习任务' }))
  fireEvent.click(screen.getByRole('button', { name: '获取 AI 学习任务' }))
  expect(globalThis.document.querySelector('[data-recall-start-status="busy"]')).toBeDisabled()
  expect(api.createRecall).not.toHaveBeenCalled()
  resolve({ status: 'generated', questions: [aiQuestion] })
  await screen.findByText(aiQuestion.stem)
  expect(screen.queryByText(aiRecord.frozenReference!)).not.toBeInTheDocument()
  expect(screen.queryByText(aiRecord.explanation!)).not.toBeInTheDocument()
  fireEvent.change(screen.getByRole('textbox'), { target: { value: record.rawAnswer } })
  fireEvent.click(screen.getByRole('button', { name: '提交回答' }))
  await screen.findByRole('heading', { name: '冻结参考答案' })
  expect(screen.getByText(aiRecord.frozenReference!)).toBeInTheDocument()
  expect(globalThis.document.querySelector('[data-record-explanation-status]')).toHaveTextContent(
    aiRecord.explanation as string,
  )
  expect(screen.getByText(/original-model/)).toBeInTheDocument()
  expect(document.body.textContent ?? '').not.toContain('Provider / Model')
  expect(document.body.textContent ?? '').not.toContain('（Revision）')
  expect(document.body.textContent ?? '').not.toContain('（Snapshot）')
  expect(document.body.textContent ?? '').not.toContain('无 Key')
  expect(globalThis.document.querySelector('[data-evaluation-status]')).toHaveAttribute('data-evaluation-status', 'unknown')
  expect(screen.getAllByRole('radio')).toHaveLength(4)
  fireEvent.click(globalThis.document.querySelector('[data-record-review-again-status="idle"]') as HTMLElement)
  await waitFor(() => expect(statusTexts()).toContainEqual(expect.stringContaining('正在回忆 · 复习再次回答')))
  expect(screen.queryByText(aiRecord.frozenReference!)).not.toBeInTheDocument()
})

it.each(['缺少 API Key，请在设置中配置。', '用户已关闭 AI。', 'AI 请求超时。', 'AI Provider 请求失败。', 'AI 返回格式无效。', 'AI 候选全部未通过结构或来源校验；未保存任务。'])('AI failure accurately reports %s and leaves no-key usable', async message => {
  vi.mocked(api.createAiTasks).mockRejectedValue(new Error(message))
  renderFlow('/recall/doc/unit?mode=ai')
  fireEvent.click(screen.getByRole('button', { name: '获取 AI 学习任务' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(message)
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  expect(screen.queryByText(/已生成并保存/)).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('link', { name: '直接从资料开始回忆' }))
  fireEvent.click(screen.getByRole('button', { name: '开始回忆' }))
  await waitFor(() => expect(statusTexts()).toContainEqual(expect.stringContaining('正在回忆')))
  expect(api.createRecall).toHaveBeenCalledTimes(1)
})

it('historical AI reuse is labeled and old rule records retain their historical identity', async () => {
  vi.mocked(api.createAiTasks).mockResolvedValue({ status: 'reused', questions: [aiQuestion] })
  const view = renderFlow('/recall/doc/unit?mode=ai')
  fireEvent.click(screen.getByRole('button', { name: '获取 AI 学习任务' }))
  await screen.findByText('复用历史 AI 任务（保留当时生成身份）')
  view.unmount()
  vi.mocked(api.getLearningRecord).mockResolvedValue({ ...record, generationPath: 'rule_generated' })
  renderFlow('/history/doc/a')
  await screen.findByText('历史任务 · rule_generated')
  expect(screen.queryByText('AI 生成 · 历史任务')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '再次复习 AI 任务' })).not.toBeInTheDocument()
})

it('multiple validated AI tasks use independent submission keys and feedback', async () => {
  vi.mocked(api.createAiTasks).mockResolvedValue({ status: 'generated', questions: [aiQuestion, { ...aiQuestion, questionId: 'q2', stem: '请解释第二个条件？' }] })
  vi.mocked(api.submitRecall).mockResolvedValue(aiRecord)
  renderFlow('/recall/doc/unit?mode=ai')
  fireEvent.click(screen.getByRole('button', { name: '获取 AI 学习任务' }))
  fireEvent.change(await screen.findByRole('textbox'), { target: { value: '第一题回答' } })
  fireEvent.click(screen.getByRole('button', { name: '提交回答' }))
  await screen.findByRole('heading', { name: '冻结参考答案' })
  fireEvent.click(screen.getByRole('button', { name: '继续任务 2' }))
  await screen.findByText('请解释第二个条件？')
  expect(screen.queryByText(aiRecord.frozenReference!)).not.toBeInTheDocument()
  fireEvent.change(screen.getByRole('textbox'), { target: { value: '第二题回答' } })
  fireEvent.click(screen.getByRole('button', { name: '提交回答' }))
  await waitFor(() => expect(api.submitRecall).toHaveBeenCalledTimes(2))
  const calls = vi.mocked(api.submitRecall).mock.calls
  expect(calls[0][0]).toBe('q'); expect(calls[1][0]).toBe('q2')
  expect(calls[0][3]).not.toBe(calls[1][3])
  await screen.findByRole('heading', { name: '冻结参考答案' })
  expect(globalThis.document.querySelector('[data-recall-continue-task="1"]')).toBeNull()
  expect(globalThis.document.querySelector('[data-recall-continue-task="2"]')).toBeNull()
})


it('a reopened basic task keeps its stored identity even when the URL requests AI mode', async () => {
  renderFlow('/recall/doc/unit?questionId=q&mode=ai')
  await screen.findByText(question.stem)
  expect(globalThis.document.querySelector('[data-recall-generation-status]')).toHaveAttribute(
    'data-recall-generation-status',
    'source_bound',
  )
  expect(globalThis.document.querySelector('[data-recall-generation-status="ai"]')).toBeNull()
  expect(api.createAiTasks).not.toHaveBeenCalled()
})

it('loads a frozen task with accessible busy state, then shows snapshot identity without reference', async () => {
  let resolve!: (value: RecallQuestion) => void
  vi.mocked(api.getRecall).mockReturnValue(new Promise(done => { resolve = done }))
  renderFlow('/recall/doc/unit?questionId=q')
  expect(screen.getByRole('status')).toHaveTextContent('读取原任务…')
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  expect(globalThis.document.querySelector('[data-recall-start-status]')).toBeNull()
  await act(async () => resolve(question))
  expect(screen.getByText('snapshot')).toBeInTheDocument()
  expect(screen.getByText('old')).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: '你的回答' })).toHaveAccessibleDescription(/保存成功后才显示冻结参考/)
  expect(screen.queryByText(record.frozenReference!)).not.toBeInTheDocument()
  expect(api.createRecall).not.toHaveBeenCalled()
})

it('failed frozen-task reads can explicitly retry without generating or submitting', async () => {
  vi.mocked(api.getRecall).mockRejectedValueOnce(new Error('读取连接失败')).mockResolvedValueOnce(question)
  renderFlow('/recall/doc/unit?questionId=q')
  expect(await screen.findByRole('alert')).toHaveTextContent('读取连接失败')
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '重试读取原任务' }))
  await screen.findByText(question.stem)
  expect(api.getRecall).toHaveBeenCalledTimes(2)
  expect(api.createRecall).not.toHaveBeenCalled()
  expect(api.submitRecall).not.toHaveBeenCalled()
})

it('rejects a mismatched frozen task instead of showing a form or another unit reference', async () => {
  vi.mocked(api.getRecall).mockResolvedValue({ ...question, learningUnitId: 'other-unit' })
  renderFlow('/recall/doc/unit?questionId=q')
  expect(await screen.findByRole('alert')).toHaveTextContent('任务与资料/单元不匹配')
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  expect(screen.queryByText(record.frozenReference!)).not.toBeInTheDocument()
  expect(api.submitRecall).not.toHaveBeenCalled()
})

it('rejects a mismatched saved review record without inventing an active task', async () => {
  vi.mocked(api.getRecallReview).mockResolvedValue({ reviewTaskId: 'review', question, status: 'awaiting_validation', attemptId: 'a' })
  vi.mocked(api.getLearningRecord).mockResolvedValue({ ...record, questionId: 'other-question' })
  renderFlow('/recall/doc/unit?questionId=q&reviewTaskId=review')
  expect(await screen.findByRole('alert')).toHaveTextContent('已保存记录与任务不匹配')
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  expect(screen.queryByText(record.frozenReference!)).not.toBeInTheDocument()
})

it('does not start a new recall for an incomplete review URL', () => {
  renderFlow('/recall/doc/unit?reviewTaskId=review')
  expect(screen.getByRole('alert')).toHaveTextContent('匹配的原任务')
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
  expect(api.createRecall).not.toHaveBeenCalled()
  expect(api.getRecallReview).not.toHaveBeenCalled()
})

it('a native answer form blocks whitespace-only input and hides reference until persistence resolves', async () => {
  let resolve!: (value: LearningRecord) => void
  vi.mocked(api.submitRecall).mockReturnValue(new Promise(done => { resolve = done }))
  const view = renderFlow()
  fireEvent.click(screen.getByRole('button', { name: '开始回忆' }))
  const textbox = await screen.findByRole('textbox', { name: '你的回答' })
  fireEvent.change(textbox, { target: { value: ' \n\t ' } })
  expect(globalThis.document.querySelector('[data-recall-submit-status="idle"]')).toBeDisabled()
  fireEvent.submit(view.container.querySelector('form')!)
  expect(api.submitRecall).not.toHaveBeenCalled()
  fireEvent.change(textbox, { target: { value: record.rawAnswer } })
  fireEvent.submit(view.container.querySelector('form')!)
  expect(textbox).toBeDisabled()
  expect(globalThis.document.querySelector('[data-recall-submit-status="saving"]')).toBeDisabled()
  const statusLabels = statusTexts()
  expect(statusLabels).toContainEqual(expect.stringContaining('正在回忆'))
  expect(statusLabels).toContainEqual(expect.stringContaining('正在保存原始回答'))
  expect(screen.queryByText(record.frozenReference!)).not.toBeInTheDocument()
  expect(screen.queryByRole('radio')).not.toBeInTheDocument()
  await act(async () => resolve(record))
  expect(globalThis.document.querySelector('[data-record-status]')).not.toBeNull()
  expect(api.submitRecall).toHaveBeenCalledWith('q', record.rawAnswer, 'answer', expect.any(String), undefined)
})

it('a failed skip retries the exact empty skip request without revealing reference or accepting changed text', async () => {
  vi.mocked(api.submitRecall).mockRejectedValueOnce(new Error('响应未确认')).mockResolvedValueOnce({ ...record, rawAnswer: '', activity: 'skip' })
  renderFlow()
  fireEvent.click(screen.getByRole('button', { name: '开始回忆' }))
  fireEvent.change(await screen.findByRole('textbox'), { target: { value: '不应作为回答提交的草稿' } })
  fireEvent.click(screen.getByRole('button', { name: '明确跳过' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('提交未确认')
  expect(screen.getByRole('textbox')).toBeDisabled()
  expect(screen.queryByText(record.frozenReference!)).not.toBeInTheDocument()
  expect(globalThis.document.querySelector('[data-recall-skip-status]')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '重试原提交' }))
  await waitFor(() => expect(statusTexts()).toContainEqual(expect.stringContaining('已跳过（不表示错误）')))
  expect(vi.mocked(api.submitRecall).mock.calls[0]).toEqual(vi.mocked(api.submitRecall).mock.calls[1])
  expect(api.submitRecall).toHaveBeenCalledWith('q', '', 'skip', expect.any(String), undefined)
})

it('empty AI deliveries show no false saved state and retain the basic recall escape', async () => {
  vi.mocked(api.createAiTasks).mockResolvedValue({ status: 'generated', questions: [] })
  renderFlow('/recall/doc/unit?mode=ai')
  fireEvent.click(screen.getByRole('button', { name: '获取 AI 学习任务' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('没有可用的 AI 任务')
  expect(screen.queryByText(/已生成并保存/)).not.toBeInTheDocument()
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  expect(globalThis.document.querySelector('a[href="/recall/doc/unit"]')).toHaveAttribute('href', '/recall/doc/unit')
})

it('AI task switching before submission stays reference-free and uses a new submission identity', async () => {
  const second = { ...aiQuestion, questionId: 'q2', stem: '第二个任务' }
  vi.mocked(api.createAiTasks).mockResolvedValue({ status: 'generated', questions: [aiQuestion, second] })
  renderFlow('/recall/doc/unit?mode=ai')
  fireEvent.click(screen.getByRole('button', { name: '获取 AI 学习任务' }))
  await screen.findByText(aiQuestion.stem)
  expect(globalThis.document.querySelector('[data-recall-task-switch="1"]')).toHaveAttribute('aria-current', 'step')
  fireEvent.change(screen.getByRole('textbox'), { target: { value: '第一题未提交草稿' } })
  fireEvent.click(screen.getByRole('button', { name: '任务 2' }))
  expect(screen.getByRole('heading', { name: second.stem })).toBeInTheDocument()
  expect(screen.getByRole('textbox')).toHaveValue('')
  expect(screen.queryByText(aiRecord.frozenReference!)).not.toBeInTheDocument()
  expect(api.submitRecall).not.toHaveBeenCalled()
})

it('AI 任务没有模型时显示同一份配置引导，而不是“任务请求失败”', async () => {
  vi.mocked(api.createAiTasks).mockRejectedValue(
    createApiError('MODEL_NOT_CONFIGURED', '服务端原话', 'no_active_provider'),
  )

  renderFlow('/recall/doc/unit?mode=ai')
  fireEvent.click(await screen.findByText('获取 AI 学习任务'))

  const guidance = await screen.findByTestId('model-guidance')
  expect(guidance).toHaveAttribute('data-model-reason', 'no_active_provider')
  expect(guidance).toHaveTextContent(modelGuidance('no_active_provider').title)
  expect(guidance).toHaveTextContent(modelGuidance('no_active_provider').detail)
  expect(screen.queryByText('任务请求失败')).not.toBeInTheDocument()
  expect(screen.queryByText('服务端原话')).not.toBeInTheDocument()
  // 无模型不是错误警报，且基础回忆入口仍然在。
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(screen.getByRole('link', { name: '直接从资料开始回忆' })).toBeInTheDocument()
})
