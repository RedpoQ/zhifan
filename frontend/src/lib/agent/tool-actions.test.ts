/**
 * 动作事实投影：状态只能来自服务端事实，`callId` 永不变成 `actionId`。
 */

import { describe, expect, it } from 'vitest'

import {
  UNDELIVERED_REQUEST_MESSAGE,
  actionsAwaitingConfirmation,
  describeActionFailure,
  describeActionState,
  describeTool,
  isUndeliveredRequest,
  projectToolActions,
  type ToolActionOutcome,
} from './tool-actions'
import { AgentApiError } from '@/lib/clients/agent'
import type { AgentEvent } from '@/lib/clients/agent'

function proposed(payload: Record<string, unknown>, seq = 1): AgentEvent {
  return { runId: 'run_1', seq, type: 'tool_proposed', timestamp: '', payload }
}

function result(payload: Record<string, unknown>, seq = 2): AgentEvent {
  return { runId: 'run_1', seq, type: 'tool_result', timestamp: '', payload }
}

describe('提议事实', () => {
  it('读服务端 actionId、工具与一行参数摘要', () => {
    const [action] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch', arguments: { noteId: 'note_1', body: 'x  y' } }),
    ])

    expect(action).toMatchObject({
      actionId: 'act_1',
      tool: 'note.patch',
      status: 'proposed',
      factSource: 'run-event',
      summary: '{"noteId":"note_1","body":"x y"}',
      requestUncertain: false,
    })
    expect(actionsAwaitingConfirmation([action!])).toHaveLength(1)
  })

  it('只有 callId 时：可展示、不可确认，callId 不作为 actionId', () => {
    const [action] = projectToolActions([
      proposed({ callId: 'call_9', tool: 'note.create', arguments: { title: '课堂笔记' } }),
    ])

    expect(action!.actionId).toBe('')
    expect(action!.callId).toBe('call_9')
    expect(actionsAwaitingConfirmation([action!])).toEqual([])
    expect(describeActionState(action!).label).toContain('不需要在这里确认')
  })

  it('旧后端的重复提议合并成一条，未知字段不影响投影', () => {
    const actions = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 2),
      proposed({ tool: 'note.create' }, 3),
    ])
    expect(actions).toHaveLength(2)
    expect(actions.map((action) => action.actionId)).toEqual(['act_1', ''])
  })
})

describe('执行结果事实', () => {
  it('tool_result 的显式 applied 才算改动完成（并给出结果摘要）', () => {
    const [action] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      result(
        {
          actionId: 'act_1',
          ok: true,
          status: 'applied',
          result: JSON.stringify({ note: { id: 'note_1', title: '我的笔记' }, status: 'applied' }),
        },
        2,
      ),
    ])

    expect(action).toMatchObject({
      status: 'applied',
      factSource: 'run-event',
      linkedBy: 'actionId',
      resultNote: '「我的笔记」',
    })
    expect(describeActionState(action!).label).toBe('改动已完成')
  })

  it('already_applied 说「之前已经改过」，不重复计一次成功', () => {
    const [action] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.create' }, 1),
      result({ actionId: 'act_1', ok: true, status: 'already_applied' }, 2),
    ])
    expect(action!.status).toBe('already_applied')
    expect(describeActionState(action!).label).toContain('之前已经改过')
  })

  it('ok:false 是失败，原因来自服务端 error', () => {
    const [action] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      result({ actionId: 'act_1', ok: false, error: 'REVISION_CONFLICT' }, 2),
    ])
    expect(action!.status).toBe('failed')
    expect(action!.detail).toBe('REVISION_CONFLICT')
    expect(describeActionState(action!).tone).toBe('failed')
  })

  it('有 actionId 时 ok:true 不推断写入成功（只接受显式 applied/already_applied）', () => {
    const [action] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      result({ actionId: 'act_1', ok: true }, 2),
    ])
    expect(action!.status).toBe('proposed')
    expect(action!.resultNote).toBeNull()
  })

  it('没有 actionId 的运行时遥测：ok:true 可以按观测记成成功', () => {
    const [action] = projectToolActions([
      proposed({ callId: 'call_1', tool: 'note.patch' }, 1),
      result({ callId: 'call_1', ok: true }, 2),
    ])
    expect(action!.status).toBe('applied')
    expect(action!.linkedBy).toBe('callId')
  })

  it('ok:false 对两种动作都是失败（服务端说这次工具调用没成功）', () => {
    const [withId] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      result({ actionId: 'act_1', ok: false }, 2),
    ])
    expect(withId!.status).toBe('failed')

    const [telemetry] = projectToolActions([
      proposed({ callId: 'call_1', tool: 'note.patch' }, 1),
      result({ callId: 'call_1', ok: false }, 2),
    ])
    expect(telemetry!.status).toBe('failed')
  })

  it('结果没有 actionId 时，callId 只用于展示关联（linkedBy），不改变可确认性', () => {
    const [action] = projectToolActions([
      proposed({ callId: 'call_1', tool: 'note.patch' }, 1),
      result({ callId: 'call_1', ok: true, result: '{"status":"applied"}' }, 2),
    ])
    expect(action!.actionId).toBe('')
    expect(action!.linkedBy).toBe('callId')
    expect(action!.status).toBe('applied')
    // 依然是「不可确认」：callId 不会变成命令标识。
    expect(actionsAwaitingConfirmation([action!])).toEqual([])
  })

  it('结果事件与提议没有可关联字段时保持 proposed，不猜', () => {
    const [action] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      result({ ok: true, status: 'applied' }, 2),
    ])
    expect(action!.status).toBe('proposed')
    expect(action!.linkedBy).toBeNull()
  })
})

