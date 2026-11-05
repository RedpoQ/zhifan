import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { TERMINAL_RUN_STATES, type AgentEvent, type RunView } from './agent'
import { AgentRunTracker, type RunSource } from './agent-runs'

function event(seq: number, text = `t${seq}`): AgentEvent {
  return {
    runId: 'run-1',
    seq,
    type: 'text_delta',
    timestamp: '2026-11-05T12:00:00+00:00',
    payload: { text },
  }
}

function run(state: RunView['state'] = 'running', lastSeq = 0): RunView {
  return {
    runId: 'run-1',
    conversationId: 'conv-1',
    state,
    runtimeKind: 'fake',
    finishReason: null,
    errorCode: null,
    errorMessage: null,
    httpStatus: null,
    providerCode: null,
    lastSeq,
    createdAt: '2026-11-05T12:00:00+00:00',
    updatedAt: '2026-11-05T12:00:00+00:00',
  }
}

type SourceMock = RunSource & {
  getRun: ReturnType<typeof vi.fn>
  getRunEvents: ReturnType<typeof vi.fn>
  cancelRun: ReturnType<typeof vi.fn>
}

function source(): SourceMock {
  return {
    getRun: vi.fn().mockResolvedValue(run()),
    getRunEvents: vi.fn().mockResolvedValue({ events: [], nextCursor: 0, hasMore: false }),
    cancelRun: vi.fn().mockResolvedValue(run('cancelled')),
  } as unknown as SourceMock
}

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('AgentRunTracker', () => {
  it('merges pages without duplicating an event that was already seen', async () => {
    const client = source()
    client.getRunEvents
      .mockResolvedValueOnce({ events: [event(1), event(2)], nextCursor: 2, hasMore: false })
      .mockResolvedValueOnce({
        events: [event(2), event(3)],
        nextCursor: 3,
        hasMore: false,
      })
    const tracker = new AgentRunTracker(client, 'run-1')

    await tracker.pollOnce()
    await tracker.pollOnce()

    const snapshot = tracker.getSnapshot()
    expect(snapshot.events.map((item) => item.seq)).toEqual([1, 2, 3])
    expect(snapshot.lastSeq).toBe(3)
    expect(client.getRunEvents).toHaveBeenLastCalledWith('run-1', 2, { limit: 100 })
  })

  it('keeps the cursor and refetches when a page skips a sequence number', async () => {
    const client = source()
    client.getRunEvents
      .mockResolvedValueOnce({ events: [event(3)], nextCursor: 3, hasMore: false })
      .mockResolvedValueOnce({
        events: [event(1), event(2), event(3)],
        nextCursor: 3,
        hasMore: false,
      })
    const tracker = new AgentRunTracker(client, 'run-1')

    await tracker.pollOnce()
    expect(tracker.getSnapshot().events).toEqual([])
    expect(tracker.getSnapshot().lastSeq).toBe(0)
    expect(tracker.getSnapshot().needsRefetch).toBe(true)
    expect(tracker.getSnapshot().error).toContain('事件序号不连续')

    await tracker.pollOnce()
    const snapshot = tracker.getSnapshot()
    expect(snapshot.events.map((item) => item.seq)).toEqual([1, 2, 3])
    expect(snapshot.needsRefetch).toBe(false)
    expect(snapshot.error).toBeNull()
  })

  it('follows hasMore until the run is drained', async () => {
    const client = source()
    client.getRunEvents
      .mockResolvedValueOnce({ events: [event(1)], nextCursor: 1, hasMore: true })
      .mockResolvedValueOnce({ events: [event(2)], nextCursor: 2, hasMore: false })
    const tracker = new AgentRunTracker(client, 'run-1')

    await tracker.pollOnce()

    expect(client.getRunEvents).toHaveBeenCalledTimes(2)
    expect(tracker.getSnapshot().events.map((item) => item.seq)).toEqual([1, 2])
  })

  it('stops polling once the run reaches a terminal state', async () => {
    const client = source()
    client.getRun.mockResolvedValue(run('completed', 1))
    client.getRunEvents.mockResolvedValue({
      events: [event(1)],
      nextCursor: 1,
      hasMore: false,
    })
    const tracker = new AgentRunTracker(client, 'run-1')

    tracker.start()
    await vi.advanceTimersByTimeAsync(0)

    const snapshot = tracker.getSnapshot()
    expect(snapshot.state).toBe('completed')
    expect(snapshot.polling).toBe(false)
    expect(TERMINAL_RUN_STATES.has(snapshot.state)).toBe(true)

    const calls = client.getRun.mock.calls.length
    await vi.advanceTimersByTimeAsync(30_000)
    expect(client.getRun.mock.calls.length).toBe(calls)
  })

  it('backs off on failure and resets the delay after a success', async () => {
    const client = source()
    client.getRunEvents.mockRejectedValue(new Error('后端不可用'))
    const tracker = new AgentRunTracker(client, 'run-1', null, {
      initialIntervalMs: 100,
      backoffFactor: 2,
      maxIntervalMs: 400,
    })

    tracker.start()
    await vi.advanceTimersByTimeAsync(0)
    expect(client.getRunEvents).toHaveBeenCalledTimes(1)
    expect(tracker.getSnapshot().error).toBe('后端不可用')

    // First failure: next attempt after 200ms, not 100ms.
    await vi.advanceTimersByTimeAsync(199)
    expect(client.getRunEvents).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(client.getRunEvents).toHaveBeenCalledTimes(2)

    // Second failure: 400ms (the cap).
    await vi.advanceTimersByTimeAsync(399)
    expect(client.getRunEvents).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(1)
    expect(client.getRunEvents).toHaveBeenCalledTimes(3)

    // A success resets the delay back to the initial interval.
    client.getRunEvents.mockResolvedValue({ events: [], nextCursor: 0, hasMore: false })
    await vi.advanceTimersByTimeAsync(400)
    expect(client.getRunEvents).toHaveBeenCalledTimes(4)
    await vi.advanceTimersByTimeAsync(99)
    expect(client.getRunEvents).toHaveBeenCalledTimes(4)
    await vi.advanceTimersByTimeAsync(1)
    expect(client.getRunEvents).toHaveBeenCalledTimes(5)

    tracker.stop()
  })

  it('cancel asks the server for a business cancel and adopts its answer', async () => {
    const client = source()
    const tracker = new AgentRunTracker(client, 'run-1', run('running'))

    await tracker.cancel('user')

    expect(client.cancelRun).toHaveBeenCalledWith('run-1', 'user')
    expect(tracker.getSnapshot().state).toBe('cancelled')
    expect(tracker.getSnapshot().polling).toBe(false)
  })

  it('stop clears the pending timer so no further request is sent', async () => {
    const client = source()
    const tracker = new AgentRunTracker(client, 'run-1')

    tracker.start()
    await vi.advanceTimersByTimeAsync(0)
    expect(client.getRun.mock.calls.length).toBe(1)

    tracker.stop()
    await vi.advanceTimersByTimeAsync(10_000)
    expect(client.getRun.mock.calls.length).toBe(1)
    expect(tracker.getSnapshot().polling).toBe(false)
  })

  it('notifies subscribers with the current snapshot on subscribe', () => {
    const client = source()
    const tracker = new AgentRunTracker(client, 'run-1', run('queued'))
    const seen: string[] = []

    const unsubscribe = tracker.subscribe((snapshot) => seen.push(snapshot.state))
    unsubscribe()

    expect(seen).toEqual(['queued'])
  })
})
