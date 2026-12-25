/**
 * 本地数学公式解析模型：仅接受可读的安全子集（分数、根号、上下标、希腊字母、
 * 常用运算符、定界符与文本），不执行 LaTeX、宏、环境或任意代码；解析结果供
 * 本地 KaTeX 排版与导出页静态语义 HTML 共用。
 *
 * 任何无法确认安全的输入（未闭合分组、未知命令、缺失参数、不支持的环境）
 * 都让 `parseMathFormula` 返回 `null`，由正文渲染把原始 `$…$` / `$$…$$` 文本
 * 原样交还给读者；解析与渲染不产生网络请求。
 */

export type MathSpaceWidth = 'thin' | 'normal' | 'quad'

export type MathNode =
  | { kind: 'row'; children: MathNode[] }
  | { kind: 'identifier'; text: string }
  | { kind: 'number'; text: string }
  | { kind: 'upright'; text: string }
  | { kind: 'symbol'; text: string }
  | { kind: 'space'; width: MathSpaceWidth }
  | { kind: 'line-break' }
  | { kind: 'frac'; numerator: MathNode; denominator: MathNode }
  | { kind: 'sqrt'; index: MathNode | null; radicand: MathNode }
  | { kind: 'script'; base: MathNode; sup: MathNode | null; sub: MathNode | null }
  | { kind: 'delimited'; open: string; close: string; body: MathNode }
  | { kind: 'bold'; body: MathNode }

type MathStop = 'eof' | 'brace' | 'right' | 'bracket'

const ASCII_LETTER = /[A-Za-z]/
const GREEK_CHAR = /[\u0391-\u03A9\u03B1-\u03C9]/
const DIGIT = /[0-9]/
const MAX_MATH_NESTING = 64
const ASCII_SYMBOLS = new Set([
  '+', '-', '=', '<', '>', '(', ')', '[', ']', '|', ',', '.', ';', ':', '!', '?', '/', '*', '~', '%', '#',
])

const GREEK_LETTER_NAMES: ReadonlyMap<string, string> = new Map([
  ['alpha', 'α'],
  ['beta', 'β'],
  ['gamma', 'γ'],
  ['delta', 'δ'],
  ['epsilon', 'ε'],
  ['varepsilon', 'ε'],
  ['zeta', 'ζ'],
  ['eta', 'η'],
  ['theta', 'θ'],
  ['vartheta', 'θ'],
  ['iota', 'ι'],
  ['kappa', 'κ'],
  ['lambda', 'λ'],
  ['mu', 'μ'],
  ['nu', 'ν'],
  ['xi', 'ξ'],
  ['omicron', 'ο'],
  ['pi', 'π'],
  ['varpi', 'π'],
  ['rho', 'ρ'],
  ['varrho', 'ρ'],
  ['sigma', 'σ'],
  ['varsigma', 'ς'],
  ['tau', 'τ'],
  ['upsilon', 'υ'],
  ['phi', 'φ'],
  ['varphi', 'φ'],
  ['chi', 'χ'],
  ['psi', 'ψ'],
  ['omega', 'ω'],
  ['Gamma', 'Γ'],
  ['Delta', 'Δ'],
  ['Theta', 'Θ'],
  ['Lambda', 'Λ'],
  ['Xi', 'Ξ'],
  ['Pi', 'Π'],
  ['Sigma', 'Σ'],
  ['Upsilon', 'Υ'],
  ['Phi', 'Φ'],
  ['Psi', 'Ψ'],
  ['Omega', 'Ω'],
])

