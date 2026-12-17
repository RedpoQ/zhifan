/**
 * 从教练回复的 Markdown 文本中提取结构化追问选项（如 A / B / C / D 选择题）。
 *
 * 只在检测到至少 2 个从 A 起始的连续选项时返回，避免把普通正文或单条标题误判为选择题。
 */
export type CoachFollowUpOption = {
  /** 选项字母键（A / B / C / D）。 */
  key: string
  /** 去除 Markdown 标记后的完整选项文本。 */
  text: string
  /** 用于芯片展示的简短预览文本。 */
  shortLabel: string
}

const OPTION_LINE_RE =
  /^\s*(?:[-*+]\s+)?(?:[*_~`]{0,3})[(（]?([A-D])[)）]?[.:：、）)]\s*(?:[*_~`]{0,3})\s*(.+?)\s*$/

const MAX_SHORT_LABEL = 28

function stripInlineMarkdown(raw: string): string {
  return raw
    .replace(/\*\*(.+?)\*\*/g, '$1')
    .replace(/__(.+?)__/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/\s+/g, ' ')
    .trim()
}

export function extractCoachFollowUpOptions(content: string): CoachFollowUpOption[] {
  const lines = content.split(/\r?\n/)
  const byKey = new Map<string, CoachFollowUpOption>()
  let inCodeFence = false

  for (const line of lines) {
    if (/^\s*```/.test(line)) {
      inCodeFence = !inCodeFence
      continue
    }
    if (inCodeFence) continue

    const match = OPTION_LINE_RE.exec(line)
    if (!match) continue
    const key = match[1]!.toUpperCase()
    if (byKey.has(key)) continue
    const cleaned = stripInlineMarkdown(match[2] ?? '')
    if (!cleaned) continue
    const shortLabel =
      cleaned.length > MAX_SHORT_LABEL ? `${cleaned.slice(0, MAX_SHORT_LABEL)}…` : cleaned
    byKey.set(key, { key, text: cleaned, shortLabel })
  }

  // 必须至少包含连续的 A 与 B，才视为结构化选择题。
  const orderedKeys = ['A', 'B', 'C', 'D']
  const result: CoachFollowUpOption[] = []
  for (const key of orderedKeys) {
    const option = byKey.get(key)
    if (!option) break
    result.push(option)
  }

  return result.length >= 2 ? result : []
}

export function formatFollowUpReply(optionKey: string, reason: string): string {
  const trimmed = reason.trim()
  return trimmed ? `我选 ${optionKey}，理由：${trimmed}` : `我选 ${optionKey}`
}
