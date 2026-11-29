import type { LearningUnitResponse } from '@/lib/api-types'
import {
  createStudyThread,
  listStudyThreads,
  nextIdempotencyKey,
  notifyStudyThreadsChanged,
} from '@/lib/clients/study-threads'

type UnitSource = Pick<LearningUnitResponse, 'id' | 'documentId' | 'title' | 'summary'>

export async function createUnitThread(unit: UnitSource): Promise<string> {
  const created = await createStudyThread({
    idempotencyKey: nextIdempotencyKey('open-unit'),
    title: unit.title,
    problemStatement: unit.summary || unit.title,
    sourceRef: { documentId: unit.documentId, learningUnitId: unit.id },
  })
  notifyStudyThreadsChanged()
  return created.bundle.thread.id
}

export async function findOrCreateUnitThread(unit: UnitSource, signal: AbortSignal): Promise<string> {
  let cursor: string | null = null
  do {
    const result = await listStudyThreads({ limit: 100, cursor, signal })
    signal.throwIfAborted()
    const thread = result.threads.find(({ sourceRef }) =>
      sourceRef?.documentId === unit.documentId && sourceRef.learningUnitId === unit.id,
    )
    if (thread) return thread.id
    cursor = result.nextCursor
  } while (cursor)
  return createUnitThread(unit)
}