const MATH_SYMBOL_COMMANDS: ReadonlyMap<string, string> = new Map([
  ['times', '×'],
  ['cdot', '·'],
  ['div', '÷'],
  ['pm', '±'],
  ['mp', '∓'],
  ['ast', '∗'],
  ['star', '⋆'],
  ['circ', '∘'],
  ['bullet', '∙'],
  ['le', '≤'],
  ['leq', '≤'],
  ['ge', '≥'],
  ['geq', '≥'],
  ['ne', '≠'],
  ['neq', '≠'],
  ['approx', '≈'],
  ['equiv', '≡'],
  ['sim', '∼'],
  ['simeq', '≃'],
  ['propto', '∝'],
  ['ll', '≪'],
  ['gg', '≫'],
  ['in', '∈'],
  ['notin', '∉'],
  ['subset', '⊂'],
  ['subseteq', '⊆'],
  ['supset', '⊃'],
  ['supseteq', '⊇'],
  ['cup', '∪'],
  ['cap', '∩'],
  ['emptyset', '∅'],
  ['varnothing', '∅'],
  ['to', '→'],
  ['rightarrow', '→'],
  ['leftarrow', '←'],
  ['leftrightarrow', '↔'],
  ['Rightarrow', '⇒'],
  ['Leftarrow', '⇐'],
  ['Leftrightarrow', '⇔'],
  ['mapsto', '↦'],
  ['uparrow', '↑'],
  ['downarrow', '↓'],
  ['infty', '∞'],
  ['partial', '∂'],
  ['nabla', '∇'],
  ['sum', '∑'],
  ['prod', '∏'],
  ['int', '∫'],
  ['iint', '∬'],
  ['oint', '∮'],
  ['angle', '∠'],
  ['perp', '⊥'],
  ['parallel', '∥'],
  ['degree', '°'],
  ['prime', '′'],
  ['ldots', '…'],
  ['cdots', '⋯'],
  ['dots', '…'],
  ['forall', '∀'],
  ['exists', '∃'],
  ['neg', '¬'],
  ['land', '∧'],
  ['lor', '∨'],
  ['oplus', '⊕'],
  ['otimes', '⊗'],
  ['bmod', 'mod'],
])

const UPRIGHT_COMMANDS = new Set([
  'sin', 'cos', 'tan', 'cot', 'sec', 'csc', 'arcsin', 'arccos', 'arctan',
  'sinh', 'cosh', 'tanh', 'log', 'ln', 'lg', 'exp', 'lim', 'max', 'min',
  'sup', 'inf', 'det', 'gcd', 'mod', 'arg', 'deg', 'dim', 'ker', 'hom',
])

const IGNORED_COMMANDS = new Set([
  'displaystyle', 'textstyle', 'scriptstyle', 'scriptscriptstyle',
  'limits', 'nolimits', 'big', 'Big', 'bigg', 'Bigg', 'bigl', 'bigr',
  'Bigl', 'Bigr', 'biggl', 'biggr',
])

const DELIMITER_COMMANDS: ReadonlyMap<string, string> = new Map([
  ['lvert', '|'],
  ['rvert', '|'],
  ['vert', '|'],
  ['Vert', '‖'],
  ['langle', '⟨'],
  ['rangle', '⟩'],
  ['lfloor', '⌊'],
  ['rfloor', '⌋'],
  ['lceil', '⌈'],
  ['rceil', '⌉'],
  ['lbrace', '{'],
  ['rbrace', '}'],
])

const DOUBLE_STRUCK: ReadonlyMap<string, string> = new Map([
  ['A', '𝔸'], ['B', '𝔹'], ['C', 'ℂ'], ['D', '𝔻'], ['E', '𝔼'], ['F', '𝔽'],
  ['G', '𝔾'], ['H', 'ℍ'], ['I', '𝕀'], ['J', '𝕁'], ['K', '𝕂'], ['L', '𝕃'],
  ['M', '𝕄'], ['N', 'ℕ'], ['O', '𝕆'], ['P', 'ℙ'], ['Q', 'ℚ'], ['R', 'ℝ'],
  ['S', '𝕊'], ['T', '𝕋'], ['U', '𝕌'], ['V', '𝕍'], ['W', '𝕎'], ['X', '𝕏'],
  ['Y', '𝕐'], ['Z', 'ℤ'],
  ['a', '𝕒'], ['b', '𝕓'], ['c', '𝕔'], ['d', '𝕕'], ['e', '𝕖'], ['f', '𝕗'],
  ['g', '𝕘'], ['h', '𝕙'], ['i', '𝕚'], ['j', '𝕛'], ['k', '𝕜'], ['l', '𝕝'],
  ['m', '𝕞'], ['n', '𝕟'], ['o', '𝕠'], ['p', '𝕡'], ['q', '𝕢'], ['r', '𝕣'],
  ['s', '𝕤'], ['t', '𝕥'], ['u', '𝕦'], ['v', '𝕧'], ['w', '𝕨'], ['x', '𝕩'],
  ['y', '𝕪'], ['z', '𝕫'],
])

function row(children: MathNode[]): MathNode {
  return { kind: 'row', children }
}

