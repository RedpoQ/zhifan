/**
 * 服务端快照端口：把 `SnapshotPort` 接到 `lib/clients/workspaces.ts`。
 *
 * 契约（DESKTOP_V1_CONTRACTS §2.1）：
 * - `workspaceId` 由后端生成，客户端不猜：`workspaceId === null` 时**不发请求**，
 *   直接返回 `unavailable`，由上层显示“工作区尚未初始化”；
 * - GET 404 → `absent`（首次使用，不是错误）；
 * - GET 200 但 `payload = null` **且没有** `resetRequired` → 也是 `absent`：这是后端
 *   `_bootstrap` 的「库里还没有快照」响应（`revision = 0`）。它不是坏快照，不能当
 *   `reset-required` 处理，否则每次新装的第一次启动都会把用户刚打开的布局清掉；
 * - GET 返回 `resetRequired` → `reset-required`（上层只重置布局）；
 * - PUT 409 `REVISION_CONFLICT` → `conflict` + 服务端当前 revision；
 * - `payload` 里不写 `workspaceId`（服务端从路径取），读取时再补回去供本地 codec 校验。
 */

import {
  WorkspaceApiError,
  getWorkspaceSnapshot,
  putWorkspaceSnapshot,
  type PutWorkspaceSnapshotInput,
  type SavedWorkspaceSnapshot,
  type WorkspaceSnapshotResponse,
} from '@/lib/clients/workspaces'
import type {
  SnapshotLoad,
  SnapshotPort,
  SnapshotSaveResult,
  WorkspaceSnapshot,
} from './workspace-snapshot'

export type WorkspaceSnapshotClient = {
  getSnapshot(workspaceId: string): Promise<WorkspaceSnapshotResponse>
  putSnapshot(
    workspaceId: string,
    input: PutWorkspaceSnapshotInput,
  ): Promise<SavedWorkspaceSnapshot>
}

export type ServerSnapshotPortOptions = {
  /**
   * 后端生成的 workspace id。`null` 表示尚未初始化：
   * 这是唯一允许“没有 id”的地方，端口不会自造。
   */
  workspaceId: string | null
  /** 默认用真实 transport client；测试注入 mock。 */
  client?: WorkspaceSnapshotClient
  now?: () => string
}

export const WORKSPACE_NOT_INITIALIZED_MESSAGE = '工作区尚未由本地服务初始化，布局暂未保存。'
export const WORKSPACE_UNREACHABLE_MESSAGE = '无法连接本地服务，工作区布局暂未保存。'
export const WORKSPACE_RESET_MESSAGE = '服务端判定工作区快照不可用，已重置布局。'

export function createServerSnapshotPort(options: ServerSnapshotPortOptions): SnapshotPort {
  const client: WorkspaceSnapshotClient = options.client ?? {
    getSnapshot: getWorkspaceSnapshot,
    putSnapshot: putWorkspaceSnapshot,
  }
  const workspaceId = options.workspaceId
  const now = options.now ?? (() => new Date().toISOString())

  return {
    async load(): Promise<SnapshotLoad> {
      if (!workspaceId) {
        return {
          status: 'unavailable',
          message: WORKSPACE_NOT_INITIALIZED_MESSAGE,
          retryable: false,
        }
      }

      try {
        const snapshot = await client.getSnapshot(workspaceId)
        if (snapshot.resetRequired) {
          return { status: 'reset-required', reason: WORKSPACE_RESET_MESSAGE }
        }
        if (snapshot.payload === null || snapshot.payload === undefined) {
          // 后端 bootstrap：工作区行还没建立。"没有快照"不是"坏快照"。
          return { status: 'absent' }
        }
        return {
          status: 'loaded',
          value: withWorkspaceId(snapshot.payload, workspaceId),
          revision: snapshot.revision,
        }
      } catch (error) {
        if (isNotFound(error)) return { status: 'absent' }
        return {
          status: 'unavailable',
          message: messageOf(error),
          retryable: isRetryable(error),
        }
      }
    },

    async save(snapshot, saveOptions): Promise<SnapshotSaveResult> {
      if (!workspaceId) {
        return {
          status: 'failed',
          message: WORKSPACE_NOT_INITIALIZED_MESSAGE,
          retryable: false,
        }
      }

      try {
        const saved = await client.putSnapshot(workspaceId, {
          revision: snapshot.revision,
          expectedRevision: saveOptions.expectedRevision,
          schemaVersion: snapshot.schemaVersion,
          payload: snapshotPayload(snapshot),
        })
        return {
          status: 'saved',
          revision: saved.revision,
          savedAt: saved.updatedAt ?? now(),
        }
      } catch (error) {
        if (isConflict(error)) {
          return { status: 'conflict', currentRevision: currentRevisionOf(error) }
        }
        return {
          status: 'failed',
          message: messageOf(error),
          retryable: isRetryable(error),
        }
      }
    },
  }
}

/**
 * 线上 body：只放布局、tab、尺寸、焦点与各 view 的 serializeState。
 * 不带 `workspaceId`（服务端从路径取）与 `savedAt`（服务端 `updated_at`）。
 */
export function snapshotPayload(snapshot: WorkspaceSnapshot): Record<string, unknown> {
  return {
    schemaVersion: snapshot.schemaVersion,
    revision: snapshot.revision,
    focusedPaneId: snapshot.focusedPaneId,
    layout: snapshot.layout,
    panes: snapshot.panes,
    viewStates: snapshot.viewStates,
  }
}

/** 读取时把路径上的 workspaceId 补回 payload，让本地 codec 能校验身份。 */
function withWorkspaceId(payload: unknown, workspaceId: string): unknown {
  if (typeof payload !== 'object' || payload === null || Array.isArray(payload)) return payload
  const record = payload as Record<string, unknown>
  if (typeof record.workspaceId === 'string' && record.workspaceId.length > 0) return record
  return { ...record, workspaceId }
}

function isNotFound(error: unknown): boolean {
  return error instanceof WorkspaceApiError && (error.status === 404 || error.code === 'RESOURCE_NOT_FOUND')
}

function isConflict(error: unknown): boolean {
  return error instanceof WorkspaceApiError && (error.status === 409 || error.code === 'REVISION_CONFLICT')
}

function currentRevisionOf(error: unknown): number | null {
  if (!(error instanceof WorkspaceApiError)) return null
  const revision = error.details?.currentRevision
  return typeof revision === 'number' ? revision : null
}

function isRetryable(error: unknown): boolean {
  // 不是领域错误 → 传输层（网络/超时）问题，可以重试；5xx 也可以。
  if (!(error instanceof WorkspaceApiError)) return true
  return error.status >= 500
}

function messageOf(error: unknown): string {
  if (error instanceof Error && error.message) return error.message
  return WORKSPACE_UNREACHABLE_MESSAGE
}
