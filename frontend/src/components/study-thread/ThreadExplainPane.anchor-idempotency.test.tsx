import { act, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ThreadExplainPane } from '@/components/study-thread/ThreadExplainPane'
import { ArtifactApiError, getArtifact, getUnitExplanation } from '@/lib/clients/artifacts'
import { useExplainerCache } from '@/lib/study-thread/use-explainer-cache'
import { listConversationArtifacts } from '@/lib/clients/agent'
import type { StudyThread } from '@/lib/clients/study-threads'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'

/**
 * 中央只有一颗锚点（#217）。
 *
 * 右栏入口重复点同一份工件时，中央必须还是同一个视图：不多出第二张卡、也不
 * 重新读一次工件。这条单独成文件是因为它同时关掉两件事——`threadWorkbenchBridge`
 * 按线程只存一颗锚点指针，`ThreadExplainPane` 按工件 ID 分派渲染器；两者任一
 * 退化成「每点一次加一个视图」，这里都会红。
 */

vi.mock('@/components/study-thread/ThreadOpenUICard', () => ({
  ThreadOpenUICard: ({ artifactId }: { artifactId: string }) => (
    <div data-testid="thread-openui-card" data-artifact-id={artifactId} />
  ),
}))

vi.mock('@/lib/clients/artifacts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/artifacts')>()
  return { ...actual, getUnitExplanation: vi.fn(), getArtifact: vi.fn() }
})

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return { ...actual, listConversationArtifacts: vi.fn() }
})

const getExplanationMock = vi.mocked(getUnitExplanation)
const getArtifactMock = vi.mocked(getArtifact)
const listArtifactsMock = vi.mocked(listConversationArtifacts)

const THREAD_ID = 'thread-anchor-1'
const THREAD: StudyThread = {
  id: THREAD_ID,
  title: '二级页表',
  problemStatement: '说明两级页表的地址翻译',
  checkpointSummary: null,
  nextAction: null,
  revision: 1,
  sourceRef: null,
  noteId: null,
  conversationId: 'conv-anchor',
  reviewSessionId: null,
  objectiveVersionId: null,
  createdAt: '2026-12-05T00:00:00Z',
  updatedAt: '2026-12-05T00:00:00Z',
}

function PaneHarness() {
  useExplainerCache(THREAD.id)
  return (
    <ThreadExplainPane
      sourceOpen={false}
      onSourceOpenChange={vi.fn()}
      thread={THREAD}
      sourceState={{ status: 'none', source: null, detail: null }}
      onBindSource={vi.fn().mockResolvedValue(undefined)}
      onAppendToNote={vi.fn()}
    />
  )
}

function renderPane() {
  return render(<MemoryRouter><PaneHarness /></MemoryRouter>)
}

beforeEach(() => {
  paneContentStore.resetForTests()
  threadWorkbenchBridge.resetForTests()
  getExplanationMock.mockReset()
  getArtifactMock.mockReset()
  listArtifactsMock.mockReset()
  listArtifactsMock.mockResolvedValue([])
})

describe('中央锚点幂等（#217）', () => {
  it('同一份工件重复定位时不新建第二个视图，也不重读工件', async () => {
    // 本节还没有缓存讲解：这条只关心锚点，不关心讲解内容。
    getExplanationMock.mockRejectedValue(
      new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404),
    )
    getArtifactMock.mockResolvedValue({
      artifactId: 'art-card',
      kind: 'openui',
      title: '二级页表对比',
      rendererKind: 'openui',
      schemaVersion: 1,
      catalogVersion: 1,
      raw: '',
      document: { kind: 'openui', nodes: [] },
      sources: [],
      ephemeral: false,
      revision: 1,
      runId: null,
      createdAt: '2026-12-05T00:00:00Z',
      updatedAt: '2026-12-05T00:00:00Z',
    })
    threadWorkbenchBridge.openArtifact(THREAD_ID, 'art-card')

    renderPane()

    const card = await screen.findByTestId('thread-openui-card')
    expect(card).toHaveAttribute('data-artifact-id', 'art-card')
    const readsAfterFirstOpen = getArtifactMock.mock.calls.length

    // 右栏入口再点两次同一份：写进去的还是同一个工件 ID。
    act(() => {
      threadWorkbenchBridge.openArtifact(THREAD_ID, 'art-card')
    })
    act(() => {
      threadWorkbenchBridge.openArtifact(THREAD_ID, 'art-card')
    })

    expect(screen.getAllByTestId('thread-openui-card')).toHaveLength(1)
    expect(screen.getByTestId('thread-openui-card')).toHaveAttribute('data-artifact-id', 'art-card')
    expect(getArtifactMock.mock.calls.length).toBe(readsAfterFirstOpen)

    // 反向对照：锚点真的换成另一份时，中央确实跟着换——但始终只有一张卡。
    act(() => {
      threadWorkbenchBridge.openArtifact(THREAD_ID, 'art-second')
    })
    expect(await screen.findByTestId('thread-openui-card')).toHaveAttribute(
      'data-artifact-id',
      'art-second',
    )
    expect(screen.getAllByTestId('thread-openui-card')).toHaveLength(1)
  })
})
