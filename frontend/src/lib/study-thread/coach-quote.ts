/**
 * 「问教练」的**唯一入口**（#216 S3）。
 *
 * 约定：划词后按 `问教练` 只做两件事——把带引用的提问填进教练输入区、把面板
 * 打开并聚焦。**不自动发送**：发不发由用户决定，这样无 Key 环境下也不会出现
 * 「点了就报错」的假动作。
 *
 * `#217`（A3b）消费同一个导出；A3 不得自行实现划词，也不要另写一份 prompt 文案。
 * 文案只在这里一份：引用 + 出处 + 一句要教练做什么。
 */
import { agentSession } from '@/lib/agent/session-store'
import { openAgentAndFocus } from '@/lib/chrome/layout-preferences'
import type { StudyThreadSourceRef } from '@/lib/clients/study-threads'
import { anchorLabel, type PitfallAnchor } from './selection'

export type CoachQuoteInput = {
  quote: string
  /** 引文所在资料/单元名；没有就不写，不编一个「资料」。 */
  sourceTitle?: string | null
  /** 落点锚点（页码 / chunk），来自 `selection.anchorFromNode`。 */
  anchor?: PitfallAnchor | null
  /** 线程当前绑定的资料位置；锚点缺 chunk 时用它补齐。 */
  sourceRef?: StudyThreadSourceRef | null
}

/** 填进教练输入区的 prompt 文案（唯一副本）。 */
export function coachPromptForQuote({
  quote,
  sourceTitle,
  anchor,
  sourceRef,
}: CoachQuoteInput): string {
  const resolvedAnchor: PitfallAnchor = {
    page: anchor?.page ?? null,
    chunkId: anchor?.chunkId ?? sourceRef?.chunkId ?? null,
  }
  const hasAnchor = resolvedAnchor.page !== null
  const hasChunk = Boolean(resolvedAnchor.chunkId)
  const source = sourceTitle?.trim() ?? ''
  const location = hasAnchor || hasChunk ? anchorLabel(resolvedAnchor) : null
  const origin = [source || null, location].filter(Boolean).join(' · ')

  const head = origin ? `我在原文「${origin}」里选中了这段：` : '我在原文里选中了这段：'
  return `${head}\n\n「${quote.trim()}」\n\n请说明这段的核心条件、容易误判的边界，以及我该用哪个具体例子验证自己真的懂了。`
}

/**
 * 把引用填进教练输入区并打开教练面板。返回填进去的文案，便于调用方断言/记录。
 * 不发请求、不创建 run。
 */
export function openCoachWith(input: CoachQuoteInput): string {
  const prompt = coachPromptForQuote(input)
  agentSession.setDraft(prompt)
  openAgentAndFocus()
  return prompt
}
