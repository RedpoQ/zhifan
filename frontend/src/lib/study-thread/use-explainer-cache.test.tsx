import { render, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ArtifactApiError, getUnitExplanation } from '@/lib/clients/artifacts'
import type { SourceState, StudyThreadBootstrap } from '@/lib/clients/study-threads'
import type { ModelUnavailableReason } from '@/lib/model-guidance'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { useExplainerCache } from './use-explainer-cache'

vi.mock('@/lib/clients/artifacts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/artifacts')>()
  return { ...actual, getUnitExplanation: vi.fn() }
})

const getExplanationMock = vi.mocked(getUnitExplanation)

function Probe({
  threadId,
  sourceState,
  bootstrap = null,
  modelLoading = false,
  modelBlockedReason = null,
}: {
  threadId: string
  sourceState: SourceState
  bootstrap?: StudyThreadBootstrap | null
  modelLoading?: boolean
  modelBlockedReason?: ModelUnavailableReason | null
}) {
  useExplainerCache(threadId, true, sourceState, bootstrap, modelLoading, modelBlockedReason)
  return null
}

beforeEach(() => {
  vi.resetAllMocks()
  paneContentStore.resetForTests()
  getExplanationMock.mockRejectedValue(new Error('not found'))
})

describe('useExplainerCache binding identity dependency', () => {
  it('re-reads explainer cache when source binding identity changes for the same threadId', async () => {
    const unbound: SourceState = { status: 'none', source: null, detail: null }
    const boundRev1: SourceState = {
      status: 'ready',
      source: { documentId: 'doc-1', learningUnitId: 'unit-1', contentRevisionId: 'rev-1' },
      detail: null,
    }
    const boundRev2: SourceState = {
      status: 'ready',
      source: { documentId: 'doc-1', learningUnitId: 'unit-1', contentRevisionId: 'rev-2' },
      detail: null,
    }

    const { rerender } = render(<Probe threadId="thread-1" sourceState={unbound} />)
    await waitFor(() => expect(getExplanationMock).toHaveBeenCalledTimes(1))

    rerender(<Probe threadId="thread-1" sourceState={boundRev1} />)
    await waitFor(() => expect(getExplanationMock).toHaveBeenCalledTimes(2))

    rerender(<Probe threadId="thread-1" sourceState={boundRev2} />)
    await waitFor(() => expect(getExplanationMock).toHaveBeenCalledTimes(3))
  })

  it('drops an in-flight old explainer read that resolves after resetExplainerForSourceChange (#1061)', async () => {
    const unbound: SourceState = { status: 'none', source: null, detail: null }
    let resolveStale!: (value: Awaited<ReturnType<typeof getUnitExplanation>>) => void
    getExplanationMock.mockImplementationOnce(
      () => new Promise((resolve) => {
        resolveStale = resolve
      }),
    )

    render(<Probe threadId="thread-race" sourceState={unbound} />)
    await waitFor(() => expect(getExplanationMock).toHaveBeenCalledTimes(1))

    paneContentStore.resetExplainerForSourceChange('thread-race')
    resolveStale({
      status: 'generated',
      artifact: { artifactId: 'old-art', revision: 1, title: '旧讲解' },
    } as Awaited<ReturnType<typeof getUnitExplanation>>)

    await Promise.resolve()
    await new Promise((resolve) => window.setTimeout(resolve, 10))
    expect(paneContentStore.read('thread-race').explain.explainer).toBeNull()
    expect(paneContentStore.read('thread-race').explain.phase).toBe('idle')
  })

  it('recovers from a bootstrap model_unavailable seed after configuration becomes available', async () => {
    const unbound: SourceState = { status: 'none', source: null, detail: null }
    const bootstrap = {
      threadId: 'thread-config-change',
      explainer: {
        status: 'model_unavailable',
        modelAvailable: false,
        error: {
          code: 'MODEL_NOT_CONFIGURED',
          reason: 'no_profile',
          message: '还没有可用的模型。',
          settingsPath: '/settings?tab=settings-learning',
        },
      },
    } as unknown as StudyThreadBootstrap

    const { rerender } = render(
      <Probe
        threadId="thread-config-change"
        sourceState={unbound}
        bootstrap={bootstrap}
        modelLoading
      />,
    )
    await waitFor(() => expect(getExplanationMock).not.toHaveBeenCalled())
    expect(paneContentStore.read('thread-config-change').explain.failure).toEqual({
      kind: 'model',
      reason: 'no_profile',
      retry: null,
    })

    rerender(
      <Probe
        threadId="thread-config-change"
        sourceState={unbound}
        bootstrap={bootstrap}
        modelLoading={false}
        modelBlockedReason="no_profile"
      />,
    )
    await Promise.resolve()
    expect(getExplanationMock).not.toHaveBeenCalled()

    getExplanationMock.mockRejectedValueOnce(
      new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404),
    )
    rerender(
      <Probe
        threadId="thread-config-change"
        sourceState={unbound}
        bootstrap={bootstrap}
        modelLoading={false}
        modelBlockedReason={null}
      />,
    )
    await waitFor(() => expect(getExplanationMock).toHaveBeenCalledTimes(1))
    await waitFor(() => {
      const explain = paneContentStore.read('thread-config-change').explain
      expect(explain.phase).toBe('idle')
      expect(explain.failure).toBeNull()
    })
  })
})
