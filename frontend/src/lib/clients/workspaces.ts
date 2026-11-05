/**
 * 工作区快照 HTTP client。
 *
 * 契约：`docs/architecture/DESKTOP_V1_CONTRACTS.md` §2.1（W0 于 2026-11-05 冻结）
 * - `GET /api/workspaces/{workspaceId}/snapshot`、`PUT /api/workspaces/{workspaceId}/snapshot`；
 * - 保存必须带 `expectedRevision`；冲突返回 409 `REVISION_CONFLICT`，
 *   客户端保留本地布局并让用户选择，不静默覆盖；
 * - 坏快照或未知 `schema_version` 由后端返回 `payload = null` + `resetRequired = true`；
 * - `payload` 只包含布局/tab/尺寸/焦点/各 view 的 `serializeState()`，不含领域正文。
 *
 * 边界（`docs/ARCHITECTURE_CONTRACT.md` §2.2）：只经 `lib/transport.ts` 的
 * `getTransport()`；不 import `lib/api.ts`（W0 持有），也不新增 `fetch`/`invoke`。
 *
 * 线上格式（W3 作为消费方提出、待 W1 实现时确认）：
 * - GET 200：`{ workspaceId, revision, schemaVersion, updatedAt, payload, resetRequired }`
 * - GET 404：工作区还没有快照（首次使用）
 * - PUT body：`{ revision, expectedRevision, schemaVersion, payload }`
 * - PUT 200：`{ workspaceId, revision, updatedAt }`
 * - PUT 409：`{ detail: { code: 'REVISION_CONFLICT', message, details?: { currentRevision } } }`
 *
 * `revision` 由客户端递增（本地 revision = 服务端 revision + 1），
 * `expectedRevision` 是“上一次成功保存的 revision”，首次保存用 `0`。
 */

import { getTransport, type TransportResponse } from '@/lib/transport'

export type WorkspaceSnapshotResponse = {
  workspaceId: string
  /** 服务端当前 revision；首次保存时作为 `expectedRevision`。 */
  revision: number
  schemaVersion: number
  updatedAt: string | null
  payload: unknown
  /** 后端判定快照不可用（坏数据/未知 schema）；客户端只重置布局。 */
  resetRequired: boolean
}

export type PutWorkspaceSnapshotInput = {
  /** 这次要写入的新 revision。 */
  revision: number
  /** 上一次成功保存的 revision；`0` 表示首次保存。 */
  expectedRevision: number
  schemaVersion: number
  payload: unknown
}

export type SavedWorkspaceSnapshot = {
  workspaceId: string
  revision: number
  updatedAt: string | null
}

export type WorkspaceErrorDetails = {
  currentRevision?: number
}

/** 领域错误：`code` 是后端冻结错误码，`status` 是 HTTP 状态。 */
export class WorkspaceApiError extends Error {
  readonly code: string | null
  readonly status: number
  readonly details: WorkspaceErrorDetails | undefined

  constructor(code: string | null, message: string, status: number, details?: WorkspaceErrorDetails) {
    super(message)
    this.name = 'WorkspaceApiError'
    this.code = code
    this.status = status
    this.details = details
  }
}

const ERROR_CODES = new Set([
  'RESOURCE_NOT_FOUND',
  'SOURCE_UNAVAILABLE',
  'REVISION_CONFLICT',
  'STALE_CONTEXT',
  'AUTHORIZATION_REQUIRED',
  'MODEL_NOT_CONFIGURED',
  'PROVIDER_UNAVAILABLE',
  'MODEL_CAPABILITY_UNSUPPORTED',
  'IDEMPOTENCY_CONFLICT',
  'RUN_INTERRUPTED',
  'RUN_CANCELLED',
  'MIGRATION_REQUIRED',
  'MIGRATION_FAILED',
])

type ErrorEnvelope = {
  detail?: string | { code?: unknown; message?: unknown; details?: { currentRevision?: unknown } }
  code?: unknown
  message?: unknown
}

function isSuccess(status: number): boolean {
  return status >= 200 && status < 300
}

