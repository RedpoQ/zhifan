/**
 * 显式调用的受控 Mermaid 图解入口：只由调用方按需导入，不接入现有 OpenUI catalog
 * 或结构化 DiagramBlock 默认路径。渲染在独立 Worker 中执行并带超时/资源上限；
 * 任何失败都展示显式原因并保留原文文字替代。
 */

import { useEffect, useState } from 'react'

import { mermaidTextAlternative } from '@/lib/workspace/mermaid/contract'
import {
  renderMermaidIsolated,
  type IsolatedMermaidResult,
} from '@/lib/workspace/mermaid/isolated-render'

export type MermaidDiagramBlockProps = {
  source: string
  title?: string
  timeoutMs?: number
}

type RenderedState = {
  source: string
  result: IsolatedMermaidResult
}

export function MermaidDiagramBlock({ source, title, timeoutMs }: MermaidDiagramBlockProps) {
  const [state, setState] = useState<RenderedState | null>(null)

  useEffect(() => {
    let active = true
    const controller = new AbortController()
    void renderMermaidIsolated(source, {
      ...(timeoutMs === undefined ? {} : { timeoutMs }),
      signal: controller.signal,
    }).then((result) => {
      if (!active) return
      setState({ source, result })
    })
    return () => {
      active = false
      controller.abort()
    }
  }, [source, timeoutMs])

  const current = state !== null && state.source === source ? state.result : null
  const textAlternative =
    current === null
      ? mermaidTextAlternative(source)
      : current.ok
        ? current.textAlternative
        : current.diagnostic.textAlternative
  const status = current === null ? 'rendering' : current.ok ? 'rendered' : 'degraded'

  return (
    <figure
      data-testid="mermaid-diagram"
      data-mermaid-state={status}
      className="space-y-2 rounded-2xl border border-[var(--border)] bg-[var(--panel-bg)] p-3"
    >
      <figcaption className="text-sm font-semibold text-[var(--ink)]">
        {title ?? 'Mermaid 图解'}
      </figcaption>
      {current?.ok ? (
        <div
          data-testid="mermaid-svg"
          role="img"
          aria-label={title ?? 'Mermaid 图解'}
          className="mx-auto max-w-full overflow-x-auto [&>svg]:mx-auto [&>svg]:h-auto [&>svg]:max-w-full"
          dangerouslySetInnerHTML={{ __html: current.svg }}
        />
      ) : current ? (
        <p
          role="alert"
          data-testid="mermaid-fallback-reason"
          data-code={current.diagnostic.code}
          className="rounded-xl border border-[var(--border)] bg-[var(--surface-soft)] p-2 text-sm text-[var(--secondary)]"
        >
          图解无法渲染，已保留文字替代：{current.diagnostic.message}
        </p>
      ) : (
        <p role="status" data-testid="mermaid-rendering" className="text-sm text-[var(--secondary)]">
          正在隔离渲染图解…
        </p>
      )}
      <details className="text-xs text-[var(--secondary)]">
        <summary>文字替代</summary>
        <pre
          data-testid="mermaid-text-alternative"
          className="mt-1 whitespace-pre-wrap break-words font-mono"
        >
          {textAlternative}
        </pre>
      </details>
    </figure>
  )
}
