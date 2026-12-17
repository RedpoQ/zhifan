import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  getSelfTest,
  startSelfTest,
  submitSelfTest,
  updateSelfTestItem,
  type SelfTestFeedback,
  type SelfTestItem,
  type SelfTestSession,
} from '@/lib/clients/self-tests'

import { TimedSelfTestPanel } from './TimedSelfTestPanel'

vi.mock('@/lib/clients/self-tests', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/self-tests')>()
  return {
    ...actual,
    getSelfTest: vi.fn(),
    startSelfTest: vi.fn(),
    updateSelfTestItem: vi.fn(),
    submitSelfTest: vi.fn(),
  }
})

function item(overrides: Partial<SelfTestItem> & Pick<SelfTestItem, 'id' | 'sequence' | 'questionId' | 'stem'>): SelfTestItem {
  return {
    type: 'short_answer',
    interactionMode: 'recall',
    options: [],
    difficulty: 'medium',
    draftAnswer: '',
    draftAnswerPayload: {},
    markedDoubt: false,
    skipped: false,
    ...overrides,
  }
}

const firstItem = item({ id: 'item-1', sequence: 1, questionId: 'q-1', stem: '什么是闭包？' })
const secondItem = item({ id: 'item-2', sequence: 2, questionId: 'q-2', stem: '什么是事件循环？' })

function makeSession(overrides: Partial<SelfTestSession> = {}): SelfTestSession {
  return {
    id: 'st-1',
    scopeKind: 'document',
    scopeId: 'doc-1',
    title: '资料定时自测',
    status: 'active',
    durationSeconds: 300,
    startedAt: '2026-04-20T10:00:00Z',
    deadlineAt: '2026-04-20T10:05:00Z',
    serverNow: '2026-04-20T10:02:00Z',
    remainingSeconds: 180,
    expired: false,
    revision: 1,
    items: [firstItem, secondItem],
    counts: { total: 2, answered: 0, skipped: 0, unanswered: 2, markedDoubt: 0 },
    ...overrides,
  }
}

const feedback: SelfTestFeedback = {
  submittedAt: '2026-04-20T10:04:00Z',
  counts: {
    total: 2,
    answered: 1,
    skipped: 1,
    unanswered: 0,
    markedDoubt: 0,
    correct: 1,
    partial: 0,
    wrong: 0,
    unknown: 1,
  },
  items: [
    {
      itemId: 'item-1',
      questionId: 'q-1',
      sequence: 1,
      status: 'answered',
      result: 'correct',
      attemptId: 'attempt-1',
      markedDoubt: false,
      skipped: false,
      missingPoints: [],
      errorReason: '',
      evaluation: {},
      explanation: '闭包保存了外层作用域中的变量。',
      sourceRefs: [],
      review: null,
    },
    {
      itemId: 'item-2',
      questionId: 'q-2',
      sequence: 2,
      status: 'skipped',
      result: 'unknown',
      attemptId: 'attempt-2',
      markedDoubt: false,
      skipped: true,
      missingPoints: [],
      errorReason: '',
      evaluation: {},
      explanation: '',
      sourceRefs: [],
      review: null,
    },
  ],
  schedulingAdvanced: false,
  formalEvidenceWritten: false,
}

