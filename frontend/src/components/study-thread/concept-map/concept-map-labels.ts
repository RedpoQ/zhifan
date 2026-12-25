import type { ConceptCandidateSource } from '@/lib/clients/study-threads'

const SOURCE_TYPE_LABELS: Record<string, string> = {
  learning_unit: '资料原文',
  note: '我的笔记',
  checkpoint: '学习记录',
  study_thread: '学习记录',
  model_inference: '系统推断',
}

export type SourceTypeTone = 'material' | 'note' | 'inference' | 'record' | 'unknown'

const SOURCE_TYPE_TONES: Record<string, SourceTypeTone> = {
  learning_unit: 'material',
  note: 'note',
  model_inference: 'inference',
  checkpoint: 'record',
  study_thread: 'record',
}

export type OverlayStateTone = 'untouched' | 'touched' | 'learning' | 'difficulty' | 'unavailable'

const OVERLAY_STATE_LABELS: Record<string, string> = {
  touched: '已接触',
  learning: '学习中',
  difficulty: '有困难信号',
  untouched: '未开始',
  unavailable: '学习状态暂不可用',
}

const OVERLAY_STATE_MARKERS: Record<OverlayStateTone, string> = {
  untouched: '○',
  touched: '◔',
  learning: '●',
  difficulty: '◆',
  unavailable: '–',
}

const ACTIVITY_TYPE_LABELS: Record<string, string> = {
  explanation: '讲解',
  diagram: '图解',
  question: '练习',
  review: '复习',
  external: '外部学习',
  other: '其他',
}

const ACTIVITY_STATUS_LABELS: Record<string, string> = {
  planned: '计划中',
  active: '进行中',
  completed: '已完成',
  abandoned: '已放弃',
}

const RELATION_TYPE_LABELS: Record<string, string> = {
  co_occurs_in_source: '同源',
  related_to: '相关',
  prerequisite_for: '前置',
  contrasts_with: '对比',
}

const UNCERTAINTY_STATE_LABELS: Record<string, string> = {
  unconfirmed: '未确认',
  unknown: '状态未知',
  unavailable: '状态不可用',
}

export type UncertaintyTone = 'confirmed' | 'unconfirmed' | 'unknown' | 'unavailable'

export type RelationTypeTone =
  | 'prerequisite'
  | 'contrast'
  | 'association'
  | 'co_occurrence'
  | 'other'

const RELATION_TYPE_TONES: Record<string, RelationTypeTone> = {
  prerequisite_for: 'prerequisite',
  contrasts_with: 'contrast',
  related_to: 'association',
  co_occurs_in_source: 'co_occurrence',
}

/** Text that keeps an absent state from reading as a mastery conclusion. */
export const ABSENT_STATE_NOTE =
  '状态未知与学习状态暂不可用仅表示当前没有相关记录，不表示未掌握或已掌握。'

export const UNAVAILABLE_OVERLAY_NOTE =
  '学习状态暂不可用：当前没有该概念的学习活动与观察记录，不表示未掌握。'

export const UNKNOWN_STATE_SUFFIX = '不表示未掌握'

export function sourceTypeLabel(sourceType: string): string {
  return SOURCE_TYPE_LABELS[sourceType] ?? '未知来源'
}

export function sourceTypeTone(sourceType: string): SourceTypeTone {
  return SOURCE_TYPE_TONES[sourceType] ?? 'unknown'
}

export function sourceKindDetailLabel(sourceType: string): string {
  if (sourceType === 'checkpoint') return '学习断点记录'
  if (sourceType === 'study_thread') return '学习空间记录'
  return sourceTypeLabel(sourceType)
}

export function relationTypeLabel(relationType: string): string {
  return RELATION_TYPE_LABELS[relationType] ?? '关联'
}

/** Stable tone per relation type, so the map can colour edges without a new taxonomy. */
export function relationTypeTone(relationType: string): RelationTypeTone {
  return RELATION_TYPE_TONES[relationType] ?? 'other'
}

export function uncertaintyTone(state: string, confirmed: boolean): UncertaintyTone {
  if (confirmed) return 'confirmed'
  if (state === 'unknown' || state === 'unavailable') return state
  return 'unconfirmed'
}

export function uncertaintyStateLabel(state: string, confirmed: boolean): string {
  if (confirmed) return '已确认'
  return UNCERTAINTY_STATE_LABELS[state] ?? '未确认'
}

