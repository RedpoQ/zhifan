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

type Listener = (snapshot: RunTrackerSnapshot) => void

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
    this.stopped = false
    this.patch({ polling: true })
    this.enqueue(0)
  }

  stop(): void {
    this.stopped = true
    if (this.timer !== null) {
      this.unschedule(this.timer)
      this.timer = null
    }
    this.patch({ polling: false })
  }

  async cancel(reason = 'user'): Promise<void> {
    const run = await this.source.cancelRun(this.runId, reason)
    this.patch({ run, state: run.state })
    if (TERMINAL_RUN_STATES.has(run.state)) {
      this.stop()
    }
  }

  /** One polling cycle; safe to call directly in tests. */
  async pollOnce(): Promise<RunTrackerSnapshot> {
    if (this.inFlight) {
      return this.snapshot
    }
    this.inFlight = true
    try {
      const gap = await this.drainEvents()
      const run = await this.source.getRun(this.runId)
      this.patch({
        run,
        state: run.state,
        ...(gap ? {} : { error: null, needsRefetch: false }),
      })
      this.delayMs = this.initialIntervalMs
      if (TERMINAL_RUN_STATES.has(run.state)) {
        this.stop()
      }
      return this.snapshot
    } catch (error) {
      this.delayMs = Math.min(Math.round(this.delayMs * this.backoffFactor), this.maxIntervalMs)
      this.patch({
        error: error instanceof Error ? error.message : '运行状态读取失败',
      })
      return this.snapshot
    } finally {
      this.inFlight = false
    }
  }

  private async drainEvents(): Promise<boolean> {
    // Loops at most 20 pages per poll so one slow run cannot occupy the client;
    // the cursor is durable, so the next poll simply continues.
    for (let guard = 0; guard < 20; guard += 1) {
      const page = await this.source.getRunEvents(this.runId, this.snapshot.lastSeq, {
        limit: this.pageSize,
      })
      if (page.events.length === 0) {
        return false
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
        return true
      }
      this.appendEvents(page.events)
      if (!page.hasMore) {
        return false
      }
    }
    return false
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
