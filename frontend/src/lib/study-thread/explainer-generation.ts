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
  isSettledSession,
  isUnproductiveSession,
  pollExplainerSession,
  readExplainerSession,
  startExplainerSession,
  type ExplainerSession,
  type ExplainerSessionTarget,
} from '@/lib/clients/explainer-sessions'
import { getUnitExplanation, type UnitExplainerResponse } from '@/lib/clients/artifacts'

export interface RunExplainerGenerationInput {
  learningUnitId?: string
  studyThreadId?: string
  forceInteractive?: boolean
  regenerate?: boolean
}

export interface RunExplainerGenerationOptions {
  signal?: AbortSignal
  /** 每一次轮询（含第一次）都会回调，面板据此画状态。 */
  onSession?: (session: ExplainerSession) => void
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
    },
    signal,
  )
  options.onSession?.(started)

  return finishGeneration(started, input, options)
}

/**
 * 接上一个已经开始的生成：刷新、重连、或者第二个窗口。
 *
 * 这条路径是本单的一半价值。发起请求在一次刷新里就丢了，但后端那次生成还在
 * 跑——面板重新挂载时唯一的恢复依据是「这个绑定最近一次尝试」，也就是
 * `readExplainerSession`。它不触发模型调用、不写库：
 *
 * - 没有尝试过（`null`）：没有可接的东西，返回 `null`，面板照旧显示「未生成」；
 * - 已经收敛：直接把终态交给同一条收尾逻辑（完成 → 读正文；失败/中断 → 抛）；
 * - 还在跑：接着轮询那一行，`onSession` 照常上报每一次。
 *
 * 调用方拿到 `null` 时不该自己猜，也不该自动开一次新生成：用户没有点，模型就
 * 不该被调用（DEF-07）。
 */
export async function resumeExplainerGeneration(
  input: RunExplainerGenerationInput,
  options: RunExplainerGenerationOptions = {},
): Promise<UnitExplainerResponse | null> {
  const signal = options.signal
  if (signal?.aborted) throw abortError()
  const target: ExplainerSessionTarget = {
    ...(input.learningUnitId ? { learningUnitId: input.learningUnitId } : {}),
    ...(input.studyThreadId ? { studyThreadId: input.studyThreadId } : {}),
  }

  const latest = await readExplainerSession(target, signal)
  if (latest === null) return null
  options.onSession?.(latest)

  return finishGeneration(latest, input, options)
}

/** 从任意一个会话状态收尾：轮询到收敛，然后读正文、抛出取消或失败。 */
async function finishGeneration(
  session: ExplainerSession,
  input: RunExplainerGenerationInput,
  options: RunExplainerGenerationOptions,
): Promise<UnitExplainerResponse> {
  const signal = options.signal
  let settled = session
  if (!isSettledSession(settled) && settled.sessionId) {
    settled = await pollExplainerSession(settled.sessionId, {
      onTick: tick => options.onSession?.(tick),
      ...(signal ? { signal } : {}),
      ...(options.intervalMs === undefined ? {} : { intervalMs: options.intervalMs }),
    })
  }

  if (settled.state === 'cancelled') throw abortError()
  if (isUnproductiveSession(settled)) throw new ExplainerGenerationUnproductive(settled)

  return readPublishedExplainer(input, signal)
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
 * 取消绑定上下正在进行的生成。
 *
 * 返回取消后的会话；后端说这个会话已经收敛时原样返回它的终态（一个已经发布
 * 的 revision 不会被取消撤销，这是 §9.3 的「已提交的事务成立」）。
 */
export async function cancelExplainerGeneration(
  sessionId: string,
  signal?: AbortSignal,
): Promise<ExplainerSession> {
  return cancelExplainerSession(sessionId, signal)
}

/**
 * 取消这个绑定上的生成，即使面板还不知道会话 id。
 *
 * 「用户按取消」和「面板拿到会话 id」是两件可以错开的事：刷新后重新挂载的面板
 * 在第一次读回来之前没有 id，点击却已经发生了。只按 id 取消会让这次点击落空，
 * 后台生成继续跑、下次刷新又冒出结果——正是用户说「停了」却没停的那种。
 *
 * 所以先按绑定读最近一次尝试，再取消它。读不到（从未生成、或读取失败）就没有
 * 可取消的东西：这是正常结果，不是错误。
 */
export async function cancelLatestExplainerGeneration(
  target: ExplainerSessionTarget,
  signal?: AbortSignal,
): Promise<ExplainerSession | null> {
  const latest = await readExplainerSession(target, signal)
  if (latest === null || latest.sessionId === null) return null
  if (isSettledSession(latest)) return latest
  return cancelExplainerSession(latest.sessionId, signal)
}
