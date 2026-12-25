import { useEffect, useMemo, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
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
  onRegenerate?: () => void
  regenerating?: boolean
}

type ChartState = {
  spec: unknown
  textAlternative: string | undefined
  result: VegaLiteRenderResult
}

type VegaLiteDegradedCopy = {
  headline: string
  detail: string
}

/** 把渲染器提供的稳定原因码映射为面向学习者的降级说明；不展示底层英文异常。 */
function describeVegaLiteDegradedReason(reason: string): VegaLiteDegradedCopy {
  const normalized = reason.trim().toLowerCase()
  if (normalized === 'empty_chart') {
    return {
      headline: '图表没有可显示的图形，已降级为文字说明。',
      detail: '数据和字段可能为空；已保留文字说明，可以继续阅读或重新生成。',
    }
  }
  if (normalized === 'render_failed') {
    return {
      headline: '图表渲染失败，已降级为文字说明。',
      detail: '已保留文字说明，不影响继续学习；可以重新生成再试。',
    }
  }
  if (normalized === 'unsafe_svg') {
    return {
      headline: '图表生成结果未通过安全检查，已降级为文字说明。',
      detail: '已保留文字说明；可以重新生成再试。',
    }
  }
  if (
    normalized === 'external_reference_forbidden' ||
    normalized === 'forbidden_key' ||
    normalized.startsWith('unsupported_') ||
    normalized === 'unknown_dataset'
  ) {
    return {
      headline: '图表包含不受支持的设置，已降级为文字说明。',
      detail: '已保留文字说明；可以继续阅读或调整后重新生成。',
    }
  }
  if (
    normalized === 'invalid_spec' ||
    normalized.startsWith('spec_') ||
    normalized.startsWith('invalid_') ||
    normalized.startsWith('data_') ||
    normalized.startsWith('encoding_') ||
    normalized.startsWith('transforms_') ||
    normalized === 'control_character'
  ) {
    return {
      headline: '图表规格未通过校验，已降级为文字说明。',
      detail: '这份数据暂时无法画成图表；已保留文字说明，可以继续阅读或重新生成。',
    }
  }
  return {
    headline: '图表暂时无法显示，已降级为文字说明。',
    detail: '已保留文字说明，可以继续阅读或重新生成。',
  }
}

export function VegaLiteChart({
  spec,
  textAlternative,
  title,
  className,
  onRegenerate,
  regenerating = false,
}: VegaLiteChartProps) {
  const [state, setState] = useState<ChartState | null>(null)
  const alternativeRef = useRef<HTMLParagraphElement | null>(null)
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
  const status = result === null ? 'rendering' : result.status

  function focusTextAlternative() {
    const node = alternativeRef.current
    if (!node) return
    node.focus()
    if (typeof node.scrollIntoView === 'function') node.scrollIntoView({ block: 'nearest' })
  }

  return (
    <figure
      data-testid="vega-lite-chart"
      data-vega-state={status}
      data-degraded-reason={result?.status === 'fallback' ? result.reason : undefined}
      className={className}
      aria-label={title ?? alternative}
    >
      {title ? (
        <figcaption className="mb-2 text-sm font-semibold text-[var(--ink)]">{title}</figcaption>
      ) : null}
      {result?.status === 'rendered' ? (
        <img
          data-testid="vega-lite-svg"
          data-artifact-digest={result.artifactDigest}
          data-digest={result.digest}
          src={vegaLiteSvgDataUrl(result.svg)}
          alt={result.textAlternative}
          className="h-auto max-w-full"
        />
      ) : result?.status === 'fallback' ? (
        <div
          data-testid="vega-lite-degraded"
          data-degraded-reason={result.reason}
          className="space-y-2"
        >
          <div
            role="status"
            aria-live="polite"
            className="rounded-xl border border-[var(--warning-border)] border-l-2 bg-[var(--warning-bg)] px-3 py-2 text-sm leading-relaxed text-[var(--warning-text)]"
          >
            <p className="font-medium">{describeVegaLiteDegradedReason(result.reason).headline}</p>
            <p className="text-[var(--secondary)]">
              {describeVegaLiteDegradedReason(result.reason).detail}
            </p>
          </div>
          <p
            ref={alternativeRef}
            tabIndex={-1}
            role="note"
            data-testid="vega-lite-fallback"
            data-fallback-reason={result.reason}
            data-artifact-digest={result.artifactDigest}
            data-digest={result.digest}
            className="rounded-xl border border-[var(--border)] bg-[var(--surface-soft)] p-3 text-sm leading-relaxed text-[var(--secondary)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
          >
            {result.textAlternative}
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="ghost"
              className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
              data-testid="vega-lite-continue"
              onClick={focusTextAlternative}
            >
              继续阅读文字说明
            </Button>
            {onRegenerate ? (
              <Button
                type="button"
                variant="secondary"
                className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                disabled={regenerating}
                data-testid="vega-lite-regenerate"
                onClick={onRegenerate}
              >
                {regenerating ? '正在重新生成…' : '重新生成图表'}
              </Button>
            ) : null}
          </div>
        </div>
      ) : (
        <p role="status" data-testid="vega-lite-pending" className="text-sm text-[var(--secondary)]">
          {alternative}
        </p>
      )}
    </figure>
  )
}
