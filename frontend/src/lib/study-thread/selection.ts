/**
 * 划词微浮条的**选区读取唯一所有者**（#216 S3）。
 *
 * 只做三件事：从 DOM 选区里取出可用的引文、把它打断的空白规整掉、从落点推出
 * 原文锚点（页码 / chunk）。锚点不是猜的：页码来自 `ReadingBlocks` 已经渲染的
 * `data-block-location-status`（`page:3` / `slide:2`），chunk 来自它已有的
 * `#chunk-<id>` 锚点，两处都是既有 owner 写进 DOM 的事实。
 *
 * 不在这里发请求、不改笔记、不落库：它只回答「用户选了什么、选在何处」。
 */

export type PitfallAnchor = {
  /** 1 起的页码/幻灯片号；逻辑段落没有页码时为 `null`。 */
  page: number | null
  /** chunk id（`#chunk-<id>` 锚点）；段落没有 chunk 时为 `null`。 */
  chunkId: string | null
}

export type QuoteSelection = {
  quote: string
  anchor: PitfallAnchor
}

/** 引文上限：浮条只带走一句/一段，不把整节搬进教练输入区。 */
export const QUOTE_MAX_LENGTH = 600

/** 折叠连续空白与换行，去掉首尾空白；超长时截断并补省略号。 */
export function normalizeQuote(raw: string): string {
  const collapsed = raw.replace(/\s+/g, ' ').trim()
  if (collapsed.length <= QUOTE_MAX_LENGTH) return collapsed
  return `${collapsed.slice(0, QUOTE_MAX_LENGTH - 1)}…`
}

function readPageFromStatus(status: string | null): number | null {
  if (!status) return null
  const [, numberPart] = status.split(':')
  const value = Number(numberPart)
  return Number.isFinite(value) && value > 0 ? value : null
}

/**
 * 从选区落点向上找最近的原文段落，读出页码与 chunk。
 *
 * 落点不在任何段落里（例如在讲解的 Markdown 摘要里）时两项都是 `null`：这条引文
 * 没有原文锚点，调用方如实显示「无原文锚点」而不是编一个页码。
 */
export function anchorFromNode(node: Node | null): PitfallAnchor {
  const element =
    node && node.nodeType === Node.ELEMENT_NODE
      ? (node as Element)
      : (node?.parentElement ?? null)
  if (!element) return { page: null, chunkId: null }

  const section = element.closest('section')
  if (!section) return { page: null, chunkId: null }

  const location = section.querySelector('[data-block-location-status]')
  const chunkAnchor = section.querySelector('[id^="chunk-"]')

  return {
    page: readPageFromStatus(location?.getAttribute('data-block-location-status') ?? null),
    chunkId: chunkAnchor?.id ? chunkAnchor.id.replace(/^chunk-/, '') || null : null,
  }
}

/**
 * 读取当前选区。`root` 限定范围：选区落在浮条之外（例如教练输入区）时不算划词。
 * 选不出非空文本时返回 `null`。
 */
export function readQuoteWithin(root: HTMLElement | null): QuoteSelection | null {
  if (!root || typeof window === 'undefined') return null
  const selection = window.getSelection()
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) return null

  const range = selection.getRangeAt(0)
  if (!root.contains(range.commonAncestorContainer)) return null

  const quote = normalizeQuote(selection.toString())
  if (!quote) return null

  return { quote, anchor: anchorFromNode(range.startContainer) }
}

/** 锚点的用户可见说明；没有锚点时返回 `null`（调用方不造一句假出处）。 */
export function anchorLabel(anchor: PitfallAnchor): string | null {
  const parts: string[] = []
  if (anchor.page !== null) parts.push(`原文第 ${anchor.page} 页`)
  if (anchor.chunkId) parts.push(`段落 ${anchor.chunkId}`)
  return parts.length > 0 ? parts.join(' · ') : null
}
