export type CanonicalQuestionType =
  | 'concept_recall'
  | 'understanding'
  | 'application'
  | 'judgment'
  | 'single_choice'
  | 'multiple_choice'
  | 'evidence_tracing'

const DEFAULT_QUESTION_TYPE: CanonicalQuestionType = 'concept_recall'

const QUESTION_TYPE_LABELS: Record<CanonicalQuestionType, string> = {
  concept_recall: '回忆题',
  understanding: '概念理解题',
  application: '应用迁移题',
  judgment: '概念判断题',
  single_choice: '单选题',
  multiple_choice: '多选题',
  evidence_tracing: '依据追溯题',
}

const QUESTION_TYPE_ALIASES: Record<string, CanonicalQuestionType> = {
  回忆题: 'concept_recall',
  基础回忆题: 'concept_recall',
  短答: 'concept_recall',
  短答题: 'concept_recall',
  recall: 'concept_recall',
  'short-answer': 'concept_recall',
  'short answer': 'concept_recall',
  concept_recall: 'concept_recall',
  理解题: 'understanding',
  概念理解题: 'understanding',
  understanding: 'understanding',
  应用题: 'application',
  应用迁移题: 'application',
  变通题: 'application',
  application: 'application',
  判断题: 'judgment',
  概念判断题: 'judgment',
  judgment: 'judgment',
  judgement: 'judgment',
  true_false: 'judgment',
  单选题: 'single_choice',
  选择题: 'single_choice',
  single_choice: 'single_choice',
  choice: 'single_choice',
  多选题: 'multiple_choice',
  multiple_choice: 'multiple_choice',
  multi_choice: 'multiple_choice',
  依据追溯题: 'evidence_tracing',
  证据追溯题: 'evidence_tracing',
  evidence_tracing: 'evidence_tracing',
  evidence: 'evidence_tracing',
}

function toLookupKey(type?: string) {
  return (type ?? '').trim().toLowerCase().replace(/[-_]/g, ' ')
}

const LOOKUP_MAP = new Map<string, CanonicalQuestionType>(
  Object.entries(QUESTION_TYPE_ALIASES).map(([alias, canonical]) => [toLookupKey(alias), canonical]),
)

export function normalizeQuestionType(type?: string): CanonicalQuestionType {
  const lookupKey = toLookupKey(type)
  if (!lookupKey) return DEFAULT_QUESTION_TYPE
  return LOOKUP_MAP.get(lookupKey) ?? DEFAULT_QUESTION_TYPE
}

export function getQuestionTypeLabel(type?: string): string {
  return QUESTION_TYPE_LABELS[normalizeQuestionType(type)]
}
