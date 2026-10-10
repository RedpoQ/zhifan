import type { SelfAssessment } from './api-types'

export const SELF_ASSESSMENT_LABELS: Record<SelfAssessment, string> = {
  MATCHES_REFERENCE: '符合参考内容', PARTIALLY_MATCHES: '部分符合',
  DOES_NOT_MATCH: '不符合参考内容', UNSURE: '无法确定',
}
