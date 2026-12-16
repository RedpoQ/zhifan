/**
 * 只读 Markdown 文本渲染：标题、段落、列表、表格、代码块、行内加粗/行内代码
 * 与本地安全数学公式。
 *
 * 安全约定与 OpenUI `MarkdownBlock` 一致：全部经 React 文本节点渲染，没有
 * `dangerouslySetInnerHTML`，不解析 HTML、链接或外部数学排版依赖，也不发起网络请求。
 * 因此模型写的 `http://…`、`<script>` 只会显示为文本，不会执行或变成可点击链接。
 *
 * 数学公式只接受 `$…$`、`$$…$$`、`\(…\)`、`\[…\]` 内可由本地解析器确认安全的子集；
 * 未闭合、货币符号或解析失败的公式原样保留原文，代码块与行内代码里的符号保持不变。
 *
 * 解析器要逐片接收流式输出：未闭合的代码围栏、表格、列表、行内标记或公式只按现有
 * 文本降级显示，不丢弃任何已到达的字符；代码块只插入高亮 span，不改变原字符，
 * 复制出来的缩进与换行与输入一致。
 */

import { useState, type ReactNode } from 'react'
import { Check, Copy } from 'lucide-react'

import { Icon } from './icon'
import { parseMathFormula, type MathNode } from './math-formula'
import { MathFormula } from './math-formula-view'

type HeadingLevel = 1 | 2 | 3 | 4 | 5 | 6
type TextAlign = 'left' | 'center' | 'right'

type MarkdownBlock =
  | { kind: 'heading'; level: HeadingLevel; text: string }
  | { kind: 'paragraph'; lines: string[] }
  | { kind: 'blockquote'; lines: string[] }
  | { kind: 'hr' }
  | { kind: 'list'; ordered: boolean; items: string[] }
  | { kind: 'code'; language: string; code: string }
  | { kind: 'math'; source: string; node: MathNode }
  | {
      kind: 'table'
      header: string[]
      alignments: TextAlign[]
      rows: string[][]
    }

type SyntaxTokenKind = 'plain' | 'keyword' | 'string' | 'number' | 'comment' | 'function'

interface SyntaxToken {
  kind: SyntaxTokenKind
  text: string
}

interface LanguageProfile {
  keywords: ReadonlySet<string>
  lineComments: readonly string[]
  blockComment?: readonly [string, string]
  caseInsensitiveKeywords?: boolean
}

