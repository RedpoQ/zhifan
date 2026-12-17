import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useSearchParams } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getDocuments } from '@/lib/api'
import {
  createSelfTest,
  getSelfTest,
  startSelfTest,
  type SelfTestSession,
} from '@/lib/clients/self-tests'

import { PracticePage } from './StudyCollections'

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return { ...actual, getDocuments: vi.fn() }
})

vi.mock('@/lib/clients/self-tests', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/self-tests')>()
  return {
    ...actual,
    createSelfTest: vi.fn(),
    getSelfTest: vi.fn(),
    startSelfTest: vi.fn(),
  }
})

function SearchProbe() {
  const [params] = useSearchParams()
  return <output data-testid="self-test-search">{params.get('selfTest') ?? ''}</output>
}

const activeSession: SelfTestSession = {
  id: 'st-9',
  scopeKind: 'document',
  scopeId: 'doc-1',
  title: '资料自测',
  status: 'active',
  durationSeconds: 300,
  startedAt: '2026-04-20T10:00:00Z',
  deadlineAt: '2026-04-20T10:05:00Z',
  serverNow: '2026-04-20T10:00:00Z',
  remainingSeconds: 300,
  expired: false,
  revision: 1,
  items: [{
    id: 'item-1',
    sequence: 1,
    questionId: 'q-1',
    type: 'short_answer',
    interactionMode: 'recall',
    stem: '自测题目内容',
    options: [],
    difficulty: 'medium',
    draftAnswer: '',
    draftAnswerPayload: {},
    markedDoubt: false,
    skipped: false,
  }],
  counts: { total: 1, answered: 0, skipped: 0, unanswered: 1, markedDoubt: 0 },
}

describe('PracticePage timed self-test entry', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(getDocuments).mockResolvedValue({
      documents: [{
        id: 'doc-1',
        title: '示例资料',
        fileName: 'example.md',
        status: 'ready',
      }],
    } as Awaited<ReturnType<typeof getDocuments>>)
    vi.mocked(createSelfTest).mockResolvedValue({ id: 'st-9', status: 'prepared' } as SelfTestSession)
    vi.mocked(startSelfTest).mockResolvedValue({ id: 'st-9', status: 'active' } as SelfTestSession)
    vi.mocked(getSelfTest).mockResolvedValue(activeSession)
  })

  it('creates and starts a document self-test from the ready document row, then opens the panel', async () => {
    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
        <SearchProbe />
      </MemoryRouter>,
    )

    const entry = await screen.findByRole('button', { name: '为 示例资料 开始定时自测' })
    fireEvent.click(entry)

    await waitFor(() => expect(createSelfTest).toHaveBeenCalledWith({
      scopeKind: 'document',
      scopeId: 'doc-1',
      durationSeconds: 300,
      idempotencyKey: expect.stringMatching(/^self-test-create-/),
    }))
    await waitFor(() => expect(startSelfTest).toHaveBeenCalledWith('st-9'))
    expect(await screen.findByTestId('self-test-search')).toHaveTextContent('st-9')
    expect(await screen.findByText(/自测题目内容/)).toBeInTheDocument()
  })

  it('shows dual-path empty guidance and hides search when no documents exist', async () => {
    vi.mocked(getDocuments).mockResolvedValue({
      documents: [],
      total: 0,
    })

    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    expect(await screen.findByTestId('practice-empty-guide')).toBeInTheDocument()
    expect(screen.getByText('从学习资料开始练习')).toBeInTheDocument()
    expect(screen.getByText('回到「今天」直接提问开始')).toBeInTheDocument()
    expect(screen.queryByPlaceholderText('按资料搜索作答记录')).not.toBeInTheDocument()
  })
})