function toUpright(node: MathNode): MathNode {
  switch (node.kind) {
    case 'row':
      return row(node.children.map(toUpright))
    case 'identifier':
      return { kind: 'upright', text: node.text }
    case 'number':
    case 'upright':
    case 'symbol':
    case 'space':
    case 'line-break':
      return node
    default:
      throw new Error('unsupported command inside mathrm')
  }
}

function toDoubleStruck(node: MathNode): MathNode {
  switch (node.kind) {
    case 'row':
      return row(node.children.map(toDoubleStruck))
    case 'identifier':
    case 'upright': {
      let output = ''
      for (const char of node.text) {
        const mapped = DOUBLE_STRUCK.get(char)
        if (!mapped) throw new Error('unsupported character inside mathbb')
        output += mapped
      }
      return { kind: 'upright', text: output }
    }
    case 'number':
      return node
    default:
      throw new Error('unsupported command inside mathbb')
  }
}

class MathParser {
  private readonly source: string
  private position = 0
  private nesting = 0

  constructor(source: string) {
    this.source = source
  }

  parse(): MathNode {
    const node = this.parseRow('eof')
    if (this.position < this.source.length) throw new Error('trailing math input')
    return node
  }

  private nestedRow(stop: MathStop): MathNode {
    this.nesting += 1
    if (this.nesting > MAX_MATH_NESTING) throw new Error('math nesting too deep')
    try {
      return this.parseRow(stop)
    } finally {
      this.nesting -= 1
    }
  }

  private atEnd(): boolean {
    return this.position >= this.source.length
  }

  private skipSpaces(): void {
    while (!this.atEnd()) {
      const char = this.source[this.position]
      if (char !== ' ' && char !== '\t' && char !== '\n' && char !== '\r') break
      this.position += 1
    }
  }

  private readCommandName(): string | null {
    if (this.source[this.position] !== '\\') return null
    let end = this.position + 1
    const start = end
    while (end < this.source.length && ASCII_LETTER.test(this.source[end])) end += 1
    if (end === start) return null
    return this.source.slice(start, end)
  }

  private parseRow(stop: MathStop): MathNode {
    const children: MathNode[] = []
    while (true) {
      this.skipSpaces()
      if (this.atEnd()) {
        if (stop === 'eof') return row(children)
        throw new Error('unexpected end of math')
      }
      const char = this.source[this.position]
      if (char === '}') {
        if (stop === 'brace') return row(children)
        throw new Error('unexpected closing brace')
      }
      if (char === ']' && stop === 'bracket') return row(children)
      const commandName = this.readCommandName()
      if (commandName === 'right') {
        if (stop === 'right') return row(children)
        throw new Error('unexpected \\right')
      }
      if (char === '&') throw new Error('alignment tabs are not supported')
      if (char === '^' || char === '_') {
        children.push(this.parseScripts(row([])))
        continue
      }
      const atom = this.parseAtom()
      children.push(this.parseScripts(atom))
    }
  }

  private parseScripts(base: MathNode): MathNode {
    let sup: MathNode | null = null
    let sub: MathNode | null = null
    while (true) {
      const savedPosition = this.position
      this.skipSpaces()
      const marker = this.source[this.position]
      if (marker !== '^' && marker !== '_') {
        this.position = savedPosition
        break
      }
      this.position += 1
      this.skipSpaces()
      const argument = this.parseScriptArgument()
      if (marker === '^') {
        if (sup) throw new Error('duplicate superscript')
        sup = argument
      } else {
        if (sub) throw new Error('duplicate subscript')
        sub = argument
      }
    }
    if (!sup && !sub) return base
    return { kind: 'script', base, sup, sub }
  }

  private parseScriptArgument(): MathNode {
    if (this.atEnd()) throw new Error('missing script argument')
    const char = this.source[this.position]
    if (char === '}' || char === ']' || char === '&' || char === '^' || char === '_') {
      throw new Error('missing script argument')
    }
    if (char === '{') {
      const body = this.parseArgument()
      return body
    }
    if (char === '\\') return this.parseCommand()
    return this.parseSingleScriptCharacter()
  }

