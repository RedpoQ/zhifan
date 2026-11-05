/**
 * OpenUIArtifact 契约（自研第一切片）。
 *
 * 计划 §8.1 要求的字段都在这里：
 * - `rendererKind`：由哪个渲染器解释（当前只有 `openui`）；
 * - `schemaVersion`：**artifact 外层**结构版本；
 * - `catalogVersion`：组件目录版本（组件增删或属性规则变化时递增）；
 * - `raw`：模型原始生成内容，原样保留，用于不兼容时降级展示与追查；
 * - `document`：校验后的可执行描述（只含白名单组件与规范化属性）；
 * - `sources`：真实来源引用；没有来源就是空数组，不伪造；
 * - `revision`：交互状态与提交的失效依据。
 *
 * 不认识 `schemaVersion` / `catalogVersion` 时**不做猜测**：返回 `incompatible`
 * 与原始文本，由 UI 显示只读说明，绝不整页崩溃。
 */

import {
  decodeContentRef,
  isStableId,
  isUnresolvedContent,
  type ContentRef,
} from '../content-ref'
import { OPENUI_CATALOG_VERSION } from './catalog'
import {
  validateOpenUIDocument,
  type OpenUIDiagnostic,
  type OpenUIDocument,
} from './validate'

export const OPENUI_ARTIFACT_SCHEMA_VERSION = 1

/** 原始文本保留上限：够诊断，不撑爆快照与内存。 */
export const OPENUI_MAX_RAW_LENGTH = 20_000

export type OpenUIArtifact = {
  artifactId: string
  rendererKind: 'openui'
  schemaVersion: number
  catalogVersion: number
  raw: string
  document: OpenUIDocument
  sources: ContentRef[]
  revision: number
  /** 临时教学：可恢复，但允许用户清理（计划 §6.4）。 */
  ephemeral: boolean
  title: string | null
}

export type OpenUIIncompatibleReason = 'schema-version' | 'catalog-version'

export type OpenUIArtifactDecodeResult =
  | { status: 'ok'; artifact: OpenUIArtifact; diagnostics: OpenUIDiagnostic[] }
  | {
      status: 'incompatible'
      reason: OpenUIIncompatibleReason
      message: string
      raw: string
      title: string | null
      artifactId: string | null
      revision: number | null
    }
  | {
      status: 'invalid'
      reason: 'invalid-meta' | 'invalid-document'
      message: string
      raw: string
      diagnostics: OpenUIDiagnostic[]
    }

/**
 * 从不可信输入解码 artifact。任何输入都不抛错。
 */
export function decodeOpenUIArtifact(input: unknown): OpenUIArtifactDecodeResult {
  const diagnostics: OpenUIDiagnostic[] = []
  const raw = rawTextOf(input)

  if (!isRecord(input)) {
    return invalid('invalid-meta', '交互内容不是对象，无法显示。', raw, diagnostics)
  }

  const artifactId = input.artifactId
  if (!isStableId(artifactId)) {
    return invalid('invalid-meta', '交互内容缺少合法的 artifactId。', raw, diagnostics)
  }

  const revision = input.revision
  if (typeof revision !== 'number' || !Number.isInteger(revision) || revision < 0) {
    return invalid('invalid-meta', '交互内容缺少合法的 revision。', raw, diagnostics)
  }

  const title = readTitle(input.title)
  const schemaVersion = input.schemaVersion
  if (schemaVersion !== OPENUI_ARTIFACT_SCHEMA_VERSION) {
    return {
      status: 'incompatible',
      reason: 'schema-version',
      message: `该交互内容使用 schemaVersion ${describeVersion(schemaVersion)}，当前版本只支持 ${OPENUI_ARTIFACT_SCHEMA_VERSION}。`,
      raw,
      title,
      artifactId,
      revision,
    }
  }

  const catalogVersion = input.catalogVersion
  if (catalogVersion !== OPENUI_CATALOG_VERSION) {
    return {
      status: 'incompatible',
      reason: 'catalog-version',
      message: `该交互内容使用 catalogVersion ${describeVersion(catalogVersion)}，当前组件目录是 ${OPENUI_CATALOG_VERSION}。`,
      raw,
      title,
      artifactId,
      revision,
    }
  }

  const validation = validateOpenUIDocument(input.document)
  diagnostics.push(...validation.diagnostics)
  if (!validation.ok) {
    return invalid('invalid-document', validation.message, raw, diagnostics)
  }

  const sources = readSources(input.sources, diagnostics)

  return {
    status: 'ok',
    diagnostics,
    artifact: {
      artifactId,
      rendererKind: 'openui',
      schemaVersion: OPENUI_ARTIFACT_SCHEMA_VERSION,
      catalogVersion: OPENUI_CATALOG_VERSION,
      raw,
      document: validation.document,
      sources,
      revision,
      ephemeral: input.ephemeral === true,
      title,
    },
  }
}

// ---------------------------------------------------------------------------
// 解码工具
// ---------------------------------------------------------------------------

function invalid(
  reason: 'invalid-meta' | 'invalid-document',
  message: string,
  raw: string,
  diagnostics: OpenUIDiagnostic[],
): OpenUIArtifactDecodeResult {
  diagnostics.push({ level: 'error', code: 'invalid-document', message })
  return { status: 'invalid', reason, message, raw, diagnostics }
}

function readTitle(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const trimmed = value.trim()
  if (trimmed.length === 0) return null
  return trimmed.length > 200 ? `${trimmed.slice(0, 200)}…` : trimmed
}

function describeVersion(value: unknown): string {
  return typeof value === 'number' && Number.isFinite(value) ? String(value) : '未知'
}

/** 原始文本优先取显式 raw，否则把 model 给出的 document 原样序列化。 */
function rawTextOf(input: unknown): string {
  let text: string
  if (isRecord(input) && typeof input.raw === 'string') {
    text = input.raw
  } else if (typeof input === 'string') {
    text = input
  } else {
    try {
      const document = isRecord(input) ? (input.document ?? input) : input
      text = JSON.stringify(document) ?? ''
    } catch {
      text = ''
    }
  }

  if (text.length > OPENUI_MAX_RAW_LENGTH) {
    return `${text.slice(0, OPENUI_MAX_RAW_LENGTH)}…`
  }
  return text
}

function readSources(value: unknown, diagnostics: OpenUIDiagnostic[]): ContentRef[] {
  if (value === undefined) return []
  if (!Array.isArray(value)) {
    diagnostics.push({
      level: 'warning',
      code: 'invalid-source',
      message: '来源列表不是数组，已忽略。',
    })
    return []
  }

  const sources: ContentRef[] = []
  value.forEach((candidate, index) => {
    const decoded = decodeContentRef(candidate)
    if (isUnresolvedContent(decoded)) {
      diagnostics.push({
        level: 'warning',
        code: 'invalid-source',
        message: `第 ${index + 1} 个来源无法识别，已忽略。`,
      })
      return
    }
    sources.push(decoded)
  })

  return sources
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}