const BULLET_PATTERN = /^\s*[-*]\s+(.*)$/
const ORDERED_PATTERN = /^\s*\d+[.)]\s+(.*)$/
const BLOCKQUOTE_PATTERN = /^\s{0,3}>\s?(.*)$/
const HR_PATTERN = /^\s{0,3}(?:[-]{3,}|[*]{3,}|[_]{3,})\s*$/
const HEADING_PATTERN = /^\s{0,3}(#{1,6})\s+(.+?)\s*$/
const FENCE_OPEN_PATTERN = /^\s{0,3}(`{3,}|~{3,})([^`]*)$/
const FENCE_CLOSE_PATTERN = /^\s{0,3}(`{3,}|~{3,})\s*$/
const TABLE_DELIMITER_CELL_PATTERN = /^:?-{3,}:?$/
const HEADING_LEVELS: readonly HeadingLevel[] = [1, 2, 3, 4, 5, 6]
const MATH_BLOCK_DELIMITERS: readonly { open: string; close: string }[] = [
  { open: '$$', close: '$$' },
  { open: '\\[', close: '\\]' },
]

const HEADING_CLASS: Record<HeadingLevel, string> = {
  1: 'mt-4 first:mt-0 text-doc-h1 font-semibold leading-snug text-[var(--ink)]',
  2: 'mt-4 first:mt-0 text-lg font-semibold leading-snug text-[var(--ink)]',
  3: 'mt-3 first:mt-0 text-base font-semibold leading-snug text-[var(--ink)]',
  4: 'mt-2.5 first:mt-0 text-sm font-semibold text-[var(--ink)]',
  5: 'mt-2 first:mt-0 text-sm font-semibold text-[var(--ink)]',
  6: 'mt-2 first:mt-0 text-sm font-semibold text-[var(--secondary)]',
}

const TEXT_ALIGN_CLASS: Record<TextAlign, string> = {
  left: 'text-left',
  center: 'text-center',
  right: 'text-right',
}

const SYNTAX_TOKEN_CLASS: Record<SyntaxTokenKind, string | undefined> = {
  plain: undefined,
  keyword: 'text-[var(--primary)]',
  string: 'text-[var(--success-text)]',
  number: 'text-[var(--info-text)]',
  comment: 'text-[var(--muted)]',
  function: 'font-medium text-[var(--ink)]',
}

const PYTHON_KEYWORDS = new Set([
  'and', 'as', 'assert', 'async', 'await', 'break', 'class', 'continue', 'def', 'del',
  'elif', 'else', 'except', 'False', 'finally', 'for', 'from', 'global', 'if', 'import',
  'in', 'is', 'lambda', 'None', 'nonlocal', 'not', 'or', 'pass', 'raise', 'return',
  'True', 'try', 'while', 'with', 'yield',
])

const JS_KEYWORDS = new Set([
  'as', 'async', 'await', 'break', 'case', 'catch', 'class', 'const', 'continue',
  'debugger', 'default', 'delete', 'do', 'else', 'export', 'extends', 'false', 'finally',
  'for', 'from', 'function', 'if', 'implements', 'import', 'in', 'instanceof', 'interface',
  'let', 'new', 'null', 'of', 'private', 'protected', 'public', 'readonly', 'return',
  'static', 'super', 'switch', 'this', 'throw', 'true', 'try', 'type', 'typeof',
  'undefined', 'var', 'void', 'while', 'with', 'yield',
])

const SHELL_KEYWORDS = new Set([
  'case', 'do', 'done', 'elif', 'else', 'esac', 'export', 'fi', 'for', 'function', 'if',
  'in', 'then', 'until', 'while',
])

const GO_KEYWORDS = new Set([
  'break', 'case', 'chan', 'const', 'continue', 'default', 'defer', 'else', 'fallthrough',
  'for', 'func', 'go', 'goto', 'if', 'import', 'interface', 'map', 'package', 'range',
  'return', 'select', 'struct', 'switch', 'type', 'var',
])

const SQL_KEYWORDS = new Set([
  'and', 'as', 'by', 'case', 'create', 'delete', 'distinct', 'drop', 'else', 'end', 'from',
  'group', 'having', 'in', 'insert', 'into', 'is', 'join', 'left', 'like', 'limit', 'not',
  'null', 'on', 'or', 'order', 'outer', 'right', 'select', 'set', 'table', 'then', 'union',
  'update', 'values', 'when', 'where',
])

const JSON_KEYWORDS = new Set(['true', 'false', 'null'])

const DEFAULT_PROFILE: LanguageProfile = {
  keywords: new Set(),
  lineComments: ['//'],
  blockComment: ['/*', '*/'],
}

function pythonProfile(): LanguageProfile {
  return { keywords: PYTHON_KEYWORDS, lineComments: ['#'] }
}

function jsProfile(): LanguageProfile {
  return { keywords: JS_KEYWORDS, lineComments: ['//'], blockComment: ['/*', '*/'] }
}

function shellProfile(): LanguageProfile {
  return { keywords: SHELL_KEYWORDS, lineComments: ['#'] }
}

function goProfile(): LanguageProfile {
  return { keywords: GO_KEYWORDS, lineComments: ['//'], blockComment: ['/*', '*/'] }
}

function sqlProfile(): LanguageProfile {
  return {
    keywords: SQL_KEYWORDS,
    lineComments: ['--'],
    blockComment: ['/*', '*/'],
    caseInsensitiveKeywords: true,
  }
}

function jsonProfile(): LanguageProfile {
  return { keywords: JSON_KEYWORDS, lineComments: [] }
}

function languageProfile(language: string): LanguageProfile {
  switch (language.toLowerCase()) {
    case 'py':
    case 'python':
    case 'python3':
      return pythonProfile()
    case 'js':
    case 'javascript':
    case 'jsx':
    case 'ts':
    case 'typescript':
    case 'tsx':
      return jsProfile()
    case 'sh':
    case 'bash':
    case 'zsh':
    case 'shell':
      return shellProfile()
    case 'go':
    case 'golang':
      return goProfile()
    case 'sql':
      return sqlProfile()
    case 'json':
      return jsonProfile()
    default:
      return DEFAULT_PROFILE
  }
}

function splitTableRow(line: string): string[] {
  let body = line.trim()
  if (body.startsWith('|')) body = body.slice(1)
  if (body.endsWith('|') && !body.endsWith('\\|')) body = body.slice(0, -1)
  const cells: string[] = []
  let current = ''
  for (let index = 0; index < body.length; index += 1) {
    const char = body[index]
    if (char === '\\' && body[index + 1] === '|') {
      current += '|'
      index += 1
      continue
    }
    if (char === '|') {
      cells.push(current.trim())
      current = ''
      continue
    }
    current += char
  }
  cells.push(current.trim())
  return cells
}

function parseTableAlignment(cell: string): TextAlign {
  const startsAligned = cell.startsWith(':')
  const endsAligned = cell.endsWith(':')
  if (startsAligned && endsAligned) return 'center'
  if (endsAligned) return 'right'
  return 'left'
}

function padCells(cells: string[], width: number): string[] {
  return cells.length >= width ? cells : [...cells, ...Array<string>(width - cells.length).fill('')]
}

function padAlignments(alignments: TextAlign[], width: number): TextAlign[] {
  return alignments.length >= width
    ? alignments
    : [...alignments, ...Array<TextAlign>(width - alignments.length).fill('left')]
}

function parseHeading(line: string): MarkdownBlock | null {
  const match = HEADING_PATTERN.exec(line)
  if (!match) return null
  const level = HEADING_LEVELS[match[1].length - 1]
  const text = match[2].replace(/\s+#+\s*$/, '')
  if (!level || !text) return null
  return { kind: 'heading', level, text }
}

function isTableDelimiterRow(cells: string[]): boolean {
  return cells.length > 0 && cells.every((cell) => TABLE_DELIMITER_CELL_PATTERN.test(cell))
}

interface MathBlockMatch {
  lines: string[]
  source: string
  node: MathNode | null
  nextIndex: number
}

function mathBlockAt(lines: string[], index: number): MathBlockMatch | null {
  const line = lines[index]
  const trimmedStart = line.trimStart()
  for (const { open, close } of MATH_BLOCK_DELIMITERS) {
    if (!trimmedStart.startsWith(open)) continue
    const afterOpen = trimmedStart.slice(open.length)
    const trimmedRest = afterOpen.trimEnd()
    if (trimmedRest.endsWith(close)) {
      const source = trimmedRest.slice(0, trimmedRest.length - close.length)
      if (!source.trim() || source.includes(close)) return null
      return { lines: [line], source, node: parseMathFormula(source), nextIndex: index + 1 }
    }
    if (afterOpen.includes(close)) return null
    let closingIndex = -1
    for (let candidate = index + 1; candidate < lines.length; candidate += 1) {
      if (lines[candidate].trimEnd().endsWith(close)) {
        closingIndex = candidate
        break
      }
    }
    if (closingIndex === -1) return null
    const closingLine = lines[closingIndex].trimEnd()
    const beforeClose = closingLine.slice(0, closingLine.length - close.length)
    const source = [afterOpen, ...lines.slice(index + 1, closingIndex), beforeClose]
      .join('\n')
      .trim()
    if (!source) return null
    return {
      lines: lines.slice(index, closingIndex + 1),
      source,
      node: parseMathFormula(source),
      nextIndex: closingIndex + 1,
    }
  }
  return null
}

function parseBlocks(text: string): MarkdownBlock[] {
  const blocks: MarkdownBlock[] = []
  const lines = text.split(/\r?\n/)
  let paragraph: string[] | null = null
  let index = 0

  const flushParagraph = () => {
    if (!paragraph) return
    blocks.push({ kind: 'paragraph', lines: paragraph })
    paragraph = null
  }

  while (index < lines.length) {
    const line = lines[index]

    const fence = FENCE_OPEN_PATTERN.exec(line)
    if (fence) {
      flushParagraph()
      const marker = fence[1]
      const fenceChar = marker[0]
      const fenceLength = marker.length
      const info = fence[2].trim()
      const language = (info.split(/\s+/)[0] ?? '').toLowerCase()
      const codeLines: string[] = []
      index += 1
      while (index < lines.length) {
        const close = FENCE_CLOSE_PATTERN.exec(lines[index])
        if (close && close[1][0] === fenceChar && close[1].length >= fenceLength) {
          index += 1
          break
        }
        codeLines.push(lines[index])
        index += 1
      }
      blocks.push({ kind: 'code', language, code: codeLines.join('\n') })
      continue
    }

    const mathBlock = mathBlockAt(lines, index)
    if (mathBlock) {
      flushParagraph()
      if (mathBlock.node) {
        blocks.push({ kind: 'math', source: mathBlock.source, node: mathBlock.node })
      } else {
        blocks.push({ kind: 'paragraph', lines: mathBlock.lines })
      }
      index = mathBlock.nextIndex
      continue
    }

    if (line.includes('|') && index + 1 < lines.length) {
      const header = splitTableRow(line)
      const delimiter = splitTableRow(lines[index + 1])
      if (
        header.length > 0 &&
        delimiter.length === header.length &&
        isTableDelimiterRow(delimiter)
      ) {
        flushParagraph()
        const alignments = delimiter.map(parseTableAlignment)
        const rows: string[][] = []
        index += 2
        while (index < lines.length) {
          const rowLine = lines[index]
          if (rowLine.trim().length === 0 || !rowLine.includes('|')) break
          rows.push(splitTableRow(rowLine))
          index += 1
        }
        const width = Math.max(header.length, ...rows.map((row) => row.length))
        blocks.push({
          kind: 'table',
          header: padCells(header, width),
          alignments: padAlignments(alignments, width),
          rows: rows.map((row) => padCells(row, width)),
        })
        continue
      }
    }

    if (HR_PATTERN.test(line)) {
      flushParagraph()
      blocks.push({ kind: 'hr' })
      index += 1
      continue
    }

    const quote = BLOCKQUOTE_PATTERN.exec(line)
    if (quote) {
      flushParagraph()
      const quoteLines: string[] = []
      while (index < lines.length) {
        const match = BLOCKQUOTE_PATTERN.exec(lines[index])
        if (!match) break
        quoteLines.push(match[1] ?? '')
        index += 1
      }
      if (quoteLines.length > 0) blocks.push({ kind: 'blockquote', lines: quoteLines })
      continue
    }

    const heading = parseHeading(line)
    if (heading) {
      flushParagraph()
      blocks.push(heading)
      index += 1
      continue
    }

    if (line.trim().length === 0) {
      flushParagraph()
      index += 1
      continue
    }

    const bullet = BULLET_PATTERN.exec(line)
    const ordered = ORDERED_PATTERN.exec(line)
    if (bullet || ordered) {
      flushParagraph()
      const orderedList = Boolean(ordered && !bullet)
      const items: string[] = []
      while (index < lines.length) {
        const current = lines[index]
        const match = orderedList ? ORDERED_PATTERN.exec(current) : BULLET_PATTERN.exec(current)
        if (!match) break
        const item = (match[1] ?? '').trim()
        if (item) items.push(item)
        index += 1
      }
      if (items.length > 0) blocks.push({ kind: 'list', ordered: orderedList, items })
      continue
    }

    if (!paragraph) paragraph = []
    paragraph.push(line)
    index += 1
  }

  flushParagraph()
  return blocks
}

function appendPlainToken(tokens: SyntaxToken[], text: string) {
  if (!text) return
  const last = tokens[tokens.length - 1]
  if (last && last.kind === 'plain') last.text += text
  else tokens.push({ kind: 'plain', text })
}

function tokenizeCode(code: string, profile: LanguageProfile): SyntaxToken[] {
  const tokens: SyntaxToken[] = []
  let index = 0
  while (index < code.length) {
    if (profile.blockComment) {
      const [open, close] = profile.blockComment
      if (code.startsWith(open, index)) {
        const closeIndex = code.indexOf(close, index + open.length)
        const stop = closeIndex === -1 ? code.length : closeIndex + close.length
        tokens.push({ kind: 'comment', text: code.slice(index, stop) })
        index = stop
        continue
      }
    }

    const lineComment = profile.lineComments.find((marker) => code.startsWith(marker, index))
    if (lineComment) {
      const newline = code.indexOf('\n', index)
      const stop = newline === -1 ? code.length : newline
      tokens.push({ kind: 'comment', text: code.slice(index, stop) })
      index = stop
      continue
    }

    const char = code[index]
    if (char === '"' || char === "'" || char === '`') {
      let stop = index + 1
      while (stop < code.length) {
        const current = code[stop]
        if (current === '\\') {
          stop += 2
          continue
        }
        if (current === char) {
          stop += 1
          break
        }
        stop += 1
      }
      const boundedStop = Math.min(stop, code.length)
      tokens.push({ kind: 'string', text: code.slice(index, boundedStop) })
      index = boundedStop
      continue
    }

    if (/[0-9]/.test(char)) {
      let stop = index + 1
      while (stop < code.length && /[0-9A-Za-z_.]/.test(code[stop])) stop += 1
      tokens.push({ kind: 'number', text: code.slice(index, stop) })
      index = stop
      continue
    }

    if (/[A-Za-z_$]/.test(char)) {
      let stop = index + 1
      while (stop < code.length && /[A-Za-z0-9_$]/.test(code[stop])) stop += 1
      const word = code.slice(index, stop)
      const keywordCandidate = profile.caseInsensitiveKeywords ? word.toLowerCase() : word
      if (profile.keywords.has(keywordCandidate)) {
        tokens.push({ kind: 'keyword', text: word })
      } else {
        let lookahead = stop
        while (lookahead < code.length && (code[lookahead] === ' ' || code[lookahead] === '\t')) {
          lookahead += 1
        }
        if (code[lookahead] === '(') tokens.push({ kind: 'function', text: word })
        else appendPlainToken(tokens, word)
      }
      index = stop
      continue
    }

    appendPlainToken(tokens, char)
    index += 1
  }
  return tokens
}

