import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { OpenUIView } from './OpenUIView'
import { createOpenUIAdapter, type OpenUIHostOptions } from './openui-adapter'
import { OPENUI_ARTIFACT_SCHEMA_VERSION } from '@/lib/workspace/openui/artifact'
import { OPENUI_BIND_SLIDER_PROP, OPENUI_CATALOG_VERSION } from '@/lib/workspace/openui/catalog'
import type { OpenUISubmission } from '@/lib/workspace/openui/actions'
import type { ContentRef } from '@/lib/workspace/content-ref'

const openContent = vi.hoisted(() => vi.fn())
vi.mock('@/lib/workspace/open-content', () => ({ openContent }))


/**
 * artifact 的内容与无障碍名都是**测试数据**（`artifactInput()` 生成的 payload），
 * 断言引用同一份常量；状态断言读 `data-state`，草稿值与错误信息也用常量。
 */
const ART = {
  mdText: '先看正文\n- 第一点',
  mdTextUpdated: '正文还在',
  step: '取中点',
  sliderLabel: '数组长度',
  hintSummary: '想不出来？',
  hintBody: '先看中间元素',
  shortPrompt: '解释二分查找',
  choicePrompt: '下一步做什么',
  submitError: '网络中断',
}
const TYPED_UNCHANGED = '每次比较中点'
const TYPED_ANSWER = '每次取中点比较'

const CONTENT: ContentRef = { kind: 'openui', id: 'art_1' }
const INIT = { paneId: 'pane_1', tabId: 'tab_1' }

function artifactInput(overrides: Record<string, unknown> = {}) {
  return {
    artifactId: 'art_1',
    rendererKind: 'openui',
    schemaVersion: OPENUI_ARTIFACT_SCHEMA_VERSION,
    catalogVersion: OPENUI_CATALOG_VERSION,
    raw: '{"components":[]}',
    revision: 3,
    title: '二分查找入门',
    document: {
      components: [
        { id: 'intro', component: 'markdown', props: { text: ART.mdText } },
        { id: 'steps', component: 'steps', props: { title: '三步', steps: [ART.step, '比较', '缩小区间'] } },
        {
          id: 'compare',
          component: 'comparison',
          props: { leftLabel: '线性', rightLabel: '二分', rows: [{ label: '复杂度', left: 'O(n)', right: 'O(log n)' }] },
        },
        {
          id: 'slider',
          component: 'slider',
          props: { label: ART.sliderLabel, min: 0, max: 10, step: 1, examples: [{ label: '中点', value: 5 }] },
        },
        { id: 'hint', component: 'hint', props: { summary: ART.hintSummary, body: ART.hintBody } },
        { id: 'short', component: 'shortAnswer', props: { prompt: ART.shortPrompt, maxLength: 100 } },
        { id: 'choice', component: 'choice', props: { prompt: ART.choicePrompt, options: ['比较中点', '重排数组'] } },
        { id: 'result', component: 'result', props: { status: 'partial', title: '部分正确' } },
      ],
    },
    ...overrides,
  }
}

type Harness = {
  adapter: ReturnType<typeof createOpenUIAdapter>
  onSubmit: ReturnType<typeof vi.fn<(submission: OpenUISubmission) => void>>
}

function mountOpenUI(input: unknown = artifactInput()): Harness {
  const onSubmit = vi.fn<(submission: OpenUISubmission) => void>()
  const adapter = createOpenUIAdapter(INIT, {
    resolveArtifact: async () => input,
    onSubmit,
    now: () => '2026-11-05T12:00:00.000Z',
  })

  render(
    <OpenUIView content={CONTENT} paneId={INIT.paneId} tabId={INIT.tabId} active adapter={adapter} />,
  )

  return { adapter, onSubmit }
}

async function mountReady(input: unknown = artifactInput()): Promise<Harness> {
  const harness = mountOpenUI(input)
  await harness.adapter.load(CONTENT)
  await waitFor(() => expect(screen.getByTestId('openui-view')).toBeInTheDocument())
  return harness
}

