import { useEffect } from 'react'

import { ModelNotConfiguredError } from '@/lib/api-errors'
import { ArtifactApiError, getUnitExplanation } from '@/lib/clients/artifacts'
import type { SourceState } from '@/lib/clients/study-threads'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { threadSourceBindingKey } from '@/lib/study-thread/thread-source-state'

export function useExplainerCache(
  threadId: string | undefined,
  checkModel = false,
  sourceState?: SourceState | null,
): void {
  const sourceKey = sourceState
    ? threadSourceBindingKey(threadId, sourceState)
    : (threadId ?? '')

  useEffect(() => {
    if (!threadId) return
    const controller = new AbortController()
    const readToken = paneContentStore.beginExplainerRead(threadId)

    async function readCached(id: string) {
      try {
        const result = await getUnitExplanation({ studyThreadId: id, checkModel }, controller.signal)
        if (!controller.signal.aborted) {
          paneContentStore.resolveExplainerRead(id, result ?? null, readToken)
        }
      } catch (error: unknown) {
        if (controller.signal.aborted) return
        if (checkModel && error instanceof ModelNotConfiguredError) {
          paneContentStore.resolveExplainerRead(id, error, readToken)
        } else if (checkModel && error instanceof ArtifactApiError && error.code === 'RESOURCE_NOT_FOUND') {
          paneContentStore.resolveExplainerRead(id, 'model-available', readToken)
        } else {
          paneContentStore.resolveExplainerRead(id, null, readToken)
        }
      }
    }

    const timer = window.setTimeout(() => void readCached(threadId), 0)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [threadId, checkModel, sourceKey])
}
