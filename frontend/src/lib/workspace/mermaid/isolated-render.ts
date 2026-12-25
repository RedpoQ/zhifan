/**
 * 宿主侧隔离渲染调度：校验源码 → 启动独立 Worker → 等待结果并限时/限输出。
 *
 * 任何失败（非法源码、无 Worker、超时、Worker 异常、输出超限或含危险内容）都返回
 * 显式诊断与原文文字替代，不抛出到宿主、不阻塞调用方。
 */

import {
  MERMAID_LIMITS,
  assertSafeMermaidSvg,
  failValidation,
  isMermaidDiagnosticCode,
  validateMermaidSource,
  type MermaidDiagnostic,
} from './contract'

export type IsolatedMermaidSuccess = {
  ok: true
  svg: string
  diagramType: string
  width: number
  height: number
  warnings: string[]
  normalizedSource: string
  textAlternative: string
}

export type IsolatedMermaidFailure = {
  ok: false
  diagnostic: MermaidDiagnostic & { textAlternative: string }
}

export type IsolatedMermaidResult = IsolatedMermaidSuccess | IsolatedMermaidFailure

export type IsolatedMermaidOptions = {
  timeoutMs?: number
  signal?: AbortSignal
}

type WorkerLike = {
  postMessage: (message: unknown) => void
  terminate: () => void
  addEventListener: (type: string, listener: (event: unknown) => void) => void
  removeEventListener: (type: string, listener: (event: unknown) => void) => void
}

let messageCounter = 0

function nextMessageId(): string {
  messageCounter += 1
  return `mermaid-request-${messageCounter}`
}

function createDefaultWorker(): WorkerLike | null {
  if (typeof Worker === 'undefined') return null
  return new Worker(new URL('./mermaid-render.worker.ts', import.meta.url), {
    type: 'module',
    name: 'zhifan-mermaid-render',
  }) as unknown as WorkerLike
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function parseWorkerResult(value: unknown): IsolatedMermaidResult | null {
  if (!isRecord(value) || typeof value.ok !== 'boolean') return null
  if (value.ok) {
    if (
      typeof value.svg !== 'string' ||
      typeof value.diagramType !== 'string' ||
      typeof value.width !== 'number' ||
      typeof value.height !== 'number' ||
      typeof value.normalizedSource !== 'string' ||
      typeof value.textAlternative !== 'string'
    ) {
      return null
    }
    const warnings = Array.isArray(value.warnings)
      ? value.warnings.filter((item): item is string => typeof item === 'string')
      : []
    return {
      ok: true,
      svg: value.svg,
      diagramType: value.diagramType,
      width: value.width,
      height: value.height,
      warnings,
      normalizedSource: value.normalizedSource,
      textAlternative: value.textAlternative,
    }
  }
  if (!isRecord(value.diagnostic)) return null
  const diagnostic = value.diagnostic
  if (!isMermaidDiagnosticCode(diagnostic.code) || typeof diagnostic.message !== 'string') {
    return null
  }
  if (typeof diagnostic.textAlternative !== 'string') return null
  return {
    ok: false,
    diagnostic: {
      code: diagnostic.code,
      message: diagnostic.message,
      textAlternative: diagnostic.textAlternative,
    },
  }
}

export function renderMermaidIsolated(
  source: unknown,
  options: IsolatedMermaidOptions = {},
): Promise<IsolatedMermaidResult> {
  const validation = validateMermaidSource(source)
  if (!validation.ok) {
    return Promise.resolve(failValidation(validation.diagnostic, source))
  }
  const textAlternative = validation.textAlternative
  if (options.signal?.aborted) {
    return Promise.resolve(
      failValidation(
        { code: 'aborted', message: 'Mermaid render was aborted before start' },
        validation.source,
      ),
    )
  }
  const worker = createDefaultWorker()
  if (!worker) {
    return Promise.resolve(
      failValidation(
        { code: 'runtime_unavailable', message: 'Web Worker is unavailable for isolated Mermaid render' },
        validation.source,
      ),
    )
  }
  const timeoutMs = options.timeoutMs ?? MERMAID_LIMITS.renderTimeoutMs
  const id = nextMessageId()
  return new Promise<IsolatedMermaidResult>((resolve) => {
    let settled = false
    const cleanup = () => {
      clearTimeout(timer)
      worker.removeEventListener('message', handleMessage)
      worker.removeEventListener('error', handleError)
      options.signal?.removeEventListener('abort', handleAbort)
    }
    const finish = (result: IsolatedMermaidResult) => {
      if (settled) return
      settled = true
      cleanup()
      worker.terminate()
      resolve(result)
    }
    const degrade = (diagnostic: MermaidDiagnostic) => {
      finish(failValidation(diagnostic, validation.source))
    }
    const handleMessage = (event: unknown) => {
      if (!isRecord(event) || !isRecord(event.data)) return
      if (event.data.id !== id) return
      const parsed = parseWorkerResult(event.data.result)
      if (!parsed) {
        degrade({ code: 'render_failed', message: 'isolated Mermaid worker returned an invalid payload' })
        return
      }
      if (!parsed.ok) {
        finish({
          ok: false,
          diagnostic: { ...parsed.diagnostic, textAlternative: textAlternative },
        })
        return
      }
      const outputProblem = assertSafeMermaidSvg(parsed.svg)
      if (outputProblem) {
        degrade(outputProblem)
        return
      }
      finish({ ...parsed, textAlternative })
    }
    const handleError = () => {
      degrade({ code: 'render_failed', message: 'isolated Mermaid worker failed' })
    }
    const handleAbort = () => {
      degrade({ code: 'aborted', message: 'Mermaid render was aborted' })
    }
    const timer = setTimeout(() => {
      degrade({
        code: 'render_timeout',
        message: `Mermaid render exceeded ${timeoutMs}ms and was terminated`,
      })
    }, timeoutMs)
    worker.addEventListener('message', handleMessage)
    worker.addEventListener('error', handleError)
    options.signal?.addEventListener('abort', handleAbort, { once: true })
    worker.postMessage({ id, source: validation.source })
  })
}
