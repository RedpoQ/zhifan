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

import {
  contentKindLabel,
  contentRefIdentity,
  contentRefRevision,
  contentRefVersion,
  isUnresolvedContent,
  type ContentRef,
  type TabContent,
} from './content-ref'
import { findPane, findTab, listPaneIds, type WorkspaceLayout } from './layout'
import { viewStateKey } from './workspace-store'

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

  // 身份（kind + 领域 id）必须一致：tab 换成别的内容就是 resource-changed。
  if (contentRefIdentity(tab.content) !== contentRefIdentity(target.resource)) {
    return stale(target, 'resource-changed')
  }

  const currentVersion = contentRefVersion(tab.content)
  const frozenVersion = contentRefVersion(target.resource)

  if (currentVersion !== frozenVersion) {
    // note 的 revision 单调递增：adapter 在加载/保存后会报告**更新**的 revision，
    // 这不会让已发送的上下文失效（同一份正文）；只有 tab 已经走到冻结版本之后
    // 才算失效。document/reading 的 contentRevisionId 是不透明版本号，任何差异
    // 都表示内容修订变了。
    if (isNotePair(tab.content, target.resource)) {
      const current = contentRefRevision(tab.content)
      const frozen = contentRefRevision(target.resource)
      if (current !== null && frozen !== null && current > frozen) {
        return stale(target, 'revision-changed')
      }
    } else {
      return stale(target, 'revision-changed')
    }
  }

  if (target.expectedRevision !== undefined) {
    const current = contentRefRevision(tab.content)
    // 只有在 tab 已经**超过**冻结基准版本时才失效；adapter 报告的更大 revision
    // 属于同一资源的正常推进（写入冲突由领域服务的 expectedRevision 判定）。
    if (current !== null && current > target.expectedRevision) {
      return stale(target, 'revision-changed')
    }
  }

  return { status: 'ok', target }
}

