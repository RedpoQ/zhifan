import type {
  ConceptCandidateSource,
  ConceptOverlayNextActivity,
} from '@/lib/clients/study-threads'
import { studyThreadPath } from '@/lib/routes'
import {
  STALE_REVISION_NOT_LINKABLE,
  STALE_REVISION_STATUS_LABEL,
  unitReadingPath,
} from '@/lib/workspace/note-excerpt'

export function nextActivityPath(threadId: string, next: ConceptOverlayNextActivity): string {
  const params = new URLSearchParams()
  if (next.activityType === 'question' || next.activityType === 'review') {
    params.set('tab', 'challenge')
  } else if (next.activityType === 'explanation' || next.activityType === 'diagram') {
    params.set('tab', 'explainer')
  }
  if (next.objectiveVersionId) {
    params.set('objective', next.objectiveVersionId)
  }
  const query = params.toString()
  return `${studyThreadPath(threadId)}${query ? `?${query}` : ''}`
}

export type LearningUnitMountView = {
  documentId: string
  learningUnitId: string
  chunkId?: string
  contentRevisionId?: string
}

export type SourceNavigation =
  | {
      kind: 'reading'
      status: 'available'
      statusLabel: string
      actionLabel: string
      reason: null
      to: string
      chunkId: string | null
    }
  | {
      kind: 'reading'
      status: 'stale-revision' | 'unknown' | 'unavailable'
      statusLabel: string
      actionLabel: null
      reason: string
      to: null
      chunkId: null
    }
  | {
      kind: 'note'
      status: 'available'
      statusLabel: string
      actionLabel: string
      reason: null
      noteId: string
      noteRevision: number | null
    }
  | {
      kind: 'note'
      status: 'unavailable'
      statusLabel: string
      actionLabel: null
      reason: string
      noteId: null
      noteRevision: null
    }
  | {
      kind: 'unsupported'
      status: 'unavailable' | 'unknown'
      statusLabel: string
      actionLabel: null
      reason: string
    }

function locatorText(locator: Record<string, unknown>, key: string): string | null {
  const value = locator[key]
  if (typeof value !== 'string') return null
  const trimmed = value.trim()
  return trimmed || null
}

function firstChunkId(value: unknown): string | null {
  if (!Array.isArray(value)) return null
  for (const item of value) {
    if (typeof item !== 'string') continue
    const trimmed = item.trim()
    if (trimmed) return trimmed
  }
  return null
}

function revisionText(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const trimmed = value.trim()
  return trimmed || null
}

function noteRevisionOf(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null
}

function readingUnavailable(
  status: 'stale-revision' | 'unknown' | 'unavailable',
  statusLabel: string,
  reason: string,
): SourceNavigation {
  return {
    kind: 'reading',
    status,
    statusLabel,
    actionLabel: null,
    reason,
    to: null,
    chunkId: null,
  }
}

function resolveLearningUnit(
  source: ConceptCandidateSource,
  mounts: readonly LearningUnitMountView[],
): SourceNavigation {
  const documentId = locatorText(source.locator, 'documentId')
  const learningUnitId = locatorText(source.locator, 'learningUnitId')
  if (!documentId || !learningUnitId) {
    return readingUnavailable(
      'unavailable',
      '来源暂不可用',
      '来源缺少原文定位信息，不做跳转。',
    )
  }
  const revision = revisionText(source.revision)
  if (!revision) {
    return readingUnavailable(
      'unknown',
      '修订未知',
      '来源缺少修订信息，无法确认原文版本，不做跳转。',
    )
  }
  const mount = mounts.find(
    (item) => item.documentId === documentId && item.learningUnitId === learningUnitId,
  )
  const mountedRevision = mount ? revisionText(mount.contentRevisionId) : null
  if (!mountedRevision || mountedRevision !== revision) {
    return readingUnavailable(
      'stale-revision',
      STALE_REVISION_STATUS_LABEL,
      STALE_REVISION_NOT_LINKABLE,
    )
  }
  const chunkId = firstChunkId(source.locator.chunkIds)
  return {
    kind: 'reading',
    status: 'available',
    statusLabel: '可回到原文',
    actionLabel: '回到原文',
    reason: null,
    to: unitReadingPath(documentId, learningUnitId, chunkId),
    chunkId,
  }
}

function resolveNote(source: ConceptCandidateSource): SourceNavigation {
  const noteId = locatorText(source.locator, 'noteId')
  if (!noteId) {
    return {
      kind: 'note',
      status: 'unavailable',
      statusLabel: '来源暂不可用',
      actionLabel: null,
      reason: '来源缺少笔记标识，无法打开笔记。',
      noteId: null,
      noteRevision: null,
    }
  }
  return {
    kind: 'note',
    status: 'available',
    statusLabel: '可打开笔记',
    actionLabel: '打开笔记',
    reason: null,
    noteId,
    noteRevision: noteRevisionOf(source.revision),
  }
}

function resolveUnsupported(source: ConceptCandidateSource): SourceNavigation {
  if (source.sourceType === 'model_inference') {
    return {
      kind: 'unsupported',
      status: 'unavailable',
      statusLabel: '仅作线索',
      actionLabel: null,
      reason: '系统推断仅作线索参考，没有可跳转的原文或笔记，不自动跳转。',
    }
  }
  if (source.sourceType === 'checkpoint' || source.sourceType === 'study_thread') {
    return {
      kind: 'unsupported',
      status: 'unavailable',
      statusLabel: '暂不支持直达',
      actionLabel: null,
      reason:
        source.sourceType === 'study_thread'
          ? '关联学习空间记录，可从下方「继续学习」进入。'
          : '记录摘要暂不支持直达跳转。',
    }
  }
  return {
    kind: 'unsupported',
    status: 'unknown',
    statusLabel: '未知来源',
    actionLabel: null,
    reason: '未知来源类型，不自动跳转。',
  }
}

export function resolveSourceNavigation(
  source: ConceptCandidateSource,
  mounts: readonly LearningUnitMountView[],
): SourceNavigation {
  if (source.sourceType === 'learning_unit') return resolveLearningUnit(source, mounts)
  if (source.sourceType === 'note') return resolveNote(source)
  return resolveUnsupported(source)
}

export type StudyThreadTarget = {
  documentId: string
  learningUnitId: string
}

export function studyThreadTargets(
  sources: readonly ConceptCandidateSource[],
): StudyThreadTarget[] {
  const seen = new Set<string>()
  const targets: StudyThreadTarget[] = []
  for (const source of sources) {
    const documentId = locatorText(source.locator, 'documentId')
    const learningUnitId = locatorText(source.locator, 'learningUnitId')
    if (!documentId || !learningUnitId) continue
    const key = `${documentId}\u0000${learningUnitId}`
    if (seen.has(key)) continue
    seen.add(key)
    targets.push({ documentId, learningUnitId })
  }
  return targets
}
