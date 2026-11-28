/**
 * 释放状态徽标的**读投影与文案唯一所有者**（#216 P1，数据来自 B0 只读投影）。
 *
 * 分工：
 * - `lib/clients/release.ts` 只做协议适配与边界解析；
 * - 本文件把「状态 → 文案」「条件 → 明细行」这两件事各写一份，页面与组件不再拼字；
 * - 数字全部原样取后端（不重算、不四舍五入、不推断阈值）。
 *
 * 读取失败不做兜底伪装：状态是 `error`，徽标显示「释放状态不可用」，明细分出
 * 具体原因。没有绑定学习单元时是 `unbound`，不是「未开始」。
 */
import { useEffect, useState } from 'react'

import {
  getLearningUnitRelease,
  isReleaseUnavailable,
  type ReleaseState,
  type UnitRelease,
} from '@/lib/clients/release'

export const RELEASE_STATE_LABEL: Record<ReleaseState, string> = {
  not_started: '未开始',
  learning: '学习中',
  consolidating: '巩固中',
  released: '已释放',
}

export type ReleaseConditionRow = {
  id: 'in_session' | 'cross_day' | 'blind_spot'
  label: string
  /** 取自后端的读数（原样展示，不在前端换算）。 */
  value: string
  met: boolean
}

/** 明细行：当堂条件、跨天条件，命中盲区时补一行事实说明。 */
export function releaseConditionRows(release: UnitRelease): ReleaseConditionRow[] {
  const { conditions } = release
  const rows: ReleaseConditionRow[] = [
    {
      id: 'in_session',
      label: '当堂独立通过',
      value: conditions.inSessionIndependentPass ? '已通过' : '未通过',
      met: conditions.inSessionIndependentPass,
    },
    {
      id: 'cross_day',
      label: '跨天独立通过',
      value: `${conditions.crossDayIndependentPasses} / ${conditions.requiredCrossDayIndependentPasses}`,
      met:
        conditions.crossDayIndependentPasses >= conditions.requiredCrossDayIndependentPasses,
    },
  ]
  if (release.isBlindSpot) {
    rows.push({
      id: 'blind_spot',
      label: '盲区标记',
      value: '已记录为盲区',
      met: false,
    })
  }
  return rows
}

export type UnitReleaseRead =
  | { status: 'unbound' }
  | { status: 'loading' }
  | { status: 'ready'; release: UnitRelease }
  | { status: 'error'; message: string }

/**
 * 只读投影的读取状态。`learningUnitId` 为空（线程没绑原文）时是 `unbound`：
 * 没有单元就没有释放条件，不显示「未开始」。
 */
export function useUnitRelease(learningUnitId: string | null): UnitReleaseRead {
  /** 结果连同它的请求键：键不同 = 还没读到这个单元的投影（不先闪一帧上一份）。 */
  const [loaded, setLoaded] = useState<{ key: string; read: UnitReleaseRead } | null>(null)
  const key = learningUnitId ?? ''

  useEffect(() => {
    if (!learningUnitId) return
    const controller = new AbortController()
    let cancelled = false
    getLearningUnitRelease(learningUnitId, controller.signal)
      .then((release) => {
        if (cancelled || controller.signal.aborted) return
        setLoaded({ key: learningUnitId, read: { status: 'ready', release } })
      })
      .catch((reason: unknown) => {
        if (cancelled || controller.signal.aborted) return
        setLoaded({
          key: learningUnitId,
          read: {
            status: 'error',
            message: isReleaseUnavailable(reason)
              ? '这个学习单元已不在资料里，释放状态读不到了。'
              : reason instanceof Error && reason.message
                ? reason.message
                : '释放状态读取失败。',
          },
        })
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [learningUnitId])

  if (!learningUnitId) return { status: 'unbound' }
  return loaded && loaded.key === key ? loaded.read : { status: 'loading' }
}

/** 徽标上的短文案：只在 `ready` 时给出状态词，其余状态各自说清楚原因。 */
export function releaseBadgeText(read: UnitReleaseRead): string | null {
  switch (read.status) {
    case 'unbound':
      return null
    case 'loading':
      return '释放状态读取中'
    case 'ready':
      return RELEASE_STATE_LABEL[read.release.state]
    case 'error':
      return '释放状态不可用'
  }
}