type InlineMathMatch =
  | { kind: 'math'; node: MathNode; source: string; nextIndex: number }
  | { kind: 'invalid'; literal: string; nextIndex: number }

function findUnescapedClosing(text: string, from: number, delimiter: string): number {
  let index = from
  while (index < text.length) {
    if (text.startsWith(delimiter, index)) return index
    const char = text[index]
    if (char === '\n') return -1
    if (char === '\\') {
      index += 2
      continue
    }
    index += 1
  }
  return -1
}

function readInlineMath(text: string, index: number): InlineMathMatch | null {
  const configurations: readonly { open: string; close: string; singleDollar: boolean }[] = [
    { open: '$$', close: '$$', singleDollar: false },
    { open: '\\(', close: '\\)', singleDollar: false },
    { open: '\\[', close: '\\]', singleDollar: false },
    { open: '$', close: '$', singleDollar: true },
  ]
  for (const config of configurations) {
    if (!text.startsWith(config.open, index)) continue
    if (config.singleDollar && text.startsWith('$$', index)) continue
    const contentStart = index + config.open.length
    const contentEnd = findUnescapedClosing(text, contentStart, config.close)
    if (contentEnd === -1) return null
    const content = text.slice(contentStart, contentEnd)
    if (!content.trim()) return null
    if (config.singleDollar) {
      const firstChar = text[contentStart]
      const lastChar = text[contentEnd - 1]
      const charAfter = text[contentEnd + 1]
      if (firstChar === undefined || lastChar === undefined) return null
      if (/\s/.test(firstChar) || /\s/.test(lastChar)) return null
      if (charAfter !== undefined && /[0-9]/.test(charAfter)) return null
    }
    const nextIndex = contentEnd + config.close.length
    const node = parseMathFormula(content)
    if (!node) {
      return { kind: 'invalid', literal: text.slice(index, nextIndex), nextIndex }
    }
    return { kind: 'math', node, source: content, nextIndex }
  }
  return null
}

