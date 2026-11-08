/**
 * 手写 schema 校验（不引入 zod）。
 *
 * 输入是**不可信**的模型输出，规则：
 * - 组件必须在 {@link OPENUI_CATALOG} 白名单内；白名单外降级为可读说明块，不报错崩溃；
 * - 属性按 catalog 声明校验类型/必填/长度/数值范围；不合法的组件被丢弃并给出可读原因；
 * - 未知属性只忽略并告警：模型多写一个字段不该毁掉整段内容，而且我们从不执行它；
 * - 只做纯数据校验，不执行、不求值、不解析 HTML/链接/数学。
 */

import { isStableId } from '../content-ref'
import {
  OPENUI_CATALOG,
  OPENUI_MAX_COMPONENTS,
  OPENUI_RESULT_STATUSES,
  catalogSpec,
  isCatalogComponent,
  type OpenUIComponentName,
  type OpenUIPropSpec,
  type OpenUIResultStatus,
} from './catalog'

export type OpenUIDiagnosticCode =
  | 'invalid-document'
  | 'invalid-node'
  | 'missing-prop'
  | 'invalid-prop'
  | 'unknown-component'
  | 'too-many-components'
  | 'duplicate-id'
  | 'invalid-source'
  | 'raw-truncated'
  | 'state-invalidated'

export type OpenUIDiagnostic = {
  level: 'warning' | 'error'
  code: OpenUIDiagnosticCode
  /** 面向用户的短说明；不含内部细节。 */
  message: string
  componentId?: string
}

export type OpenUIPropValue =
  | string
  | number
  | string[]
  | { label?: string; left: string; right: string }[]
  | { label: string; value: number }[]

export type OpenUINormalizedNode = {
  id: string
  component: OpenUIComponentName
  props: Record<string, OpenUIPropValue>
}

/** 白名单外组件：保留请求名以便诊断，渲染为可读占位。 */
export type OpenUIDegradedNode = {
  id: string
  component: 'unsupported'
  requested: string | null
}

export type OpenUIDocumentNode = OpenUINormalizedNode | OpenUIDegradedNode
export type OpenUIDocument = { nodes: OpenUIDocumentNode[] }

export type OpenUIValidationResult =
  | { ok: true; document: OpenUIDocument; diagnostics: OpenUIDiagnostic[] }
  | { ok: false; reason: 'invalid-document'; message: string; diagnostics: OpenUIDiagnostic[] }

export function validateOpenUIDocument(input: unknown): OpenUIValidationResult {
  const diagnostics: OpenUIDiagnostic[] = []

  if (!isRecord(input)) return fail(diagnostics, '交互内容不是对象，无法显示。')

  const rawNodes = input.components
  if (!Array.isArray(rawNodes)) return fail(diagnostics, '交互内容缺少 components 数组。')
  if (rawNodes.length === 0) return fail(diagnostics, '交互内容没有组件。')

  let candidates = rawNodes
  if (candidates.length > OPENUI_MAX_COMPONENTS) {
    diagnostics.push({
      level: 'warning',
      code: 'too-many-components',
      message: `组件数量超过上限 ${OPENUI_MAX_COMPONENTS}，只显示前 ${OPENUI_MAX_COMPONENTS} 个。`,
    })
    candidates = candidates.slice(0, OPENUI_MAX_COMPONENTS)
  }

  const nodes: OpenUIDocumentNode[] = []
  const usedIds = new Set<string>()

  candidates.forEach((raw, index) => {
    const position = index + 1

    if (!isRecord(raw)) {
      diagnostics.push({
        level: 'error',
        code: 'invalid-node',
        message: `第 ${position} 个组件不是对象，已跳过。`,
      })
      return
    }

    const id = uniqueId(raw.id, `el_${position}`, usedIds, diagnostics)
    const requested = typeof raw.component === 'string' ? raw.component : null

    if (requested === null) {
      diagnostics.push({
        level: 'error',
        code: 'invalid-node',
        message: `第 ${position} 个组件缺少 component 字段，已跳过。`,
        componentId: id,
      })
      return
    }

    if (!isCatalogComponent(requested)) {
      diagnostics.push({
        level: 'warning',
        code: 'unknown-component',
        message: `组件「${clip(requested)}」不在 catalog 内，已降级为说明块。`,
        componentId: id,
      })
      nodes.push({ id, component: 'unsupported', requested })
      return
    }

    const props = validateProps(catalogSpec(requested), raw.props, id, diagnostics)
    if (!props) return
    nodes.push({ id, component: requested, props })
  })

  if (nodes.length === 0) return fail(diagnostics, '交互内容没有可显示的组件。')

  return { ok: true, document: { nodes }, diagnostics }
}

