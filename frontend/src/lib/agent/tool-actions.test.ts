/**
 * 工具提议的读取与失败文案。
 *
 * 重点是「不替服务端下判断」：没有 actionId 就没有可点的确认；失败原因只在
 * 有依据时说得具体（授权过期 / 已消费 / scope 不匹配），其余不编。
 */

import { describe, expect, it } from 'vitest'

import { describeActionFailure, describeTool, readPendingToolActions } from './tool-actions'
import { AgentApiError } from '@/lib/clients/agent'
import type { AgentEvent } from '@/lib/clients/agent'

function proposed(payload: Record<string, unknown>, seq = 1): AgentEvent {
  return {
    runId: 'run_1',
    seq,
    type: 'tool_proposed',
    timestamp: '2026-11-24T00:00:00Z',
    payload,
  }
}

describe('读取待确认提议', () => {
  it('读 payload.actionId、工具名与一行参数摘要', () => {
    const actions = readPendingToolActions([
      proposed({
        actionId: 'act_1',
        tool: 'note.patch',
        arguments: { noteId: 'note_1',   body: '新的  正文' },
      }),
    ])

    expect(actions).toEqual([
      { actionId: 'act_1', tool: 'note.patch', summary: '{"noteId":"note_1","body":"新的 正文"}' },
    ])
  })

  it('也接受 payload.action.actionId（ActionRecord 线包形状）', () => {
    const actions = readPendingToolActions([
      proposed({ action: { actionId: 'act_nested', tool: 'review.schedule' } }),
    ])
    expect(actions).toHaveLength(1)
    expect(actions[0]!.actionId).toBe('act_nested')
  })

  it('没有标识的提议仍然显示（事实），只是 actionId 为空', () => {
    const actions = readPendingToolActions([proposed({ callId: 'call_9', tool: 'note.create' })])
    expect(actions).toEqual([{ actionId: '', tool: 'note.create', summary: '' }])
  })

  it('同一动作只出现一次；已处理的被过滤掉；非 tool_proposed 事件被忽略', () => {
    const events: AgentEvent[] = [
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 2),
      proposed({ actionId: 'act_2', tool: 'note.create' }, 3),
      {
        runId: 'run_1',
        seq: 4,
        type: 'tool_result',
        timestamp: '2026-11-24T00:00:01Z',
        payload: { actionId: 'act_3', tool: 'note.patch', ok: true },
      },
    ]

    expect(readPendingToolActions(events, new Set(['act_2'])).map((a) => a.actionId)).toEqual([
      'act_1',
    ])
  })

  it('摘要过长会截断，不把整段 payload 塞进面板', () => {
    const actions = readPendingToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch', arguments: { body: 'x'.repeat(400) } }),
    ])
    expect(actions[0]!.summary.length).toBeLessThanOrEqual(161)
    expect(actions[0]!.summary.endsWith('…')).toBe(true)
  })
})

describe('工具名文案', () => {
  it('常见工具给人话，未知工具原样显示', () => {
    expect(describeTool('note.patch')).toBe('修改笔记')
    expect(describeTool('plan.apply')).toBe('采纳计划')
    expect(describeTool('custom.thing')).toBe('custom.thing')
    expect(describeTool(null)).toBe('一个会改动内容的动作')
  })
})

describe('接受/拒绝失败文案', () => {
  function apiError(code: string, reason: string | null): AgentApiError {
    return new AgentApiError('server english message', code, 403, reason)
  }

  it('授权过期 / 已消费 / scope 不匹配各有可行动的说法', () => {
    expect(describeActionFailure(apiError('AUTHORIZATION_REQUIRED', 'expired'))).toContain('过期')
    expect(describeActionFailure(apiError('AUTHORIZATION_REQUIRED', 'consumed'))).toContain(
      '只能用一次',
    )
    expect(describeActionFailure(apiError('AUTHORIZATION_REQUIRED', 'scope_mismatch'))).toContain(
      '不匹配',
    )
    expect(describeActionFailure(apiError('AUTHORIZATION_REQUIRED', 'run_mismatch'))).toContain(
      '不匹配',
    )
    expect(describeActionFailure(apiError('AUTHORIZATION_REQUIRED', 'unknown'))).toContain('失效')
  })

  it('已处理过的提议说「不能重复处理」', () => {
    expect(describeActionFailure(apiError('STALE_CONTEXT', 'not_proposed'))).toContain(
      '已经处理过',
    )
  })

  it('提议不存在 / 运行已结束 / 策略不允许各有说法', () => {
    expect(describeActionFailure(apiError('RESOURCE_NOT_FOUND', null))).toContain('找不到')
    expect(describeActionFailure(apiError('RUN_CANCELLED', null))).toContain('已经结束')
    expect(describeActionFailure(apiError('RUN_INTERRUPTED', null))).toContain('已经结束')
    expect(describeActionFailure(apiError('tool_not_allowed', 'tool_not_selected'))).toContain(
      '策略',
    )
  })

  it('不把后端英文当文案，未知错误退回一句中文', () => {
    const text = describeActionFailure(apiError('SOMETHING_NEW', null))
    expect(text).not.toContain('server english message')
    expect(describeActionFailure(new Error('boom'))).toBe('boom')
    expect(describeActionFailure(null)).toContain('失败')
  })

  it('失败文案都强调「没有执行改动」或「不能重复」，不暗示可能已写入', () => {
    for (const reason of ['expired', 'consumed', 'scope_mismatch', 'missing']) {
      // 「已消费」说的是「没有再次执行」，与其它三项一样都不暗示已经写入。
      expect(describeActionFailure(apiError('AUTHORIZATION_REQUIRED', reason))).toMatch(
        /没有执行任何改动|没有再次执行/,
      )
    }
  })
})
