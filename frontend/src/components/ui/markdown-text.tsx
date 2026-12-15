/**
 * 只读 Markdown 文本渲染：段落、列表、行内加粗与行内代码。
 *
 * 安全约定与 OpenUI `MarkdownBlock` 一致：全部经 React 文本节点渲染，没有
 * `dangerouslySetInnerHTML`，不解析 HTML、链接或数学公式，也不新增解析依赖。
 * 因此模型写的 `http://…` 只会显示为文本，不会变成可点击链接。
 */

import type { ReactNode } from 'react'

type MarkdownBlock =
  | { kind: 'paragraph'; lines: string[] }
  | { kind: 'list'; ordered: boolean; items: string[] }

const BULLET_PATTERN = /^\s*[-*]\s+(.*)$/
const ORDERED_PATTERN = /^\s*\d+[.)]\s+(.*)$/
const INLINE_PATTERN = /\*\*([^*\n]+)\*\*|`([^`\n]+)`/g

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = []
  const pattern = new RegExp(INLINE_PATTERN.source, 'g')
  let lastIndex = 0
  let match: RegExpExecArray | null
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) nodes.push(text.slice(lastIndex, match.index))
    if (match[1] !== undefined) {
      nodes.push(
        <strong key={`${keyPrefix}-strong-${match.index}`} className="font-semibold">
          {renderInline(match[1], `${keyPrefix}-strong-${match.index}`)}
        </strong>,
      )
    } else if (match[2] !== undefined) {
      nodes.push(
        <code
          key={`${keyPrefix}-code-${match.index}`}
          className="rounded bg-[var(--surface-soft)] px-1 py-0.5 font-mono text-[0.92em] text-[var(--ink)]"
        >
          {match[2]}
        </code>,
      )
    }
    lastIndex = match.index + match[0].length
  }
  if (lastIndex < text.length) nodes.push(text.slice(lastIndex))
  return nodes
}

function parseBlocks(text: string): MarkdownBlock[] {
  const blocks: MarkdownBlock[] = []
  for (const line of text.split(/\r?\n/)) {
    const bullet = BULLET_PATTERN.exec(line)
    const ordered = ORDERED_PATTERN.exec(line)
    const last = blocks[blocks.length - 1]

    if (bullet || ordered) {
      const item = (bullet?.[1] ?? ordered?.[1] ?? '').trim()
      if (!item) continue
      const isOrdered = Boolean(ordered && !bullet)
      if (last && last.kind === 'list' && last.ordered === isOrdered) {
        last.items.push(item)
      } else {
        blocks.push({ kind: 'list', ordered: isOrdered, items: [item] })
      }
      continue
    }

    if (line.trim().length === 0) continue

    if (last && last.kind === 'paragraph') last.lines.push(line)
    else blocks.push({ kind: 'paragraph', lines: [line] })
  }
  return blocks
}

export interface MarkdownTextProps {
  text: string
  className?: string
}

export function MarkdownText({
  text,
  className = 'space-y-2 text-sm leading-7 text-[var(--ink)]',
}: MarkdownTextProps) {
  const blocks = parseBlocks(text)

  return (
    <div className={className}>
      {blocks.map((block, index) => {
        if (block.kind === 'list') {
          const ListTag = block.ordered ? 'ol' : 'ul'
          return (
            <ListTag
              key={index}
              className={block.ordered ? 'list-decimal space-y-1 pl-5' : 'list-disc space-y-1 pl-5'}
            >
              {block.items.map((item, itemIndex) => (
                <li key={itemIndex} className="break-words">
                  {renderInline(item, `${index}-${itemIndex}`)}
                </li>
              ))}
            </ListTag>
          )
        }
        return (
          <p key={index} className="whitespace-pre-wrap break-words">
            {renderInline(block.lines.join('\n'), `${index}`)}
          </p>
        )
      })}
    </div>
  )
}
