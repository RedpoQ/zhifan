/**
 * 巩固测验（题包）生成会话的客户端（#1229）。
 *
 * 为什么单独一个模块而不是继续放在 `study-threads.ts` 里：这个模块回答的是
 * 「我发起/查看/取消一次出题」，每个调用都在毫秒级返回一个会话对象；而
 * `study-threads.ts` 的 `generatePracticePack` 回答的是「给我一个题包」，请求
 * 一直挂到模型答完。两种等待语义必须能分辨：一个靠会话状态驱动 UI，一个是
 * await 结果。轮询与取消塞进那个模块会让它同时拥有两套语义。
 *
 * 边界：
 * - 只经 `lib/transport.ts` 的 `getTransport()`，本文件不 `fetch`、不 `invoke`
 *   （架构合同 §2.2 / G9）；
 * - 不合成「超时就当失败」的判定：能跑多久由后端预算表决定，这里只做轮询节奏
 *   （{@link PRACTICE_PACK_SESSION_POLL_MS}）。前端先判死正是 #149 R-02 要避免的
 *   「报错但后台仍在生成」；
 * - 题包内容仍然从既有读接口拿（{@link PracticePackSessionResolution}），本层
 *   不造第二份题包投影。
 */
import { getTransport, type TransportResponse } from '@/lib/transport'
import {
  StudyThreadApiError,
  type PracticePack,
  type PracticePackReadResponse,
} from '@/lib/clients/study-threads'

/** 一次出题尝试在存储里的状态。`idle` 只出现在「这个线程没有任何尝试」时。 */
export type PracticePackSessionState =
  | 'idle'
  | 'running'
  | 'completed'
  | 'interrupted'
  | 'cancelled'
  | 'failed'

export interface PracticePackSession {
  /** 从未发起过出题时为 `null`（与 `state: 'idle'` 一起出现）。 */
  sessionId: string | null
  state: PracticePackSessionState
  threadId: string | null
  regenerate: boolean
  focusHint: string | null
  /** 这次尝试发布的题包身份；未发布（失败/取消/中断/仍在跑）时为空。 */
  packId: string | null
  /** 冻结错误码（§1.5），不是自造字符串。 */
  errorCode: string | null
  /** `MODEL_NOT_CONFIGURED` 的 `reason`，交给 `ModelGuidance` 出文案。 */
  errorReason: string | null
  errorMessage: string | null
  createdAt: string | null
  updatedAt: string | null
  finishedAt: string | null
}

/** 轮询节奏，不是上限：一次出题要跑多久由后端预算表说了算。 */
export const PRACTICE_PACK_SESSION_POLL_MS = 1_000

function base(threadId: string): string {
  return `/api/study-threads/${encodeURIComponent(threadId)}/practice-pack/sessions`
}

function readError(response: TransportResponse): Error {
  let code: string | null = null
  let reason: string | null = null
  let message: string | undefined
  let details: Record<string, unknown> | undefined
  try {
    const body = JSON.parse(response.text) as {
      detail?: { code?: unknown; message?: unknown; reason?: unknown; details?: unknown } | string
    } | null
    const detail = body?.detail
    if (typeof detail === 'string') message = detail
    else if (detail) {
      if (typeof detail.code === 'string') code = detail.code
      if (typeof detail.message === 'string') message = detail.message
      if (typeof detail.reason === 'string' && detail.reason) reason = detail.reason
      if (detail.details && typeof detail.details === 'object') {
        details = detail.details as Record<string, unknown>
        const nested = (details as { reason?: unknown }).reason
        if (!reason && typeof nested === 'string') reason = nested
      }
    }
  } catch {
    // 非 JSON 错误体：只带 HTTP 状态，不回显原始文本。
  }
  return new StudyThreadApiError(
    message ?? `出题请求失败（HTTP ${response.status}）。`,
    code,
    response.status,
    details,
    reason,
  )
}

function parse<T>(response: TransportResponse, label: string): T {
  if (response.status < 200 || response.status >= 300) throw readError(response)
  if (!response.text) throw new StudyThreadApiError(`${label}响应为空。`, null, response.status)
  try {
    return JSON.parse(response.text) as T
  } catch {
    throw new StudyThreadApiError(`${label}响应不是合法 JSON。`, null, response.status)
  }
}

/**
 * 发起（或加入）一次出题，立即返回会话。
 *
 * 「加入」是后端保证的：同线程同开关已有一次在跑时，返回的就是那一次的会话，
 * 不会产生第二次模型调用。前端的重试因此可以直接重发而不必先去查。
 */
