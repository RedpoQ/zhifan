import type { AgentEvent, RunState, RunView } from './agent'
import { TERMINAL_RUN_STATES } from './agent'

/**
 * Owner of the client-side run state: polling, de-duplication, gap recovery,
 * backoff and cancellation.
 *
 * Why polling: the frozen IPC transport returns one complete body per request
 * and has no streaming frame, so an agent run is observed with bounded
 * incremental `GET .../events?after=N` pages. This module keeps that decision in
 * one place, so no page or component invents its own timer.
 *
 * Guarantees:
 * - events are de-duplicated by `seq` and kept sorted, so a retried page never
 *   duplicates text;
 * - a page whose first `seq` does not follow the local cursor is discarded and
 *   the cursor is kept, so a truncated page can never silently skip content;
 * - polling stops at the first terminal state and on `stop()`;
 * - when the run turns terminal the event tail is drained once more before the
 *   stream closes, because an `applied` receipt can land between the last drain
 *   and the terminal `getRun` answer (PR #860 W2); `eventsComplete` says whether
 *   that final drain reached the end without a gap, so callers never turn an
 *   incomplete stream into "the confirmation produced no result";
 * - a response that arrives after `stop()` is dropped (a stopped observer has no
 *   owner left to show it to, and writing it back would resurrect `running`);
 * - a user cancel unlocks sending immediately (`cancelRequested`) while `state` keeps
 *   reporting the server's fact, so "I asked to stop" never renders as "it stopped";
 * - consecutive failures back off, and a success resets the delay.
 */

export type RunSource = {
  getRun(runId: string, signal?: AbortSignal): Promise<RunView>
  getRunEvents(
    runId: string,
    after: number,
    options?: { limit?: number; signal?: AbortSignal },
  ): Promise<{ events: AgentEvent[]; nextCursor: number; hasMore: boolean }>
  cancelRun(runId: string, reason?: string, signal?: AbortSignal): Promise<RunView>
}

export type RunTrackerSnapshot = {
  runId: string
  state: RunState
  run: RunView | null
  events: AgentEvent[]
  lastSeq: number
  polling: boolean
  error: string | null
  /** Set when a page had a sequence gap and the next poll must refetch. */
  needsRefetch: boolean
  /**
   * 用户已经要求停止这一条 run（本地事实）；服务端是否真的停下来了还没确认。
   *
   * 与 `state` 是**两件事**：`state` 只说服务端的事实，这个只回答「输入能不能继续」。
   * 取消请求的网络往返不能成为解锁输入的前提，否则点了停止之后按钮还要等一个 RTT
   * 才恢复（D-05 的另一半）。
   */
  cancelRequested: boolean
  /**
   * 终态已经观察到，且事件流已经读到最后一条（无缺口、无失败）。
   *
   * 只有它为 true 时，「事件里没有 applied」才可以读成「确认没有带来执行结果」。
   * 进入终态时总会补拉一次事件：applied 回执可能恰好落在「本轮事件读完」与
   * 「getRun 看到终态」之间（PR #860 W2）。
   */
  eventsComplete: boolean
}

export type RunTrackerOptions = {
  initialIntervalMs?: number
  maxIntervalMs?: number
  backoffFactor?: number
  pageSize?: number
  schedule?: (callback: () => void, delayMs: number) => number
  unschedule?: (handle: number) => void
}

const DEFAULT_INTERVAL_MS = 500
const DEFAULT_MAX_INTERVAL_MS = 4000
const DEFAULT_BACKOFF_FACTOR = 1.8
const DEFAULT_PAGE_SIZE = 100
/** 进入终态后补拉剩下的页；500 页（5 万条）远超一次 run 的全部事件。 */
const TERMINAL_DRAIN_PAGES = 500

type Listener = (snapshot: RunTrackerSnapshot) => void

type DrainOutcome = {
  /** A page skipped a seq: the local stream has a hole and must be refetched. */
  gap: boolean
  /** The loop reached a page with `hasMore: false`, so the tail is read. */
  complete: boolean
}

export class AgentRunTracker {
  private readonly source: RunSource
  private readonly runId: string
  private readonly initialIntervalMs: number
  private readonly maxIntervalMs: number
  private readonly backoffFactor: number
  private readonly pageSize: number
  private readonly schedule: (callback: () => void, delayMs: number) => number
  private readonly unschedule: (handle: number) => void

