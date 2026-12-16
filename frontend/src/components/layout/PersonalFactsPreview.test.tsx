import { render, screen } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'

import { PersonalFactsPreview } from './PersonalFactsPreview'
import type { PersonalFactsView } from '@/lib/clients/agent'

const PROPERTY_PATHS: string[] = (
  JSON.parse(
    readFileSync(
      path.resolve(process.cwd(), '../backend/tests/fixtures/learning-state/personal-facts-field-paths.json'),
      'utf-8',
    ),
  ) as { personalFactFieldPaths: string[] }
).personalFactFieldPaths

function factsWithPaths(paths: string[]): PersonalFactsView {
  const root: Record<string, unknown> = {}
  for (const fieldPath of paths) {
    const segments = fieldPath.split('.')
    let cursor: Record<string, unknown> = root
    segments.forEach((segment, index) => {
      const isArray = segment.endsWith('[]')
      const key = isArray ? segment.slice(0, -2) : segment
      const last = index === segments.length - 1
      if (!isArray) {
        if (last) cursor[key] = 'v'
        else cursor = (cursor[key] ??= {}) as Record<string, unknown>
        return
      }
      const list = (cursor[key] ??= []) as unknown[]
      if (last) return
      if (list.length === 0) list.push({})
      cursor = list[0] as Record<string, unknown>
    })
  }
  return root as unknown as PersonalFactsView
}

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
        source: { domain: 'goal_intent_versions', id: 'intent-1', owner: 'goal_intent_service.get_goal' },
        sourceRef: 'goal_intent_versions:intent-1',
        authorization: {
          basis: 'scope',
          inScope: true,
          crossScope: false,
          crossScopeRequiresExplicitGrant: false,
          revocationApplies: false,
        },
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
        authorization: { basis: 'scope', revocationApplies: true },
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
        authorization: { basis: 'scope', revocationApplies: true },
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

function shownPaths(container: HTMLElement): string[] {
  return Array.from(container.querySelectorAll<HTMLElement>('[data-field-path]'))
    .map((node) => node.dataset.fieldPath!)
    .sort()
}

describe('PersonalFactsPreview', () => {
  it('renders sourced facts, superseded judgment and opposite evidence without claiming evidence', () => {
    render(<PersonalFactsPreview facts={FACTS} status="prepared" />)

    const panel = screen.getByTestId('agent-personal-facts-prepared')
    expect(panel).toHaveTextContent('不是证据')
    expect(panel).toHaveTextContent('用户填写的目标说明：已有循环基础')
    expect(panel).toHaveTextContent('goal_intent_service.get_goal')
    expect(panel).toHaveTextContent('goal_intent_versions:intent-1')
    const row = (field: string) =>
      panel.querySelector<HTMLElement>(`[data-field-path="${field}"]`)!
    expect(row('background.items[].authorization.basis')).toHaveTextContent('scope')
    expect(row('prerequisites.reason')).toHaveTextContent('no_structured_prerequisite_source')
    expect(row('priorJudgments.items[].supersededBy.sourceRef')).toHaveTextContent(
      'answer_attempts:a-2',
    )
    expect(row('counterEvidence.items[].contradictsRef')).toHaveTextContent('answer_attempts:a-1')
    expect(row('corrections.reason')).toHaveTextContent('no_correction_recorded')
    expect(panel).toHaveTextContent('不会写成正式证据')
  })

  it('renders exactly the field set the prompt carries (bidirectional equality)', () => {
    const { container } = render(
      <PersonalFactsPreview facts={factsWithPaths(PROPERTY_PATHS)} status="prepared" />,
    )
    const panel = container.querySelector<HTMLElement>('[data-testid="agent-personal-facts-prepared"]')!
    const shown = shownPaths(panel)
    expect(PROPERTY_PATHS.length).toBeGreaterThan(50)
    expect(PROPERTY_PATHS.filter((field) => !shown.includes(field))).toEqual([])
    expect(shown.filter((field) => !PROPERTY_PATHS.includes(field))).toEqual([])
    expect(shown).toEqual([...PROPERTY_PATHS].sort())
  })

  it('labels the sent readback when status is sent', () => {
    render(<PersonalFactsPreview facts={FACTS} status="sent" />)

    expect(screen.getByTestId('agent-personal-facts-sent')).toHaveTextContent('本轮实际发送')
  })
})