describe('渲染 catalog 组件', () => {
  it('八个组件都渲染出独立区块', async () => {
    await mountReady()

    expect(screen.getByTestId('openui-view')).toBeInTheDocument()
    expect(screen.getByTestId('openui-block-intro')).toHaveAttribute('data-component', 'markdown')
    expect(screen.getByTestId('openui-block-intro')).toHaveTextContent(ART.mdText.split('\n')[0] as string)
    expect(screen.getByTestId('openui-block-steps')).toHaveTextContent(ART.step)
    expect(screen.getByTestId('openui-block-compare')).toHaveTextContent('O(log n)')
    // 交互控件的无障碍名来自 artifact 数据，直接用数据本身断言。
    expect(screen.getByRole('slider', { name: ART.sliderLabel })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: ART.hintSummary })).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: ART.shortPrompt })).toBeInTheDocument()
    expect(screen.getByRole('group', { name: ART.choicePrompt })).toBeInTheDocument()
    expect(screen.getByTestId('openui-result-status')).toHaveAttribute('data-state', 'partial')
    expect(screen.getByTestId('openui-meta')).toHaveAttribute('data-artifact-revision', '3')
    expect(screen.getByTestId('openui-meta')).toHaveAttribute('title', expect.stringContaining('修订 3'))
    expect(screen.getByTestId('openui-meta')).not.toHaveTextContent(/修订|catalog v/)
  })

  it('uses a single visible step and checks explicit answers locally without calling the host', async () => {
    const { onSubmit } = await mountReady(artifactInput({
      document: { components: [
        { id: 'sequence', component: 'stepCard', props: { steps: ['选择中点', '缩小区间'] } },
        { id: 'check', component: 'microBlank', props: {
          prompt: '数组长度变为原来多少倍？',
          answers: ['0.5', '一半'],
        } },
      ] },
    }))

    expect(screen.getByText('选择中点')).toBeVisible()
    expect(screen.queryByText('缩小区间')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '上一步' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: '下一步' }))
    expect(screen.queryByText('选择中点')).not.toBeInTheDocument()
    expect(screen.getByText('缩小区间')).toBeVisible()
    expect(screen.getByRole('button', { name: '下一步' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: '上一步' }))
    expect(screen.getByText('选择中点')).toBeVisible()

    const input = screen.getByRole('textbox', { name: '数组长度变为原来多少倍？' })
    const check = screen.getByRole('button', { name: '核对答案' })
    // NFKC and trimming only, then exact equality with one of the declared answers.
    for (const [value, outcome] of [
      ['　', '再想想'],
      [' ０．５ ', '答对了'],
      ['一半', '答对了'],
      ['0.50', '答案不匹配'],
      ['大约一半', '答案不匹配'],
    ]) {
      fireEvent.change(input, { target: { value } })
      expect(screen.getByRole('status')).toBeEmptyDOMElement()
      fireEvent.click(check)
      expect(screen.getByRole('status')).toHaveTextContent(outcome)
    }
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('skips a local blank with no accepted answer', async () => {
    await mountReady(artifactInput({
      document: { components: [
        { id: 'intro', component: 'markdown', props: { text: ART.mdText } },
        { id: 'check', component: 'microBlank', props: { prompt: '填空', answers: [] } },
      ] },
    }))
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    expect(screen.getByText(/条目数量必须在 1 与 6 之间/)).toBeInTheDocument()
  })

  it('白名单外组件降级为可读占位，其余内容照常渲染', async () => {
    await mountReady(
      artifactInput({
        document: {
          components: [
            { id: 'intro', component: 'markdown', props: { text: ART.mdTextUpdated } },
            { id: 'weird', component: 'spreadsheet', props: { cells: [] } },
          ],
        },
      }),
    )

    expect(screen.getByTestId('openui-unsupported')).toHaveTextContent('spreadsheet')
    expect(screen.getByTestId('openui-block-intro')).toHaveTextContent(ART.mdTextUpdated)
  })

  it('未知版本只显示原始文本，不出现交互控件', async () => {
    const { adapter } = mountOpenUI(artifactInput({ schemaVersion: 99 }))
    await adapter.load(CONTENT)

    expect(await screen.findByTestId('openui-incompatible')).toBeInTheDocument()
    expect(screen.queryByTestId('openui-view')).not.toBeInTheDocument()
    expect(document.body.textContent).toContain('schemaVersion')
  })
})

describe('本地交互零请求', () => {
  it('展开提示、拖动参数、切换示例、输入草稿、选择选项都不发请求也不提交', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    const { adapter, onSubmit } = await mountReady()

    fireEvent.click(screen.getByRole('button', { name: ART.hintSummary }))
    expect(screen.getByTestId('openui-block-hint')).toHaveTextContent(ART.hintBody)

    fireEvent.change(screen.getByRole('slider', { name: ART.sliderLabel }), { target: { value: '7' } })
    fireEvent.click(screen.getByRole('button', { name: '中点' }))

    fireEvent.change(screen.getByRole('textbox', { name: ART.shortPrompt }), {
      target: { value: TYPED_UNCHANGED },
    })
    fireEvent.click(screen.getByRole('radio', { name: '比较中点' }))

    const snapshot = adapter.openui.getSnapshot()
    expect(snapshot.status).toBe('ready')
    if (snapshot.status !== 'ready') throw new Error('expected ready')
    expect(snapshot.interactive.hintsOpen.hint).toBe(true)
    expect(snapshot.interactive.sliderValues.slider).toBe(5)
    expect(snapshot.interactive.selectedExamples.slider).toBe(0)
    expect(snapshot.interactive.drafts.short).toBe(TYPED_UNCHANGED)
    expect(snapshot.interactive.selections.choice).toEqual([0])

    expect(fetchSpy).not.toHaveBeenCalled()
    expect(onSubmit).not.toHaveBeenCalled()
    fetchSpy.mockRestore()
  })

  it('仅选择选项不构成提交', async () => {
    const { adapter, onSubmit } = await mountReady()

    fireEvent.click(screen.getByRole('radio', { name: '重排数组' }))

    expect(onSubmit).not.toHaveBeenCalled()
    const snapshot = adapter.openui.getSnapshot()
    if (snapshot.status !== 'ready') throw new Error('expected ready')
    expect(snapshot.interactive.submissions).toEqual({})
  })
})

