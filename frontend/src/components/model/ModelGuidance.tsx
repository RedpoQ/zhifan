/**
 * 「没有可用模型」的唯一引导组件。
 *
 * 三处用到模型的地方共用它：学习工作台的出题失败、回忆页的 `?mode=ai`、
 * Agent 面板的未就绪状态。文案与动作只来自 `lib/model-guidance.ts`；这里只做
 * 呈现，不再写第二句。
 */
import { Link } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { modelGuidance, MODEL_GUIDANCE_SETTINGS_TAB } from '@/lib/model-guidance'

export function ModelGuidance({
  reason,
  forExplanation = false,
  heading = true,
  actionVariant = 'secondary',
  className,
}: {
  reason?: unknown
  forExplanation?: boolean
  /** 调用方已经用同一份文案渲染了标题时置 false，避免一句标题出现两次。 */
  heading?: boolean
  actionVariant?: 'primary' | 'secondary'
  className?: string
}) {
  const guidance = modelGuidance(reason, forExplanation)
  return (
    <div
      data-testid="model-guidance"
      data-model-reason={guidance.reason}
      className={className ?? 'space-y-3'}
    >
      {heading ? (
        <p className="font-semibold text-[var(--ink)]">{guidance.title}</p>
      ) : null}
      <p className="text-sm leading-6 text-muted-foreground">{guidance.detail}</p>
      {guidance.action ? (
        <Button asChild variant={actionVariant}>
          <Link to={`/settings?tab=${MODEL_GUIDANCE_SETTINGS_TAB}`}>
            {guidance.action}
          </Link>
        </Button>
      ) : null}
    </div>
  )
}
