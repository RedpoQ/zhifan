import { useEffect, useRef } from 'react'

import { ModelNotConfiguredError } from '@/lib/api-errors'
import { ArtifactApiError, getUnitExplanation } from '@/lib/clients/artifacts'
import type { SourceState } from '@/lib/clients/study-threads'
import { takeExplainerMiss } from '@/lib/clients/thread-read-seed'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { threadSourceBindingKey } from '@/lib/study-thread/thread-source-state'

export function useExplainerCache(
  threadId: string | undefined,
  checkModel = false,
  sourceState?: SourceState | null,
  capabilityLoading = false,
): void {
  const applyMiss = useRef<(() => void) | null>(null)
  const sourceKey = sourceState
    ? threadSourceBindingKey(threadId, sourceState)
    : (threadId ?? '')

  useEffect(() => {
    if (!threadId) return
    const controller = new AbortController()
    const readToken = paneContentStore.beginExplainerRead(threadId)
    const miss = checkModel ? takeExplainerMiss(threadId, sourceKey) : null
    if (miss) {
      const result = miss.status === 'missing'
        ? 'model-available'
        : new ModelNotConfiguredError(miss.reason, miss.message)
      applyMiss.current = () => paneContentStore.resolveExplainerRead(threadId, result, readToken)
      if (!capabilityLoading) {
        applyMiss.current()
        applyMiss.current = null
      }
      return () => { applyMiss.current = null }
    }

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

  // Readiness clears the previous model failure. Apply this navigation's verdict afterwards.
  useEffect(() => {
    if (capabilityLoading || !applyMiss.current) return
    applyMiss.current()
    applyMiss.current = null
  }, [capabilityLoading, threadId, checkModel, sourceKey])
}
