/**
 * 复习页的事实推导：范围/来源文案、分级引导内容、下次复习日期与幂等键。
 *
 * 这里只有纯函数，没有请求。三条不可越过的线：
 * - 提示内容只由**已记录的会话事实**（范围、来源、题目）生成，不冒充原文片段，
 *   也不提前泄露答案；
 * - 日期推断只做日历日加减，日期缺失时返回 `null`，不猜一个日期；
 * - 幂等键由内容与标识稳定推导：同一次提交重发只会得到 `already_applied`，
 *   不会在 append-only 的 `review_hints` / `review_responses` 里多出一行。
 */

import {
  ReviewApiError,
  type ReviewPrompt,
  type ReviewSchedule,
  type ReviewScope,
  type ReviewScopeKind,
  type ReviewSession,
} from '@/lib/clients/review'
import { calendarDayDelta, isLocalDate } from '@/lib/local-date'

import { REVIEW_SCOPE_KIND_LABELS } from './review-labels'

function readString(record: Record<string, unknown>, key: string): string | null {
  const value = record[key]
  return typeof value === 'string' && value.trim().length > 0 ? value.trim() : null
}

function scopeRecord(session: ScopeLabeled): Record<string, unknown> {
  const scope = session.scope
  return scope && typeof scope === 'object' ? (scope as Record<string, unknown>) : {}
}

/**
 * 一个范围可读名所需的全部事实。`ReviewSession` 与今日学习台的手动排期投影
 * 条目都带这三样，所以排期行不另写一套标签规则。
 */
export type ScopeLabeled = {
  title: string | null
  scopeKind: ReviewScopeKind | null
  scope: ReviewScope | null
}

/**
 * 复习范围的可读名：优先用后端给的 `label` / `title`，没有就退回 id，
 * 但不把 id 说成标题。
 */
export function scopeLabel(session: ScopeLabeled): string {
  const scope = scopeRecord(session)
  if (session.title && session.title.trim()) return session.title.trim()
  const kind = session.scopeKind
  if (kind === null) return '未命名复习'
  const byKind: Record<string, string | null> = {
    concept: readString(scope, 'label'),
    note: readString(scope, 'title'),
    resource_section: readString(scope, 'title'),
    capability: readString(scope, 'label'),
    phase: readString(scope, 'label'),
  }
  const preferred = byKind[kind] ?? null
  if (preferred) return preferred
  const idKey: Record<string, string> = {
    concept: 'conceptId',
    note: 'noteId',
    resource_section: 'unitId',
    capability: 'capabilityId',
    phase: 'phaseId',
  }
  const id = readString(scope, idKey[kind] ?? '')
  const kindLabel = REVIEW_SCOPE_KIND_LABELS[kind] ?? kind
  return id ? `${kindLabel} ${id}` : `未命名${kindLabel}`
}

export type ReviewSource = {
  /** 可显示在「来源：」后面的文字。 */
  text: string
  /** 资料段落可以回到阅读页；其它范围没有可回看的阅读位置。 */
  href: string | null
}

/** 「来源」只描述会话记录的范围；没有文件页码就说没有，不编造 P.18。 */
export function sourceRef(session: ReviewSession): ReviewSource {
  const scope = scopeRecord(session)
  if (session.scopeKind === 'resource_section') {
    const documentId = readString(scope, 'documentId')
    const unitId = readString(scope, 'unitId')
    const title = readString(scope, 'title')
    const text = title ?? (documentId ? `资料 ${documentId}` : '资料段落')
    const href =
      documentId && unitId ? `/read/${encodeURIComponent(documentId)}/${encodeURIComponent(unitId)}` : null
    return { text, href }
  }
  return { text: scopeLabel(session), href: null }
}

/**
 * 复习范围记录的内容修订号（只有资料段落范围可能带）。没有就返回 `null`：
 * 界面不拿当前正文的修订去冒充「你当时读的那一版」。
 */
export function scopeContentRevision(session: ReviewSession): string | null {
  return readString(scopeRecord(session), 'contentRevisionId')
}