function isNotePair(a: TabContent, b: TabContent): boolean {
  return a.kind === 'note' && b.kind === 'note'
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

// ---------------------------------------------------------------------------
// @分区选择：人类可读名 + 稳定 ID
// ---------------------------------------------------------------------------

/**
 * 一个可引用的打开视图。
 *
 * `viewKey` 是稳定 ID（写入信封与 adapter 索引），`label`/`mention` 只用于显示：
 * 用户可以重命名或改标题，但引用不会因为显示名变化而指向别处。
 */
export type ViewSelection = {
  viewKey: string
  paneId: string
  tabId: string
  resource: ContentRef
  kindLabel: string
  label: string
  mention: string
  isFocused: boolean
}

export type ListViewSelectionsOptions = {
  focusedPaneId?: string
  /** 用真实标题替换默认的 ID 后缀（例如资料标题、笔记标题）。 */
  nameOf?: (resource: ContentRef) => string | null | undefined
}

/** 默认人类可读名：类型 + 资源 ID（reading 用单元 ID）。 */
export function defaultResourceName(resource: ContentRef): string {
  return resource.kind === 'reading' ? resource.unitId : resource.id
}

/**
 * 按树序列出当前可以 @ 的视图。不可恢复的占位不是可引用内容，直接跳过。
 */
export function listViewSelections(
  layout: WorkspaceLayout,
  options: ListViewSelectionsOptions = {},
): ViewSelection[] {
  const selections: ViewSelection[] = []

  for (const paneId of listPaneIds(layout)) {
    const pane = layout.panes[paneId]
    if (!pane) continue
    for (const tab of pane.tabs) {
      if (isUnresolvedContent(tab.content)) continue
      const kindLabel = contentKindLabel(tab.content.kind)
      const name = options.nameOf?.(tab.content) || defaultResourceName(tab.content)
      const label = `${kindLabel} · ${name}`
      selections.push({
        viewKey: viewStateKey(paneId, tab.tabId),
        paneId,
        tabId: tab.tabId,
        resource: tab.content,
        kindLabel,
        label,
        mention: `@${label}`,
        isFocused: paneId === options.focusedPaneId,
      })
    }
  }

  return selections
}

/** `@分区` 的显示文本与稳定 ID；显示名不参与身份判定。 */
export function describeMention(selection: ViewSelection): { text: string; id: string } {
  return { text: selection.mention, id: selection.viewKey }
}

// ---------------------------------------------------------------------------
// 发送时构造目标（adapter 优先，冻结前补齐 pane/tab 身份）
// ---------------------------------------------------------------------------

export type ContextView = {
  paneId: string
  tabId: string
  resource: ContentRef
}

type ContextReader = { readContext(): ViewTarget | null }

/**
 * 目标资源优先取自 adapter（它知道真实 revision），pane/tab 始终取自视图本身，
 * 防止实现方把上下文指向别的分区。
 */
export function buildViewTarget(view: ContextView, adapter: ContextReader | null): ViewTarget {
  const fromAdapter = adapter?.readContext() ?? null
  if (fromAdapter) {
    return {
      paneId: view.paneId,
      tabId: view.tabId,
      resource: fromAdapter.resource,
      ...(fromAdapter.expectedRevision !== undefined
        ? { expectedRevision: fromAdapter.expectedRevision }
        : {}),
    }
  }

  const expectedRevision = expectedRevisionOf(view.resource)
  return {
    paneId: view.paneId,
    tabId: view.tabId,
    resource: view.resource,
    ...(expectedRevision !== undefined ? { expectedRevision } : {}),
  }
}

export type ContextEnvelopeForViewInput = {
  workspaceId: string
  conversationId: string
  view: ContextView
  adapter?: ContextReader | null
  activityId?: string
  goalId?: string
  selection?: ContextSelection
  relatedRefs?: ContentRef[]
}

/** 构造“发送用”的信封：目标在离开调用方之前就已冻结。 */
export function createContextEnvelopeForView(input: ContextEnvelopeForViewInput): ContextEnvelope {
  return createContextEnvelope({
    workspaceId: input.workspaceId,
    conversationId: input.conversationId,
    ...(input.activityId !== undefined ? { activityId: input.activityId } : {}),
    ...(input.goalId !== undefined ? { goalId: input.goalId } : {}),
    target: buildViewTarget(input.view, input.adapter ?? null),
    ...(input.selection !== undefined ? { selection: input.selection } : {}),
    ...(input.relatedRefs !== undefined ? { relatedRefs: input.relatedRefs } : {}),
  })
}

// ---------------------------------------------------------------------------
// 响应返回时：只在原目标仍然成立时写回
// ---------------------------------------------------------------------------

export type ContextResponseResolution =
  | { status: 'no-target' }
  /** 原目标仍然有效（`relocated` 表示标签被移动到别的分区，仍是同一个视图）。 */
  | { status: 'apply'; target: ViewTarget; relocated: boolean }
  /** 原目标已关闭或换了内容：不写任何分区，只回带可打开的结果。 */
  | {
      status: 'reopen'
      code: 'STALE_CONTEXT'
      reason: ContextStaleReason
      target: ViewTarget
      openable: ContentRef
    }

/**
 * 把 `validateContextTarget` 的结论转成调用方可以直接执行的动作。
 *
 * - 目标仍成立 → `apply`（写回冻结的 target，不重读当前焦点）；
 * - 标签只是被移到别的分区 → 仍 `apply`，写回原 tabId；
 * - 标签已关闭 / 内容已换 → `reopen`：**不写新焦点**，只给出可以打开的资源。
 */
export function resolveContextResponse(
  envelope: ContextEnvelope,
  layout: WorkspaceLayout,
): ContextResponseResolution {
  const validation = validateContextTarget(envelope, layout)
  if (validation.status === 'no-target') return { status: 'no-target' }
  if (validation.status === 'ok') {
    return { status: 'apply', target: validation.target, relocated: false }
  }

  const target = validation.target
  if (validation.reason === 'pane-closed' || validation.reason === 'tab-closed') {
    const moved = findTab(layout, target.tabId)
    if (moved && contentRefIdentity(moved.tab.content) === contentRefIdentity(target.resource)) {
      return {
        status: 'apply',
        relocated: true,
        target: { ...target, paneId: moved.paneId },
      }
    }
  }

  return {
    status: 'reopen',
    code: 'STALE_CONTEXT',
    reason: validation.reason,
    target,
    openable: target.resource,
  }
}
