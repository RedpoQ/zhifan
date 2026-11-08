import { describe, expect, it } from 'vitest'

import {
  calendarDayDelta,
  describeDeadline,
  describeLocalDeadline,
  isLocalDate,
  readClock,
} from './local-date'

const MS_PER_DAY = 86_400_000

/** C0 固定时钟：台北 2026-11-07 12:00。 */
const C0_NOW = new Date('2026-11-07T04:00:00Z')

describe('readClock', () => {
  it('reads the fixed C0 sample in Asia/Taipei', () => {
    const clock = readClock(C0_NOW, 'Asia/Taipei')

    expect(clock.nowInstant).toBe('2026-11-07T04:00:00.000Z')
    expect(clock.deviceTimeZone).toBe('Asia/Taipei')
    expect(clock.todayLocalDate).toBe('2026-11-07')
  })

  it('defaults to the device time zone and injects nothing else', () => {
    const clock = readClock(C0_NOW)

    expect(clock.deviceTimeZone).toBeTruthy()
    expect(clock.todayLocalDate).toMatch(/^\d{4}-\d{2}-\d{2}$/)
    // 与显式注入设备时区等价：默认值就是 Intl 解析出的设备时区。
    expect(clock.todayLocalDate).toBe(readClock(C0_NOW, clock.deviceTimeZone).todayLocalDate)
  })

  it('falls back to UTC for an unknown time zone instead of throwing', () => {
    const clock = readClock(C0_NOW, 'Not/AZone')

    expect(clock.deviceTimeZone).toBe('UTC')
    expect(clock.todayLocalDate).toBe('2026-11-07')
  })

  it('crosses midnight: 23:59 is still today, 00:00 is not', () => {
    // 台北 UTC+8：15:59Z = 11-07 23:59；16:00Z = 11-08 00:00。
    expect(readClock(new Date('2026-11-07T15:59:00Z'), 'Asia/Taipei').todayLocalDate).toBe(
      '2026-11-07',
    )
    expect(readClock(new Date('2026-11-07T16:00:00Z'), 'Asia/Taipei').todayLocalDate).toBe(
      '2026-11-08',
    )

    // 同一个截止日期 11-07：午夜前是「今天」，午夜后立刻「逾期 1 天」。
    const deadline = '2026-11-07'
    const before = readClock(new Date('2026-11-07T15:59:00Z'), 'Asia/Taipei')
    const after = readClock(new Date('2026-11-07T16:00:00Z'), 'Asia/Taipei')

    expect(describeLocalDeadline(deadline, before.todayLocalDate)).toMatchObject({
      status: 'today',
      deltaDays: 0,
    })
    expect(describeLocalDeadline(deadline, after.todayLocalDate)).toMatchObject({
      status: 'overdue',
      deltaDays: -1,
      label: '已逾期 1 天',
    })
  })

  it('crosses midnight in a negative-offset zone too', () => {
    // 纽约 2026-11-08 已是 EST(UTC-5)：04:30Z = 11-07 23:30。
    expect(readClock(new Date('2026-11-08T04:30:00Z'), 'America/New_York').todayLocalDate).toBe(
      '2026-11-07',
    )
    expect(readClock(new Date('2026-11-08T05:00:00Z'), 'America/New_York').todayLocalDate).toBe(
      '2026-11-08',
    )
  })

  it('changes the calendar day when the device time zone changes', () => {
    const instant = new Date('2026-11-07T16:30:00Z')
    const deadline = '2026-11-08'

    const taipei = readClock(instant, 'Asia/Taipei')
    const newYork = readClock(instant, 'America/New_York')
    const utc = readClock(instant, 'UTC')

    expect(taipei.todayLocalDate).toBe('2026-11-08')
    expect(newYork.todayLocalDate).toBe('2026-11-07')
    expect(utc.todayLocalDate).toBe('2026-11-07')

    // 同一个瞬时、同一个截止日，只是换了设备时区：一边是「今天」，一边是「还剩 1 天」。
    expect(describeLocalDeadline(deadline, taipei.todayLocalDate).status).toBe('today')
    expect(describeLocalDeadline(deadline, newYork.todayLocalDate)).toMatchObject({
      status: 'remaining',
      deltaDays: 1,
    })
  })
})