describe('提交', () => {
  it('短答提交只回调一次，重复点击不再触发', async () => {
    const { adapter, onSubmit } = await mountReady()

    fireEvent.change(screen.getByRole('textbox', { name: ART.shortPrompt }), {
      target: { value: TYPED_ANSWER },
    })
    const submit = screen.getByRole('button', { name: '提交回答' })
    fireEvent.click(submit)
    fireEvent.click(submit)

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      artifactId: 'art_1',
      revision: 3,
      componentId: 'short',
      answer: { kind: 'short-answer', text: TYPED_ANSWER },
    })
    expect(screen.getByTestId('openui-submitted')).toBeInTheDocument()

    const snapshot = adapter.openui.getSnapshot()
    if (snapshot.status !== 'ready') throw new Error('expected ready')
    expect(Object.keys(snapshot.interactive.submissions)).toEqual(['short'])
  })

  it('提交成功后重复点击不产生第二次请求', async () => {
    const { onSubmit } = await mountReady()

    fireEvent.click(screen.getByRole('radio', { name: '比较中点' }))
    const submit = screen.getByRole('button', { name: '提交选择' })
    fireEvent.click(submit)
    fireEvent.click(submit)

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(onSubmit.mock.calls[0][0].answer).toEqual({
      kind: 'choice',
      optionIndices: [0],
    })
  })

  it('提交失败回滚本地记录，重试真的发出第二次请求', async () => {
    const onSubmit = vi.fn(() => Promise.reject(new Error(ART.submitError)))
    const adapter = createOpenUIAdapter(INIT, {
      resolveArtifact: async () => artifactInput(),
      onSubmit,
    })
    render(
      <OpenUIView content={CONTENT} paneId={INIT.paneId} tabId={INIT.tabId} active adapter={adapter} />,
    )
    await adapter.load(CONTENT)

    fireEvent.click(screen.getByRole('radio', { name: '比较中点' }))
    fireEvent.click(screen.getByRole('button', { name: '提交选择' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(ART.submitError)
    // 失败不得锁死：提交记录回滚，控件与按钮重新可用。
    const failed = adapter.openui.getSnapshot()
    if (failed.status !== 'ready') throw new Error('expected ready')
    expect(failed.interactive.submissions).toEqual({})
    expect(screen.queryByTestId('openui-submitted')).toBeNull()
    const retry = screen.getByRole('button', { name: '提交选择' })
    expect(retry).toBeEnabled()

    // 后端 dedupe key 是确定性的，重试不会变成第二条记录；前端只管解锁。
    fireEvent.click(retry)
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(2))
  })
})

