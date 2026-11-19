import { describe, expect, it } from 'vitest'

import { describeScheduleReason, suggestionReasonLabel } from '@/lib/review/review-labels'

describe('persisted review schedule evidence', () => {
  it('does not present an old unattributed reason as a verified user report', () => {
    expect(describeScheduleReason('hint_was_used,self_reported_partial')).toBe(
      '本次使用过提示；记录为「部分记得」（来源未核验）',
    )
    expect(describeScheduleReason('self_reported_unsure')).toContain('来源未核验')
    expect(suggestionReasonLabel('self_reported_partial')).toBe('自评为「部分记得」')
  })
})
