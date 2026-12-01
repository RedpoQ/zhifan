import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'

import {
  getLearningUnitRelease,
  getLearningUnitsRelease,
  ReleaseNotFoundError,
  type ReleaseState,
  type UnitRelease,
} from '@/lib/clients/release'

import { notifyUnitReleaseChanged, useUnitRelease, useUnitReleases } from './release-badge'

vi.mock('@/lib/clients/release', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/release')>()
  return { ...actual, getLearningUnitRelease: vi.fn(), getLearningUnitsRelease: vi.fn() }
})

const getSingle = vi.mocked(getLearningUnitRelease)
const getBatch = vi.mocked(getLearningUnitsRelease)

function release(id: string, state: ReleaseState = 'not_started'): UnitRelease {
  return {
    learningUnitId: id,
    state,
    consecutiveIndependentPasses: 0,
    isBlindSpot: false,
    conditions: {
      inSessionIndependentPass: false,
      crossDayIndependentPasses: 0,
      requiredCrossDayIndependentPasses: 1,
    },
  }
}

function releases(ids: readonly string[], state?: ReleaseState) {
  return new Map(ids.map((id) => [id, release(id, state)]))
}

function deferBatch() {
  let resolve!: (releases: Map<string, UnitRelease>) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<Map<string, UnitRelease>>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

const manyIds = Array.from({ length: 101 }, (_, index) => 'unit-' + index)

beforeEach(() => {
  getBatch.mockReset()
  getSingle.mockReset()
})

it('deduplicates IDs and degrades a missing result like a single-unit 404', async () => {
  getBatch.mockResolvedValueOnce(releases(['known']))
  getSingle.mockRejectedValueOnce(new ReleaseNotFoundError())
  const { result } = renderHook(() => ({
    batch: useUnitReleases(['known', 'missing', 'known']),
    single: useUnitRelease('missing'),
  }))

  await waitFor(() => expect(result.current.single.status).toBe('error'))
  expect(result.current.batch).toEqual({
    known: { status: 'ready', release: release('known') },
    missing: result.current.single,
  })
  expect(getBatch).toHaveBeenCalledExactlyOnceWith(['known', 'missing'], expect.any(AbortSignal))
  expect(getSingle).toHaveBeenCalledExactlyOnceWith('missing', expect.any(AbortSignal))
})

it('starts at most two batches and isolates a failed batch', async () => {
  const failed = deferBatch()
  const second = deferBatch()
  getBatch.mockReturnValueOnce(failed.promise).mockReturnValueOnce(second.promise)
    .mockImplementation(async (ids) => releases(ids))
  const { result } = renderHook(() => useUnitReleases(manyIds))

  expect(getBatch.mock.calls.map(([ids]) => ids)).toEqual([manyIds.slice(0, 50), manyIds.slice(50, 100)])
  await act(async () => failed.reject(new Error('offline')))
  expect(getBatch).toHaveBeenCalledTimes(3)
  expect(getBatch).toHaveBeenLastCalledWith(manyIds.slice(100), expect.any(AbortSignal))
  expect(result.current[manyIds[100]!]?.status).toBe('ready')
  expect(result.current[manyIds[50]!]).toBeUndefined()

  await act(async () => second.resolve(releases(manyIds.slice(50, 100))))
  expect(Object.values(result.current).filter(({ status }) => status === 'ready')).toHaveLength(51)
  for (const id of manyIds.slice(0, 50)) {
    expect(result.current[id]).toEqual({ status: 'error', message: 'offline' })
  }
})

it('aborts both active batches on key change and ignores their late results without starting the old queue', async () => {
  const previousFirst = deferBatch()
  const previousSecond = deferBatch()
  getBatch.mockReturnValueOnce(previousFirst.promise).mockReturnValueOnce(previousSecond.promise)
    .mockImplementation(async (ids) => releases(ids, 'released'))
  const { result, rerender } = renderHook(({ ids }) => useUnitReleases(ids), { initialProps: { ids: manyIds } })
  const signals = getBatch.mock.calls.map(([, signal]) => signal)
  expect(signals.map((signal) => signal?.aborted)).toEqual([false, false])

  const overlappingId = manyIds[0]!
  rerender({ ids: [overlappingId] })
  expect(signals.map((signal) => signal?.aborted)).toEqual([true, true])
  await waitFor(() => expect(result.current[overlappingId]?.status).toBe('ready'))
  await act(async () => {
    previousFirst.resolve(releases(manyIds.slice(0, 50)))
    previousSecond.resolve(releases(manyIds.slice(50, 100)))
  })
  expect(getBatch).toHaveBeenCalledTimes(3)
  expect(result.current).toEqual({
    [overlappingId]: { status: 'ready', release: release(overlappingId, 'released') },
  })
})

it('refreshes the notified batch and keeps its sibling results when the old response arrives late', async () => {
  const stale = deferBatch()
  getBatch.mockReturnValueOnce(stale.promise).mockImplementation(async (ids) => releases(ids, 'released'))
  const ids = manyIds.slice(0, 51)
  const notifiedId = ids[1]!
  const siblingId = ids[2]!
  const { result, unmount } = renderHook(() => useUnitReleases(ids))
  const staleSignal = getBatch.mock.calls[0]?.[1]

  await act(async () => notifyUnitReleaseChanged(notifiedId))
  expect(staleSignal?.aborted).toBe(true)
  expect(getBatch.mock.calls.map(([batch]) => batch)).toEqual([ids.slice(0, 50), ids.slice(50), ids.slice(0, 50)])
  await act(async () => stale.resolve(releases(ids.slice(0, 50))))
  expect(result.current[notifiedId]).toEqual({ status: 'ready', release: release(notifiedId, 'released') })
  expect(result.current[siblingId]).toEqual({ status: 'ready', release: release(siblingId, 'released') })
  expect(Object.keys(result.current)).toHaveLength(51)

  unmount()
  notifyUnitReleaseChanged(notifiedId)
  expect(getBatch).toHaveBeenCalledTimes(3)
})
