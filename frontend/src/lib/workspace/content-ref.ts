/**
 * 工作区内容引用协议。
 *
 * 形状由 W0 冻结的 `docs/architecture/DESKTOP_V1_CONTRACTS.md` §1.1 规定：
 * `ContentRef` 是**引用协议**，不是资源表；`id` 必须是领域稳定 ID，禁止把文件
 * 路径、URL 或 paneId 当资源 ID。
 *
 * 未知 `kind` 不允许抛出整页错误：反序列化时降级为 {@link UnresolvedContentRef}
 * 占位，由 UI 渲染“无法恢复的内容”，布局与其它标签不受影响。
 *
 * `explainer` 是**讲解/图解**（`interactive_html` artifact）在工作区里的独立身份：
 * 以前它只能内嵌在学习线程的“讲解”窗格里，不能像 OpenUI 卡那样成为一个可
 * 打开/关闭的中央标签。`id` 是 artifact 的领域 ID，`revision` 是那次讲解的版本。
 * 它也是唯一把版本放进**身份**的成员：讲解每次重新生成都是同一 id 的新内容
 * （`update_artifact` 原地刷新并递增 revision），两个版本要能并排看、互不覆盖；
 * 笔记/阅读则相反——版本前进仍是同一份正文（A06 共享编辑缓冲），身份不含版本。
 */

export type NoteContentRef = { kind: 'note'; id: string; revision?: number }
export type DocumentContentRef = { kind: 'document'; id: string; contentRevisionId?: string }
export type ReadingContentRef = {
  kind: 'reading'
  documentId: string
  unitId: string
  contentRevisionId?: string
}
export type LessonContentRef = { kind: 'lesson'; id: string }
export type OpenUiContentRef = { kind: 'openui'; id: string; revision?: number }
export type PracticeContentRef = { kind: 'practice'; id: string }
export type ReviewContentRef = { kind: 'review'; id: string }
export type ExternalContentRef = { kind: 'external'; id: string }
/** 讲解 / 图解（`interactive_html` artifact）的独立内容身份。 */
export type ExplainerContentRef = { kind: 'explainer'; id: string; revision?: number }

export type ContentRef =
  | NoteContentRef
  | DocumentContentRef
  | ReadingContentRef
  | LessonContentRef
  | OpenUiContentRef
  | PracticeContentRef
  | ReviewContentRef
  | ExternalContentRef
  | ExplainerContentRef

export type ContentKind = ContentRef['kind']

/** 契约成员；顺序只用于稳定输出，不代表优先级。 */
export const CONTENT_KINDS: readonly ContentKind[] = [
  'note',
  'document',
  'reading',
  'lesson',
  'openui',
  'practice',
  'review',
  'external',
  'explainer',
]

export type UnresolvedReason = 'unknown-kind' | 'invalid-ref' | 'malformed'

/**
 * 反序列化降级占位：保留原始 kind 与原始文本，便于诊断与将来恢复，
 * 但不假装它是一个可用内容。
 */
export type UnresolvedContentRef = {
  kind: 'unresolved'
  reason: UnresolvedReason
  rawKind: string | null
  raw: string
}

/** 标签可以承载的内容：正常引用，或不可恢复占位。 */
export type TabContent = ContentRef | UnresolvedContentRef

const MAX_ID_LENGTH = 200
const MAX_RAW_LENGTH = 200

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/**
 * 稳定 ID：非空、长度有界、不含路径分隔符/NUL，且不是 `.`/`..` 这类相对路径片段。
 * 只做“不能是路径”的最小约束，不猜测各领域的 ID 前缀。
 */
export function isStableId(value: unknown): value is string {
  if (typeof value !== 'string') return false
  if (value.length === 0 || value.length > MAX_ID_LENGTH) return false
  if (value === '.' || value === '..' || value.includes('..')) return false
  return !value.includes('/') && !value.includes('\\') && !value.includes('\u0000')
}

function isOptionalRevision(value: unknown): boolean {
  return value === undefined || (typeof value === 'number' && Number.isInteger(value) && value >= 0)
}

function isOptionalString(value: unknown): boolean {
  return value === undefined || (typeof value === 'string' && value.length > 0)
}

function clip(raw: string): string {
  return raw.length > MAX_RAW_LENGTH ? `${raw.slice(0, MAX_RAW_LENGTH)}…` : raw
}

export function isUnresolvedContent(value: TabContent): value is UnresolvedContentRef {
  return value.kind === 'unresolved'
}

function unresolved(reason: UnresolvedReason, rawKind: string | null, raw: unknown): UnresolvedContentRef {
  const text = typeof raw === 'string' ? raw : safeStringify(raw)
  return { kind: 'unresolved', reason, rawKind, raw: clip(text) }
}

function safeStringify(value: unknown): string {
  try {
    return JSON.stringify(value) ?? String(value)
  } catch {
    return String(value)
  }
}

/**
 * 严格的类型守卫：只对已知成员返回真。用于边界校验，不做降级。
 */