describe('绑定到题目的多选练习卡', () => {
  const PRACTICE = {
    interactionMode: 'multiple_choice',
    options: [
      { key: 'A', text: '原文里的第一项' },
      { key: 'B', text: '原文里的第二项' },
      { key: 'C', text: '原文没有的第三项' },
    ],
  }

  function boundInput() {
    return artifactInput({
      practiceQuestionId: 'question-001',
      // 文档里写的是别的选项文本：渲染与判定都以**后端验证过的绑定**为准。
      document: {
        components: [
          { id: 'choice', component: 'choice', props: { prompt: ART.choicePrompt, options: ['甲', '乙'] } },
        ],
      },
      practiceChoice: PRACTICE,
    })
  }

  it('渲染绑定里的选项，多选是原生复选框并给出可见提示', async () => {
    await mountReady(boundInput())

    const group = screen.getByRole('group', { name: ART.choicePrompt })
    expect(group).toBeInTheDocument()
    const boxes = screen.getAllByRole('checkbox')
    expect(boxes).toHaveLength(3)
    expect(boxes.map((box) => (box.closest('label')?.textContent ?? '').trim())).toEqual([
      '原文里的第一项',
      '原文里的第二项',
      '原文没有的第三项',
    ])
    // 文档里的选项不会显示：绑定才是这份练习卡的选项集合。
    expect(screen.queryByText('甲')).toBeNull()
    expect(screen.getByText(/多选题：可以选中多项/)).toBeInTheDocument()
  })

  it('可多选、可取消，提交一次并带上题目 option key', async () => {
    const { adapter, onSubmit } = await mountReady(boundInput())

    const boxes = screen.getAllByRole('checkbox')
    fireEvent.click(boxes[0] as HTMLElement)
    fireEvent.click(boxes[2] as HTMLElement)
    const snapshot = adapter.openui.getSnapshot()
    if (snapshot.status !== 'ready') throw new Error('expected ready')
    expect(snapshot.interactive.selections.choice).toEqual([0, 2])

    fireEvent.click(boxes[2] as HTMLElement)
    fireEvent.click(boxes[2] as HTMLElement)
    fireEvent.click(screen.getByRole('button', { name: '提交选择' }))
    fireEvent.click(screen.getByRole('button', { name: '提交选择' }))

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(onSubmit.mock.calls[0][0].answer).toEqual({
      kind: 'choice',
      optionIndices: [0, 2],
      selectedOptionKeys: ['A', 'C'],
    })
  })

  it('复选框可用键盘聚焦，且提交前必须至少选中一项', async () => {
    await mountReady(boundInput())

    const submit = screen.getByRole('button', { name: '提交选择' })
    expect(submit).toBeDisabled()

    const first = screen.getAllByRole('checkbox')[0] as HTMLInputElement
    first.focus()
    expect(first).toHaveFocus()
    expect(first.type).toBe('checkbox')

    fireEvent.click(first)
    expect(screen.getByRole('button', { name: '提交选择' })).toBeEnabled()
  })

  it('绑定存在但文档有多个选项组件时给出降级说明，且不提交 key', async () => {
    const { adapter, onSubmit } = await mountReady(
      artifactInput({
        practiceQuestionId: 'question-001',
        document: {
          components: [
            { id: 'choice', component: 'choice', props: { prompt: ART.choicePrompt, options: ['甲', '乙'] } },
            { id: 'choice2', component: 'choice', props: { prompt: '第二组', options: ['丙', '丁'] } },
          ],
        },
        practiceChoice: PRACTICE,
      }),
    )

    expect(screen.getByText(/处内容已降级或忽略/)).toBeInTheDocument()
    expect(screen.getByText(/多个选项组件/)).toBeInTheDocument()
    fireEvent.click(screen.getAllByRole('radio')[0] as HTMLElement)
    fireEvent.click(screen.getAllByRole('button', { name: '提交选择' })[0] as HTMLElement)

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(onSubmit.mock.calls[0][0].answer).toEqual({ kind: 'choice', optionIndices: [0] })
    const snapshot = adapter.openui.getSnapshot()
    expect(snapshot.status).toBe('ready')
  })
})

