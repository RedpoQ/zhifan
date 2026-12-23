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
  getLearningUnitsRelease,
  isReleaseUnavailable,
  MAX_RELEASE_BATCH,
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

export function subscribeUnitReleaseChanged(listener: (unitId: string) => void): () => void {
  releaseListeners.add(listener)
  return () => { releaseListeners.delete(listener) }
}

export function notifyUnitReleaseChanged(unitId: string): void {
  for (const listener of releaseListeners) listener(unitId)
}

const MISSING_RELEASE = {
  status: 'error',
  message: '这个学习单元已不在资料里，释放状态读不到了。',
} satisfies BoundUnitReleaseRead

function releaseErrorMessage(reason: unknown): string {
  return isReleaseUnavailable(reason)
    ? MISSING_RELEASE.message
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

const RELEASE_BATCH_CONCURRENCY = 2

type ReadReleaseBatch = (
  ids: readonly string[], signal: AbortSignal,
) => Promise<Map<string, UnitRelease>>

async function readSingleRelease(ids: readonly string[], signal: AbortSignal) {
  const id = ids[0]!
  return new Map([[id, await getLearningUnitRelease(id, signal)]])
}

function useReleaseReads(
  learningUnitIds: readonly string[],
  readBatch: ReadReleaseBatch,
  seed?: UnitRelease | null,
): UnitReleaseReads {
  const key = JSON.stringify([...new Set(learningUnitIds)])
  const seededReads = (): UnitReleaseReads => {
    const unitIds = unitIdsFromKey(key)
    if (!seed || !unitIds.includes(seed.learningUnitId)) return {}
    return { [seed.learningUnitId]: { status: 'ready', release: seed } }
  }
  const [loaded, setLoaded] = useState<{ key: string; reads: UnitReleaseReads }>(() => ({
    key,
    reads: seededReads(),
  }))
  if (loaded.key !== key) setLoaded({ key, reads: seededReads() })

  useEffect(() => {
    const unitIds = unitIdsFromKey(key)
    if (!seed || !unitIds.includes(seed.learningUnitId)) return
    const timer = window.setTimeout(() => {
      setLoaded((previous) => {
        if (previous.key !== key) return previous
        const current = previous.reads[seed.learningUnitId]
        if (current?.status === 'ready' && current.release === seed) return previous
        return {
          key,
          reads: {
            ...previous.reads,
            [seed.learningUnitId]: { status: 'ready', release: seed },
          },
        }
      })
    }, 0)
    return () => window.clearTimeout(timer)
  }, [key, seed])

  useEffect(() => {
    const unitIds = unitIdsFromKey(key)
    const seeded = Boolean(seed && unitIds.includes(seed.learningUnitId))
    const batchByUnit = new Map<string, string[]>()
    const queued = new Set<string[]>()
    const active = new Map<string[], AbortController>()
    for (let offset = 0; offset < unitIds.length; offset += MAX_RELEASE_BATCH) {
      const batch = unitIds.slice(offset, offset + MAX_RELEASE_BATCH)
      queued.add(batch)
      for (const id of batch) batchByUnit.set(id, batch)
    }
    if (queued.size === 0) return

    function startQueued() {
      for (const batch of queued) {
        if (active.size >= RELEASE_BATCH_CONCURRENCY) break
        queued.delete(batch)
        const controller = new AbortController()
        active.set(batch, controller)
        void read(batch, controller)
      }
    }

    async function read(batch: string[], controller: AbortController) {
      let updates: UnitReleaseReads
      try {
        const releases = await readBatch(batch, controller.signal)
        updates = Object.fromEntries(batch.map((id): [string, BoundUnitReleaseRead] => {
          const release = releases.get(id)
          return [id, release ? { status: 'ready', release } : MISSING_RELEASE]
        }))
      } catch (reason: unknown) {
        const error = { status: 'error' as const, message: releaseErrorMessage(reason) }
        updates = Object.fromEntries(batch.map((id) => [id, error]))
      }
      if (controller.signal.aborted) return
      active.delete(batch)
      setLoaded((previous) => previous.key === key
        ? { key, reads: { ...previous.reads, ...updates } }
        : previous)
      startQueued()
    }

    function refresh(unitId: string) {
      const batch = batchByUnit.get(unitId)
      if (!batch) return
      // Restart the whole batch so its siblings still receive a result after cancellation.
      active.get(batch)?.abort()
      active.delete(batch)
      queued.add(batch)
      startQueued()
    }

    const unsubscribe = subscribeUnitReleaseChanged(refresh)
    if (!seeded) startQueued()
    return () => {
      unsubscribe()
      queued.clear()
      for (const controller of active.values()) controller.abort()
    }
  }, [key, readBatch, seed])

  return loaded.key === key ? loaded.reads : {}
}

/** 分批读取释放投影，结果按单元 ID 索引。 */
export function useUnitReleases(learningUnitIds: readonly string[]): UnitReleaseReads {
  return useReleaseReads(learningUnitIds, getLearningUnitsRelease)
}

/**
 * 只读投影的读取状态。`learningUnitId` 为空（线程没绑原文）时是 `unbound`：
 * 没有单元就没有释放条件，不显示「未开始」。
 */
export function useUnitRelease(
  learningUnitId: string | null,
  seed?: UnitRelease | null,
): UnitReleaseRead {
  const reads = useReleaseReads(learningUnitId ? [learningUnitId] : [], readSingleRelease, seed)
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
