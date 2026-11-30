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

export type ReleaseStatePresentation = {
  symbol: '○' | '◐' | '●'
  label: string
}

const RELEASE_STATE_PRESENTATION: Record<ReleaseState, ReleaseStatePresentation> = {
  not_started: { symbol: '○', label: '未开始' },
  learning: { symbol: '◐', label: '学习中' },
  consolidating: { symbol: '◐', label: '巩固中' },
  released: { symbol: '●', label: '已释放' },
}

/** 中央徽标与左栏共用的状态展示，不在这里推导后端状态。 */
export function releaseStatePresentation(state: ReleaseState): ReleaseStatePresentation {
  return RELEASE_STATE_PRESENTATION[state]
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

export type BoundUnitReleaseRead = Exclude<UnitReleaseRead, { status: 'unbound' }>
export type UnitReleaseReads = Record<string, BoundUnitReleaseRead>

const releaseListeners = new Set<(unitId: string) => void>()

export function notifyUnitReleaseChanged(unitId: string): void {
  for (const listener of releaseListeners) listener(unitId)
}

function releaseErrorMessage(reason: unknown): string {
  return isReleaseUnavailable(reason)
    ? '这个学习单元已不在资料里，释放状态读不到了。'
    : reason instanceof Error && reason.message
      ? reason.message
      : '释放状态读取失败。'
}

function unitIdsFromKey(key: string): string[] {
  const value: unknown = JSON.parse(key)
  return Array.isArray(value)
    ? value.filter((id): id is string => typeof id === 'string')
    : []
}

/** 一次读取多个单元的 B0 投影，结果按单元 ID 索引，切换列表时丢弃旧请求。 */
export function useUnitReleases(learningUnitIds: readonly string[]): UnitReleaseReads {
  const key = JSON.stringify(learningUnitIds)
  const [loaded, setLoaded] = useState<{ key: string; reads: UnitReleaseReads } | null>(null)

  useEffect(() => {
    const unitIds = new Set(unitIdsFromKey(key))
    if (unitIds.size === 0) return
    const pending = new Map<string, AbortController>()

    async function read(unitId: string) {
      if (!unitIds.has(unitId)) return
      pending.get(unitId)?.abort()
      const controller = new AbortController()
      pending.set(unitId, controller)
      let result: BoundUnitReleaseRead
      try {
        const release = await getLearningUnitRelease(unitId, controller.signal)
        result = { status: 'ready', release }
      } catch (reason: unknown) {
        result = { status: 'error', message: releaseErrorMessage(reason) }
      }
      if (controller.signal.aborted) return
      pending.delete(unitId)
      setLoaded((previous) => ({
        key,
        reads: { ...(previous?.key === key ? previous.reads : {}), [unitId]: result },
      }))
    }

    releaseListeners.add(read)
    for (const unitId of unitIds) void read(unitId)
    return () => {
      releaseListeners.delete(read)
      for (const controller of pending.values()) controller.abort()
    }
  }, [key])

  return loaded?.key === key ? loaded.reads : {}
}

/**
 * 只读投影的读取状态。`learningUnitId` 为空（线程没绑原文）时是 `unbound`：
 * 没有单元就没有释放条件，不显示「未开始」。
 */
export function useUnitRelease(learningUnitId: string | null): UnitReleaseRead {
  const reads = useUnitReleases(learningUnitId ? [learningUnitId] : [])
  if (!learningUnitId) return { status: 'unbound' }
  return reads[learningUnitId] ?? { status: 'loading' }
}

/** 徽标上的短文案：只在 `ready` 时给出状态词，其余状态各自说清楚原因。 */
export function releaseBadgeText(read: UnitReleaseRead): string | null {
  switch (read.status) {
    case 'unbound':
      return null
    case 'loading':
      return '释放状态读取中'
    case 'ready':
      return releaseStatePresentation(read.release.state).label
    case 'error':
      return '释放状态不可用'
  }
}
