import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import { RecallPage } from './RecallPage'
import { LearningHistoryPage } from './LearningHistoryPage'
import { ReadingPage } from './ReadingPage'
import * as api from '@/lib/api'
import type { LearningRecord, RecallQuestion, ReadingResponse } from '@/lib/api-types'

vi.mock('@/lib/api', () => ({ createAiTasks: vi.fn(), createRecall: vi.fn(), getRecall: vi.fn(), getRecallReview: vi.fn(), submitRecall: vi.fn(), saveSelfCheck: vi.fn(), startRecallReview: vi.fn(), getLearningHistory: vi.fn(), getLearningRecord: vi.fn(), getLearningUnitReading: vi.fn() }))
const reading: ReadingResponse = { documentId: 'doc', learningUnitId: 'unit', contentRevisionId: 'old', documentTitle: '资料', unitTitle: '主题', status: 'PAGE_SCOPE', limitations: ['页级来源'], blocks: [{ id: 'b', text: '字典查找失败时会抛出 KeyError。', section: null, chunkIds: ['c'], locationType: 'slide', number: 2, sources: [] }] }
const question: RecallQuestion = { questionId: 'q', documentId: 'doc', learningUnitId: 'unit', contentRevisionId: 'old', instrumentSnapshotId: 'snapshot', generationPath: 'source_bound_recall_v1', stem: '用自己的话复述刚阅读的内容', interactionMode: 'text' }
const record: LearningRecord = { ...question, attemptId: 'a', stem: question.stem, rawAnswer: '  不会抛出 KeyError。\n ', answerPayload: {}, answerSubmittedAt: '2026-01-02T10:00:00Z', activity: 'unknown', systemEvaluation: { result: 'unknown', scorer: { identity: null, version: null }, scorerRan: false, limitations: ['没有可靠语义判断'] }, referenceReading: reading, frozenReference: reading.blocks[0].text, referenceSourceRefs: [{ chunkId: 'c', page: 2, excerpt: '原文' }], selfAssessments: [], selfAssessment: null, selfCheckedAt: null, reviewTaskId: null, sourceAttemptId: null, limitations: [] }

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
  fireEvent.click(await screen.findByRole('link', { name: '开始无 Key 主动回忆' }))
  expect(screen.queryByText('字典查找失败时会抛出 KeyError。')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '开始主动回忆' }))
  await screen.findByText('正在回忆')
  expect(screen.queryByText('冻结参考内容与来源')).not.toBeInTheDocument()
  expect(screen.queryByText('字典查找失败时会抛出 KeyError。')).not.toBeInTheDocument()
  fireEvent.change(screen.getByRole('textbox', { name: '你的回答' }), { target: { value: record.rawAnswer } })
  fireEvent.click(screen.getByRole('button', { name: '提交回答' }))
  await screen.findByText('已提交，等待自主核对')
  expect(screen.getByRole('link', { name: '继续学习 · 选择当前单元' })).toHaveAttribute('href', '/analysis/doc')
  expect(api.submitRecall).toHaveBeenCalledWith('q', record.rawAnswer, 'answer', expect.any(String), undefined)
  expect(view.container.querySelector('pre')?.textContent).toBe(record.rawAnswer)
  expect(screen.getByText('未评价（unknown）')).toBeInTheDocument()
  expect(screen.getByText('幻灯片 2')).toBeInTheDocument()
  expect(screen.getByText('页/幻灯片范围，不是精确字符引用。')).toBeInTheDocument()
  expect(screen.getAllByRole('radio')).toHaveLength(4)
  const checked = { ...record, selfAssessment: 'DOES_NOT_MATCH' as const, selfCheckedAt: '2026-01-02T10:01:00Z', selfAssessments: [{ id: 1, selfAssessment: 'DOES_NOT_MATCH' as const, selfCheckedAt: '2026-01-02T10:01:00Z' }] }
  vi.mocked(api.saveSelfCheck).mockResolvedValue(checked)
  vi.mocked(api.getLearningRecord).mockResolvedValue(checked)
  fireEvent.click(screen.getByRole('radio', { name: '不符合参考内容' }))
  fireEvent.click(screen.getByRole('button', { name: '保存自主核对' }))
  await screen.findByText('自主核对已保存')
  expect(api.saveSelfCheck).toHaveBeenCalledWith('doc', 'a', 'DOES_NOT_MATCH', expect.any(String))
  fireEvent.click(screen.getByRole('link', { name: '查看资料学习历史' }))
  fireEvent.click(await screen.findByRole('link', { name: /初次\/普通回答 ·/ }))
  await screen.findByText('自主核对已保存')
  expect(screen.getByRole('radio', { name: '不符合参考内容' })).toBeChecked()
  vi.mocked(api.saveSelfCheck).mockResolvedValue({ ...checked, selfAssessment: 'UNSURE', selfAssessments: [...checked.selfAssessments, { id: 2, selfAssessment: 'UNSURE', selfCheckedAt: '2026-01-02T10:02:00Z' }] })
  fireEvent.click(screen.getByRole('radio', { name: '无法确定' }))
  fireEvent.click(screen.getByRole('button', { name: '保存自主核对' }))
  await screen.findByText(/2026-01-02T10:02:00Z/)
  expect(screen.getByText(/不符合参考内容 · 2026-01-02T10:01:00Z/)).toBeInTheDocument()
})

