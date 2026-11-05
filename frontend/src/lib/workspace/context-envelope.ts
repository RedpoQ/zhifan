/**
 * ContextEnvelope：Agent 请求的目标与选区上下文。
 *
 * 规则（W0 冻结契约 §1.2）：
 * 1. **发送时冻结**：`createContextEnvelope` 深度冻结目标，响应处理期间不能再读
 *    “当前焦点”；
 * 2. **返回时按原值校验**：`validateContextTarget` 只做比较，不写新焦点；
 * 3. 原 tab 已关闭或资源已变时返回显式的 `stale` 结果（`STALE_CONTEXT`），
 *    由调用方决定提示或重新指定，而不是静默写入别的视图。
 */

import { contentRefRevision, contentRefsEqual, type ContentRef } from './content-ref'
import { findPane, type WorkspaceLayout } from './layout'

export const CONTEXT_ENVELOPE_SCHEMA_VERSION = 1

/** `ContextEnvelope['target']` 的非空别名。 */
export type ViewTarget = {
  paneId: string
  tabId: string
  resource: ContentRef
  expectedRevision?: number
}

export type ContextSelection = {
  text: string
  anchor: string
  resourceRevision: number
}

export type ContextEnvelope = {
  schemaVersion: typeof CONTEXT_ENVELOPE_SCHEMA_VERSION
  workspaceId: string
  conversationId: string
  activityId?: string
  goalId?: string
  target?: ViewTarget
  selection?: ContextSelection
  relatedRefs: ContentRef[]
}

export type ContextEnvelopeInput = {
  workspaceId: string
  conversationId: string
  activityId?: string
  goalId?: string
  target?: ViewTarget
  selection?: ContextSelection
  relatedRefs?: ContentRef[]
}

export type ContextStaleReason = 'pane-closed' | 'tab-closed' | 'resource-changed' | 'revision-changed'

export type ContextValidation =
  | { status: 'no-target' }
  | { status: 'ok'; target: ViewTarget }
  | { status: 'stale'; code: 'STALE_CONTEXT'; reason: ContextStaleReason; target: ViewTarget }

/**
 * 冻结目标：复制一份后深冻结，调用方之后修改自己的对象不会影响已发送的引用。
 */
export function freezeContextTarget(target: ViewTarget): ViewTarget {
  const frozen: ViewTarget = {
    paneId: target.paneId,
    tabId: target.tabId,
    resource: { ...target.resource } as ContentRef,
    ...(target.expectedRevision !== undefined ? { expectedRevision: target.expectedRevision } : {}),
  }
  return deepFreeze(frozen)
}

export function createContextEnvelope(input: ContextEnvelopeInput): ContextEnvelope {
  const envelope: ContextEnvelope = {
    schemaVersion: CONTEXT_ENVELOPE_SCHEMA_VERSION,
    workspaceId: input.workspaceId,
    conversationId: input.conversationId,
    ...(input.activityId !== undefined ? { activityId: input.activityId } : {}),
    ...(input.goalId !== undefined ? { goalId: input.goalId } : {}),
    ...(input.target !== undefined ? { target: freezeContextTarget(input.target) } : {}),
    ...(input.selection !== undefined
      ? {
          selection: {
            text: input.selection.text,
            anchor: input.selection.anchor,
            resourceRevision: input.selection.resourceRevision,
          },
        }
      : {}),
    relatedRefs: (input.relatedRefs ?? []).map((ref) => ({ ...ref }) as ContentRef),
  }
  return deepFreeze(envelope)
}

/** `expectedRevision` 的唯一来源：内容引用上的整数版本（目前只有 note）。 */
export function expectedRevisionOf(ref: ContentRef): number | undefined {
  return contentRefRevision(ref) ?? undefined
}

/**
 * 按信封里冻结的目标校验当前布局。
 *
 * 只读：不会修改布局、不会写入新的焦点。`stale` 结果里回带原目标，便于调用方
 * 展示“结果属于哪个已失效的视图”。
 */
export function validateContextTarget(
  envelope: ContextEnvelope,
  layout: WorkspaceLayout,
): ContextValidation {
  const target = envelope.target
  if (!target) return { status: 'no-target' }

  const pane = findPane(layout, target.paneId)
  if (!pane) return stale(target, 'pane-closed')

  const tab = pane.tabs.find((candidate) => candidate.tabId === target.tabId)
  if (!tab) return stale(target, 'tab-closed')

  if (!contentRefsEqual(tab.content, target.resource)) return stale(target, 'resource-changed')

  if (target.expectedRevision !== undefined) {
    const revision = contentRefRevision(tab.content)
    if (revision !== null && revision !== target.expectedRevision) {
      return stale(target, 'revision-changed')
    }
  }

  return { status: 'ok', target }
}

function stale(target: ViewTarget, reason: ContextStaleReason): ContextValidation {
  return { status: 'stale', code: 'STALE_CONTEXT', reason, target }
}

function deepFreeze<T>(value: T): T {
  if (typeof value !== 'object' || value === null || Object.isFrozen(value)) return value
  Object.freeze(value)
  const record = value as unknown as Record<string, unknown>
  for (const key of Object.keys(record)) deepFreeze(record[key])
  return value
}
