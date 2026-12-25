/**
 * 本地日期的唯一入口。
 *
 * 三个职责，各自只有一份实现：
 * - {@link readClock} 读取「此刻」并换算成 **设备时区** 的日历日；
 * - {@link calendarDayDelta} 按 **日历日** 求天数差（不是 24 小时毫秒截断）；
 * - {@link describeDeadline} 把天数差说成语义值（`not_set` / `today` /
 *   `remaining` / `overdue`），没有日期时返回 `not_set`，**不冒充 0 天**。
 *
 * 时钟与时区都可注入：页面用真实时钟，测试用固定时钟 + 固定时区。这里没有
 * 全局时钟框架、没有 interval，也没有任何状态——每次调用都从传入的
 * {@link Date} 现算。
 *
 * 为什么不用 `(deadline - now) / 86400000`：本地日历日在夏令时切换那天只有
 * 23 小时（或 25 小时），固定 24 小时截断会把「明天」算成「今天」。所以差值
 * 一律先换算成两个 **民用日期**（Y-M-D），再用 UTC 民用日序号相减——UTC
 * 没有夏令时，民用日序号之间恒为整数天。
 */

/** `YYYY-MM-DD`：本地日历日的字符串形状（不含时间与偏移）。 */
const LOCAL_DATE_PATTERN = /^(\d{4})-(\d{2})-(\d{2})$/

const MS_PER_DAY = 86_400_000

export type ClockReading = {
  /** 注入时钟的瞬时值（ISO 8601，便于日志与测试比对）。 */
  nowInstant: string
  /** 用于换算日历日的时区；默认取自设备，可注入以模拟换设备/换时区。 */
  deviceTimeZone: string
  /** 该瞬时在 `deviceTimeZone` 下的日历日，`YYYY-MM-DD`。 */
  todayLocalDate: string
}

export type DeadlineStatus = 'not_set' | 'today' | 'remaining' | 'overdue'

export type DeadlineDescription = {
  status: DeadlineStatus
  /**
   * 日历日差 = 截止日 − 今天。`remaining` 为正、`overdue` 为负、`today` 为 0；
   * 没有日期时是 `null`——**不是 0**，调用方不用猜“0 天”是什么意思。
   */
  deltaDays: number | null
  /** 可直接展示的中文文案，语义与 `status` 一一对应。 */
  label: string
}

const formatterCache = new Map<string, Intl.DateTimeFormat>()

function deviceTimeZoneFallback(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  } catch {
    return 'UTC'
  }
}

/**
 * 解析要使用的时区：未指定时取设备时区；非法 IANA 名称回落到 `UTC`（宁可
 * 显示一个明确但保守的时区，也不让页面在渲染期抛错）。
 */
function resolveTimeZone(candidate?: string): string {
  if (!candidate) return deviceTimeZoneFallback()
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: candidate })
    return candidate
  } catch {
    return 'UTC'
  }
}

function formatterFor(timeZone: string): Intl.DateTimeFormat {
  const cached = formatterCache.get(timeZone)
  if (cached) return cached
  const formatter = new Intl.DateTimeFormat('en-US', {
    timeZone,
    calendar: 'gregory',
    numberingSystem: 'latn',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  })
  formatterCache.set(timeZone, formatter)
  return formatter
}

/** 瞬时值 → 指定时区下的日历日 `YYYY-MM-DD`。 */
function localDateOf(instant: Date, timeZone: string): string {
  const parts = formatterFor(timeZone).formatToParts(instant)
  const read = (type: Intl.DateTimeFormatPartTypes): string =>
    parts.find((part) => part.type === type)?.value ?? ''
  return `${read('year')}-${read('month')}-${read('day')}`
}

/**
 * 读取时钟。
 *
 * @param now 固定时钟（测试用）；省略时取当前时间。
 * @param timeZone 覆盖时区（测试用，模拟设备时区变化）；省略时取设备时区。
 */
export function readClock(now: Date = new Date(), timeZone?: string): ClockReading {
  const deviceTimeZone = resolveTimeZone(timeZone)
  return {
    nowInstant: now.toISOString(),
    deviceTimeZone,
    todayLocalDate: localDateOf(now, deviceTimeZone),
  }
}

/** 是否是合法的 `YYYY-MM-DD` 日历日（用于判断“有没有日期”）。 */
export function isLocalDate(value: string | null | undefined): value is string {
  if (!value) return false
  const match = LOCAL_DATE_PATTERN.exec(value)
  if (!match) return false
  return civilDayNumber(match[1], match[2], match[3]) !== null
}

function civilDayNumber(year: string, month: string, day: string): number | null {
  const y = Number(year)
  const m = Number(month)
  const d = Number(day)
  if (!Number.isInteger(y) || !Number.isInteger(m) || !Number.isInteger(d)) return null
  const utcMs = Date.UTC(y, m - 1, d)
  const probe = new Date(utcMs)
  // Date.UTC 会把 2026-02-31 溢出成 3 月，溢出即非法日期。
  if (
    probe.getUTCFullYear() !== y ||
    probe.getUTCMonth() !== m - 1 ||
    probe.getUTCDate() !== d
  ) {
    return null
  }
  return Math.round(utcMs / MS_PER_DAY)
}

function dayNumberOf(localDate: string): number {
  const match = LOCAL_DATE_PATTERN.exec(localDate)
  const dayNumber = match ? civilDayNumber(match[1], match[2], match[3]) : null
  if (dayNumber === null) {
    throw new RangeError(`不是合法的本地日历日（应为 YYYY-MM-DD）：${localDate}`)
  }
  return dayNumber
}

/**
 * 两个本地日历日之间的整数天数差（`to - from`）。
 *
 * 只用民用日期相减，与具体时区、夏令时、当天实际小时数无关：2026-03-07 →
 * 2026-03-09 恒为 2 天，即使中间那天在 `America/New_York` 只有 23 小时。
 */
export function calendarDayDelta(fromLocalDate: string, toLocalDate: string): number {
  return dayNumberOf(toLocalDate) - dayNumberOf(fromLocalDate)
}

/**
 * 天数差 → 语义值。
 *
 * `hasDate: false`（或 `deltaDays` 为 `null`）时返回 `not_set`，`deltaDays`
 * 保持 `null`：没有截止日期不等于“还剩 0 天”。
 */
export function describeDeadline(
  deltaDays: number | null,
  options: { hasDate: boolean },
): DeadlineDescription {
  if (!options.hasDate || deltaDays === null || !Number.isFinite(deltaDays)) {
    return { status: 'not_set', deltaDays: null, label: '未设截止日期' }
  }
  const days = Math.trunc(deltaDays)
  if (days === 0) return { status: 'today', deltaDays: 0, label: '今天到期' }
  if (days > 0) return { status: 'remaining', deltaDays: days, label: `还剩 ${days} 天` }
  return { status: 'overdue', deltaDays: days, label: `已逾期 ${Math.abs(days)} 天` }
}

/**
 * 截止日期（`YYYY-MM-DD`，可缺省）+ 今天 → 语义值。
 *
 * 缺省、空串或形状不对都算「没有日期」；`todayLocalDate` 不合法时同样按
 * `not_set` 处理——不猜一个日期出来。
 */
export function describeLocalDeadline(
  deadline: string | null | undefined,
  todayLocalDate: string,
): DeadlineDescription {
  if (!isLocalDate(deadline) || !isLocalDate(todayLocalDate)) {
    return describeDeadline(null, { hasDate: false })
  }
  return describeDeadline(calendarDayDelta(todayLocalDate, deadline), { hasDate: true })
}
