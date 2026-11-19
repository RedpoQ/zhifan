import { describe, expect, it } from 'vitest'

import {
  decodePracticeChoice,
  practiceBindingIssue,
  practiceChoiceForNode,
} from './practice'
import type { OpenUIDocumentNode } from './validate'

const BINDING = {
  interactionMode: 'multiple_choice',
  options: [
    { key: 'A', text: '概念 A 是一种用于组织学习材料的理论框架' },
    { key: 'B', text: '概念 A 需要和常见干扰项概念 B 区分' },
    { key: 'C', text: '原文完全没有提到的第三种说法' },
  ],
}

function choiceNode(id: string): OpenUIDocumentNode {
  return { id, component: 'choice', props: { prompt: '选出原文包含的内容', options: ['甲', '乙'] } }
}

describe('decodePracticeChoice', () => {
  it('接受后端形状，并把多选从题型推导出来', () => {
    const practice = decodePracticeChoice(BINDING)
    expect(practice).not.toBeNull()
    expect(practice?.multiple).toBe(true)
    expect(practice?.options.map((option) => option.key)).toEqual(['A', 'B', 'C'])
  })

  it('单选与判断题不带 multiple', () => {
    for (const mode of ['single_choice', 'judgment', 'evidence_tracing']) {
      expect(decodePracticeChoice({ ...BINDING, interactionMode: mode })?.multiple).toBe(false)
    }
  })

  it('形状不对一律当作没有绑定，不猜测', () => {
    const invalid: unknown[] = [
      null,
      'binding',
      { ...BINDING, interactionMode: 'text' },
      { ...BINDING, options: [] },
      { ...BINDING, options: [{ key: 'A', text: '只有一个' }] },
      { ...BINDING, options: [{ key: 'A', text: 'x' }, { key: 'A', text: 'y' }] },
      { ...BINDING, options: [{ key: 'A', text: '重复文本' }, { key: 'B', text: '重复文本' }] },
      { ...BINDING, options: [{ key: '', text: 'x' }, { key: 'B', text: 'y' }] },
      { ...BINDING, options: [{ key: 'A', text: '  ' }, { key: 'B', text: 'y' }] },
    ]
    for (const input of invalid) expect(decodePracticeChoice(input)).toBeNull()
  })

  it('绑定里没有答案信息，多余的字段不会被当成判定依据', () => {
    const practice = decodePracticeChoice({ ...BINDING, correctKeys: ['A'], isCorrect: true })
    expect(practice).not.toBeNull()
    expect(Object.keys(practice ?? {})).toEqual(['interactionMode', 'options', 'multiple'])
  })
})

describe('practiceChoiceForNode', () => {
  const practice = decodePracticeChoice(BINDING)

  it('只有一个 choice 组件时，绑定适用于它', () => {
    const node = choiceNode('q1')
    expect(practiceChoiceForNode([node], practice, node)).toBe(practice)
  })

  it('没有绑定、或组件不是 choice 时不适用', () => {
    const node = choiceNode('q1')
    expect(practiceChoiceForNode([node], null, node)).toBeNull()
    expect(
      practiceChoiceForNode(
        [{ id: 'a', component: 'shortAnswer', props: { prompt: 'x' } }],
        practice,
        { id: 'a', component: 'shortAnswer', props: { prompt: 'x' } },
      ),
    ).toBeNull()
  })

  it('多个 choice 组件时歧义，不给任何组件套用绑定', () => {
    const first = choiceNode('q1')
    const second = choiceNode('q2')
    expect(practiceChoiceForNode([first, second], practice, first)).toBeNull()
    expect(practiceChoiceForNode([first, second], practice, second)).toBeNull()
    expect(practiceBindingIssue([first, second], practice)).toContain('多个选项组件')
  })
})

describe('practiceBindingIssue', () => {
  const practice = decodePracticeChoice(BINDING)

  it('能应用或没有绑定时没有提示', () => {
    expect(practiceBindingIssue([choiceNode('q1')], practice)).toBeNull()
    expect(practiceBindingIssue([choiceNode('q1')], null)).toBeNull()
  })

  it('没有 choice 组件时说明选项不会显示，也不会判定', () => {
    const issue = practiceBindingIssue(
      [{ id: 'a', component: 'markdown', props: { text: '正文' } }],
      practice,
    )
    expect(issue).toContain('没有选项组件')
    expect(issue).toContain('无法自动判定')
  })
})
