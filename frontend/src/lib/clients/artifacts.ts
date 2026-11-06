/**
 * 教学 artifact HTTP client（契约 `DESKTOP_V1_CONTRACTS.md` §6.2 / §6.6）。
 *
 * 只有一个读接口：`GET /api/artifacts/{artifactId}`。
 *
 * 边界：
 * - 只经 `lib/transport.ts` 的 `getTransport()`（浏览器走 HTTP，桌面走 IPC），
 *   本文件不 `fetch`、不 `invoke`（gate G9 / 架构契约 §2.2）；
 * - 错误码到文案的映射留在 `lib/api-errors.ts`，这里只负责把后端的
 *   `{ detail: { code, message } }` 取出来，不另建一套错误分类；
 * - **不做** artifact 内容校验。`document` 是后端原样存回的组件树，
 *   合法性、白名单与降级由 `decodeOpenUIArtifact` / `validateOpenUIDocument`
 *   负责（§6.1）。这里若"顺便"校验一遍，就成了第二个解码器，前端会出现两套
 *   互不相同的判定。
 *
 * 由使用方直接从 `@/lib/clients/artifacts` 引入；`lib/api.ts` 是旧域模块，
 * 不是桶文件。
 */
import { createApiError } from '@/lib/api-errors'
import { getTransport, type TransportResponse } from '@/lib/transport'
import type { ContentRef } from '@/lib/workspace/content-ref'

export type ArtifactKind = 'openui' | 'lesson'

/**
 * 契约 §6.2 的响应形状（camelCase）。
 *
 * 字段按契约声明，但读到之前没有校验：`decodeOpenUIArtifact` 才是唯一解码器，
 * 它面对不可信输入也不抛错。
 */
export type ArtifactView = {
  artifactId: string
  kind: ArtifactKind
  title: string
  /** 由哪个渲染器解释；本切片 `kind` 与它一一对应。 */
  rendererKind: string
  /** artifact 外层结构版本，创建时写入，读取时原样返回。 */
  schemaVersion: number
  /** 组件目录版本，同上。 */
  catalogVersion: number
  /** 模型原文，原样保留，用于降级展示与追查。 */
  raw: string
  /** 组件树原样往返，不含任何后端"已验证"的承诺。 */
  document: unknown
  /** 真实来源；没有来源就是空数组，不伪造。 */
  sources: ContentRef[]
  /** 临时教学产物；本切片只存标记，不实现清理。 */
  ephemeral: boolean
  /** 从 1 开始的整数；本切片只创建、只读取，不会增长。 */
  revision: number
  runId: string | null
  createdAt: string
  updatedAt: string
}

/** 领域错误：`code` 是后端冻结错误码，`status` 是 HTTP 状态。 */
export class ArtifactApiError extends Error {
  readonly code: string | null
  readonly status: number

  constructor(code: string | null, message: string, status: number) {
    super(message)
    this.name = 'ArtifactApiError'
    this.code = code
    this.status = status
  }
}

type ErrorEnvelope = {
  detail?: string | { code?: unknown; message?: unknown }
  code?: unknown
  message?: unknown
}

export function artifactPath(artifactId: string): string {
  return `/api/artifacts/${encodeURIComponent(artifactId)}`
}

export async function getArtifact(
  artifactId: string,
  signal?: AbortSignal,
): Promise<ArtifactView> {
  const response = await getTransport().send({
    method: 'GET',
    path: artifactPath(artifactId),
    ...(signal ? { signal } : {}),
  })

  if (response.status < 200 || response.status >= 300) throw readError(response)
  return parseArtifact(response)
}

function readError(response: TransportResponse): ArtifactApiError {
  let code: string | null = null
  let message: string | undefined

  try {
    const body = JSON.parse(response.text) as ErrorEnvelope | null
    const detail = body?.detail
    if (typeof detail === 'string') {
      message = detail
    } else if (detail) {
      if (typeof detail.code === 'string') code = detail.code
      if (typeof detail.message === 'string') message = detail.message
    } else {
      if (typeof body?.code === 'string') code = body.code
      if (typeof body?.message === 'string') message = body.message
    }
  } catch {
    // 非 JSON 错误体：只带 HTTP 状态，不回显原始文本（可能含内部细节）。
  }

  // 文案映射复用既有的 `createApiError`，不在这里写第二份 code -> 文案表。
  const text = message ?? `交互内容请求失败（HTTP ${response.status}）。`
  return new ArtifactApiError(code, createApiError(code ?? undefined, text).message, response.status)
}

function parseArtifact(response: TransportResponse): ArtifactView {
  if (!response.text) {
    throw new ArtifactApiError(null, '交互内容响应为空。', response.status)
  }
  try {
    return JSON.parse(response.text) as ArtifactView
  } catch {
    throw new ArtifactApiError(null, '交互内容响应不是合法 JSON。', response.status)
  }
}
