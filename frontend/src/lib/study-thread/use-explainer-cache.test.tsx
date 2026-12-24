import { render, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getUnitExplanation } from '@/lib/clients/artifacts'
import type { SourceState } from '@/lib/clients/study-threads'
import {
  bindEntryReadScope,
  resetThreadReadSeedsForTests,
  seedExplainerMiss,
} from '@/lib/clients/thread-read-seed'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { useExplainerCache } from './use-explainer-cache'

vi.mock('@/lib/clients/artifacts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/artifacts')>()
  return { ...actual, getUnitExplanation: vi.fn() }
})

const getExplanationMock = vi.mocked(getUnitExplanation)

function Probe({ threadId, sourceState }: { threadId: string; sourceState: SourceState }) {
  useExplainerCache(threadId, true, sourceState)
  return null
}

beforeEach(() => {
  vi.resetAllMocks()
  paneContentStore.resetForTests()
  resetThreadReadSeedsForTests()
  getExplanationMock.mockRejectedValue(new Error('not found'))
})

describe('useExplainerCache binding identity dependency', () => {
  it('applies a bootstrap miss immediately when readiness is already settled', async () => {
    const sourceState: SourceState = {
      status: 'ready',
      source: { documentId: 'doc-1', learningUnitId: 'unit-1', contentRevisionId: 'rev-1' },
      detail: null,
    }
    bindEntryReadScope({
      threadId: 'thread-1',
      threadLimit: 20,
      deferUntilPaint: true,
      ensureExtras: async () => ({}) as never,
    })
    seedExplainerMiss(
      {
        threadId: 'thread-1',
        threadRevision: 1,
        bundle: {
          thread: { id: 'thread-1', revision: 1 },
          sourceState,
          explainerGeneration: null,
        },
      } as never,
      {
        status: 'model_unavailable',
        error: { code: 'MODEL_NOT_CONFIGURED', reason: 'no_profile', message: '还没有可用的模型' },
      },
    )

    render(<Probe threadId="thread-1" sourceState={sourceState} />)

    await waitFor(() => {
      expect(paneContentStore.read('thread-1').explain.failure).toMatchObject({
        kind: 'model',
        reason: 'no_profile',
      })
    })
    expect(getExplanationMock).not.toHaveBeenCalled()
  })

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
})
