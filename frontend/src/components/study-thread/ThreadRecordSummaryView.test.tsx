import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { ThreadRecordSummary, ThreadRecordSummaryItem } from '@/lib/clients/study-threads'
import { ThreadRecordSummaryView } from './ThreadRecordSummaryView'

function item(overrides: Partial<ThreadRecordSummaryItem>): ThreadRecordSummaryItem {
  return {
    threadId: 'thread-1',
    taskKey: 'question:q-1',
    taskLabel: '第 1 题：求网络地址',
    category: 'independent',
    categoryLabel: '独立完成',
    bucket: 'progress',
    basis: '正式作答 attempt-1 结果正确，作答前应用内未展示提示',
    limitations: ['应用内记录不能证明外部无辅助，明确未记录不等于完全独立'],
    occurredAt: '2026-01-01T00:00:00+00:00',
    record: {
      kind: 'challenge',
      id: 'response-1',
      threadId: 'thread-1',
      attemptId: 'attempt-1',
      promptId: 'prompt-1',
      responseId: 'response-1',
      questionId: 'q-1',
      documentId: 'doc-1',
      learningUnitId: 'unit-1',
    },
    recordId: 'response-1',
    ...overrides,
  }
}

function summary(overrides: Partial<ThreadRecordSummary> = {}): ThreadRecordSummary {
  const progress = [
    item({}),
    item({
      taskKey: 'question:q-2',
      taskLabel: '第 2 题：辅助后答对',
      category: 'assisted',
      categoryLabel: '辅助完成',
      basis: '正式作答 attempt-2 结果正确，作答前应用内已展示提示',
      record: {
        kind: 'challenge',
        id: 'response-2',
        threadId: 'thread-1',
        attemptId: 'attempt-2',
        promptId: 'prompt-2',
        responseId: 'response-2',
        questionId: 'q-2',
        documentId: null,
      },
      recordId: 'response-2',
      occurredAt: '2026-01-02T00:00:00+00:00',
    }),
  ]
  const needsHelp = [
    item({
      taskKey: 'question:q-3',
      taskLabel: '第 3 题：判错了',
      category: 'unknown',
      categoryLabel: '未知',
      bucket: 'needs_help',
      basis: '正式作答 attempt-3 结果错误，仍需帮助或再次验证',
      limitations: ['只展示已有记录，不代表长期能力或掌握结论'],
      record: {
        kind: 'challenge',
        id: 'response-3',
        threadId: 'thread-1',
        attemptId: 'attempt-3',
        promptId: 'prompt-3',
        responseId: 'response-3',
        questionId: 'q-3',
        documentId: 'doc-1',
      },
      recordId: 'response-3',
    }),
  ]
  const toVerify = [
    item({
      taskKey: 'checkpoint:cp-1',
      taskLabel: '我能在不看提示的情况下说出步骤',
      category: 'self_reported',
      categoryLabel: '自述',
      bucket: 'to_verify',
      basis: '学习者自述记录 cp-1，没有对应正式判定',
      limitations: ['学习者自述只是主张，未经正式验证'],
      record: {
        kind: 'checkpoint',
        id: 'cp-1',
        threadId: 'thread-1',
        checkpointId: 'cp-1',
      },
      recordId: 'cp-1',
    }),
    item({
      taskKey: 'question:q-4',
      taskLabel: '第 4 题：自评冲突',
      category: 'unknown',
      categoryLabel: '未知',
      bucket: 'to_verify',
      basis: '正式作答 attempt-4 结果正确，系统判定为正确，但学习者自评为 partial，证据不一致',
      limitations: ['系统判定为正确，但学习者自评为 partial，证据不一致'],
      record: {
        kind: 'challenge',
        id: 'response-4',
        threadId: 'thread-1',
        attemptId: 'attempt-4',
        promptId: 'prompt-4',
        responseId: 'response-4',
        questionId: 'q-4',
        documentId: 'doc-1',
      },
      recordId: 'response-4',
    }),
  ]
  return {
    version: 'thread_record_summary_v1',
    threadId: 'thread-1',
    state: 'ready',
    items: [...progress, ...needsHelp, ...toVerify],
    progress,
    needsHelp,
    toVerify,
    withdrawnCount: 0,
    counts: { progress: 2, needsHelp: 1, toVerify: 2 },
    limitations: ['只展示已有记录，不代表长期能力或掌握结论'],
    ...overrides,
  }
}

