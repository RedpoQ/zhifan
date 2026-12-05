import { useCallback, useEffect, useState } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'
import {
  ReadingBlocks,
  ReadingErrorAlert,
  ReadingNav,
  ReadingSkeleton,
  ReadingSourcePanel,
  ReadingUnlocatableAlert,
} from '@/components/reading'
import { getLearningUnitReading } from '@/lib/api'
import type { ReadingResponse } from '@/lib/api-types'

export function ReadingPage() {
  const { documentId, unitId } = useParams()
  const [params] = useSearchParams()
  const chunkId = params.get('chunkId')

  const [loaded, setReading] = useState<ReadingResponse | null>(null)
  const reading =
    loaded?.documentId === documentId && loaded?.learningUnitId === unitId ? loaded : null

  const [failure, setError] = useState<{
    documentId: string
    unitId: string
    message: string
  } | null>(null)
  const error =
    failure && failure.documentId === documentId && failure.unitId === unitId
      ? failure.message
      : ''

  const fetchReading = useCallback(() => {
    let cancelled = false
    if (documentId && unitId) {
      getLearningUnitReading(documentId, unitId)
        .then((data) => {
          if (!cancelled) {
            setReading(data)
            setError(null)
          }
        })
        .catch((reason: unknown) => {
          if (!cancelled) {
            setReading(null)
            setError({
              documentId,
              unitId,
              message: reason instanceof Error ? reason.message : '读取失败',
            })
          }
        })
    }
    return () => {
      cancelled = true
    }
  }, [documentId, unitId])

  useEffect(() => {
    const cancel = fetchReading()
    return cancel
  }, [fetchReading])

  useEffect(() => {
    if (reading && chunkId) {
      document.getElementById(`chunk-${chunkId}`)?.scrollIntoView?.({ block: 'start' })
    }
  }, [reading, chunkId])

  return (
    <section className="@container mx-auto max-w-6xl space-y-6 p-4 sm:p-6 text-[var(--ink)]">
      <ReadingNav
        documentId={documentId}
        unitId={unitId}
        reading={reading}
      />

      {error ? (
        <ReadingErrorAlert
          error={error}
          documentId={documentId}
          onRetry={fetchReading}
        />
      ) : !reading ? (
        <ReadingSkeleton />
      ) : reading.status === 'UNLOCATABLE' ? (
        <ReadingUnlocatableAlert documentId={documentId} />
      ) : (
        <div className="grid min-w-0 grid-cols-1 items-start gap-6 @[920px]:grid-cols-[minmax(0,1fr)_20rem]">
          <ReadingBlocks reading={reading} chunkId={chunkId} />
          <ReadingSourcePanel reading={reading} />
        </div>
      )}
    </section>
  )
}