  private parseSingleScriptCharacter(): MathNode {
    const char = this.source[this.position]
    if (char === undefined) throw new Error('missing script argument')
    this.position += 1
    if (DIGIT.test(char)) return { kind: 'number', text: char }
    if (ASCII_LETTER.test(char) || GREEK_CHAR.test(char)) return { kind: 'identifier', text: char }
    return this.parseSymbolCharacter(char)
  }

  private parseSymbolCharacter(char: string): MathNode {
    if (char === "'") return { kind: 'symbol', text: '′' }
    if (char === '-') return { kind: 'symbol', text: '−' }
    if (ASCII_SYMBOLS.has(char)) return { kind: 'symbol', text: char }
    return { kind: 'upright', text: char }
  }

  private parseArgument(): MathNode {
    this.skipSpaces()
    if (this.atEnd()) throw new Error('missing argument')
    const char = this.source[this.position]
    if (char === '{') {
      this.position += 1
      const body = this.nestedRow('brace')
      if (this.source[this.position] !== '}') throw new Error('missing closing brace')
      this.position += 1
      return body
    }
    if (char === '}' || char === ']' || char === '&') throw new Error('missing argument')
    if (char === '^' || char === '_') throw new Error('missing argument')
    if (char === '\\') return this.parseCommand()
    return this.parseCharacterAtom()
  }

  private parseAtom(): MathNode {
    this.skipSpaces()
    if (this.atEnd()) throw new Error('missing atom')
    const char = this.source[this.position]
    if (char === '{') {
      const body = this.parseArgument()
      return body
    }
    if (char === '}') throw new Error('unexpected closing brace')
    if (char === '&') throw new Error('alignment tabs are not supported')
    if (char === '\\') return this.parseCommand()
    return this.parseCharacterAtom()
  }

  private parseCharacterAtom(): MathNode {
    const char = this.source[this.position]
    if (char === undefined) throw new Error('missing atom')
    if (DIGIT.test(char) || (char === '.' && this.isDigitAt(this.position + 1))) {
      let end = this.position + 1
      while (end < this.source.length && DIGIT.test(this.source[end])) end += 1
      if (this.source[end] === '.' && this.isDigitAt(end + 1)) {
        end += 1
        while (end < this.source.length && DIGIT.test(this.source[end])) end += 1
      }
      const text = this.source.slice(this.position, end)
      this.position = end
      return { kind: 'number', text }
    }
    if (ASCII_LETTER.test(char)) {
      let end = this.position + 1
      while (end < this.source.length && ASCII_LETTER.test(this.source[end])) end += 1
      const text = this.source.slice(this.position, end)
      this.position = end
      return { kind: 'identifier', text }
    }
    if (GREEK_CHAR.test(char)) {
      this.position += 1
      return { kind: 'identifier', text: char }
    }
    this.position += 1
    return this.parseSymbolCharacter(char)
  }

  private isDigitAt(index: number): boolean {
    if (index >= this.source.length) return false
    return DIGIT.test(this.source[index])
  }

  private parseCommand(): MathNode {
    this.position += 1
    if (this.atEnd()) throw new Error('missing command name')
    const char = this.source[this.position]
    if (ASCII_LETTER.test(char)) {
      const start = this.position
      while (this.position < this.source.length && ASCII_LETTER.test(this.source[this.position])) {
        this.position += 1
      }
      return this.parseNamedCommand(this.source.slice(start, this.position))
    }
    this.position += 1
    return this.parseEscapedSymbol(char)
  }

  private parseEscapedSymbol(char: string): MathNode {
    if (char === '\\') return { kind: 'line-break' }
    if (char === ',') return { kind: 'space', width: 'thin' }
    if (char === ';' || char === ':' || char === '!' || char === ' ') {
      return { kind: 'space', width: 'normal' }
    }
    if (char === '{' || char === '}' || char === '%' || char === '$' || char === '#' || char === '&' || char === '_') {
      return { kind: 'upright', text: char }
    }
    if (char === '|') return { kind: 'upright', text: '‖' }
    throw new Error('unsupported escaped symbol')
  }

