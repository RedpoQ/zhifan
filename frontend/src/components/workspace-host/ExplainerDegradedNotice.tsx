import { RefreshCw } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { describeExplainerDegradedReason } from './explainer-frame-protocol'

/**
 * 讲解降级说明：服务端把请求的演示形态降级为文字/步骤时，在两种讲解展示里
 * 用同一段提示说清“为什么降级、现在看到的是什么”，前置到演示卡上方，
 * 不把降级结果伪装成正常演示。
 */
export function ExplainerDegradedNotice({
  reason,
  degraded,
  textAlternative,
  testId,
  onRegenerate,
  onContinueReading,
  regenerating = false,
}: {
  reason: string | null
  degraded?: boolean
  textAlternative?: string | null
  testId: string
  onRegenerate?: () => void
  onContinueReading?: () => void
  regenerating?: boolean
}) {
  if (!reason && degraded !== true) return null
  const copy = describeExplainerDegradedReason(reason ?? '')
  return (
    <div
      data-testid={testId}
      data-degraded-reason={reason ?? undefined}
      data-degraded="true"
      className="flex flex-wrap items-start justify-between gap-2 rounded-control border border-[var(--warning-border)] border-l-2 bg-[var(--warning-bg)] px-3 py-2 text-xs leading-relaxed text-[var(--warning-text)]"
    >
      <div role="status" aria-live="polite" className="min-w-0 flex-1 space-y-0.5">
        <p className="font-medium">{copy.headline}</p>
        <p className="text-[var(--secondary)]">{copy.detail}</p>
        {textAlternative ? (
          <p
            data-testid={`${testId}-text-alternative`}
            className="mt-2 whitespace-pre-wrap break-words rounded-control border border-[var(--border-soft)] bg-[var(--surface)] px-3 py-2 leading-relaxed text-[var(--secondary)]"
          >
            {textAlternative}
          </p>
        ) : null}
      </div>
      {(onContinueReading || onRegenerate) && (
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {onContinueReading ? (
            <Button
              type="button"
              variant="ghost"
              className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
              data-testid={`${testId}-continue`}
              onClick={onContinueReading}
            >
              继续阅读文字讲解
            </Button>
          ) : null}
          {onRegenerate && (
            <Button
              type="button"
              variant="secondary"
              className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
              disabled={regenerating}
              data-testid={`${testId}-regenerate`}
              onClick={onRegenerate}
            >
              <Icon icon={RefreshCw} className="h-4 w-4" />
              {regenerating ? '正在重新生成…' : '重新生成演示'}
            </Button>
          )}
        </div>
      )}
    </div>
  )
}

/**
 * 摘要上方降级提示：当后端降级为分步/静态内容，但摘要正文可能仍提及滑块或参数图时，
 * 立即在正文前说清控件以当前界面实际可见为准，避免承诺与控件不一致（#884）。
 */
export function ExplainerSummaryDegradedHint({
  reason,
  degraded,
  testId,
}: {
  reason: string | null
  degraded?: boolean
  testId: string
}) {
  if (!reason && degraded !== true) return null
  return (
    <p
      role="note"
      data-testid={testId}
      className="mt-2 border-l-2 border-[var(--warning-border)] bg-[var(--surface)] px-3 py-1.5 text-xs leading-relaxed text-[var(--secondary)]"
    >
      提示：当前演示已降级，下方正文如提及拖动滑块、参数图或交互控件，以当前界面实际可见控件为准。
    </p>
  )
}
