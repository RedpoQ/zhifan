import { useEffect } from 'react'

import { ModelNotConfiguredError } from '@/lib/api-errors'
import { ArtifactApiError, getUnitExplanation } from '@/lib/clients/artifacts'
import type { SourceState, StudyThreadBootstrap } from '@/lib/clients/study-threads'
import type { ModelUnavailableReason } from '@/lib/model-guidance'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { threadSourceBindingKey } from '@/lib/study-thread/thread-source-state'

function resolveExplainerFromBootstrap(
  threadId: string,
  bootstrap: StudyThreadBootstrap,
  checkModel: boolean,
  readToken: number,
): void {
  const explainer = bootstrap.explainer
  if (explainer.status === 'ready') {
    paneContentStore.resolveExplainerRead(threadId, explainer.response ?? null, readToken)
    return
  }
  if (explainer.status === 'missing') {
    paneContentStore.resolveExplainerRead(
      threadId,
      checkModel ? 'model-available' : null,
      readToken,
    )
    return
  }
  if (explainer.status === 'model_unavailable') {
    const error = new ModelNotConfiguredError(explainer.error.reason, explainer.error.message)
    paneContentStore.resolveExplainerRead(threadId, checkModel ? error : null, readToken)
    return
  }
  paneContentStore.resolveExplainerRead(threadId, null, readToken)
}

export function useExplainerCache(
  threadId: string | undefined,
  checkModel = false,
  sourceState?: SourceState | null,
  bootstrap?: StudyThreadBootstrap | null,
  modelCapabilityLoading = false,
  modelBlockedReason: ModelUnavailableReason | null = null,
): void {
  const sourceKey = sourceState
    ? threadSourceBindingKey(threadId, sourceState)
    : (threadId ?? '')
  const seeded = bootstrap && bootstrap.threadId === threadId ? bootstrap : null
  const modelReadyNow = !modelCapabilityLoading && modelBlockedReason === null
  const staleModelSeed =
    seeded?.explainer.status === 'model_unavailable' && modelReadyNow
  const usableSeed = seeded && !staleModelSeed ? seeded : null

  useEffect(() => {
    if (!threadId) return
    const controller = new AbortController()
    const readToken = paneContentStore.beginExplainerRead(threadId)

    if (usableSeed) {
      resolveExplainerFromBootstrap(threadId, usableSeed, checkModel, readToken)
      return () => {
        controller.abort()
      }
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
  }, [threadId, checkModel, sourceKey, usableSeed])
}