describe('Catalog v2 图形与联动', () => {
  function v2ArtifactInput(overrides: Record<string, unknown> = {}) {
    return artifactInput({
      document: {
        components: [
          {
            id: 'n',
            component: 'slider',
            props: { label: '步数', min: 0, max: 2, step: 1, value: 0 },
          },
          {
            id: 'graph',
            component: 'diagram',
            props: {
              title: '执行流程',
              layout: 'flow',
              nodes: [
                { id: 'a', label: '准备' },
                { id: 'b', label: '执行' },
              ],
              edges: [{ from: 'a', to: 'b', label: '然后' }],
            },
          },
          {
            id: 'trace',
            component: 'codeTrace',
            props: {
              title: '逐行轨迹',
              code: 'x = 1\ny = 2\nz = 3',
              steps: [
                { line: 1, note: '赋初值' },
                { line: 2, note: '第二步' },
                { line: 3, note: '收尾' },
              ],
              bindSliderId: 'n',
            },
          },
          {
            id: 'curve',
            component: 'plot',
            props: {
              title: '结果曲线',
              xMin: 0,
              xMax: 10,
              yMin: 0,
              yMax: 100,
              points: [
                { x: 1, y: 10 },
                { x: 9, y: 90 },
              ],
              bindSliderId: 'n',
            },
          },
        ],
      },
      ...overrides,
    })
  }

  it('结构图/代码轨迹/曲线都渲染，且都是 SVG + 文本', async () => {
    await mountReady(v2ArtifactInput())

    expect(screen.getByTestId('openui-block-graph')).toHaveAttribute('data-component', 'diagram')
    expect(screen.getByTestId('openui-diagram').tagName.toLowerCase()).toBe('svg')
    expect(screen.getByTestId('openui-block-graph')).toHaveTextContent('准备')
    expect(screen.getByTestId('openui-codetrace-code')).toHaveTextContent('x = 1')
    expect(screen.getByTestId('openui-codetrace-step-2')).toHaveTextContent('收尾')
    expect(screen.getByTestId('openui-plot').tagName.toLowerCase()).toBe('svg')
    // 模型给的任何标记都不会被当成 HTML：只有文本节点。
    expect(document.querySelector('script')).toBeNull()
  })

  it('拖动 slider 同时改变轨迹当前步骤与曲线标记（零请求）', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    const { adapter, onSubmit } = await mountReady(v2ArtifactInput())

    const firstActive = screen.getByTestId('openui-codetrace-active-trace')
    expect(firstActive).toHaveAttribute('data-line', '1')
    const before = Number(screen.getByTestId('openui-plot-marker-curve').getAttribute('x1'))

    fireEvent.change(screen.getByRole('slider', { name: '步数' }), { target: { value: '2' } })

    expect(screen.getByTestId('openui-codetrace-active-trace')).toHaveAttribute('data-line', '3')
    const after = Number(screen.getByTestId('openui-plot-marker-curve').getAttribute('x1'))
    expect(after).toBeGreaterThan(before)
    expect(after).toBeLessThanOrEqual(360)

    const snapshot = adapter.openui.getSnapshot()
    if (snapshot.status !== 'ready') throw new Error('expected ready')
    expect(snapshot.interactive.sliderValues.n).toBe(2)
    expect(fetchSpy).not.toHaveBeenCalled()
    expect(onSubmit).not.toHaveBeenCalled()
    fetchSpy.mockRestore()
  })

  it('单条坏记录被丢弃并告警，文字与三类图形照常渲染', async () => {
    await mountReady(
      artifactInput({
        document: {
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
                code: 'x = 1\ny = 2',
                steps: [
                  { line: 1, note: '第一步' },
                  { line: 'two', note: '坏行号' },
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
        },
      }),
    )

    expect(screen.getByText('说明仍然可读')).toBeInTheDocument()
    expect(screen.getByTestId('openui-diagram')).toBeInTheDocument()
    expect(screen.getByTestId('openui-codetrace-step-0')).toHaveTextContent('第 1 行')
    expect(screen.getByTestId('openui-codetrace-step-1')).toHaveTextContent('第 2 行')
    expect(screen.queryByText('坏行号')).toBeNull()
    expect(screen.getByTestId('openui-plot')).toBeInTheDocument()
    expect(screen.getByText(/4 处内容已降级或忽略/)).toBeInTheDocument()
    expect(screen.getAllByText(/已丢弃该条/)).toHaveLength(4)
  })

  it('图形记录全部无效时整块丢弃并告警，不画空图冒充可操作', async () => {
    await mountReady(
      artifactInput({
        document: {
          components: [
            { id: 'intro', component: 'markdown', props: { text: '说明仍然可读' } },
            {
              id: 'curve',
              component: 'plot',
              props: { xMin: 0, xMax: 10, yMin: 0, yMax: 10, points: [{ x: 'bad', y: 2 }] },
            },
          ],
        },
      }),
    )

    expect(screen.getByText('说明仍然可读')).toBeInTheDocument()
    expect(screen.queryByTestId('openui-plot')).toBeNull()
    expect(screen.getByText(/2 处内容已降级或忽略/)).toBeInTheDocument()
    expect(screen.getByText(/有效记录不足 1 条/)).toBeInTheDocument()
  })

  it('v1 旧卡片（catalogVersion 1）仍按同一套白名单渲染', async () => {
    await mountReady(artifactInput({ catalogVersion: 1 }))

    expect(screen.getByTestId('openui-view')).toBeInTheDocument()
    expect(screen.getByRole('slider', { name: ART.sliderLabel })).toBeInTheDocument()
    expect(screen.getByTestId('openui-meta')).toHaveAttribute('data-catalog-version', '1')
    expect(screen.getByTestId('openui-meta')).toHaveAttribute('title', expect.stringContaining('catalog v1'))
    expect(screen.getByTestId('openui-meta')).not.toHaveTextContent(/修订|catalog v/)
  })
})

