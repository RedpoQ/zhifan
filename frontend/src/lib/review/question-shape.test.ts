import { describe, expect, it } from 'vitest'

import type { ReviewPrompt, ReviewResponse } from '@/lib/clients/review'

import {
  answerDraftFor,
  answeredPromptIds,
  composeAnswer,
  countBlanks,
  emptyAnswerDraft,
  firstOpenPrompt,
  nextOpenPrompt,
  parseChoices,
  promptHeadline,
  promptRest,
  questionKindFor,
  questionShapeFor,
  responsesForPrompt,
  shortPromptTitle,
} from './question-shape'

const PROMPT_BASE: ReviewPrompt = {
  id: 'p1',
  sessionId: 's1',
  sequence: 1,
  interaction: 'recall',
  body: '第一行题干\n第二行',
  origin: 'model',
  originRef: null,
  createdAt: '2026-11-06T00:00:00Z',
}

function makePrompt(overrides: Partial<ReviewPrompt> = {}): ReviewPrompt {
  return { ...PROMPT_BASE, ...overrides }
}

const RESPONSE_BASE: ReviewResponse = {
  id: 'r1',
  sessionId: 's1',
  promptId: 'p1',
  body: '回答',
  selfAssessment: null,
  selfAssessmentSource: 'user_report',
  sourceType: 'user_report',
  hintUsed: false,
  occurredAt: '2026-11-07T00:00:00Z',
  observationId: null,
  createdAt: '2026-11-07T00:00:00Z',
  feedbacks: [],
  verification: null,
  capabilityConclusion: null,
}

function makeResponse(overrides: Partial<ReviewResponse> = {}): ReviewResponse {
  return { ...RESPONSE_BASE, ...overrides }
}

describe('question kind mapping', () => {
  it('derives the answer shape from the recorded interaction instead of inventing one', () => {
    expect(questionKindFor('recall')).toBe('fill')
    expect(questionKindFor('apply')).toBe('single')
    expect(questionKindFor('explain')).toBe('explain')
    expect(questionKindFor('text')).toBe('explain')
    expect(questionKindFor('code')).toBe('code')
    // 未知作答方式按文字作答处理，不猜成选择题。
    expect(questionKindFor('mystery')).toBe('explain')
    expect(questionKindFor(undefined)).toBe('explain')
  })
})

describe('parsing the recorded prompt body', () => {
  it('counts both blank markers', () => {
    expect(countBlanks('container=___ 和 ___')).toBe(2)
    expect(countBlanks('返回 {{空位说明}}')).toBe(1)
    expect(countBlanks('没有空位')).toBe(0)
  })

  it('reads one option per line and ignores prose', () => {
    const body = [
      '以下哪一项正确？',
      'A. 定义时求值一次',
      'B、每次调用重新求值',
      'C) 只有不可变对象在定义时求值',
      'A. 重复的 A 不覆盖',
      '这不是选项：D 在后面',
    ].join('\n')
    expect(parseChoices(body)).toEqual([
      { key: 'A', text: '定义时求值一次' },
      { key: 'B', text: '每次调用重新求值' },
      { key: 'C', text: '只有不可变对象在定义时求值' },
    ])
  })

  it('keeps fill shapes with blanks and choices', () => {
    const shape = questionShapeFor(
      'recall',
      'def f(x=___):\nA. 用 None 作为哨兵\nB. 用 object() 作为哨兵',
    )
    expect(shape).toEqual({
      kind: 'fill',
      blanks: 1,
      choices: [
        { key: 'A', text: '用 None 作为哨兵' },
        { key: 'B', text: '用 object() 作为哨兵' },
      ],
      freeText: false,
    })
  })

  it('falls back to plain text instead of fabricating blanks or options', () => {
    expect(questionShapeFor('recall', '请说明默认参数的求值时机')).toEqual({
      kind: 'fill',
      blanks: 0,
      choices: [],
      freeText: true,
    })
    expect(questionShapeFor('apply', 'A. 唯一的一个选项')).toEqual({
      kind: 'single',
      choices: [{ key: 'A', text: '唯一的一个选项' }],
      freeText: true,
    })
  })
})