describe('TimedSelfTestPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('starts a prepared self-test, shows the server timer, and saves doubt and skip without local grading', async () => {
    const prepared = makeSession({ status: 'prepared', startedAt: null, deadlineAt: null, remainingSeconds: null, expired: false })
    const active = makeSession()
    const marked = makeSession({
      items: [{ ...firstItem, draftAnswer: '闭包捕获外层变量', markedDoubt: true }, secondItem],
      counts: { total: 2, answered: 1, skipped: 0, unanswered: 1, markedDoubt: 1 },
      revision: 2,
    })
    const skipped = makeSession({
      items: [{ ...firstItem, draftAnswer: '闭包捕获外层变量', markedDoubt: true }, { ...secondItem, skipped: true }],
      counts: { total: 2, answered: 1, skipped: 1, unanswered: 0, markedDoubt: 1 },
      revision: 3,
    })
    vi.mocked(getSelfTest).mockResolvedValue(prepared)
    vi.mocked(startSelfTest).mockResolvedValue(active)
    vi.mocked(updateSelfTestItem).mockResolvedValueOnce(marked).mockResolvedValueOnce(skipped)

    render(<TimedSelfTestPanel selfTestId="st-1" />)

    expect(await screen.findByText(/什么是闭包？/)).toBeInTheDocument()
    expect(startSelfTest).toHaveBeenCalledWith('st-1', expect.any(AbortSignal))
    expect(screen.getByTestId('self-test-timer')).toHaveTextContent('剩余 3:00')
    expect(screen.queryByTestId('self-test-feedback')).not.toBeInTheDocument()

    const first = screen.getByTestId('self-test-item-q-1')
    fireEvent.change(within(first).getByLabelText('第 1 题作答'), { target: { value: '闭包捕获外层变量' } })
    fireEvent.click(within(first).getByRole('button', { name: '标疑' }))
    fireEvent.click(within(first).getByRole('button', { name: '保存本题' }))

    await waitFor(() => expect(updateSelfTestItem).toHaveBeenNthCalledWith(1, 'st-1', 'item-1', {
      answer: '闭包捕获外层变量',
      markedDoubt: true,
      skipped: false,
    }))
    await waitFor(() => expect(within(first).getByRole('button', { name: '标疑' })).toHaveAttribute('aria-pressed', 'true'))

    const second = screen.getByTestId('self-test-item-q-2')
    fireEvent.click(within(second).getByRole('button', { name: '跳过' }))
    expect(within(second).getByLabelText('第 2 题作答')).toBeDisabled()
    fireEvent.click(within(second).getByRole('button', { name: '保存本题' }))

    await waitFor(() => expect(updateSelfTestItem).toHaveBeenNthCalledWith(2, 'st-1', 'item-2', {
      answer: '',
      markedDoubt: false,
      skipped: true,
    }))
    expect(await screen.findByText(/跳过 1 · 未答 0/)).toBeInTheDocument()
  })

  it('flushes dirty edits on submit and renders post-submit feedback from the existing answer owner', async () => {
    const active = makeSession()
    const submitted = makeSession({ status: 'submitted', feedback, remainingSeconds: 0, expired: false })
    vi.mocked(getSelfTest).mockResolvedValue(active)
    vi.mocked(updateSelfTestItem).mockResolvedValue(active)
    vi.mocked(submitSelfTest).mockResolvedValue(submitted)

    render(<TimedSelfTestPanel selfTestId="st-1" />)
    expect(await screen.findByText(/什么是闭包？/)).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('第 1 题作答'), { target: { value: '闭包捕获外层变量' } })
    const second = screen.getByTestId('self-test-item-q-2')
    fireEvent.click(within(second).getByRole('button', { name: '跳过' }))
    fireEvent.click(screen.getByRole('button', { name: '交卷' }))

    await waitFor(() => expect(updateSelfTestItem).toHaveBeenCalledTimes(2))
    expect(updateSelfTestItem).toHaveBeenNthCalledWith(1, 'st-1', 'item-1', {
      answer: '闭包捕获外层变量',
      markedDoubt: false,
      skipped: false,
    })
    expect(updateSelfTestItem).toHaveBeenNthCalledWith(2, 'st-1', 'item-2', {
      answer: '',
      markedDoubt: false,
      skipped: true,
    })
    await waitFor(() => expect(submitSelfTest).toHaveBeenCalledWith('st-1', {
      idempotencyKey: expect.stringMatching(/^self-test-submit-/),
    }))

    const result = await screen.findByTestId('self-test-feedback')
    expect(result).toHaveTextContent('判定统计：正确 1 · 部分正确 0 · 错误 0 · 无法判定 1')
    expect(result).toHaveTextContent('跳过与未答不计错')
    expect(result).toHaveTextContent('本次自测不推进复习排期，也不写入正式证据。')
    expect(screen.getByTestId('self-test-feedback-q-1')).toHaveTextContent('闭包保存了外层作用域中的变量。')
    expect(screen.getByTestId('self-test-feedback-q-2')).toHaveTextContent('已跳过（不计错）')
    expect(screen.queryByRole('button', { name: '交卷' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('第 1 题作答')).not.toBeInTheDocument()
  })

  it('freezes edits after the server deadline and submits only already-saved drafts', async () => {
    const expiredSession = makeSession({
      remainingSeconds: 0,
      expired: true,
      items: [
        { ...firstItem, draftAnswer: '时限内已保存' },
        secondItem,
      ],
      counts: { total: 2, answered: 1, skipped: 0, unanswered: 1, markedDoubt: 0 },
    })
    vi.mocked(getSelfTest).mockResolvedValue(expiredSession)
    vi.mocked(submitSelfTest).mockResolvedValue(makeSession({ status: 'submitted', feedback }))

    render(<TimedSelfTestPanel selfTestId="st-1" />)

    expect(await screen.findByText(/时间已到；作答修改已冻结/)).toBeInTheDocument()
    const first = screen.getByTestId('self-test-item-q-1')
    expect(within(first).getByLabelText('第 1 题作答')).toBeDisabled()
    expect(within(first).getByRole('button', { name: '标疑' })).toBeDisabled()
    expect(within(first).getByRole('button', { name: '跳过' })).toBeDisabled()
    expect(within(first).getByRole('button', { name: '保存本题' })).toBeDisabled()
    expect(screen.getByRole('button', { name: '交卷' })).toBeEnabled()

    fireEvent.click(screen.getByRole('button', { name: '交卷' }))
    await waitFor(() => expect(submitSelfTest).toHaveBeenCalledTimes(1))
    expect(updateSelfTestItem).not.toHaveBeenCalled()
    expect(await screen.findByTestId('self-test-feedback')).toBeInTheDocument()
  })

  it('reopens an active self-test with persisted drafts, skip flag and remaining server time', async () => {
    const reopened = makeSession({
      items: [
        { ...firstItem, draftAnswer: '已保存的草稿', markedDoubt: true },
        { ...secondItem, skipped: true },
      ],
      remainingSeconds: 42,
      counts: { total: 2, answered: 1, skipped: 1, unanswered: 0, markedDoubt: 1 },
      revision: 4,
    })
    vi.mocked(getSelfTest).mockResolvedValue(reopened)

    render(<TimedSelfTestPanel selfTestId="st-1" />)

    expect(await screen.findByLabelText('第 1 题作答')).toHaveValue('已保存的草稿')
    expect(startSelfTest).not.toHaveBeenCalled()
    expect(screen.getByTestId('self-test-timer')).toHaveTextContent(/剩余 0:4[12]/)
    const second = screen.getByTestId('self-test-item-q-2')
    expect(within(second).getByRole('button', { name: '跳过' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByTestId('self-test-counts')).toHaveTextContent('跳过 1 · 未答 0 · 标疑 1')
  })

  it('题号导航点击后聚焦对应题目', async () => {
    vi.mocked(getSelfTest).mockResolvedValue(makeSession())

    render(<TimedSelfTestPanel selfTestId="st-1" />)

    await screen.findByLabelText('第 1 题作答')
    const nav = screen.getByRole('navigation', { name: '自测题号导航' })
    fireEvent.click(within(nav).getByRole('button', { name: '跳到第 2 题（未作答）' }))
    expect(screen.getByTestId('self-test-item-q-2')).toHaveFocus()
  })
})