  private parseNamedCommand(name: string): MathNode {
    if (name === 'frac' || name === 'dfrac' || name === 'tfrac' || name === 'cfrac') {
      const numerator = this.parseArgument()
      const denominator = this.parseArgument()
      return { kind: 'frac', numerator, denominator }
    }
    if (name === 'sqrt') {
      this.skipSpaces()
      let index: MathNode | null = null
      if (this.source[this.position] === '[') {
        this.position += 1
        index = this.nestedRow('bracket')
        if (this.source[this.position] !== ']') throw new Error('missing closing bracket')
        this.position += 1
      }
      const radicand = this.parseArgument()
      return { kind: 'sqrt', index, radicand }
    }
    if (name === 'left') {
      const open = this.parseDelimiter()
      const body = this.nestedRow('right')
      const closing = this.readCommandName()
      if (closing !== 'right') throw new Error('missing \\right')
      this.position += '\\right'.length
      const close = this.parseDelimiter()
      return { kind: 'delimited', open, close, body }
    }
    if (name === 'text' || name === 'textrm' || name === 'operatorname') {
      return { kind: 'upright', text: this.parseRawTextArgument() }
    }
    if (name === 'textbf') {
      return { kind: 'bold', body: { kind: 'upright', text: this.parseRawTextArgument() } }
    }
    if (name === 'mathrm') return toUpright(this.parseArgument())
    if (name === 'mathit') return this.parseArgument()
    if (name === 'mathbf') return { kind: 'bold', body: this.parseArgument() }
    if (name === 'mathbb') return toDoubleStruck(this.parseArgument())
    if (name === 'quad') return { kind: 'space', width: 'quad' }
    if (name === 'qquad') return { kind: 'space', width: 'quad' }
    if (IGNORED_COMMANDS.has(name)) return row([])
    const greek = GREEK_LETTER_NAMES.get(name)
    if (greek) {
      const isUppercase = name[0] === name[0].toUpperCase()
      return isUppercase ? { kind: 'upright', text: greek } : { kind: 'identifier', text: greek }
    }
    const symbol = MATH_SYMBOL_COMMANDS.get(name)
    if (symbol) return { kind: 'symbol', text: symbol }
    if (UPRIGHT_COMMANDS.has(name)) return { kind: 'upright', text: name }
    throw new Error('unsupported math command')
  }

  private parseRawTextArgument(): string {
    this.skipSpaces()
    if (this.source[this.position] !== '{') throw new Error('expected text argument')
    this.position += 1
    let depth = 1
    let result = ''
    while (!this.atEnd()) {
      const char = this.source[this.position]
      if (char === '\\') {
        const next = this.source[this.position + 1]
        if (next === undefined) throw new Error('unterminated escape')
        if ('{}%$#&_'.includes(next)) {
          result += next
          this.position += 2
          continue
        }
        result += char + next
        this.position += 2
        continue
      }
      if (char === '{') {
        depth += 1
        result += char
        this.position += 1
        continue
      }
      if (char === '}') {
        depth -= 1
        this.position += 1
        if (depth === 0) return result
        result += char
        continue
      }
      result += char
      this.position += 1
    }
    throw new Error('unterminated text argument')
  }

  private parseDelimiter(): string {
    this.skipSpaces()
    if (this.atEnd()) throw new Error('missing delimiter')
    const char = this.source[this.position]
    if (char === '.') {
      this.position += 1
      return ''
    }
    if (char === '\\') {
      const next = this.source[this.position + 1]
      if (next === '{' || next === '}' || next === '|') {
        this.position += 2
        return next === '|' ? '‖' : next
      }
      const name = this.readCommandName()
      if (!name) throw new Error('missing delimiter')
      const delimiter = DELIMITER_COMMANDS.get(name)
      if (delimiter === undefined) throw new Error('unsupported delimiter')
      this.position += 1 + name.length
      return delimiter
    }
    if ('{}|()[]<>'.includes(char)) {
      this.position += 1
      return char
    }
    throw new Error('unsupported delimiter')
  }
}

export function parseMathFormula(source: string): MathNode | null {
  if (!source.trim()) return null
  try {
    const node = new MathParser(source).parse()
    if (node.kind === 'row' && node.children.length === 0) return null
    return node
  } catch {
    return null
  }
}

const MATH_BLOCK_DELIMITERS: readonly { open: string; close: string }[] = [
  { open: '$$', close: '$$' },
  { open: '\\[', close: '\\]' },
]

export interface MathBlockMatch {
  lines: string[]
  source: string
  node: MathNode | null
  nextIndex: number
}

export function mathBlockAt(lines: string[], index: number): MathBlockMatch | null {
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

export type InlineMathMatch =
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

export function readInlineMath(text: string, index: number): InlineMathMatch | null {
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
