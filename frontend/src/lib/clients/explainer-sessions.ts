/**
 * 讲解生成会话的客户端（#1228，契约 `DESKTOP_V1_CONTRACTS.md` §6.2）。
 *
 * 为什么单独一个模块而不是继续放在 `artifacts.ts` 里：这两组调用回答的是不同
 * 问题。`artifacts.ts` 的 `generateUnitExplanation` 是「给我一份讲解」，请求一直
 * 挂到模型答完为止；这里是「我发起/查看/取消一次生成」，每次都在毫秒级返回一个
 * 会话对象。把轮询与取消塞进既有模块会让那个模块同时拥有两种等待语义，而调用方
 * 需要能分辨二者（一个是 await 结果，一个是靠 state 驱动 UI）。
 *
 * 边界：
 * - 只经 `lib/transport.ts` 的 `getTransport()`，本文件不 `fetch`、不 `invoke`（§2.2 / G9）；
 * - 后端说「没有会话」时返回 `null` 或 `idle`，不抛错。一个还没生成过的章节是正常
 *   输入（DEF-03 同理），把它变成错误会让面板把「未生成」画成「失败」；
 * - 不合成保存期限。生成能跑多久由后端的预算表决定，这里只做轮询节奏
 *   （{@link EXPLAINER_SESSION_POLL_MS}），不发明「超时就当作失败」的判定：
 *   前端先判死正是 #149 R-02 要避免的「报错但后台仍在生成」。
 */
import { ArtifactApiError, type UnitExplainerResponse } from '@/lib/clients/artifacts'
import { getTransport, type TransportResponse } from '@/lib/transport'

/** 一次生成尝试在存储里的状态。`idle` 只出现在「这个绑定没有任何尝试」时。 */
export type ExplainerSessionState =
  | 'idle'
  | 'running'
  | 'completed'
  | 'interrupted'
  | 'cancelled'
  | 'failed'

export interface ExplainerSession {
  /** 没有尝试过任何生成时为 `null`（与 `state: 'idle'` 一起出现）。 */
  sessionId: string | null
  state: ExplainerSessionState
  /** 这次尝试发布的工件；未发布（失败/取消/中断/仍在跑）时为空。 */
  artifactId: string | null
  artifactRevision: number | null
  forceInteractive: boolean
  regenerate: boolean
  /** 冻结错误码（§1.5），不是自造字符串。 */
  errorCode: string | null
  errorMessage: string | null
  createdAt: string | null
  updatedAt: string | null
  finishedAt: string | null
}

/**
 * 生成中可以先读到的第一段正文（#1230）。
 *
 * 只有两个字段，而且永远是正文的前缀：`title` 是模型已经写完的标题，`text` 是
 * 已经成型、可以展示的正文段落。它不是讲解的投影——没有 artifact、没有来源、
 * 没有 `complete` 标记；「这次生成结束了没有」只由会话的 `state` 回答，两处判断
 * 会漂。取消、失败、发布之后它一律变成 `null`，已发布的正文仍从讲解读接口拿。
 */
export interface ExplainerPreview {
  title: string
  text: string
}

export interface ExplainerSessionTarget {
  learningUnitId?: string
  studyThreadId?: string
}

/** 轮询节奏，不是上限：一次生成要跑多久由后端预算表说了算。 */
export const EXPLAINER_SESSION_POLL_MS = 1_000

const BASE = '/api/artifacts/explainers/sessions'

function bindingQuery(target: ExplainerSessionTarget): Record<string, string> {
  const query: Record<string, string> = {}
  if (target.learningUnitId) query.learningUnitId = target.learningUnitId
  if (target.studyThreadId) query.studyThreadId = target.studyThreadId
  return query
}

function readError(response: TransportResponse): Error {
  let code: string | null = null
  let message: string | undefined
  try {
    const body = JSON.parse(response.text) as {
      detail?: { code?: unknown; message?: unknown } | string
    } | null
    const detail = body?.detail
    if (typeof detail === 'string') message = detail
    else if (detail) {
      if (typeof detail.code === 'string') code = detail.code
      if (typeof detail.message === 'string') message = detail.message
    }
  } catch {
    // 非 JSON 错误体：只带 HTTP 状态，不回显原始文本。
  }
  return new ArtifactApiError(
    code,
    message ?? `讲解生成请求失败（HTTP ${response.status}）。`,
    response.status,
  )
}

