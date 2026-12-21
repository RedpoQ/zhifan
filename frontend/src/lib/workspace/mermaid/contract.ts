/**
 * 受控 Mermaid 文本 DSL 子集契约（与后端 `mermaid_diagram_contract.py` 对应）。
 *
 * 只接受 flowchart/graph 与 sequenceDiagram 的有界子集；拒绝 directive、front matter、
 * 外部 URL、点击链接、HTML 标记、图片/字体/CSS 资源与危险配置。校验是纯函数，
 * 不触碰 DOM、不发请求；失败返回显式诊断码，供 UI 降级为文字替代。
 */

export const MERMAID_LIMITS = {
  maxSourceLength: 4000,
  maxNodes: 40,
  maxEdges: 80,
  maxDepth: 8,
  maxLabelLength: 120,
  maxOutputLength: 120000,
  maxLayoutWork: 200000,
  renderTimeoutMs: 4000,
} as const

export const MERMAID_SCHEMA_REF = 'mermaid_text_dsl_v1'

export const MERMAID_VALIDATION_CODES = [
  'invalid_source_type',
  'empty_source',
  'source_too_long',
  'control_character',
  'directive_not_allowed',
  'frontmatter_not_allowed',
  'external_url_not_allowed',
  'link_not_allowed',
  'markup_not_allowed',
  'external_resource_not_allowed',
  'dangerous_config_not_allowed',
  'unsupported_diagram_type',
  'unsupported_statement',
  'empty_diagram',
  'node_limit_exceeded',
  'edge_limit_exceeded',
  'depth_limit_exceeded',
  'label_too_long',
] as const

export const MERMAID_RENDER_CODES = [
  'render_timeout',
  'render_failed',
  'runtime_unavailable',
  'output_limit_exceeded',
  'unsafe_output',
  'aborted',
] as const

export type MermaidValidationCode = (typeof MERMAID_VALIDATION_CODES)[number]
export type MermaidRenderCode = (typeof MERMAID_RENDER_CODES)[number]
export type MermaidDiagnosticCode = MermaidValidationCode | MermaidRenderCode

export const MERMAID_DIAGNOSTIC_CODES = [
  ...MERMAID_VALIDATION_CODES,
  ...MERMAID_RENDER_CODES,
] as const

const MERMAID_DIAGNOSTIC_CODE_SET: ReadonlySet<string> = new Set(MERMAID_DIAGNOSTIC_CODES)

export function isMermaidDiagnosticCode(value: unknown): value is MermaidDiagnosticCode {
  return typeof value === 'string' && MERMAID_DIAGNOSTIC_CODE_SET.has(value)
}

export const MERMAID_DIAGNOSTIC_COPY: Record<MermaidDiagnosticCode, string> = {
  invalid_source_type: '图解内容格式不正确，暂时无法显示。',
  empty_source: '图解内容为空，暂时无法显示。',
  source_too_long: '图解内容过长，暂时无法显示。',
  control_character: '图解内容包含无法识别的字符，暂时无法显示。',
  directive_not_allowed: '图解包含不受支持的配置指令，已改为文字显示。',
  frontmatter_not_allowed: '图解包含不受支持的配置头，已改为文字显示。',
  external_url_not_allowed: '图解引用了外部链接，为安全起见已改为文字显示。',
  link_not_allowed: '图解包含点击链接语句，暂不支持，已改为文字显示。',
  markup_not_allowed: '图解包含网页标记或脚本，为安全起见已改为文字显示。',
  external_resource_not_allowed: '图解引用了外部资源，为安全起见已改为文字显示。',
  dangerous_config_not_allowed: '图解包含不受支持的安全配置，已改为文字显示。',
  unsupported_diagram_type: '暂不支持这种图解类型，已改为文字显示。',
  unsupported_statement: '图解包含暂不支持的语句，已改为文字显示。',
  empty_diagram: '图解没有可显示的内容，已保留文字。',
  node_limit_exceeded: '图解节点过多，已改为文字显示。',
  edge_limit_exceeded: '图解连线过多，已改为文字显示。',
  depth_limit_exceeded: '图解嵌套层级过深，已改为文字显示。',
  label_too_long: '图解中的文字标签过长，已改为文字显示。',
  render_timeout: '图解渲染超时，已保留文字内容。',
  render_failed: '图解渲染失败，已保留文字内容。',
  runtime_unavailable: '当前环境无法显示图解，已保留文字内容。',
  output_limit_exceeded: '图解生成结果过大，已改为文字显示。',
  unsafe_output: '图解生成结果未通过安全检查，已改为文字显示。',
  aborted: '图解渲染已取消，已保留文字内容。',
}

