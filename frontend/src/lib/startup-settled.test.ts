import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * #272：`frontend.settled` 的判据本体。
 *
 * 这里钉的是口径而不是实现细节：首批读请求全部结束后才给出唯一结论；任何一条
 * 失败就是 `ok=false`；启动失败（没有首屏数据可等）也要给结论；一个进程只给一次。
 * 每次用例都换一份模块实例，避免前一个用例的 `settled` 泄漏成后一个的「已记录」。
 */

type Settled = { ok: boolean; requests: number }

beforeEach(() => {
  vi.resetModules()
})

afterEach(() => {
  vi.resetModules()
  vi.useRealTimers()
})

async function loadTracker() {
  const tracker = await import('./startup-settled')
  const outcomes: Settled[] = []
  tracker.subscribeStartupSettled((outcome) => outcomes.push(outcome))
  return { tracker, outcomes }
}

/** 让出一个宏任务，和批次收尾用的是同一个时钟。 */
function flushBatch() {
  return new Promise((resolve) => setTimeout(resolve, 0))
}

describe('first-screen settled marker', () => {
  it('reports one ok outcome with the read count once the whole batch has landed', async () => {
    const { tracker, outcomes } = await loadTracker()
    tracker.beginStartupSettling()

    const first = tracker.trackStartupRead(async () => 'documents')
    const second = tracker.trackStartupRead(async () => 'reviews')

    await Promise.all([first, second])
    expect(outcomes).toEqual([])

    await flushBatch()
    expect(outcomes).toEqual([{ ok: true, requests: 2 }])
  })

  it('keeps a chained read inside the same batch instead of settling after the first response', async () => {
    const { tracker, outcomes } = await loadTracker()
    tracker.beginStartupSettling()

    await tracker.trackStartupRead(async () => 'documents')
    // 同一轮里由响应触发的下一条读请求仍然属于首批。
    const chained = tracker.trackStartupRead(async () => 'today')
    await chained
    await flushBatch()

    expect(outcomes).toEqual([{ ok: true, requests: 2 }])
  })

  it('reports a failure outcome once when any first-screen read fails, keeping the error intact', async () => {
    const { tracker, outcomes } = await loadTracker()
    const failure = new Error('本地服务未能就绪')
    tracker.beginStartupSettling()

    const ok = tracker.trackStartupRead(async () => 'documents')
    const failed = tracker.trackStartupRead(() => Promise.reject(failure))

    await expect(failed).rejects.toBe(failure)
    await ok
    await flushBatch()

    expect(outcomes).toEqual([{ ok: false, requests: 2 }])
  })

  it('reports a failure outcome when the shell never becomes ready', async () => {
    const { tracker, outcomes } = await loadTracker()

    // 启动门在就绪之前就给出失败结论：没有首屏数据可等，也必须留一条事件。
    tracker.failStartupSettling()
    expect(outcomes).toEqual([{ ok: false, requests: 0 }])

    // 之后的读请求既不计入，也不会挤进第二条结论。
    tracker.beginStartupSettling()
    await tracker.trackStartupRead(async () => 'documents')
    await flushBatch()
    expect(outcomes).toEqual([{ ok: false, requests: 0 }])
  })

  it('settles a zero-read first screen on the fallback window instead of staying silent', async () => {
    vi.useFakeTimers()
    const { tracker, outcomes } = await loadTracker()
    tracker.beginStartupSettling()

    await vi.advanceTimersByTimeAsync(tracker.NO_READ_TIMEOUT_MS - 1)
    expect(outcomes).toEqual([])

    await vi.advanceTimersByTimeAsync(1)
    expect(outcomes).toEqual([{ ok: true, requests: 0 }])
  })

  it('counts and reports reads only inside the startup batch, never after it settled', async () => {
    const { tracker, outcomes } = await loadTracker()
    tracker.beginStartupSettling()

    await tracker.trackStartupRead(async () => 'documents')
    await flushBatch()
    expect(outcomes).toHaveLength(1)

    // 用户后续操作发出的读请求不属于首屏：不计数、不产生第二条事件。
    await tracker.trackStartupRead(async () => 'notes')
    await flushBatch()
    expect(outcomes).toEqual([{ ok: true, requests: 1 }])
  })
})
