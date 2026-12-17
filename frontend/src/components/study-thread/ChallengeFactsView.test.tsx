import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { ChallengeSubmission } from '@/lib/clients/study-threads'
import type { ChallengeSnapshot } from '@/lib/study-thread/challenge-snapshot'
import { ChallengeFactsView } from './ChallengeFactsView'

function snapshot(
  formalJudgement: ChallengeSubmission['formalJudgement'],
): ChallengeSnapshot {
  const response = {
    id: 'response-1',
    sessionId: 'session-1',
    promptId: 'prompt-1',
    body: '我的作答',
    selfAssessment: null,
    selfAssessmentSource: null,
    sourceType: 'user_report' as const,
    hintUsed: false,
    occurredAt: '2026-11-18T05:01:00Z',
    observationId: null,
    createdAt: '2026-11-18T05:01:00Z',
    feedbacks: [],
    verification: null,
    capabilityConclusion: null,
  }
  return {
    promptBody: '题干',
    submission: {
      threadId: 'thread-1',
      reviewSessionId: 'session-1',
      promptId: 'prompt-1',
      response,
      hintUsed: false,
      hints: [],
      formalJudgement,
    },
    feedback: null,
  }
}

function judgement(
  result: string,
  source = 'app_judged',
  reason: string | null = null,
): ChallengeSubmission['formalJudgement'] {
  return {
    result,
    source,
    reason,
    capabilityStatus: 'verified',
    missingPoints: [],
  }
}

describe('ChallengeFactsView 判定色调（#893）', () => {
  it('app_judged 的 correct 用成功色', () => {
    render(<ChallengeFactsView snapshot={snapshot(judgement('correct'))} />)

    const box = screen.getByTestId('challenge-facts-judgement')
    expect(box).toHaveAttribute('data-tone', 'correct')
    expect(box.className).toContain('success')
    expect(box.className).not.toContain('warning')
    expect(box.className).not.toContain('error')
    expect(box.querySelector('svg')).not.toBeNull()
  })

  it('app_judged 的 partial 与 wrong 分别用警告色和错误色', () => {
    const { unmount } = render(<ChallengeFactsView snapshot={snapshot(judgement('partial'))} />)
    const partial = screen.getByTestId('challenge-facts-judgement')
    expect(partial).toHaveAttribute('data-tone', 'partial')
    expect(partial.className).toContain('warning')

    unmount()
    render(<ChallengeFactsView snapshot={snapshot(judgement('wrong'))} />)
    const wrong = screen.getByTestId('challenge-facts-judgement')
    expect(wrong).toHaveAttribute('data-tone', 'wrong')
    expect(wrong.className).toContain('error')
    expect(wrong.querySelector('svg.lucide-circle-x')).not.toBeNull()
  })

  it('未判定与没有冻结标准的待判定回执都用中性色', () => {
    const { unmount } = render(
      <ChallengeFactsView snapshot={snapshot(judgement('unknown', 'not_judged'))} />,
    )
    const unjudged = screen.getByTestId('challenge-facts-judgement')
    expect(unjudged).toHaveAttribute('data-tone', 'unjudged')
    expect(unjudged.className).not.toContain('success')
    expect(unjudged.className).not.toContain('warning')
    expect(unjudged.className).not.toContain('error')
    expect(screen.getByText('未自动判定')).toBeInTheDocument()

    unmount()
    render(
      <ChallengeFactsView
        snapshot={snapshot(judgement('unknown', 'app_judged', 'no_frozen_rubric'))}
      />,
    )
    const pending = screen.getByTestId('challenge-facts-judgement')
    expect(pending).toHaveAttribute('data-tone', 'unjudged')
    expect(pending.className).not.toContain('warning')
    expect(screen.getByText(/本题没有冻结的判定标准/)).toBeInTheDocument()
  })
})

