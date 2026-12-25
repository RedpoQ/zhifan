/**
 * 巩固题包生成的会话编排（#1229）：发起 → 轮询 → 取题包；取消时取消会话本身。
 *
 * 这一层存在的理由与讲解那侧相同：把「一次出题从哪来、到哪结束」收成一处。面板
 * 不该知道会话行、轮询节奏、`interrupted` 与 `failed` 的区别；会话客户端不该
 * 知道「完成后题包从哪读」。
 *
 * 三条语义在这里定下，别处不重复：
 *
 * 1. **完成不等于题包**。会话只说「有一个题包落库了」，内容仍然从既有的读接口
 *    拿（0 次模型调用、不写库）。解码与降级留在那个所有者里，本层不造第二份投影。
 * 2. **中止就是取消，而且是对后端的取消**。只 abort 本地轮询会把一次出题留在
 *    后端继续跑，学习者以为它停了、其实下次刷新又冒出结果。取消让未提交的题包
 *    写入被拒绝（§9.3），旧题包保持不变。
 * 3. **中断/失败/取消都收敛到「旧题仍然可以练」**。它们不是同一句话，但对面板是
 *    同一件事：这次没有换上新题包，已经显示的题目不该消失。区分留给调用方读
 *    `session.state`，本层只保证不把旧内容清掉。
 */
import {
  cancelPracticePackSession,
  getPracticePackSession,
  isSettledPackSession,
  isUnproductivePackSession,
  pollPracticePackSession,
  readPracticePackSession,
  resolvePracticePackSession,
  startPracticePackSession,
  type PracticePackPreview,
  type PracticePackSession,
  type PracticePackSessionResolution,
} from '@/lib/clients/practice-pack-sessions'

export type { PracticePackSessionResolution }
import { generatePracticePack, getPracticePack } from '@/lib/clients/study-threads'

export interface RunPracticePackGenerationInput {
  regenerate?: boolean
  focusHint?: string
  /**
   * 这一次点击的名字。同一个键重发只会得到同一个结果，换一组参数是冲突。
   *
   * 由调用方为**每一次用户点击**生成一个新的键，并在重试那一次点击时复用同一个
   * 键：这样「点了两次」是两次请求，「一次请求的答复丢了再问一次」仍然是一次。
   */
  idempotencyKey?: string
}

/** 一次用户点击的请求键：调用方每次点击生成一个，重试同一次点击时复用。 */
export function newPracticePackRequestKey(): string {
  const random = globalThis.crypto?.randomUUID?.()
  return random ?? `pack-${Date.now()}-${Math.floor(Math.random() * 1e9)}`
}

export interface RunPracticePackGenerationOptions {
  signal?: AbortSignal
  /** 每一次轮询（含第一次）都会回调，面板据此画状态。 */
  onSession?: (session: PracticePackSession) => void
  /**
   * 生成中先读到的第一道题（#1231）；`null` 表示「这次还没有可读的题」。
   *
   * 和 `onSession` 分开，因为它们是两件事：会话说这次尝试跑到哪了，预览说现在能先
   * 读到哪道题。合在一起会让每个 `state` 变化都带一道题，而那道题只有一次。
   */
  onPreview?: (preview: PracticePackPreview | null) => void
  intervalMs?: number
  /** 题包读取的注入点，默认是既有 client 的读函数。 */
  read?: typeof getPracticePack
}

/**
 * 一次出题没有产出新题包。
 *
 * `session` 带着终态与冻结错误码，调用方不必猜；`message` 是给学习者看的一句
 * 话。它只是「这次没成」，不代表已有的题组不能用。
 */
export class PracticePackGenerationUnproductive extends Error {
  readonly session: PracticePackSession

  constructor(session: PracticePackSession) {
    super(
      session.state === 'interrupted'
        ? '后端重启，这次出题被中断。原来的题组仍然可以练习。'
        : session.errorMessage || '这次出题没有完成，原来的题组仍然可以练习。',
    )
    this.name = 'PracticePackGenerationUnproductive'
    this.session = session
  }
}

/**
 * 这一次的请求键在重试时还能不能复用：只有**结果未知**才可以。
 *
 * 后端把幂等键当成「这一次请求」的名字。会话已经落到 `failed` / `interrupted` /
 * `cancelled` 时，那个名字被一个明确结论占用了：同键再 POST 只会把原结论原样重放
 * 一次，用户点了重试却看到同一条失败——重试看起来永远无效。所以明确结论一律换新
 * 键，让它成为一次新的尝试。
 *
 * 只有结果真的未知时才复用同一个键：请求超时、连不上后端——那些情况下后端可能
 * 已经发布了题包、答复只是没回来，同键重发让它重放已发布的结果，而不是再付一次
 * 模型调用。判据是「服务端有没有给出明确答复」：`PracticePackGenerationUnproductive`
 * 与任何带 `code` 的错误都意味着已经作答，普通传输层 `Error` 才是结果未知。
 */
export function isPackRetryableWithSameKey(reason: unknown): boolean {
  if (reason instanceof PracticePackGenerationUnproductive) return false
  if (reason instanceof DOMException) return false
  const code = (reason as { code?: unknown } | null)?.code
  if (typeof code === 'string') return false
  return true
}

/** 取消后被中止：只是一个 AbortError，不该当成出题失败呈现。 */
function abortError(): Error {
  return new DOMException('出题已取消。', 'AbortError')
}

