import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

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
