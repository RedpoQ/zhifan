import { describe, expect, it } from 'vitest'

import {
  EXPLAINER_STATE_MESSAGE_TYPE,
  describeExplainerDegradedReason,
  parseExplainerStateMessage,
} from './explainer-frame-protocol'

describe('explainer capability degraded reasons', () => {
  it('把能力缺口与不可用原因映射为可读降级说明', () => {
    for (const reason of [
      'capability:need_not_in_registry',
      'capability:capability_unavailable',
      'capability:requires_submission',
      'capability:requires_deterministic_compute',
    ]) {
      const copy = describeExplainerDegradedReason(reason)
      expect(copy.headline).toContain('当前渲染能力不支持这次图解')
      expect(copy.headline).toContain('已降级为可读内容')
      expect(copy.detail).toContain('步骤与文字讲解')
    }
  })

  it('把 OpenUI、步骤与选择回退原因映射为可读降级说明', () => {
    const openui = describeExplainerDegradedReason('openui:unknown_component')
    expect(openui.headline).toContain('OpenUI 卡片未通过校验')
    expect(openui.detail).toContain('不在登记目录内')
    const steps = describeExplainerDegradedReason('steps:rejected')
    expect(steps.headline).toContain('分步讲解未通过校验')
    const selection = describeExplainerDegradedReason('selection:invalid_intent')
    expect(selection.headline).toContain('回退为文字讲解')
  })
})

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