describe('confirm / reject 响应事实', () => {
  const confirmed: ReadonlyMap<string, ToolActionOutcome> = new Map([
    ['act_1', { status: 'confirmed' }],
  ])
  const rejected: ReadonlyMap<string, ToolActionOutcome> = new Map([
    ['act_1', { status: 'rejected', serverStatus: 'rejected' }],
  ])
  const uncertain: ReadonlyMap<string, ToolActionOutcome> = new Map([
    ['act_1', { status: 'uncertain' }],
  ])

  it('confirm 的 200 只到「已确认，等待改动结果」，不是完成', () => {
    const [action] = projectToolActions(
      [proposed({ actionId: 'act_1', tool: 'note.patch' })],
      confirmed,
    )
    expect(action!.status).toBe('confirmed')
    expect(action!.factSource).toBe('confirm-response')
    expect(describeActionState(action!).label).toContain('等待改动结果')
  })

  it('确认之后的执行结果覆盖「已确认」', () => {
    const [action] = projectToolActions(
      [
        proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
        result({ actionId: 'act_1', ok: true, status: 'applied' }, 2),
      ],
      confirmed,
    )
    expect(action!.status).toBe('applied')
    expect(action!.factSource).toBe('run-event')
  })

  it('拒绝生效来自 reject 响应，且执行事实仍优先', () => {
    const [action] = projectToolActions(
      [proposed({ actionId: 'act_1', tool: 'note.patch' })],
      rejected,
    )
    expect(action!.status).toBe('rejected')
    expect(action!.factSource).toBe('reject-response')

    const [overridden] = projectToolActions(
      [
        proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
        result({ actionId: 'act_1', ok: true, status: 'applied' }, 2),
      ],
      rejected,
    )
    expect(overridden!.status).toBe('applied')
  })

  it('响应不确定时不改状态、只标记不确定（不假装已拒绝/已确认）', () => {
    const [action] = projectToolActions(
      [proposed({ actionId: 'act_1', tool: 'note.patch' })],
      uncertain,
    )
    expect(action!.status).toBe('proposed')
    expect(action!.requestUncertain).toBe(true)
  })

  it('响应事实只作用于同一个 actionId', () => {
    const [other] = projectToolActions([proposed({ actionId: 'act_2', tool: 'note.create' })], confirmed)
    expect(other!.status).toBe('proposed')
  })
})

