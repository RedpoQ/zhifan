/**
 * 工具提议的读取与失败文案。
 *
 * 背景（`docs/ux/STATE_MATRIX.md` §1.6）：run 可以进入 `awaiting_confirmation`，
 * action 有 `proposed → confirmed / rejected → applied`，但**UI 从未渲染过它**。
 * 这一层只做两件事：
 *
 * 1. 从 run 事件流里读出「等待用户确认的提议」——`tool_proposed` 事件；
 * 2. 把接受/拒绝的失败码翻成能据此行动的一句中文。
 *
 * 边界：
 * - 不推断权限、不替前端决定「这个工具能不能执行」：能否执行是服务端策略事实；
 * - 不从 `arguments` 里提取结论或学习判定；摘要只是给人看的一行文本；
 * - 确认标识只有一个来源：事件 payload 的 `actionId`。没有它就不显示可点的按钮
 *   （详见报告的「后端依赖」：目前没有一个读取 run 待确认动作的接口）。
 */

import type { AgentApiError, AgentEvent } from '@/lib/clients/agent'

/** 一项等待用户确认的工具提议。 */
export type PendingToolAction = {
  /** 服务端签发的动作标识（`act_…`）；为空表示事件没有给出可确认的动作。 */
  actionId: string
  tool: string | null
  /** 一行参数摘要，仅用于让人判断「它在做什么」。 */
  summary: string
}

const SUMMARY_LIMIT = 160

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function readString(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value.trim() : null
}

/**
 * 动作标识：`payload.actionId` 是唯一约定，同时容忍 `payload.action.actionId`
 * （`ActionRecord` 的常见线包形状）。两条都读不到就是「这次提议没有可确认的标识」。
 */
function readActionId(payload: Record<string, unknown>): string {
  const direct = readString(payload.actionId)
  if (direct) return direct
  const nested = payload.action
  if (isRecord(nested)) {
    const id = readString(nested.actionId) ?? readString(nested.id)
    if (id) return id
  }
  return ''
}

/** 参数摘要：一行、有上限，不把整段 payload 塞进面板。 */
function summarizeArguments(value: unknown): string {
  if (value === undefined || value === null) return ''
  let text: string
  try {
    text = typeof value === 'string' ? value : JSON.stringify(value)
  } catch {
    text = ''
  }
  if (!text) return ''
  const singleLine = text.replace(/\s+/g, ' ').trim()
  return singleLine.length > SUMMARY_LIMIT ? `${singleLine.slice(0, SUMMARY_LIMIT)}…` : singleLine
}

/**
 * 读出当前事件流里**还没被本端处理过**的提议（顺序保留）。
 *
 * 同一个动作只出现一次；`resolvedActionIds` 是本端已经接受/拒绝过的标识——事件流
 * 是服务端事实、不会因为本端处理而改变，所以去重靠这个显式集合。
 */
export function readPendingToolActions(
  events: readonly AgentEvent[],
  resolvedActionIds: ReadonlySet<string> = new Set(),
): PendingToolAction[] {
  const seen = new Set<string>()
  const out: PendingToolAction[] = []
  for (const event of events) {
    if (event.type !== 'tool_proposed') continue
    const payload = isRecord(event.payload) ? event.payload : {}
    const actionId = readActionId(payload)
    // 没有标识的提议也要显示（它是「模型想做什么」的事实），只是不能在这里确认。
    const key = actionId || `call:${readString(payload.callId) ?? event.seq}`
    if (seen.has(key) || (actionId && resolvedActionIds.has(actionId))) continue
    seen.add(key)
    out.push({
      actionId,
      tool: readString(payload.tool),
      summary: summarizeArguments(payload.arguments),
    })
  }
  return out
}

/** 工具名 → 用户能看懂的一句话（未知工具原样显示，不编名字）。 */
export function describeTool(tool: string | null): string {
  if (!tool) return '一个会改动内容的动作'
  switch (tool) {
    case 'note.create':
      return '新建笔记'
    case 'note.patch':
      return '修改笔记'
    case 'note.delete':
      return '删除笔记'
    case 'goal.create':
      return '新建学习目标'
    case 'goal.update':
      return '修改学习目标'
    case 'plan.propose':
      return '提出计划草案'
    case 'plan.apply':
      return '采纳计划'
    case 'review.schedule':
      return '安排复习'
    case 'artifact.create':
      return '生成教学内容卡'
    case 'activity.record':
      return '记录学习活动'
    default:
      return tool
  }
}

/**
 * 接受/拒绝失败的用户文案。
 *
 * 三种必须说清楚的事实（任务要求）：授权过期、已被使用（一次性授权 + 已处理过的
 * 提议）、scope/目标不匹配。其余码沿用同一套「没有执行任何写入」的说法，不把
 * 后端英文丢掉当文案。
 */
export function describeActionFailure(reason: unknown): string {
  const error = reason as Partial<AgentApiError> | null
  const code = typeof error?.code === 'string' ? error.code : null
  const detailReason = typeof error?.reason === 'string' ? error.reason : null
  switch (code) {
    case 'AUTHORIZATION_REQUIRED':
      switch (detailReason) {
        case 'expired':
          return '这次确认已经过期（授权有时限）：没有执行任何改动。请让教练重新发起这个动作。'
        case 'consumed':
          return '这次确认已经被使用过（授权只能用一次）：没有再次执行。需要的话请重新确认。'
        case 'scope_mismatch':
        case 'category_mismatch':
        case 'run_mismatch':
          return '这次确认与当前动作或目标不匹配：没有执行任何改动。请重新发起并确认最新的一条。'
        case 'missing':
        case 'unknown':
          return '这次确认的授权已失效：没有执行任何改动。请重新发起这个动作。'
        default:
          return '这次确认没有通过授权校验：没有执行任何改动。'
      }
    case 'STALE_CONTEXT':
      return '这个提议已经处理过了（已确认或已拒绝），不能重复处理。'
    case 'RESOURCE_NOT_FOUND':
      return '这个工具提议在本地服务里找不到了（可能已被清理）；可以请教练重新发起。'
    case 'RUN_CANCELLED':
    case 'RUN_INTERRUPTED':
      return '这次运行已经结束，提议不能再处理。'
    case 'tool_not_allowed':
      return '当前策略不再允许这个工具，提议没有执行。'
    default:
      // 带 code 的错误来自后端：服务端英文不是用户文案，退回一句中文。
      if (code) return '处理这个提议失败，请稍后重试；没有执行改动。'
      if (reason instanceof Error && reason.message) return reason.message
      return '处理这个提议失败，请稍后重试'
  }
}