describe('本次作答的反馈', () => {
  async function submitWith(feedback: unknown) {
    const onSubmit = vi.fn(() => Promise.resolve(feedback))
    const adapter = createOpenUIAdapter(INIT, {
      resolveArtifact: async () => artifactInput(),
      // 这里故意回传畸形值：反馈解码属于适配器，不能被测试的类型标注替代。
      onSubmit: onSubmit as unknown as OpenUIHostOptions['onSubmit'],
    })
    render(
      <OpenUIView content={CONTENT} paneId={INIT.paneId} tabId={INIT.tabId} active adapter={adapter} />,
    )
    await adapter.load(CONTENT)
    fireEvent.click(screen.getByRole('radio', { name: '比较中点' }))
    fireEvent.click(screen.getByRole('button', { name: '提交选择' }))
    return { adapter, onSubmit }
  }

  it('答错时显示盲区与复习入口，入口打开同一条复习会话', async () => {
    openContent.mockClear()
    await submitWith({
      judgement: { result: 'wrong', source: 'app_judged', missingPoint: '', errorReason: '未覆盖要点' },
      blindSpot: {
        kind: 'wrong_answer',
        recorded: true,
        weaknessItemId: 'weakness-1',
        missingPoint: '缺少对「边界条件」的说明',
        errorReason: '未覆盖要点',
      },
      review: {
        sessionId: 'review-session-1',
        scheduleId: 'schedule-1',
        dueAt: null,
        state: 'scheduled',
        reasons: ['no_explicit_due_date'],
        scopeKind: 'concept',
      },
      notes: [],
    })

    const panel = await screen.findByTestId('openui-practice-feedback')
    expect(panel).toHaveTextContent('答错了，已记入盲区')
    expect(screen.getByTestId('openui-feedback-verdict')).toHaveTextContent('自动核对 · 错误')
    expect(screen.getByTestId('openui-feedback-detail')).toHaveTextContent('缺少对「边界条件」的说明')
    expect(screen.getByTestId('openui-review-reasons')).toHaveTextContent('未指定复习日期')

    fireEvent.click(screen.getByTestId('openui-open-review'))
    expect(openContent).toHaveBeenCalledWith({ kind: 'review', id: 'review-session-1' })
  })

  it('未绑定题目时不谎称已判定，也不给复习入口', async () => {
    await submitWith({
      judgement: { result: 'unknown', source: 'not_judged', reason: 'artifact_not_bound_to_question' },
      blindSpot: { kind: 'diagnosis_pending', recorded: false },
      review: null,
      notes: ['artifact_not_bound_to_question'],
    })

    const panel = await screen.findByTestId('openui-practice-feedback')
    expect(panel).toHaveTextContent('已记录本次作答，尚未自动判定')
    expect(screen.getByTestId('openui-feedback-verdict')).toHaveTextContent('未自动判定对错')
    expect(screen.getByTestId('openui-feedback-notes')).toHaveTextContent('未判定对错')
    expect(screen.queryByTestId('openui-open-review')).not.toBeInTheDocument()
  })

  it('用了提示且答对时只说提示依赖，不说答错', async () => {
    await submitWith({
      judgement: { result: 'correct', source: 'app_judged' },
      blindSpot: {
        kind: 'hint_dependency',
        recorded: true,
        weaknessItemId: 'weakness-2',
        missingPoint: '作答前依赖提示，未独立回忆该要点。',
      },
      review: { sessionId: 'review-session-2', dueAt: null, reasons: [], scopeKind: 'concept' },
      notes: [],
    })

    const panel = await screen.findByTestId('openui-practice-feedback')
    expect(panel).toHaveTextContent('作答前用了提示，已记为待复习要点')
    expect(screen.getByTestId('openui-feedback-verdict')).toHaveTextContent('自动核对 · 正确')
    expect(panel).not.toHaveTextContent('答错')
  })

  it('仅有选项序号时说明未判定，并转述“提示已作为独立证据记录”', async () => {
    await submitWith({
      judgement: { result: 'unknown', source: 'not_judged', reason: 'hint_evidence_only' },
      blindSpot: { kind: 'hint_dependency', recorded: true, weaknessItemId: 'weakness-3' },
      review: { sessionId: 'review-session-3', dueAt: null, reasons: [], scopeKind: 'concept' },
      notes: ['hint_evidence_recorded_without_judgement'],
    })

    const panel = await screen.findByTestId('openui-practice-feedback')
    expect(panel).toHaveTextContent('作答前用了提示，已记为待复习要点')
    expect(screen.getByTestId('openui-feedback-verdict')).toHaveTextContent('未自动判定对错')
    expect(screen.getByTestId('openui-feedback-notes')).toHaveTextContent(
      '提示使用已作为独立证据记录',
    )
  })

  it('保留更早的错因记录时明确说明，不引用本次的提示文案', async () => {
    await submitWith({
      judgement: { result: 'correct', source: 'app_judged' },
      blindSpot: { kind: 'hint_dependency', recorded: true, weaknessItemId: 'weakness-4' },
      review: { sessionId: 'review-session-4', dueAt: null, reasons: [], scopeKind: 'concept' },
      notes: ['hint_preserved_existing_failure_evidence'],
    })

    const panel = await screen.findByTestId('openui-practice-feedback')
    expect(panel).toHaveTextContent('作答前用了提示，已记为待复习要点')
    expect(screen.getByTestId('openui-feedback-notes')).toHaveTextContent(
      '原记录保持不变',
    )
    expect(screen.queryByTestId('openui-feedback-detail')).not.toBeInTheDocument()
  })

  it('开放讨论题：明说不计入复习，不冒充“待判断”，也不给复习入口', async () => {
    await submitWith({
      judgement: { result: 'unknown', source: 'not_judged', reason: 'open_discussion' },
      blindSpot: null,
      review: null,
      notes: ['open_discussion_not_counted'],
      reviewPolicy: 'not_counted',
    })

    const panel = await screen.findByTestId('openui-practice-feedback')
    expect(panel).toHaveTextContent('这道题不计入复习')
    expect(screen.getByTestId('openui-feedback-not-counted')).toHaveTextContent(
      '开放讨论 · 不计入复习',
    )
    expect(screen.queryByTestId('openui-feedback-pending-judgement')).not.toBeInTheDocument()
    expect(screen.getByTestId('openui-feedback-notes')).toHaveTextContent(
      '开放讨论题：没有判定标准，只记录作答，不计入复习。',
    )
    expect(screen.queryByTestId('openui-open-review')).not.toBeInTheDocument()
  })

  it('畸形回执不产出反馈块，也不影响已提交的内容', async () => {
    await submitWith({ judgement: 'not-an-object' })

    await waitFor(() => expect(screen.getByTestId('openui-submitted')).toBeInTheDocument())
    expect(screen.queryByTestId('openui-practice-feedback')).not.toBeInTheDocument()
  })
})

