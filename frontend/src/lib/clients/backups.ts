/**
 * 备份 HTTP client：创建 / 列出 / 查看 / 恢复（两个显式写动作 + 两个只读）。
 *
 * 契约来源（后端已注册且已测，`backend/app/api/backups.py`）：
 * - `POST /api/backups` → `create_backup` 的响应
 * - `GET /api/backups` → `list_backups` 的响应
 * - `GET /api/backups/{snapshotId}` → `inspect_backup` 的响应
 * - `POST /api/backups/{snapshotId}/restore` → `restore_backup` 的响应（#713 打开）
 *
 * 恢复会覆盖当前数据：请求体必须带 `confirm: true`，组件只在用户点击「确认恢复」后
 * 才调用 `restoreBackup`，不做后台静默恢复。后端缺确认返回 400 `BACKUP_CONFIRM_REQUIRED`；
 * 有写入进程时返回 409 `BACKUP_WRITER_ACTIVE`；数据根被别的维护操作占用时 409 `BACKUP_BUSY`。
 *
 * 边界（`docs/ARCHITECTURE_CONTRACT.md` §2.2）：只经 `lib/transport.ts` 的
 * `getTransport()`；页面与组件不 `fetch`，也不 import `lib/api.ts`。
 *
 * 错误码：`BackupError` 的码表（`BACKUP_NOT_FOUND` / `INVALID_BACKUP_ID` /
 * `BACKUP_NO_SPACE` / `BACKUP_IO_ERROR` / `BACKUP_DRIFT` / `SOURCE_UNAVAILABLE` …）由
 * `app/services/backup_service.py` 拥有，与 Agent 的 `AGENT_ERROR_CODES`
 * （`lib/api-errors.ts` 投影 `agent.py::_ERROR_STATUS`）是两张表。这里**不复制一份码表**：
 * `code` 原样透传（不认识的码也不会被悄悄改成 `null`），界面只按 `status` 与后端 `message`
 * 说话，不按码值分支。加码表属于后端契约变更，会让这份前端投影再次漂移。
 */

import { BACKUP_CREATE_TIMEOUT_MS, BACKUP_RESTORE_TIMEOUT_MS } from '@/lib/request-timeouts'
import { getTransport, type TransportResponse } from '@/lib/transport'

/** `problems[]` 的一项：问题码 + 该码携带的事实。 */
export type BackupProblem = {
  /** 后端冻结问题码，例如 `BACKUP_MISSING_SOURCE` / `BACKUP_FOREIGN_KEYS`。 */
  code: string
  /** 出问题的相对路径（只有部分码带）。 */
  path?: string
  /** `BACKUP_FOREIGN_KEYS` 的违规行数。 */
  violations?: number
}

/** 备份时被拒绝跟随的符号链接/联接（`manifest.rejectedLinks`）。 */
export type BackupRejectedLink = {
  path: string
  kind: 'file' | 'directory' | null
}

/** `GET /api/backups` 里的一行。 */
export type BackupListEntry = {
  snapshotId: string
  /** 磁盘上无清单可读时为 `null`——不是 0，也不是「刚刚」。 */
  createdAt: string | null
  formatVersion: number | null
  fileCount: number | null
  totalBytes: number | null
  artifactPath: string | null
  /** 账本里记过、但目录已经不在。 */
  artifactPresent: boolean
  /** `false` = 目录还在，但当前数据库的账本没记它（例如恢复过备份之后的旧快照）。 */
  inLedger: boolean
}

export type BackupList = {
  /** 备份产物根目录；后端解析不出时为 `null`。 */
  backupRoot: string | null
  /** 当前安装是否已经建库；`false` 时列表仍可能列出磁盘上的旧产物。 */
  databasePresent: boolean
  backups: BackupListEntry[]
}

/** `POST /api/backups` 的响应：刚发布的那个快照。 */
export type CreatedBackup = {
  snapshotId: string
  createdAt: string | null
  artifactPath: string | null
  fileCount: number | null
  totalBytes: number | null
  /** 数据库行 ↔ 资料目录 ↔ 原始文件在同一时刻一致才为 `true`。 */
  consistent: boolean
  schemaVersions: number[]
  rejectedLinks: BackupRejectedLink[]
  missingSourceFiles: string[]
  problems: BackupProblem[]
}

