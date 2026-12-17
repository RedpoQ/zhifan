/**
 * 工具提议 → **服务端事实投影**。
 *
 * 这一层不做任何「本地记账」：每个动作的状态都来自两类事实之一，除此之外没有第三条来源。
 *
 * | 事实 | 来源 | 能证明什么 |
 * | --- | --- | --- |
 * | 提议 | `tool_proposed` 事件 | 模型想做什么；`payload.actionId` 是**唯一**可确认标识 |
 * | 执行结果 | `tool_result` 事件（`actionId` / `ok` / `status` / `result`） | 执行成功、已执行过、失败、已确认/已拒绝 |
 * | 用户决定 | `POST /agent/actions/{id}/confirm` / `/reject` 的 HTTP 响应 | 已确认**待执行**、已拒绝 |
 *
 * 服务端事实（2026-11-24 协议对齐，前端只消费、不生产）：
 * - `ActionDispatcher.propose` 在同一事务里写 `tool_proposed`，
 *   payload 为 `{actionId, tool, target?: {resourceId, expectedRevision}}`；
 * - `confirm` / `reject` 也各落一条 `tool_result`，payload 为
 *   `{actionId, tool, status: 'confirmed' | 'rejected'}`；旧 HTTP 响应保留；
 * - **pending 的唯一来源是 dispatcher**：没有 `actionId` 的 `tool_proposed` 是运行时
 *   调用遥测（`callId`），不是可确认提议，这里只按观测展示，绝不给确认按钮。
 *
 * 三条硬约束：
 * 1. **`callId` 永不参与命令。** 它只用于展示与遥测关联（`linkedBy: 'callId'`），
 *    也绝不当作 `actionId` 发给 confirm/reject；没有 `actionId` 的动作不出现可点按钮。
 * 2. **confirm 的 200 不等于「改好了」。** 裸授权 confirm 只签发一次性 grant，
 *    所以最多投影为 `confirmed`（已确认，待执行结果）。`applied`/`already_applied`
 *    只能来自服务端执行结果（`tool_result` 的显式 status，或 ok 观测）。
 * 3. **旧后端照常工作。** 事件缺少 `actionId` / `status` / `ok` 时退回 `proposed`，
 *    不抛错、不猜、不把缺失字段当成成功。
 *
 * 超出本层的事（明确不做）：不新增接口、不推断权限、不判断写入是否安全、
 * 不从参数里提取学习结论。Learning 语义与 Evidence 判定都在服务端。
 */

import type { AgentApiError, AgentEvent } from '@/lib/clients/agent'

/** 一个动作在服务端事实下可能处的状态。 */
export type ToolActionStatus =
  | 'proposed'
  | 'confirmed'
  | 'rejected'
  | 'applied'
  | 'already_applied'
  | 'failed'

/** 状态由哪一类事实支撑（UI 据此决定说什么，测试据此断言不越界）。 */
export type ToolActionFact = 'run-event' | 'confirm-response' | 'reject-response'

/** confirm/reject 的响应事实：只记录「服务端收下了这个决定」，不含执行结果。 */
export type ToolActionOutcome = {
  status: 'confirmed' | 'rejected' | 'uncertain'
  /** 服务端回报的拒绝状态（`reject` 响应里的 `status`），用于核对是 rejected。 */
  serverStatus?: string | null
}

/** 动作要写的对象（服务端派遣时记录，`expectedRevision` 是写入基线）。 */
export type ToolActionTarget = {
  resourceId: string
  expectedRevision: number | null
}

/**
 * 确认前必须能核对的内容预览。
 *
 * 只用服务端**校验后**的 `payload.arguments`（不是原始模型参数，也不含授权引用）：
 * `note.create` 给可见标题与完整正文，`note.patch` 给具体要改的字段与新值。
 * 摘要式的 160 字 JSON 不能替代它——用户不能在看不到全文的情况下同意一次写入。
 */
export type ToolActionPreview =
  | { kind: 'note-create'; title: string; body: string }
  | {
      kind: 'note-patch'
      noteId: string | null
      expectedRevision: number | null
      /** 只列真正要改的字段；`title`/`body` 与领域 patch 同名。 */
      fields: { field: 'title' | 'body'; value: string }[]
    }

