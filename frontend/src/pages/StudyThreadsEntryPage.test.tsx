import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { listStudyThreads } from '@/lib/clients/study-threads'
import { StudyThreadsEntryPage } from './StudyThreadsEntryPage'

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    listStudyThreads: vi.fn(),
    createStudyThread: vi.fn(),
  }
})

const listThreadsMock = vi.mocked(listStudyThreads)

describe('StudyThreadsEntryPage (#157 & #154)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    listThreadsMock.mockResolvedValue({ threads: [], nextCursor: null })
  })

  it('explains why submit is disabled when problem is empty and enables once filled', async () => {
    render(
      <MemoryRouter>
        <StudyThreadsEntryPage />
      </MemoryRouter>,
    )

    const submitBtn = await screen.findByRole('button', { name: '开始这个学习线程' })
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
})
