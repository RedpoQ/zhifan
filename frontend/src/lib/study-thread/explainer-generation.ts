/**
 * 讲解生成的会话编排（#1228）：发起 → 轮询 → 取正文；取消时取消会话本身。
 *
 * 这一层存在的理由是把「一次生成从哪来、到哪结束」收成一处。面板不该知道
 * 会话行、轮询节奏、`interrupted` 与 `failed` 的区别；会话客户端不该知道
 * 「完成后正文从哪读」。
 *
 * 三条语义在这里定下，别处不重复：
 *
 * 1. **完成不等于正文**。会话只说「有一个 revision 落库了」，正文仍然从既有的
 *    读接口拿（0 次模型调用、不写库）。这样解码与降级判定仍归
 *    `decodeExplainerArtifact` 一个所有者，本层不造第二份投影。
 * 2. **中止就是取消，而且是对后端的取消**。只 abort 本地轮询会把一次生成留在
 *    后端继续跑，学习者以为它停了、其实下次刷新又冒出结果。所以中止时发取消，
 *    旧工件因此保持不变（未提交的写入被后端拒绝，§9.3）。
 * 3. **中断/失败/取消都收敛到「旧版本仍然可读」**。它们不是同一句话，但对面板
 *    是同一件事：这次没有换上新讲解，已经显示的内容不该消失。区分留给调用方
 *    读 `session.state`，本层只保证不把旧内容清掉。
 */
import {
  cancelExplainerSession,
  getExplainerSession,
  isSettledSession,
  isUnproductiveSession,
  pollExplainerSession,
  readExplainerPreview,
  startExplainerSession,
  type ExplainerPreview,
  type ExplainerSession,
} from '@/lib/clients/explainer-sessions'
import {
  ArtifactApiError,
  getUnitExplanation,
  type UnitExplainerResponse,
} from '@/lib/clients/artifacts'

export interface RunExplainerGenerationInput {
  learningUnitId?: string
  studyThreadId?: string
  forceInteractive?: boolean
  regenerate?: boolean
  /**
   * 这一次点击的名字。同一个键重发只会得到同一个结果，换一组参数是冲突。
   *
   * 由调用方为**每一次用户点击**生成一个新的键（见 `newExplainerRequestKey`），
   * 并在重试那一次点击时复用同一个键。这样「点了两次」是两次请求，「一次请求的
   * 答复丢了再问一次」仍然是一次——区分这两件事只能靠调用方给的名字，因为两个
   * 请求在线上长得一模一样。
   */
  idempotencyKey?: string
}

/** 一次用户点击的请求键：调用方每次点击生成一个，重试同一次点击时复用。 */
export function newExplainerRequestKey(): string {
  const random = globalThis.crypto?.randomUUID?.()
  return random ?? `ask-${Date.now()}-${Math.floor(Math.random() * 1e9)}`
}

export interface RunExplainerGenerationOptions {
  signal?: AbortSignal
  /** 每一次轮询（含第一次）都会回调，面板据此画状态。 */
  onSession?: (session: ExplainerSession) => void
  /**
   * 生成中读到的第一段正文（#1230）；`null` 表示「这次生成没有可读的预览」。
   *
   * 和 `onSession` 分开，因为它们是两件事：会话说这次尝试跑到哪了，预览说现在
   * 能先读到什么。合成一个回调会让每个 `state` 变化都要带一份正文，而正文在
   * 这次生成结束前一直在变。
   */
  onPreview?: (preview: ExplainerPreview | null) => void
  intervalMs?: number
}

/**
 * 一次生成没有产出新讲解。
 *
 * `session` 带着终态与冻结错误码，调用方不必猜；`message` 是给学习者看的一句话。
 * 它只是「这次没成」，不代表已有的讲解不能用。
 */
export class ExplainerGenerationUnproductive extends Error {
  readonly session: ExplainerSession

  constructor(session: ExplainerSession) {
    super(
      session.state === 'interrupted'
        ? '后端重启，这次讲解生成被中断。已显示的版本仍然可以阅读。'
        : session.errorMessage || '这次讲解生成没有完成，已显示的版本仍然可以阅读。',
    )
    this.name = 'ExplainerGenerationUnproductive'
    this.session = session
  }
}

/**
 * 这一次的请求键在重试时还能不能复用：只有**结果未知**才可以。
 *
 * 后端把幂等键当成「这一次请求」的名字。会话已经落到 `failed` / `interrupted` /
 * `cancelled` 时，那个名字已经被一个明确的结论占用了：同键再 POST 只会把原结论
 * 原样重放一次，用户点了重试却看到同一条失败——重试看起来永远无效。所以明确的
 * 结论一律换新键，让它成为一次新的尝试。
 *
 * 只有结果真的未知时才复用同一个键：请求超时、连不上后端、IPC 中断——那些情况下
 * 后端可能已经生成了、答复只是没回来，同键重发让它重放已发布的结果，而不是再付
 * 一次模型调用。判据是「服务端有没有给出一个明确答复」：`ArtifactApiError` 与任何
 * 带 `code` 的错误都意味着已经作答，普通传输层 `Error` 才是结果未知。
 */
export function isRetryableWithSameKey(reason: unknown): boolean {
  if (reason instanceof ExplainerGenerationUnproductive) return false
  if (reason instanceof ArtifactApiError) return false
  if (reason instanceof DOMException) return false
  const code = (reason as { code?: unknown } | null)?.code
  if (typeof code === 'string') return false
  return true
}