export function isDegradedNode(node: OpenUIDocumentNode): node is OpenUIDegradedNode {
  return node.component === 'unsupported'
}

export function findDocumentNode(
  document: OpenUIDocument,
  componentId: string,
): OpenUIDocumentNode | null {
  return document.nodes.find((node) => node.id === componentId) ?? null
}

// ---------------------------------------------------------------------------
// 属性校验
// ---------------------------------------------------------------------------

type ParsedProp = { ok: true; value: OpenUIPropValue } | { ok: false; message: string }

function validateProps(
  spec: (typeof OPENUI_CATALOG)[OpenUIComponentName],
  rawProps: unknown,
  componentId: string,
  diagnostics: OpenUIDiagnostic[],
): Record<string, OpenUIPropValue> | null {
  if (rawProps !== undefined && !isRecord(rawProps)) {
    diagnostics.push({
      level: 'error',
      code: 'invalid-prop',
      message: `组件「${spec.label}」的 props 不是对象，已跳过。`,
      componentId,
    })
    return null
  }

  const input = isRecord(rawProps) ? rawProps : {}
  for (const key of Object.keys(input)) {
    if (!(key in spec.props)) {
      diagnostics.push({
        level: 'warning',
        code: 'invalid-prop',
        message: `组件「${spec.label}」不认识属性「${clip(key)}」，已忽略。`,
        componentId,
      })
    }
  }

  const props: Record<string, OpenUIPropValue> = {}

  for (const [key, propSpec] of Object.entries(spec.props)) {
    const value = input[key]
    if (value === undefined) {
      if (propSpec.required) {
        diagnostics.push({
          level: 'error',
          code: 'missing-prop',
          message: `组件「${spec.label}」缺少必填属性「${key}」。`,
          componentId,
        })
        return null
      }
      continue
    }

    const parsed = parseProp(propSpec, value)
    if (!parsed.ok) {
      diagnostics.push({
        level: 'error',
        code: 'invalid-prop',
        message: `组件「${spec.label}」的属性「${key}」不合法：${parsed.message}`,
        componentId,
      })
      return null
    }
    props[key] = parsed.value
  }

  const crossField = checkCrossField(spec.name, props)
  if (crossField) {
    diagnostics.push({
      level: 'error',
      code: 'invalid-prop',
      message: `组件「${spec.label}」的属性组合不合法：${crossField}`,
      componentId,
    })
    return null
  }

  return props
}