export const MAX_HINT_LEVEL = 3

export const HINT_LEVEL_LABELS: Record<number, string> = {
  1: '概念启发',
  2: '来源定位',
  3: '回看原文',
}

export function hintLevelLabel(level: number | null): string {
  if (level === null) return '未标层级'
  return HINT_LEVEL_LABELS[level] ?? `第 ${level} 层`
}

/**
 * 分级引导的正文。
 *
 * 三层只改变**允许的帮助程度**（先自己回忆 → 定位来源 → 回看原文），不包含
 * 答案本身，也不伪造原文句子；第 3 层明确写出「回看会被记为用过提示」。
 */
export function hintBodyFor(
  level: number,
  session: ReviewSession,
  prompt: ReviewPrompt,
): string {
  const scope = scopeLabel(session)
  const source = sourceRef(session)
  if (level <= 1) {
    return `先自己回忆「${scope}」。把记得的要点写下来，再决定要不要看下一层提示。`
  }
  if (level === 2) {
    return `定位提示：这道题记录自「${source.text}」。回到该处，找与「${promptHeadlineHint(prompt)}」对应的原句。`
  }
  return source.href
    ? `回看原文：「${source.text}」。回看原文会被记为「用过提示」，作答仍然算你的。`
    : `这题没有可回看的阅读位置（范围：${scope}）。提示到此为止，请直接写下你的答案。`
}

/** 提示里引用的题目关键词：首行截断，避免整段题干塞进提示。 */
function promptHeadlineHint(prompt: ReviewPrompt): string {
  const firstLine = prompt.body.split(/\r?\n/)[0]?.trim() ?? ''
  const head = firstLine.length > 24 ? `${firstLine.slice(0, 24)}…` : firstLine
  return head.length > 0 ? head : `题目 ${prompt.sequence}`
}

export type DueDateLabel = { date: string; relative: string }

const DATE_PREFIX = /^(\d{4}-\d{2}-\d{2})/

/**
 * `dueAt` 可能是 `YYYY-MM-DD` 或完整 ISO 时间；只取日历日部分。取不到合法
 * 日历日时返回 `null`（界面上说「没有具体日期」，而不是显示原始字符串猜意思）。
 */
export function dueDateLabel(
  dueAt: string | null | undefined,
  todayLocalDate: string,
): DueDateLabel | null {
  if (!dueAt) return null
  const date = DATE_PREFIX.exec(dueAt.trim())?.[1] ?? null
  if (!date || !isLocalDate(date) || !isLocalDate(todayLocalDate)) return null
  const delta = calendarDayDelta(todayLocalDate, date)
  const relative =
    delta === 0
      ? '今天'
      : delta === 1
        ? '明天'
        : delta > 1
          ? `${delta} 天后`
          : `已逾期 ${Math.abs(delta)} 天`
  return { date, relative }
}

function pad2(value: number): string {
  return String(value).padStart(2, '0')
}

/** 本地日历日 + N 天（UTC 民用日算术，不受夏令时影响）。 */
export function addDaysLocalDate(todayLocalDate: string, days: number): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(todayLocalDate)
  if (!match) throw new RangeError(`不是合法的本地日历日：${todayLocalDate}`)
  const base = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
  const next = new Date(base + days * 86_400_000)
  return `${next.getUTCFullYear()}-${pad2(next.getUTCMonth() + 1)}-${pad2(next.getUTCDate())}`
}

/**
 * 一个会话「下次复习」该展示哪一条排期。
 *
 * 后端排期是 append-only 的：每次写入插一条新行（新 id、`revision` 恒为 1），
 * 读取按 `(due_at IS NULL), due_at, created_at DESC, id` 升序返回，所以**同一会话多
 * 行时第一条是最早到期那行**，不是最新写入那行。这里只用「哪一天该复习」这个事实
 * 来选，不用写入先后（行的 `revision` 不参与）：
 *
 * 1. 只看 `state = scheduled` 的行（`reviewed` / `deferred` / `ignored` 不再算
 *    下次复习）；一条 `scheduled` 都没有时才退回全部行。
 * 2. 有日期且**未过期（今天或更晚）**的，取**最早**那一条——那才是下一次要复习
 *    的日期；同一天有多条时取更后写入的。
 * 3. 全部都已过期（都逾期），取**最近到期**那一条（逾期最少的那条）。
 * 4. 一条都解析不出日期时，取读取顺序里的第一条（后端保证无日期的排在最后）。
 *
 * 不传 `todayLocalDate` 时只按读取顺序取第一条（纯列表查询用）；界面要展示
 * 「下次复习」的日期时必须传今天，否则规则 3 无法区分。
 */
