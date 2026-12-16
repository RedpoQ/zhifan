import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { PersonalFactsPreview } from './PersonalFactsPreview'
import type { PersonalFactsView } from '@/lib/clients/agent'

const FACTS: PersonalFactsView = {
  source: 'app.services.agent.personal_facts_projection.project_personal_facts',
  timestamp: '2026-01-02T00:00:00+00:00',
  scope: { goalId: 'goal-1' },
  readOnly: true,
  notEvidence: true,
  limitations: ['不会写成正式证据'],
  background: {
    state: 'provided',
    reason: null,
    omitted: 0,
    items: [
      {
        kind: 'goal_description',
        text: '用户填写的目标说明：已有循环基础',
        source: { domain: 'goal_intent_versions', id: 'goal-1:v1', owner: 'goal_intent_service.get_goal' },
        sourceRef: 'goal_intent_versions:goal-1:v1',
        authorization: { basis: 'selected_scope_only' },
        verification: 'user_declared_goal',
      },
    ],
  },
  prerequisites: {
    state: 'unknown',
    reason: 'no_structured_prerequisite_source',
    omitted: 0,
    items: [],
  },
  priorJudgments: {
    state: 'provided',
    reason: null,
    omitted: 0,
    items: [
      {
        kind: 'superseded_attempt_judgment',
        text: '旧判断已被更新结果取代',
        source: { domain: 'answer_attempts', id: 'a-1', owner: 'answer_service.submit_answer' },
        sourceRef: 'answer_attempts:a-1',
        authorization: { basis: 'selected_scope_only' },
        verification: 'observed_attempt_not_mastery',
        state: 'superseded',
        supersededBy: { sourceRef: 'answer_attempts:a-2', reason: 'newer_contradicting_evidence' },
      },
    ],
  },
  counterEvidence: {
    state: 'provided',
    reason: null,
    omitted: 0,
    items: [
      {
        kind: 'new_evidence_contradicts_prior_judgment',
        text: '新作答与旧判断相反',
        source: { domain: 'answer_attempts', id: 'a-2', owner: 'answer_service.submit_answer' },
        sourceRef: 'answer_attempts:a-2',
        authorization: { basis: 'selected_scope_only' },
        verification: 'observed_attempt_evidence',
        stance: 'contradicts_prior_judgment',
        contradictsRef: 'answer_attempts:a-1',
      },
    ],
  },
  corrections: {
    state: 'none',
    reason: 'no_correction_recorded',
    omitted: 0,
    items: [],
  },
}

describe('PersonalFactsPreview', () => {
  it('renders sourced facts, superseded judgment and opposite evidence without claiming evidence', () => {
    render(<PersonalFactsPreview facts={FACTS} status="prepared" />)

    const panel = screen.getByTestId('agent-personal-facts-prepared')
    expect(panel).toHaveTextContent('不是证据')
    expect(panel).toHaveTextContent('用户填写的目标说明：已有循环基础')
    expect(panel).toHaveTextContent('goal_intent_service.get_goal')
    expect(panel).toHaveTextContent('goal_intent_versions:goal-1:v1')
    expect(panel).toHaveTextContent('授权 selected_scope_only')
    expect(panel).toHaveTextContent('前置学习记录：未知（no_structured_prerequisite_source）')
    expect(panel).toHaveTextContent('已被 answer_attempts:a-2 取代')
    expect(panel).toHaveTextContent('与 answer_attempts:a-1 相反')
    expect(panel).toHaveTextContent('用户纠正：没有可用记录（no_correction_recorded）')
    expect(panel).toHaveTextContent('不会写成正式证据')
  })

  it('labels the sent readback when status is sent', () => {
    render(<PersonalFactsPreview facts={FACTS} status="sent" />)

    expect(screen.getByTestId('agent-personal-facts-sent')).toHaveTextContent('本轮实际发送')
  })
})
