/**
 * Controlled offline Vega-Lite rendering with the CSP-compatible Vega interpreter.
 *
 * The backend contract `vega_lite_contract.validate_vega_lite_spec` is the
 * authoritative schema and resource-bound validator. This module repeats the
 * minimal runtime guard so a direct caller cannot reach Vega with external
 * references, oversized inputs or forbidden keys, always installs a loader that
 * rejects every load, and never throws into the host: any failure returns an
 * explicit text fallback.
 */

import { compile, type TopLevelSpec } from 'vega-lite'
import * as vega from 'vega'
import { expressionInterpreter } from 'vega-interpreter'

export const VEGA_LITE_LIMITS = {
  maxSpecBytes: 32768,
  maxNodes: 4000,
  maxDepth: 24,
  maxDataRows: 200,
  maxStringLength: 4000,
  maxUnitNesting: 8,
} as const

const FORBIDDEN_KEYS = new Set([
  'url',
  'href',
  'src',
  'xlink:href',
  'image',
  'images',
  'loader',
  'signal',
  'signals',
  'on',
  'events',
  'params',
  'param',
  'selection',
  'expr',
  'expression',
  'calculate',
  'lookup',
  'sequence',
  'geojson',
  'projection',
  'encode',
  'update',
  'condition',
])

const MARK_TYPES = new Set([
  'bar',
  'line',
  'area',
  'point',
  'circle',
  'square',
  'tick',
  'rule',
  'text',
  'rect',
  'arc',
])

const ALLOWED_SCHEMAS = new Set([
  'https://vega.github.io/schema/vega-lite/v5.json',
  'https://vega.github.io/schema/vega-lite/v6.json',
])

const EXTERNAL_SCHEME = /(?:https?:\/\/|file:\/\/|data:|blob:|javascript:|vbscript:|url\s*\()/i

function hasControlChar(value: string): boolean {
  for (let index = 0; index < value.length; index += 1) {
    const code = value.charCodeAt(index)
    if (code < 0x20 && code !== 0x09 && code !== 0x0a) return true
  }
  return false
}

export class VegaLiteGuardError extends Error {
  readonly code: string
  readonly path: string

  constructor(code: string, path: string, message: string) {
    super(`${code} at ${path}: ${message}`)
    this.name = 'VegaLiteGuardError'
    this.code = code
    this.path = path
  }
}

export type VegaLiteRenderSuccess = {
  status: 'rendered'
  svg: string
  textAlternative: string
}

export type VegaLiteRenderFallback = {
  status: 'fallback'
  reason: string
  message: string
  textAlternative: string
}

export type VegaLiteRenderResult = VegaLiteRenderSuccess | VegaLiteRenderFallback

export function createOfflineVegaLoader(): vega.Loader {
  return {
    load: (uri) => Promise.reject(new Error(`offline Vega loader blocked external load: ${uri}`)),
    sanitize: () => Promise.reject(new Error('offline Vega loader blocked URL sanitization')),
    http: (uri) => Promise.reject(new Error(`offline Vega loader blocked HTTP request: ${uri}`)),
    file: (uri) => Promise.reject(new Error(`offline Vega loader blocked file access: ${uri}`)),
  }
}

function fail(code: string, path: string, message: string): never {
  throw new VegaLiteGuardError(code, path, message)
}

function checkString(value: string, path: string): void {
  if (value.length > VEGA_LITE_LIMITS.maxStringLength) {
    fail('string_too_long', path, `string length ${value.length} exceeds ${VEGA_LITE_LIMITS.maxStringLength}`)
  }
  if (hasControlChar(value)) {
    fail('control_character', path, 'string contains a control character')
  }
  if (path === '$.$schema') {
    if (!ALLOWED_SCHEMAS.has(value)) {
      fail('unsupported_schema', path, 'only the Vega-Lite v5/v6 schema URI is allowed')
    }
    return
  }
  if (EXTERNAL_SCHEME.test(value) || value.trim().startsWith('//')) {
    fail('external_reference_forbidden', path, 'external URLs, data URIs and loader expressions are not allowed')
  }
}

type GuardState = { nodes: number; depth: number; dataRows: number }

function walk(value: unknown, path: string, state: GuardState): void {
  state.nodes += 1
  if (state.depth > VEGA_LITE_LIMITS.maxDepth) {
    fail('max_depth_exceeded', path, `nesting depth exceeds ${VEGA_LITE_LIMITS.maxDepth}`)
  }
  if (state.nodes > VEGA_LITE_LIMITS.maxNodes) {
    fail('max_nodes_exceeded', path, `node count exceeds ${VEGA_LITE_LIMITS.maxNodes}`)
  }
  if (value === null || typeof value === 'boolean') return
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) fail('non_finite_number', path, 'number must be finite')
    return
  }
  if (typeof value === 'string') {
    checkString(value, path)
    return
  }
  if (Array.isArray(value)) {
    state.depth += 1
    for (let index = 0; index < value.length; index += 1) {
      walk(value[index], `${path}[${index}]`, state)
    }
    state.depth -= 1
    return
  }
  if (typeof value === 'object') {
    state.depth += 1
    for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
      if (!key || hasControlChar(key)) fail('invalid_key', path, 'object keys must be printable')
      if (FORBIDDEN_KEYS.has(key.toLowerCase())) {
        fail('forbidden_key', `${path}.${key}`, `key '${key}' is not allowed in the controlled subset`)
      }
      walk(item, `${path}.${key}`, state)
    }
    state.depth -= 1
    return
  }
  fail('invalid_json_value', path, `unsupported value type ${typeof value}`)
}