export function latestScheduleFor(
  schedules: ReviewSchedule[],
  sessionId: string,
  todayLocalDate?: string,
): ReviewSchedule | null {
  const rows = schedules.filter((schedule) => schedule.sessionId === sessionId)
  if (rows.length === 0) return null

  const scheduled = rows.filter((schedule) => schedule.state === 'scheduled')
  const pool = scheduled.length > 0 ? scheduled : rows
  if (pool.length === 1) return pool[0]
  if (!todayLocalDate) return pool[0]

  const dated = pool.flatMap((schedule) => {
    const label = dueDateLabel(schedule.dueAt, todayLocalDate)
    return label ? [{ schedule, date: label.date }] : []
  })
  if (dated.length === 0) return pool[0]

  const upcoming = dated.filter(
    (entry) => calendarDayDelta(todayLocalDate, entry.date) >= 0,
  )
  const candidates = upcoming.length > 0 ? upcoming : dated
  // 未过期 → 最近的那天（升序）；都已过期 → 最近到期的那天（降序）。
  const direction = upcoming.length > 0 ? 1 : -1
  const sorted = [...candidates].sort(
    (a, b) =>
      direction * a.date.localeCompare(b.date) ||
      (scheduleWrittenAt(b.schedule) ?? 0) - (scheduleWrittenAt(a.schedule) ?? 0),
  )
  return sorted[0].schedule
}

/**
 * 一行排期的「写入时刻」毫秒数 —— 判断两行谁写得更晚的唯一依据。
 *
 * 后端写排期时 `created_at` 与 `updated_at` 都是
 * `datetime.now(UTC).isoformat(timespec="seconds")`（`review_session_service.py`
 * 的 `_now()`）：新写入的行两者相等且严格晚于此前所有行；原地 `UPDATE`
 * （`update_schedule_state`）只推进 `updated_at`。所以先看 `updatedAt`、再看
 * `createdAt`；行 `revision` 与写入先后无关（append-only 的 `INSERT` 恒为 1），
 * 不参与比较。解析不出时间时返回 `null`，由调用方保守处理。
 */
export function scheduleWrittenAt(schedule: ReviewSchedule): number | null {
  for (const raw of [schedule.updatedAt, schedule.createdAt]) {
    if (!raw) continue
    const parsed = Date.parse(raw)
    if (Number.isFinite(parsed)) return parsed
  }
  return null
}

const FNV_OFFSET_BASIS = 0xcbf29ce484222325n
const FNV_PRIME = 0x100000001b3n
const MASK_64 = 0xffffffffffffffffn

/**
 * 稳定的短指纹（FNV-1a 64 位，base36）。用于幂等键：同一内容永远得到同一串，
 * 不同内容（含字段边界）几乎不可能撞在一起。
 */
export function stableKey(parts: readonly string[]): string {
  let hash = FNV_OFFSET_BASIS
  for (const part of parts) {
    // 分隔符让 ('a','bc') 与 ('ab','c') 得到不同结果。
    const text = `${part}\u0001`
    for (let index = 0; index < text.length; index += 1) {
      hash ^= BigInt(text.charCodeAt(index))
      hash = (hash * FNV_PRIME) & MASK_64
    }
  }
  return hash.toString(36)
}

/**
 * 作答的幂等键：由会话、题目、自评与**提交内容**共同决定。重复点击或网络重试
 * 重发同一份答案只会得到 `already_applied`；改了内容才算新的一次作答。
 */