export function uncertaintyBasisLabel(basis: string): string {
  if (basis === 'candidate_only') return '仅作候选线索，未确认为正式事实'
  if (basis === 'no_state_fact') return '当前没有相关状态记录，不表示未掌握'
  return '仅作线索参考'
}

export function originLabel(origin: string): string {
  switch (origin) {
    case 'derived':
      return '来自当前学习记录'
    case 'proposed':
      return '你或系统提出'
    case 'derived_and_proposed':
      return '记录与提议'
    default:
      return '来源未分类'
  }
}

export function focusQuestionSourceLabel(source: string): string {
  if (source.includes('Focus Question')) {
    return '来自你的自定义视角'
  }
  return source
}

export type SourceGroup = {
  sourceType: string
  label: string
  tone: SourceTypeTone
  items: ConceptCandidateSource[]
}

export function groupSources(sources: readonly ConceptCandidateSource[]): SourceGroup[] {
  const groups = new Map<string, ConceptCandidateSource[]>()
  for (const source of sources) {
    const current = groups.get(source.sourceType)
    if (current) current.push(source)
    else groups.set(source.sourceType, [source])
  }
  return Array.from(groups.entries()).map(([sourceType, items]) => ({
    sourceType,
    label: sourceTypeLabel(sourceType),
    tone: sourceTypeTone(sourceType),
    items,
  }))
}

export function overlayStateTone(state: string | null | undefined): OverlayStateTone {
  if (state === 'touched' || state === 'learning' || state === 'difficulty' || state === 'untouched') {
    return state
  }
  return 'unavailable'
}

export function overlayStateLabel(state: string, fallback?: string): string {
  return OVERLAY_STATE_LABELS[state] ?? fallback ?? OVERLAY_STATE_LABELS.unavailable
}

export function overlayStateMarker(state: string | null | undefined): string {
  return OVERLAY_STATE_MARKERS[overlayStateTone(state)]
}

export function overlayStateSummary(state: string | null | undefined): string {
  switch (overlayStateTone(state)) {
    case 'untouched':
      return '尚未有与该概念相关的学习活动或记录（不作为掌握结论）。'
    case 'touched':
      return '已有浏览或接触记录（不作为掌握结论）。'
    case 'learning':
      return '正在围绕该概念进行学习（不作为掌握结论）。'
    case 'difficulty':
      return '近期学习记录中出现提示使用或答错信号（不作为掌握结论）。'
    case 'unavailable':
      return '学习状态暂不可用，不表示未掌握。'
  }
}

export function activityTypeLabel(activityType: string, fallback?: string): string {
  return ACTIVITY_TYPE_LABELS[activityType] ?? fallback ?? '其他'
}

export function activityStatusLabel(status: string): string {
  return ACTIVITY_STATUS_LABELS[status] ?? '状态未记录'
}

export function hintUsedLabel(value: boolean | null): string {
  if (value === true) return '使用了提示'
  if (value === false) return '未使用提示'
  return '未记录提示使用'
}

export function formatRevision(revision: number | string | null): string {
  if (revision === null) return '无修订号'
  return `修订 ${String(revision)}`
}

export function formatSourceSummary(source: ConceptCandidateSource): string {
  const typeText = sourceKindDetailLabel(source.sourceType)
  const field = typeof source.locator.field === 'string' ? source.locator.field.trim() : ''
  if (source.sourceType === 'note') {
    if (field === 'title') return `${typeText} · 标题位置`
    if (field === 'body') return `${typeText} · 正文位置`
    return typeText
  }
  if (source.sourceType === 'learning_unit') {
    const chunks = source.locator.chunkIds
    const hasChunk = Array.isArray(chunks) && chunks.some((item) => typeof item === 'string' && item.trim())
    return hasChunk ? `${typeText} · 已定位片段` : `${typeText} · 单元级引用`
  }
  if (source.sourceType === 'model_inference') {
    return '基于上下文生成的系统推断线索'
  }
  return typeText
}

export function formatLocator(locator: Record<string, unknown>): string {
  try {
    return JSON.stringify(locator)
  } catch {
    return '[无法显示的定位信息]'
  }
}

export function formatShortRelationLabel(relationLabel: string, maxChars = 12): string {
  const trimmed = relationLabel.trim()
  if (trimmed.length <= maxChars) return trimmed
  return `${trimmed.slice(0, maxChars)}…`
}
