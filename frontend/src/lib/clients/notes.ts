/**
 * 笔记 HTTP client。
 *
 * 边界（`docs/ARCHITECTURE_CONTRACT.md` §2.2）：页面与组件不直接 `fetch`/`invoke`，
 * 只经 `lib/transport.ts` 的 `getTransport()` 发请求。本文件是 notes 领域的 client，
 * 不改 `lib/api.ts`（W0 持有）——集成时由 W0 决定是否在 facade 上转出。
 *
 * 契约（DESKTOP_V1_CONTRACTS §1.3）：
 * - 写入必须带 `idempotencyKey`：重放同一请求得到 `already_applied`，不会新增 revision；
 * - `expectedRevision` 不匹配时后端返回 409 `REVISION_CONFLICT`，这里把它转成带 `code`
 *   与 `details.currentRevision` 的错误，**不**自动重试、不静默覆盖；
 * - 错误码由后端产生、原样透传，界面负责文案与可恢复动作。
 */
import { getTransport, type TransportRequest, type TransportResponse } from '@/lib/transport'

export type NoteRecord = {
  id: string
  title: string
  bodyMarkdown: string
  /** 整数 revision；每次保存 +1，历史版本不被改写。 */
  revision: number
  createdAt: string
  updatedAt: string
  deletedAt: string | null
}

/** `WriteResult` 的笔记切片（actionId 属 W1 的 action log，尚未提供）。 */
export type NoteWriteResult = {
  status: 'applied' | 'already_applied'
  resourceIds: string[]
  revisions: Record<string, number>
  note: NoteRecord
}

export type NoteListResult = {
  items: NoteRecord[]
  total: number
  limit: number
  offset: number
}

export type NoteErrorDetails = {
  noteId?: string
  currentRevision?: number
  revision?: number
}

/** 领域错误：`code` 是后端冻结错误码，`status` 是 HTTP 状态。 */
export class NotesApiError extends Error {
  readonly code: string | undefined
  readonly status: number
  readonly details: NoteErrorDetails | undefined

  constructor(
    code: string | undefined,
    message: string,
    status: number,
    details?: NoteErrorDetails,
  ) {
    super(message)
    this.name = 'NotesApiError'
    this.code = code
    this.status = status
    this.details = details
  }
}

export type ListNotesParams = {
  includeDeleted?: boolean
  limit?: number
  offset?: number
}

export type CreateNoteInput = {
  title: string
  bodyMarkdown?: string
  /** 可选：重试同一次创建时复用同一个 key。 */
  idempotencyKey?: string
  /** 可选：由调用方指定稳定 id（例如从 Agent 产物创建时）。 */
  noteId?: string
}

export type UpdateNoteInput = {
  expectedRevision: number
  idempotencyKey: string
  title?: string
  bodyMarkdown?: string
}

type ErrorEnvelope = {
  detail?: string | { code?: string; message?: string; details?: NoteErrorDetails }
  code?: string
  message?: string
}

function isSuccess(status: number): boolean {
  return status >= 200 && status < 300
}

function readError(response: TransportResponse): NotesApiError {
  let code: string | undefined
  let message: string | undefined
  let details: NoteErrorDetails | undefined
  try {
    const body = JSON.parse(response.text) as ErrorEnvelope | null
    const detail = body?.detail
    if (typeof detail === 'string') {
      message = detail
    } else if (detail) {
      code = detail.code
      message = detail.message
      details = detail.details
    } else {
      code = body?.code
      message = body?.message
    }
  } catch {
    // 非 JSON 错误体：保底文案只带 HTTP 状态，不回显原始文本。
  }
  return new NotesApiError(
    code,
    message ?? `笔记请求失败（HTTP ${response.status}）。`,
    response.status,
    details,
  )
}

async function request<T>(req: TransportRequest): Promise<T> {
  const response = await getTransport().send(req)
  if (!isSuccess(response.status)) {
    throw readError(response)
  }
  return JSON.parse(response.text) as T
}

function toQuery(params: Record<string, string | number | boolean | undefined>): Record<string, string> {
  const query: Record<string, string> = {}
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) query[key] = String(value)
  }
  return query
}

export async function listNotes(params: ListNotesParams = {}): Promise<NoteListResult> {
  return request<NoteListResult>({
    method: 'GET',
    path: '/notes',
    query: toQuery({
      includeDeleted: params.includeDeleted,
      limit: params.limit,
      offset: params.offset,
    }),
  })
}

export async function getNote(
  noteId: string,
  params: { includeDeleted?: boolean } = {},
): Promise<NoteRecord> {
  return request<NoteRecord>({
    method: 'GET',
    path: `/notes/${encodeURIComponent(noteId)}`,
    query: toQuery({ includeDeleted: params.includeDeleted }),
  })
}

export async function createNote(input: CreateNoteInput): Promise<NoteWriteResult> {
  return request<NoteWriteResult>({
    method: 'POST',
    path: '/notes',
    json: {
      title: input.title,
      bodyMarkdown: input.bodyMarkdown ?? '',
      ...(input.idempotencyKey !== undefined ? { idempotencyKey: input.idempotencyKey } : {}),
      ...(input.noteId !== undefined ? { noteId: input.noteId } : {}),
    },
  })
}

export async function updateNote(
  noteId: string,
  input: UpdateNoteInput,
): Promise<NoteWriteResult> {
  return request<NoteWriteResult>({
    method: 'PUT',
    path: `/notes/${encodeURIComponent(noteId)}`,
    json: {
      expectedRevision: input.expectedRevision,
      idempotencyKey: input.idempotencyKey,
      ...(input.title !== undefined ? { title: input.title } : {}),
      ...(input.bodyMarkdown !== undefined ? { bodyMarkdown: input.bodyMarkdown } : {}),
    },
  })
}

export async function deleteNote(
  noteId: string,
  params: { expectedRevision?: number } = {},
): Promise<NoteWriteResult> {
  return request<NoteWriteResult>({
    method: 'DELETE',
    path: `/notes/${encodeURIComponent(noteId)}`,
    query: toQuery({ expectedRevision: params.expectedRevision }),
  })
}

/**
 * 幂等键：一次用户可见的保存动作对应一个 key。超时重试应复用同一个 key，
 * 而不是换一个（换 key 重试会追加第二个 revision）。
 */
export function createIdempotencyKey(): string {
  const cryptoApi = globalThis.crypto
  if (cryptoApi && typeof cryptoApi.randomUUID === 'function') {
    return `note-save-${cryptoApi.randomUUID()}`
  }
  return `note-save-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

export function isRevisionConflict(error: unknown): error is NotesApiError {
  return error instanceof NotesApiError && error.code === 'REVISION_CONFLICT'
}
