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
  it('八个 v1 组件都能通过校验（v1 文档是 v2 的合法子集）', () => {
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

  it('同时支持顶层数组形式与扁平属性组件（artifact.create 写入形状）', () => {
    const result = validateOpenUIDocument([
      { id: 'b1', component: 'markdown', props: { text: '带 props 字段' } },
      { id: 'b2', component: 'shortAnswer', prompt: '不带 props 字段也能校验' },
    ])
    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.message)

    expect(nodesOf(result.document)).toEqual([
      { id: 'b1', component: 'markdown', props: { text: '带 props 字段' } },
      { id: 'b2', component: 'shortAnswer', props: { prompt: '不带 props 字段也能校验' } },
    ])
    expect(result.diagnostics.filter((diagnostic) => diagnostic.level === 'warning')).toEqual([])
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

describe('Catalog v2 图形组件与联动', () => {
  type V2Component = { id: string; component: string; props: Record<string, unknown> }

  function v2Document(): { components: V2Component[] } {
    return {
      components: [
        {
          id: 'slider',
          component: 'slider',
          props: { label: '参数 n', min: 0, max: 3, step: 1, value: 0 },
        },
        {
          id: 'graph',
          component: 'diagram',
          props: {
            title: '二分流程',
            layout: 'flow',
            nodes: [
              { id: 'a', label: '区间' },
              { id: 'b', label: '中点', group: '判断' },
            ],
            edges: [{ from: 'a', to: 'b', label: '取中' }],
          },
        },
        {
          id: 'trace',
          component: 'codeTrace',
          props: {
            title: '循环',
            language: 'python',
            code: 'left = 0\nright = n - 1\nmid = (left + right) // 2',
            steps: [
              { line: 1, note: '初始化左边界' },
              { line: 2, note: '初始化右边界' },
              { line: 3, note: '取中点' },
            ],
            bindSliderId: 'slider',
          },
        },
        {
          id: 'curve',
          component: 'plot',
          props: {
            title: '比较次数',
            xMin: 0,
            xMax: 10,
            yMin: 0,
            yMax: 100,
            seriesLabel: 'log2(n)',
            points: [
              { x: 1, y: 0 },
              { x: 4, y: 20 },
              { x: 8, y: 30 },
            ],
            bindSliderId: 'slider',
          },
        },
      ],
    }
  }

  it('三个 v2 组件通过校验，联动属性保留', () => {
    const result = validateOpenUIDocument(v2Document())
    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.message)

    expect(result.document.nodes.map((node) => node.component)).toEqual([
      'slider',
      'diagram',
      'codeTrace',
      'plot',
    ])
    expect(result.diagnostics.filter((diagnostic) => diagnostic.level === 'error')).toEqual([])
    const trace = result.document.nodes[2]
    if (isDegradedNode(trace)) throw new Error('expected normalized node')
    expect(trace.props.bindSliderId).toBe('slider')
  })

  it('坏的边/点/行号只丢那一条并告警，整块保留', () => {
    const input = v2Document()
    const edges = input.components[1].props.edges as { from: string; to: string }[]
    edges.push({ from: 'a', to: 'ghost' })
    const steps = input.components[2].props.steps as { line: number; note: string }[]
    steps.push({ line: 99, note: '越界步骤' })
    const points = input.components[3].props.points as { x: number; y: number }[]
    points.push({ x: 999, y: 0 })

    const result = validateOpenUIDocument(input)
    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.message)

    const graph = result.document.nodes[1]
    const trace = result.document.nodes[2]
    const curve = result.document.nodes[3]
    if (isDegradedNode(graph) || isDegradedNode(trace) || isDegradedNode(curve)) {
      throw new Error('expected normalized nodes')
    }
    expect(graph.props.edges).toHaveLength(1)
    expect(trace.props.steps).toHaveLength(3)
    expect(curve.props.points).toHaveLength(3)
    expect(
      result.diagnostics.filter((diagnostic) => diagnostic.level === 'warning').length,
    ).toBe(3)
  })

  it('坏的记录按条丢弃并告警，文字与三类图形共存', () => {
    const result = validateOpenUIDocument({
      components: [
        { id: 'intro', component: 'markdown', props: { text: '说明仍然可读' } },
        {
          id: 'graph',
          component: 'diagram',
          props: {
            nodes: [{ id: 'a', label: '准备' }, { id: 'b' }, { id: 'c', label: '完成' }],
            edges: [{ from: 'a', to: 'c' }, { from: 'a' }],
          },
        },
        {
          id: 'trace',
          component: 'codeTrace',
          props: {
            code: 'a\nb',
            steps: [
              { line: 1, note: '第一步' },
              { line: 'two', note: '坏行号' },
              { line: 2 },
              { line: 2, note: '第二步' },
            ],
          },
        },
        {
          id: 'curve',
          component: 'plot',
          props: {
            xMin: 0,
            xMax: 10,
            yMin: 0,
            yMax: 10,
            points: [{ x: 1, y: 2 }, { x: 'bad', y: 3 }, { x: 5, y: 6 }],
          },
        },
      ],
    })

    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.message)
    expect(result.document.nodes.map((node) => node.id)).toEqual(['intro', 'graph', 'trace', 'curve'])
    const graph = result.document.nodes[1]
    const trace = result.document.nodes[2]
    const curve = result.document.nodes[3]
    if (isDegradedNode(graph) || isDegradedNode(trace) || isDegradedNode(curve)) {
      throw new Error('expected normalized nodes')
    }
    expect(graph.props.nodes).toHaveLength(2)
    expect(graph.props.edges).toHaveLength(1)
    expect(trace.props.steps).toEqual([
      { line: 1, note: '第一步' },
      { line: 2, note: '第二步' },
    ])
    expect(curve.props.points).toEqual([{ x: 1, y: 2 }, { x: 5, y: 6 }])

    const warnings = result.diagnostics.filter((diagnostic) => diagnostic.level === 'warning')
    // diagram: 1 个坏节点 + 1 条坏边；codeTrace: 1 个坏行号 + 1 个缺 note；plot: 1 个坏坐标。
    expect(warnings).toHaveLength(5)
    expect(warnings.every((diagnostic) => diagnostic.code === 'invalid-prop')).toBe(true)
    expect(warnings.every((diagnostic) => diagnostic.message.includes('已丢弃该条'))).toBe(true)
  })

  it('有效记录不足时整块丢弃并给出可读原因，不伪造空图形', () => {
    const result = validateOpenUIDocument({
      components: [
        { id: 'intro', component: 'markdown', props: { text: '说明仍然可读' } },
        {
          id: 'curve',
          component: 'plot',
          props: { xMin: 0, xMax: 10, yMin: 0, yMax: 10, points: [{ x: 'bad', y: 2 }] },
        },
      ],
    })

    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.message)
    expect(result.document.nodes.map((node) => node.id)).toEqual(['intro'])
    expect(result.diagnostics).toContainEqual(
      expect.objectContaining({ level: 'error', code: 'invalid-prop', componentId: 'curve' }),
    )
    expect(
      result.diagnostics.some((diagnostic) => diagnostic.message.includes('有效记录不足 1 条')),
    ).toBe(true)
  })

  it('全部记录无效时整块丢弃（而不是画一张空图）', () => {
    const input = {
      components: [
        {
          id: 'trace',
          component: 'codeTrace',
          props: { code: 'one line', steps: [{ line: 2, note: '越界' }] },
        },
        {
          id: 'curve',
          component: 'plot',
          props: { xMin: 0, xMax: 1, yMin: 0, yMax: 1, points: [{ x: 5, y: 5 }] },
        },
      ],
    }

    const result = validateOpenUIDocument(input)
    expect(result.ok).toBe(false)
    if (result.ok) throw new Error('expected failure')
    expect(result.message).toContain('没有可显示的组件')
  })

  it('bindSliderId 指向不存在或不是滑杆的组件时取消联动并告警', () => {
    const input = v2Document()
    input.components[2].props.bindSliderId = 'markdown-1'
    input.components[3].props.bindSliderId = 'ghost'
    input.components.push({ id: 'markdown-1', component: 'markdown', props: { text: '正文' } })

    const result = validateOpenUIDocument(input)
    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.message)

    for (const index of [2, 3]) {
      const node = result.document.nodes[index]
      if (isDegradedNode(node)) throw new Error('expected normalized node')
      expect(node.props.bindSliderId).toBeUndefined()
    }
    expect(
      result.diagnostics.filter((diagnostic) => diagnostic.code === 'invalid-bind'),
    ).toHaveLength(2)
  })

  it('滑杆范围与横轴没有交集时保留联动但告警', () => {
    const input = v2Document()
    input.components[0].props.min = 100
    input.components[0].props.max = 200
    input.components[0].props.value = 100

    const result = validateOpenUIDocument(input)
    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.message)

    const curve = result.document.nodes[3]
    if (isDegradedNode(curve)) throw new Error('expected normalized node')
    expect(curve.props.bindSliderId).toBe('slider')
    expect(
      result.diagnostics.some((diagnostic) => diagnostic.code === 'invalid-bind'),
    ).toBe(true)
  })

  it('范围颠倒与重复节点 id 整块丢弃', () => {
    const result = validateOpenUIDocument({
      components: [
        {
          id: 'curve',
          component: 'plot',
          props: { xMin: 10, xMax: 0, yMin: 0, yMax: 1, points: [{ x: 1, y: 1 }] },
        },
        {
          id: 'graph',
          component: 'diagram',
          props: {
            nodes: [
              { id: 'same', label: 'A' },
              { id: 'same', label: 'B' },
            ],
            edges: [],
          },
        },
      ],
    })

    expect(result.ok).toBe(false)
    if (result.ok) throw new Error('expected failure')
    expect(
      result.diagnostics.filter((diagnostic) => diagnostic.code === 'invalid-prop'),
    ).toHaveLength(2)
  })

  it('图类组件只接受结构化数据：svg/html 字符串属性被忽略', () => {
    const input = v2Document()
    input.components[3].props.svg = '<svg onload="alert(1)"/>'
    input.components[1].props.html = '<script/>'

    const result = validateOpenUIDocument(input)
    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.message)
    for (const index of [1, 3]) {
      const node = result.document.nodes[index]
      if (isDegradedNode(node)) throw new Error('expected normalized node')
      expect(Object.keys(node.props)).not.toContain('svg')
      expect(Object.keys(node.props)).not.toContain('html')
    }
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
