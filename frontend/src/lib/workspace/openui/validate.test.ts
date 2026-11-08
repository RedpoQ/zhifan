import { describe, expect, it } from 'vitest'

import { OPENUI_MAX_COMPONENTS } from './catalog'
import { isDegradedNode, validateOpenUIDocument, type OpenUIDocument } from './validate'

function fullDocument() {
  return {
    components: [
      { id: 'a1', component: 'markdown', props: { text: '第一段\n- 列表项' } },
      { id: 'a2', component: 'steps', props: { title: '三步', steps: ['一', '二', '三'] } },
      {
        id: 'a3',
        component: 'comparison',
        props: { leftLabel: '左', rightLabel: '右', rows: [{ label: 'X', left: '1', right: '2' }] },
      },
      {
        id: 'a4',
        component: 'slider',
        props: { label: '参数', min: 0, max: 10, step: 0.1, value: 5, examples: [{ label: '中点', value: 5 }] },
      },
      { id: 'a5', component: 'hint', props: { summary: '提示', body: '再想想' } },
      { id: 'a6', component: 'shortAnswer', props: { prompt: '解释一下', maxLength: 200 } },
      { id: 'a7', component: 'choice', props: { prompt: '选一个', options: ['A', 'B'] } },
      { id: 'a8', component: 'result', props: { status: 'correct', title: '答对了' } },
    ],
  }
}

function nodesOf(document: OpenUIDocument) {
  return document.nodes
}

describe('catalog 白名单', () => {
  it('八个首批组件都能通过校验', () => {
    const result = validateOpenUIDocument(fullDocument())
    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.message)

    expect(nodesOf(result.document)).toHaveLength(8)
    expect(result.diagnostics.filter((diagnostic) => diagnostic.level === 'error')).toEqual([])
    expect(nodesOf(result.document).map((node) => node.component)).toEqual([
      'markdown',
      'steps',
      'comparison',
      'slider',
      'hint',
      'shortAnswer',
      'choice',
      'result',
    ])
  })

  it('白名单外组件降级为占位，其余内容保留', () => {
    const input = fullDocument()
    input.components.splice(1, 0, { id: 'x1', component: 'spreadsheet', props: { rows: [] } } as never)

    const result = validateOpenUIDocument(input)
    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.message)

    const degraded = result.document.nodes[1]
    expect(isDegradedNode(degraded)).toBe(true)
    if (!isDegradedNode(degraded)) throw new Error('expected degraded node')
    expect(degraded.requested).toBe('spreadsheet')

    expect(result.document.nodes).toHaveLength(9)
    expect(result.diagnostics).toContainEqual(
      expect.objectContaining({ level: 'warning', code: 'unknown-component' }),
    )
  })

  it('组件数量超过上限时截断并告警', () => {
    const input = {
      components: Array.from({ length: OPENUI_MAX_COMPONENTS + 5 }, (_, index) => ({
        id: `n${index}`,
        component: 'markdown',
        props: { text: `段落 ${index}` },
      })),
    }

    const result = validateOpenUIDocument(input)
    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.message)
    expect(result.document.nodes).toHaveLength(OPENUI_MAX_COMPONENTS)
    expect(result.diagnostics).toContainEqual(
      expect.objectContaining({ level: 'warning', code: 'too-many-components' }),
    )
  })
})

describe('属性校验', () => {
  it('缺必填属性时只丢弃该组件', () => {
    const input = {
      components: [
        { id: 'ok', component: 'markdown', props: { text: '保留' } },
        { id: 'bad', component: 'hint', props: { summary: '只有标题' } },
      ],
    }

    const result = validateOpenUIDocument(input)
    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.message)

    expect(result.document.nodes.map((node) => node.id)).toEqual(['ok'])
    expect(result.diagnostics).toContainEqual(
      expect.objectContaining({ level: 'error', code: 'missing-prop', componentId: 'bad' }),
    )
  })

  it('类型错误被拒绝并给出可读原因', () => {
    const input = {
      components: [
        { id: 'bad', component: 'slider', props: { label: '参数', min: '零', max: 10, step: 1 } },
      ],
    }

    const result = validateOpenUIDocument(input)
    expect(result.ok).toBe(false)
    if (result.ok) throw new Error('expected failure')
    expect(result.message).toContain('没有可显示的组件')
    expect(result.diagnostics).toContainEqual(
      expect.objectContaining({ level: 'error', code: 'invalid-prop' }),
    )
  })

  it('超过字符串长度上限被拒绝', () => {
    const input = {
      components: [{ id: 'long', component: 'markdown', props: { text: 'x'.repeat(5000) } }],
    }

    const result = validateOpenUIDocument(input)
    expect(result.ok).toBe(false)
    if (result.ok) throw new Error('expected failure')
    expect(result.diagnostics.some((diagnostic) => diagnostic.message.includes('超过长度上限'))).toBe(true)
  })

  it('未知属性只告警并忽略，不会进入可执行描述', () => {
    const input = {
      components: [
        {
          id: 'a1',
          component: 'markdown',
          props: { text: '正文', onClick: 'alert(1)', tool: 'write_note' },
        },
      ],
    }

    const result = validateOpenUIDocument(input)
    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.message)

    const node = result.document.nodes[0]
    if (isDegradedNode(node)) throw new Error('expected normalized node')
    expect(Object.keys(node.props)).toEqual(['text'])
    expect(result.diagnostics.filter((diagnostic) => diagnostic.level === 'warning')).toHaveLength(2)
  })

  it('跨字段约束：max 必须大于 min，选项不能重复', () => {
    const result = validateOpenUIDocument({
      components: [
        { id: 'slider', component: 'slider', props: { label: 'x', min: 5, max: 5, step: 1 } },
        { id: 'choice', component: 'choice', props: { prompt: '选', options: ['A', 'A'] } },
      ],
    })

    expect(result.ok).toBe(false)
    if (result.ok) throw new Error('expected failure')
    expect(result.diagnostics.filter((diagnostic) => diagnostic.code === 'invalid-prop')).toHaveLength(2)
  })

  it('重复 id 会被重命名并告警', () => {
    const input = {
      components: [
        { id: 'dup', component: 'markdown', props: { text: '一' } },
        { id: 'dup', component: 'markdown', props: { text: '二' } },
      ],
    }

    const result = validateOpenUIDocument(input)
    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.message)
    expect(result.document.nodes.map((node) => node.id)).toEqual(['dup', 'dup_2'])
    expect(result.diagnostics).toContainEqual(
      expect.objectContaining({ level: 'warning', code: 'duplicate-id' }),
    )
  })
})

describe('结构非法', () => {
  it('非对象、缺 components、空 components 都返回可读错误而不抛错', () => {
    for (const input of [null, undefined, 42, 'text', {}, { components: 'nope' }, { components: [] }]) {
      const result = validateOpenUIDocument(input)
      expect(result.ok).toBe(false)
      if (result.ok) throw new Error('expected failure')
      expect(result.message.length).toBeGreaterThan(0)
      expect(result.diagnostics).toContainEqual(
        expect.objectContaining({ level: 'error', code: 'invalid-document' }),
      )
    }
  })

  it('单个非对象组件被跳过，其余仍可显示', () => {
    const result = validateOpenUIDocument({
      components: ['nope', { id: 'a1', component: 'markdown', props: { text: '正文' } }],
    })

    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.message)
    expect(result.document.nodes).toHaveLength(1)
    expect(result.diagnostics).toContainEqual(
      expect.objectContaining({ level: 'error', code: 'invalid-node' }),
    )
  })
})
