/**
 * Controlled offline Vega-Lite rendering with the CSP-compatible Vega interpreter.
 *
 * The backend contract `vega_lite_contract.validate_vega_lite_spec` is the
 * authoritative schema and resource-bound validator. This module mirrors the
 * same allowed-key subsets, tooltip support and zero-pixel guard so a direct
 * caller cannot reach Vega with an out-of-contract spec, always installs a
 * loader that rejects every load, detects charts whose marks render blank and
 * never throws into the host: any failure returns a structured text fallback
 * carrying an auditable SHA-256 digest of the produced artifact.
 */

import { compile, type TopLevelSpec } from 'vega-lite'
import * as vega from 'vega'
import { expressionInterpreter } from 'vega-interpreter'

export const VEGA_LITE_LIMITS = {
  maxSpecBytes: 32768,
  maxNodes: 4000,
  maxDepth: 24,
  maxDataRows: 200,
  maxDataFields: 64,
  maxStringLength: 4000,
  maxUnitNesting: 8,
} as const

const MAX_KEY_LENGTH = 200
const MAX_TRANSFORMS = 16
const MAX_COMPOSITION_CHILDREN = 8
const MAX_DIMENSION = 1200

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

const MARK_KEYS = new Set([
  'type',
  'color',
  'opacity',
  'size',
  'strokeWidth',
  'filled',
  'interpolate',
  'point',
  'innerRadius',
  'outerRadius',
  'cornerRadius',
  'padAngle',
  'fontSize',
  'fontWeight',
  'align',
  'baseline',
  'dx',
  'dy',
  'orient',
  'clip',
  'tooltip',
])

const ENCODING_CHANNELS = new Set([
  'x',
  'y',
  'x2',
  'y2',
  'color',
  'fill',
  'stroke',
  'size',
  'opacity',
  'shape',
  'theta',
  'radius',
  'text',
  'tooltip',
  'order',
  'detail',
])

const ENCODING_DEF_KEYS = new Set([
  'field',
  'type',
  'aggregate',
  'title',
  'bin',
  'timeUnit',
  'stack',
  'scale',
  'axis',
  'legend',
  'format',
  'sort',
  'value',
  'datum',
  'content',
  'tooltip',
])

const ENCODING_TYPES = new Set(['quantitative', 'nominal', 'ordinal', 'temporal'])

const AGGREGATES = new Set([
  'count',
  'valid',
  'missing',
  'distinct',
  'sum',
  'product',
  'mean',
  'average',
  'variance',
  'variancep',
  'stdev',
  'stdevp',
  'stderr',
  'median',
  'q1',
  'q3',
  'ci0',
  'ci1',
  'min',
  'max',
  'argmin',
  'argmax',
])

const TOP_LEVEL_KEYS = new Set([
  '$schema',
  'description',
  'title',
  'name',
  'width',
  'height',
  'padding',
  'background',
  'autosize',
  'usermeta',
  'data',
  'datasets',
  'mark',
  'encoding',
  'transform',
  'layer',
  'hconcat',
  'vconcat',
  'resolve',
  'config',
  'view',
  'spacing',
  'bounds',
  'center',
  'columns',
  'align',
])

const UNIT_KEYS = new Set([
  'title',
  'description',
  'name',
  'width',
  'height',
  'background',
  'data',
  'datasets',
  'mark',
  'encoding',
  'transform',
  'view',
  'usermeta',
])