function parseProp(spec: OpenUIPropSpec, value: unknown): ParsedProp {
  switch (spec.kind) {
    case 'text': {
      if (typeof value !== 'string') return { ok: false, message: '必须是文本。' }
      const trimmed = value.trim()
      if (spec.required && trimmed.length === 0) return { ok: false, message: '不能为空。' }
      if (value.length > spec.maxLength) {
        return { ok: false, message: `超过长度上限 ${spec.maxLength}。` }
      }
      return { ok: true, value }
    }

    case 'number': {
      if (typeof value !== 'number' || !Number.isFinite(value)) {
        return { ok: false, message: '必须是有限数字。' }
      }
      if (spec.integer && !Number.isInteger(value)) return { ok: false, message: '必须是整数。' }
      if (value < spec.min || value > spec.max) {
        return { ok: false, message: `必须在 ${spec.min} 与 ${spec.max} 之间。` }
      }
      return { ok: true, value }
    }

    case 'textList': {
      if (!Array.isArray(value)) return { ok: false, message: '必须是文本数组。' }
      if (value.length < spec.minItems || value.length > spec.maxItems) {
        return { ok: false, message: `条目数量必须在 ${spec.minItems} 与 ${spec.maxItems} 之间。` }
      }
      const items: string[] = []
      for (const item of value) {
        if (typeof item !== 'string') return { ok: false, message: '每一项都必须是文本。' }
        if (item.trim().length === 0) return { ok: false, message: '条目不能为空。' }
        if (item.length > spec.maxLength) {
          return { ok: false, message: `单项超过长度上限 ${spec.maxLength}。` }
        }
        items.push(item)
      }
      return { ok: true, value: items }
    }

    case 'pairs': {
      if (!Array.isArray(value)) return { ok: false, message: '必须是行数组。' }
      if (value.length < spec.minItems || value.length > spec.maxItems) {
        return { ok: false, message: `行数量必须在 ${spec.minItems} 与 ${spec.maxItems} 之间。` }
      }
      const rows: { label?: string; left: string; right: string }[] = []
      for (const row of value) {
        if (!isRecord(row)) return { ok: false, message: '每一行都必须是对象。' }
        const left = row.left
        const right = row.right
        const label = row.label
        if (typeof left !== 'string' || left.trim().length === 0) {
          return { ok: false, message: '每行都需要非空的 left。' }
        }
        if (typeof right !== 'string' || right.trim().length === 0) {
          return { ok: false, message: '每行都需要非空的 right。' }
        }
        if (label !== undefined && typeof label !== 'string') {
          return { ok: false, message: 'label 必须是文本。' }
        }
        if (left.length > spec.maxLength || right.length > spec.maxLength || (label?.length ?? 0) > spec.maxLength) {
          return { ok: false, message: `单元格超过长度上限 ${spec.maxLength}。` }
        }
        rows.push({ ...(typeof label === 'string' ? { label } : {}), left, right })
      }
      return { ok: true, value: rows }
    }

    case 'examples': {
      if (!Array.isArray(value)) return { ok: false, message: '必须是示例数组。' }
      if (value.length > spec.maxItems) {
        return { ok: false, message: `示例数量不能超过 ${spec.maxItems}。` }
      }
      const examples: { label: string; value: number }[] = []
      for (const example of value) {
        if (!isRecord(example)) return { ok: false, message: '每个示例都必须是对象。' }
        const label = example.label
        const exampleValue = example.value
        if (typeof label !== 'string' || label.trim().length === 0) {
          return { ok: false, message: '示例需要非空 label。' }
        }
        if (label.length > spec.maxLength) return { ok: false, message: '示例 label 过长。' }
        if (typeof exampleValue !== 'number' || !Number.isFinite(exampleValue)) {
          return { ok: false, message: '示例 value 必须是有限数字。' }
        }
        examples.push({ label, value: exampleValue })
      }
      return { ok: true, value: examples }
    }

    case 'status': {
      if (typeof value !== 'string' || !(OPENUI_RESULT_STATUSES as readonly string[]).includes(value)) {
        return { ok: false, message: `必须是 ${OPENUI_RESULT_STATUSES.join(' / ')} 之一。` }
      }
      return { ok: true, value: value as OpenUIResultStatus }
    }
  }
}

/** 跨字段约束：单字段合法但组合无意义时整块丢弃。 */
function checkCrossField(name: OpenUIComponentName, props: Record<string, OpenUIPropValue>): string | null {
  if (name === 'slider') {
    const min = typeof props.min === 'number' ? props.min : null
    const max = typeof props.max === 'number' ? props.max : null
    const step = typeof props.step === 'number' ? props.step : null
    if (min === null || max === null || step === null) return null
    if (!(max > min)) return 'max 必须大于 min。'
    if (!(step > 0)) return 'step 必须大于 0。'

    const value = typeof props.value === 'number' ? props.value : null
    if (value !== null && (value < min || value > max)) return 'value 必须在 min 与 max 之间。'

    const examples = props.examples
    if (Array.isArray(examples)) {
      for (const example of examples) {
        if (typeof example === 'object' && example !== null && 'value' in example) {
          const exampleValue = (example as { value: number }).value
          if (exampleValue < min || exampleValue > max) return '示例 value 必须在 min 与 max 之间。'
        }
      }
    }
    return null
  }

  if (name === 'choice') {
    const options = props.options
    if (!Array.isArray(options)) return null
    const seen = new Set<string>()
    for (const option of options) {
      if (typeof option !== 'string') continue
      const key = option.trim()
      if (seen.has(key)) return '选项不能重复。'
      seen.add(key)
    }
  }

  return null
}

// ---------------------------------------------------------------------------
// 工具
// ---------------------------------------------------------------------------

function fail(diagnostics: OpenUIDiagnostic[], message: string): OpenUIValidationResult {
  diagnostics.push({ level: 'error', code: 'invalid-document', message })
  return { ok: false, reason: 'invalid-document', message, diagnostics }
}

function uniqueId(
  raw: unknown,
  fallback: string,
  used: Set<string>,
  diagnostics: OpenUIDiagnostic[],
): string {
  let id = isStableId(raw) ? raw : fallback

  if (used.has(id)) {
    let suffix = 2
    while (used.has(`${id}_${suffix}`)) suffix += 1
    diagnostics.push({
      level: 'warning',
      code: 'duplicate-id',
      message: `组件 id「${clip(id)}」重复，已重命名为「${clip(id)}_${suffix}」。`,
    })
    id = `${id}_${suffix}`
  }

  used.add(id)
  return id
}

function clip(value: string): string {
  return value.length > 60 ? `${value.slice(0, 60)}…` : value
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}
