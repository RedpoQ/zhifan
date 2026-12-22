/**
 * 「这一段原文 → 一条带来源的笔记」在前端的两个纯派生（#1186）。
 *
 * 一处写 `reading-selection.ts` 已经验证过的选区要发什么、笔记来源条要显示什么，
 * 免得阅读视图和笔记视图各自拼一份：
 *
 * - {@link excerptRequest}：只带定位字段。服务端仍用既有的选段核对把文本与修订重验
 *   一遍，所以这里**不**传 `documentTitle`/`section` 这类展示字段——它们是笔记域在
 *   写入时冻结的标签，不是客户端说了算的事实；
 * - {@link sourceAnchorView}：把后端派生的状态翻成一句真话。`ready` 才给回跳目标，
 *   其余状态保留来源、说明原因，**不**用当前版本顶替。回跳走既有单元阅读路由
 *   `/read/:documentId/:unitId` 的 `chunkId` 参数，不是第二条阅读路由。
 *
 * 状态本身（`NoteSourceAnchorStatus`）是后端 `note_source_anchor` 派生的事实；这里
 * 不重新判断可读性，只决定怎么说。
 */

import type { NoteSourceAnchor, NoteSourceAnchorStatus } from '@/lib/clients/notes'
import type {
  ReadingSelectionPreview,
  ReadingSelectionRequest,
} from '@/lib/workspace/reading-selection'

export type NoteSourceSegment = { key: string; text: string; testId?: string }

export type NoteSourceAnchorView = {
  segments: NoteSourceSegment[]
  /** 来源条右侧的状态位；`ready` 时为 `null`（没有异常可陈述）。 */
  status: string | null
  /** 可回跳的既有阅读位置；失效时为 `null`，由 `notLinkableReason` 说明。 */
  to: string | null
  notLinkableReason: string | null
}

/** The verified selection, reduced to the fields the server re-checks. */
export function excerptRequest(
  selection: ReadingSelectionPreview,
): ReadingSelectionRequest {
  return {
    documentId: selection.documentId,
    learningUnitId: selection.learningUnitId,
    contentRevisionId: selection.contentRevisionId,
    blockId: selection.blockId,
    charStart: selection.charStart,
    charEnd: selection.charEnd,
    quote: selection.quote,
  }
}

const FAILURE_LABELS: Record<Exclude<NoteSourceAnchorStatus, 'ready'>, string> = {
  'stale-revision': '来源已失效（修订已变化）',
  missing: '来源已失效（资料位置已不存在）',
  unlocatable: '来源已失效（原文无法定位）',
  'block-missing': '来源已失效（原文段落已变化）',
  'quote-mismatch': '来源已失效（原文已变化）',
}

const FAILURE_REASONS: Record<string, string> = {
  document_not_found: '原资料已不在这台设备上。',
  learning_unit_not_found: '摘录时读的学习单元已不存在。',
  document_revision_changed: '资料重新处理后，这份修订已不可读。',
  learning_unit_revision_changed: '这个单元现在读的是另一份修订。',
  material_unreadable: '这份修订的原文无法再定位。',
  block_not_in_learning_unit: '摘录的那一段已不在这个单元里。',
  quote_mismatch: '原文该位置的内容已经变了。',
}

/** 来源修订已失效时的状态与原因；Concept Map 复用同一套措辞。 */
export const STALE_REVISION_STATUS_LABEL = FAILURE_LABELS['stale-revision']
export const STALE_REVISION_NOT_LINKABLE = `${FAILURE_REASONS.document_revision_changed}来源已失效，不做跳转。`

/** 既有单元阅读路由的路径形状：`/read/:documentId/:unitId` 加可选 `chunkId`。 */
export function unitReadingPath(
  documentId: string,
  learningUnitId: string,
  chunkId?: string | null,
): string {
  const base = `/read/${encodeURIComponent(documentId)}/${encodeURIComponent(
    learningUnitId,
  )}`
  if (!chunkId) return base
  return `${base}?chunkId=${encodeURIComponent(chunkId)}`
}

function locationText(anchor: NoteSourceAnchor): string {
  if (anchor.pageNumber !== null) return `第 ${anchor.pageNumber} 页`
  return anchor.section ?? `段落 ${anchor.blockId}`
}

function readingPath(anchor: NoteSourceAnchor): string {
  return unitReadingPath(anchor.documentId, anchor.learningUnitId, anchor.chunkIds[0])
}

/**
 * What the note's source bar says for one stored anchor.
 *
 * The labels are the ones frozen at excerpt time (they are what the citation
 * recorded); only `status` is derived now. A failure keeps the label and the
 * location so the reader can still see where the note came from.
 */
export function sourceAnchorView(anchor: NoteSourceAnchor): NoteSourceAnchorView {
  const segments: NoteSourceSegment[] = [
    { key: 'document', text: anchor.documentTitle || '资料' },
    {
      key: 'unit',
      text: anchor.unitTitle
        ? `${anchor.unitTitle} · 修订 ${anchor.contentRevisionId}`
        : `修订 ${anchor.contentRevisionId}`,
      testId: 'note-source-anchor-meta',
    },
    { key: 'location', text: locationText(anchor) },
  ]
  if (anchor.status === 'ready') {
    return { segments, status: null, to: readingPath(anchor), notLinkableReason: null }
  }
  const reason =
    FAILURE_REASONS[anchor.reason ?? ''] ?? '这个位置已经无法再定位。'
  return {
    segments,
    status: FAILURE_LABELS[anchor.status],
    to: null,
    notLinkableReason: `${reason}来源已失效，不做跳转。`,
  }
}