function parse<T>(response: TransportResponse, label: string): T {
  if (response.status < 200 || response.status >= 300) throw readError(response)
  if (!response.text) throw new ArtifactApiError(null, `${label}响应为空。`, response.status)
  try {
    return JSON.parse(response.text) as T
  } catch {
    throw new ArtifactApiError(null, `${label}响应不是合法 JSON。`, response.status)
  }
}

/**
 * 发起（或加入）一次生成，立即返回会话。
 *
 * 「加入」是后端保证的：同一个绑定加同样两个开关已经有一次在跑时，返回的就是
 * 那一次的会话，不会产生第二次模型调用。前端的重试因此可以直接重发而不必先去查。
 */
export async function startExplainerSession(
  target: ExplainerSessionTarget & {
    forceInteractive?: boolean
    regenerate?: boolean
    idempotencyKey?: string
  },
  signal?: AbortSignal,
): Promise<ExplainerSession> {
  const response = await getTransport().send({
    method: 'POST',
    path: BASE,
    json: {
      ...(target.learningUnitId ? { learningUnitId: target.learningUnitId } : {}),
      ...(target.studyThreadId ? { studyThreadId: target.studyThreadId } : {}),
      forceInteractive: Boolean(target.forceInteractive),
      regenerate: Boolean(target.regenerate),
      ...(target.idempotencyKey ? { idempotencyKey: target.idempotencyKey } : {}),
    },
    ...(signal ? { signal } : {}),
  })
  return parse<ExplainerSession>(response, '发起讲解生成')
}

/**
 * 读这个绑定最近一次尝试；从未生成过时返回 `null`。
 *
 * 刷新页面、切换视图、重连之后都用这一个读来恢复面板：它不触发模型调用，
 * 也不写库。
 */
export async function readExplainerSession(
  target: ExplainerSessionTarget,
  signal?: AbortSignal,
): Promise<ExplainerSession | null> {
  const response = await getTransport().send({
    method: 'GET',
    path: BASE,
    query: bindingQuery(target),
    ...(signal ? { signal } : {}),
  })
  const session = parse<ExplainerSession>(response, '读取讲解生成状态')
  return session.sessionId === null ? null : session
}

export async function getExplainerSession(
  sessionId: string,
  signal?: AbortSignal,
): Promise<ExplainerSession> {
  const response = await getTransport().send({
    method: 'GET',
    path: `${BASE}/${encodeURIComponent(sessionId)}`,
    ...(signal ? { signal } : {}),
  })
  return parse<ExplainerSession>(response, '读取讲解生成状态')
}

/**
 * 取消一次生成。取消不改旧工件：未提交的写入会被后端拒绝（§9.3）。
 */
export async function cancelExplainerSession(
  sessionId: string,
  signal?: AbortSignal,
): Promise<ExplainerSession> {
  const response = await getTransport().send({
    method: 'POST',
    path: `${BASE}/${encodeURIComponent(sessionId)}/cancel`,
    ...(signal ? { signal } : {}),
  })
  return parse<ExplainerSession>(response, '取消讲解生成')
}

/**
 * 读一次生成中的预览。
 *
 * 一条只读请求：不发起生成、不写库、不调用模型。会话已经收敛时后端回答
 * `preview: null`——那时该读的是已发布的讲解，而不是一段还在长出来的文字。
 */
export async function readExplainerPreview(
  sessionId: string,
  signal?: AbortSignal,
): Promise<ExplainerPreview | null> {
  const response = await getTransport().send({
    method: 'GET',
    path: `${BASE}/${encodeURIComponent(sessionId)}/preview`,
    ...(signal ? { signal } : {}),
  })
  const body = parse<{ preview?: ExplainerPreview | null }>(response, '读取讲解预览')
  const preview = body.preview
  if (!preview || typeof preview.text !== 'string' || !preview.text) return null
  return { title: typeof preview.title === 'string' ? preview.title : '', text: preview.text }
}

