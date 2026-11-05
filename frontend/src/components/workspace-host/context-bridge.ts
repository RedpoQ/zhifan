/**
 * 宿主侧的上下文桥：把「当前挂载的 adapter」变成冻结的 `ContextEnvelope`，
 * 并在响应返回时按原目标校验。
 *
 * 方向（计划 §6.3 / 契约 §1.2）：
 * 1. adapter 报告自己的上下文（`readContext()`）——宿主不猜资源与 revision；
 * 2. 宿主冻结目标构造信封（`createContextEnvelopeForView`），发送期间不再读焦点；
 * 3. 响应返回后按**原值**校验：仍然成立才 `applied`；原标签关闭/换内容时返回
 *    `stale` + `STALE_CONTEXT` + 可打开的资源，**不写任何分区**（只读降级）。
 *
 * 本模块不发请求：`dispatch` 由宿主注入（W2 的真实客户端或测试替身）。
 */

import type { ContentRef } from '@/lib/workspace/content-ref'
import {
  createContextEnvelopeForView,
  resolveContextResponse,
  type ContextEnvelope,
  type ContextStaleReason,
  type ViewSelection,
  type ViewTarget,
} from '@/lib/workspace/context-envelope'
import { viewStateKey, type WorkspaceStore } from '@/lib/workspace/workspace-store'
import type { AdapterIndex } from '@/lib/workspace/view-adapter'

export const STALE_CONTEXT_NOTICE =
  '这次结果属于已关闭或已更换内容的分区，只能只读查看；没有写入任何分区。'

export type ContextSendOutcome =
  | { status: 'no-target' }
  | { status: 'applied'; envelope: ContextEnvelope; target: ViewTarget; relocated: boolean }
  | {
      status: 'stale'
      code: 'STALE_CONTEXT'
      envelope: ContextEnvelope
      reason: ContextStaleReason
      target: ViewTarget
      openable: ContentRef
      notice: string
    }
  | { status: 'failed'; message: string }

export type ContextBridgeOptions = {
  store: WorkspaceStore
  adapterIndex: AdapterIndex
  conversationId: string
  workspaceId?: string
  dispatch: (envelope: ContextEnvelope) => Promise<unknown>
}

export type ContextBridge = {
  sendForView(view: { paneId: string; tabId: string; resource: ContentRef }): Promise<ContextSendOutcome>
  sendForSelection(selection: ViewSelection): Promise<ContextSendOutcome>
}

export function createContextBridge(options: ContextBridgeOptions): ContextBridge {
  const { store, adapterIndex, conversationId, dispatch } = options
  const workspaceId = options.workspaceId ?? 'workspace_local'

  async function send(view: {
    paneId: string
    tabId: string
    resource: ContentRef
  }): Promise<ContextSendOutcome> {
    const adapter = adapterIndex.get(viewStateKey(view.paneId, view.tabId))
    const envelope = createContextEnvelopeForView({
      workspaceId,
      conversationId,
      view,
      adapter,
    })

    try {
      await dispatch(envelope)
    } catch (error) {
      return {
        status: 'failed',
        message: error instanceof Error && error.message ? error.message : '请求失败，请稍后重试',
      }
    }

    const resolution = resolveContextResponse(envelope, store.getSnapshot().layout)

    if (resolution.status === 'no-target') return { status: 'no-target' }
    if (resolution.status === 'apply') {
      return {
        status: 'applied',
        envelope,
        target: resolution.target,
        relocated: resolution.relocated,
      }
    }
    return {
      status: 'stale',
      code: 'STALE_CONTEXT',
      envelope,
      reason: resolution.reason,
      target: resolution.target,
      openable: resolution.openable,
      notice: STALE_CONTEXT_NOTICE,
    }
  }

  return {
    sendForView: send,
    sendForSelection(selection) {
      return send({
        paneId: selection.paneId,
        tabId: selection.tabId,
        resource: selection.resource,
      })
    },
  }
}