  private snapshot: RunTrackerSnapshot
  private readonly listeners = new Set<Listener>()
  private timer: number | null = null
  private delayMs: number
  private stopped = true
  private inFlight = false
  /**
   * 观察代次：`stop()` 与 `start()` 都 +1。在途响应自己记下开始时的代次，回来时
   * 代次不一致就整份丢弃（D-05）。只靠 `stopped` 挡不住：响应已经在路上。
   */
  private epoch = 0

  constructor(source: RunSource, runId: string, initial: RunView | null = null, options: RunTrackerOptions = {}) {
    this.source = source
    this.runId = runId
    this.initialIntervalMs = options.initialIntervalMs ?? DEFAULT_INTERVAL_MS
    this.maxIntervalMs = options.maxIntervalMs ?? DEFAULT_MAX_INTERVAL_MS
    this.backoffFactor = options.backoffFactor ?? DEFAULT_BACKOFF_FACTOR
    this.pageSize = options.pageSize ?? DEFAULT_PAGE_SIZE
    this.schedule =
      options.schedule ?? ((callback, delayMs) => setTimeout(callback, delayMs) as unknown as number)
    this.unschedule = options.unschedule ?? ((handle) => clearTimeout(handle))
    this.delayMs = this.initialIntervalMs
    this.snapshot = {
      runId,
      state: initial?.state ?? 'queued',
      run: initial,
      events: [],
      lastSeq: 0,
      polling: false,
      error: null,
      needsRefetch: false,
      cancelRequested: false,
      eventsComplete: false,
    }
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener)
    listener(this.snapshot)
    return () => {
      this.listeners.delete(listener)
    }
  }

  getSnapshot(): RunTrackerSnapshot {
    return this.snapshot
  }

  get isTerminal(): boolean {
    return TERMINAL_RUN_STATES.has(this.snapshot.state)
  }

  start(): void {
    if (!this.stopped || this.isTerminal) {
      return
    }
    this.epoch += 1
    this.stopped = false
    this.patch({ polling: true })
    this.enqueue(0)
  }

  stop(): void {
    this.epoch += 1
    this.stopped = true
    if (this.timer !== null) {
      this.unschedule(this.timer)
      this.timer = null
    }
    this.patch({ polling: false })
  }

  async cancel(reason = 'user'): Promise<void> {
    const epoch = this.epoch
    // 点下停止的这一刻就是事实：先解锁输入，再去问服务端。`state` 不动，所以
    // 服务端还在跑的时候界面不会说「已停止」。
    this.patch({ cancelRequested: true })
    const run = await this.source.cancelRun(this.runId, reason)
    // 用户点了停止之后才发出的取消：`.stop()` 已经先 +1，所以这里拿到的代次是
    // 停止之后的当前值，它的响应可以落地。而在途轮询手里的旧代次一律被丢弃。
    if (epoch !== this.epoch) return
    const terminal = TERMINAL_RUN_STATES.has(run.state)
    let eventsComplete = this.snapshot.eventsComplete
    if (terminal) {
      eventsComplete = false
      try {
        const tail = await this.drainEvents(epoch, TERMINAL_DRAIN_PAGES)
        if (epoch !== this.epoch) return
        eventsComplete = tail.complete && !tail.gap
      } catch {
        if (epoch !== this.epoch) return
        // 取消这个事实仍然成立，但事件没读全：不能据此说「没有执行结果」。
        eventsComplete = false
      }
    }
    // 响应只确认，不能反过来锁住输入：还不是终态就继续让输入可用。
    this.patch({
      run,
      state: run.state,
      eventsComplete,
      cancelRequested: !terminal,
    })
    if (terminal) {
      this.stop()
    }
  }

  /** One polling cycle; safe to call directly in tests. */
  async pollOnce(): Promise<RunTrackerSnapshot> {
    if (this.inFlight) {
      return this.snapshot
    }
    const epoch = this.epoch
    this.inFlight = true
    try {
      const drained = await this.drainEvents(epoch)
      if (epoch !== this.epoch) return this.snapshot
      const run = await this.source.getRun(this.runId)
      if (epoch !== this.epoch) return this.snapshot
      const terminal = TERMINAL_RUN_STATES.has(run.state)
      let gap = drained.gap
      let eventsComplete = false
      if (terminal) {
        // 事件读完与看到终态之间（T1,T2] 仍可能有 applied 回执落地：关流之前
        // 把尾部再读到尾，这样「有 confirmed、无 applied」才是真的事实。
        const tail = await this.drainEvents(epoch, TERMINAL_DRAIN_PAGES)
        if (epoch !== this.epoch) return this.snapshot
        gap = tail.gap
        eventsComplete = tail.complete && !tail.gap
      }
      this.patch({
        run,
        state: run.state,
        eventsComplete,
        ...(gap ? {} : { error: null, needsRefetch: false }),
      })
      this.delayMs = this.initialIntervalMs
      if (terminal) {
        this.stop()
      }
      return this.snapshot
    } catch (error) {
      if (epoch !== this.epoch) return this.snapshot
      this.delayMs = Math.min(Math.round(this.delayMs * this.backoffFactor), this.maxIntervalMs)
      this.patch({
        error: error instanceof Error ? error.message : '运行状态读取失败',
      })
      return this.snapshot
    } finally {
      this.inFlight = false
    }
  }

  private async drainEvents(epoch: number, maxPages = 20): Promise<DrainOutcome> {
    // Loops at most `maxPages` per call so one slow run cannot occupy the client;
    // the cursor is durable, so the next poll simply continues.
    for (let guard = 0; guard < maxPages; guard += 1) {
      const page = await this.source.getRunEvents(this.runId, this.snapshot.lastSeq, {
        limit: this.pageSize,
      })
      if (epoch !== this.epoch) return { gap: false, complete: false }
      if (page.events.length === 0) {
        return { gap: false, complete: true }
      }
      const expected = this.snapshot.lastSeq + 1
      // A gap is the only fatal shape: the page starts after the next expected
      // seq, or its own seqs are not consecutive. A page that repeats an event
      // we already have is harmless and is merged below.
      const startsTooLate = page.events[0].seq > expected
      const internallyBroken = page.events.some(
        (item, index) => index > 0 && item.seq !== page.events[index - 1].seq + 1,
      )
      if (startsTooLate || internallyBroken) {
        this.patch({ needsRefetch: true, error: '事件序号不连续，正在重新拉取' })
        return { gap: true, complete: false }
      }
      this.appendEvents(page.events)
      if (!page.hasMore) {
        return { gap: false, complete: true }
      }
    }
    return { gap: false, complete: false }
  }

  private appendEvents(events: AgentEvent[]): void {
    const bySeq = new Map<number, AgentEvent>()
    for (const event of this.snapshot.events) {
      bySeq.set(event.seq, event)
    }
    for (const event of events) {
      bySeq.set(event.seq, event)
    }
    const merged = [...bySeq.values()].sort((left, right) => left.seq - right.seq)
    const lastSeq = merged.length ? merged[merged.length - 1].seq : this.snapshot.lastSeq
    this.patch({ events: merged, lastSeq })
  }

  private enqueue(delayMs: number): void {
    if (this.stopped) {
      return
    }
    if (this.timer !== null) {
      this.unschedule(this.timer)
    }
    this.timer = this.schedule(() => {
      this.timer = null
      void this.pollOnce().then(() => {
        if (this.stopped || this.isTerminal) {
          this.patch({ polling: false })
          return
        }
        this.enqueue(this.delayMs)
      })
    }, delayMs)
  }

  private patch(partial: Partial<RunTrackerSnapshot>): void {
    this.snapshot = { ...this.snapshot, ...partial }
    for (const listener of this.listeners) {
      listener(this.snapshot)
    }
  }
}

/**
 * 这条 run 在服务端还没到终态。**与「输入是否被拦住」无关**：
 * 用它决定「要不要显示停止键 / 正在回复的提示」，不要用它决定能不能发。
 */
export function runHasNotFinished(snapshot: RunTrackerSnapshot | null): boolean {
  return snapshot !== null && !TERMINAL_RUN_STATES.has(snapshot.state)
}

/**
 * 这一条 run 现在还该拦住下一条发送吗？
 *
 * 判据只有一个：run 未到终态，且用户没有要求停止。用户要求停止之后就不再拦——
 * 能不能发是用户的决定，不该等取消请求的网络往返（D-05）。run 是否真的结束仍然
 * 只看 `state`，两件事不合并。
 */
export function runBlocksSending(snapshot: RunTrackerSnapshot | null): boolean {
  if (snapshot === null) return false
  return runHasNotFinished(snapshot) && !snapshot.cancelRequested
}
