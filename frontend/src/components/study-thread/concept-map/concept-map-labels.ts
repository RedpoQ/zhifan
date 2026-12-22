import type { ConceptCandidateSource } from '@/lib/clients/study-threads'

const SOURCE_TYPE_LABELS: Record<string, string> = {
  learning_unit: '资料单元',
  note: '笔记',
  checkpoint: '学习断点',
  study_thread: '学习线程',
  model_inference: '模型推断',
}

const OVERLAY_STATE_LABELS: Record<string, string> = {
  touched: '已接触',
  learning: '正在学习',
  difficulty: '存在困难',
  untouched: '待学习',
}

const ACTIVITY_TYPE_LABELS: Record<string, string> = {
  explanation: '讲解',
  diagram: '图解',
  question: '题目',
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

const EVIDENCE_RESULT_LABELS: Record<string, string> = {
  correct: '正确',
  partial: '部分正确',
  wrong: '错误',
}

const RELATION_TYPE_LABELS: Record<string, string> = {
  co_occurs_in_source: '同源共现',
  related_to: '相关',
  prerequisite_for: '前置',
  contrasts_with: '对比',
}

export function sourceTypeLabel(sourceType: string): string {
  return SOURCE_TYPE_LABELS[sourceType] ?? sourceType
}

export function relationTypeLabel(relationType: string): string {
  return RELATION_TYPE_LABELS[relationType] ?? relationType
}

export function uncertaintyStateLabel(state: string, confirmed: boolean): string {
  if (confirmed) return '已确认'
  if (state === 'unconfirmed') return '未确认'
  return state
}

export function uncertaintyBasisLabel(basis: string): string {
  if (basis === 'candidate_only') return '仅为候选，未确认为正式事实'
  return basis
}

export function originLabel(origin: string): string {
  switch (origin) {
    case 'derived':
      return '派生自工作区事实'
    case 'proposed':
      return '用户/模型提议'
    case 'derived_and_proposed':
      return '派生 + 提议'
    default:
      return origin
  }
}

export type SourceGroup = {
  sourceType: string
  label: string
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
    items,
  }))
}

export function overlayStateLabel(state: string, fallback?: string): string {
  return OVERLAY_STATE_LABELS[state] ?? fallback ?? state
}

export function activityTypeLabel(activityType: string, fallback?: string): string {
  return ACTIVITY_TYPE_LABELS[activityType] ?? fallback ?? activityType
}

export function activityStatusLabel(status: string): string {
  return ACTIVITY_STATUS_LABELS[status] ?? status
}

export function evidenceResultLabel(result: string): string {
  return EVIDENCE_RESULT_LABELS[result] ?? result
}

export function hintUsedLabel(value: boolean | null): string {
  if (value === true) return '使用了提示'
  if (value === false) return '未使用提示'
  return '提示使用未记录'
}

export function formatRevision(revision: number | string | null): string {
  if (revision === null) return '无 revision'
  return `rev ${String(revision)}`
}

export function formatLocator(locator: Record<string, unknown>): string {
  try {
    return JSON.stringify(locator)
  } catch {
    return '[无法显示的 locator]'
  }
}
