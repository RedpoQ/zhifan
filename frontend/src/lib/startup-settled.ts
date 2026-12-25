/**
 * 首屏数据就绪（`frontend.settled`）的唯一判定点。
 *
 * ## 为什么需要它
 *
 * #427 的启动基线只有两段：`process.start → 窗口可见`、`process.start →
 * backend.ready`。第三段「前端把首屏数据画出来」一直没有事件。#472 的
 * `frontend.workspace_visible` 只说明**外壳框架**已经提交首帧（那时还没有任何业务
 * 读请求；#493 把它钉在框架自己的首次 commit 上），拿它当 settled 会把这段缩短到
 * 接近 0。
 *
 * 所以这里用一个独立模块数**首批读请求**：启动门把后端就绪的结论写下来时开始
 * 计数（`beginStartupSettling`），统一 transport 派发每一条读请求时进出计数
 * （`trackStartupRead`），批次全部结束（含失败）时**只通知一次**
 * （`subscribeStartupSettled`）。启动门把结论交给 `recordFrontendSettled`。
 *
 * ## 口径
 *
 * - 「首批读请求」= 后端就绪后、批次结束前派发的每一条 GET。写请求不计入：它们
 *   由用户操作发起，不是首屏数据。
 * - 批次结束 = 最后一条读请求结束后的一个宏任务里没有新的读请求。用宏任务而不是
 *   立即结束，是为了让「读到 A 再读 B」这种链式首屏也落在同一批里；代价是一个
 *   任务队列的延迟，对秒级启动指标可忽略。
 * - 记录点在启动门拿到结论后的**渲染提交之后**（`useEffect`），不是响应到达的
 *   那一刻：读请求结束 != 已经画出来。
 * - **失败也算 settled**：任一首屏读请求失败、或启动门自己失败（后端永远没就绪），
 *   都记录一次 `ok=false`。指标缺席比指标偏大更难排查，所以不允许沉默。
 * - 一个进程一次启动只记录一次：`phase` 一旦到 `settled` 就不再计数、不再通知，
 *   重试或重复渲染都不会产生第二条事件。
 */

/** 一次启动只可能产生一个结论。 */
export interface StartupSettledOutcome {
  /** 首批读请求全部成功、且确实就绪过，才为 `true`。 */
  ok: boolean
  /** 这一批计入的读请求条数。只有计数，没有路径、方法或内容。 */
  requests: number
}

type Listener = (outcome: StartupSettledOutcome) => void

/**
 * 最后一条读请求结束后再等一个宏任务：同一轮里由响应触发的链式读请求仍然算在
 * 首批里，不会把 settled 提前到「数据只画了一半」。
 */
export const BATCH_FLUSH_DELAY_MS = 0
/**
 * 就绪之后一条读请求都没有时的兜底结论。没有它，一个不发读请求的首屏会让指标
 * 永远缺席；`requests=0` 会把这种情况暴露出来，而不是悄悄记成一个正常的耗时。
 */
export const NO_READ_TIMEOUT_MS = 5000

type Phase = 'idle' | 'collecting' | 'settled'

let phase: Phase = 'idle'
let pendingReads = 0
let requestCount = 0
let sawFailure = false
let flushTimer: ReturnType<typeof setTimeout> | undefined
let noReadTimer: ReturnType<typeof setTimeout> | undefined
const listeners = new Set<Listener>()

/**
 * 启动门把后端就绪的结论写下来之前调用，开始数首批读请求。
 *
 * 重复调用（重试、重复渲染）是空操作：一个进程只数一次。
 */
export function beginStartupSettling(): void {
  if (phase !== 'idle') return
  phase = 'collecting'
  pendingReads = 0
  requestCount = 0
  sawFailure = false
  armNoReadTimeout()
}

/**
 * 启动门拿到启动失败的结论时调用：数据永远不会就绪，也要记录一次。
 *
 * 这是「失败也算 settled」的另一半——不是首屏读请求失败，而是根本没有首屏数据。
 */
export function failStartupSettling(): void {
  if (phase === 'settled') return
  settle(false)
}

/**
 * 包住一条首屏读请求，进出计数并保留原结果（成功值、失败原因、取消都不改写）。
 *
 * 计数窗口外是零开销直通：`settled` 之后（用户后续操作）不再计数。
 */
export function trackStartupRead<T>(run: () => Promise<T>): Promise<T> {
  if (phase !== 'collecting') return run()

  let finished = false
  const finish = (ok: boolean) => {
    if (finished) return
    finished = true
    if (!ok) sawFailure = true
    pendingReads -= 1
    if (pendingReads === 0 && phase === 'collecting') scheduleBatchFlush()
  }

  pendingReads += 1
  requestCount += 1
  // 新读请求意味着批次还没结束：取消已经排上的收尾与空批次兜底。
  clearFlushTimer()
  clearNoReadTimeout()

  let result: Promise<T>
  try {
    result = run()
  } catch (error) {
    finish(false)
    throw error
  }
  return result.then(
    (value) => {
      finish(true)
      return value
    },
    (error: unknown) => {
      finish(false)
      throw error
    },
  )
}

/**
 * 订阅唯一的启动结论，返回取消订阅。
 *
 * 结论只在 settle 的那一刻通知一次，**不重放**：订阅发生在启动门挂载时（早于任何
 * 就绪/失败结论），而重放会让「一次启动一条事件」变成「一次订阅一条事件」。
 */
export function subscribeStartupSettled(listener: Listener): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

function scheduleBatchFlush() {
  clearFlushTimer()
  flushTimer = setTimeout(() => {
    flushTimer = undefined
    // 这一个宏任务里真的没有新读请求了，批次结束。
    if (pendingReads === 0) settle(!sawFailure)
  }, BATCH_FLUSH_DELAY_MS)
}

function armNoReadTimeout() {
  clearNoReadTimeout()
  noReadTimer = setTimeout(() => {
    noReadTimer = undefined
    if (pendingReads === 0 && requestCount === 0) settle(true)
  }, NO_READ_TIMEOUT_MS)
}

function clearFlushTimer() {
  if (flushTimer !== undefined) {
    clearTimeout(flushTimer)
    flushTimer = undefined
  }
}

function clearNoReadTimeout() {
  if (noReadTimer !== undefined) {
    clearTimeout(noReadTimer)
    noReadTimer = undefined
  }
}

function settle(ok: boolean) {
  if (phase === 'settled') return
  phase = 'settled'
  clearFlushTimer()
  clearNoReadTimeout()
  const final: StartupSettledOutcome = { ok, requests: requestCount }
  for (const listener of [...listeners]) listener(final)
}