export function isContentRef(value: unknown): value is ContentRef {
  if (!isRecord(value)) return false
  switch (value.kind) {
    case 'note':
      return isStableId(value.id) && isOptionalRevision(value.revision)
    case 'document':
      return isStableId(value.id) && isOptionalString(value.contentRevisionId)
    case 'reading':
      return isStableId(value.documentId) && isStableId(value.unitId) && isOptionalString(value.contentRevisionId)
    case 'openui':
      return isStableId(value.id) && isOptionalRevision(value.revision)
    case 'lesson':
    case 'practice':
    case 'review':
    case 'external':
      return isStableId(value.id)
    case 'explainer':
      return isStableId(value.id) && isOptionalRevision(value.revision)
    default:
      return false
  }
}

/**
 * 无损反序列化的入口：任何输入都不抛错。
 * 未知 kind → `unknown-kind`；已知 kind 但字段非法 → `invalid-ref`。
 */
export function decodeContentRef(value: unknown): TabContent {
  if (!isRecord(value)) return unresolved('invalid-ref', null, value)
  const rawKind = typeof value.kind === 'string' ? value.kind : null
  if (rawKind === null) return unresolved('invalid-ref', null, value)
  if (!(CONTENT_KINDS as readonly string[]).includes(rawKind)) {
    return unresolved('unknown-kind', rawKind, value)
  }
  if (!isContentRef(value)) return unresolved('invalid-ref', rawKind, value)
  return value
}

export function parseContentRef(value: unknown): ContentRef | null {
  const decoded = decodeContentRef(value)
  return isUnresolvedContent(decoded) ? null : decoded
}

/**
 * 资源身份：`kind` + 领域 ID，**不含版本字段**（唯一的例外是 `explainer`）。
 *
 * 用途是“同一资源”：A06 要求同一 Note 在两个 pane 共用同一编辑缓冲，即使两个
 * 视图打开时记录的 revision 不同，它们仍是同一份正文。版本差异属于保存时的
 * `expectedRevision` 冲突判定，不属于身份。
 *
 * `explainer` 相反：同一 artifact id 的每一次重新生成都是**不同的讲解内容**
 * （后端原地刷新并递增 revision），两个版本必须能同时打开、互不覆盖，所以版本
 * 属于它的身份。
 */
export function contentRefIdentity(ref: TabContent): string {
  if (isUnresolvedContent(ref)) {
    return JSON.stringify(['unresolved', ref.reason, ref.rawKind, ref.raw])
  }
  switch (ref.kind) {
    case 'reading':
      return JSON.stringify(['reading', ref.documentId, ref.unitId])
    case 'explainer':
      return JSON.stringify(['explainer', ref.id, ref.revision ?? null])
    case 'openui':
      return ref.revision === undefined
        ? JSON.stringify(['openui', ref.id])
        : JSON.stringify(['openui', ref.id, ref.revision])
    default:
      return JSON.stringify([ref.kind, ref.id])
  }
}

/** 版本字段的规范化文本，用于比较与生成 view state key。 */
export function contentRefVersion(ref: TabContent): string {
  if (isUnresolvedContent(ref)) return ''
  switch (ref.kind) {
    case 'note':
      return ref.revision === undefined ? '' : String(ref.revision)
    case 'document':
    case 'reading':
      return ref.contentRevisionId ?? ''
    case 'explainer':
    case 'openui':
      return ref.revision === undefined ? '' : String(ref.revision)
    default:
      return ''
  }
}

/** 整数版本（目前只有 note 有），用于 `expectedRevision`。 */
export function contentRefRevision(ref: TabContent): number | null {
  if (isUnresolvedContent(ref)) return null
  return ref.kind === 'note' && ref.revision !== undefined ? ref.revision : null
}

export function contentRefsEqual(a: TabContent, b: TabContent): boolean {
  if (contentRefIdentity(a) !== contentRefIdentity(b)) return false
  return contentRefVersion(a) === contentRefVersion(b)
}

/** 序列化为 JSON 文本；`deserializeContentRef` 必须能无损还原。 */
export function serializeContentRef(ref: TabContent): string {
  if (isUnresolvedContent(ref)) {
    return JSON.stringify({ kind: ref.kind, reason: ref.reason, rawKind: ref.rawKind, raw: ref.raw })
  }
  return JSON.stringify(ref)
}

/** 反序列化：坏 JSON → `malformed`；未知 kind → `unknown-kind`。 */
export function deserializeContentRef(raw: string): TabContent {
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    return unresolved('malformed', null, raw)
  }
  return decodeContentRef(parsed)
}

/** 供 UI 显示的可读标签；不参与身份判定。 */
export function contentKindLabel(kind: TabContent['kind']): string {
  switch (kind) {
    case 'note':
      return '笔记'
    case 'document':
      return '资料'
    case 'reading':
      return '阅读'
    case 'lesson':
      return '教学'
    case 'openui':
      return '交互视图'
    case 'practice':
      return '练习'
    case 'review':
      return '复习'
    case 'external':
      return '外部原文'
    case 'explainer':
      return '讲解'
    case 'unresolved':
      return '无法恢复的内容'
  }
}
