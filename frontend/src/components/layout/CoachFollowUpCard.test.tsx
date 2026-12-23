import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { CoachFollowUpCard } from './CoachFollowUpCard'
import type { CoachFollowUpQuestion } from '@/lib/agent/follow-up-options'

const MULTI_STEP_QUESTIONS: CoachFollowUpQuestion[] = [
  {
    id: 'q1',
    prompt: '梯度消失的直接原因是？',
    kind: 'single',
    options: [
      { key: 'A', text: '导数小于 1 连乘', shortLabel: '导数小于 1 连乘' },
      { key: 'B', text: '输入没有归一化', shortLabel: '输入没有归一化' },
    ],
    allowReason: true,
  },
  {
    id: 'q2',
    prompt: '哪些设计可以缓解？',
    kind: 'multi',
    options: [
      { key: 'A', text: '残差连接', shortLabel: '残差连接' },
      { key: 'B', text: 'ReLU', shortLabel: 'ReLU' },
    ],
    allowReason: true,
  },
  {
    id: 'q3',
    prompt: '补充一句你的直觉',
    kind: 'text',
    options: [],
    placeholder: '写下你的理解…',
  },
]

describe('CoachFollowUpCard', () => {
  it('supports single-choice selection, reason entry, hint shortcut, and draft fill', () => {
    const onSend = vi.fn()
    const onFillDraft = vi.fn()
    render(
      <CoachFollowUpCard
        questions={[MULTI_STEP_QUESTIONS[0]!]}
        disabled={false}
        onSend={onSend}
        onFillDraft={onFillDraft}
      />,
    )

    const card = screen.getByTestId('coach-followup-options')
    fireEvent.click(within(card).getByTestId('coach-followup-hint'))
    expect(onSend).toHaveBeenCalledWith('我不确定，请给我一点提示，不要直接给答案。')

    fireEvent.click(within(card).getByTestId('coach-followup-option-A'))
    const reasonInput = within(card).getByLabelText('补充选择 A 的理由')
    fireEvent.change(reasonInput, { target: { value: '越乘越小' } })
    fireEvent.click(within(card).getByTestId('coach-followup-fill'))
    expect(onFillDraft).toHaveBeenCalledWith('我选 A，理由：越乘越小')
  })

  it('walks through multi-step single, multi, and text questions and submits bundled answers', () => {
    const onSend = vi.fn()
    render(
      <CoachFollowUpCard
        questions={MULTI_STEP_QUESTIONS}
        disabled={false}
        onSend={onSend}
        onFillDraft={vi.fn()}
      />,
    )

    expect(screen.getByTestId('coach-followup-progress')).toHaveTextContent('1 / 3')
    fireEvent.click(screen.getByTestId('coach-followup-option-A'))
    fireEvent.click(screen.getByTestId('coach-followup-next'))

    expect(screen.getByTestId('coach-followup-progress')).toHaveTextContent('2 / 3')
    fireEvent.click(screen.getByTestId('coach-followup-option-A'))
    fireEvent.click(screen.getByTestId('coach-followup-option-B'))
    fireEvent.click(screen.getByTestId('coach-followup-next'))

    expect(screen.getByTestId('coach-followup-progress')).toHaveTextContent('3 / 3')
    fireEvent.change(screen.getByTestId('coach-followup-text-input'), {
      target: { value: '跳连提供直达通路' },
    })
    fireEvent.click(screen.getByTestId('coach-followup-submit'))

    expect(onSend).toHaveBeenCalledWith(
      [
        '以下是我的回答：',
        '1. 梯度消失的直接原因是？',
        '   - 我选 A',
        '2. 哪些设计可以缓解？',
        '   - 我选 A、B',
        '3. 补充一句你的直觉',
        '   - 跳连提供直达通路',
      ].join('\n'),
    )
  })

  it('marks skipped steps and allows sending when at least one step is answered', () => {
    const onSend = vi.fn()
    render(
      <CoachFollowUpCard
        questions={MULTI_STEP_QUESTIONS.slice(0, 2)}
        disabled={false}
        onSend={onSend}
        onFillDraft={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByTestId('coach-followup-option-B'))
    fireEvent.click(screen.getByTestId('coach-followup-next'))
    fireEvent.click(screen.getByTestId('coach-followup-skip'))

    expect(onSend).toHaveBeenCalledWith(
      [
        '以下是我的回答：',
        '1. 梯度消失的直接原因是？',
        '   - 我选 B',
        '2. 哪些设计可以缓解？',
        '   - （已跳过）',
      ].join('\n'),
    )
  })
})