/** 渲染与断言用的一条动作事实。 */
export type ToolActionView = {
  /** 渲染键：有 `actionId` 用它，否则退到 `call:<callId>` / `proposed@<seq>`。 */
  key: string
  /** 服务端签发的动作标识；空串 = 服务端没有给出，这一条不可确认。 */
  actionId: string
  /** 调用标识：**仅**展示与遥测关联，永不用于命令。 */
  callId: string | null
  tool: string | null
  /** 一行参数摘要（非笔记工具的兜底展示；笔记用 `preview`）。 */
  summary: string
  /** 可核对的变更预览；没有校验后参数（旧事件/其他工具）时为 null。 */
  preview: ToolActionPreview | null
  /** 要写哪一份内容、基于哪个版本（服务端 `target`；旧事件没有就是 null）。 */
  target: ToolActionTarget | null
  status: ToolActionStatus
  factSource: ToolActionFact
  /** 失败原因 / 拒绝说明（服务端原文或按错误码翻译），只展示。 */
  detail: string | null
  /** 执行完成时服务端回报的写入结果摘要（如笔记标题/资源 id），只展示。 */
  resultNote: string | null
  /** 结果事件是通过哪个字段关联上的：`actionId` 是决定性关联，`callId` 只用于展示。 */
  linkedBy: 'actionId' | 'callId' | null
  /** confirm/reject 响应显示「不确定是否送达」时置真（UI 必须谨慎措辞）。 */
  requestUncertain: boolean
}

const SUMMARY_LIMIT = 160

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function readString(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value.trim() : null
}

/** 正文类文本：保留换行与前导空白（预览要逐字核对），但不接受非字符串。 */
function readText(value: unknown): string | null {
  return typeof value === 'string' ? value : null
}