function findCodeSpanEnd(text: string, start: number): number {
  let index = start + 1
  while (index < text.length) {
    const char = text[index]
    if (char === '\n') return -1
    if (char === '`') return index
    index += 1
  }
  return -1
}

function findStrongEnd(text: string, start: number): number {
  const end = text.indexOf('**', start)
  if (end === -1) return -1
  const content = text.slice(start, end)
  if (content.length === 0 || content.includes('*') || content.includes('\n')) return -1
  return end
}

function findItalicEnd(text: string, start: number): number {
  const end = text.indexOf('*', start)
  if (end === -1) return -1
  const content = text.slice(start, end)
  if (
    content.length === 0 ||
    content.startsWith(' ') ||
    content.endsWith(' ') ||
    content.includes('\n')
  ) {
    return -1
  }
  return end
}

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = []
  const pushText = (value: string) => {
    if (!value) return
    const last = nodes[nodes.length - 1]
    if (typeof last === 'string') nodes[nodes.length - 1] = last + value
    else nodes.push(value)
  }
  let index = 0
  let plainStart = 0
  const flushPlain = (end: number) => {
    if (end > plainStart) pushText(text.slice(plainStart, end))
    plainStart = end
  }
  while (index < text.length) {
    const char = text[index]
    if (char === '`') {
      const close = findCodeSpanEnd(text, index)
      if (close !== -1) {
        flushPlain(index)
        nodes.push(
          <code
            key={`${keyPrefix}-code-${index}`}
            className="rounded bg-[var(--surface-soft)] px-1 py-0.5 font-mono text-[0.92em] text-[var(--ink)]"
          >
            {text.slice(index + 1, close)}
          </code>,
        )
        index = close + 1
        plainStart = index
        continue
      }
    }
    if (text.startsWith('**', index)) {
      const close = findStrongEnd(text, index + 2)
      if (close !== -1) {
        flushPlain(index)
        nodes.push(
          <strong key={`${keyPrefix}-strong-${index}`} className="font-semibold">
            {renderInline(text.slice(index + 2, close), `${keyPrefix}-strong-${index}`)}
          </strong>,
        )
        index = close + 2
        plainStart = index
        continue
      }
    }
    if (char === '*' && text[index + 1] !== '*') {
      const close = findItalicEnd(text, index + 1)
      if (close !== -1) {
        flushPlain(index)
        nodes.push(
          <em key={`${keyPrefix}-em-${index}`} className="italic">
            {renderInline(text.slice(index + 1, close), `${keyPrefix}-em-${index}`)}
          </em>,
        )
        index = close + 1
        plainStart = index
        continue
      }
    }
    const math = readInlineMath(text, index)
    if (math) {
      flushPlain(index)
      if (math.kind === 'math') {
        nodes.push(
          <MathFormula
            key={`${keyPrefix}-math-${index}`}
            node={math.node}
            source={math.source}
            display={false}
          />,
        )
      } else {
        pushText(math.literal)
      }
      index = math.nextIndex
      plainStart = index
      continue
    }
    index += 1
  }
  flushPlain(text.length)
  return nodes
}