/** 取消后被中止：只是一个 AbortError，不该当成生成失败呈现。 */
function abortError(): Error {
  return new DOMException('讲解生成已取消。', 'AbortError')
}

/**
 * 跑完整条生成链，返回正式讲解。
 *
 * 同一绑定的重复调用由后端合并成一次模型调用；这里不做本地去重，因为本地去重
 * 只能挡住同一个标签页，挡不住刷新、重连和第二个窗口——那正是本单要修的东西。
 */
export async function runExplainerGeneration(
  input: RunExplainerGenerationInput,
  options: RunExplainerGenerationOptions = {},
): Promise<UnitExplainerResponse> {
  const signal = options.signal
  if (signal?.aborted) throw abortError()

  const started = await startExplainerSession(
    {
      learningUnitId: input.learningUnitId,
      studyThreadId: input.studyThreadId,
      forceInteractive: input.forceInteractive,
      regenerate: input.regenerate,
      ...(input.idempotencyKey ? { idempotencyKey: input.idempotencyKey } : {}),
    },
    signal,
  )
  options.onSession?.(started)

  return finishGeneration(started, input, options)
}

/**
 * 继续观察一次**已经存在**的生成：刷新、重连、或者第二个窗口。
 *
 * 这条路径不接受「自己发起」：它只接收会话 id，从不创建会话。恢复只该发生在
 * 一处有在途尝试的时候（bundle 的 `explainerGeneration`），否则一次普通挂载
 * 就会替用户开一次生成——读页面不该产生模型调用（DEF-07）。
 *
 * 「已结束的生成」也不走这里：它的产物由正常的讲解读接口给出，重复读一份没人
 * 改动过的正文只会让每次挂载都多花一次请求。
 */
export async function resumeExplainerGeneration(
  sessionId: string,
  input: RunExplainerGenerationInput,
  options: RunExplainerGenerationOptions = {},
): Promise<UnitExplainerResponse> {
  const signal = options.signal
  if (signal?.aborted) throw abortError()

  const first = await getExplainerSession(sessionId, signal)
  options.onSession?.(first)

  return finishGeneration(first, input, options)
}

/** 从任意一个会话状态收尾：轮询到收敛，然后读正文、抛出取消或失败。 */
async function finishGeneration(
  session: ExplainerSession,
  input: RunExplainerGenerationInput,
  options: RunExplainerGenerationOptions,
): Promise<UnitExplainerResponse> {
  const signal = options.signal
  let settled = session
  const pendingPreviews: Promise<void>[] = []
  if (!isSettledSession(settled) && settled.sessionId) {
    settled = await pollExplainerSession(settled.sessionId, {
      onTick: tick => {
        options.onSession?.(tick)
        if (options.onPreview) pendingPreviews.push(publishPreview(tick, options))
      },
      ...(signal ? { signal } : {}),
      ...(options.intervalMs === undefined ? {} : { intervalMs: options.intervalMs }),
    })
  }
  // 收敛之后不再有预览：这一屏该换成正讲解（或失败文案），留着半句正文会让
  // 「这次没成」和「这次成了」看起来一样。先等这些读取全部落地，否则迟到的回调
  // 把刚清掉的正文又写回去，面板会同时显示失败文案和半句正文。
  await Promise.all(pendingPreviews)
  options.onPreview?.(null)

  if (settled.state === 'cancelled') throw abortError()
  if (isUnproductiveSession(settled)) throw new ExplainerGenerationUnproductive(settled)

  return readPublishedExplainer(input, signal)
}

/**
 * 一次预览读取；失败就是「这次没有预览」，不成为生成失败的理由。
 *
 * 预览是锦上添花：读它超时、被取消或后端出错都不能让一次正在进行的生成失败，
 * 否则这个功能会让本来能成的讲解因为一条边角请求而报错。
 */
async function publishPreview(
  session: ExplainerSession,
  options: RunExplainerGenerationOptions,
): Promise<void> {
  if (session.state !== 'running' || !session.sessionId) return
  try {
    const preview = await readExplainerPreview(session.sessionId, options.signal)
    if (options.signal?.aborted) return
    options.onPreview?.(preview)
  } catch {
    // 预览读失败不影响这次生成；下一次轮询还会再试。
  }
}

/** 完成之后读正文：只读、0 次模型调用、不写库。 */
async function readPublishedExplainer(
  input: RunExplainerGenerationInput,
  signal?: AbortSignal,
): Promise<UnitExplainerResponse> {
  return getUnitExplanation(
    {
      ...(input.learningUnitId ? { learningUnitId: input.learningUnitId } : {}),
      ...(input.studyThreadId ? { studyThreadId: input.studyThreadId } : {}),
    },
    signal,
  )
}

/**
 * 取消**这一次**生成。永远按会话 id，不按「这个绑定最近一次尝试」。
 *
 * 按绑定取消看起来更省事，但它会取消掉别人的请求：同一个线程在另一个窗口里刚
 * 发起的一次更新，会因为这里的点击而被取消，而用户点的是自己屏幕上那一次。
 * 精确到 id 才不会取消错东西。返回取消后的会话；后端说这个会话已经收敛时原样
 * 返回它的终态（一个已经发布的 revision 不会被取消撤销，§9.3）。
 */
export async function cancelExplainerGeneration(
  sessionId: string,
  signal?: AbortSignal,
): Promise<ExplainerSession> {
  return cancelExplainerSession(sessionId, signal)
}