function parseMaybeJson(value: unknown): unknown {
  if (typeof value !== 'string') return value
  const trimmed = value.trim()
  if (!trimmed.startsWith('{') && !trimmed.startsWith('[')) return value
  try {
    return JSON.parse(trimmed)
  } catch {
    return value
  }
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
 * 动作标识：**只**认服务端给的 `payload.actionId`（以及 `payload.action.actionId`
 * 这一种线包形状）。`callId` 不在此处兜底——那是命令注入风险，不是兼容性问题。
 */
function readActionId(payload: Record<string, unknown>): string {
  const direct = readString(payload.actionId)
  if (direct) return direct
  const nested = payload.action
  if (isRecord(nested)) {
    const id = readString(nested.actionId)
    if (id) return id
  }
  return ''
}

/** 服务端校验后的参数；也容忍包在 `payload.action.arguments` 里的一种线包形状。 */
function readArguments(payload: Record<string, unknown>): Record<string, unknown> | null {
  if (isRecord(payload.arguments)) return payload.arguments
  const nested = payload.action
  if (isRecord(nested) && isRecord(nested.arguments)) return nested.arguments
  return null
}

function readExpectedRevision(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 1 ? value : null
}

/**
 * 从校验后参数构建变更预览。只覆盖本切片批准的两个笔记工具；其他工具返回 null，
 * 保持原有摘要展示，不猜它们的语义。
 */
function readPreview(
  tool: string | null,
  payload: Record<string, unknown>,
  target: ToolActionTarget | null,
): ToolActionPreview | null {
  const argumentsValue = readArguments(payload)
  if (!argumentsValue) return null
  if (tool === 'note.create') {
    const title = readText(argumentsValue.title)
    const body = readText(argumentsValue.body)
    if (title === null && body === null) return null
    return { kind: 'note-create', title: title ?? '', body: body ?? '' }
  }
  if (tool === 'note.patch') {
    const patch = isRecord(argumentsValue.patch) ? argumentsValue.patch : null
    if (!patch) return null
    const fields: { field: 'title' | 'body'; value: string }[] = []
    const title = readText(patch.title)
    const body = readText(patch.body)
    if (title !== null) fields.push({ field: 'title', value: title })
    if (body !== null) fields.push({ field: 'body', value: body })
    if (fields.length === 0) return null
    return {
      kind: 'note-patch',
      noteId: readString(argumentsValue.noteId) ?? target?.resourceId ?? null,
      expectedRevision:
        readExpectedRevision(argumentsValue.expectedRevision) ?? target?.expectedRevision ?? null,
      fields,
    }
  }
  return null
}

function readTarget(payload: Record<string, unknown>): ToolActionTarget | null {
  const raw = payload.target
  if (!isRecord(raw)) return null
  const resourceId = readString(raw.resourceId)
  if (!resourceId) return null
  const revision = raw.expectedRevision
  return {
    resourceId,
    expectedRevision: typeof revision === 'number' && Number.isInteger(revision) ? revision : null,
  }
}

function normalizeStatus(value: string | null): ToolActionStatus | null {
  if (!value) return null
  switch (value.toLowerCase()) {
    case 'applied':
      return 'applied'
    case 'already_applied':
    case 'already-applied':
    case 'alreadyapplied':
      return 'already_applied'
    case 'rejected':
      return 'rejected'
    case 'failed':
    case 'error':
      return 'failed'
    case 'proposed':
      return 'proposed'
    case 'confirmed':
      return 'confirmed'
    default:
      return null
  }
}

/** 从 `tool_result` 的 payload 里读出执行事实。 */
/**
 * 执行结果的“改了哪份内容”摘要。
 *
 * 两种服务端形状都要读：
 * - 新协议在 `tool_result.payload` 顶层给 `{resourceIds, revisions}`；
 * - 笔记等 handler 把它们放在 `payload.result`（JSON 字符串）里，并带 `note` 标题。
 * 只汇总服务端给的标识/版本，不推断语义。
 */
function readResultNote(payload: Record<string, unknown>, result: unknown): string | null {
  const record = isRecord(result) ? result : null
  const note = record && isRecord(record.note) ? record.note : null
  const title = note ? readString(note.title) : null

  const idsSource = Array.isArray(payload.resourceIds)
    ? payload.resourceIds
    : Array.isArray(record?.resourceIds)
      ? record.resourceIds
      : []
  const ids = idsSource.filter((item): item is string => typeof item === 'string')

  const revisionsSource = isRecord(payload.revisions)
    ? payload.revisions
    : isRecord(record?.revisions)
      ? record.revisions
      : null
  const revisions = revisionsSource ?? {}
  const revisionKeys = Object.keys(revisions)
  const numbers = [
    ...new Set(
      Object.values(revisions).filter((value): value is number => typeof value === 'number'),
    ),
  ]

  const shownIds = ids.length ? ids : revisionKeys
  const parts: string[] = []
  if (title) parts.push(`「${title}」`)
  if (shownIds.length) parts.push(shownIds.join('、'))
  if (numbers.length) parts.push(`版本 ${numbers.join('/')}`)
  return parts.length ? parts.join(' · ') : null
}

type ObservedPayload = {
  /** 服务端显式 status（`payload.status` 或内嵌 `result.status`）。 */
  explicit: ToolActionStatus | null
  /** `ok` 观测（旧后端/运行时形状）。 */
  ok: boolean | null
  detail: string | null
  resultNote: string | null
}

function observeResult(payload: Record<string, unknown>): ObservedPayload {
  const parsed = parseMaybeJson(payload.result)
  const parsedRecord = isRecord(parsed) ? parsed : null

  // 显式 status 优先：`payload.status` 是接口契约，`result.status` 是写入回执。
  const explicit =
    normalizeStatus(readString(payload.status)) ?? normalizeStatus(readString(parsedRecord?.status))
  const ok = typeof payload.ok === 'boolean' ? payload.ok : null

  const errorValue = payload.error ?? parsedRecord?.error
  const errorRecord = isRecord(errorValue) ? errorValue : null
  const failed = explicit === 'failed' || ok === false
  // `failed` 的 `error` 可能是 `{code, message}`（重核失败/修订冲突）或字符串。
  // 有可读 message 就用它，否则退回错误码；两者都没有才用外层 message。
  const detail =
    readString(errorValue) ??
    (errorRecord
      ? readString(errorRecord.message) ??
        readString(errorRecord.code) ??
        readString(errorRecord.reason)
      : null) ??
    (failed ? readString(payload.message) ?? readString(parsedRecord?.message) : null)

  const completed = explicit === 'applied' || explicit === 'already_applied'
  return {
    explicit,
    ok,
    detail,
    resultNote: completed ? readResultNote(payload, parsed) : null,
  }
}

/**
 * 投影：把一次 run 的事件（+ 本端 confirm/reject 的响应事实）变成可渲染的动作列表。
 *
 * 顺序按首次出现保留；同一个 `actionId` 只出现一次（重复的 `tool_proposed` 合并）。
 * 结果事件的关联顺序：先按 `actionId`（决定性），没有才退到 `callId`（仅展示）。
 */
export function projectToolActions(
  events: readonly AgentEvent[],
  outcomes: ReadonlyMap<string, ToolActionOutcome> = new Map(),
): ToolActionView[] {
  type Draft = ToolActionView & { seq: number }
  /** 状态层级：执行事实 > 决定事实 > 提议。高层的状态不会被低层的覆盖。 */
  const rank: Record<ToolActionStatus, number> = {
    proposed: 0,
    confirmed: 1,
    rejected: 1,
    applied: 2,
    already_applied: 2,
    failed: 2,
  }
  const drafts: Draft[] = []
  const byActionId = new Map<string, Draft>()
  const byCallId = new Map<string, Draft>()
  const results: { actionId: string; callId: string | null; observed: ObservedPayload }[] = []

  for (const event of events) {
    const payload = isRecord(event.payload) ? event.payload : {}
    if (event.type === 'tool_proposed') {
      const actionId = readActionId(payload)
      const callId = readString(payload.callId)
      if (actionId && byActionId.has(actionId)) continue
      if (!actionId && callId && byCallId.has(callId)) continue
      const tool = readString(payload.tool)
      const target = readTarget(payload)
      const draft: Draft = {
        seq: event.seq,
        key: actionId
          ? `action:${actionId}`
          : callId
            ? `call:${callId}`
            : `proposed@${event.seq}`,
        actionId,
        callId,
        tool,
        summary: summarizeArguments(payload.arguments),
        preview: readPreview(tool, payload, target),
        target,
        status: 'proposed',
        factSource: 'run-event',
        detail: null,
        resultNote: null,
        linkedBy: null,
        requestUncertain: false,
      }
      drafts.push(draft)
      if (actionId) byActionId.set(actionId, draft)
      else if (callId) byCallId.set(callId, draft)
      continue
    }
    if (event.type === 'tool_result') {
      results.push({
        actionId: readActionId(payload),
        callId: readString(payload.callId),
        observed: observeResult(payload),
      })
    }
  }

  /**
   * 按服务端事件顺序合并结果，而不是「第一条结果就封住」。
   *
   * 真实顺序是 `proposed → tool_result(confirmed) → tool_result(applied)`：先有的
   * 只是「已确认」，后来的执行事实必须能把它推进到终态。规则：
   * - 只在**更高层**的状态到来时替换（执行事实 > 决定事实 > 提议）；
   * - 终态不会被随后到达的旧/低层状态覆盖（`applied` 之后再见到 `confirmed` 仍是完成）；
   * - 有 `actionId` 的动作，写入成功**只**接受显式 `applied`/`already_applied`；
   *   `ok: true` 只对没有 `actionId` 的运行时遥测成立（那是观测，不是写入凭据）。
   * - `ok: false` 表示这次工具调用失败，两种动作都按失败处理。
   */
  for (const result of results) {
    const target =
      (result.actionId ? byActionId.get(result.actionId) : undefined) ??
      (result.callId ? byCallId.get(result.callId) : undefined) ??
      null
    if (!target) continue

    const observed: ToolActionStatus | null = result.observed.explicit
      ? result.observed.explicit
      : result.observed.ok === false
        ? 'failed'
        : result.observed.ok === true && !target.actionId
          ? 'applied'
          : null
    if (!observed) continue
    // 同级或更低级的状态不覆盖已有事实（终态稳定，且不来回跳）。
    if (rank[observed] <= rank[target.status]) continue

    target.status = observed
    target.factSource = 'run-event'
    target.detail = result.observed.detail
    target.resultNote = result.observed.resultNote
    target.linkedBy = result.actionId ? 'actionId' : 'callId'
  }

  for (const draft of drafts) {
    // 事件已经给出决定或执行事实时，HTTP 响应记录不再参与（事件是更强的同一事实）。
    if (draft.status !== 'proposed') continue
    const outcome = draft.actionId ? outcomes.get(draft.actionId) : undefined
    if (!outcome) continue
    if (outcome.status === 'uncertain') {
      draft.requestUncertain = true
      continue
    }
    draft.status = outcome.status
    draft.factSource = outcome.status === 'rejected' ? 'reject-response' : 'confirm-response'
  }

  // 逐字段输出：`seq` 只是内部排序/去重用的，不属于对外事实。
  return drafts.map((draft) => ({
    key: draft.key,
    actionId: draft.actionId,
    callId: draft.callId,
    tool: draft.tool,
    summary: draft.summary,
    preview: draft.preview,
    target: draft.target,
    status: draft.status,
    factSource: draft.factSource,
    detail: draft.detail,
    resultNote: draft.resultNote,
    linkedBy: draft.linkedBy,
    requestUncertain: draft.requestUncertain,
  }))
}

/** 还需要用户决定的动作：有 `actionId` 且服务端事实仍是 `proposed`。 */
export function actionsAwaitingConfirmation(views: readonly ToolActionView[]): ToolActionView[] {
  return views.filter((view) => view.status === 'proposed' && Boolean(view.actionId))
}

const USER_DATA_TOOL_PREFIXES = ['note.', 'goal.', 'plan.', 'review.', 'artifact.', 'activity.']

/**
 * 面向学习者展示的工具动作过滤：
 * - 带服务端 `actionId` 的确认提议始终展示；
 * - 无 `actionId` 的运行时遥测中，只展示会改动用户学习数据的动作（笔记、目标、计划、复习、卡片、记录），
 *   静默隐藏内部 `skill` 调度或只读/辅助工具调用，避免向学习者暴露原始 JSON 调试卡。
 */
export function isLearnerVisibleToolAction(view: ToolActionView): boolean {
  if (view.actionId) return true
  if (!view.tool) return false
  const normalized = view.tool.trim().toLowerCase()
  return USER_DATA_TOOL_PREFIXES.some((prefix) => normalized.startsWith(prefix))
}

/**
 * 状态 → 学习语言的一句话。
 *
 * 措辞原则：说的是「你的笔记/学习记录会怎样」，不是「action 状态机现在在哪」。
 * 不确定的事（`requestUncertain`）必须说「不确定」，不能说成已完成或已拒绝。
 * 运行已终态时（`runTerminal`），未确认的提议只是未提交草稿，已确认但没有
 * 回执的动作不会自动重试；两者都不能读成「还在等结果」。
 *
 * 这些结论都建立在**事件读全**的前提下（`eventsComplete`，缺省按已读全处理）：
 * 终态刚被观察到时事件流可能还缺最后一段，没读全就不能把「没看到 applied」说成
 * 「确认没有带来执行结果」（PR #860 W2）。
 */
export function describeActionState(
  view: ToolActionView,
  options: { runTerminal?: boolean; eventsComplete?: boolean } = {},
): {
  label: string
  tone: 'waiting' | 'working' | 'done' | 'failed' | 'declined' | 'info'
} {
  const runTerminal = options.runTerminal === true
  const eventsComplete = options.eventsComplete !== false
  const settledTerminal = runTerminal && eventsComplete
  switch (view.status) {
    case 'proposed':
      // 没有 actionId 的提议来自运行时遥测（callId），不是需要用户在中心确认的提议。
      if (!view.actionId) {
        return { label: '工具调用记录（不需要在这里确认）', tone: 'info' }
      }
      if (runTerminal && !eventsComplete) {
        return {
          label: '运行已结束，但事件记录还没读全：暂时不能判断这条提议有没有执行',
          tone: 'info',
        }
      }
      return settledTerminal
        ? { label: '提议草稿未提交，不会再执行', tone: 'info' }
        : { label: '等你确认', tone: 'waiting' }
    case 'confirmed':
      if (runTerminal && !eventsComplete) {
        return {
          label: '运行已结束，但事件记录还没读全：暂时不能判断这次确认有没有写入（不会自动重试）',
          tone: 'info',
        }
      }
      return settledTerminal
        ? { label: '已确认，但没有拿到执行结果（不会自动重试）', tone: 'info' }
        : { label: '已确认，等待改动结果', tone: 'working' }
    case 'rejected':
      return { label: '已拒绝，这次不会改动内容', tone: 'declined' }
    case 'applied':
      return { label: '改动已完成', tone: 'done' }
    case 'already_applied':
      return { label: '之前已经改过，这次没有重复写入', tone: 'done' }
    case 'failed':
      return { label: '改动没有完成', tone: 'failed' }
  }
}

/** 工具名 → 用户能看懂的一句话（未知工具原样显示，不编名字）。 */
export function describeTool(tool: string | null): string {
  if (!tool) return '一个会改动学习内容的动作'
  switch (tool) {
    case 'note.create':
      return '新建一篇笔记'
    case 'note.patch':
      return '更新你的笔记'
    case 'note.delete':
      return '删除一篇笔记'
    case 'note.link':
      return '把两篇笔记连起来'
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
 * confirm / reject 请求本身的失败文案（不是执行结果）。
 *
 * 三种必须说清楚的事实：授权过期、已被使用（一次性授权 / 已处理过的提议）、
 * scope/目标不匹配。其余码一律强调「没有执行任何改动」。
 */
export function describeActionFailure(reason: unknown): string {
  const error = reason as Partial<AgentApiError> | null
  const code = typeof error?.code === 'string' ? error.code : null
  const detailReason = typeof error?.reason === 'string' ? error.reason : null
  switch (code) {
    case 'AUTHORIZATION_REQUIRED':
      switch (detailReason) {
        case 'expired':
          return '这次确认已经过期（确认有时限）：没有执行任何改动。请让教练重新发起这个动作。'
        case 'consumed':
          return '这次确认已经用过了（一次确认只能执行一次）：没有再次执行。需要的话请重新确认。'
        case 'scope_mismatch':
        case 'category_mismatch':
        case 'run_mismatch':
          return '这次确认与当前的动作或对象不匹配：没有执行任何改动。请重新发起并确认最新的一条。'
        case 'missing':
        case 'unknown':
          return '这次确认的凭据已失效：没有执行任何改动。请重新发起这个动作。'
        default:
          return '这次确认没有通过校验：没有执行任何改动。'
      }
    case 'STALE_CONTEXT':
      return '这个提议已经处理过了（已确认或已拒绝），不能重复处理。'
    case 'RESOURCE_NOT_FOUND':
      return '这个提议在本地服务里找不到了（可能已被清理）；可以请教练重新发起。'
    case 'RUN_CANCELLED':
    case 'RUN_INTERRUPTED':
      return '这次对话已经结束，提议不能再处理。'
    case 'tool_not_allowed':
      return '当前的学习策略不再允许这个动作，没有执行。'
    default:
      // 带 code 的错误来自后端：服务端英文不是用户文案，退回一句中文。
      if (code) return '处理这个提议失败，请稍后重试；没有执行改动。'
      if (reason instanceof Error && reason.message) return reason.message
      return '处理这个提议失败，请稍后重试'
  }
}

/**
 * 网络层失败（没有拿到任何 HTTP 响应）→ 「不确定是否送达」。
 *
 * `AgentApiError` 一定意味着服务端回了响应（哪怕 5xx），那时按错误码说实话，
 * 不归到不确定性里。只有 transport 抛出的普通 Error（超时 / 连不上）才算丢失。
 */
export function isUndeliveredRequest(reason: unknown): boolean {
  if (reason instanceof Error && (reason as Partial<AgentApiError>).code !== undefined) return false
  return !(reason instanceof Error && 'status' in reason && typeof (reason as { status?: unknown }).status === 'number')
}

/** 请求不确定时的措辞：不下结论，指引下一步。 */
export const UNDELIVERED_REQUEST_MESSAGE =
  '这次决定是否已经送达还不确定：不会重复发送。请稍后看运行状态；如果提议仍在等你确认，再试一次。'
