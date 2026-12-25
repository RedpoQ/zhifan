import { useCallback, useEffect, useState } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'
import {
  LearnHereAction,
  ReadingBlocks,
  ReadingErrorAlert,
  ReadingNav,
  ReadingSkeleton,
  ReadingSourcePanel,
  ReadingUnlocatableAlert,
} from '@/components/reading'
import { getLearningUnitReading } from '@/lib/api'
import type { ReadingResponse } from '@/lib/api-types'
import { learnHereInUnit } from '@/lib/study-thread/learn-here'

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
        primaryAction={
          documentId && unitId && reading && reading.status !== 'UNLOCATABLE' ? (
            // 这一屏的实心主按钮已是「AI 学习任务」，所以这个常驻动作排在它前面但不抢主层级。
            <LearnHereAction
              variant="secondary"
              busyLabel="正在打开学习线程…"
              onActivate={(signal) => learnHereInUnit({ documentId, unitId }, signal)}
            />
          ) : null
        }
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