describe('请求失败文案与投递判定', () => {
  function apiError(code: string, reason: string | null): AgentApiError {
    return new AgentApiError('server english message', code, 403, reason)
  }

  it('授权过期 / 已消费 / scope 不匹配各有可行动的说法', () => {
    expect(describeActionFailure(apiError('AUTHORIZATION_REQUIRED', 'expired'))).toContain('过期')
    expect(describeActionFailure(apiError('AUTHORIZATION_REQUIRED', 'consumed'))).toContain(
      '只能执行一次',
    )
    expect(describeActionFailure(apiError('AUTHORIZATION_REQUIRED', 'scope_mismatch'))).toContain(
      '不匹配',
    )
    expect(describeActionFailure(apiError('AUTHORIZATION_REQUIRED', 'run_mismatch'))).toContain(
      '不匹配',
    )
  })

  it('已处理过 / 提议不存在 / 对话已结束各有说法，且不暗示已写入', () => {
    expect(describeActionFailure(apiError('STALE_CONTEXT', 'not_proposed'))).toContain('已经处理过')
    expect(describeActionFailure(apiError('RESOURCE_NOT_FOUND', null))).toContain('找不到')
    expect(describeActionFailure(apiError('RUN_CANCELLED', null))).toContain('已经结束')
    expect(describeActionFailure(apiError('tool_not_allowed', 'tool_not_selected'))).toContain(
      '策略',
    )
    for (const reason of ['expired', 'scope_mismatch', 'missing']) {
      expect(describeActionFailure(apiError('AUTHORIZATION_REQUIRED', reason))).toContain(
        '没有执行任何改动',
      )
    }
  })

  it('不把后端英文当文案；未知错误退回一句中文', () => {
    expect(describeActionFailure(apiError('SOMETHING_NEW', null))).not.toContain(
      'server english message',
    )
    expect(describeActionFailure(new Error('boom'))).toBe('boom')
  })

  it('只有没拿到任何 HTTP 响应才算「不确定是否送达」', () => {
    expect(isUndeliveredRequest(new Error('请求超时 (8000ms)'))).toBe(true)
    expect(isUndeliveredRequest(new Error('本地服务不可达'))).toBe(true)
    // 服务端回了响应（哪怕 4xx/5xx）：不是丢失，按错误码说实话。
    expect(isUndeliveredRequest(apiError('AUTHORIZATION_REQUIRED', 'expired'))).toBe(false)
    expect(isUndeliveredRequest(new AgentApiError('gateway', null, 502, null))).toBe(false)
    expect(UNDELIVERED_REQUEST_MESSAGE).toContain('不确定')
    expect(UNDELIVERED_REQUEST_MESSAGE).toContain('不会重复发送')
  })
})

describe('工具名文案', () => {
  it('常见工具给人话，未知工具原样显示', () => {
    expect(describeTool('note.patch')).toBe('更新你的笔记')
    expect(describeTool('plan.apply')).toBe('采纳计划')
    expect(describeTool('custom.thing')).toBe('custom.thing')
    expect(describeTool(null)).toBe('一个会改动学习内容的动作')
  })
})

describe('派遣事实（服务端 2026-11-24 协议）', () => {
  it('tool_proposed 带 target：读得出会写哪一份内容、基于哪个版本', () => {
    const [action] = projectToolActions([
      proposed({
        actionId: 'act_1',
        tool: 'note.patch',
        target: { resourceId: 'note_1', expectedRevision: 3 },
      }),
    ])
    expect(action).toMatchObject({
      actionId: 'act_1',
      target: { resourceId: 'note_1', expectedRevision: 3 },
      // 新 payload 不再带 arguments，摘要为空是正常的（不编内容）。
      summary: '',
    })
  })

  it('target 缺 expectedRevision 时是 null（不猜版本）', () => {
    const [action] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.create', target: { resourceId: 'note_9' } }),
    ])
    expect(action!.target).toEqual({ resourceId: 'note_9', expectedRevision: null })
  })

  it('confirm / reject 落下的 tool_result 也是服务端事实，优先于本地响应', () => {
    const confirmedEvent: ReadonlyMap<string, ToolActionOutcome> = new Map()
    const [fromEvent] = projectToolActions(
      [
        proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
        result({ actionId: 'act_1', tool: 'note.patch', status: 'confirmed' }, 2),
      ],
      confirmedEvent,
    )
    expect(fromEvent!.status).toBe('confirmed')
    expect(fromEvent!.factSource).toBe('run-event')

    const [rejectedEvent] = projectToolActions(
      [
        proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
        result({ actionId: 'act_1', tool: 'note.patch', status: 'rejected' }, 2),
      ],
      new Map([['act_1', { status: 'confirmed' }]]),
    )
    // 事件（服务端决定）赢过本地响应记录。
    expect(rejectedEvent!.status).toBe('rejected')
  })

  it('没有 status 也没有 ok 的 tool_result 不构成结论，仍回落到响应事实', () => {
    const [action] = projectToolActions(
      [
        proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
        result({ actionId: 'act_1', tool: 'note.patch' }, 2),
      ],
      new Map([['act_1', { status: 'confirmed' }]]),
    )
    expect(action!.status).toBe('confirmed')
  })

  it('运行时遥测（只有 callId）不是「等你确认」', () => {
    const [action] = projectToolActions([
      proposed({ callId: 'call_1', tool: 'note.patch', arguments: { noteId: 'note_1' } }),
    ])
    const state = describeActionState(action!)
    expect(state.label).toContain('不需要在这里确认')
    expect(state.tone).toBe('info')
    expect(action!.target).toBeNull()
  })
})