export function mermaidDiagnosticCopy(code: MermaidDiagnosticCode): string {
  return MERMAID_DIAGNOSTIC_COPY[code]
}

export type MermaidDiagnostic = {
  code: MermaidDiagnosticCode
  message: string
}

export type MermaidValidationOk = {
  ok: true
  source: string
  diagramType: 'flowchart' | 'sequence'
  nodeCount: number
  edgeCount: number
  textAlternative: string
}

export type MermaidValidationFailure = {
  ok: false
  diagnostic: MermaidDiagnostic
}

export type MermaidValidationResult = MermaidValidationOk | MermaidValidationFailure

const FLOW_HEADER_RE = /^(?:flowchart|graph)\s+(?:TD|TB|LR|RL|BT)$/
const FLOW_EDGE_RE = /<-->|-->|---|-\.->|==>|--o|--x|~~~/g
const FLOW_LABEL_RE = /\[([^[\]]*)\]|\(([^()]*)\)|\{([^{}]*)\}|\|([^|]*)\|/g
const FLOW_ID_RE = /^[A-Za-z_][A-Za-z0-9_]{0,79}$/
const SEQUENCE_HEADER = 'sequenceDiagram'
const SEQUENCE_PARTICIPANT_RE =
  /^(?:participant|actor)\s+([A-Za-z_][A-Za-z0-9_]{0,79})(?:\s+as\s+(.+))?$/
const SEQUENCE_MESSAGE_RE =
  /^([A-Za-z_][A-Za-z0-9_]{0,79})\s*(->>|-->>|->|-->|-x|--x)\s*([A-Za-z_][A-Za-z0-9_]{0,79})\s*:\s*(.+)$/
const SEQUENCE_NOTE_RE =
  /^Note\s+(?:over|left of|right of)\s+([A-Za-z_][A-Za-z0-9_]{0,79})(?:\s*,\s*([A-Za-z_][A-Za-z0-9_]{0,79}))?\s*:\s*(.+)$/