function MarkdownCodeBlock({ block }: { block: Extract<MarkdownBlock, { kind: 'code' }> }) {
  const [copied, setCopied] = useState(false)
  const tokens = tokenizeCode(block.code, languageProfile(block.language))

  function handleCopy() {
    void navigator.clipboard?.writeText(block.code).then(() => {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1600)
    })
  }

  return (
    <div className="min-w-0 max-w-full overflow-hidden rounded-card border border-[var(--border-soft)] bg-[var(--surface-soft)]">
      <div className="flex h-8 items-center justify-between gap-2 border-b border-[var(--border-soft)] px-3 text-xs text-[var(--secondary)]">
        <span className="truncate font-mono">{block.language || 'code'}</span>
        <button
          type="button"
          onClick={handleCopy}
          aria-label={copied ? '已复制代码' : '复制代码'}
          className="inline-flex h-6 items-center gap-1 rounded-control px-1.5 text-xs text-[var(--secondary)] transition-colors duration-[var(--duration-micro)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
        >
          <Icon icon={copied ? Check : Copy} className="size-3.5" iconClassName="size-3.5" />
          <span>{copied ? '已复制' : '复制'}</span>
        </button>
      </div>
      <pre
        className="overflow-x-auto p-3 font-mono text-xs leading-6 text-[var(--ink)] [tab-size:4]"
        data-testid="markdown-code-block"
        data-language={block.language || undefined}
      >
        <code>
          {tokens.map((token, tokenIndex) => {
            const className = SYNTAX_TOKEN_CLASS[token.kind]
            return (
              <span key={tokenIndex} className={className}>
                {token.text}
              </span>
            )
          })}
        </code>
      </pre>
    </div>
  )
}