describe('候选后端的执行结果形状', () => {
  it('tool_result 顶层 {actionId, tool, status:"applied", resourceIds, revisions}', () => {
    const [action] = projectToolActions([
      proposed(
        {
          actionId: 'act_1',
          tool: 'note.patch',
          target: { resourceId: 'note_1', expectedRevision: 3 },
        },
        1,
      ),
      result(
        {
          actionId: 'act_1',
          tool: 'note.patch',
          status: 'applied',
          resourceIds: ['note_1'],
          revisions: { note_1: 4 },
        },
        2,
      ),
    ])

    expect(action).toMatchObject({
      status: 'applied',
      factSource: 'run-event',
      linkedBy: 'actionId',
      resultNote: 'note_1 · 版本 4',
    })
  })

  it('多份资源与旧 handler 的 result 内嵌形状都能读', () => {
    const [multi] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      result(
        { actionId: 'act_1', status: 'applied', resourceIds: ['note_1', 'note_2'], revisions: { note_1: 2, note_2: 5 } },
        2,
      ),
    ])
    expect(multi!.resultNote).toBe('note_1、note_2 · 版本 2/5')

    const [nested] = projectToolActions([
      proposed({ actionId: 'act_2', tool: 'note.patch' }, 1),
      result(
        {
          actionId: 'act_2',
          ok: true,
          status: 'applied',
          result: JSON.stringify({ note: { id: 'note_9', title: '实验记录', revision: 7 } }),
        },
        2,
      ),
    ])
    expect(nested!.resultNote).toBe('「实验记录」')
  })

  it('没有 resourceIds/revisions 时不给假的“结果”', () => {
    const [action] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      result({ actionId: 'act_1', status: 'applied' }, 2),
    ])
    expect(action!.status).toBe('applied')
    expect(action!.resultNote).toBeNull()
  })
})

describe('真实后端顺序：confirmed 必须能被后来的终态推进', () => {
  it('proposed → confirmed → applied：最终是完成', () => {
    const [action] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      result({ actionId: 'act_1', tool: 'note.patch', status: 'confirmed' }, 2),
      result(
        {
          actionId: 'act_1',
          tool: 'note.patch',
          status: 'applied',
          resourceIds: ['note_1'],
          revisions: { note_1: 4 },
        },
        3,
      ),
    ])
    expect(action!.status).toBe('applied')
    expect(action!.resultNote).toBe('note_1 · 版本 4')
    expect(describeActionState(action!).label).toBe('改动已完成')
  })

  it('proposed → confirmed → failed：最终是没有完成', () => {
    const [action] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      result({ actionId: 'act_1', status: 'confirmed' }, 2),
      result({ actionId: 'act_1', status: 'failed', error: 'REVISION_CONFLICT' }, 3),
    ])
    expect(action!.status).toBe('failed')
    expect(action!.detail).toBe('REVISION_CONFLICT')
  })

  it('终态不会被后来到达的旧状态覆盖（applied 之后又来 confirmed）', () => {
    const [action] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      result({ actionId: 'act_1', status: 'applied' }, 2),
      result({ actionId: 'act_1', status: 'confirmed' }, 3),
    ])
    expect(action!.status).toBe('applied')
  })

  it('同级的两个终态不来回跳（第一条终态为准）', () => {
    const [action] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      result({ actionId: 'act_1', status: 'applied' }, 2),
      result({ actionId: 'act_1', status: 'failed' }, 3),
    ])
    expect(action!.status).toBe('applied')
  })

  it('先 rejected 后 applied（服务端不一致时）：执行事实优先于决定事实', () => {
    const [action] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      result({ actionId: 'act_1', status: 'rejected' }, 2),
      result({ actionId: 'act_1', status: 'applied' }, 3),
    ])
    expect(action!.status).toBe('applied')
  })

  it('本地 confirm 响应 + 事件 confirmed + 事件 applied 三者合起来仍是完成', () => {
    const [action] = projectToolActions(
      [
        proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
        result({ actionId: 'act_1', status: 'confirmed' }, 2),
        result({ actionId: 'act_1', status: 'applied' }, 3),
      ],
      new Map([['act_1', { status: 'confirmed' }]]),
    )
    expect(action!.status).toBe('applied')
    expect(action!.factSource).toBe('run-event')
  })
})