export function responseDedupeKey(input: {
  sessionId: string
  promptId: string | null
  body: string
  selfAssessment: string | null
}): string {
  return `review-page-response:${stableKey([
    input.sessionId,
    input.promptId ?? '',
    input.selfAssessment ?? '',
    input.body,
  ])}`
}

/** 提示的幂等键：同一题目的同一层提示只记录一次。 */
export function hintDedupeKey(
  sessionId: string,
  promptId: string | null,
  level: number,
): string {
  return `review-page-hint:${stableKey([sessionId, promptId ?? '', String(level)])}`
}

/** 反馈的幂等键：同一回答、同一来源、同一结论与说明只记录一次。 */
export function feedbackDedupeKey(input: {
  responseId: string
  sourceType: string
  verdict: string | null
  body: string
}): string {
  return `review-page-feedback:${stableKey([
    input.responseId,
    input.sourceType,
    input.verdict ?? '',
    input.body,
  ])}`
}

/** 排期的幂等键：同一会话、同一到期日只安排一次（换个日期是新排期）。 */
export function scheduleDedupeKey(sessionId: string, dueAt: string): string {
  return `review-page-schedule:${stableKey([sessionId, dueAt])}`
}

/**
 * 创建会话的幂等键：由资料、单元与本地日历日共同决定。
 *
 * 同一单元同一天重复点击只会拿到原来那个会话（`already_applied`），
 * 不会在 append-only 的 `review_sessions` 里多出一条；换一天是新一次复习。
 */
export function sessionCreateIdempotencyKey(input: {
  documentId: string
  unitId: string
  localDate: string
}): string {
  return `review-page-session:${stableKey([input.documentId, input.unitId, input.localDate])}`
}

/**
 * 「为这个单元开始一次复习」的题目。
 *
 * 只复述复习范围的标题（这是后端已冻结的真实行），不夹带要点、原文或答案：
 * 一次回忆题的价值在于学习者自己想起来，而不是题干已经把答案说完。
 */
export function unitReviewPromptBody(unitTitle: string): string {
  const title = unitTitle.trim()
  return `不看原文，回忆${title ? `「${title}」` : '这个学习单元'}讲了什么，写下你还记得的要点。`
}

/** 题目的幂等键：同一会话、同一题面只记录一次。 */
export function promptDedupeKey(sessionId: string, body: string): string {
  return `review-page-prompt:${stableKey([sessionId, body])}`
}

/**
 * 坑点加入复查的幂等键：完整会话标识与规范化坑点正文共同决定。
 * 不截断会话或正文，长度固定受控；同一坑点重复点击/重试复用同一个键，
 * 相同前缀、不同后文的坑点是两条不同记录。
 */
export function pitfallReviewDedupeKey(sessionId: string, body: string): string {
  return `pitfall:${stableKey([sessionId, body.trim()])}`
}

/**
 * 写入失败的可读说明。
 *
 * 后端的 409 是精确的领域拒绝（状态不对、版本过期），但把 `INVALID_SESSION_TRANSITION`
 * 原样丢给学习者等于「点了没反应 + 一条报错」。这里只翻译**已有的**错误码，
 * 不新增状态判断，也不替后端猜一个会话状态。
 */
export function reviewWriteFailure(reason: unknown): string {
  if (reason instanceof ReviewApiError) {
    switch (reason.code) {
      case 'INVALID_SESSION_TRANSITION':
        return '这次复习还没有开始，或者已经结束，后端拒绝了这次写入。会话已经结束时，请回到学习地图新建一轮复习。'
      case 'REVISION_CONFLICT':
        return '复习会话刚在别处发生了变化，页面上的版本已过期。刷新页面后重试。'
      case 'INVALID_PROMPT_REF':
        return '这道题不属于当前复习会话，写入被拒绝。请回到复习页重新读取会话。'
      default:
        return reason.message || '请求失败，请稍后重试'
    }
  }
  return reason instanceof Error && reason.message ? reason.message : '请求失败，请稍后重试'
}