function countRows(rows: unknown, path: string, state: GuardState): void {
  if (!Array.isArray(rows)) fail('data_values_not_list', path, 'data values must be an array')
  for (const row of rows) {
    if (typeof row !== 'object' || row === null || Array.isArray(row)) {
      fail('data_row_not_object', path, 'each data row must be an object')
    }
    state.dataRows += 1
    if (state.dataRows > VEGA_LITE_LIMITS.maxDataRows) {
      fail('max_data_rows_exceeded', path, `total data rows exceed ${VEGA_LITE_LIMITS.maxDataRows}`)
    }
  }
}

function checkRowsInSpec(spec: Record<string, unknown>): void {
  const state: GuardState = { nodes: 0, depth: 0, dataRows: 0 }
  const datasets = spec.datasets
  if (isRecord(datasets)) {
    for (const [name, rows] of Object.entries(datasets)) {
      countRows(rows, `$.datasets.${name}`, state)
    }
  }
  const data = spec.data
  if (isRecord(data) && 'values' in data) {
    countRows(data.values, '$.data.values', state)
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function validateCompositionDepth(
  spec: Record<string, unknown>,
  path: string,
  depth: number,
): void {
  if (depth > VEGA_LITE_LIMITS.maxUnitNesting) {
    fail('unit_depth_exceeded', path, `composition depth exceeds ${VEGA_LITE_LIMITS.maxUnitNesting}`)
  }
  for (const key of ['layer', 'hconcat', 'vconcat']) {
    const children = spec[key]
    if (!Array.isArray(children)) continue
    for (let index = 0; index < children.length; index += 1) {
      const child = children[index]
      if (isRecord(child)) validateCompositionDepth(child, `${path}.${key}[${index}]`, depth + 1)
    }
  }
}

function utf8ByteLength(value: string): number {
  let bytes = 0
  for (let index = 0; index < value.length; index += 1) {
    const code = value.charCodeAt(index)
    if (code < 0x80) bytes += 1
    else if (code < 0x800) bytes += 2
    else if (code >= 0xd800 && code <= 0xdbff && index + 1 < value.length) {
      bytes += 4
      index += 1
    } else bytes += 3
  }
  return bytes
}

function guardVegaLiteSpec(raw: unknown): Record<string, unknown> {
  if (!isRecord(raw)) fail('spec_not_object', '$', 'Vega-Lite spec must be a JSON object')
  let serialized: string
  try {
    serialized = JSON.stringify(raw)
  } catch {
    fail('spec_not_json', '$', 'spec is not JSON-serializable')
  }
  if (typeof serialized !== 'string') fail('spec_not_json', '$', 'spec is not JSON-serializable')
  if (utf8ByteLength(serialized) > VEGA_LITE_LIMITS.maxSpecBytes) {
    fail('spec_too_large', '$', `spec size exceeds ${VEGA_LITE_LIMITS.maxSpecBytes} bytes`)
  }
  const state: GuardState = { nodes: 0, depth: 1, dataRows: 0 }
  walk(raw, '$', state)
  checkRowsInSpec(raw)
  validateCompositionDepth(raw, '$', 1)
  const mark = raw.mark
  const markType = typeof mark === 'string' ? mark : isRecord(mark) ? mark.type : undefined
  if (typeof markType === 'string' && !MARK_TYPES.has(markType)) {
    fail('unsupported_mark', '$.mark', `mark '${markType}' is outside the controlled subset`)
  }
  if (markType === undefined && !['layer', 'hconcat', 'vconcat'].some((key) => key in raw)) {
    fail('spec_mark_missing', '$', 'spec needs a mark or a composition operator')
  }
  return raw
}

function assertSafeRenderedSvg(svg: string): void {
  if (!svg.includes('<svg')) fail('unsafe_svg', '$', 'rendered output is not an SVG document')
  const parser = typeof DOMParser === 'undefined' ? null : new DOMParser()
  if (parser) {
    const document = parser.parseFromString(svg, 'image/svg+xml')
    if (document.querySelector('parsererror')) fail('unsafe_svg', '$', 'rendered SVG is not well formed')
    const blockedTags = document.querySelectorAll('script, foreignObject, iframe, object, embed, image, a')
    if (blockedTags.length > 0) fail('unsafe_svg', '$', 'rendered SVG contains a blocked element')
    for (const element of Array.from(document.querySelectorAll('*'))) {
      for (const attribute of Array.from(element.attributes)) {
        const name = attribute.name.toLowerCase()
        if (name.startsWith('on')) fail('unsafe_svg', '$', 'rendered SVG contains an event handler attribute')
        if (name === 'href' || name === 'xlink:href' || name === 'src') {
          fail('unsafe_svg', '$', 'rendered SVG contains an external reference attribute')
        }
        if (name === 'style' && /url\s*\(/i.test(attribute.value)) {
          fail('unsafe_svg', '$', 'rendered SVG style contains a URL reference')
        }
      }
    }
    return
  }
  if (/<(?:script|foreignObject|iframe|object|embed|image|a)\b/i.test(svg)) {
    fail('unsafe_svg', '$', 'rendered SVG contains a blocked element')
  }
  if (/\son[a-z]+\s*=|\b(?:href|src)\s*=/i.test(svg)) {
    fail('unsafe_svg', '$', 'rendered SVG contains a blocked attribute')
  }
}

export function normalizeVegaLiteSvg(svg: string): string {
  return svg.trim().replace(/>\s+</g, '><')
}

export function describeVegaLiteSpec(spec: unknown, provided?: string): string {
  const preferred = provided?.trim()
  if (preferred) return preferred
  if (!isRecord(spec)) return '图表'
  const description = typeof spec.description === 'string' ? spec.description.trim() : ''
  const titleValue = spec.title
  const title =
    typeof titleValue === 'string'
      ? titleValue.trim()
      : isRecord(titleValue) && typeof titleValue.text === 'string'
        ? titleValue.text.trim()
        : ''
  const mark =
    typeof spec.mark === 'string'
      ? spec.mark
      : isRecord(spec.mark) && typeof spec.mark.type === 'string'
        ? spec.mark.type
        : ''
  const encoding = isRecord(spec.encoding) ? spec.encoding : {}
  const fields = Object.values(encoding)
    .map((definition) => (isRecord(definition) && typeof definition.field === 'string' ? definition.field : ''))
    .filter((field) => field.length > 0)
  const rows = isRecord(spec.data) && Array.isArray(spec.data.values) ? spec.data.values.length : 0
  const parts = [
    title ? `标题：${title}` : '',
    description,
    mark ? `图表类型：${mark}` : '',
    fields.length > 0 ? `字段：${fields.join('、')}` : '',
    rows > 0 ? `数据：${rows} 行` : '',
  ].filter((part) => part.length > 0)
  return parts.length > 0 ? parts.join('；') : '图表'
}

export async function renderVegaLiteOffline(
  spec: unknown,
  options: { textAlternative?: string } = {},
): Promise<VegaLiteRenderResult> {
  const textAlternative = describeVegaLiteSpec(spec, options.textAlternative)
  let guarded: Record<string, unknown>
  try {
    guarded = guardVegaLiteSpec(spec)
  } catch (error) {
    if (error instanceof VegaLiteGuardError) {
      return {
        status: 'fallback',
        reason: error.code,
        message: error.message,
        textAlternative,
      }
    }
    return {
      status: 'fallback',
      reason: 'invalid_spec',
      message: '图表规格无法校验',
      textAlternative,
    }
  }
  let view: vega.View | null = null
  try {
    const compiled = compile(guarded as unknown as TopLevelSpec).spec
    const runtime = vega.parse(compiled as unknown as Parameters<typeof vega.parse>[0], undefined, { ast: true })
    view = new vega.View(runtime, {
      expr: expressionInterpreter,
      renderer: 'none',
      loader: createOfflineVegaLoader(),
    })
    const svg = await view.toSVG()
    assertSafeRenderedSvg(svg)
    return { status: 'rendered', svg, textAlternative }
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error)
    return {
      status: 'fallback',
      reason: error instanceof VegaLiteGuardError ? error.code : 'render_failed',
      message,
      textAlternative,
    }
  } finally {
    view?.finalize()
  }
}

export function vegaLiteSvgDataUrl(svg: string): string {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`
}
