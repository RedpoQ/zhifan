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

describe('笔记提议：确认前可核对的变更预览（锁定接口）', () => {
  const LONG_BODY = [
    '## /26 的可用主机数',
    '',
    '一个 /26 有 64 个地址，扣掉网络地址与广播地址后剩 62 个可用主机地址。',
    '关键是把「地址数」和「可用主机数」分开说，否则结论会被读成 64。',
    '证据边界：这里只讨论 IPv4 单播子网，不涉及 VLSM 与超网。',
    '（' + '补充说明。'.repeat(20) + '）',
  ].join('\n')

  it('note.create：给可见标题与完整正文，而不是截断的 JSON', () => {
    const [action] = projectToolActions([
      proposed({
        actionId: 'act_note_1',
        tool: 'note.create',
        arguments: { title: '子网划分复盘', body: LONG_BODY },
      }),
    ])

    expect(action!.preview).toEqual({
      kind: 'note-create',
      title: '子网划分复盘',
      body: LONG_BODY,
    })
    if (action!.preview?.kind !== 'note-create') throw new Error('expected note-create preview')
    // 全文都在，换行也保留（不是 160 字单行摘要）。
    expect(action!.preview.body.length).toBe(LONG_BODY.length)
    expect(action!.preview.body).toContain('\n\n')
    expect(action!.preview.body).not.toContain('…')
    expect(action!.status).toBe('proposed')
    expect(actionsAwaitingConfirmation([action!])).toHaveLength(1)
  })

  it('note.patch：只列真正要改的字段，并带上基于版本', () => {
    const [action] = projectToolActions([
      proposed({
        actionId: 'act_note_2',
        tool: 'note.patch',
        arguments: {
          noteId: 'note_1',
          expectedRevision: 4,
          patch: { body: '新的正文：/26 有 62 个可用主机地址。' },
        },
        target: { resourceId: 'note_1', expectedRevision: 4 },
      }),
    ])

    expect(action!.preview).toEqual({
      kind: 'note-patch',
      noteId: 'note_1',
      expectedRevision: 4,
      fields: [{ field: 'body', value: '新的正文：/26 有 62 个可用主机地址。' }],
    })
  })

  it('note.patch：标题与正文都改时两个字段都在（顺序固定）', () => {
    const [action] = projectToolActions([
      proposed({
        actionId: 'act_note_3',
        tool: 'note.patch',
        arguments: {
          noteId: 'note_1',
          expectedRevision: 2,
          patch: { title: '新的标题', body: '新的正文' },
        },
        target: { resourceId: 'note_1', expectedRevision: 2 },
      }),
    ])
    expect(action!.preview?.kind).toBe('note-patch')
    if (action!.preview?.kind !== 'note-patch') throw new Error('expected note-patch preview')
    expect(action!.preview.fields).toEqual([
      { field: 'title', value: '新的标题' },
      { field: 'body', value: '新的正文' },
    ])
  })

  it('note.patch：清空字段也照实显示（空串不是「没改」）', () => {
    const [action] = projectToolActions([
      proposed({
        actionId: 'act_note_4',
        tool: 'note.patch',
        arguments: { noteId: 'note_1', expectedRevision: 1, patch: { title: '' } },
        target: { resourceId: 'note_1', expectedRevision: 1 },
      }),
    ])
    if (action!.preview?.kind !== 'note-patch') throw new Error('expected note-patch preview')
    expect(action!.preview.fields).toEqual([{ field: 'title', value: '' }])
  })

  it('note.patch 没有 target 时仍按 arguments 建预览（版本不猜）', () => {
    const [action] = projectToolActions([
      proposed({
        actionId: 'act_note_5',
        tool: 'note.patch',
        arguments: { noteId: 'note_7', patch: { body: '正文' } },
      }),
    ])
    if (action!.preview?.kind !== 'note-patch') throw new Error('expected note-patch preview')
    expect(action!.preview.noteId).toBe('note_7')
    expect(action!.preview.expectedRevision).toBeNull()
  })

  it('旧事件（没有 arguments）没有预览，也不会编内容', () => {
    const [action] = projectToolActions([
      proposed({
        actionId: 'act_note_6',
        tool: 'note.create',
        target: { resourceId: 'note_1', expectedRevision: 3 },
      }),
    ])
    expect(action!.preview).toBeNull()
    // 目标/版本仍然显示（没有内容可预览时至少让人知道改哪一份）。
    expect(action!.target).toEqual({ resourceId: 'note_1', expectedRevision: 3 })
  })

  it('其他工具不做预览（保持摘要），不猜它们的语义', () => {
    const [action] = projectToolActions([
      proposed({ actionId: 'act_x', tool: 'plan.apply', arguments: { planId: 'p1' } }),
    ])
    expect(action!.preview).toBeNull()
    expect(action!.summary).toContain('planId')
  })

  it('预览不随执行结果消失（完成之后仍能核对自己同意了什么）', () => {
    const [action] = projectToolActions([
      proposed({ actionId: 'act_note_7', tool: 'note.create', arguments: { title: 'T', body: 'B' } }, 1),
      result({ actionId: 'act_note_7', status: 'applied', resourceIds: ['note_1'], revisions: { note_1: 1 } }, 2),
    ])
    expect(action!.status).toBe('applied')
    expect(action!.preview).toEqual({ kind: 'note-create', title: 'T', body: 'B' })
  })
})