const SEQUENCE_OPEN_RE = /^(loop|alt|opt|par|critical|break|rect)\b.*$/
const SEQUENCE_BRANCH_RE = /^(else|and|option)\b.*$/
const SEQUENCE_BRANCH_OWNER: Record<string, string> = {
  else: 'alt',
  and: 'par',
  option: 'critical',
}
const FLOW_LABEL_UNQUOTED_FORBIDDEN_RE = /[|"(){}[\]]/
const DIRECTIVE_RE = /%%\s*\{|\}%%/
const FRONTMATTER_RE = /^\s*---(?:\r?\n|$)/
const URL_RE = /\b(?:https?|ftp|file|mailto|javascript|vbscript|data):(?:\/\/)?/i
const NETWORK_PATH_RE = /(?<![A-Za-z0-9:])\/\/(?!>)/
const CLICK_OR_LINK_RE = /\b(?:click|href|linkStyle|link)\b/i
const MARKUP_RE = /<\s*[A-Za-z/!]/
const EVENT_HANDLER_RE = /\bon[a-z]+\s*=/i
const CSS_RESOURCE_RE = /(?:@import|@font-face|url\s*\(|expression\s*\()/i
const DANGEROUS_CONFIG_RE = /\b(?:securityLevel|htmlLabels|themeCSS|fontFamily|secure)\s*:/i
const FORBIDDEN_SVG_RE =
  /<\s*\/?\s*(?:script|foreignobject|iframe|object|embed|img|image|a\b|link|style)|href\s*=|xlink:href\s*=|src\s*=|\bon[a-z]+\s*=|@import|@font-face|javascript:|vbscript:|file:|mailto:/i

function fail(code: MermaidDiagnosticCode, message: string): MermaidValidationFailure {
  return { ok: false, diagnostic: { code, message } }
}

export function mermaidTextAlternative(source: unknown): string {
  if (typeof source !== 'string') return ''
  const trimmed = source.trim()
  return trimmed.length > MERMAID_LIMITS.maxSourceLength
    ? trimmed.slice(0, MERMAID_LIMITS.maxSourceLength)
    : trimmed
}

export function normalizeMermaidSource(source: string): string {
  const normalized = source.replaceAll('\r\n', '\n').replaceAll('\r', '\n')
  const lines = normalized.split('\n').map((line) => line.trimEnd())
  while (lines.length > 0 && lines[0].trim() === '') lines.shift()
  while (lines.length > 0 && lines[lines.length - 1].trim() === '') lines.pop()
  return `${lines.join('\n')}\n`
}

function checkLabel(label: string): MermaidValidationFailure | null {
  const cleaned = label.trim().replace(/^"+|"+$/g, '')
  if (cleaned.length > MERMAID_LIMITS.maxLabelLength) {
    return fail('label_too_long', `Mermaid label exceeds ${MERMAID_LIMITS.maxLabelLength} characters`)
  }
  return null
}

function checkFlowchartLabel(label: string): MermaidValidationFailure | null {
  const lengthFailure = checkLabel(label)
  if (lengthFailure) return lengthFailure
  if (label === '') {
    return fail('unsupported_statement', 'flowchart label must not be empty')
  }
  const trimmed = label.trim()
  if (trimmed.length >= 2 && trimmed.startsWith('"') && trimmed.endsWith('"')) {
    const inner = trimmed.slice(1, -1)
    if (inner === '' || inner.includes('"')) {
      return fail('unsupported_statement', 'quoted flowchart label is empty or contains a quote')
    }
    return null
  }
  if (trimmed.includes('"')) {
    return fail('unsupported_statement', 'flowchart label contains an unquoted quote')
  }
  if (FLOW_LABEL_UNQUOTED_FORBIDDEN_RE.test(label)) {
    return fail('unsupported_statement', 'flowchart label contains unquoted special characters')
  }
  return null
}

function flowchartLabels(statement: string): string[] {
  const labels: string[] = []
  for (const match of statement.matchAll(FLOW_LABEL_RE)) {
    const group = match.slice(1).find((value) => value !== undefined)
    if (group !== undefined) labels.push(group)
  }
  return labels
}

function stripFlowchartLabels(statement: string): string {
  let text = statement
  let previous = ''
  while (text !== previous) {
    previous = text
    text = text.replace(/\[[^[\]]*\]/g, '')
    text = text.replace(/\([^()]*\)/g, '')
    text = text.replace(/\{[^{}]*\}/g, '')
  }
  return text.replace(/\|[^|]*\|/g, '')
}

function validateFlowchartLines(lines: string[]): MermaidValidationOk | MermaidValidationFailure {
  if (!FLOW_HEADER_RE.test(lines[0] ?? '')) {
    return fail('unsupported_statement', 'flowchart header must be flowchart/graph with a valid direction')
  }
  const nodes = new Set<string>()
  let edges = 0
  for (const line of lines.slice(1)) {
    for (const statement of line.split(';')) {
      const stripped = statement.trim()
      if (stripped === '' || stripped.startsWith('%%')) continue
      const firstToken = stripped.split(/[\s[({<]/, 1)[0]
      if (
        ['subgraph', 'end', 'classDef', 'class', 'style', 'click', 'linkStyle'].includes(firstToken)
      ) {
        return fail('unsupported_statement', `statement '${firstToken}' is outside the controlled subset`)
      }
      for (const label of flowchartLabels(stripped)) {
        const labelFailure = checkFlowchartLabel(label)
        if (labelFailure) return labelFailure
      }
      const content = stripFlowchartLabels(stripped)
      if (content.trim() === '') {
        return fail('unsupported_statement', 'empty flowchart statement')
      }
      edges += [...content.matchAll(FLOW_EDGE_RE)].length
      const parts = content.split(FLOW_EDGE_RE)
      for (const part of parts) {
        for (const endpoint of part.split('&')) {
          const candidate = endpoint.trim()
          if (candidate === '') {
            return fail('unsupported_statement', 'flowchart statement has an empty node reference')
          }
          if (!FLOW_ID_RE.test(candidate)) {
            return fail('unsupported_statement', `flowchart node reference '${candidate.slice(0, 80)}' is invalid`)
          }
          nodes.add(candidate)
        }
      }
    }
  }
  if (nodes.size === 0) return fail('empty_diagram', 'flowchart must declare at least one node')
  if (nodes.size > MERMAID_LIMITS.maxNodes) {
    return fail('node_limit_exceeded', `diagram has ${nodes.size} nodes, over limit ${MERMAID_LIMITS.maxNodes}`)
  }
  if (edges > MERMAID_LIMITS.maxEdges) {
    return fail('edge_limit_exceeded', `diagram has ${edges} edges, over limit ${MERMAID_LIMITS.maxEdges}`)
  }
  return {
    ok: true,
    source: '',
    diagramType: 'flowchart',
    nodeCount: nodes.size,
    edgeCount: edges,
    textAlternative: '',
  }
}

function validateSequenceLines(lines: string[]): MermaidValidationOk | MermaidValidationFailure {
  if ((lines[0] ?? '') !== SEQUENCE_HEADER) {
    return fail('unsupported_statement', 'sequence header must be sequenceDiagram')
  }
  const nodes = new Set<string>()
  let edges = 0
  const blocks: string[] = []
  for (const line of lines.slice(1)) {
    const stripped = line.trim()
    if (stripped === '' || stripped.startsWith('%%')) continue
    const participant = SEQUENCE_PARTICIPANT_RE.exec(stripped)
    if (participant) {
      nodes.add(participant[1])
      if (participant[2] !== undefined) {
        const labelFailure = checkLabel(participant[2])
        if (labelFailure) return labelFailure
      }
      continue
    }
    const message = SEQUENCE_MESSAGE_RE.exec(stripped)
    if (message) {
      nodes.add(message[1])
      nodes.add(message[3])
      const labelFailure = checkLabel(message[4])
      if (labelFailure) return labelFailure
      edges += 1
      continue
    }
    const note = SEQUENCE_NOTE_RE.exec(stripped)
    if (note) {
      nodes.add(note[1])
      if (note[2] !== undefined) nodes.add(note[2])
      const labelFailure = checkLabel(note[3])
      if (labelFailure) return labelFailure
      continue
    }
    const opening = SEQUENCE_OPEN_RE.exec(stripped)
    if (opening) {
      blocks.push(opening[1])
      if (blocks.length > MERMAID_LIMITS.maxDepth) {
        return fail('depth_limit_exceeded', `diagram nesting exceeds limit ${MERMAID_LIMITS.maxDepth}`)
      }
      continue
    }
    const branch = SEQUENCE_BRANCH_RE.exec(stripped)
    if (branch) {
      if (blocks.length === 0) return fail('unsupported_statement', 'branch without opening block')
      const keyword = branch[1]
      if (blocks[blocks.length - 1] !== SEQUENCE_BRANCH_OWNER[keyword]) {
        return fail(
          'unsupported_statement',
          `'${keyword}' does not match opening block '${blocks[blocks.length - 1]}'`,
        )
      }
      continue
    }
    if (stripped === 'end') {
      if (blocks.length === 0) return fail('unsupported_statement', 'end without opening block')
      blocks.pop()
      continue
    }
    return fail('unsupported_statement', `sequence statement is outside the controlled subset: ${stripped.slice(0, 80)}`)
  }
  if (blocks.length !== 0) return fail('unsupported_statement', 'unclosed sequence block')
  if (nodes.size === 0) {
    return fail('empty_diagram', 'sequence diagram must declare a participant or message')
  }
  if (nodes.size > MERMAID_LIMITS.maxNodes) {
    return fail('node_limit_exceeded', `diagram has ${nodes.size} participants, over limit ${MERMAID_LIMITS.maxNodes}`)
  }
  if (edges > MERMAID_LIMITS.maxEdges) {
    return fail('edge_limit_exceeded', `diagram has ${edges} messages, over limit ${MERMAID_LIMITS.maxEdges}`)
  }
  return {
    ok: true,
    source: '',
    diagramType: 'sequence',
    nodeCount: nodes.size,
    edgeCount: edges,
    textAlternative: '',
  }
}

export function validateMermaidSource(source: unknown): MermaidValidationResult {
  if (typeof source !== 'string') {
    return fail('invalid_source_type', 'Mermaid source must be a string')
  }
  if (source.trim() === '') return fail('empty_source', 'Mermaid source must not be empty')
  if (source.length > MERMAID_LIMITS.maxSourceLength) {
    return fail('source_too_long', `Mermaid source exceeds ${MERMAID_LIMITS.maxSourceLength} characters`)
  }
  for (const char of source) {
    const code = char.codePointAt(0) ?? 0
    if (code < 32 && char !== '\n' && char !== '\r' && char !== '\t') {
      return fail('control_character', 'Mermaid source contains a control character')
    }
  }
  if (DIRECTIVE_RE.test(source)) {
    return fail('directive_not_allowed', 'Mermaid init/config directives are not allowed')
  }
  if (FRONTMATTER_RE.test(source)) {
    return fail('frontmatter_not_allowed', 'Mermaid front matter configuration is not allowed')
  }
  const dangerous: [RegExp, MermaidDiagnosticCode, string][] = [
    [URL_RE, 'external_url_not_allowed', 'external URLs and schemes are not allowed'],
    [NETWORK_PATH_RE, 'external_url_not_allowed', 'network paths are not allowed'],
    [CLICK_OR_LINK_RE, 'link_not_allowed', 'click/link statements and links are not allowed'],
    [MARKUP_RE, 'markup_not_allowed', 'HTML/XML-like markup is not allowed'],
    [EVENT_HANDLER_RE, 'markup_not_allowed', 'event handler attributes are not allowed'],
    [CSS_RESOURCE_RE, 'external_resource_not_allowed', 'CSS resources and fonts are not allowed'],
    [DANGEROUS_CONFIG_RE, 'dangerous_config_not_allowed', 'configuration overrides are not allowed'],
  ]
  for (const [pattern, code, message] of dangerous) {
    if (pattern.test(source)) return fail(code, message)
  }
  const canonical = normalizeMermaidSource(source)
  if (canonical.length > MERMAID_LIMITS.maxSourceLength) {
    return fail('source_too_long', `Mermaid source exceeds ${MERMAID_LIMITS.maxSourceLength} characters`)
  }
  const contentLines = canonical
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => line !== '' && !line.startsWith('%%'))
  if (contentLines.length === 0) return fail('empty_source', 'Mermaid source must not be empty')
  const header = contentLines[0]
  let outcome: MermaidValidationOk | MermaidValidationFailure
  if (header === SEQUENCE_HEADER) {
    outcome = validateSequenceLines(contentLines)
  } else if (header.startsWith('flowchart') || header.startsWith('graph')) {
    outcome = validateFlowchartLines(contentLines)
  } else {
    return fail('unsupported_diagram_type', 'only flowchart and sequenceDiagram sources are supported')
  }
  if (!outcome.ok) return outcome
  return {
    ...outcome,
    source: canonical,
    textAlternative: canonical.trim(),
  }
}

export function assertSafeMermaidSvg(svg: unknown): MermaidDiagnostic | null {
  if (typeof svg !== 'string' || svg.trim() === '') {
    return { code: 'unsafe_output', message: 'rendered SVG is empty' }
  }
  if (svg.length > MERMAID_LIMITS.maxOutputLength) {
    return {
      code: 'output_limit_exceeded',
      message: `rendered SVG exceeds ${MERMAID_LIMITS.maxOutputLength} characters`,
    }
  }
  if (FORBIDDEN_SVG_RE.test(svg)) {
    return { code: 'unsafe_output', message: 'rendered SVG contains a forbidden element or resource' }
  }
  const withoutNamespace = svg.replaceAll('http://www.w3.org/2000/svg', '')
  if (/\bhttps?:\/\//i.test(withoutNamespace) || /(?:^|[^:])\/\//.test(withoutNamespace)) {
    return { code: 'unsafe_output', message: 'rendered SVG references an external URL' }
  }
  if (/url\(\s*['"]?(?!#)/i.test(svg)) {
    return { code: 'unsafe_output', message: 'rendered SVG references a non-local URL' }
  }
  return null
}

export function failValidation(
  diagnostic: MermaidDiagnostic,
  source: unknown,
): { ok: false; diagnostic: MermaidDiagnostic & { textAlternative: string } } {
  return { ok: false, diagnostic: { ...diagnostic, textAlternative: mermaidTextAlternative(source) } }
}