it('explicit skip is unknown, not an error; historical review reuses original task with a new submission', async () => {
  vi.mocked(api.submitRecall).mockResolvedValue({ ...record, rawAnswer: '', activity: 'skip' })
  vi.mocked(api.startRecallReview).mockResolvedValue({ question, reviewTaskId: 'review' })
  renderFlow()
  fireEvent.click(screen.getByRole('button', { name: '开始主动回忆' }))
  fireEvent.click(await screen.findByRole('button', { name: '明确跳过' }))
  await screen.findByText(/已跳过（不表示错误）/)
  expect(api.submitRecall).toHaveBeenCalledWith('q', '', 'skip', expect.any(String), undefined)
  fireEvent.click(screen.getByRole('button', { name: '再次主动回忆' }))
  await screen.findByText('正在回忆 · 复习再次回答')
  expect(screen.queryByText('冻结参考内容与来源')).not.toBeInTheDocument()
  fireEvent.change(screen.getByRole('textbox'), { target: { value: '再次回答' } })
  fireEvent.click(screen.getByRole('button', { name: '提交回答' }))
  await waitFor(() => expect(api.submitRecall).toHaveBeenLastCalledWith('q', '再次回答', 'answer', expect.any(String), 'review'))
})

it('failed answer does not reveal reference and retry preserves exact answer and submission identity', async () => {
  vi.mocked(api.submitRecall).mockRejectedValueOnce(new Error('提交连接失败')).mockResolvedValueOnce(record)
  renderFlow()
  fireEvent.click(screen.getByRole('button', { name: '开始主动回忆' }))
  fireEvent.change(await screen.findByRole('textbox'), { target: { value: record.rawAnswer } })
  fireEvent.click(screen.getByRole('button', { name: '提交回答' }))
  await screen.findByRole('alert')
  expect(screen.queryByText('冻结参考内容与来源')).not.toBeInTheDocument()
  expect(screen.getByRole('textbox')).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: '重试原提交' }))
  await screen.findByText('冻结参考内容与来源')
  expect(vi.mocked(api.submitRecall).mock.calls[0]).toEqual(vi.mocked(api.submitRecall).mock.calls[1])
})