const COMPOSITION_KEYS = new Set(['layer', 'hconcat', 'vconcat'])
const NON_ROOT_KEYS = new Set([...UNIT_KEYS, ...COMPOSITION_KEYS])
const DATA_KEYS = new Set(['values', 'name'])
const TRANSFORM_KINDS = new Set(['aggregate', 'filter', 'fold'])
const TRANSFORM_ITEM_KEYS = new Set([
  'aggregate',
  'filter',
  'fold',
  'groupby',
  'as',
  'fields',
  'op',
])
const AGGREGATE_ENTRY_KEYS = new Set(['op', 'field', 'as'])
const FILTER_KEYS = new Set([
  'field',
  'equal',
  'lt',
  'lte',
  'gt',
  'gte',
  'oneOf',
  'range',
  'valid',
])
const SCALE_KEYS = new Set([
  'domain',
  'range',
  'type',
  'zero',
  'nice',
  'scheme',
  'clamp',
  'padding',
  'round',
  'reverse',
  'extent',
  'paddingInner',
  'paddingOuter',
  'align',
  'base',
  'exponent',
  'constant',
])
const AXIS_KEYS = new Set([
  'title',
  'format',
  'labelAngle',
  'labelLimit',
  'labelOverlap',
  'grid',
  'orient',
  'tickCount',
  'values',
  'domain',
  'labelFontSize',
  'titleFontSize',
  'ticks',
  'labels',
  'direction',
  'labelPadding',
  'titlePadding',
  'offset',
  'tickSize',
])
const LEGEND_KEYS = new Set([
  'title',
  'orient',
  'direction',
  'columns',
  'symbolType',
  'format',
  'labelLimit',
  'gradientLength',
  'gradientThickness',
])
const BIN_KEYS = new Set([
  'maxbins',
  'step',
  'extent',
  'anchor',
  'base',
  'divide',
  'minstep',
  'nice',
  'binned',
])
const CONFIG_KEYS = new Set([
  'axis',
  'legend',
  'mark',
  'view',
  'scale',
  'font',
  'background',
  'padding',
  'title',
])
const TITLE_KEYS = new Set([
  'text',
  'subtitle',
  'anchor',
  'offset',
  'orient',
  'fontSize',
  'color',
  'align',
])
const AUTOSIZE_KEYS = new Set(['type', 'contains', 'resize', 'align'])
const POINT_KEYS = new Set(['filled', 'opacity', 'color', 'size', 'shape'])
const TOOLTIP_CONTENTS = new Set(['encoding', 'data'])
const TOOLTIP_SETTING_KEYS = new Set(['content'])
const ZERO_PIXEL_MARKS = new Set(['bar', 'area', 'rect'])
const ZERO_PIXEL_CHANNELS = ['x', 'y', 'x2', 'y2']

const ALLOWED_SCHEMAS = new Set([
  'https://vega.github.io/schema/vega-lite/v5.json',
  'https://vega.github.io/schema/vega-lite/v6.json',
])