/** `GET /api/backups/{snapshotId}` 的响应：对一个快照的只读核对结果。 */
export type BackupDetail = {
  snapshotId: string
  artifactPath: string | null
  formatVersion: number | null
  createdAt: string | null
  fileCount: number | null
  totalBytes: number | null
  consistent: boolean
  /** 快照里的资料行数。 */
  documents: number | null
  schemaVersions: number[]
  /** 清单、每个文件哈希、`integrity_check` 与行↔目录一致性全部通过才为 `true`。 */
  verified: boolean
  problems: BackupProblem[]
  rejectedLinks: BackupRejectedLink[]
}

/** `POST /api/backups/{snapshotId}/restore` 的响应：刚恢复完成的那个快照。 */
export type RestoredBackup = {
  snapshotId: string
  restoredFrom: string | null
  /** 恢复后的资料行数。 */
  documents: number | null
  schemaVersions: string[]
  /** 跑完启动迁移后的账本版本。 */
  migratedTo: string[]
  /** 跨数据根恢复时按目标数据根重写的 `documents.file_path` 行数。 */
  rebasedDocumentPaths: number | null
  verified: boolean
  problems: BackupProblem[]
}

/** 领域错误：`code` 是后端码（不认识的也原样保留），`status` 是 HTTP 状态。 */
export class BackupApiError extends Error {
  readonly code: string | null
  readonly status: number
  readonly details: Record<string, unknown> | undefined

  constructor(
    code: string | null,
    message: string,
    status: number,
    details?: Record<string, unknown>,
  ) {
    super(message)
    this.name = 'BackupApiError'
    this.code = code
    this.status = status
    this.details = details
  }
}

type ErrorEnvelope = {
  detail?: string | { code?: unknown; message?: unknown; details?: unknown }
  code?: unknown
  message?: unknown
}

