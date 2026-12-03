import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ThreadOpenUICard } from './ThreadOpenUICard'
import { OPENUI_ARTIFACT_SCHEMA_VERSION } from '@/lib/workspace/openui/artifact'
import { OPENUI_CATALOG_VERSION } from '@/lib/workspace/openui/catalog'
import type { OpenUISubmission } from '@/lib/workspace/openui/actions'
import { createMemorySnapshotPort } from '@/lib/workspace/workspace-snapshot'
import { createWorkspacePersistence } from '@/lib/workspace/workspace-persistence'
import { createWorkspaceStore, viewStateKey } from '@/lib/workspace/workspace-store'

const hostMocks = vi.hoisted(() => ({
  resolveArtifact: vi.fn<(artifactId: string) => Promise<unknown>>(),
  onSubmit: vi.fn<(submission: OpenUISubmission) => Promise<unknown>>(),
}))

vi.mock('@/components/layout/openui-host', () => ({
  resolveArtifact: (artifactId: string) => hostMocks.resolveArtifact(artifactId),
  onSubmit: (submission: OpenUISubmission) => hostMocks.onSubmit(submission),
}))

function buildInteractiveCard(revision = 3) {
  return {
    artifactId: 'art_slider_1',
    rendererKind: 'openui',
    schemaVersion: OPENUI_ARTIFACT_SCHEMA_VERSION,
    catalogVersion: OPENUI_CATALOG_VERSION,
    raw: '{"components":[]}',
    revision,
    title: '基率与误报滑杆卡',
    document: {
      components: [
        {
          id: 'base-rate',
          component: 'slider',
          props: { label: '基础患病率', min: 0, max: 100, step: 5, value: 10 },
        },
        {
          id: 'hint-1',
          component: 'hint',
          props: { summary: '提示', body: '先算总人数里的真阳性数量。' },
        },
        {
          id: 'choice-1',
          component: 'choice',
          props: { prompt: '阳性结果中真阳性大约占多少？', options: ['不到一成', '九成以上'] },
        },
      ],
    },
  }
}

const SAMPLE_FEEDBACK = {
  judgement: {
    result: 'wrong',
    source: 'app_judged',
    attemptId: 'att-openui-1',
    weaknessItemId: 'wk-1',
    missingPoints: [],
    errorReason: '忽略了假阳性基准',
    reason: null,
  },
  blindSpot: {
    kind: 'wrong_answer',
    recorded: true,
    weaknessItemId: 'wk-1',
    missingPoint: '先看分母再算后验概率',
    errorReason: '忽略了假阳性基准',
  },
  review: null,
  notes: [],
}

afterEach(() => {
  vi.clearAllMocks()
})