const EXTERNAL_SCHEME = /(?:https?:\/\/|file:\/\/|data:|blob:|javascript:|vbscript:|url\s*\()/i

function hasControlChar(value: string): boolean {
  for (let index = 0; index < value.length; index += 1) {
    const code = value.charCodeAt(index)
    if (code < 0x20 && code !== 0x09 && code !== 0x0a && code !== 0x0d) return true
  }
  return false
}

function hasKeyControlChar(value: string): boolean {
  for (let index = 0; index < value.length; index += 1) {
    if (value.charCodeAt(index) < 0x20) return true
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

export type VegaLiteSvgMarkInspection = {
  containers: number
  marks: number
  visibleMarks: number
}

export type VegaLiteRenderSuccess = {
  status: 'rendered'
  svg: string
  textAlternative: string
  artifactDigest: string
  digest: string
}

export type VegaLiteRenderFallback = {
  status: 'fallback'
  reason: string
  message: string
  textAlternative: string
  artifactDigest: string
  digest: string
  markDiagnostics?: VegaLiteSvgMarkInspection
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

type GuardState = { nodes: number; depth: number; dataRows: number; unitDepth: number }

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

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
    for (const [key, item] of Object.entries(value)) {
      if (!key || hasKeyControlChar(key)) fail('invalid_key', path, 'object keys must be printable')
      if (key.length > MAX_KEY_LENGTH) fail('key_too_long', path, 'object key exceeds 200 characters')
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

function checkAllowedKeys(value: Record<string, unknown>, allowed: Set<string>, path: string): void {
  for (const key of Object.keys(value)) {
    if (!allowed.has(key)) {
      fail('unsupported_key', `${path}.${key}`, `key '${key}' is outside the allowed subset`)
    }
  }
}

function checkTooltipSetting(value: unknown, path: string): void {
  if (typeof value === 'boolean') return
  if (isRecord(value)) {
    checkAllowedKeys(value, TOOLTIP_SETTING_KEYS, path)
    if (typeof value.content !== 'string' || !TOOLTIP_CONTENTS.has(value.content)) {
      fail('invalid_tooltip', `${path}.content`, 'tooltip content must be encoding or data')
    }
    return
  }
  fail('invalid_tooltip', path, 'tooltip must be a boolean or content object')
}

function checkScalarValue(value: unknown, path: string): void {
  if (value === null || typeof value === 'boolean' || typeof value === 'number' || typeof value === 'string') return
  fail('invalid_scalar', path, 'expected a JSON scalar value')
}

function checkRows(rows: unknown, path: string, state: GuardState): void {
  if (!Array.isArray(rows)) fail('data_values_not_list', path, 'data values must be an array of row objects')
  for (let index = 0; index < rows.length; index += 1) {
    const row = rows[index]
    const rowPath = `${path}[${index}]`
    if (!isRecord(row)) fail('data_row_not_object', rowPath, 'each data row must be an object')
    const keys = Object.keys(row)
    if (keys.length > VEGA_LITE_LIMITS.maxDataFields) {
      fail('data_row_too_wide', rowPath, `row has more than ${VEGA_LITE_LIMITS.maxDataFields} fields`)
    }
    state.dataRows += 1
    if (state.dataRows > VEGA_LITE_LIMITS.maxDataRows) {
      fail('max_data_rows_exceeded', rowPath, `total data rows exceed ${VEGA_LITE_LIMITS.maxDataRows}`)
    }
    for (const key of keys) {
      checkScalarValue(row[key], `${rowPath}.${key}`)
    }
  }
}

function checkData(spec: Record<string, unknown>, path: string, state: GuardState): void {
  const datasets = spec.datasets
  if (datasets !== undefined && datasets !== null) {
    if (!isRecord(datasets)) fail('datasets_not_object', `${path}.datasets`, 'datasets must be an object')
    for (const [name, rows] of Object.entries(datasets)) {
      checkRows(rows, `${path}.datasets.${name}`, state)
    }
  }
  const data = spec.data
  if (data === undefined || data === null) return
  if (!isRecord(data)) fail('data_not_object', `${path}.data`, 'data must be an object with inline values')
  checkAllowedKeys(data, DATA_KEYS, `${path}.data`)
  if ('values' in data && 'name' in data) {
    fail('data_ambiguous', `${path}.data`, 'data must declare either values or a dataset name')
  }
  if ('values' in data) checkRows(data.values, `${path}.data.values`, state)
  if ('name' in data) {
    const name = data.name
    if (typeof name !== 'string' || !isRecord(datasets) || !(name in datasets)) {
      fail('unknown_dataset', `${path}.data.name`, 'data.name must reference datasets')
    }
  }
}

function checkMark(mark: unknown, path: string): void {
  if (typeof mark === 'string') {
    if (!MARK_TYPES.has(mark)) fail('unsupported_mark', path, `mark '${mark}' is outside the controlled subset`)
    return
  }
  if (!isRecord(mark)) fail('invalid_mark', path, 'mark must be a string or object')
  checkAllowedKeys(mark, MARK_KEYS, path)
  if (typeof mark.type !== 'string' || !MARK_TYPES.has(mark.type)) {
    fail('unsupported_mark', `${path}.type`, 'mark.type is outside the controlled subset')
  }
  const point = mark.point
  if (isRecord(point)) checkAllowedKeys(point, POINT_KEYS, `${path}.point`)
  else if (point !== undefined && point !== null && typeof point !== 'boolean') {
    fail('invalid_mark_point', `${path}.point`, 'mark.point must be a boolean or object')
  }
  if ('tooltip' in mark) checkTooltipSetting(mark.tooltip, `${path}.tooltip`)
}

function checkEncoding(encoding: unknown, path: string): void {
  if (!isRecord(encoding)) fail('encoding_not_object', path, 'encoding must be an object')
  for (const [channel, definition] of Object.entries(encoding)) {
    const channelPath = `${path}.${channel}`
    if (!ENCODING_CHANNELS.has(channel)) {
      fail('unsupported_channel', channelPath, `channel '${channel}' is not allowed`)
    }
    if (channel === 'tooltip' && typeof definition === 'boolean') continue
    if (!isRecord(definition)) {
      fail('invalid_encoding_definition', channelPath, 'channel definition must be an object')
    }
    checkAllowedKeys(definition, ENCODING_DEF_KEYS, channelPath)
    if ('content' in definition) {
      if (channel !== 'tooltip') {
        fail('unsupported_key', `${channelPath}.content`, 'content is only allowed on the tooltip channel')
      }
      if (typeof definition.content !== 'string' || !TOOLTIP_CONTENTS.has(definition.content)) {
        fail('invalid_tooltip', `${channelPath}.content`, 'tooltip content must be encoding or data')
      }
    }
    if (!('field' in definition || 'value' in definition || 'datum' in definition || 'content' in definition)) {
      fail('encoding_source_missing', channelPath, 'channel definition needs field, value, datum or content')
    }
    if ('tooltip' in definition && typeof definition.tooltip !== 'boolean') {
      fail('invalid_tooltip', `${channelPath}.tooltip`, 'tooltip flag must be boolean')
    }
    if ('field' in definition && typeof definition.field !== 'string') {
      fail('invalid_field', `${channelPath}.field`, 'field must be a string')
    }
    if ('type' in definition && (typeof definition.type !== 'string' || !ENCODING_TYPES.has(definition.type))) {
      fail('unsupported_encoding_type', `${channelPath}.type`, 'unknown encoding type')
    }
    if (
      'aggregate' in definition &&
      (typeof definition.aggregate !== 'string' || !AGGREGATES.has(definition.aggregate))
    ) {
      fail('unsupported_aggregate', `${channelPath}.aggregate`, 'unknown aggregate')
    }
    const binSpec = definition.bin
    if (isRecord(binSpec)) checkAllowedKeys(binSpec, BIN_KEYS, `${channelPath}.bin`)
    else if (binSpec !== undefined && binSpec !== null && typeof binSpec !== 'boolean') {
      fail('invalid_bin', `${channelPath}.bin`, 'bin must be a boolean or object')
    }
    const scale = definition.scale
    if (scale !== undefined && scale !== null) {
      if (!isRecord(scale)) fail('invalid_scale', `${channelPath}.scale`, 'scale must be an object')
      checkAllowedKeys(scale, SCALE_KEYS, `${channelPath}.scale`)
    }
    const axis = definition.axis
    if (axis !== undefined && axis !== null) {
      if (!isRecord(axis)) fail('invalid_axis', `${channelPath}.axis`, 'axis must be an object')
      checkAllowedKeys(axis, AXIS_KEYS, `${channelPath}.axis`)
    }
    const legend = definition.legend
    if (legend !== undefined && legend !== null) {
      if (!isRecord(legend)) fail('invalid_legend', `${channelPath}.legend`, 'legend must be an object')
      checkAllowedKeys(legend, LEGEND_KEYS, `${channelPath}.legend`)
    }
  }
}

function checkTransformItem(item: unknown, path: string): void {
  if (!isRecord(item)) fail('invalid_transform', path, 'transform entry must be an object')
  const kinds = Object.keys(item).filter((key) => TRANSFORM_KINDS.has(key))
  if (kinds.length !== 1) {
    fail('unsupported_transform', path, 'transform must be exactly one of aggregate, filter or fold')
  }
  const kind = kinds[0]
  checkAllowedKeys(item, TRANSFORM_ITEM_KEYS, path)
  if (kind === 'filter') {
    const predicate = item.filter
    if (!isRecord(predicate)) fail('unsupported_filter', `${path}.filter`, 'filter must be a field predicate object')
    checkAllowedKeys(predicate, FILTER_KEYS, `${path}.filter`)
    if (!('field' in predicate) || Object.keys(predicate).length < 2) {
      fail('invalid_filter', `${path}.filter`, 'filter needs a field and comparison')
    }
  }
  if (kind === 'aggregate') {
    const aggregate = item.aggregate
    if (!Array.isArray(aggregate) || aggregate.length === 0) {
      fail('invalid_aggregate', `${path}.aggregate`, 'aggregate must be a non-empty array')
    }
    for (let index = 0; index < aggregate.length; index += 1) {
      const entry = aggregate[index]
      const entryPath = `${path}.aggregate[${index}]`
      if (!isRecord(entry)) fail('invalid_aggregate_entry', entryPath, 'aggregate entry must be an object')
      checkAllowedKeys(entry, AGGREGATE_ENTRY_KEYS, entryPath)
      if (typeof entry.op !== 'string' || !AGGREGATES.has(entry.op)) {
        fail('unsupported_aggregate', `${entryPath}.op`, 'unknown aggregate op')
      }
    }
  }
  if (kind === 'fold') {
    const fields = item.fold
    if (!Array.isArray(fields) || fields.length === 0) {
      fail('invalid_fold', `${path}.fold`, 'fold must be a non-empty field array')
    }
  }
  const groupby = item.groupby
  if (groupby !== undefined && groupby !== null) {
    if (!Array.isArray(groupby) || groupby.some((entry) => typeof entry !== 'string')) {
      fail('invalid_groupby', `${path}.groupby`, 'groupby must be an array of field names')
    }
  }
}

function checkTransforms(transforms: unknown, path: string): void {
  if (!Array.isArray(transforms)) fail('transforms_not_list', path, 'transform must be an array')
  if (transforms.length > MAX_TRANSFORMS) {
    fail('too_many_transforms', path, `at most ${MAX_TRANSFORMS} transforms are allowed`)
  }
  for (let index = 0; index < transforms.length; index += 1) {
    checkTransformItem(transforms[index], `${path}[${index}]`)
  }
}

function checkDimensions(spec: Record<string, unknown>, path: string): void {
  for (const key of ['width', 'height']) {
    const value = spec[key]
    if (value === undefined || value === null) continue
    if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0 || value > MAX_DIMENSION) {
      fail('invalid_dimension', `${path}.${key}`, `${key} must be a positive number up to ${MAX_DIMENSION}`)
    }
  }
}

function checkTitle(title: unknown, path: string): void {
  if (typeof title === 'string') return
  if (isRecord(title)) {
    checkAllowedKeys(title, TITLE_KEYS, path)
    return
  }
  fail('invalid_title', path, 'title must be a string or object')
}

function checkSharedObjects(spec: Record<string, unknown>, path: string): void {
  if ('title' in spec) checkTitle(spec.title, `${path}.title`)
  if ('autosize' in spec) {
    const autosize = spec.autosize
    if (isRecord(autosize)) checkAllowedKeys(autosize, AUTOSIZE_KEYS, `${path}.autosize`)
    else if (typeof autosize !== 'string') {
      fail('invalid_autosize', `${path}.autosize`, 'autosize must be a string or object')
    }
  }
  const config = spec.config
  if (config !== undefined && config !== null) {
    if (!isRecord(config)) fail('invalid_config', `${path}.config`, 'config must be an object')
    checkAllowedKeys(config, CONFIG_KEYS, `${path}.config`)
  }
}

function validateSpec(spec: unknown, path: string, state: GuardState, root = false): void {
  if (!isRecord(spec)) fail('spec_not_object', path, 'Vega-Lite spec must be a JSON object')
  state.unitDepth += 1
  if (state.unitDepth > VEGA_LITE_LIMITS.maxUnitNesting) {
    fail('unit_depth_exceeded', path, `composition depth exceeds ${VEGA_LITE_LIMITS.maxUnitNesting}`)
  }
  checkAllowedKeys(spec, root ? TOP_LEVEL_KEYS : NON_ROOT_KEYS, path)
  checkSharedObjects(spec, path)
  checkDimensions(spec, path)
  checkData(spec, path, state)
  if ('mark' in spec) checkMark(spec.mark, `${path}.mark`)
  if ('encoding' in spec) checkEncoding(spec.encoding, `${path}.encoding`)
  if ('transform' in spec) checkTransforms(spec.transform, `${path}.transform`)
  const compositions = [...COMPOSITION_KEYS].filter((key) => key in spec)
  if ('mark' in spec && compositions.length > 0) {
    fail('spec_ambiguous', path, 'spec cannot combine mark with layer/hconcat/vconcat')
  }
  if (compositions.length > 1) {
    fail('spec_ambiguous', path, 'spec cannot combine multiple composition operators')
  }
  if (!('mark' in spec) && compositions.length === 0) {
    fail('spec_mark_missing', path, 'spec needs a mark or a composition operator')
  }
  for (const composition of compositions) {
    const children = spec[composition]
    if (!Array.isArray(children) || children.length === 0 || children.length > MAX_COMPOSITION_CHILDREN) {
      fail(
        'invalid_composition',
        `${path}.${composition}`,
        `composition must contain between 1 and ${MAX_COMPOSITION_CHILDREN} child specs`,
      )
    }
    for (let index = 0; index < children.length; index += 1) {
      validateSpec(children[index], `${path}.${composition}[${index}]`, state)
    }
  }
  if (root) {
    const resolve = spec.resolve
    if (resolve !== undefined && resolve !== null && !isRecord(resolve)) {
      fail('invalid_resolve', `${path}.resolve`, 'resolve must be an object')
    }
  }
  state.unitDepth -= 1
}

function mergedEncoding(spec: Record<string, unknown>, inherited: Map<string, unknown>): Map<string, unknown> {
  const merged = new Map(inherited)
  if (isRecord(spec.encoding)) {
    for (const [channel, definition] of Object.entries(spec.encoding)) merged.set(channel, definition)
  }
  return merged
}

function markTypeOf(spec: Record<string, unknown>): string | undefined {
  const mark = spec.mark
  if (typeof mark === 'string') return mark
  if (isRecord(mark) && typeof mark.type === 'string') return mark.type
  return undefined
}

function checkZeroPixel(spec: Record<string, unknown>, path: string, inherited: Map<string, unknown>): void {
  const encoding = mergedEncoding(spec, inherited)
  const markType = markTypeOf(spec)
  if (markType !== undefined && ZERO_PIXEL_MARKS.has(markType)) {
    for (const channel of ZERO_PIXEL_CHANNELS) {
      const definition = encoding.get(channel)
      if (!isRecord(definition)) continue
      const scale = definition.scale
      if (isRecord(scale) && scale.type === 'log') {
        fail(
          'zero_pixel_combination',
          `${path}.encoding.${channel}.scale.type`,
          `mark '${markType}' with a log scale on ${channel} renders zero-pixel marks`,
        )
      }
    }
  }
  for (const composition of COMPOSITION_KEYS) {
    const children = spec[composition]
    if (!Array.isArray(children)) continue
    for (let index = 0; index < children.length; index += 1) {
      const child = children[index]
      if (isRecord(child)) checkZeroPixel(child, `${path}.${composition}[${index}]`, encoding)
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
  const state: GuardState = { nodes: 0, depth: 1, dataRows: 0, unitDepth: 0 }
  walk(raw, '$', state)
  validateSpec(raw, '$', state, true)
  checkZeroPixel(raw, '$', new Map())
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
          fail('unsafe_svg', '$', 'rendered SVG contains a URL reference')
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

function parseNumberAttr(element: Element, name: string): number {
  const raw = element.getAttribute(name)
  if (raw === null) return 0
  const value = Number.parseFloat(raw)
  return Number.isFinite(value) ? value : 0
}

function pathBounds(d: string): { width: number; height: number } | null {
  const tokens = d.match(/[a-zA-Z]|[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?/g)
  if (!tokens || tokens.length === 0) return null
  let index = 0
  let command = ''
  let currentX = 0
  let currentY = 0
  let startX = 0
  let startY = 0
  let minX = Number.POSITIVE_INFINITY
  let maxX = Number.NEGATIVE_INFINITY
  let minY = Number.POSITIVE_INFINITY
  let maxY = Number.NEGATIVE_INFINITY
  let sawPoint = false
  const include = (x: number, y: number): void => {
    if (!Number.isFinite(x) || !Number.isFinite(y)) return
    sawPoint = true
    minX = Math.min(minX, x)
    maxX = Math.max(maxX, x)
    minY = Math.min(minY, y)
    maxY = Math.max(maxY, y)
  }
  const isCommandToken = (token: string): boolean => /^[a-zA-Z]$/.test(token)
  const take = (): number | null => {
    if (index >= tokens.length) return null
    const token = tokens[index]
    if (isCommandToken(token)) return null
    index += 1
    const value = Number(token)
    return Number.isFinite(value) ? value : null
  }
  while (index < tokens.length) {
    const token = tokens[index]
    if (isCommandToken(token)) {
      command = token
      index += 1
      if (command.toUpperCase() === 'Z') {
        currentX = startX
        currentY = startY
        continue
      }
      if (command.toUpperCase() === 'M') {
        const x = take()
        const y = take()
        if (x === null || y === null) continue
        const relative = command === 'm'
        currentX = relative ? currentX + x : x
        currentY = relative ? currentY + y : y
        startX = currentX
        startY = currentY
        include(currentX, currentY)
        command = relative ? 'l' : 'L'
        continue
      }
      continue
    }
    if (!command) {
      index += 1
      continue
    }
    const relative = command === command.toLowerCase()
    const upper = command.toUpperCase()
    const start = index
    if (upper === 'L' || upper === 'T') {
      const x = take()
      const y = take()
      if (x === null || y === null) {
        if (index === start) index += 1
        continue
      }
      currentX = relative ? currentX + x : x
      currentY = relative ? currentY + y : y
      include(currentX, currentY)
    } else if (upper === 'H') {
      const x = take()
      if (x === null) {
        index += 1
        continue
      }
      currentX = relative ? currentX + x : x
      include(currentX, currentY)
    } else if (upper === 'V') {
      const y = take()
      if (y === null) {
        index += 1
        continue
      }
      currentY = relative ? currentY + y : y
      include(currentX, currentY)
    } else if (upper === 'C') {
      const values = [take(), take(), take(), take(), take(), take()]
      if (values.some((value) => value === null)) {
        if (index === start) index += 1
        continue
      }
      const [x1, y1, x2, y2, x, y] = values as number[]
      const baseX = relative ? currentX : 0
      const baseY = relative ? currentY : 0
      include(baseX + x1, baseY + y1)
      include(baseX + x2, baseY + y2)
      currentX = baseX + x
      currentY = baseY + y
      include(currentX, currentY)
    } else if (upper === 'S' || upper === 'Q') {
      const values = [take(), take(), take(), take()]
      if (values.some((value) => value === null)) {
        if (index === start) index += 1
        continue
      }
      const [x1, y1, x, y] = values as number[]
      const baseX = relative ? currentX : 0
      const baseY = relative ? currentY : 0
      include(baseX + x1, baseY + y1)
      currentX = baseX + x
      currentY = baseY + y
      include(currentX, currentY)
    } else if (upper === 'A') {
      const values = [take(), take(), take(), take(), take(), take(), take()]
      if (values.some((value) => value === null)) {
        if (index === start) index += 1
        continue
      }
      const [rx, ry, , , , x, y] = values as number[]
      const baseX = relative ? currentX : 0
      const baseY = relative ? currentY : 0
      include(currentX - Math.abs(rx), currentY - Math.abs(ry))
      include(currentX + Math.abs(rx), currentY + Math.abs(ry))
      currentX = baseX + x
      currentY = baseY + y
      include(currentX, currentY)
    } else {
      index += 1
    }
  }
  if (!sawPoint) return null
  return { width: maxX - minX, height: maxY - minY }
}

function pointsBounds(points: string): { width: number; height: number } | null {
  const numbers = points.match(/[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?/g)
  if (!numbers || numbers.length < 4) return null
  let minX = Number.POSITIVE_INFINITY
  let maxX = Number.NEGATIVE_INFINITY
  let minY = Number.POSITIVE_INFINITY
  let maxY = Number.NEGATIVE_INFINITY
  for (let index = 0; index + 1 < numbers.length; index += 2) {
    const x = Number(numbers[index])
    const y = Number(numbers[index + 1])
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue
    minX = Math.min(minX, x)
    maxX = Math.max(maxX, x)
    minY = Math.min(minY, y)
    maxY = Math.max(maxY, y)
  }
  if (!Number.isFinite(minX)) return null
  return { width: maxX - minX, height: maxY - minY }
}

function isVisibleMarkElement(element: Element): boolean {
  const tag = element.tagName.toLowerCase()
  const kind = (element.getAttribute('aria-roledescription') ?? '').toLowerCase()
  const requiresArea = kind.includes('bar') || kind.includes('rect') || kind.includes('area') || kind.includes('arc')
  if (tag === 'path') {
    const d = element.getAttribute('d') ?? ''
    if (!d.trim()) return false
    const bounds = pathBounds(d)
    if (!bounds) return false
    return requiresArea ? bounds.width > 0 && bounds.height > 0 : bounds.width > 0 || bounds.height > 0
  }
  if (tag === 'rect') {
    return parseNumberAttr(element, 'width') > 0 && parseNumberAttr(element, 'height') > 0
  }
  if (tag === 'line') {
    return (
      parseNumberAttr(element, 'x1') !== parseNumberAttr(element, 'x2') ||
      parseNumberAttr(element, 'y1') !== parseNumberAttr(element, 'y2')
    )
  }
  if (tag === 'circle') return parseNumberAttr(element, 'r') > 0
  if (tag === 'ellipse') {
    return parseNumberAttr(element, 'rx') > 0 && parseNumberAttr(element, 'ry') > 0
  }
  if (tag === 'polygon' || tag === 'polyline') {
    const bounds = pointsBounds(element.getAttribute('points') ?? '')
    return bounds !== null && (bounds.width > 0 || bounds.height > 0)
  }
  if (tag === 'text') return (element.textContent ?? '').trim().length > 0
  return false
}

function inspectWithoutDom(svg: string): VegaLiteSvgMarkInspection {
  const containers = (svg.match(/class="[^"]*\brole-mark\b[^"]*"/g) ?? []).length
  const selfClosing = /<g[^>]*\brole-mark\b[^>]*\/>/.test(svg)
  const markElements = svg.match(/<(?:path|rect|line|circle|ellipse|polygon|polyline|text)\b[^>]*role="graphics-symbol"[^>]*>/g) ?? []
  let marks = 0
  let visibleMarks = 0
  for (const snippet of markElements) {
    marks += 1
    if (/\bd=""/.test(snippet)) continue
    if (/\bd="[^"]*[hv]0[^"]*"/.test(snippet)) continue
    if (/<(?:path|line|rect|circle|ellipse|polygon|polyline|text)\b[^>]*\/>/.test(snippet) && /<text\b/.test(snippet)) {
      visibleMarks += 1
      continue
    }
    visibleMarks += 1
  }
  if (selfClosing && visibleMarks === 0) return { containers, marks, visibleMarks: 0 }
  return { containers, marks, visibleMarks }
}

export function inspectVegaLiteSvgMarks(svg: string): VegaLiteSvgMarkInspection {
  if (typeof DOMParser === 'undefined') return inspectWithoutDom(svg)
  const document = new DOMParser().parseFromString(svg, 'image/svg+xml')
  if (document.querySelector('parsererror')) return { containers: 0, marks: 0, visibleMarks: 0 }
  const containers = Array.from(document.querySelectorAll('*')).filter((element) =>
    element.classList.contains('role-mark'),
  )
  const markElements = new Set<Element>()
  for (const container of containers) {
    const candidates = container.querySelectorAll(
      '[role="graphics-symbol"], path, rect, circle, ellipse, line, polygon, polyline, text',
    )
    for (const element of Array.from(candidates)) {
      if (element.classList.contains('role-mark')) continue
      markElements.add(element)
    }
  }
  let visibleMarks = 0
  for (const element of markElements) {
    if (isVisibleMarkElement(element)) visibleMarks += 1
  }
  return { containers: containers.length, marks: markElements.size, visibleMarks }
}

const SHA256_K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
])

function rotateRight(value: number, bits: number): number {
  return (value >>> bits) | (value << (32 - bits))
}

function utf8Bytes(value: string): Uint8Array {
  const bytes: number[] = []
  for (let index = 0; index < value.length; index += 1) {
    const code = value.codePointAt(index) ?? 0
    if (code > 0xffff) index += 1
    if (code < 0x80) bytes.push(code)
    else if (code < 0x800) bytes.push(0xc0 | (code >> 6), 0x80 | (code & 0x3f))
    else if (code < 0x10000) {
      bytes.push(0xe0 | (code >> 12), 0x80 | ((code >> 6) & 0x3f), 0x80 | (code & 0x3f))
    } else {
      bytes.push(
        0xf0 | (code >> 18),
        0x80 | ((code >> 12) & 0x3f),
        0x80 | ((code >> 6) & 0x3f),
        0x80 | (code & 0x3f),
      )
    }
  }
  return Uint8Array.from(bytes)
}

export function sha256Hex(value: string): string {
  const bytes = utf8Bytes(value)
  const bitLength = bytes.length * 8
  const paddedLength = ((bytes.length + 9 + 63) >> 6) << 6
  const buffer = new Uint8Array(paddedLength)
  buffer.set(bytes)
  buffer[bytes.length] = 0x80
  const view = new DataView(buffer.buffer)
  view.setUint32(paddedLength - 8, Math.floor(bitLength / 0x100000000), false)
  view.setUint32(paddedLength - 4, bitLength >>> 0, false)
  const hash = new Uint32Array([
    0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
  ])
  const schedule = new Uint32Array(64)
  for (let offset = 0; offset < paddedLength; offset += 64) {
    for (let index = 0; index < 16; index += 1) {
      schedule[index] = view.getUint32(offset + index * 4, false)
    }
    for (let index = 16; index < 64; index += 1) {
      const s0 =
        rotateRight(schedule[index - 15], 7) ^
        rotateRight(schedule[index - 15], 18) ^
        (schedule[index - 15] >>> 3)
      const s1 =
        rotateRight(schedule[index - 2], 17) ^
        rotateRight(schedule[index - 2], 19) ^
        (schedule[index - 2] >>> 10)
      schedule[index] = (schedule[index - 16] + s0 + schedule[index - 7] + s1) >>> 0
    }
    let [a, b, c, d, e, f, g, h] = hash
    for (let index = 0; index < 64; index += 1) {
      const upper1 = rotateRight(e, 6) ^ rotateRight(e, 11) ^ rotateRight(e, 25)
      const choose = (e & f) ^ (~e & g)
      const temp1 = (h + upper1 + choose + SHA256_K[index] + schedule[index]) >>> 0
      const upper0 = rotateRight(a, 2) ^ rotateRight(a, 13) ^ rotateRight(a, 22)
      const majority = (a & b) ^ (a & c) ^ (b & c)
      const temp2 = (upper0 + majority) >>> 0
      h = g
      g = f
      f = e
      e = (d + temp1) >>> 0
      d = c
      c = b
      b = a
      a = (temp1 + temp2) >>> 0
    }
    hash[0] = (hash[0] + a) >>> 0
    hash[1] = (hash[1] + b) >>> 0
    hash[2] = (hash[2] + c) >>> 0
    hash[3] = (hash[3] + d) >>> 0
    hash[4] = (hash[4] + e) >>> 0
    hash[5] = (hash[5] + f) >>> 0
    hash[6] = (hash[6] + g) >>> 0
    hash[7] = (hash[7] + h) >>> 0
  }
  return Array.from(hash, (value) => value.toString(16).padStart(8, '0')).join('')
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
  const fallback = (
    reason: string,
    message: string,
    markDiagnostics?: VegaLiteSvgMarkInspection,
  ): VegaLiteRenderFallback => {
    const artifactDigest = sha256Hex(textAlternative)
    return {
      status: 'fallback',
      reason,
      message,
      textAlternative,
      artifactDigest,
      digest: artifactDigest,
      ...(markDiagnostics ? { markDiagnostics } : {}),
    }
  }
  let guarded: Record<string, unknown>
  try {
    guarded = guardVegaLiteSpec(spec)
  } catch (error) {
    if (error instanceof VegaLiteGuardError) {
      return fallback(error.code, error.message)
    }
    return fallback('invalid_spec', '图表规格无法校验')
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
    const markDiagnostics = inspectVegaLiteSvgMarks(svg)
    if (markDiagnostics.visibleMarks === 0) {
      return fallback('empty_chart', 'rendered chart has no visible marks', markDiagnostics)
    }
    const artifactDigest = sha256Hex(svg)
    return { status: 'rendered', svg, textAlternative, artifactDigest, digest: artifactDigest }
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error)
    return fallback(error instanceof VegaLiteGuardError ? error.code : 'render_failed', message)
  } finally {
    view?.finalize()
  }
}

export function vegaLiteSvgDataUrl(svg: string): string {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`
}
