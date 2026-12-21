/**
 * 显式调用的受控 Mermaid 图解入口：只由调用方按需导入，不接入现有 OpenUI catalog
 * 或结构化 DiagramBlock 默认路径。渲染在独立 Worker 中执行并带超时/资源上限；
 * 任何失败都展示显式原因并保留原文文字替代。
 */

import { useEffect, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import {
  mermaidDiagnosticCopy,
  mermaidTextAlternative,
} from '@/lib/workspace/mermaid/contract'
import {
  renderMermaidIsolated,
  type IsolatedMermaidResult,
} from '@/lib/workspace/mermaid/isolated-render'

export type MermaidDiagramBlockProps = {
  source: string
  title?: string
  timeoutMs?: number
  onRegenerate?: () => void
  regenerating?: boolean
}

type RenderedState = {
  source: string
  result: IsolatedMermaidResult
}

export function MermaidDiagramBlock({
  source,
  title,
  timeoutMs,
  onRegenerate,
  regenerating = false,
}: MermaidDiagramBlockProps) {
  const [state, setState] = useState<RenderedState | null>(null)
  const detailsRef = useRef<HTMLDetailsElement | null>(null)
  const alternativeRef = useRef<HTMLPreElement | null>(null)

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
  const diagnostic = current !== null && !current.ok ? current.diagnostic : null

  function focusTextAlternative() {
    if (detailsRef.current) detailsRef.current.open = true
    const node = alternativeRef.current
    if (!node) return
    node.focus()
    if (typeof node.scrollIntoView === 'function') node.scrollIntoView({ block: 'nearest' })
  }

  return (
    <figure
      data-testid="mermaid-diagram"
      data-mermaid-state={status}
      data-degraded={status === 'degraded' ? 'true' : 'false'}
      data-degraded-reason={diagnostic?.code}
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
        <div data-testid="mermaid-degraded" data-degraded-reason={current.diagnostic.code} className="space-y-2">
          <div
            role="alert"
            className="rounded-xl border border-[var(--warning-border)] border-l-2 bg-[var(--warning-bg)] px-3 py-2 text-sm leading-relaxed text-[var(--warning-text)]"
          >
            <p data-testid="mermaid-fallback-reason" data-code={current.diagnostic.code}>
              {mermaidDiagnosticCopy(current.diagnostic.code)}你仍可以查看下方文字替代继续学习。
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="ghost"
              className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
              data-testid="mermaid-continue-reading"
              onClick={focusTextAlternative}
            >
              继续阅读文字替代
            </Button>
            {onRegenerate ? (
              <Button
                type="button"
                variant="secondary"
                className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                disabled={regenerating}
                data-testid="mermaid-regenerate"
                onClick={onRegenerate}
              >
                {regenerating ? '正在重新生成…' : '重新生成图解'}
              </Button>
            ) : null}
          </div>
        </div>
      ) : (
        <p role="status" data-testid="mermaid-rendering" className="text-sm text-[var(--secondary)]">
          正在隔离渲染图解…
        </p>
      )}
      <details
        ref={detailsRef}
        open={status === 'degraded'}
        className="text-xs text-[var(--secondary)]"
      >
        <summary>文字替代</summary>
        <pre
          ref={alternativeRef}
          tabIndex={-1}
          data-testid="mermaid-text-alternative"
          className="mt-1 whitespace-pre-wrap break-words font-mono focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
        >
          {textAlternative}
        </pre>
      </details>
    </figure>
  )
}