describe('ThreadOpenUICard 状态恢复与线程隔离 (#357)', () => {
  it('两个线程分别操作同一 artifact，切回后各自恢复且互不串写', async () => {
    hostMocks.resolveArtifact.mockResolvedValue(buildInteractiveCard(3))
    const store = createWorkspaceStore({ workspaceId: 'ws_threads' })

    const first = render(
      <ThreadOpenUICard
        threadId="thread-a"
        artifactId="art_slider_1"
        store={store}
        onSchedulePersist={vi.fn()}
        onFlushPersist={vi.fn()}
      />,
    )
    const sliderA = await screen.findByRole('slider', { name: '基础患病率' })
    fireEvent.change(sliderA, { target: { value: '75' } })
    expect(sliderA).toHaveValue('75')
    first.unmount()

    const second = render(
      <ThreadOpenUICard
        threadId="thread-b"
        artifactId="art_slider_1"
        store={store}
        onSchedulePersist={vi.fn()}
        onFlushPersist={vi.fn()}
      />,
    )
    const sliderB = await screen.findByRole('slider', { name: '基础患病率' })
    expect(sliderB).toHaveValue('10')
    fireEvent.change(sliderB, { target: { value: '25' } })
    expect(sliderB).toHaveValue('25')
    second.unmount()

    const reopenA = render(
      <ThreadOpenUICard
        threadId="thread-a"
        artifactId="art_slider_1"
        store={store}
        onSchedulePersist={vi.fn()}
        onFlushPersist={vi.fn()}
      />,
    )
    expect(await screen.findByRole('slider', { name: '基础患病率' })).toHaveValue('75')
    reopenA.unmount()

    render(
      <ThreadOpenUICard
        threadId="thread-b"
        artifactId="art_slider_1"
        store={store}
        onSchedulePersist={vi.fn()}
        onFlushPersist={vi.fn()}
      />,
    )
    expect(await screen.findByRole('slider', { name: '基础患病率' })).toHaveValue('25')
  })

  it('恢复已提交回执与交互状态，且再次点击不产生第二次提交，跨重启可从快照还原', async () => {
    hostMocks.resolveArtifact.mockResolvedValue(buildInteractiveCard(3))
    hostMocks.onSubmit.mockResolvedValue(SAMPLE_FEEDBACK)

    const port = createMemorySnapshotPort()
    const store = createWorkspaceStore({ workspaceId: 'ws_restart' })
    const persistence = createWorkspacePersistence({ port, store, debounceMs: 50 })
    await persistence.start()

    const first = render(
      <ThreadOpenUICard
        threadId="thread-restart"
        artifactId="art_slider_1"
        store={store}
        onSchedulePersist={() => persistence.scheduleSave()}
        onFlushPersist={() => persistence.flush()}
      />,
    )

    fireEvent.change(await screen.findByRole('slider', { name: '基础患病率' }), {
      target: { value: '60' },
    })
    fireEvent.click(screen.getByRole('button', { name: '提示' }))
    fireEvent.click(screen.getByRole('radio', { name: '九成以上' }))
    fireEvent.click(screen.getByRole('button', { name: '提交选择' }))

    expect(await screen.findByTestId('openui-practice-feedback')).toHaveTextContent(
      '先看分母再算后验概率',
    )
    await waitFor(() => {
      expect(persistence.getStatus().status).toBe('saved')
      expect(port.currentRevision()).toBeGreaterThanOrEqual(2)
    })
    expect(port.current()).toMatchObject({
      viewStates: {
        'thread:thread-restart::openui-art_slider_1': {
          submitFeedback: { componentId: 'choice-1' },
        },
      },
    })
    expect(hostMocks.onSubmit).toHaveBeenCalledTimes(1)
    first.unmount()

    // 模拟应用完全重启：全新 store + persistence，且先挂载卡片再异步 start() 恢复快照。
    const restartedStore = createWorkspaceStore({ workspaceId: 'ws_restart' })
    const restartedPersistence = createWorkspacePersistence({ port, store: restartedStore, debounceMs: 50 })

    render(
      <ThreadOpenUICard
        threadId="thread-restart"
        artifactId="art_slider_1"
        store={restartedStore}
        onSchedulePersist={() => restartedPersistence.scheduleSave()}
        onFlushPersist={() => restartedPersistence.flush()}
      />,
    )

    expect(await screen.findByRole('slider', { name: '基础患病率' })).toHaveValue('10')

    await restartedPersistence.start()

    await waitFor(() => {
      expect(screen.getByRole('slider', { name: '基础患病率' })).toHaveValue('60')
    })
    expect(screen.getByRole('button', { name: '提示' })).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByTestId('openui-submitted')).toBeInTheDocument()
    expect(screen.getByTestId('openui-practice-feedback')).toHaveTextContent(
      '先看分母再算后验概率',
    )
    const submitAfterRestart = screen.getByRole('button', { name: '提交选择' })
    expect(submitAfterRestart).toBeDisabled()
    fireEvent.click(submitAfterRestart)
    expect(hostMocks.onSubmit).toHaveBeenCalledTimes(1)
  })

  it('artifact revision 变化后使旧交互状态和旧回执失效', async () => {
    hostMocks.resolveArtifact.mockResolvedValueOnce(buildInteractiveCard(3))
    hostMocks.onSubmit.mockResolvedValueOnce(SAMPLE_FEEDBACK)

    const store = createWorkspaceStore({ workspaceId: 'ws_rev' })
    const first = render(
      <ThreadOpenUICard
        threadId="thread-rev"
        artifactId="art_slider_1"
        store={store}
        onSchedulePersist={vi.fn()}
        onFlushPersist={vi.fn()}
      />,
    )
    fireEvent.change(await screen.findByRole('slider', { name: '基础患病率' }), {
      target: { value: '85' },
    })
    fireEvent.click(screen.getByRole('radio', { name: '九成以上' }))
    fireEvent.click(screen.getByRole('button', { name: '提交选择' }))
    await screen.findByTestId('openui-practice-feedback')
    first.unmount()

    hostMocks.resolveArtifact.mockResolvedValueOnce(buildInteractiveCard(4))
    render(
      <ThreadOpenUICard
        threadId="thread-rev"
        artifactId="art_slider_1"
        store={store}
        onSchedulePersist={vi.fn()}
        onFlushPersist={vi.fn()}
      />,
    )

    expect(await screen.findByRole('slider', { name: '基础患病率' })).toHaveValue('10')
    expect(screen.queryByTestId('openui-practice-feedback')).not.toBeInTheDocument()
    expect(screen.getByText(/内容已更新，旧的交互状态已失效/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '提交选择' })).toBeDisabled()
  })

  it('artifact 仍在 loading 时卸载不会覆写 store 中已保存的状态', () => {
    hostMocks.resolveArtifact.mockReturnValue(new Promise(() => {}))

    const store = createWorkspaceStore({ workspaceId: 'ws_loading' })
    const key = viewStateKey('thread:thread-loading', 'openui-art_slider_1')
    const preserved = {
      artifactRevision: 3,
      interactive: {
        artifactId: 'art_slider_1',
        revision: 3,
        hintsOpen: {},
        sliderValues: { 'base-rate': 55 },
        selectedExamples: {},
        drafts: {},
        selections: {},
        submissions: {},
      },
    }
    store.setViewState(key, preserved)

    const onSchedulePersist = vi.fn()
    const view = render(
      <ThreadOpenUICard
        threadId="thread-loading"
        artifactId="art_slider_1"
        store={store}
        onSchedulePersist={onSchedulePersist}
        onFlushPersist={vi.fn()}
      />,
    )
    view.unmount()

    expect(store.getViewState(key)).toEqual(preserved)
    expect(onSchedulePersist).not.toHaveBeenCalled()
  })
})