describe('calendarDayDelta', () => {
  it('counts the C0 sample as 23 calendar days', () => {
    expect(calendarDayDelta('2026-11-07', '2026-11-30')).toBe(23)
    expect(calendarDayDelta('2026-11-30', '2026-11-07')).toBe(-23)
    expect(calendarDayDelta('2026-11-07', '2026-11-07')).toBe(0)
  })

  it('is not a fixed 24-hour truncation across a spring-forward day', () => {
    // America/New_York 2026-03-08 进入夏令时，那天本地只有 23 小时。
    const startOfDay = new Date('2026-03-07T05:00:00Z') // 03-07 00:00 EST
    const twoDaysLater = new Date('2026-03-09T04:00:00Z') // 03-09 00:00 EDT

    const start = readClock(startOfDay, 'America/New_York')
    const end = readClock(twoDaysLater, 'America/New_York')

    expect(start.todayLocalDate).toBe('2026-03-07')
    expect(end.todayLocalDate).toBe('2026-03-09')

    const elapsedMs = twoDaysLater.getTime() - startOfDay.getTime()
    expect(elapsedMs).toBe(47 * 3_600_000)
    // 固定 24 小时截断会给出 1 —— 那是错的。
    expect(Math.floor(elapsedMs / MS_PER_DAY)).toBe(1)
    // 按日历日才是 2。
    expect(calendarDayDelta(start.todayLocalDate, end.todayLocalDate)).toBe(2)
    expect(describeLocalDeadline('2026-03-09', start.todayLocalDate)).toMatchObject({
      status: 'remaining',
      deltaDays: 2,
      label: '还剩 2 天',
    })
  })

  it('has no off-by-one on a fall-back day either', () => {
    // America/New_York 2026-11-01 退出夏令时，那天本地有 25 小时。
    const start = readClock(new Date('2026-10-31T04:00:00Z'), 'America/New_York') // 10-31 00:00 EDT
    const end = readClock(new Date('2026-11-02T05:00:00Z'), 'America/New_York') // 11-02 00:00 EST

    expect(start.todayLocalDate).toBe('2026-10-31')
    expect(end.todayLocalDate).toBe('2026-11-02')
    // 49 小时里既不是 1 天也不是 3 天，按日历日是 2 天。
    expect(calendarDayDelta(start.todayLocalDate, end.todayLocalDate)).toBe(2)
  })

  it('handles month and year boundaries', () => {
    expect(calendarDayDelta('2026-01-31', '2026-02-01')).toBe(1)
    expect(calendarDayDelta('2026-12-31', '2027-01-01')).toBe(1)
    expect(calendarDayDelta('2028-02-28', '2028-02-29')).toBe(1) // 闰年
  })

  it('rejects dates that do not exist instead of rolling them over', () => {
    expect(() => calendarDayDelta('2026-11-07', '2026-02-31')).toThrow(RangeError)
    expect(() => calendarDayDelta('2026-11-07', '2026-13-01')).toThrow(RangeError)
    expect(() => calendarDayDelta('2026-11-07', '30/11/2026')).toThrow(RangeError)
    expect(isLocalDate('2026-02-31')).toBe(false)
    expect(isLocalDate('2026-11-07')).toBe(true)
    expect(isLocalDate(null)).toBe(false)
    expect(isLocalDate('')).toBe(false)
  })
})

describe('describeDeadline', () => {
  it('maps the C0 sample, today, and overdue', () => {
    const today = readClock(C0_NOW, 'Asia/Taipei').todayLocalDate
    expect(today).toBe('2026-11-07')

    expect(describeLocalDeadline('2026-11-30', today)).toEqual({
      status: 'remaining',
      deltaDays: 23,
      label: '还剩 23 天',
    })

    expect(describeLocalDeadline('2026-11-07', today)).toEqual({
      status: 'today',
      deltaDays: 0,
      label: '今天到期',
    })

    // 今天变成 12-01 时，11-30 的截止日期已逾期 1 天。
    expect(describeLocalDeadline('2026-11-30', '2026-12-01')).toEqual({
      status: 'overdue',
      deltaDays: -1,
      label: '已逾期 1 天',
    })
  })

  it('says not_set for a missing date and never reports 0 days', () => {
    for (const delta of [null, 0, 5, -5]) {
      expect(describeDeadline(delta, { hasDate: false })).toEqual({
        status: 'not_set',
        deltaDays: null,
        label: '未设截止日期',
      })
    }

    // 有日期标记但算不出天数，同样不冒充 0。
    expect(describeDeadline(null, { hasDate: true })).toEqual({
      status: 'not_set',
      deltaDays: null,
      label: '未设截止日期',
    })

    expect(describeLocalDeadline(null, '2026-11-07').status).toBe('not_set')
    expect(describeLocalDeadline(undefined, '2026-11-07').status).toBe('not_set')
    expect(describeLocalDeadline('', '2026-11-07').status).toBe('not_set')
    // 形状不对的日期也算没有日期，不猜。
    expect(describeLocalDeadline('2026-02-31', '2026-11-07').status).toBe('not_set')
  })

  it('treats an unusable today as not_set rather than guessing', () => {
    expect(describeLocalDeadline('2026-11-30', 'not-a-date')).toEqual({
      status: 'not_set',
      deltaDays: null,
      label: '未设截止日期',
    })
  })
})
