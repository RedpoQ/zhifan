import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { TERMINAL_RUN_STATES, type AgentEvent, type RunView } from './agent'
import { AgentRunTracker, runBlocksSending, runHasNotFinished, type RunSource } from './agent-runs'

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

  // PR #860 W2：applied 回执可能恰好落在「本轮 drain 结束」与「getRun 看到终态」
  // 之间。看到终态时必须再读一次事件尾部，否则事件集永远停在「有 confirmed、
  // 无 applied」，把已提交说成没有拿到执行结果。
  it('drains the event tail again when getRun reports a terminal state', async () => {
    const client = source()
    client.getRunEvents
      .mockResolvedValueOnce({ events: [event(1), event(2)], nextCursor: 2, hasMore: false })
      .mockResolvedValueOnce({
        events: [event(1), event(2), event(3)],
        nextCursor: 3,
        hasMore: false,
      })
    client.getRun.mockResolvedValue(run('completed', 3))
    const tracker = new AgentRunTracker(client, 'run-1', run('running'))

    const snapshot = await tracker.pollOnce()

    expect(client.getRunEvents).toHaveBeenCalledTimes(2)
    expect(client.getRunEvents).toHaveBeenLastCalledWith('run-1', 2, { limit: 100 })
    expect(snapshot.state).toBe('completed')
    expect(snapshot.events.map((item) => item.seq)).toEqual([1, 2, 3])
    expect(snapshot.eventsComplete).toBe(true)
    expect(snapshot.polling).toBe(false)
  })

  it('keeps the run open until a terminal tail drain succeeds', async () => {
    const client = source()
    client.getRunEvents
      .mockResolvedValueOnce({ events: [event(1), event(2)], nextCursor: 2, hasMore: false })
      .mockRejectedValueOnce(new Error('事件读取失败'))
      .mockResolvedValue({
        events: [event(1), event(2), event(3)],
        nextCursor: 3,
        hasMore: false,
      })
    client.getRun.mockResolvedValue(run('completed', 3))
    const tracker = new AgentRunTracker(client, 'run-1', run('running'))

    const failed = await tracker.pollOnce()
    expect(failed.state).toBe('running')
    expect(failed.eventsComplete).toBe(false)
    expect(failed.error).toBe('事件读取失败')

    const settled = await tracker.pollOnce()
    expect(settled.state).toBe('completed')
    expect(settled.events.map((item) => item.seq)).toEqual([1, 2, 3])
    expect(settled.eventsComplete).toBe(true)
  })

  it('marks a terminal run incomplete when the tail page has a sequence gap', async () => {
    const client = source()
    client.getRunEvents
      .mockResolvedValueOnce({ events: [event(1), event(2)], nextCursor: 2, hasMore: false })
      .mockResolvedValueOnce({ events: [event(5)], nextCursor: 5, hasMore: false })
    client.getRun.mockResolvedValue(run('interrupted', 5))
    const tracker = new AgentRunTracker(client, 'run-1', run('running'))

    const snapshot = await tracker.pollOnce()

    expect(snapshot.state).toBe('interrupted')
    expect(snapshot.eventsComplete).toBe(false)
    expect(snapshot.needsRefetch).toBe(true)
    expect(snapshot.polling).toBe(false)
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

  // D-05：停止之后到达的响应属于已经不存在的观察者。迟到的 `running` 写回去
   // 会让面板永远显示「教练正在回复」，而实际上没人再轮询它了。
  it('drops a run response that arrives after stop()', async () => {
    const client = source()
    let release: (value: RunView) => void = () => {}
    client.getRun.mockReturnValue(
      new Promise<RunView>((resolve) => {
        release = resolve
      }),
    )
    const tracker = new AgentRunTracker(client, 'run-1', run('queued'))

    const cycle = tracker.pollOnce()
    tracker.stop()
    release(run('running'))
    await cycle

    const snapshot = tracker.getSnapshot()
    expect(snapshot.state).toBe('queued')
    expect(snapshot.run?.state).toBe('queued')
    expect(snapshot.polling).toBe(false)
  })

  it('drops events that arrive after stop()', async () => {
    const client = source()
    let release: (value: { events: AgentEvent[]; nextCursor: number; hasMore: boolean }) => void =
      () => {}
    client.getRunEvents.mockReturnValue(
      new Promise((resolve) => {
        release = resolve
      }),
    )
    const tracker = new AgentRunTracker(client, 'run-1', run('queued'))

    const cycle = tracker.pollOnce()
    tracker.stop()
    release({ events: [event(1)], nextCursor: 1, hasMore: false })
    await cycle

    expect(tracker.getSnapshot().events).toEqual([])
    expect(tracker.getSnapshot().lastSeq).toBe(0)
  })

  it('still adopts the cancel answer when local polling was stopped first', async () => {
    // 用户点「停止」：先停轮询、再显式取消。取消的响应是这次点击的结果，
    // 不是迟到的轮询，必须落到快照上（否则面板停在 running）。
    const client = source()
    const tracker = new AgentRunTracker(client, 'run-1', run('running'))

    tracker.stop()
    await tracker.cancel('user')

    expect(tracker.getSnapshot().state).toBe('cancelled')
  })

  // D-05（另一半）：用户点了停止，输入就不再等取消请求的网络往返。run 的真实状态
  // 仍然只看 `state`，所以「我点了停止」不会被显示成「已经停了」。
  it('unblocks sending the moment the user cancels, before the cancel answer arrives', async () => {
    const client = source()
    let release: (value: RunView) => void = () => {}
    client.cancelRun.mockReturnValue(
      new Promise<RunView>((resolve) => {
        release = resolve
      }),
    )
    const tracker = new AgentRunTracker(client, 'run-1', run('running'))
    expect(runBlocksSending(tracker.getSnapshot())).toBe(true)

    const pending = tracker.cancel('user')

    // 请求还在路上：输入已经解锁，但 run 状态仍是服务端的事实（running）。
    expect(runBlocksSending(tracker.getSnapshot())).toBe(false)
    expect(tracker.getSnapshot().cancelRequested).toBe(true)
    expect(tracker.getSnapshot().state).toBe('running')
    expect(runHasNotFinished(tracker.getSnapshot())).toBe(true)

    release(run('cancelled'))
    await pending
    expect(tracker.getSnapshot().state).toBe('cancelled')
    expect(tracker.getSnapshot().cancelRequested).toBe(false)
  })

  it('does not re-block sending when the cancel answer is not terminal yet', async () => {
    // 响应只能确认，不能反过来锁住输入：服务端如果还在收尾，用户仍然能继续发。
    const client = source()
    client.cancelRun.mockResolvedValue(run('running'))
    const tracker = new AgentRunTracker(client, 'run-1', run('running'))

    await tracker.cancel('user')

    expect(tracker.getSnapshot().state).toBe('running')
    expect(tracker.getSnapshot().cancelRequested).toBe(true)
    expect(runBlocksSending(tracker.getSnapshot())).toBe(false)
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