function renderCodeBlock(block: Extract<MarkdownBlock, { kind: 'code' }>, key: number): ReactNode {
  return <MarkdownCodeBlock key={key} block={block} />
}

function renderTable(block: Extract<MarkdownBlock, { kind: 'table' }>, key: number): ReactNode {
  return (
    <div
      key={key}
      className="min-w-0 max-w-full overflow-x-auto rounded-card border border-[var(--border-soft)]"
      data-testid="markdown-table"
    >
      <table className="w-full border-collapse text-left text-sm text-[var(--ink)]">
        <thead className="bg-[var(--surface-soft)]">
          <tr className="border-b border-[var(--border)]">
            {block.header.map((cell, cellIndex) => (
              <th
                key={cellIndex}
                scope="col"
                className={`break-words px-3 py-2 font-semibold ${TEXT_ALIGN_CLASS[block.alignments[cellIndex]]}`}
              >
                {renderInline(cell, `table-${key}-head-${cellIndex}`)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {block.rows.map((row, rowIndex) => (
            <tr key={rowIndex} className="border-b border-[var(--border-soft)] last:border-b-0">
              {row.map((cell, cellIndex) => (
                <td
                  key={cellIndex}
                  className={`break-words px-3 py-2 align-top ${TEXT_ALIGN_CLASS[block.alignments[cellIndex]]}`}
                >
                  {renderInline(cell, `table-${key}-${rowIndex}-${cellIndex}`)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function renderHeading(block: Extract<MarkdownBlock, { kind: 'heading' }>, key: number): ReactNode {
  const children = renderInline(block.text, `heading-${key}`)
  const className = `break-words ${HEADING_CLASS[block.level]}`
  switch (block.level) {
    case 1:
      return <h1 key={key} className={className}>{children}</h1>
    case 2:
      return <h2 key={key} className={className}>{children}</h2>
    case 3:
      return <h3 key={key} className={className}>{children}</h3>
    case 4:
      return <h4 key={key} className={className}>{children}</h4>
    case 5:
      return <h5 key={key} className={className}>{children}</h5>
    case 6:
      return <h6 key={key} className={className}>{children}</h6>
  }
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
    <div className={`min-w-0 break-words ${className}`}>
      {blocks.map((block, index) => {
        if (block.kind === 'heading') return renderHeading(block, index)
        if (block.kind === 'hr') {
          return <hr key={index} className="my-2 border-0 border-t border-[var(--border-soft)]" />
        }
        if (block.kind === 'blockquote') {
          return (
            <blockquote
              key={index}
              className="border-l-2 border-[var(--border-strong)] pl-3.5 text-[var(--secondary)]"
            >
              <p className="whitespace-pre-wrap break-words">
                {renderInline(block.lines.join('\n'), `quote-${index}`)}
              </p>
            </blockquote>
          )
        }
        if (block.kind === 'code') return renderCodeBlock(block, index)
        if (block.kind === 'table') return renderTable(block, index)
        if (block.kind === 'math') {
          return <MathFormula key={index} node={block.node} source={block.source} display />
        }
        if (block.kind === 'list') {
          const ListTag = block.ordered ? 'ol' : 'ul'
          return (
            <ListTag
              key={index}
              className={block.ordered ? 'list-decimal space-y-1.5 pl-5' : 'list-disc space-y-1.5 pl-5'}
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
