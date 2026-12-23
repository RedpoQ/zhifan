import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getDocuments, getLearningUnits } from '@/lib/api'
import { compressStudyThreadTitle, listStudyThreads, notifyStudyThreadsChanged } from '@/lib/clients/study-threads'
import { StudyThreadsEntryPage } from './StudyThreadsEntryPage'

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    listStudyThreads: vi.fn(),
    compressStudyThreadTitle: vi.fn(),
    createStudyThread: vi.fn(),
  }
})

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getDocuments: vi.fn(),
    getLearningUnits: vi.fn(),
  }
})

const compressStudyThreadTitleMock = vi.mocked(compressStudyThreadTitle)
const listThreadsMock = vi.mocked(listStudyThreads)
const getDocumentsMock = vi.mocked(getDocuments)
const getLearningUnitsMock = vi.mocked(getLearningUnits)

describe('StudyThreadsEntryPage (#157 & #154)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    compressStudyThreadTitleMock.mockResolvedValue({ title: '实验报告' })
    listThreadsMock.mockResolvedValue({ threads: [], nextCursor: null })
    getDocumentsMock.mockResolvedValue({ documents: [], total: 0 })
    getLearningUnitsMock.mockResolvedValue({ documentId: 'doc-123', units: [], total: 0 })
  })

  it('explains why submit is disabled when problem is empty and enables once filled', async () => {
    render(
      <MemoryRouter>
        <StudyThreadsEntryPage />
      </MemoryRouter>,
    )

    const submitBtn = await screen.findByRole('button', { name: '开始学习' })
    expect(submitBtn).toBeDisabled()
    expect(submitBtn.className).toContain('whitespace-nowrap')
    expect(submitBtn).toHaveAttribute('aria-describedby', 'new-thread-submit-hint')

    const emptyHint = screen.getByTestId('new-thread-empty-hint')
    expect(emptyHint).toHaveTextContent('请先在上方填写想解决的问题后再开始')

    const problemInput = screen.getByLabelText('我现在卡在哪件事 / 这轮想解决什么问题？')
    fireEvent.change(problemInput, { target: { value: '梳理实验报告的因果边界' } })

    expect(submitBtn).toBeEnabled()
    expect(screen.queryByTestId('new-thread-empty-hint')).not.toBeInTheDocument()
    expect(document.getElementById('new-thread-submit-hint')).toHaveTextContent(
      '会自动创建专属作品草稿笔记与教练对话，不覆盖已有笔记。',
    )
  })

  it('removes 刷新列表 noise, auto-refreshes on thread change, and keeps primary <= 1 (#160)', async () => {
    const { container } = render(
      <MemoryRouter>
        <StudyThreadsEntryPage />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { name: '进行中的学习' })
    expect(screen.queryByRole('button', { name: '刷新列表' })).not.toBeInTheDocument()
    expect(listThreadsMock).toHaveBeenCalledTimes(1)

    act(() => {
      notifyStudyThreadsChanged()
    })
    await waitFor(() => expect(listThreadsMock).toHaveBeenCalledTimes(2))

    const primaryButtons = Array.from(container.querySelectorAll('button, a')).filter((el) =>
      (el.getAttribute('class') ?? '').includes('bg-[var(--primary)]'),
    )
    expect(primaryButtons).toHaveLength(1)
  })

  it('auto-opens SourcePicker with documentId preselected from query param (#160)', async () => {
    getDocumentsMock.mockResolvedValue({
      documents: [
        {
          id: 'doc-123',
          title: '数据结构讲义',
          fileName: 'ds.md',
          pageCount: 1,
          chunkCount: 2,
          status: 'ready',
          createdAt: '2026-11-20T00:00:00Z',
        },
      ],
      total: 1,
    })

    const { container } = render(
      <MemoryRouter initialEntries={['/?documentId=doc-123']}>
        <StudyThreadsEntryPage />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('button', { name: '已预选资料（请选择学习单元）' })).toBeInTheDocument()
    const docSelect = (await screen.findByLabelText('资料文档')) as HTMLSelectElement
    expect(docSelect.value).toBe('doc-123')
    expect(getLearningUnitsMock).toHaveBeenCalledWith('doc-123')

    const primaryButtons = Array.from(container.querySelectorAll('button, a')).filter((el) =>
      (el.getAttribute('class') ?? '').includes('bg-[var(--primary)]'),
    )
    expect(primaryButtons).toHaveLength(1)
  })

  it('shows the read-only record summary inside each existing learning record entry (#1006)', async () => {
    const summaryItem = {
      threadId: 'thread-1006',
      taskKey: 'question:q-1',
      taskLabel: '第 1 题：求网络地址',
      category: 'independent' as const,
      categoryLabel: '独立完成',
      bucket: 'progress' as const,
      basis: '正式作答 attempt-1 结果正确，作答前应用内未展示提示',
      limitations: ['应用内记录不能证明外部无辅助，明确未记录不等于完全独立'],
      occurredAt: '2026-01-01T00:00:00+00:00',
      record: {
        kind: 'challenge',
        id: 'response-1',
        threadId: 'thread-1006',
        attemptId: 'attempt-1',
        promptId: 'prompt-1',
        responseId: 'response-1',
        documentId: 'doc-1',
      },
      recordId: 'response-1',
    }
    listThreadsMock.mockResolvedValue({
      threads: [
        {
          id: 'thread-1006',
          title: '子网划分复习',
          problemStatement: '讲清子网掩码如何改变同网判断',
          revision: 3,
          sourceRef: null,
          noteId: null,
          conversationId: null,
          reviewSessionId: null,
          objectiveVersionId: null,
          createdAt: '2026-01-01T00:00:00+00:00',
          updatedAt: '2026-01-01T00:00:00+00:00',
          checkpointSummary: '能区分网络地址',
          nextAction: '做一道新题',
          schedule: null,
          recordSummary: {
            version: 'thread_record_summary_v1',
            threadId: 'thread-1006',
            state: 'ready',
            items: [summaryItem],
            progress: [summaryItem],
            needsHelp: [],
            toVerify: [],
            withdrawnCount: 0,
            counts: { progress: 1, needsHelp: 0, toVerify: 0 },
            limitations: ['只展示已有记录，不代表长期能力或掌握结论'],
          },
        },
      ],
      nextCursor: null,
    })
    render(
      <MemoryRouter>
        <StudyThreadsEntryPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('有依据的进展 1')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '查看记录摘要（1 条）' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /子网划分复习/ })).toHaveAttribute('href', '/threads/thread-1006')
  })

  it('unifies card hierarchy across form and thread list, removes engineering jargon, and balances title/source row', async () => {
    const { container } = render(
      <MemoryRouter>
        <StudyThreadsEntryPage />
      </MemoryRouter>,
    )

    const createSection = await screen.findByRole('region', { name: '开始新学习' })
    const listSection = screen.getByRole('region', { name: '最近的学习记录' })

    expect(container.textContent).not.toContain('挂在同一个长期容器里')
    expect(createSection.className).toContain('rounded-panel')
    expect(createSection.className).toContain('shadow-card')
    expect(listSection.className).toContain('rounded-panel')
    expect(listSection.className).toContain('shadow-card')

    const titleInput = screen.getByLabelText('简短标题（可选，留空会由模型提炼）')
    const titleRow = titleInput.parentElement?.parentElement
    expect(titleRow?.className).toContain('sm:grid-cols-[minmax(0,1fr)_auto]')
    expect(screen.getByRole('button', { name: '选择参考资料' })).toBeInTheDocument()
  })
})