describe('ChallengeFactsView 错因、纠正与迁移题（#709）', () => {
  const CORRECTION_BODY = [
    '错因：把 /24 的块大小当成 256，漏了主机位边界。',
    '纠正：先算块大小 2^(32-24)=256，再从 0 起分段。',
    '换一种讲法：对照',
    '迁移题（同知识点、新情境，作答后自动判定）：换成 /26，192.168.1.62 的网络地址是什么？',
    '迁移题题目标识：question-transfer-abc',
  ].join('\n')

  function correctionSnapshot(): ChallengeSnapshot {
    const base = snapshot(judgement('wrong'))
    return {
      ...base,
      feedback: {
        id: 'feedback-1',
        responseId: 'response-1',
        sourceType: 'model_inference',
        verdict: null,
        body: CORRECTION_BODY,
        modelRef: 'stub-model',
        producedAt: '2026-11-18T05:02:00Z',
        createdAt: '2026-11-18T05:02:00Z',
        mastery: null,
        capabilityConclusion: null,
      },
    }
  }

  it('renders cause, correction, approach and transfer instead of speculative commentary', () => {
    const onStartTransfer = vi.fn()
    render(
      <ChallengeFactsView
        snapshot={correctionSnapshot()}
        onStartTransfer={onStartTransfer}
      />,
    )

    const correction = screen.getByTestId('challenge-correction')
    expect(correction).toHaveTextContent('错因：把 /24 的块大小当成 256，漏了主机位边界。')
    expect(correction).toHaveTextContent('纠正：先算块大小 2^(32-24)=256，再从 0 起分段。')
    expect(correction).toHaveTextContent('换一种讲法：对照')
    expect(screen.getByTestId('challenge-transfer-prompt')).toHaveTextContent(
      '换成 /26，192.168.1.62 的网络地址是什么？',
    )
    expect(screen.queryByText('模型点评（仅供参考，错因推测待确认）')).not.toBeInTheDocument()

    fireEvent.click(screen.getByTestId('challenge-transfer-start'))
    expect(onStartTransfer).toHaveBeenCalledExactlyOnceWith('question-transfer-abc')
  })

  it('shows the transfer prompt without an answer action when no starter is provided', () => {
    render(<ChallengeFactsView snapshot={correctionSnapshot()} />)

    expect(screen.getByTestId('challenge-correction-transfer')).toBeInTheDocument()
    expect(screen.queryByTestId('challenge-transfer-start')).not.toBeInTheDocument()
  })
})

describe('ChallengeFactsView 模型点评 Markdown 与自评去重', () => {
  it('renders model feedback with MarkdownText instead of raw asterisks or backticks', () => {
    const base = snapshot(judgement('correct'))
    const withFeedback: ChallengeSnapshot = {
      ...base,
      feedback: {
        id: 'feedback-md',
        responseId: 'response-1',
        sourceType: 'model_inference',
        verdict: null,
        body: '你的核心思路**非常准确**，正确使用了 `mid = l + (r - l) / 2` 防止溢出。',
        modelRef: 'stub-model',
        producedAt: '2026-11-18T05:02:00Z',
        createdAt: '2026-11-18T05:02:00Z',
        mastery: null,
        capabilityConclusion: null,
      },
    }

    render(<ChallengeFactsView snapshot={withFeedback} />)

    const feedback = screen.getByTestId('challenge-facts-feedback')
    expect(feedback.querySelector('strong')).toHaveTextContent('非常准确')
    expect(feedback.querySelector('code')).toHaveTextContent('mid = l + (r - l) / 2')
    expect(feedback.textContent).not.toContain('**')
    expect(feedback.textContent).not.toContain('`')
  })

  it('shows only the self-assessment value when heading already labels user self-report', () => {
    const base = snapshot(judgement('correct'))
    const withSelfAssessment: ChallengeSnapshot = {
      ...base,
      submission: {
        ...base.submission,
        response: {
          ...base.submission.response,
          selfAssessment: 'understood',
          selfAssessmentSource: 'user_report',
        },
      },
    }

    render(<ChallengeFactsView snapshot={withSelfAssessment} />)

    expect(screen.getByText('我的自评（仅自我记录，不是判定）')).toBeInTheDocument()
    expect(screen.getByTestId('challenge-facts-self-assessment')).toHaveTextContent(/^记得$/)
  })
})