describe('状态恢复与失效', () => {
  it('同一 revision 的交互状态在加载后恢复', async () => {
    const harness = mountOpenUI()
    harness.adapter.restoreState({
      artifactRevision: 3,
      interactive: { artifactId: 'art_1', revision: 3, hintsOpen: { hint: true } },
    })

    await harness.adapter.load(CONTENT)

    expect(await screen.findByTestId('openui-block-hint')).toHaveTextContent(ART.hintBody)
  })

  it('同一 revision 下同时恢复提交记录与保存回执', async () => {
    const harness = mountOpenUI()
    const feedback = {
      judgement: {
        result: 'wrong',
        source: 'app_judged',
        attemptId: 'att_saved',
        missingPoints: [],
        errorReason: '错因回读',
        reason: null,
      },
      blindSpot: null,
      review: null,
      notes: [],
    }
    harness.adapter.restoreState({
      artifactRevision: 3,
      interactive: {
        artifactId: 'art_1',
        revision: 3,
        submissions: {
          choice: { kind: 'choice', optionIndices: [0] },
        },
      },
      submitFeedback: { componentId: 'choice', feedback },
    })

    await harness.adapter.load(CONTENT)

    expect(await screen.findByTestId('openui-practice-feedback')).toHaveTextContent('错因回读')
    expect(harness.adapter.serializeState()).toMatchObject({
      artifactRevision: 3,
      submitFeedback: { componentId: 'choice' },
    })
  })

  it('revision 变化时旧状态失效', async () => {
    const harness = mountOpenUI(artifactInput({ revision: 4 }))
    harness.adapter.restoreState({
      artifactRevision: 3,
      interactive: {
        artifactId: 'art_1',
        revision: 3,
        hintsOpen: { hint: true },
        submissions: { choice: { kind: 'choice', optionIndices: [0] } },
      },
      submitFeedback: {
        componentId: 'choice',
        feedback: {
          judgement: { result: 'wrong', source: 'app_judged', errorReason: '旧版错因' },
          blindSpot: null,
          review: null,
          notes: [],
        },
      },
    })

    await harness.adapter.load(CONTENT)

    expect(screen.getByTestId('openui-block-hint')).not.toHaveTextContent(ART.hintBody)
    expect(screen.getByRole('button', { name: ART.hintSummary })).toHaveAttribute(
      'aria-expanded',
      'false',
    )
    expect(screen.queryByTestId('openui-practice-feedback')).not.toBeInTheDocument()
  })
})

describe('生命周期', () => {
  it('release 之后到达的 artifact 被丢弃', async () => {
    let resolveArtifact: ((value: unknown) => void) | undefined
    const adapter = createOpenUIAdapter(INIT, {
      resolveArtifact: () =>
        new Promise<unknown>((resolve) => {
          resolveArtifact = resolve
        }),
    })

    const pending = adapter.load(CONTENT)
    adapter.release()
    resolveArtifact?.(artifactInput())
    await pending

    expect(adapter.openui.getSnapshot().status).toBe('loading')
    expect(adapter.readContext()).toBeNull()
    expect(adapter.isDirty()).toBe(false)
  })

  it('rendererKey 与 readContext 反映当前 artifact', async () => {
    const { adapter } = await mountReady()

    expect(adapter.rendererKey).toBe('openui')
    expect(adapter.readContext()).toEqual({
      paneId: 'pane_1',
      tabId: 'tab_1',
      resource: { kind: 'openui', id: 'art_1' },
    })
  })
})

/**
 * 受控联动接线：契约由宿主注入，视图只消费。
 *
 * 这些用例断言的是**接线**：条件显示/禁用真的来自契约 + local state，契约不可用时
 * 真的退回文字说明。把 OpenUIView 里的 `feedback` 或 adapter 里的契约注入删掉，
 * 这些用例会红。
 */
const CONTRACT_ART = {
  sliderLabel: '阈值',
  hiddenLabel: '结论',
  hiddenText: '只在阈值够大时出现',
  answerPrompt: '写下你的判断',
  curveTitle: '联动曲线',
}