function readError(response: TransportResponse): WorkspaceApiError {
  let code: string | null = null
  let message: string | undefined
  let currentRevision: number | undefined

  try {
    const body = JSON.parse(response.text) as ErrorEnvelope | null
    const detail = body?.detail
    if (typeof detail === 'string') {
      message = detail
    } else if (detail) {
      const rawCode = detail.code
      code = typeof rawCode === 'string' && ERROR_CODES.has(rawCode) ? rawCode : null
      if (typeof detail.message === 'string') message = detail.message
      const revision = detail.details?.currentRevision
      if (typeof revision === 'number' && Number.isInteger(revision)) currentRevision = revision
    } else {
      const rawCode = body?.code
      code = typeof rawCode === 'string' && ERROR_CODES.has(rawCode) ? rawCode : null
      if (typeof body?.message === 'string') message = body.message
    }
  } catch {
    // 非 JSON 错误体：只带 HTTP 状态，不回显原始文本（可能含内部细节）。
  }

  return new WorkspaceApiError(
    code,
    message ?? `工作区快照请求失败（HTTP ${response.status}）。`,
    response.status,
    currentRevision !== undefined ? { currentRevision } : undefined,
  )
}

function parseBody(response: TransportResponse): unknown {
  if (!response.text) return null
  try {
    return JSON.parse(response.text) as unknown
  } catch {
    throw new WorkspaceApiError(null, '工作区快照响应不是合法 JSON。', response.status)
  }
}

export function snapshotPath(workspaceId: string): string {
  return `/api/workspaces/${encodeURIComponent(workspaceId)}/snapshot`
}

export async function getWorkspaceSnapshot(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<WorkspaceSnapshotResponse> {
  const response = await getTransport().send({
    method: 'GET',
    path: snapshotPath(workspaceId),
    ...(signal ? { signal } : {}),
  })

  if (!isSuccess(response.status)) throw readError(response)
  return decodeSnapshotResponse(parseBody(response), workspaceId)
}

export async function putWorkspaceSnapshot(
  workspaceId: string,
  input: PutWorkspaceSnapshotInput,
  signal?: AbortSignal,
): Promise<SavedWorkspaceSnapshot> {
  const response = await getTransport().send({
    method: 'PUT',
    path: snapshotPath(workspaceId),
    json: {
      revision: input.revision,
      expectedRevision: input.expectedRevision,
      schemaVersion: input.schemaVersion,
      payload: input.payload,
    },
    ...(signal ? { signal } : {}),
  })

  if (!isSuccess(response.status)) throw readError(response)
  return decodeSaveResponse(parseBody(response), workspaceId)
}

function decodeSnapshotResponse(value: unknown, workspaceId: string): WorkspaceSnapshotResponse {
  if (!isRecord(value)) throw invalidResponse()

  const revision = value.revision
  if (typeof revision !== 'number' || !Number.isInteger(revision) || revision < 0) throw invalidResponse()

  const schemaVersion = value.schemaVersion
  const payload = value.payload ?? null
  const resetRequired = value.resetRequired === true

  return {
    workspaceId: typeof value.workspaceId === 'string' && value.workspaceId.length > 0
      ? value.workspaceId
      : workspaceId,
    revision,
    schemaVersion: typeof schemaVersion === 'number' && Number.isInteger(schemaVersion) ? schemaVersion : 0,
    updatedAt: typeof value.updatedAt === 'string' ? value.updatedAt : null,
    payload,
    resetRequired,
  }
}

function decodeSaveResponse(value: unknown, workspaceId: string): SavedWorkspaceSnapshot {
  if (!isRecord(value)) throw invalidResponse()

  const revision = value.revision
  if (typeof revision !== 'number' || !Number.isInteger(revision) || revision < 0) throw invalidResponse()

  return {
    workspaceId: typeof value.workspaceId === 'string' && value.workspaceId.length > 0
      ? value.workspaceId
      : workspaceId,
    revision,
    updatedAt: typeof value.updatedAt === 'string' ? value.updatedAt : null,
  }
}

function invalidResponse(): WorkspaceApiError {
  return new WorkspaceApiError(null, '工作区快照响应格式不正确。', 200)
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}