/**
 * 跑完整条出题链，返回正式题包（以及题包读取回执）。
 *
 * 同线程的重复调用由后端合并成一次模型调用；这里不做本地去重，因为本地去重只
 * 能挡住同一个标签页，挡不住刷新、重连和第二个窗口——那正是本单要修的东西。
 */
export async function runPracticePackGeneration(
  threadId: string,
  input: RunPracticePackGenerationInput,
  options: RunPracticePackGenerationOptions = {},
): Promise<PracticePackSessionResolution> {
  const signal = options.signal
  if (signal?.aborted) throw abortError()

  const started = await startPracticePackSession(
    threadId,
    {
      regenerate: input.regenerate,
      focusHint: input.focusHint,
      ...(input.idempotencyKey ? { idempotencyKey: input.idempotencyKey } : {}),
    },
    signal,
  )
  options.onSession?.(started)

  return finishPracticePackGeneration(threadId, started, options)
}

/**
 * 继续观察一次**已经存在**的出题：刷新、重连、或者第二个窗口。
 *
 * 这条路径从不创建会话：它只在 bundle 说这个线程有在途尝试时被调用，否则一次
 * 普通挂载就会替用户开一次生成——读页面不该产生模型调用（DEF-07）。
 */
export async function resumePracticePackGeneration(
  threadId: string,
  sessionId: string,
  options: RunPracticePackGenerationOptions = {},
): Promise<PracticePackSessionResolution> {
  const signal = options.signal
  if (signal?.aborted) throw abortError()

  const first = await getPracticePackSession(threadId, sessionId, signal)
  options.onSession?.(first)

  // 恢复只恢复这次尝试的状态，不恢复半截模型输出：一次已经写到一半的回复不是可以
  // 恢复的事实，刷新即清空（#1231）。所以 `onPreview` 不往轮询里传——重新挂载的面板
  // 看到的是「正在出题」，而不是一段没人验证过的题面。
  return finishPracticePackGeneration(threadId, first, {
    ...options,
    onPreview: undefined,
  })
}

/**
 * 直接读这个线程最近一次出题的会话；没有则 `null`。
 *
 * 与 bundle 的 `practicePackGeneration` 各回答一个问题：bundle 报在途，这里报
 * 最近一次（含已结束）。挂载时两者都不用，只在用户主动查看时读。
 */
export async function readLatestPracticePackSession(
  threadId: string,
  signal?: AbortSignal,
): Promise<PracticePackSession | null> {
  return readPracticePackSession(threadId, signal)
}

/** 从任意一个会话状态收尾：轮询到收敛，然后读题包、抛出取消或失败。 */
async function finishPracticePackGeneration(
  threadId: string,
  session: PracticePackSession,
  options: RunPracticePackGenerationOptions,
): Promise<PracticePackSessionResolution> {
  const signal = options.signal
  let settled = session
  if (!isSettledPackSession(settled) && settled.sessionId) {
    settled = await pollPracticePackSession(threadId, settled.sessionId, {
      onTick: tick => options.onSession?.(tick),
      ...(options.onPreview ? { onPreview: options.onPreview } : {}),
      ...(signal ? { signal } : {}),
      ...(options.intervalMs === undefined ? {} : { intervalMs: options.intervalMs }),
    })
  }
  // 收敛之后不再有预览：这一屏该换成正题包（或失败文案），留着一道半截题会让
  // 「这次没成」和「这次成了」看起来一样。收敛那一拍本来就会给 `null`，这一句让
  // 「一次都没读到预览」的路径也落到同一个终点。
  options.onPreview?.(null)

  if (settled.state === 'cancelled') throw abortError()
  if (isUnproductivePackSession(settled)) {
    throw new PracticePackGenerationUnproductive(settled)
  }
  return resolvePracticePackSession(
    threadId,
    settled,
    options.read ?? getPracticePack,
    signal,
  )
}

/**
 * 取消**这一次**出题。永远按会话 id，不按「这个线程最近一次尝试」。
 *
 * 按线程取消会取消掉别人的请求：同一个线程在另一个窗口里刚发起的一次出题，会
 * 因为这里的点击而被取消，而用户点的是自己屏幕上那一次。返回取消后的会话；后端
 * 说这个会话已经收敛时原样返回它的终态（一个已提交的题包不会被取消撤销，§9.3）。
 */
export async function cancelPracticePackGeneration(
  threadId: string,
  sessionId: string,
  signal?: AbortSignal,
): Promise<PracticePackSession> {
  return cancelPracticePackSession(threadId, sessionId, signal)
}

/**
 * 旧同步路径的一次出题：没有会话，请求挂到模型答完为止。
 *
 * 保留它是因为「换一组」之外的第一组题、以及不关心中间状态的调用方仍然只需要
 * 一个题包；会话是给需要观察、需要刷新续接的入口用的，不是替代。
 */
export async function generatePackDirectly(
  threadId: string,
  input: RunPracticePackGenerationInput,
  signal?: AbortSignal,
) {
  return generatePracticePack(
    threadId,
    {
      ...(input.focusHint ? { focusHint: input.focusHint } : {}),
      ...(input.regenerate ? { regenerate: true } : {}),
      ...(input.idempotencyKey ? { idempotencyKey: input.idempotencyKey } : {}),
    },
    signal,
  )
}
