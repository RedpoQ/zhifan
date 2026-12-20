import { describe, expect, it } from 'vitest'

import {
  EXPLAINER_STATE_MESSAGE_TYPE,
  parseExplainerStateMessage,
} from './explainer-frame-protocol'

describe('explainer frame state protocol', () => {
  it('读取当前可视化步骤，不把畸形状态交给教练上下文', () => {
    expect(
      parseExplainerStateMessage({
        type: EXPLAINER_STATE_MESSAGE_TYPE,
        snapshot: {
          title: '二分查找',
          step: 2,
          total: 4,
          label: '缩小区间',
          text: '保留左半段。',
          page: 3,
        },
      }),
    ).toEqual({
      title: '二分查找',
      step: 2,
      total: 4,
      label: '缩小区间',
      text: '保留左半段。',
      page: 3,
    })
    expect(
      parseExplainerStateMessage({
        type: EXPLAINER_STATE_MESSAGE_TYPE,
        snapshot: { title: '二分查找', step: 5, total: 4, label: '越界', text: '不应读取' },
      }),
    ).toBeNull()
  })

  it('按后端中央上下文上限截断超长 SVG 摘要、标题和标签，避免触发 422（#1055/#1062）', () => {
    const parsed = parseExplainerStateMessage({
      type: EXPLAINER_STATE_MESSAGE_TYPE,
      snapshot: {
        title: '标'.repeat(260),
        step: 1,
        total: 1,
        label: '签'.repeat(240),
        text: '摘'.repeat(3500),
        page: null,
      },
    })
    expect(parsed).not.toBeNull()
    expect(parsed?.title).toHaveLength(200)
    expect(parsed?.label).toHaveLength(200)
    expect(parsed?.text).toHaveLength(2000)
  })
})
