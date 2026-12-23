import { describe, expect, it } from 'vitest'

import { formatCheckpointSummary } from './sidebar-workspace-summary'

describe('formatCheckpointSummary', () => {
  it('avoids double colon when checkpoint already starts with 待开始：', () => {
    expect(formatCheckpointSummary('待开始：反向传播直观理解')).toBe('待开始：反向传播直观理解')
    expect(formatCheckpointSummary('  待开始：准备线性代数期中  ')).toBe('待开始：准备线性代数期中')
  })

  it('prefixes normal checkpoints with 上次断点：', () => {
    expect(formatCheckpointSummary('已区分相似矩阵与对角化条件')).toBe('上次断点：已区分相似矩阵与对角化条件')
  })
})