describe('composeAnswer', () => {
  const fillShape = questionShapeFor('recall', '空位 ___ 与 ___')
  const singleShape = questionShapeFor('apply', 'A. 甲\nB. 乙')

  it('labels blanks and checked options without rewriting what the learner wrote', () => {
    const draft = { ...answerDraftFor(fillShape), blanks: ['None', ' [] '], checked: ['B', 'A'] }
    expect(composeAnswer(fillShape, draft)).toEqual({
      ok: true,
      body: '填空1：None；填空2：[]；勾选：A、B',
    })
  })

  it('refuses an empty fill answer instead of writing a blank row', () => {
    expect(composeAnswer(fillShape, answerDraftFor(fillShape))).toEqual({
      ok: false,
      reason: '先填空或勾选至少一项，再提交。',
    })
    expect(composeAnswer(fillShape, { ...emptyAnswerDraft(), checked: ['A'] })).toEqual({
      ok: true,
      body: '勾选：A',
    })
  })

  it('records which single option was chosen', () => {
    expect(composeAnswer(singleShape, { ...emptyAnswerDraft(), choice: 'B' })).toEqual({
      ok: true,
      body: '选择 B. 乙',
    })
    expect(composeAnswer(singleShape, emptyAnswerDraft())).toEqual({
      ok: false,
      reason: '先选一项，再提交。',
    })
  })

  it('trims free-text answers and never submits an empty one', () => {
    const explainShape = questionShapeFor('explain', '为什么？')
    expect(composeAnswer(explainShape, { ...emptyAnswerDraft(), text: '  因为…  ' })).toEqual({
      ok: true,
      body: '因为…',
    })
    expect(composeAnswer(explainShape, emptyAnswerDraft())).toEqual({
      ok: false,
      reason: '先写下你的自述，再提交。',
    })
    const codeShape = questionShapeFor('code', '写一个安全实现')
    expect(composeAnswer(codeShape, emptyAnswerDraft())).toEqual({
      ok: false,
      reason: '先把代码或运行结论写进作答框，再提交。',
    })
  })
})

describe('prompt helpers', () => {
  it('uses the recorded first line and falls back to the sequence number', () => {
    expect(promptHeadline(makePrompt())).toBe('第一行题干')
    expect(promptHeadline(makePrompt({ body: '   ', sequence: 4 }))).toBe('题目 4')
    expect(shortPromptTitle(makePrompt({ body: '一二三四五六七八九十ABCDEFG' }), 8)).toBe(
      '一二三四五六七八…',
    )
    // 第一行已经是标题，剩余内容另外渲染，避免同一句话出现两次。
    expect(promptRest(makePrompt())).toBe('第二行')
    expect(promptRest(makePrompt({ body: '只有一行' }))).toBe('')
  })

  it('skips answered and page-skipped prompts without inventing new ones', () => {
    const prompts = [
      makePrompt({ id: 'p1', sequence: 1 }),
      makePrompt({ id: 'p2', sequence: 2 }),
      makePrompt({ id: 'p3', sequence: 3 }),
    ]
    const responses = [makeResponse({ promptId: 'p1' })]
    expect([...answeredPromptIds(responses)]).toEqual(['p1'])
    expect(firstOpenPrompt(prompts, responses, new Set())?.id).toBe('p2')
    expect(firstOpenPrompt(prompts, responses, new Set(['p2']))?.id).toBe('p3')
    expect(firstOpenPrompt(prompts, responses, new Set(['p2', 'p3']))).toBeNull()
    expect(nextOpenPrompt(prompts, responses, new Set(), 'p2')?.id).toBe('p3')
    expect(nextOpenPrompt(prompts, responses, new Set(), 'p1')?.id).toBe('p2')
    expect(nextOpenPrompt(prompts, responses, new Set(['p2']), 'p1')?.id).toBe('p3')
    expect(responsesForPrompt(responses, 'p1')).toHaveLength(1)
    expect(responsesForPrompt(responses, 'p2')).toHaveLength(0)
  })
})
