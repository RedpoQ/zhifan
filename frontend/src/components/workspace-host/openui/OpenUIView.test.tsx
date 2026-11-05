import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { OpenUIView } from './OpenUIView'
import { createOpenUIAdapter } from './openui-adapter'
import { OPENUI_ARTIFACT_SCHEMA_VERSION } from '@/lib/workspace/openui/artifact'
import { OPENUI_CATALOG_VERSION } from '@/lib/workspace/openui/catalog'
import type { OpenUISubmission } from '@/lib/workspace/openui/actions'
import type { ContentRef } from '@/lib/workspace/content-ref'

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
        { id: 'intro', component: 'markdown', props: { text: '先看正文\n- 第一点' } },
        { id: 'steps', component: 'steps', props: { title: '三步', steps: ['取中点', '比较', '缩小区间'] } },
        {
          id: 'compare',
          component: 'comparison',
          props: { leftLabel: '线性', rightLabel: '二分', rows: [{ label: '复杂度', left: 'O(n)', right: 'O(log n)' }] },
        },
        {
          id: 'slider',
          component: 'slider',
          props: { label: '数组长度', min: 0, max: 10, step: 1, examples: [{ label: '中点', value: 5 }] },
        },
        { id: 'hint', component: 'hint', props: { summary: '想不出来？', body: '先看中间元素' } },
        { id: 'short', component: 'shortAnswer', props: { prompt: '解释二分查找', maxLength: 100 } },
        { id: 'choice', component: 'choice', props: { prompt: '下一步做什么', options: ['比较中点', '重排数组'] } },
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
    expect(screen.getByText('先看正文')).toBeInTheDocument()
    expect(screen.getByText('取中点')).toBeInTheDocument()
    expect(screen.getByText('O(log n)')).toBeInTheDocument()
    expect(screen.getByRole('slider', { name: '数组长度' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '想不出来？' })).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: '解释二分查找' })).toBeInTheDocument()
    expect(screen.getByRole('radiogroup', { name: '下一步做什么' })).toBeInTheDocument()
    expect(screen.getByTestId('openui-result-status')).toHaveTextContent('部分正确')
    expect(screen.getByTestId('openui-meta')).toHaveTextContent('修订 3')
  })

  it('白名单外组件降级为可读占位，其余内容照常渲染', async () => {
    await mountReady(
      artifactInput({
        document: {
          components: [
            { id: 'intro', component: 'markdown', props: { text: '正文还在' } },
            { id: 'weird', component: 'spreadsheet', props: { cells: [] } },
          ],
        },
      }),
    )

    expect(screen.getByTestId('openui-unsupported')).toHaveTextContent('spreadsheet')
    expect(screen.getByText('正文还在')).toBeInTheDocument()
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

    fireEvent.click(screen.getByRole('button', { name: '想不出来？' }))
    expect(screen.getByText('先看中间元素')).toBeInTheDocument()

    fireEvent.change(screen.getByRole('slider', { name: '数组长度' }), { target: { value: '7' } })
    fireEvent.click(screen.getByRole('button', { name: '中点' }))

    fireEvent.change(screen.getByRole('textbox', { name: '解释二分查找' }), {
      target: { value: '每次比较中点' },
    })
    fireEvent.click(screen.getByRole('radio', { name: '比较中点' }))

    const snapshot = adapter.openui.getSnapshot()
    expect(snapshot.status).toBe('ready')
    if (snapshot.status !== 'ready') throw new Error('expected ready')
    expect(snapshot.interactive.hintsOpen.hint).toBe(true)
    expect(snapshot.interactive.sliderValues.slider).toBe(5)
    expect(snapshot.interactive.selectedExamples.slider).toBe(0)
    expect(snapshot.interactive.drafts.short).toBe('每次比较中点')
    expect(snapshot.interactive.selections.choice).toBe(0)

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

    fireEvent.change(screen.getByRole('textbox', { name: '解释二分查找' }), {
      target: { value: '每次取中点比较' },
    })
    const submit = screen.getByRole('button', { name: '提交回答' })
    fireEvent.click(submit)
    fireEvent.click(submit)

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      artifactId: 'art_1',
      revision: 3,
      componentId: 'short',
      answer: { kind: 'short-answer', text: '每次取中点比较' },
    })
    expect(screen.getByTestId('openui-submitted')).toBeInTheDocument()

    const snapshot = adapter.openui.getSnapshot()
    if (snapshot.status !== 'ready') throw new Error('expected ready')
    expect(Object.keys(snapshot.interactive.submissions)).toEqual(['short'])
  })

  it('选择提交只回调一次', async () => {
    const { onSubmit } = await mountReady()

    fireEvent.click(screen.getByRole('radio', { name: '比较中点' }))
    const submit = screen.getByRole('button', { name: '提交选择' })
    fireEvent.click(submit)
    fireEvent.click(submit)

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(onSubmit.mock.calls[0][0].answer).toEqual({ kind: 'choice', optionIndex: 0 })
  })

  it('提交失败给出提示，但不回滚记录（避免重复写入）', async () => {
    const onSubmit = vi.fn(() => Promise.reject(new Error('网络中断')))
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

    expect(await screen.findByText('网络中断')).toBeInTheDocument()
    const snapshot = adapter.openui.getSnapshot()
    if (snapshot.status !== 'ready') throw new Error('expected ready')
    expect(snapshot.interactive.submissions.choice).toEqual({ kind: 'choice', optionIndex: 0 })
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

    expect(await screen.findByText('先看中间元素')).toBeInTheDocument()
  })

  it('revision 变化时旧状态失效', async () => {
    const harness = mountOpenUI(artifactInput({ revision: 4 }))
    harness.adapter.restoreState({
      artifactRevision: 3,
      interactive: { artifactId: 'art_1', revision: 3, hintsOpen: { hint: true } },
    })

    await harness.adapter.load(CONTENT)

    expect(screen.queryByText('先看中间元素')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '想不出来？' })).toHaveAttribute(
      'aria-expanded',
      'false',
    )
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
