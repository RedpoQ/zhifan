import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { OpenUIView } from './OpenUIView'
import { createOpenUIAdapter } from './openui-adapter'
import { OPENUI_ARTIFACT_SCHEMA_VERSION } from '@/lib/workspace/openui/artifact'
import { OPENUI_CATALOG_VERSION } from '@/lib/workspace/openui/catalog'
import type { OpenUISubmission } from '@/lib/workspace/openui/actions'
import type { OpenUIPracticeFeedback } from '@/lib/workspace/openui/feedback'
import type { ContentRef } from '@/lib/workspace/content-ref'

const INIT = { paneId: 'pane_1', tabId: 'tab_1' }

function artifactInput(revision: number) {
  return {
    artifactId: 'art_1',
    rendererKind: 'openui',
    schemaVersion: OPENUI_ARTIFACT_SCHEMA_VERSION,
    catalogVersion: OPENUI_CATALOG_VERSION,
    raw: '{"components":[]}',
    revision,
    title: `同图修改卡 r${revision}`,
    document: {
      components: [
        { id: 'slider', component: 'slider', props: { label: '参数', min: 0, max: 10, step: 1, value: 2 } },
        { id: 'hint', component: 'hint', props: { summary: '看提示', body: '这是提示' } },
        { id: 'short', component: 'shortAnswer', props: { prompt: '解释参数', maxLength: 100 } },
      ],
    },
  }
}

function readySnapshot(adapter: ReturnType<typeof createOpenUIAdapter>) {
  const snapshot = adapter.openui.getSnapshot()
  if (snapshot.status !== 'ready') throw new Error('expected ready snapshot')
  return snapshot
}

