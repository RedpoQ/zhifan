import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

// ─── Source Ref Formatting ──────────────────────────────────────────────────

type SourceRefLike = {
  page?: number | null
  chunkId?: string
  excerpt?: string
}

/**
 * Format a single source ref to user-readable string.
 * Hides raw chunk_id, shows "第 X 页 · 片段 Y" format.
 * Falls back to "来源位置未知" if parsing fails.
 */
function pageLabel(page: number | string, fileName?: string): string {
  const suffix = fileName?.split('.').pop()?.toLowerCase()
  if (suffix === 'pptx') return `幻灯片 ${page}`
  if (suffix === 'docx' || suffix === 'md' || suffix === 'markdown') return '逻辑来源（位置见阅读器）'
  return `第 ${page} 页`
}

export function formatSourceRef(ref: SourceRefLike, fileName?: string): string {
  const page = ref.page
  const chunkNum = parseChunkNumber(ref.chunkId)

  if (page != null && chunkNum != null) {
    return `${pageLabel(page, fileName)} · 片段 ${chunkNum}`
  }
  if (page != null) {
    return pageLabel(page, fileName)
  }
  if (chunkNum != null) {
    return `片段 ${chunkNum}`
  }
  return '来源位置未知'
}

/**
 * Format multiple source refs into an aggregated display.
 * e.g. "第 1 页 · 片段 1-3" or "第 1-2 页"
 */
export function formatSourceRefs(refs: SourceRefLike[], fileName?: string): string {
  if (refs.length === 0) return '暂无来源'
  if (refs.length === 1) return formatSourceRef(refs[0], fileName)

  const pages = refs.map((r) => r.page).filter((p): p is number => p != null)
  const chunks = refs
    .map((r) => parseChunkNumber(r.chunkId))
    .filter((c): c is number => c != null)

  const parts: string[] = []

  if (pages.length > 0) {
    const minPage = Math.min(...pages)
    const maxPage = Math.max(...pages)
    parts.push(pageLabel(minPage === maxPage ? minPage : `${minPage}-${maxPage}`, fileName))
  }

  if (chunks.length > 0) {
    const minChunk = Math.min(...chunks)
    const maxChunk = Math.max(...chunks)
    parts.push(minChunk === maxChunk ? `片段 ${minChunk}` : `片段 ${minChunk}-${maxChunk}`)
  }

  return parts.length > 0 ? parts.join(' · ') : '来源位置未知'
}

/**
 * Parse chunk number from chunkId like "doc_xxx-chunk-0003" → 3.
 * Returns null if parsing fails.
 */
function parseChunkNumber(chunkId?: string): number | null {
  if (!chunkId) return null
  const match = chunkId.match(/chunk-(\d+)$/)
  if (!match) return null
  const num = parseInt(match[1], 10)
  return Number.isFinite(num) ? num : null
}

// ─── Title Formatting ────────────────────────────────────────────────────────

/**
 * Format learning unit title for card display.
 * Extracts "学习单元 01" from full title like "学习单元 01 · 知返测试资料：...".
 */
export function formatLearningUnitTitle(title: string, index?: number): string {
  // Try to extract "学习单元 XX" prefix
  const match = title.match(/^(学习单元\s*\d+)/)
  if (match) return match[1]

  // Fallback to index-based numbering
  if (index != null) {
    return `学习单元 ${String(index + 1).padStart(2, '0')}`
  }

  // Last resort: truncate
  return title.length > 20 ? title.slice(0, 20) + '...' : title
}

/**
 * Format learning unit subtitle for card display.
 * Returns "第 X 页 · 资料短名" from full title.
 */
export function formatLearningUnitSubtitle(
  title: string,
  documentName?: string,
): string {
  // Try to extract page info from title
  const pageMatch = title.match(/第\s*(\d+)\s*页/)
  const pagePart = pageMatch ? `第 ${pageMatch[1]} 页` : null

  // Get short document name
  const docName = documentName
    ? formatDocumentDisplayName(documentName)
    : null

  if (pagePart && docName) return `${pagePart} · ${docName}`
  if (pagePart) return pagePart
  if (docName) return docName
  return ''
}

/**
 * Format document name for display.
 * Truncates long names, removes version info.
 */
export function formatDocumentDisplayName(name: string, maxLength = 30): string {
  // Remove common version suffixes
  let clean = name
    .replace(/\s*v[\d.]+.*$/i, '')
    .replace(/\s*-\s*第\s*\d+\s*页.*$/, '')
    .trim()

  if (clean.length > maxLength) {
    clean = clean.slice(0, maxLength) + '...'
  }
  return clean || name.slice(0, maxLength)
}

// ─── File Type Label ────────────────────────────────────────────────────────

const FILE_TYPE_LABELS: Record<string, string> = {
  '.pdf': 'PDF',
  '.md': 'MD',
  '.markdown': 'MD',
  '.pptx': 'PPTX',
  '.docx': 'DOCX',
}

export function getFileTypeLabel(fileName?: string): string {
  if (!fileName) return ''
  const ext = fileName.slice(fileName.lastIndexOf('.')).toLowerCase()
  return FILE_TYPE_LABELS[ext] ?? ''
}

// ─── Text Quality Detection ──────────────────────────────────────────────────

const CORRUPTED_PATTERNS = [
  /NO_TEXT_EXTRACTED/i,
  // eslint-disable-next-line no-control-regex
  /^[\x00-\x08\x0e-\x1f]+$/, // control characters
  /[�]{3,}/, // repeated replacement characters
  /^[\s]*$/, // whitespace only
]

/**
 * Check if text content is corrupted or empty.
 * Returns true if content should NOT be displayed to user.
 */
export function isTextCorrupted(text?: string | null): boolean {
  if (!text) return true
  const trimmed = text.trim()
  if (trimmed.length === 0) return true
  return CORRUPTED_PATTERNS.some((pattern) => pattern.test(trimmed))
}

/**
 * Get friendly message for corrupted text.
 */
export function getCorruptedTextMessage(): string {
  return '文本抽取异常：当前页面无法提取有效文本。该 PDF 可能是扫描版或文本层异常，P1 暂不支持 OCR，请更换文本型 PDF。'
}
