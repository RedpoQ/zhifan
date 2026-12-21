/**
 * 确定性 Mermaid 渲染核心（供隔离 Worker 与离线快照测试直接调用）。
 *
 * 强制 `securityLevel: 'stricter'`、关闭链接方案、使用确定性字体度量与固定 ID，
 * 并把输入/节点/边/嵌套/布局步数/输出大小交给 Mermaid 的集成者限制。
 * 不触碰 DOM 资源、不发起请求；输出 SVG 再经过白名单式后置检查。
 */

import mermaid from 'mermaid'

import {
  MERMAID_LIMITS,
  assertSafeMermaidSvg,
  failValidation,
  mermaidTextAlternative,
  validateMermaidSource,
  type MermaidDiagnostic,
} from './contract'

export type MermaidRenderSuccess = {
  ok: true
  svg: string
  diagramType: string
  width: number
  height: number
  warnings: string[]
  normalizedSource: string
  textAlternative: string
}

export type MermaidRenderFailure = {
  ok: false
  diagnostic: MermaidDiagnostic & { textAlternative: string }
}

export type MermaidRenderResult = MermaidRenderSuccess | MermaidRenderFailure

let initialized = false

function ensureInitialized(): void {
  if (initialized) return
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: 'stricter',
    deterministic: true,
    linkSchemes: [],
    limits: {
      maxSourceLength: MERMAID_LIMITS.maxSourceLength,
      maxNodes: MERMAID_LIMITS.maxNodes,
      maxEdges: MERMAID_LIMITS.maxEdges,
      maxDepth: MERMAID_LIMITS.maxDepth,
      maxOutputLength: MERMAID_LIMITS.maxOutputLength,
      maxLayoutWork: MERMAID_LIMITS.maxLayoutWork,
    },
  })
  initialized = true
}

function fnv1a(text: string): string {
  let hash = 0x811c9dc5
  for (let index = 0; index < text.length; index += 1) {
    hash ^= text.charCodeAt(index)
    hash = Math.imul(hash, 0x01000193)
  }
  return (hash >>> 0).toString(16).padStart(8, '0')
}

export function mermaidRenderId(normalizedSource: string): string {
  return `mermaid-${fnv1a(normalizedSource)}`
}

function errorMessage(error: unknown): string {
  if (error instanceof Error) return error.message
  return String(error)
}

function warningMessages(warnings: unknown): string[] {
  if (!Array.isArray(warnings)) return []
  return warnings.flatMap((entry) => {
    if (typeof entry === 'string') return [entry]
    if (typeof entry !== 'object' || entry === null) return []
    const record = entry as { message?: unknown; code?: unknown }
    if (typeof record.message === 'string') return [record.message]
    if (typeof record.code === 'string') return [record.code]
    return []
  })
}

export async function renderMermaidDeterministic(source: unknown): Promise<MermaidRenderResult> {
  const validation = validateMermaidSource(source)
  if (!validation.ok) {
    return failValidation(validation.diagnostic, source)
  }
  ensureInitialized()
  const normalizedSource = validation.source
  const textAlternative = mermaidTextAlternative(normalizedSource)
  try {
    const rendered = await mermaid.render(mermaidRenderId(normalizedSource), normalizedSource)
    const outputProblem = assertSafeMermaidSvg(rendered.svg)
    if (outputProblem) {
      return failValidation(outputProblem, normalizedSource)
    }
    return {
      ok: true,
      svg: rendered.svg,
      diagramType: rendered.diagramType || validation.diagramType,
      width: rendered.width,
      height: rendered.height,
      warnings: warningMessages(rendered.warnings),
      normalizedSource,
      textAlternative,
    }
  } catch (error) {
    return failValidation(
      { code: 'render_failed', message: `Mermaid render failed: ${errorMessage(error)}` },
      normalizedSource,
    )
  }
}