describe('checkpoint 57feef91：结果事件的两个补充形状', () => {
  it('failed 带 error{code,message}：显示可读原因，没有 message 时退回错误码', () => {
    const [withMessage] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      result(
        {
          actionId: 'act_1',
          tool: 'note.patch',
          status: 'failed',
          error: { code: 'REVISION_CONFLICT', message: '笔记已经被改过了（服务端 revision 4）' },
        },
        2,
      ),
    ])
    expect(withMessage!.status).toBe('failed')
    expect(withMessage!.detail).toBe('笔记已经被改过了（服务端 revision 4）')

    const [codeOnly] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      result(
        { actionId: 'act_1', tool: 'note.patch', status: 'failed', error: { code: 'REVISION_CONFLICT' } },
        2,
      ),
    ])
    expect(codeOnly!.detail).toBe('REVISION_CONFLICT')
  })

  it('只带 callId 的 runtime 遥测结果不参与动作投影（有 actionId 的提议保持原状）', () => {
    const [action] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch', callId: 'call_runtime_1' }, 1),
      result({ callId: 'call_runtime_1', ok: true, status: 'applied' }, 2),
    ])
    // 事件里没有 actionId：这条是模型遥测，不是这个动作的结果。
    expect(action!.status).toBe('proposed')
    expect(action!.linkedBy).toBeNull()
  })

  it('重复确认（409 STALE_CONTEXT/not_proposed）有可见说明，且按钮不再出现', () => {
    // 投影层只负责状态；重复确认的文案由 describeActionFailure 给出。
    const error = new AgentApiError(
      'action act_1 is confirmed',
      'STALE_CONTEXT',
      409,
      'not_proposed',
    )
    expect(describeActionFailure(error)).toContain('已经处理过')
  })
})

describe('运行终态后的草稿、未回执与已提交', () => {
  it('未确认提议在终态运行上读成未提交草稿，不再读成等你确认', () => {
    const [draft] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
    ])
    expect(describeActionState(draft!, { runTerminal: true })).toMatchObject({
      tone: 'info',
    })
    expect(describeActionState(draft!, { runTerminal: true }).label).toContain('草稿')
    expect(describeActionState(draft!, { runTerminal: true }).label).not.toContain('等你确认')
    expect(describeActionState(draft!).label).toBe('等你确认')
  })

  it('已确认但无回执：终态时说明没有执行结果，不读成等待改动结果', () => {
    const [confirmed] = projectToolActions(
      [proposed({ actionId: 'act_1', tool: 'note.patch' }, 1)],
      new Map([['act_1', { status: 'confirmed' as const }]]),
    )
    const settled = describeActionState(confirmed!, { runTerminal: true })
    expect(settled.label).toContain('没有拿到执行结果')
    expect(settled.label).not.toContain('等待改动结果')
    expect(settled.tone).toBe('info')
  })

  it('终态但事件还没读全：不把没看到 applied 说成没有执行结果', () => {
    const [draft] = projectToolActions([proposed({ actionId: 'act_1', tool: 'note.patch' }, 1)])
    const incompleteDraft = describeActionState(draft!, {
      runTerminal: true,
      eventsComplete: false,
    })
    expect(incompleteDraft.label).toContain('暂时不能判断')
    expect(incompleteDraft.label).not.toContain('未提交')

    const [confirmed] = projectToolActions(
      [proposed({ actionId: 'act_1', tool: 'note.patch' }, 1)],
      new Map([['act_1', { status: 'confirmed' as const }]]),
    )
    const incomplete = describeActionState(confirmed!, {
      runTerminal: true,
      eventsComplete: false,
    })
    expect(incomplete.label).toContain('暂时不能判断')
    expect(incomplete.label).not.toContain('没有拿到执行结果')
    expect(incomplete.tone).toBe('info')

    const [applied] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      result({ actionId: 'act_1', ok: true, status: 'applied' }, 2),
    ])
    expect(
      describeActionState(applied!, { runTerminal: true, eventsComplete: false }).label,
    ).toBe('改动已完成')
  })

  it('applied 在终态运行上仍是已提交，不被终态改写', () => {
    const [applied] = projectToolActions([
      proposed({ actionId: 'act_1', tool: 'note.patch' }, 1),
      result({ actionId: 'act_1', ok: true, status: 'applied' }, 2),
    ])
    expect(describeActionState(applied!, { runTerminal: true }).label).toBe('改动已完成')
  })

  it('没有 actionId 的运行时遥测在终态仍只是观测记录，不伪装成动作草稿', () => {
    const [telemetry] = projectToolActions([
      proposed({ callId: 'call_1', tool: 'note.patch' }, 1),
    ])
    expect(
      describeActionState(telemetry!, { runTerminal: true }).label,
    ).toContain('不需要在这里确认')
  })
})
