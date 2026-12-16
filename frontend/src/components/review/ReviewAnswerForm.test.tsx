/**
 * 作答区按**已记录的题目字段**（`interaction` + 正文标记）渲染控件。
 *
 * 这里断言的是「用户看到的控件 → 交给后端的 body」：题型判定与拼接由
 * `lib/review/question-shape.ts` 拥有，组件只负责把两者接上，不判分、不编造选项。
 */

import { useState } from 'react'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { ReviewPrompt } from '@/lib/clients/review'

import { ReviewAnswerForm } from './ReviewAnswerForm'

function prompt(overrides: Partial<ReviewPrompt> = {}): ReviewPrompt {
  return {
    id: 'prompt-1',
    sessionId: 'review-session-1',
    sequence: 1,
    interaction: 'recall',
    body: '不看原文，回忆这一章讲了什么。',
    origin: 'user',
    originRef: null,
    createdAt: '2026-11-05T10:02:00+00:00',
    ...overrides,
  }
}

/** 文字作答复用 adapter 的草稿：这里用一个最小的受控壳模拟同一份真源。 */
function Harness({
  question,
  onSubmit,
}: {
  question: ReviewPrompt
  onSubmit: (body: string) => void
}) {
  const [draft, setDraft] = useState('')
  return (
    <ReviewAnswerForm
      prompt={question}
      draft={draft}
      pending={false}
      onDraftChange={setDraft}
      onSubmit={onSubmit}
    />
  )
}

describe('ReviewAnswerForm', () => {
  it('正文里没有空位或选项时只收文字答案，并说明原因', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn()
    render(<Harness question={prompt()} onSubmit={onSubmit} />)

    expect(screen.getByTestId('review-answer-free-text-reason').textContent).toContain(
      '没有可解析的空位或选项',
    )
    await user.type(screen.getByTestId('review-answer-input'), '讲了内存模型。')
    await user.click(screen.getByRole('button', { name: '保存这条作答' }))

    expect(onSubmit).toHaveBeenCalledWith('讲了内存模型。')
  })

  it('空作答不提交，并给出可以照着做的理由', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn()
    render(<Harness question={prompt({ interaction: 'explain' })} onSubmit={onSubmit} />)

    await user.click(screen.getByRole('button', { name: '保存这条作答' }))

    expect(onSubmit).not.toHaveBeenCalled()
    expect(screen.getByTestId('review-answer-reason')).toHaveTextContent('先写下你的自述')
  })

  it('apply 题按正文里的选项渲染单选，提交带上所选项', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn()
    render(
      <Harness
        question={prompt({
          interaction: 'apply',
          body: '哪个数据结构支持 O(1) 随机访问？\nA. 有序数组\nB. 链表',
        })}
        onSubmit={onSubmit}
      />,
    )

    await user.click(screen.getByRole('radio', { name: /B\. 链表/ }))
    await user.click(screen.getByRole('button', { name: '保存这条作答' }))

    expect(onSubmit).toHaveBeenCalledWith('选择 B. 链表')
  })

  it('recall 题里的空位渲染成填空输入，未填时不提交', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn()
    render(
      <Harness question={prompt({ body: '数组的随机访问时间是 ___ 。' })} onSubmit={onSubmit} />,
    )

    await user.click(screen.getByRole('button', { name: '保存这条作答' }))
    expect(onSubmit).not.toHaveBeenCalled()
    expect(screen.getByTestId('review-answer-reason')).toHaveTextContent('先填空或勾选')

    await user.type(screen.getByTestId('review-answer-blank'), 'O(1)')
    await user.click(screen.getByRole('button', { name: '保存这条作答' }))
    expect(onSubmit).toHaveBeenCalledWith('填空1：O(1)')
  })

  it('自评是可选的自我记录，选中后与作答一起提交', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn()
    render(<Harness question={prompt()} onSubmit={onSubmit} />)

    await user.type(screen.getByTestId('review-answer-input'), '讲了内存模型。')
    await user.click(screen.getByRole('radio', { name: '部分记得' }))
    await user.click(screen.getByRole('button', { name: '保存这条作答' }))

    expect(onSubmit).toHaveBeenCalledWith('讲了内存模型。', 'partial')
  })

  it('code 题明确后端不执行代码，正文照原样提交', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn()
    render(<Harness question={prompt({ interaction: 'code' })} onSubmit={onSubmit} />)

    expect(screen.getByTestId('review-answer-form').textContent).toContain('后端不执行代码')
    await user.type(screen.getByTestId('review-answer-input'), 'print(sorted(xs))')
    await user.click(screen.getByRole('button', { name: '保存这条作答' }))

    expect(onSubmit).toHaveBeenCalledWith('print(sorted(xs))')
  })
})
