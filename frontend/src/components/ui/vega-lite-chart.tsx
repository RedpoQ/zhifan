import { useEffect, useMemo, useState } from 'react'

import {
  describeVegaLiteSpec,
  renderVegaLiteOffline,
  vegaLiteSvgDataUrl,
  type VegaLiteRenderResult,
} from '@/lib/visual/vega-lite-renderer'

export type VegaLiteChartProps = {
  spec: unknown
  textAlternative?: string
  title?: string
  className?: string
}

type ChartState = {
  spec: unknown
  textAlternative: string | undefined
  result: VegaLiteRenderResult
}

export function VegaLiteChart({ spec, textAlternative, title, className }: VegaLiteChartProps) {
  const [state, setState] = useState<ChartState | null>(null)
  const fallbackText = useMemo(
    () => describeVegaLiteSpec(spec, textAlternative),
    [spec, textAlternative],
  )

  useEffect(() => {
    let active = true
    void renderVegaLiteOffline(spec, { textAlternative }).then((next) => {
      if (active) setState({ spec, textAlternative, result: next })
    })
    return () => {
      active = false
    }
  }, [spec, textAlternative])

  const result =
    state !== null && state.spec === spec && state.textAlternative === textAlternative
      ? state.result
      : null
  const alternative = result?.textAlternative ?? fallbackText

  return (
    <figure
      data-testid="vega-lite-chart"
      className={className}
      aria-label={title ?? alternative}
    >
      {title ? (
        <figcaption className="mb-2 text-sm font-semibold text-[var(--ink)]">{title}</figcaption>
      ) : null}
      {result?.status === 'rendered' ? (
        <img
          data-testid="vega-lite-svg"
          src={vegaLiteSvgDataUrl(result.svg)}
          alt={result.textAlternative}
          className="h-auto max-w-full"
        />
      ) : result?.status === 'fallback' ? (
        <p
          role="status"
          data-testid="vega-lite-fallback"
          data-fallback-reason={result.reason}
          className="rounded-xl border border-[var(--border)] bg-[var(--surface-soft)] p-3 text-sm text-[var(--secondary)]"
        >
          {result.textAlternative}
        </p>
      ) : (
        <p role="status" data-testid="vega-lite-pending" className="text-sm text-[var(--secondary)]">
          {alternative}
        </p>
      )}
    </figure>
  )
}