/**
 * 一拍：会话与它的预览来自同一个响应。
 *
 * 预览路由回答的是 `{...session, preview}`，所以把 `state` 与正文拆开读没有意义：
 * 拆开之后两次请求之间会话可能已经收敛，正文就落在了一个已经结束的会话上。
 */
async function readSessionWithPreview(
  sessionId: string,
  signal?: AbortSignal,
): Promise<{ session: ExplainerSession; preview: ExplainerPreview | null }> {
  const response = await getTransport().send({
    method: 'GET',
    path: `${BASE}/${encodeURIComponent(sessionId)}/preview`,
    ...(signal ? { signal } : {}),
  })
  if (response.status !== 200) {
    return { session: await getExplainerSession(sessionId, signal), preview: null }
  }
  const body = parse<ExplainerSession & { preview?: ExplainerPreview | null }>(
    response,
    '读取讲解预览',
  )
  const preview = body.preview
  const usable =
    preview && typeof preview.text === 'string' && preview.text
      ? { title: typeof preview.title === 'string' ? preview.title : '', text: preview.text }
      : null
  const { preview: _ignored, ...session } = body
  return { session: session as ExplainerSession, preview: usable }
}

/** 会话已收敛（不会再变）的判定：只有 `running` 还会前进。 */
export function isSettledSession(session: ExplainerSession): boolean {
  return session.state !== 'running'
}

/**
 * 会话的终态是否说明「这个绑定上现在没有可读的新讲解」。
 *
 * 三种都表示旧工件仍然可读、只是这次没换成新的：取消、中断、失败。
 * `interrupted` 是后端重启造成的，对学习者与失败同样处理（旧的还在）。
 */
export function isUnproductiveSession(session: ExplainerSession): boolean {
  return (
    session.state === 'cancelled'
    || session.state === 'interrupted'
    || session.state === 'failed'
  )
}

/**
 * 轮询到会话收敛为止。`onTick` 每一拍都会拿到最新会话（含第一次）。
 *
 * 用递归 `setTimeout` 而不是 `setInterval`：一个慢响应的轮询不该在返回时立刻
 * 再叠一个在飞的请求。`signal` 中止后不再发起新请求，也不回调。
 *
 * 给了 `onPreview` 时**只读预览路由**：它已经带着完整会话（`state` 是其中的
 * 字段），所以一次请求既回答「结束了没有」又给出这一拍该显示的正文。以前是
 * 每拍读两次（会话 + 预览）并把预览读挂起成 promise 收尾时再 `await`，那样
 * 一个慢预览能把正式完成拖上几十秒，而且两次读之间会话可能已经收敛。
 *
 * 预览路由读失败时退回读会话：预览是锦上添花，不该成为「读不到状态」的理由。
 * 这条回退只影响这一拍，会话与预览都由同一个响应决定，所以不存在两拍交错把
 * 旧正文写回去的窗口。
 */
export async function pollExplainerSession(
  sessionId: string,
  handlers: {
    onTick: (session: ExplainerSession) => void
    onPreview?: (preview: ExplainerPreview | null) => void
    signal?: AbortSignal
    intervalMs?: number
  },
): Promise<ExplainerSession> {
  const interval = handlers.intervalMs ?? EXPLAINER_SESSION_POLL_MS
  const withPreview = handlers.onPreview !== undefined
  for (;;) {
    if (handlers.signal?.aborted) throw new DOMException('轮询已取消。', 'AbortError')
    const { session, preview } = withPreview
      ? await readSessionWithPreview(sessionId, handlers.signal)
      : { session: await getExplainerSession(sessionId, handlers.signal), preview: null }
    handlers.onTick(session)
    handlers.onPreview?.(preview)
    if (isSettledSession(session)) return session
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
 * 会话完成之后取正式讲解。
 *
 * 完成只说明「有一个 revision 落库了」，正文仍然从既有的讲解读接口拿，
 * 这里不复制解码与降级判定（那是 `decodeExplainerArtifact` 的所有权）。
 */
export type ExplainerSessionResolution = {
  session: ExplainerSession
  explainer: UnitExplainerResponse
}