export async function startPracticePackSession(
  threadId: string,
  input: { focusHint?: string; regenerate?: boolean; idempotencyKey?: string } = {},
  signal?: AbortSignal,
): Promise<PracticePackSession> {
  const response = await getTransport().send({
    method: 'POST',
    path: base(threadId),
    json: {
      ...(input.focusHint ? { focusHint: input.focusHint } : {}),
      regenerate: Boolean(input.regenerate),
      ...(input.idempotencyKey ? { idempotencyKey: input.idempotencyKey } : {}),
    },
    ...(signal ? { signal } : {}),
  })
  return parse<PracticePackSession>(response, '发起出题')
}

/**
 * 读这个线程最近一次尝试；从未出题时返回 `null`。
 *
 * 刷新页面、切换视图、重连之后都用这一个读来恢复面板：它不触发模型调用，也不
 * 写库。
 */
export async function readPracticePackSession(
  threadId: string,
  signal?: AbortSignal,
): Promise<PracticePackSession | null> {
  const response = await getTransport().send({
    method: 'GET',
    path: base(threadId),
    ...(signal ? { signal } : {}),
  })
  const session = parse<PracticePackSession>(response, '读取出题状态')
  return session.sessionId === null ? null : session
}

export async function getPracticePackSession(
  threadId: string,
  sessionId: string,
  signal?: AbortSignal,
): Promise<PracticePackSession> {
  const response = await getTransport().send({
    method: 'GET',
    path: `${base(threadId)}/${encodeURIComponent(sessionId)}`,
    ...(signal ? { signal } : {}),
  })
  return parse<PracticePackSession>(response, '读取出题状态')
}

/**
 * 取消一次出题。取消不改旧题包：未提交的写入会在后端被拒绝（§9.3）。
 */
export async function cancelPracticePackSession(
  threadId: string,
  sessionId: string,
  signal?: AbortSignal,
): Promise<PracticePackSession> {
  const response = await getTransport().send({
    method: 'POST',
    path: `${base(threadId)}/${encodeURIComponent(sessionId)}/cancel`,
    ...(signal ? { signal } : {}),
  })
  return parse<PracticePackSession>(response, '取消出题')
}

/** 会话已收敛（不会再变）的判定：只有 `running` 还会前进。 */
export function isSettledPackSession(session: PracticePackSession): boolean {
  return session.state !== 'running'
}

/** 会话的终态是否说明「这次没有换上新题包，旧题仍可练」。 */
export function isUnproductivePackSession(session: PracticePackSession): boolean {
  return (
    session.state === 'cancelled'
    || session.state === 'interrupted'
    || session.state === 'failed'
  )
}

/**
 * 轮询到会话收敛为止。`onTick` 每一拍都会拿到最新会话（含第一次）。
 *
 * 用递归 `setTimeout` 而不是 `setInterval`：一个慢响应的轮询不该在返回时立刻叠
 * 一个在飞的请求。`signal` 中止后不再发起新请求，也不回调。
 */
export async function pollPracticePackSession(
  threadId: string,
  sessionId: string,
  handlers: {
    onTick: (session: PracticePackSession) => void
    signal?: AbortSignal
    intervalMs?: number
  },
): Promise<PracticePackSession> {
  const interval = handlers.intervalMs ?? PRACTICE_PACK_SESSION_POLL_MS
  for (;;) {
    if (handlers.signal?.aborted) {
      throw new DOMException('轮询已取消。', 'AbortError')
    }
    const session = await getPracticePackSession(threadId, sessionId, handlers.signal)
    handlers.onTick(session)
    if (isSettledPackSession(session)) return session
    await new Promise<void>((resolve, reject) => {
      const timer = setTimeout(() => {
        handlers.signal?.removeEventListener('abort', onAbort)
        resolve()
      }, interval)
      function onAbort() {
        clearTimeout(timer)
        reject(new DOMException('轮询已取消。', 'AbortError'))
      }
      handlers.signal?.addEventListener('abort', onAbort, { once: true })
    })
  }
}

/**
 * 会话完成之后读正式题包。
 *
 * 完成只说明「有一个题包落库了」，内容仍然从既有的读接口拿，解码与降级判定
 * 留在那个所有者里。`read` 由调用方注入：本模块不导入 `study-threads.ts` 的
 * 读函数，只定义形状，避免两个 client 互相依赖。
 */
export interface PracticePackSessionResolution {
  session: PracticePackSession
  pack: PracticePack | null
  submissions: PracticePackReadResponse['submissions']
}

export async function resolvePracticePackSession(
  threadId: string,
  session: PracticePackSession,
  read: (threadId: string, signal?: AbortSignal) => Promise<PracticePackReadResponse>,
  signal?: AbortSignal,
): Promise<PracticePackSessionResolution> {
  const response = await read(threadId, signal)
  return {
    session,
    pack: response.status === 'ready' ? response.pack : null,
    submissions: response.submissions ?? {},
  }
}

