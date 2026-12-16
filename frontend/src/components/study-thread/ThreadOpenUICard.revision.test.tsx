import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ThreadOpenUICard } from './ThreadOpenUICard'
import { OPENUI_ARTIFACT_SCHEMA_VERSION } from '@/lib/workspace/openui/artifact'
import { OPENUI_CATALOG_VERSION } from '@/lib/workspace/openui/catalog'
import type { OpenUISubmission } from '@/lib/workspace/openui/actions'
import { openUIHistoryStateKey } from '@/lib/workspace/openui/state'
import { createWorkspaceStore } from '@/lib/workspace/workspace-store'

const hostMocks = vi.hoisted(() => ({
  resolveArtifact: vi.fn<(artifactId: string, revision?: number) => Promise<unknown>>(),
  resolveSubmissions: vi.fn<(artifactId: string, revision: number) => Promise<unknown>>(),
  onSubmit: vi.fn<(submission: OpenUISubmission) => Promise<unknown>>(),
}))

vi.mock('@/components/layout/openui-host', () => ({
  resolveArtifact: (artifactId: string, revision?: number) =>
    hostMocks.resolveArtifact(artifactId, revision),
  resolveSubmissions: (artifactId: string, revision: number) =>
    hostMocks.resolveSubmissions(artifactId, revision),
  onSubmit: (submission: OpenUISubmission) => hostMocks.onSubmit(submission),
}))

function card(revision: number) {
  return {
    artifactId: 'art_slider_1',
    rendererKind: 'openui',
    schemaVersion: OPENUI_ARTIFACT_SCHEMA_VERSION,
    catalogVersion: OPENUI_CATALOG_VERSION,
    raw: '{"components":[]}',
    revision,
    title: `同图修改卡 r${revision}`,
    document: {
      components: [
        {
          id: 'slider',
          component: 'slider',
          props: { label: '基础患病率', min: 0, max: 100, step: 5, value: revision === 1 ? 10 : 20 },
        },
        {
          id: 'q1',
          component: 'shortAnswer',
          props: { prompt: '说明这个参数', maxLength: 100 },
        },
      ],
    },
  }
}

afterEach(() => {
  vi.clearAllMocks()
})

describe('A11 同图修改与旧修订只读回看', () => {
  it('当前修订交互后旧修订重开为只读状态，并显示当时的正式作答', async () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_revisions' })
    let currentRevision = 1
    hostMocks.resolveArtifact.mockImplementation(async (_id, revision) =>
      card(revision ?? currentRevision),
    )

    const current = render(
      <ThreadOpenUICard
        threadId="thread-a"
        artifactId="art_slider_1"
        store={store}
        onSchedulePersist={vi.fn()}
        onFlushPersist={vi.fn()}
      />,
    )
    const slider = await screen.findByRole('slider', { name: '基础患病率' })
    expect(slider).toHaveValue('10')
    fireEvent.change(slider, { target: { value: '35' } })
    fireEvent.change(screen.getByRole('textbox', { name: '说明这个参数' }), {
      target: { value: '第一版草稿' },
    })
    expect(hostMocks.onSubmit).not.toHaveBeenCalled()
    current.unmount()

    vi.clearAllMocks()
    currentRevision = 2
    hostMocks.resolveArtifact.mockImplementation(async (_id, revision) =>
      card(revision ?? currentRevision),
    )
    hostMocks.resolveSubmissions.mockResolvedValue({
      artifactId: 'art_slider_1',
      revision: 1,
      submissions: [
        {
          observationId: 'obs-r1',
          componentId: 'q1',
          body: '第一版的正式作答',
          observedRevision: '1',
        },
      ],
    })

    const reopened = render(
      <ThreadOpenUICard
        threadId="thread-a"
        artifactId="art_slider_1"
        revision={1}
        store={store}
        onSchedulePersist={vi.fn()}
        onFlushPersist={vi.fn()}
      />,
    )
    expect(await screen.findByTestId('openui-readonly-banner')).toHaveTextContent('修订 1')
    expect(await screen.findByTestId('openui-history-submission')).toHaveTextContent('第一版的正式作答')
    expect(hostMocks.resolveArtifact).toHaveBeenCalledWith('art_slider_1', 1)
    expect(hostMocks.resolveSubmissions).toHaveBeenCalledWith('art_slider_1', 1)
    expect(screen.getByRole('slider', { name: '基础患病率' })).toHaveValue('35')
    expect(screen.getByRole('slider', { name: '基础患病率' })).toBeDisabled()
    expect(screen.getByRole('textbox', { name: '说明这个参数' })).toHaveValue('第一版草稿')
    expect(screen.getByRole('textbox', { name: '说明这个参数' })).toBeDisabled()
    expect(screen.getByRole('button', { name: '提交回答' })).toBeDisabled()
    expect(hostMocks.onSubmit).not.toHaveBeenCalled()
    reopened.unmount()
  })

  it('当前卡片的拖动与草稿写入按修订的本地历史键，不触发提交', async () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_revisions_local' })
    hostMocks.resolveArtifact.mockImplementation(async (_id, revision) =>
      card(revision ?? 2),
    )
    const view = render(
      <ThreadOpenUICard
        threadId="thread-a"
        artifactId="art_slider_1"
        store={store}
        onSchedulePersist={vi.fn()}
        onFlushPersist={vi.fn()}
      />,
    )

    const slider = await screen.findByRole('slider', { name: '基础患病率' })
    expect(slider).toHaveValue('20')
    fireEvent.change(slider, { target: { value: '65' } })
    fireEvent.change(screen.getByRole('textbox', { name: '说明这个参数' }), {
      target: { value: '本地草稿' },
    })
    expect(hostMocks.onSubmit).not.toHaveBeenCalled()

    await waitFor(() => {
      const archived = store.getViewState(
        openUIHistoryStateKey('thread:thread-a', 'art_slider_1', 2),
      ) as {
        interactive?: { sliderValues?: Record<string, number>; drafts?: Record<string, string> }
      } | undefined
      expect(archived?.interactive?.sliderValues?.slider).toBe(65)
      expect(archived?.interactive?.drafts?.q1).toBe('本地草稿')
    })
    view.unmount()
  })
})