it('no reliable task and history read failures show limits, not success', async () => {
  vi.mocked(api.createRecall).mockRejectedValue(new Error('无法建立可靠来源的回忆任务'))
  renderFlow()
  fireEvent.click(screen.getByRole('button', { name: '开始主动回忆' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('无法建立可靠来源')
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  expect(api.submitRecall).not.toHaveBeenCalled()
})

it('legacy incomplete history is read-only and never uses current material to fill missing references', async () => {
  vi.mocked(api.getLearningRecord).mockResolvedValue({ ...record, generationPath: 'unknown', referenceReading: null, frozenReference: '旧参考', instrumentSnapshotId: null })
  renderFlow('/history/doc/a')
  await screen.findByText('旧参考')
  expect(screen.getByText(/无法定位完整原文/)).toBeInTheDocument()
  expect(screen.queryByText('字典查找失败时会抛出 KeyError。')).not.toBeInTheDocument()
  expect(api.createRecall).not.toHaveBeenCalled()
  expect(api.submitRecall).not.toHaveBeenCalled()
  expect(api.startRecallReview).not.toHaveBeenCalled()
  expect(api.getLearningUnitReading).not.toHaveBeenCalled()
})

it('reopening a submitted review displays its saved record instead of inventing an active task', async () => {
  vi.mocked(api.getRecallReview).mockResolvedValue({ reviewTaskId: 'review', question, status: 'awaiting_validation', attemptId: 'a' })
  renderFlow('/recall/doc/unit?questionId=q&reviewTaskId=review')
  await screen.findByText('原始回答')
  expect(screen.queryByText('正在回忆 · 复习再次回答')).not.toBeInTheDocument()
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
  expect(screen.queryByText('自主核对已保存')).not.toBeInTheDocument()
  expect(screen.getByText('已提交，等待自主核对')).toBeInTheDocument()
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
  fireEvent.click(screen.getByRole('button', { name: '生成 AI 学习任务' }))
  expect(screen.getByRole('button', { name: '正在生成 AI 任务…' })).toBeDisabled()
  expect(api.createRecall).not.toHaveBeenCalled()
  resolve({ status: 'generated', questions: [aiQuestion] })
  await screen.findByText(aiQuestion.stem)
  expect(screen.queryByText(aiRecord.frozenReference!)).not.toBeInTheDocument()
  expect(screen.queryByText(aiRecord.explanation!)).not.toBeInTheDocument()
  fireEvent.change(screen.getByRole('textbox'), { target: { value: record.rawAnswer } })
  fireEvent.click(screen.getByRole('button', { name: '提交回答' }))
  await screen.findByText('冻结参考答案')
  expect(screen.getByText(aiRecord.frozenReference!)).toBeInTheDocument()
  expect(screen.getByText(`解释：${aiRecord.explanation}`)).toBeInTheDocument()
  expect(screen.getByText(/original-model/)).toBeInTheDocument()
  expect(screen.getByText('未评价（unknown）')).toBeInTheDocument()
  expect(screen.getAllByRole('radio')).toHaveLength(4)
  fireEvent.click(screen.getByRole('button', { name: '再次复习 AI 任务' }))
  await screen.findByText('正在回忆 · 复习再次回答')
  expect(screen.queryByText(aiRecord.frozenReference!)).not.toBeInTheDocument()
})

it.each(['缺少 API Key，请在设置中配置。', '用户已关闭 AI。', 'AI 请求超时。', 'AI Provider 请求失败。', 'AI 返回格式无效。', 'AI 候选全部未通过结构或来源校验；未保存任务。'])('AI failure accurately reports %s and leaves no-key usable', async message => {
  vi.mocked(api.createAiTasks).mockRejectedValue(new Error(message))
  renderFlow('/recall/doc/unit?mode=ai')
  fireEvent.click(screen.getByRole('button', { name: '生成 AI 学习任务' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(message)
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  expect(screen.queryByText(/已生成并保存/)).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('link', { name: '基础主动回忆（无需 AI）' }))
  fireEvent.click(screen.getByRole('button', { name: '开始主动回忆' }))
  await screen.findByText('正在回忆')
  expect(api.createRecall).toHaveBeenCalledTimes(1)
})

it('historical AI reuse is labeled and old rule records retain their historical identity', async () => {
  vi.mocked(api.createAiTasks).mockResolvedValue({ status: 'reused', questions: [aiQuestion] })
  const view = renderFlow('/recall/doc/unit?mode=ai')
  fireEvent.click(screen.getByRole('button', { name: '生成 AI 学习任务' }))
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
  fireEvent.click(screen.getByRole('button', { name: '生成 AI 学习任务' }))
  fireEvent.change(await screen.findByRole('textbox'), { target: { value: '第一题回答' } })
  fireEvent.click(screen.getByRole('button', { name: '提交回答' }))
  await screen.findByText('冻结参考答案')
  fireEvent.click(screen.getByRole('button', { name: '继续任务 2' }))
  await screen.findByText('请解释第二个条件？')
  expect(screen.queryByText(aiRecord.frozenReference!)).not.toBeInTheDocument()
  fireEvent.change(screen.getByRole('textbox'), { target: { value: '第二题回答' } })
  fireEvent.click(screen.getByRole('button', { name: '提交回答' }))
  await waitFor(() => expect(api.submitRecall).toHaveBeenCalledTimes(2))
  const calls = vi.mocked(api.submitRecall).mock.calls
  expect(calls[0][0]).toBe('q'); expect(calls[1][0]).toBe('q2')
  expect(calls[0][3]).not.toBe(calls[1][3])
})


it('a reopened basic task keeps its stored identity even when the URL requests AI mode', async () => {
  renderFlow('/recall/doc/unit?questionId=q&mode=ai')
  await screen.findByText(question.stem)
  expect(screen.getByRole('heading', { name: '无 Key 主动回忆' })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'AI 学习任务' })).not.toBeInTheDocument()
  expect(api.createAiTasks).not.toHaveBeenCalled()
})