function isSuccess(status: number): boolean {
  return status >= 200 && status < 300
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

function readError(response: TransportResponse): BackupApiError {
  let code: string | null = null
  let message: string | undefined
  let details: Record<string, unknown> | undefined

  try {
    const body = JSON.parse(response.text) as ErrorEnvelope | null
    const detail = body?.detail
    if (typeof detail === 'string') {
      message = detail
    } else if (detail) {
      if (typeof detail.code === 'string') code = detail.code
      if (typeof detail.message === 'string') message = detail.message
      const rawDetails = asRecord(detail.details)
      if (rawDetails) details = rawDetails
    } else {
      if (typeof body?.code === 'string') code = body.code
      if (typeof body?.message === 'string') message = body.message
    }
  } catch {
    // 非 JSON 错误体：只带 HTTP 状态，不回显原始文本（可能含内部细节/绝对路径）。
  }

  return new BackupApiError(
    code,
    message ?? `备份请求失败（HTTP ${response.status}）。`,
    response.status,
    details,
  )
}

function parseBody(response: TransportResponse): unknown {
  if (!response.text) return null
  try {
    return JSON.parse(response.text) as unknown
  } catch {
    throw new BackupApiError(null, '备份响应不是合法 JSON。', response.status)
  }
}

function invalidResponse(): BackupApiError {
  return new BackupApiError(null, '备份响应格式不正确。', 200)
}

function requireSnapshotId(value: unknown): string {
  if (typeof value !== 'string' || value.length === 0) throw invalidResponse()
  return value
}

function optionalString(value: unknown): string | null {
  return typeof value === 'string' ? value : null
}

function optionalCount(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function countList(value: unknown): number[] {
  return Array.isArray(value)
    ? value.filter((item): item is number => typeof item === 'number' && Number.isFinite(item))
    : []
}

function stringList(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : []
}

function decodeProblem(value: unknown): BackupProblem {
  const record = asRecord(value)
  if (!record || typeof record.code !== 'string') throw invalidResponse()
  const problem: BackupProblem = { code: record.code }
  if (typeof record.path === 'string') problem.path = record.path
  if (typeof record.violations === 'number') problem.violations = record.violations
  return problem
}

function decodeProblemList(value: unknown): BackupProblem[] {
  return Array.isArray(value) ? value.map(decodeProblem) : []
}

function decodeRejectedLink(value: unknown): BackupRejectedLink {
  const record = asRecord(value)
  if (!record || typeof record.path !== 'string') throw invalidResponse()
  const kind =
    record.kind === 'file' || record.kind === 'directory' ? record.kind : null
  return { path: record.path, kind }
}

function decodeRejectedLinks(value: unknown): BackupRejectedLink[] {
  return Array.isArray(value) ? value.map(decodeRejectedLink) : []
}

function decodeListEntry(value: unknown): BackupListEntry {
  const record = asRecord(value)
  if (!record) throw invalidResponse()
  return {
    snapshotId: requireSnapshotId(record.snapshotId),
    createdAt: optionalString(record.createdAt),
    formatVersion: optionalCount(record.formatVersion),
    fileCount: optionalCount(record.fileCount),
    totalBytes: optionalCount(record.totalBytes),
    artifactPath: optionalString(record.artifactPath),
    artifactPresent: record.artifactPresent === true,
    inLedger: record.inLedger === true,
  }
}

function decodeList(value: unknown): BackupList {
  const record = asRecord(value)
  if (!record || !Array.isArray(record.backups)) throw invalidResponse()
  return {
    backupRoot: optionalString(record.backupRoot),
    databasePresent: record.databasePresent === true,
    backups: record.backups.map(decodeListEntry),
  }
}

function decodeCreated(value: unknown): CreatedBackup {
  const record = asRecord(value)
  if (!record) throw invalidResponse()
  return {
    snapshotId: requireSnapshotId(record.snapshotId),
    createdAt: optionalString(record.createdAt),
    artifactPath: optionalString(record.artifactPath),
    fileCount: optionalCount(record.fileCount),
    totalBytes: optionalCount(record.totalBytes),
    consistent: record.consistent === true,
    schemaVersions: countList(record.schemaVersions),
    rejectedLinks: decodeRejectedLinks(record.rejectedLinks),
    missingSourceFiles: stringList(record.missingSourceFiles),
    problems: decodeProblemList(record.problems),
  }
}

function decodeDetail(value: unknown): BackupDetail {
  const record = asRecord(value)
  if (!record) throw invalidResponse()
  return {
    snapshotId: requireSnapshotId(record.snapshotId),
    artifactPath: optionalString(record.artifactPath),
    formatVersion: optionalCount(record.formatVersion),
    createdAt: optionalString(record.createdAt),
    fileCount: optionalCount(record.fileCount),
    totalBytes: optionalCount(record.totalBytes),
    consistent: record.consistent === true,
    documents: optionalCount(record.documents),
    schemaVersions: countList(record.schemaVersions),
    verified: record.verified === true,
    problems: decodeProblemList(record.problems),
    rejectedLinks: decodeRejectedLinks(record.rejectedLinks),
  }
}

function decodeRestored(value: unknown): RestoredBackup {
  const record = asRecord(value)
  if (!record) throw invalidResponse()
  return {
    snapshotId: requireSnapshotId(record.snapshotId),
    restoredFrom: optionalString(record.restoredFrom),
    documents: optionalCount(record.documents),
    schemaVersions: stringList(record.schemaVersions),
    migratedTo: stringList(record.migratedTo),
    rebasedDocumentPaths: optionalCount(record.rebasedDocumentPaths),
    verified: record.verified === true,
    problems: decodeProblemList(record.problems),
  }
}

export function backupPath(snapshotId: string): string {
  return `/api/backups/${encodeURIComponent(snapshotId)}`
}

/** 创建一次备份。**只在用户点击时调用**：它会在数据根下写产物与账本行。 */
export async function createBackup(): Promise<CreatedBackup> {
  const response = await getTransport().send({
    method: 'POST',
    path: '/api/backups',
    timeoutMs: BACKUP_CREATE_TIMEOUT_MS,
  })
  if (!isSuccess(response.status)) throw readError(response)
  return decodeCreated(parseBody(response))
}

/** 列出本机备份产物（只读；账本 + 磁盘两份事实各自标注）。 */
export async function listBackups(): Promise<BackupList> {
  const response = await getTransport().send({ method: 'GET', path: '/api/backups' })
  if (!isSuccess(response.status)) throw readError(response)
  return decodeList(parseBody(response))
}

/** 查看并核对某一个快照（只读，不碰正在使用的数据）。 */
export async function getBackup(snapshotId: string): Promise<BackupDetail> {
  const response = await getTransport().send({ method: 'GET', path: backupPath(snapshotId) })
  if (!isSuccess(response.status)) throw readError(response)
  return decodeDetail(parseBody(response))
}

/**
 * 从本机备份恢复。**只在用户点击「确认恢复」后调用**：它会覆盖当前学习数据与资料。
 *
 * 恢复是独占写动作（后端在数据根持有维护锁并拒绝活跃写入），所以带自己的等待窗口；
 * 失败不自动重试，由界面显示后端的原因。
 */
export async function restoreBackup(snapshotId: string): Promise<RestoredBackup> {
  const response = await getTransport().send({
    method: 'POST',
    path: `${backupPath(snapshotId)}/restore`,
    json: { confirm: true },
    timeoutMs: BACKUP_RESTORE_TIMEOUT_MS,
  })
  if (!isSuccess(response.status)) throw readError(response)
  return decodeRestored(parseBody(response))
}