describe('A11 旧修订只读回看与过期事件隔离', () => {
  it('重开旧修订只读显示交互状态与正式作答历史', async () => {
    const resolveArtifact = vi.fn(async (_id: string, revision?: number) => artifactInput(revision ?? 2))
    const resolveSubmissions = vi.fn(async (_id: string, revision: number) => ({
      artifactId: 'art_1',
      revision,
      submissions: [
        {
          observationId: 'obs-old',
          componentId: 'short',
          body: '旧修订当时的正式作答',
          occurredAt: '2026-11-06T01:00:00+00:00',
          observedRevision: '1',
        },
        { observationId: 'bad-entry' },
      ],
    }))
    const onSubmit = vi.fn()
    const adapter = createOpenUIAdapter(INIT, { resolveArtifact, resolveSubmissions, onSubmit })
    adapter.restoreState?.({
      artifactRevision: 1,
      interactive: {
        artifactId: 'art_1',
        revision: 1,
        hintsOpen: { hint: true },
        sliderValues: { slider: 7 },
        selectedExamples: {},
        drafts: { short: '旧修订草稿' },
        selections: {},
        submissions: {},
      },
    })
    const content: ContentRef = { kind: 'openui', id: 'art_1', revision: 1 }
    render(
      <OpenUIView content={content} paneId={INIT.paneId} tabId={INIT.tabId} active adapter={adapter} />,
    )

    await adapter.load(content)
    await waitFor(() => expect(screen.getByTestId('openui-history-submission')).toBeInTheDocument())

    expect(resolveArtifact).toHaveBeenCalledWith('art_1', 1)
    expect(resolveSubmissions).toHaveBeenCalledWith('art_1', 1)
    expect(screen.getByTestId('openui-readonly-banner')).toHaveTextContent('修订 1')
    expect(screen.getByTestId('openui-history-submission')).toHaveTextContent('旧修订当时的正式作答')
    expect(screen.getByRole('slider', { name: '参数' })).toHaveValue('7')
    expect(screen.getByRole('slider', { name: '参数' })).toBeDisabled()
    expect(screen.getByText('这是提示')).toBeVisible()
    expect(screen.getByRole('textbox', { name: '解释参数' })).toHaveValue('旧修订草稿')
    expect(screen.getByRole('textbox', { name: '解释参数' })).toBeDisabled()
    expect(screen.getByRole('button', { name: '提交回答' })).toBeDisabled()

    act(() => {
      adapter.openui.dispatch({ type: 'set-slider', componentId: 'slider', value: 9, revision: 1 })
    })
    expect(readySnapshot(adapter).interactive.sliderValues.slider).toBe(7)
    expect(readySnapshot(adapter).ignoredInteractions).toBe(1)
    expect(readySnapshot(adapter).lastIgnoredReason).toBe('read-only')
    expect(screen.getByTestId('openui-ignored-events')).toHaveTextContent('旧修订只读')
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('当前修订拖动不提交，旧修订事件被拒绝且可观测', async () => {
    const resolveArtifact = vi.fn(async (_id: string, revision?: number) => artifactInput(revision ?? 2))
    const resolveSubmissions = vi.fn()
    const onSubmit = vi.fn<(submission: OpenUISubmission) => Promise<void>>(async () => undefined)
    const adapter = createOpenUIAdapter(INIT, { resolveArtifact, resolveSubmissions, onSubmit })
    const content: ContentRef = { kind: 'openui', id: 'art_1' }
    render(
      <OpenUIView content={content} paneId={INIT.paneId} tabId={INIT.tabId} active adapter={adapter} />,
    )
    await adapter.load(content)
    expect(resolveArtifact).toHaveBeenCalledWith('art_1', undefined)
    expect(resolveSubmissions).not.toHaveBeenCalled()
    expect(readySnapshot(adapter).readOnly).toBe(false)

    act(() => {
      adapter.openui.dispatch({
        type: 'set-slider',
        componentId: 'slider',
        value: 9,
        artifactId: 'art_1',
        revision: 1,
      })
    })
    expect(readySnapshot(adapter).interactive.sliderValues).toEqual({})
    expect(readySnapshot(adapter).ignoredInteractions).toBe(1)
    expect(readySnapshot(adapter).lastIgnoredReason).toBe('stale-revision')
    expect(screen.getByTestId('openui-ignored-events')).toHaveTextContent('来自旧修订')

    fireEvent.change(screen.getByRole('slider', { name: '参数' }), { target: { value: '6' } })
    expect(readySnapshot(adapter).interactive.sliderValues.slider).toBe(6)
    expect(readySnapshot(adapter).interactive.submissions).toEqual({})
    expect(onSubmit).not.toHaveBeenCalled()

    fireEvent.change(screen.getByRole('textbox', { name: '解释参数' }), {
      target: { value: '新修订的正式回答' },
    })
    fireEvent.click(screen.getByRole('button', { name: '提交回答' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      artifactId: 'art_1',
      revision: 2,
      componentId: 'short',
    })
  })

  it('真实 UI 动作携带工件与修订，旧修订动作到达新修订被拒', async () => {
    let currentRevision = 1
    const resolveArtifact = vi.fn(async () => artifactInput(currentRevision))
    const adapter = createOpenUIAdapter(INIT, { resolveArtifact })
    const dispatch = vi.spyOn(adapter.openui, 'dispatch')
    const content: ContentRef = { kind: 'openui', id: 'art_1' }
    render(
      <OpenUIView content={content} paneId={INIT.paneId} tabId={INIT.tabId} active adapter={adapter} />,
    )
    await adapter.load(content)
    expect(readySnapshot(adapter).artifact.revision).toBe(1)

    fireEvent.change(screen.getByRole('slider', { name: '参数' }), { target: { value: '6' } })
    expect(readySnapshot(adapter).interactive.sliderValues.slider).toBe(6)
    const oldAction = dispatch.mock.calls[0][0]
    expect(oldAction).toMatchObject({
      type: 'set-slider',
      componentId: 'slider',
      artifactId: 'art_1',
      revision: 1,
    })

    currentRevision = 2
    await adapter.load(content)
    expect(readySnapshot(adapter).artifact.revision).toBe(2)
    act(() => {
      adapter.openui.dispatch(oldAction)
    })
    expect(readySnapshot(adapter).interactive.sliderValues).toEqual({})
    expect(readySnapshot(adapter).ignoredInteractions).toBe(1)
    expect(readySnapshot(adapter).lastIgnoredReason).toBe('stale-revision')

    fireEvent.change(screen.getByRole('slider', { name: '参数' }), { target: { value: '4' } })
    expect(readySnapshot(adapter).interactive.sliderValues.slider).toBe(4)
    expect(dispatch.mock.calls.at(-1)?.[0]).toMatchObject({
      artifactId: 'art_1',
      revision: 2,
    })
  })

  it('旧修订提交回调晚到时不污染新修订反馈', async () => {
    let currentRevision = 1
    const resolveArtifact = vi.fn(async () => artifactInput(currentRevision))
    let settle: (value: OpenUIPracticeFeedback) => void = () => undefined
    const feedback: OpenUIPracticeFeedback = {
      observationId: 'obs-old',
      judgement: {
        source: 'not_judged',
        result: 'unknown',
        attemptId: null,
        weaknessItemId: null,
        missingPoints: [],
        errorReason: '',
        reason: null,
      },
      blindSpot: null,
      review: null,
      notes: [],
      reviewPolicy: 'scheduled',
    }
    const onSubmit = vi.fn(
      () =>
        new Promise<OpenUIPracticeFeedback>((resolve) => {
          settle = resolve
        }),
    )
    const adapter = createOpenUIAdapter(INIT, { resolveArtifact, onSubmit })
    const content: ContentRef = { kind: 'openui', id: 'art_1' }
    render(
      <OpenUIView content={content} paneId={INIT.paneId} tabId={INIT.tabId} active adapter={adapter} />,
    )
    await adapter.load(content)

    fireEvent.change(screen.getByRole('textbox', { name: '解释参数' }), {
      target: { value: '旧修订作答' },
    })
    fireEvent.click(screen.getByRole('button', { name: '提交回答' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))

    currentRevision = 2
    await adapter.load(content)
    expect(readySnapshot(adapter).artifact.revision).toBe(2)

    await act(async () => {
      settle(feedback)
      await Promise.resolve()
    })
    expect(readySnapshot(adapter).submitFeedback).toBeNull()
    expect(screen.queryByTestId('openui-practice-feedback')).not.toBeInTheDocument()
    expect(screen.getByText('同图修改卡 r2')).toBeInTheDocument()
  })

  it('历史读取失败不回滚也不阻断当前只读内容', async () => {
    const adapter = createOpenUIAdapter(INIT, {
      resolveArtifact: async (_id, revision) => artifactInput(revision ?? 1),
      resolveSubmissions: async () => ({ submissions: 'broken' }),
    })
    const content: ContentRef = { kind: 'openui', id: 'art_1', revision: 1 }
    render(
      <OpenUIView content={content} paneId={INIT.paneId} tabId={INIT.tabId} active adapter={adapter} />,
    )
    await adapter.load(content)
    expect(await screen.findByTestId('openui-history-error')).toHaveTextContent('历史作答格式无法读取')
    expect(screen.getByRole('slider', { name: '参数' })).toBeInTheDocument()
  })
})