function contractArtifactInput() {
  return artifactInput({
    document: {
      components: [
        {
          id: 'slider',
          component: 'slider',
          props: { label: CONTRACT_ART.sliderLabel, min: 0, max: 10, step: 1, value: 0 },
        },
        {
          id: 'curve',
          component: 'plot',
          props: {
            title: CONTRACT_ART.curveTitle,
            xMin: 0,
            xMax: 10,
            yMin: 0,
            yMax: 10,
            points: [
              { x: 0, y: 0 },
              { x: 10, y: 10 },
            ],
            bindSliderId: 'slider',
          },
        },
        { id: 'conclusion', component: 'markdown', props: { text: CONTRACT_ART.hiddenText } },
        { id: 'answer', component: 'shortAnswer', props: { prompt: CONTRACT_ART.answerPrompt, maxLength: 50 } },
      ],
    },
  })
}

function contractInput(overrides: Record<string, unknown> = {}) {
  return {
    contractVersion: 'learning_ui_contract_v1',
    capabilityId: 'explainer.param_quadratic',
    activity: { activityId: 'act_1', activityKind: 'practice', objectiveId: 'obj_1' },
    localState: [
      { componentId: 'slider', parameterId: 'n', minimum: 0, maximum: 10, value: 0, step: 1 },
    ],
    bindings: [
      {
        sourceComponentId: 'slider',
        targetComponentId: 'curve',
        targetSchemaRef: 'openui:catalog_v2:plot',
        bindProp: OPENUI_BIND_SLIDER_PROP,
      },
    ],
    derivations: [],
    conditions: [
      { componentId: 'conclusion', effect: 'reveal', parameterId: 'n', comparison: 'gte', operand: 5 },
      { componentId: 'answer', effect: 'disable', parameterId: 'n', comparison: 'gte', operand: 5 },
    ],
    computation: {
      family: 'quadratic',
      computeOwner: 'app.services.explainer_param_demo',
      entryPoint: 'quadratic_readings',
    },
    learnerAction: {
      action: 'submit-answer',
      componentId: 'answer',
      componentSchemaRef: 'openui:catalog_v2:shortAnswer',
      submissionOwner: 'app.services.artifact_service',
      submissionEntry: 'submit_artifact_answer',
    },
    revision: { artifactId: 'art_1', revision: 3 },
    fallback: { capabilityIds: ['explainer.generic_relation'], textCapabilityId: 'text.markdown' },
    ...overrides,
  }
}

async function mountWithContract(resolveContract: () => unknown) {
  const adapter = createOpenUIAdapter(INIT, {
    resolveArtifact: async () => contractArtifactInput(),
    resolveContract,
    onSubmit: vi.fn(),
    now: () => '2026-11-05T12:00:00.000Z',
  })
  render(
    <OpenUIView content={CONTENT} paneId={INIT.paneId} tabId={INIT.tabId} active adapter={adapter} />,
  )
  await adapter.load(CONTENT)
  await waitFor(() => expect(screen.getByTestId('openui-view')).toBeInTheDocument())
  return adapter
}

describe('受控联动接线（Learning UI Contract）', () => {
  it('契约不可用时退回静态内容与文字说明，组件照常渲染', async () => {
    await mountWithContract(async () => ({ contractVersion: 'learning_ui_contract_v0' }))

    const note = screen.getByTestId('openui-contract-degraded')
    expect(note).toHaveAttribute('data-contract-fault', 'unsupported-version')
    expect(screen.getByRole('slider', { name: CONTRACT_ART.sliderLabel })).toBeVisible()
    expect(screen.getByRole('textbox', { name: CONTRACT_ART.answerPrompt })).toBeVisible()
  })

  it('条件显示与条件禁用跟随 local state 变化，拖动即可切换', async () => {
    await mountWithContract(async () => contractInput())

    expect(screen.queryByText(CONTRACT_ART.hiddenText)).not.toBeInTheDocument()
    const answer = screen.getByRole('textbox', { name: CONTRACT_ART.answerPrompt })
    expect(answer).not.toBeDisabled()

    fireEvent.change(screen.getByRole('slider', { name: CONTRACT_ART.sliderLabel }), {
      target: { value: '7' },
    })

    await waitFor(() => expect(screen.getByText(CONTRACT_ART.hiddenText)).toBeVisible())
    expect(screen.getByRole('textbox', { name: CONTRACT_ART.answerPrompt })).toBeDisabled()
  })

  it('被契约禁用的组件即使被程序化派发也不会改状态', async () => {
    const adapter = await mountWithContract(async () => contractInput())

    fireEvent.change(screen.getByRole('slider', { name: CONTRACT_ART.sliderLabel }), {
      target: { value: '7' },
    })
    await waitFor(() =>
      expect(screen.getByRole('textbox', { name: CONTRACT_ART.answerPrompt })).toBeDisabled(),
    )

    adapter.openui.dispatch({
      type: 'set-draft',
      componentId: 'answer',
      text: '绕过 UI 直接写',
      artifactId: 'art_1',
      revision: 3,
    })

    const snapshot = adapter.openui.getSnapshot()
    expect(snapshot.status).toBe('ready')
    if (snapshot.status !== 'ready') return
    expect(snapshot.interactive.drafts).toEqual({})
    expect(snapshot.lastIgnoredReason).toBe('contract-disabled')
  })
})