function renderView(value: ThreadRecordSummary) {
  return render(
    <MemoryRouter>
      <ThreadRecordSummaryView summary={value} />
    </MemoryRouter>,
  )
}

describe('ThreadRecordSummaryView (#1006)', () => {
  it('shows evidence-backed progress, help needs and to-verify items with limitations and traces', async () => {
    const user = userEvent.setup()
    renderView(summary())

    expect(screen.getByText('有依据的进展 2')).toBeInTheDocument()
    expect(screen.getByText('仍需帮助 1')).toBeInTheDocument()
    expect(screen.getByText('待验证 2')).toBeInTheDocument()
    expect(screen.queryByText('正式作答 attempt-1 结果正确，作答前应用内未展示提示')).not.toBeVisible()

    const toggle = screen.getByRole('button', { name: '查看记录摘要（5 条）' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    const detailsId = toggle.getAttribute('aria-controls')
    expect(detailsId).toBeTruthy()
    toggle.focus()
    await user.keyboard('{Enter}')

    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('button', { name: '收起记录摘要' })).toHaveAttribute('aria-expanded', 'true')
    expect(document.getElementById(detailsId ?? '')).toBeVisible()

    expect(screen.getByText('正式作答 attempt-1 结果正确，作答前应用内未展示提示')).toBeInTheDocument()
    expect(screen.getByText('正式作答 attempt-2 结果正确，作答前应用内已展示提示')).toBeInTheDocument()
    expect(screen.getByText('正式作答 attempt-3 结果错误，仍需帮助或再次验证')).toBeInTheDocument()
    expect(screen.getAllByText(/证据不一致/).length).toBeGreaterThanOrEqual(2)
    expect(screen.getByText('作答 attempt-1')).toBeInTheDocument()
    const historyLinks = screen.getAllByRole('link', { name: '查看原作答记录' })
    expect(historyLinks.map((link) => link.getAttribute('href'))).toContain(
      '/history/doc-1/attempt-1',
    )
    expect(screen.getByRole('link', { name: '打开原线程记录' })).toHaveAttribute(
      'href',
      '/threads/thread-1?tab=challenge',
    )
    expect(screen.getByText('学习经过 cp-1')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '打开原学习记录' })).toHaveAttribute('href', '/threads/thread-1')
    expect(screen.getByText('只展示已有记录，不代表长期能力或掌握结论')).toBeInTheDocument()
    expect(screen.queryByText(/掌握率|掌握百分比|%$/)).not.toBeInTheDocument()
  })

  it('shows withdrawn state without any progress buckets', () => {
    renderView(summary({
      state: 'withdrawn',
      items: [],
      progress: [],
      needsHelp: [],
      toVerify: [],
      counts: { progress: 0, needsHelp: 0, toVerify: 0 },
      limitations: ['这条学习记录已撤回，不再据此显示进展或能力状态'],
    }))

    expect(screen.getByText('这条学习记录已撤回，不再显示进展或能力状态。')).toBeInTheDocument()
    expect(screen.queryByText(/有依据的进展/)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /查看记录摘要/ })).not.toBeInTheDocument()
  })

  it('shows no progress when there are no records', () => {
    renderView(summary({
      state: 'no_records',
      items: [],
      progress: [],
      needsHelp: [],
      toVerify: [],
      withdrawnCount: 1,
      counts: { progress: 0, needsHelp: 0, toVerify: 0 },
    }))

    expect(screen.getByText('还没有可展示的作答或记录，暂不判断进展或能力状态。')).toBeInTheDocument()
    expect(screen.getByText(/有 1 条记录已撤回，未计入进展/)).toBeInTheDocument()
    expect(screen.queryByText(/有依据的进展/)).not.toBeInTheDocument()
  })
})
